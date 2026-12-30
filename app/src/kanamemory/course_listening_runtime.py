"""Connect course listening to the session, playback and unscored result practice."""
from __future__ import annotations

from functools import partial
from random import Random
import re

from . import course_answer_runtime as answers
from .answer_autoplay import AUDIO_FOCUS_RETRY
from .course_line.listening import ListeningActions, ListeningReview, ListeningView, Recovery, ReplyError, Stage, task_label
from .day0_practice import is_day0_question
from . import diagnostic_events
from .draft_debounce import is_database_locked

LEARNING_AUDIO_PLAY_FAILED = "播放失败，请检查日语语音后重试；本题尚未评分。"
LEARNING_AUDIO_SAVE_FAILED = "语音已播放，但播放状态未保存。请重试；本题尚未评分。"
LEARNING_AUDIO_OPTIONS_BUSY = "数据库正忙，暂未显示选项。请再试一次。"
_PLAYBACK_NOTICES = (LEARNING_AUDIO_SAVE_FAILED, LEARNING_AUDIO_PLAY_FAILED, AUDIO_FOCUS_RETRY)


def skip(binding: answers.QuestionBinding) -> None:
    """Both missing recordings and playable questions leave without grading."""
    if not binding.active():
        return
    app = binding.app
    if is_day0_question(binding.question):
        app.request_learning_exit()
    elif answers.skip_question(app, listening=True):
        answers.advance_audio_serial(app)
        app.platform.stop()
        app.continue_added_learning()


def before_options(binding, current, ui):
    """Do not even construct option nodes until successful playback is durable."""
    app, q, status = binding.app, binding.question, binding.status
    answers.set_status_label(app, status)
    answers.assign(app, prompt_known=(q, None))

    def played(question, *, failed=False, save_failed=False):
        if question is not q or not binding.active():
            return
        if failed or save_failed:
            status.text = LEARNING_AUDIO_SAVE_FAILED if save_failed else LEARNING_AUDIO_PLAY_FAILED
            return
        session = answers.answer_session(app)
        if session.audio_ok:
            answers.set_listening_options(app, None)
            app.show_learning_question({**current, "draft": dict(session.state)})

    answers.set_listening_options(app, played)
    actions = ui.row(ui.button("跳过听力", lambda w: skip(binding), compact=True, flex=1),
                     ui.button("播放题目", binding.guard(app.play_learning_audio), primary=True, flex=2))
    # Autoplay can replace this panel while a finger is heading for Play. Keep
    # the temporary controls clear of the later reveal and submit buttons.
    app.screen("learning_question", q["label"], ui.label(task_label(q), size=18, bold=True),
               actions, status, answer_id=q["id"])


def mount(binding: answers.QuestionBinding, options, *, text_role, cue, replay=None):
    """Install the playback observer and return only the controls for this drawing."""
    from .course_line.ui.listening_pages import listening_panel
    from .question_kinds.grammar_audio_meaning import short_meaning_options

    app, question, status = binding.app, binding.question, binding.status
    day0 = is_day0_question(question)
    session = answers.answer_session(app)
    view = ListeningView.restore(session.state, heard=session.audio_ok)
    reply = reading = None

    def display(updated):
        nonlocal view
        view = updated
        draft = answers.answer_session(app).state
        if (view.stage is Stage.CHOICE and "reply_before_choices" in draft
                and status.text in ("", LEARNING_AUDIO_OPTIONS_BUSY, *_PLAYBACK_NOTICES)):
            status.text = "短答已记下，本题按选择计分。"
        render(view)
        if binding.active():
            from .native_answer_ui import refresh
            refresh(app)

    def preview():
        if not binding.active() or view.stage is not Stage.HIDDEN:
            return
        try:
            updated = answers.service(app).show_options_before_audio(answers.answer_session(app))
        except (KeyError, ValueError):
            status.text = "这题暂时无法显示选项，可返回后继续。"
            return
        except Exception as exc:
            if not is_database_locked(exc):
                raise
            diagnostic_events.record_error("learning_audio", "save", exc)
            status.text = LEARNING_AUDIO_OPTIONS_BUSY
            return
        if updated is not None:
            answers.set_session(app, updated)
            if status.text == LEARNING_AUDIO_OPTIONS_BUSY:
                status.text = ""
            display(view.preview_saved())

    def submit(answer):
        if binding.active() and view.stage is Stage.CHOICE and answers.answer_session(app).audio_ok:
            binding.submit(answer)

    def accepting_reply():
        return binding.active() and view.stage is Stage.REPLY and bool(answers.answer_session(app).audio_ok)

    def finish_reply(text, before_choices):
        if not accepting_reply():
            return
        if text is not None:
            try:
                answers.service(app).save_reply(answers.answer_session(app), reply, text)
            except KeyError:
                return ReplyError("这题已变化，请返回后继续。")
            except ValueError as exc:
                return ReplyError(str(exc), refocus=True)
            except Exception as exc:
                if not is_database_locked(exc):
                    raise
                diagnostic_events.record_error("learning_audio", "save", exc)
                return ReplyError("数据库正忙，短答未保存，请重试。", refocus=True)
        before_choices()
        display(view.finish_reply())

    def retry():
        if not binding.active() or view.recovery is not Recovery.RETRY or answers.answer_session(app).audio_ok:
            return
        try:
            answers.audio_played(app, question)
        except (KeyError, ValueError):
            display(ListeningView(view.stage))
            status.text = "题目已变化，请返回后继续。"
        except Exception as exc:
            diagnostic_events.record_error("learning_audio", "save", exc)
            status.text = LEARNING_AUDIO_SAVE_FAILED
        else:
            if status.text in _PLAYBACK_NOTICES:
                status.text = ""

    def open_reading():
        if binding.active() and view.recovery is Recovery.READING and not answers.answer_session(app).audio_ok:
            answers.start_reading_instead(app, reading)

    def after_playback(played_question, *, failed=False, save_failed=False):
        nonlocal reply, reading
        if played_question is not question or not binding.active() or view.stage is Stage.REPLY:
            return
        current = answers.answer_session(app)
        if save_failed or failed:
            if day0 or current.audio_ok:
                return
            if not save_failed and view.recovery is Recovery.NONE:
                from .course_line.gap_feedback import reading_instead
                reading = reading_instead(question)
            display(view.failed(save=save_failed, day0=day0, reading_available=bool(reading)))
            return
        if not current.audio_ok:
            return
        if view.first_play and not current.state.get("reply_prompt_seen"):
            reply = _record_prompt(app, current)
        display(view.playback_saved(reply_prompt=reply["question"] if reply else "",
                                    cue=current.state.get("reply_prompt_seen") is True
                                    or "reply_before_choices" in current.state))

    actions = ListeningActions(preview, submit, lambda: skip(binding), accepting_reply, finish_reply, retry, open_reading)
    children, render = listening_panel(options, text_role=text_role, cue=cue, actions=actions, initial=view,
                                       short_labels=short_meaning_options(question, options),
                                       skip_label="稍后再听" if day0 else "跳过听力", replay=replay)
    answers.set_listening_options(app, after_playback)
    display(view)
    return children


def _record_prompt(app, session):
    """Expose a prompt only after recording it. Failure leaves formal choices usable."""
    try:
        service = answers.service(app)
        row = service.reply_prompt(session)
        if row:
            service.reply_presented(session)
        return row
    except (ValueError, KeyError) as exc:
        diagnostic_events.record_error("learning_audio", "reply", exc)
    except Exception as exc:
        if not is_database_locked(exc):
            raise
        diagnostic_events.record_error("learning_audio", "save", exc)


def _phrases(text):
    from .answer_speech import answer_replay_segments, clean_utterance

    if turns := answer_replay_segments(text):
        lines = tuple(text.splitlines())
        if len(lines) == len(turns) and all(clean_utterance(line) == line for line in lines):
            return lines  # Keep the source punctuation even if TTS voices ですか。 as a question.
        return turns
    if ("\n" in text or any(c in text for c in "「」『』（）") or clean_utterance(text) != text
            or not text.endswith(("。", "！", "？"))):
        return ()
    # Keep punctuation with the phrase. Never split inside a word or invent a pause.
    parts = tuple(part for part in re.split("(?<=[、。！？])", text) if part)
    if 2 <= len(parts) <= 6 and all(3 <= len(p) <= 60 and re.search("[ぁ-ゖァ-ヺ]", p) for p in parts):
        return parts
    return ()


def listening_review(question, result) -> ListeningReview | None:
    """Practice only already heard material. No unseen clip lookup or inferred collocations."""
    if (question.get("kind") not in {"grammar_audio_meaning", "listening_comprehension", "vocab_audio_meaning"}
            or not question.get("requires_audio") or not isinstance(question.get("audio_text"), str)
            or not question["audio_text"].strip()
            or any(question.get(k) for k in ("guided", "day0_practice", "personal_rubric", "ai_generated"))
            or result.get("revealed") or result.get("initial_diagnostic")
            or not isinstance(result.get("presentation"), dict)
            or result["presentation"].get("audio_used") is not True):
        return None
    text = question["audio_text"]
    parts = _phrases(text)
    order = parts
    goal = ""
    cue = "听出每段讲了什么"
    if question.get("bridge_key"):
        from .bridge_contract import INTENTS
        from .bridge_tasks import current_clip
        from .learning_evidence import reviewed_question
        if not reviewed_question(question):
            return None
        clip = current_clip(question)
        if not clip:
            return None
        if clip["mode"] == "order":
            order = tuple(clip["options"][i] for i in clip["solutions"][0])
        else:
            goal = "选" + INTENTS[clip["intent"]]
        cue = task_label(question)
    else:
        from .question_control_help import instruction_view
        from .question_presentation import heard_scene_goal
        meta = question.get("practice")
        if not isinstance(meta, dict) or meta.get("reviewed") is not True:
            return None
        cue = instruction_view(question)[0] or cue
        # Editing the task leaves the recording intact, but invalidates the original action prompt.
        source_task = "task" not in (question.get("local_edit") or {}).get("fields", ())
        if source_task and (question.get("heard_goal") == "action" or heard_scene_goal(cue) in {
                "他要做什么？", "你最好怎么做？", "你该怎么做？", "你最自然的反应是？"}):
            goal = "选下一步行动"
    if len(set(order)) < 2:
        order = ()
    choices = tuple(question.get("choices") or ())
    answer = question.get("answer")
    if (goal and question.get("input_mode") == "choice" and 2 <= len(choices) <= 5
            and len(set(choices)) == len(choices) and answer in choices
            and not set(question.get("accepted_answers") or ()) - {answer}):
        return ListeningReview(cue, parts, order, goal, choices, answer)
    if parts or order:
        return ListeningReview(cue, parts, order)
    return None


def review_control(question, result):
    """Offer the result page a control factory only for this exact heard question."""
    review = listening_review(question, result)
    return partial(mount_review, review) if review else None


def mount_review(review: ListeningReview, panel, play, cover, restore):
    """Each drawing edits its own shuffled tray, separate from the reference order."""
    from .course_line.ui.listening_pages import review_button
    from .word_blocks import proposed_blocks

    shuffle = Random().shuffle

    def shuffled(values):
        items = list(values)
        shuffle(items)
        return items

    bank = shuffled(review.order)
    return review_button(review, panel, play, cover, restore, bank=bank,
                         choices=lambda: shuffled(review.choices), edit=partial(proposed_blocks, bank))

"""Connect one listening panel to the current course session and its durable writes."""
from __future__ import annotations

from . import course_answer_runtime as answers
from .answer_autoplay import AUDIO_FOCUS_RETRY
from .course_line.listening import ListeningActions, ListeningView, Recovery, ReplyError, Stage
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


def task_label(question):
    """A dialogue line can contain multiple sentences. Point to the complete turn."""
    task = question["task"]
    lines = question.get("audio_text", "").splitlines()
    focus = question.get("bridge_focus")
    if len(lines) < 2 or type(focus) is not int or not 0 <= focus < len(lines):
        return task
    speaker = "AB"[focus % 2]
    turn = focus // 2 + 1
    old = f"听 {speaker} 的第 {turn} 句，"
    if not task.startswith(old):
        return task
    ordinal = f" 第 {turn} 次" if len(lines[focus % 2::2]) > 1 else " "
    return f"听 {speaker}{ordinal}说的话，" + task[len(old):]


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

"""Answering a course question (答题) on the app side: the session the app keeps, and the service built from the
app.

The state of the question on the page is one AnswerSession on the app, reached
only through answer_session(app). It is replaced, never edited, when a field
of it is assigned (assign, set_draft, set_session); the draft and the lists
inside are changed in place where the line always changed them. A page kept
for Back therefore holds the session of its own moment.

service(app) builds the answering service (course_line.answer) for one call
from the app's stores. The functions below it are the moments of a question:
opening it, an aid, the audio mark, the submit, its result page (drawn by
course_line.ui.answer_pages from the service's model, with the rows the app's
shared builders make), the rating, and a pressed button of the result pages.

This module reads the app object and imports neither Toga nor the control
components nor the app module; every page method and line entry is looked up
on the app object at the moment of the call.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
import sqlite3

from .answer_autoplay import autoplay_answer, stop_playback
from .answer_playback import answer_cue
from .draft_notice_runtime import notices
from .course_line import answer_display
from .course_line.answer import CourseAnswering, RATING_NUMBERS
from .course_line.answer_model import (AnswerActionKind, AnswerSession, Busy, EditKept, Edited,
                                       OpenAnswered, OpenCancelled, Refused)
from .new_dispatch import study_path_available
from .learning_store import CourseInputPaused


def answer_session(app) -> AnswerSession:
    """The session of the course question on the page (an empty one before the first question)."""
    return getattr(app, "_course_answer", None) or AnswerSession()


def set_session(app, session: AnswerSession) -> None:
    app._course_answer = session


def assign(app, **fields) -> None:
    """Assign fields of the session: the app gets a NEW session with them (the one before is left as it was,
    for whatever page still holds it)."""
    app._course_answer = replace(answer_session(app), **fields)


def set_draft(app, draft) -> None:
    """The line goes on with ``draft`` for the question on the page."""
    assign(app, state=draft)


def input_control(app):
    return getattr(app, "_learning_input", None)


def set_input_control(app, control) -> None:
    app._learning_input = control


def composition(app):
    return getattr(app, "_learning_composition", None)


def set_composition(app, control) -> None:
    app._learning_composition = control


def status_label(app):
    return getattr(app, "_learning_status", None)


def set_status_label(app, control) -> None:
    app._learning_status = control


def blocks_context(app):
    return getattr(app, "_learning_blocks_context", None)


def set_blocks_context(app, context) -> None:
    app._learning_blocks_context = context


def set_listening_options(app, redraw) -> None:
    app._learning_listening_options = redraw


def advance_audio_serial(app) -> int:
    """Use the app's playback generation for repeated taps and navigation."""
    app._audio_serial = getattr(app, "_audio_serial", 0) + 1
    return app._audio_serial


def peek_draft_debouncer(app):
    return getattr(app, "_learning_draft", None)


def pending_course_scope(app):
    """Describe targets without looking up locked rows or showing answers, lesson titles or IDs."""
    draft = peek_draft_debouncer(app)
    if draft is None or not draft.pending_count:
        return ""
    keys = draft.pending_keys
    current = None
    if getattr(app, "page", None) == "learning_question":
        current = (answer_session(app).question or {}).get("id")
    labels = notices(app).labels
    others = [labels.get(key, "课程题") for key in keys if key != current]
    scope = ["本题"] if current in keys else []
    if others:
        from collections import Counter
        counts = Counter(others)
        scope.extend(f"{name} × {count}" for name, count in list(counts.items())[:3])
        if len(counts) > 3:
            scope[-1] += "等"
    return f"{len(keys)} 道课程题（{'、'.join(scope)}）"


def draft_debouncer(app, flush_fn):
    draft = getattr(app, "_learning_draft", None)
    if draft is None:
        loop = getattr(app, "loop", None)
        if loop is None or not callable(getattr(loop, "call_later", None)):
            return None  # No event loop: persist synchronously.
        from .draft_debounce import DraftDebouncer, loop_scheduler

        draft = app._learning_draft = DraftDebouncer(loop_scheduler(loop), flush_fn, preserve_targets=True)
    return draft


def shown_question(app, guided=False):
    """The question an answer control belongs to must still be this one: the guide's question of a teaching
    step (``guided``), else the course question on the page."""
    if guided:
        from .course_teaching_runtime import teaching_session
        return teaching_session(app).guide
    return answer_session(app).question


def _fair_new(app):
    from .new_dispatch import enabled
    return enabled(app)


def _early_submit(app, question_id):
    from .extra_practice_runtime import early_submit
    return early_submit(app, question_id)


def _record_error(*args):
    from .diagnostic_events import record_error
    return record_error(*args)


def _enabled_kinds(app):
    prefs = getattr(app, "learning_preferences", None)
    return (lambda: prefs()["enabled"]) if callable(prefs) else None


def service(app) -> CourseAnswering:
    """The answering service over this app's stores, built for one call (nothing is kept)."""
    return CourseAnswering(app.learning_store, app.store, fair_new=lambda: _fair_new(app),
                           early_submit=lambda question_id: _early_submit(app, question_id),
                           record_error=_record_error, enabled_kinds=_enabled_kinds(app))


def observe_reading(app, question, *, shown=False, cancelled=False):
    """The page token changes on navigation, audio serial on playback and backgrounding."""
    if question.get("kind") != "grammar_meaning":
        return
    from time import monotonic_ns
    from .practice_round import operation_sample
    sample = operation_sample(app.store)
    if sample is None:
        return
    page, serial = getattr(app, "_page_token", None), getattr(app, "_audio_serial", None)
    if shown:
        sample.begin_reading(question, page, serial, monotonic_ns())
    elif cancelled:
        sample.stop_reading(question.get("id"), None, None, 0)
    else:
        sample.stop_reading(question.get("id"), page, serial, monotonic_ns())


def observe_question_time(app, question, event):
    """Capture page events only for comparable, fresh course reviews."""
    from time import monotonic_ns
    from .practice_round import operation_sample

    sample = operation_sample(app.store)
    if sample is None or not sample.pending or sample.pending[0] != question["id"]:
        return None
    qid = question["id"]
    context = getattr(app, "_page_token", None), getattr(app, "_audio_serial", None)
    now_ns = monotonic_ns()
    if event == "ready":
        sample.ready(qid, now_ns=now_ns, context=context)
    elif event == "submit":
        sample.submitted(qid, now_ns=now_ns, context=context)
    elif event == "audio":
        sample.start_audio(qid, now_ns=now_ns, context=context)

        def finish(completed):
            sample.finish_audio(qid, now_ns=monotonic_ns(), completed=completed)

        return finish
    return None


def reading_detail(app, question, result):
    """Optional feedback detail only. Never turn the timer into a grade."""
    if (question.get("kind") != "grammar_meaning"
            or question.get("selection_reason") != "later_day_grammar"):
        return None
    from .practice_round import operation_sample
    sample = operation_sample(app.store)
    reading = sample.reading_observation(question["id"], result) if sample else None
    if not reading:
        return None
    changed, ms, correct = reading
    if not changed or not correct or ms < 100:
        return None
    return f"跨日换句 · 本题无提示选对，用时 {ms / 1000:.1f} 秒。含读题和看选项的时间，不影响复习安排。"


def instruction_tracker(app, question_id):
    """Bind the displayed button to this sitting only, never to a replacement round."""
    from .practice_round import operation_sample
    sample = operation_sample(app.store)
    if sample is None or not sample.pending or sample.pending[0] != question_id:
        return None
    return lambda opened: sample.note_instruction(question_id, opened)


@dataclass(frozen=True)
class QuestionBinding:
    """Identity of one drawing, even if settings reopen the very same snapshot.

    Look up the live session on each action. Playback, aids and block edits can
    replace it without replacing this drawing. Never keep an old draft here.
    """
    app: object
    question: dict
    status: object

    def active(self) -> bool:
        return (self.app.page == "learning_question" and answer_session(self.app).question is self.question
                and status_label(self.app) is self.status)

    def guard(self, callback):
        def guarded(widget=None):
            if self.active():
                return callback(widget)
        return guarded

    def submit(self, answer) -> bool:
        """Return a terminal receipt only after leaving this exercise (multi-cloze)."""
        if not self.active():
            return False
        self.app.submit_learning_answer(answer, question_id=self.question["id"])
        return self.app.page != "learning_question" or answer_session(self.app).question is not self.question

    def submit_blocks(self, *, enabled: bool):
        if enabled and self.active():
            self.submit("".join(answer_session(self.app).parts))

    def save_script(self, field):
        if self.active() and input_control(self.app) is field:
            answer_session(self.app).state["kana_script"] = field.kana_script
            self.app.save_learning_input(field)

    def save_cloze(self, updated: dict) -> bool:
        """The editor owns its proposal. Publish a private copy only after the write."""
        if not self.active():
            return False
        saved = service(self.app).save_draft(self.question["id"], updated)
        if saved is False or not self.active():
            return False
        if isinstance(saved, dict) and (saved.get("status", "pending") != "pending" or saved.get("result")):
            return False
        answer_session(self.app).state.update(deepcopy(updated))
        return True

    def edit_blocks(self, index, *, action=None):
        """Publish both token text and positions together, only on an Edited receipt."""
        if not self.active():
            return EditKept()
        edited = service(self.app).edit_parts(answer_session(self.app), index, **({"action": action} if action else {}))
        if not self.active():
            return EditKept()
        if isinstance(edited, Edited):
            assign(self.app, state=edited.draft, parts=list(edited.draft.get("parts", [])),
                   used=list(edited.draft.get("used", [])))
        return edited


def open_question(app, current) -> bool:
    """Open the question of ``current`` (the course head). True: it is to be answered and the caller draws
    its page; False: the line went on (an interrupted skip was finished) or its result page was shown."""
    answering = service(app)
    draft = peek_draft_debouncer(app)
    if draft is not None and not current.get("result"):
        pending = draft.pending_for(current["question"]["id"])
        if pending is not None and "answer" in pending:
            # A locked database can still hold the previous answer on re-entry.
            # Restore text together with its explicit romaji conversion choice.
            # Durable assistance and audio flags still win.
            live = {"answer": pending["answer"]}
            if pending.get("kana_script") in ("hiragana", "katakana"):
                live["kana_script"] = pending["kana_script"]
            for name in ("spelling_mode", "spelling_candidates_seen"):
                if name in pending:
                    live[name] = pending[name]
            current = {**current, "draft": {**(current.get("draft") or {}), **live}}
    set_session(app, answering.begin(answer_session(app), current))
    # Each question starts without an answer field; answer_controls sets one.
    app._learning_input = None
    opened = answering.settle_open(answer_session(app), current)
    if isinstance(opened, OpenCancelled):
        app.continue_added_learning()
        return False
    if isinstance(opened, OpenAnswered):
        app.show_learning_feedback(opened.result)
        return False
    set_session(app, opened.session)
    from . import scheduler_explain
    scheduler_explain.course_opened(app.store, current, opened.session.question)
    return True


def assist(app, *, revealing=False) -> bool:
    """An aid is about to be shown (the teaching reference, the card, the answer): the draft is marked assisted
    and saved before anything is shown."""
    previous = answer_session(app)
    if not previous.question or previous.feedback_view[0] == previous.question["id"]:
        return False
    try:
        if revealing:
            from .day0_practice import is_day0_question
            if not is_day0_question(previous.question):
                app.learning_store.require_answer_input(previous.question["kind"], previous.question)
        session = service(app).save_assistance(previous)
    except CourseInputPaused as exc:
        if (status := status_label(app)) is not None:
            status.text = exc.notice
        return False
    except (KeyError, ValueError):
        session = None
    except Exception as exc:
        from .draft_debounce import is_database_locked
        if not is_database_locked(exc):
            raise
        if (status := status_label(app)) is not None:
            status.text = "数据库正忙，尚未使用提示。请重试。"
        return False
    if session is None:
        if (status := status_label(app)) is not None:
            status.text = "未能保存提示状态，请重新打开题目。"
        return False
    set_session(app, session)
    return True


def skip_question(app, *, listening=False) -> bool:
    """Only leave a question once the cancellation is saved and finalized."""
    from .draft_debounce import is_database_locked

    answering = service(app)
    try:
        skip = answering.skip_audio if listening else answering.skip
        if skip(answer_session(app)):
            return True
        notice = "这题已变化，可返回后继续。"
    except CourseInputPaused as exc:
        notice = exc.notice
    except (KeyError, ValueError):
        notice = "这题已变化，可返回后继续。"
    except Exception as exc:
        if not is_database_locked(exc):
            raise
        _record_error("learning_audio" if listening else "learning_draft", "save", exc)
        notice = "数据库正忙，暂未跳过。请再试一次。"
    if (status := status_label(app)) is not None:
        status.text = notice
    return False


def offer_reading(app, question) -> None:
    redraw = getattr(app, "_learning_listening_options", None)
    if redraw is not None:
        redraw(question, failed=True)


def offer_playback_save_retry(app, question) -> None:
    """Only a completed playback can offer another attempt to save its mark."""
    redraw = getattr(app, "_learning_listening_options", None)
    if redraw is not None and not answer_session(app).audio_ok:
        redraw(question, save_failed=True)


def start_reading_instead(app, check) -> None:
    from .course_line.ui.answer_pages import reading_instead_page
    from .draft_debounce import is_database_locked
    from .extra_practice_runtime import practice_page_guard
    from .learning_evidence import LearningEvidenceStore

    source_id = answer_session(app).question["id"]
    if not skip_question(app, listening=True):
        return
    stop_playback(app)
    set_listening_options(app, None)
    mounted = None

    def mark_shown():
        try:
            return LearningEvidenceStore(app.store).record_reading_instead(source_id, check.sentence)
        except Exception as exc:
            if not is_database_locked(exc):
                raise
            _record_error("learning_draft", "save", exc)
            return None

    rows, observe = reading_instead_page(check, active=lambda: mounted is not None and mounted(),
                                         on_record=mark_shown, on_continue=app.continue_added_learning)
    body = app.screen("learning_wait", "阅读自测", *rows)
    mounted = practice_page_guard(app, "learning_wait", body)
    observe()


def audio_played(app, question) -> None:
    """The audio of ``question`` has played on the question page: the mark is saved, then kept. A failing save
    raises with nothing changed."""
    set_session(app, service(app).audio_played(answer_session(app), question))
    redraw = getattr(app, "_learning_listening_options", None)
    if redraw is not None:
        redraw(question)


def keep_draft(app, question_id, draft) -> None:
    """Save ``draft`` for the question and go on with it (the pitch editor's own draft)."""
    service(app).save_draft(question_id, draft)
    set_draft(app, draft)


def note_input_check(app, question, *, returned):
    """Only count an explicit attempt on the same in-memory review, without recording any input."""
    from .practice_round import operation_sample
    if not question or question.get("audio_text") or question.get("guided"):
        return
    sample = operation_sample(app.store)
    if sample is not None:
        sample.note_input_check(question["id"], returned=returned)


def submit(app, answer, *, revealed):
    """Submit ``answer`` (as the answer field prepared it) for the question on the page. Returns the text to
    show under the answer controls when the answer was not taken or could not be saved; None once it is
    recorded and its result page is shown. Playing speech stops between the judgment and the record."""
    answering = service(app)
    session = answer_session(app)
    graded = answering.grade(session, answer, revealed=revealed)
    if isinstance(graded, Refused):
        if not revealed:
            note_input_check(app, session.question, returned=True)
        return graded.message
    app.platform.stop()
    try:
        recorded = answering.record(answer_session(app), answer, graded)
    except CourseInputPaused as exc:
        return exc.notice
    if isinstance(recorded, Busy):
        return answer_display.BUSY_SUBMIT
    if not revealed:
        note_input_check(app, session.question, returned=False)
    after_commit(app, "learning_question", lambda: app.show_learning_feedback(recorded.result))
    return None


def _reduced_audio_safe(app, question) -> bool:
    """Whether speaking the answer on a reduced probe result page cannot spoil a pending reading probe.

    If a kanji word still has an unrated reading probe and this question showed kanji (without itself
    testing or revealing the reading), stay silent so the upcoming reading probe is not spoiled.
    When the prompt is already kana-only (e.g. いえ), or the question already tested reading/listening,
    or no reading probe remains open, playing the answer audio is completely safe.
    """
    if not isinstance(question, dict):
        return False
    kind = question.get("kind")
    if kind in {"vocab_reading", "vocab_reading_choice", "vocab_audio_word"}:
        return True
    prompt = str(question.get("prompt") or "")
    # No kanji in prompt means the learner already saw the kana reading; speaking it cannot spoil reading.
    if not any("\u3400" <= ch <= "\u4dbf" or "\u4e00" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff"
               or ch in "々〆" for ch in prompt):
        return True
    target_id = question.get("target_id")
    store = getattr(app, "learning_store", None)
    if not target_id or store is None:
        return False
    try:
        reading_unit = store.get_unit(target_id, "reading")
    except Exception:
        return False
    if reading_unit is None or reading_unit["suspended"] or reading_unit["review_count"] > 0:
        return True
    return False


def _compare_readings(app, entered, standard, current):
    """Wait for the learner's kana to finish before playing the graded reading."""
    if entered and standard and current():
        app.speak_reviewed_parts((entered, standard), (420,), current=current)


def show_feedback(app, result, *, build_listening_review):
    """The result page of ``result`` for the question on the page; afterwards the answer is played once
    (on probe-first reduced pages, only when audio cannot spoil a pending reading probe)."""
    from .course_line.ui import answer_pages
    from .extra_practice_runtime import practice_page_guard
    from .home_runtime import feedback_progress_subtitle
    session, model = service(app).feedback(answer_session(app), result)
    set_session(app, session)
    progress = feedback_progress_subtitle(app, session.question)
    mounted = None
    covered = False

    def visible():
        return bool(not covered and mounted and mounted() and answer_session(app) is session)

    def on_result_action(action, widget=None):
        if visible():
            return run_answer_action(app, action, widget)

    question = model.question
    can_speak = not model.reduced or _reduced_audio_safe(app, question)
    audio = app._learning_answer_audio_text(question) if can_speak else ""
    playback, group = answer_cue(question, audio, result=None if model.reduced else model.result)
    speaker, sentence = app._learning_answer_speakers(question, playback, visible=visible)
    if model.reduced:
        body = app.screen(model.page, model.title,
                          *answer_pages.feedback_page(model, answer=None, speaker=speaker, near_miss=None, notes=(),
                                                      on_action=on_result_action, sentence=sentence),
                          subtitle=progress)
        mounted = practice_page_guard(app, model.page, body)
        if can_speak:
            autoplay_answer(app, playback.keyword, ("learning", question["id"]))
        return
    generation = 0
    display_experience = None

    def on_cover(value):
        nonlocal covered, generation
        if not mounted or not mounted() or answer_session(app) is not session:
            return
        covered = value
        generation += 1
        if display_experience:
            display_experience(value)
        stop_playback(app)

    from .reading_alignment import accepted_reading
    if speaker and playback.keyword != audio and accepted_reading(question, model.result):
        def reference_play(_widget):
            if visible():
                app.speak_text(audio)
        answer = app._learning_answer_control(model, speaker, reference_play=reference_play)
    else:
        answer = app._learning_answer_control(model, speaker)
    near_miss = app._learning_near_miss_block(model)
    notes = app._learning_feedback_notes(question)
    entered_speaker = None
    listen_recall = None
    review = None
    replays = ()
    chunks = None
    if speaker is not None and getattr(app.platform, "tts_ready", False):
        from .question_support import course_replay_segments, entered_reading_utterance, marked_recall_audio
        from . import reviewed_audio
        from .pitch_accent import morae

        def same_result():
            return mounted and mounted() and answer_session(app) is session

        def active():
            return same_result() and getattr(app.platform, "tts_ready", False)

        def current():
            return not covered and active()

        def playback_guard():
            started = generation
            return lambda: started == generation and current()

        def segment_player(part):
            def replay(_widget):
                if current():
                    app.speak_text(part)
            return replay

        can_replay = callable(getattr(app.platform, "play", None))
        if can_replay and question.get("requires_audio"):
            review = build_listening_review(question, model.result)
        if can_replay and (review or model.meaning_recheck and model.meaning_recheck.focus in (
                "听词", "听句", "听音选词")):
            from .answer_autoplay import schedule_manual_audio

            def listen_recall(visible, complete, *, part=None):
                if not covered or not active() or not visible():
                    if visible():
                        complete(False)
                    return
                stop_playback(app)
                serial = app._audio_serial

                def owns_replay():
                    # Losing the player is a retryable failure on this page, not a navigation.
                    return serial == app._audio_serial and covered and same_result() and visible()

                async def replay_stimulus():
                    if not owns_replay():
                        return
                    if not getattr(app.platform, "tts_ready", False):
                        complete(False)
                        return
                    try:
                        await app.platform.play(part if part is not None else question["audio_text"])
                    except Exception:
                        if owns_replay():
                            complete(False)
                    else:
                        if owns_replay():
                            complete(bool(getattr(app.platform, "tts_ready", False)))

                schedule_manual_audio(app, replay_stimulus(), failed=lambda: complete(False))
        elif (model.meaning_recheck or model.spelling_recheck) and (word := marked_recall_audio(question, audio)):
            def listen_recall(visible):
                def playing():
                    return covered and active() and visible()

                if playing():
                    app.speak_reviewed_parts((word,), (), current=playing)

        heard_word = model.meaning_recheck and model.meaning_recheck.focus == "听音选词"
        if heard_word:
            from .question_support import selected_word_utterance
            entered = selected_word_utterance(model.meaning_recheck, model.result, audio)
        elif model.spelling_recheck:
            from .question_support import selected_spelling_utterance
            entered = selected_spelling_utterance(question, model.result, audio)
        else:
            entered = entered_reading_utterance(question, model.result, standard=audio)
        if entered and audio and (heard_word or model.spelling_recheck or audio == question.get("answer")):
            def compare(_widget):
                _compare_readings(app, entered, audio, playback_guard())

            entered_speaker = app._learning_entered_reading_speaker(
                segment_player(entered), compare, selected=question.get("input_mode") == "choice",
                lesson_reading=question.get("kind") == "vocab_recall")
        replays = tuple(segment_player(part) for part in course_replay_segments(question, audio))
        try:
            row = reviewed_audio.find_row(question, audio)
        except (KeyError, ValueError, TypeError, OSError, sqlite3.Error) as exc:
            _record_error("learning_audio", "segments", exc)
            row = None
        if row:
            parts, pauses = tuple(row["parts"]), tuple(row["pause_ms"])

            def together(_widget):
                if current():
                    app.speak_reviewed_parts(parts, pauses, current=playback_guard())

            def recall_audio(index, shown):
                started = generation

                def playing():
                    return started == generation and covered and active() and shown()

                if not playing():
                    return False
                sounds, breaks = (parts, pauses) if index is None else ((parts[index],), ())
                app.speak_reviewed_parts(sounds, breaks, current=playing)
                return True

            chunks = (row["target"], tuple(("・".join(morae(p)), segment_player(p)) for p in parts),
                      together, recall_audio)
    def open_check(question_id, checked):
        if visible():
            app.show_learning_reading_recheck(question_id, on_checked=checked)

    rows = answer_pages.feedback_page(model, answer=answer, speaker=speaker, near_miss=near_miss, notes=notes,
                                      spoken_group=f"{group}・{playback.keyword}" if group else "",
                                      listening_review=review,
                                      on_recheck=open_check, sentence=sentence,
                                      on_action=on_result_action, entered_speaker=entered_speaker,
                                      replays=replays, chunks=chunks, listen_recall=listen_recall, on_cover=on_cover)
    from .practice_round import operation_sample
    sample = operation_sample(app.store)
    if sample and (options := sample.experience_options(question["id"])):
        from .course_line.ui.operation_experience import operation_experience

        def save_experience(value):
            return (operation_sample(app.store) is sample
                    and sample.note_experience(question["id"], value))

        def guidance(selected):
            from .course_operation_group import OPERATION_LABELS
            from .question_control_help import control_help, instruction_view

            if not sample.experience_options(question["id"]):
                return ""
            operation = sample.pending[2]
            if selected == "切换费力":
                first, second = OPERATION_LABELS.get(sample.previous[1]), OPERATION_LABELS.get(operation)
                return f"上题是{first}，本题改成{second}。" if first and second else ""
            return control_help(question, instruction_view(question)[0]) or {
                "choice": "选一个答案，点选后直接提交。",
                "listen_choice": "先听完，再点选一个答案。想再听一遍可以重听。",
                "word_reading": "只写题目要求的假名读音，无需抄整句。",
                "fill_gap": "只写空缺处，前后给出的文字不用再写。",
                "write_sentence": "写出完整的句子，保留题目要求的语体。",
                "reorder": "按顺序点词块，排好后再提交。",
                "multi_cloze": "按编号逐处填写，填完再提交。",
            }.get(operation, "")

        panel, display_experience = operation_experience(options, sample.experience, save_experience, visible,
                                                       guidance=guidance)
        rows.append(panel)
    body = app.screen(model.page, model.title, *rows, subtitle=progress)
    mounted = practice_page_guard(app, model.page, body)
    autoplay_answer(app, playback.keyword, ("learning", question["id"]))


def sentence_history_lookup(app, question):
    """Bind optional evidence to this result, never to a subsequent page or profile."""
    import sqlite3
    from .course_line.sentence_history import KINDS, compare

    session = answer_session(app)
    if (question.get("kind") not in KINDS or not question.get("audio_text")
            or session.question is not question or session.feedback_view[0] != question.get("id")):
        return None
    store = app.store

    def lookup():
        if (app.page != answer_display.DETAIL_PAGE or app.store is not store
                or answer_session(app) is not session):
            return None
        try:
            from .materials.clips import ClipDeck
            quotes = (c.text for c in ClipDeck(store).items() if not c.reading and not c.gloss)
            match, = compare(store.queries, (question,), exclude_id=question["id"], personal_quotes=quotes)
        except (sqlite3.Error, ValueError) as exc:
            raise ValueError("暂时无法核对，请稍后再试。") from exc
        return match.lines()

    return lookup


def show_reading_recheck(app, question_id, *, on_checked=None):
    """Open a retained detail view. The original result remains awaiting its action."""
    from .course_line import reading_recheck
    from .course_line.ui.answer_pages import reading_recheck_page
    from .draft_debounce import is_database_locked

    session = answer_session(app)
    if (app.page != answer_display.FEEDBACK_PAGE or (session.question or {}).get("id") != question_id
            or session.feedback_view[0] != question_id):
        return
    store, learning = app.store, app.learning_store
    try:
        answering = service(app)
        system_japanese = answering.system_japanese()
        check = reading_recheck.start(store, learning, question_id, writing=answering.writing_enabled(),
                                       system_japanese=system_japanese)
    except ValueError as exc:
        app.alert(str(exc))
        return
    except Exception as exc:
        if not is_database_locked(exc):
            raise
        app.alert("数据库正忙，请稍后再试。")
        return
    if check is None:
        app.alert("这个词暂时没有可用的读音短练。")
        return
    from .extra_practice_runtime import practice_page_guard
    mounted = None

    def active():
        return bool(mounted and mounted() and answer_session(app) is session)

    def on_submit(question, answer, *, self_report=None):
        nonlocal check
        if not active() or check.question is not question or check.answered is not None:
            return None
        try:
            result = reading_recheck.submit(store, learning, check, answer, self_report=self_report)
        except Exception as exc:
            if not is_database_locked(exc):
                raise
            raise ValueError("数据库正忙，请稍后再核对。") from exc
        if result is None:
            raise ValueError("本题当前无法核验，请返回答题结果。")
        check = result
        if on_checked is not None and active():
            on_checked(check.self_report)
        return result

    def on_recognition(report):
        nonlocal check
        next_mode = reading_recheck.switch_to_recognition(check) if active() else None
        if next_mode is not None:
            # Commit the replacement before retiring the editable field.
            try:
                saved = reading_recheck.save_draft(store, next_mode, "", None, report)
            except Exception as exc:
                if not is_database_locked(exc):
                    raise
                saved = False
            if not saved:
                return None
            check = next_mode
        return next_mode

    def on_draft(question, text, script, report):
        if not active() or check.question is not question or check.answered is not None:
            return False
        try:
            return reading_recheck.save_draft(store, check, text, script, report)
        except Exception as exc:
            if not is_database_locked(exc):
                raise
            return False

    def on_play(result, entered):
        if (active() and check is result and check.answered is not None
                and getattr(app.platform, "tts_ready", False)):
            text = check.entered_audio if entered else check.standard_audio
            if text:
                app.speak_text(text)

    def on_compare(result, visible):
        def current():
            return (visible() and check is result and getattr(app.platform, "tts_ready", False))

        _compare_readings(app, result.entered_audio, result.standard_audio, current)

    def on_hide_audio():
        if active():
            stop_playback(app)

    body = app.screen(answer_display.DETAIL_PAGE, "读音短练",
               *reading_recheck_page(check, compose=app._reading_recheck_composer,
                                     on_submit=on_submit, on_recognition=on_recognition, on_draft=on_draft,
                                     on_play=on_play if getattr(app.platform, "tts_ready", False) else None,
                                     on_compare=on_compare, on_hide_audio=on_hide_audio,
                                     on_return=app.go_back, active=active, system_japanese=system_japanese))
    mounted = practice_page_guard(app, answer_display.DETAIL_PAGE, body)


def admit_urgent_followup(app, question, *, item=None) -> bool:
    """Queue and admit an urgent follow-up into an active sealed round (intraday short step or failed probe).

    Unrelated late additions stay excluded from the sealed round; only the
    ability just finalized or declined here is replenished and inserted in its
    proper priority slot so short steps (+1m/+5.5m/+10m) and failed-probe
    explanations re-enter promptly instead of waiting for the round to drain.
    """
    from datetime import datetime, timedelta
    import json
    from . import practice_round
    if (not question or question.get("day0_practice")
            or not practice_round.sealed(app.store) or practice_round.finished(app.store)):
        return False
    cid, ability = question.get("target_id"), question.get("ability")
    if not cid or not ability:
        return False
    unit = app.learning_store.get_unit(cid, ability)
    if unit is None:
        return False
    cross_priority = None
    state = unit.get("scheduler_state")
    if state is None and unit.get("scheduler_state_json"):
        state = json.loads(unit["scheduler_state_json"])
    if isinstance(state, dict) and state.get("state") in (1, 3) and unit.get("due_at_utc") and state.get("last_review"):
        due_dt = datetime.fromisoformat(unit["due_at_utc"])
        last_dt = datetime.fromisoformat(state["last_review"])
        if timedelta(0) <= due_dt - last_dt < timedelta(days=1):
            from .review_dispatch import review_priority, reviews_today
            day_start, counts = reviews_today(app.store, due_dt, course=True)
            cross_priority = review_priority(unit, due=unit["due_at_utc"], now=due_dt, day_start=day_start,
                                             reviewed_today=counts.get(unit["unit_id"], 0))
    from .study_goal import failed_audio
    if cross_priority is None and failed_audio(app.store, question):
        # Admission is not permission to serve. The stored retry floor still applies.
        from .review_dispatch import review_priority
        cross_priority = review_priority(unit)
    if cross_priority is None:
        scope = app.learning_store.ability_instruction_scope(cid, ability)
        scope_item = app.learning_store.instruction_item(cid, scope)
        profile = (scope_item or {}).get("checkpoint", {}).get("initial_familiarity") or {}
        if scope_item and scope_item.get("stage") == "intro" and profile.get("diagnostic_state") == "needs_teaching":
            cross_priority = (4, -1) if _fair_new(app) else (5, -1)
    if cross_priority is None:
        return False
    lesson = item or app.learning_store.get_item(cid)
    if lesson is None:
        return False
    app._queue_learning_questions(lesson, early_ability=ability)
    qid = app.store.queries.first_pending_question_id(unit["unit_id"])
    if not qid:
        return False
    return practice_round.admit_course_question(app.store, qid, cross_priority)


def _is_lesson_probing(app, question):
    cid = question.get("target_id") if isinstance(question, dict) else None
    if not cid or question.get("day0_practice"):
        return False
    from .learning_probe import LessonView
    try:
        return bool(LessonView(app.learning_store, cid).probing)
    except Exception:
        return False


def _probe_again_explanation_item(app, session, rating, *, was_probing=False):
    """When an unassisted right answer during probing is rated 'again' (1), expose explanation and return its item."""
    question = session.question
    if rating != "again" or not question or question.get("day0_practice"):
        return None
    qid = question.get("id")
    view = session.feedback_view
    result = view[1] if view and view[0] == qid and isinstance(view[1], dict) else None
    if result is None and qid:
        stored = app.learning_store.get_question(qid)
        result = (stored or {}).get("result")
    if (not isinstance(result, dict)
            or (result.get("initial_diagnostic") is not True and not was_probing)
            or result.get("outcome") != "correct" or result.get("assisted")
            or result.get("diagnostic_needs_teaching")):
        return None
    cid, ability = question.get("target_id"), question.get("ability")
    if not cid or not ability:
        return None
    scope = app.learning_store.ability_instruction_scope(cid, ability)
    item = app.learning_store.mark_instruction_exposed(cid, instruction_scope=scope, allow_done=True)
    from .assessment_policy import teaching_allowed
    return item if item is not None and teaching_allowed(item, store=app.store) else None


def after_commit(app, origin, advance):
    """Yield before expensive feedback or editor creation, never between grade and save."""
    import asyncio
    from . import backup_runtime
    from .continue_runtime import continue_state
    from .draft_debounce import call_later_awake

    token = getattr(app, "_page_token", None)
    if (token is None or getattr(getattr(app, "_native_ui", None), "host", None) is None
            or getattr(app, "page", None) != origin):
        return advance()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return advance()
    store = app.store
    state = continue_state(app)
    state.committed_page = token

    def resume():
        if state.committed_page != token:
            return
        state.committed_page = None
        if (app.store is store and app.page == origin and app._page_token == token
                and not backup_runtime.is_closing(app) and not backup_runtime.is_busy(app)):
            advance()

    # A native tap can arrive while Toga's cooperative loop is asleep.
    # No repaint is queued on a committed page, so wake the loop ourselves.
    try:
        call_later_awake(loop, 0.008, resume)
    except RuntimeError:
        # A failed wake must not strand a saved answer behind the tap guard.
        # resume is idempotent even if the timer was already registered.
        resume()


def rate(app, rating, *, pause_retry=False):
    """Finish the question on the result page with ``rating``, queue what its lesson needs next and hand the
    line back; a locked database only says so."""
    from .day0_practice import is_day0_question
    from .continue_runtime import continue_state
    state = continue_state(app)
    if state.committed_page is not None and state.committed_page == getattr(app, "_page_token", None):
        return
    session = answer_session(app)
    if is_day0_question(session.question):
        if study_path_available(app):
            app.continue_study_path(_checkpoint_saved=True)
        else:
            app.continue_learning()
        return
    rated = service(app).rate(session, rating, **({"pause_retry": True} if pause_retry else {}))
    if isinstance(rated, Refused):
        app.alert(rated.message)
        return
    if isinstance(rated, Busy):
        app.alert(answer_display.BUSY_RATING)
        return
    from .practice_round import operation_group, operation_sample, word_intake_history
    intake = word_intake_history(app.store)
    if intake is not None:
        intake.last_rated_word = (rated.item["id"] if rated.item and rated.item.get("family") == "word"
                                  and not session.question.get("guided") else None)
    sample = operation_sample(app.store)
    if sample is not None:
        qid = session.question["id"]
        view = session.feedback_view
        result = view[1] if view and view[0] == qid and not session.question.get("guided") else None
        from .bridge_evidence import observe
        observe(app.store, sample, session.question, result)
        sample.complete(qid, result=result, rating=RATING_NUMBERS.get(rating))
    grouping = operation_group(app.store)
    if grouping is not None:
        grouping.complete(session.question["id"])
    from .extra_practice_runtime import early_queue
    app._queue_learning_questions(rated.item, **early_queue(app, session.question))
    admit_urgent_followup(app, session.question, item=rated.item)
    from . import study_goal
    if study_goal.rated(app, session.question):
        return
    if study_path_available(app):
        app.continue_study_path(_checkpoint_saved=True)
    else:
        app.continue_learning()


def run_answer_action(app, action, widget=None):
    """Make the call a button of the result pages stands for (AnswerAction's docstring)."""
    kind = action.kind
    if kind is AnswerActionKind.RATE:
        return app.finish_learning_question(action.rating, question_id=action.question_id,
                                            **({"pause_retry": True} if action.pause_retry else {}))
    if kind is AnswerActionKind.TUTOR:
        return app.open_tutor_question(source="learning", question_id=action.question_id, after_answer=True)
    if kind is AnswerActionKind.DETAIL:
        return app.learning_feedback_detail()
    if kind is AnswerActionKind.BACK:
        return app.go_back(widget)
    if kind is AnswerActionKind.RECHECK_READING:
        return app.show_learning_reading_recheck(action.question_id)
    raise ValueError(f"unknown answer action {action!r}")

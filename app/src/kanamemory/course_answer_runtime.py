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

from dataclasses import replace

from .answer_autoplay import autoplay_answer
from .draft_notice_runtime import notices
from .course_line import answer_display
from .course_line.answer import CourseAnswering
from .course_line.answer_model import AnswerActionKind, AnswerSession, Busy, OpenAnswered, OpenCancelled, Refused
from .new_dispatch import study_path_available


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


def instruction_tracker(app, question_id):
    """Bind the displayed button to this sitting only, never to a replacement round."""
    from .practice_round import operation_sample
    sample = operation_sample(app.store)
    if sample is None or not sample.pending or sample.pending[0] != question_id:
        return None
    return lambda opened: sample.note_instruction(question_id, opened)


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
    return True


def assist(app) -> bool:
    """An aid is about to be shown (the teaching reference, the card, the answer): the draft is marked assisted
    and saved before anything is shown."""
    previous = answer_session(app)
    if not previous.question or previous.feedback_view[0] == previous.question["id"]:
        return False
    try:
        session = service(app).save_assistance(previous)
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


def submit(app, answer, *, revealed):
    """Submit ``answer`` (as the answer field prepared it) for the question on the page. Returns the text to
    show under the answer controls when the answer was not taken or could not be saved; None once it is
    recorded and its result page is shown. Playing speech stops between the judgment and the record."""
    answering = service(app)
    graded = answering.grade(answer_session(app), answer, revealed=revealed)
    if isinstance(graded, Refused):
        return graded.message
    app.platform.stop()
    recorded = answering.record(answer_session(app), answer, graded)
    if isinstance(recorded, Busy):
        return answer_display.BUSY_SUBMIT
    app.show_learning_feedback(recorded.result)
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


def show_feedback(app, result):
    """The result page of ``result`` for the question on the page; afterwards the answer is played once
    (on probe-first reduced pages, only when audio cannot spoil a pending reading probe)."""
    from .course_line.ui import answer_pages
    from .extra_practice_runtime import practice_page_guard
    from .home_runtime import practice_progress_subtitle
    session, model = service(app).feedback(answer_session(app), result)
    set_session(app, session)
    progress = practice_progress_subtitle(app)
    mounted = None
    covered = False

    def visible():
        return bool(not covered and mounted and mounted() and answer_session(app) is session)

    def on_result_action(action, widget=None):
        if visible():
            return run_answer_action(app, action, widget)

    if model.reduced:
        question = model.question
        can_speak = _reduced_audio_safe(app, question)
        speaker = app._learning_answer_speaker(question, visible=visible) if can_speak else None
        body = app.screen(model.page, model.title,
                          *answer_pages.feedback_page(model, answer=None, speaker=speaker, near_miss=None, notes=(),
                                                      on_action=on_result_action),
                          subtitle=progress)
        mounted = practice_page_guard(app, model.page, body)
        if can_speak:
            autoplay_answer(app, app._learning_answer_audio_text(question), ("learning", question["id"]))
        return
    question = model.question
    generation = 0

    def on_cover(value):
        nonlocal covered, generation
        if not mounted or not mounted() or answer_session(app) is not session:
            return
        covered = value
        generation += 1
        advance_audio_serial(app)
        app.platform.stop()

    speaker = app._learning_answer_speaker(question, visible=visible)
    answer = app._learning_answer_control(model, speaker)
    near_miss = app._learning_near_miss_block(model)
    notes = app._learning_feedback_notes(question)
    audio = app._learning_answer_audio_text(question)
    entered_speaker = None
    listen_recall = None
    replays = ()
    chunks = None
    if speaker is not None and getattr(app.platform, "tts_ready", False):
        from .question_support import course_replay_segments, entered_reading_utterance, marked_recall_audio
        from . import reviewed_audio
        from .pitch_accent import morae

        def active():
            return (mounted and mounted() and answer_session(app) is session
                    and getattr(app.platform, "tts_ready", False))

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

        if (model.meaning_recheck or model.spelling_recheck) and (word := marked_recall_audio(question, audio)):
            def listen_recall(visible):
                def playing():
                    return covered and active() and visible()

                if playing():
                    app.speak_reviewed_parts((word,), (), current=playing)

        if model.spelling_recheck:
            from .question_support import selected_spelling_utterance
            entered = selected_spelling_utterance(question, model.result, audio)
        else:
            entered = entered_reading_utterance(question, model.result, standard=audio)
        if entered and audio and (model.spelling_recheck or audio == question.get("answer")):
            def compare(_widget):
                _compare_readings(app, entered, audio, playback_guard())

            entered_speaker = app._learning_entered_reading_speaker(
                segment_player(entered), compare, selected=question.get("input_mode") == "choice",
                lesson_reading=question.get("kind") == "vocab_recall")
        replays = tuple(segment_player(part) for part in course_replay_segments(question, audio))
        try:
            row = reviewed_audio.find_row(question, audio)
        except (KeyError, ValueError) as exc:
            _record_error("learning_audio", "segments", exc)
            row = None
        if row:
            parts, pauses = tuple(row["parts"]), tuple(row["pause_ms"])

            def together(_widget):
                if current():
                    app.speak_reviewed_parts(parts, pauses, current=playback_guard())

            chunks = (row["target"], tuple(("・".join(morae(p)), segment_player(p)) for p in parts), together)
    def open_check(question_id, checked):
        if visible():
            app.show_learning_reading_recheck(question_id, on_checked=checked)

    rows = answer_pages.feedback_page(model, answer=answer, speaker=speaker, near_miss=near_miss, notes=notes,
                                      on_recheck=open_check,
                                      on_action=on_result_action, entered_speaker=entered_speaker,
                                      replays=replays, chunks=chunks, listen_recall=listen_recall, on_cover=on_cover)
    body = app.screen(model.page, model.title, *rows, subtitle=progress)
    mounted = practice_page_guard(app, model.page, body)
    autoplay_answer(app, audio, ("learning", question["id"]))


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
    page_token = None

    def active():
        return (app.store is store and app._page_token == page_token
                and app.page == answer_display.DETAIL_PAGE and answer_session(app) is session)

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

    def on_recognition():
        nonlocal check
        next_mode = reading_recheck.switch_to_recognition(check) if active() else None
        if next_mode is not None:
            check = next_mode
        return next_mode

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
            advance_audio_serial(app)
            app.platform.stop()

    app.screen(answer_display.DETAIL_PAGE, "读音短练",
               *reading_recheck_page(check, compose=app._reading_recheck_composer,
                                     on_submit=on_submit, on_recognition=on_recognition,
                                     on_play=on_play if getattr(app.platform, "tts_ready", False) else None,
                                     on_compare=on_compare, on_hide_audio=on_hide_audio,
                                     on_return=app.go_back, active=active, system_japanese=system_japanese))
    page_token = app._page_token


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


def rate(app, rating):
    """Finish the question on the result page with ``rating``, queue what its lesson needs next and hand the
    line back; a locked database only says so."""
    from .day0_practice import is_day0_question
    session = answer_session(app)
    if is_day0_question(session.question):
        if study_path_available(app):
            app.continue_study_path(_checkpoint_saved=True)
        else:
            app.continue_learning()
        return
    rated = service(app).rate(session, rating)
    if isinstance(rated, Busy):
        app.alert(answer_display.BUSY_RATING)
        return
    from .practice_round import operation_group, operation_sample
    sample = operation_sample(app.store)
    if sample is not None:
        qid = session.question["id"]
        view = session.feedback_view
        result = view[1] if view and view[0] == qid and not session.question.get("guided") else None
        sample.complete(qid, result=result)
    grouping = operation_group(app.store)
    if grouping is not None:
        grouping.complete(session.question["id"])
    from .extra_practice_runtime import early_queue
    app._queue_learning_questions(rated.item, **early_queue(app, session.question))
    admit_urgent_followup(app, session.question, item=rated.item)
    if study_path_available(app):
        app.continue_study_path(_checkpoint_saved=True)
    else:
        app.continue_learning()


def run_answer_action(app, action, widget=None):
    """Make the call a button of the result pages stands for (AnswerAction's docstring)."""
    kind = action.kind
    if kind is AnswerActionKind.RATE:
        return app.finish_learning_question(action.rating, question_id=action.question_id)
    if kind is AnswerActionKind.TUTOR:
        return app.open_tutor_question(source="learning", question_id=action.question_id, after_answer=True)
    if kind is AnswerActionKind.DETAIL:
        return app.learning_feedback_detail()
    if kind is AnswerActionKind.BACK:
        return app.go_back(widget)
    if kind is AnswerActionKind.RECHECK_READING:
        return app.show_learning_reading_recheck(action.question_id)
    raise ValueError(f"unknown answer action {action!r}")

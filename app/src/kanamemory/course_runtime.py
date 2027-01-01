"""The course line (课程学习) on the app side: it decides the next course step, then performs it.

decide_course prepares the round and the queue (begin, the heard-word
admission, the prerequisite rows, the missing questions), checks the head the
continue action handed in, reads the learner's next head, exchanges withdrawn
task forms, seals the round, remembers the head on the app and returns one
course step (course_line.model) without drawing anything. perform_course makes
the one call that step stands for: one of the line's own six pages
(course_line.ui.line_pages), the batch introduction, the diagnostic line, a
teaching step or a question; the pages' buttons hand their CourseAction to
run_course_action, which makes the call when the button is pressed.
continue_learning calls both inside its own body, so the continue action's
read context and continue_learning's navigation window stay open around both.

This module reads the app object and imports neither Toga nor the control
components nor the app module: every app method is looked up on the app
object at the moment of the call. Module globals that tests reach through
tests/support/course_support.py: decide_course. Imports made at call time
stay at call time, so their own patch targets keep working.
"""
from __future__ import annotations

from datetime import datetime

from .answer_input import needs_text
from .course_line import display
from .course_line.model import (PAUSED_ALL_KINDS, PAUSED_DISABLED, PAUSED_NO_HEAD, PAUSED_NO_QUESTIONS, Ask, Batch,
                                CourseActionKind, Diagnostic, Done, LibraryOff, MaterialBlocked, Paused, Prerequisite,
                                Teach, Wait)
from .study_path_runtime import skipped_teaching_ids


def short_wait(due) -> bool:
    """Whether ``due`` (ISO or datetime) lies ahead by less than the exposure guard's length."""
    if not due:
        return False
    from .domain import utc_now
    from .learning_store import RETRIEVAL_DELAY_SECONDS
    instant = datetime.fromisoformat(due) if isinstance(due, str) else due
    return 0 < (instant - utc_now()).total_seconds() < RETRIEVAL_DELAY_SECONDS


def _unavailable_course(app, enabled, counts, *, missing_head=False):
    if not enabled and not app._saved_learning_kinds():
        return Paused(PAUSED_ALL_KINDS, display.PAUSED_ALL_KINDS_TEXT)
    if enabled and app.learning_store.non_typing_only():
        return Paused(PAUSED_NO_QUESTIONS, display.PAUSED_NON_TYPING_TEXT)
    if enabled and counts.get("unavailable_content") and not counts.get("disabled"):
        return Paused(PAUSED_NO_QUESTIONS, display.PAUSED_NO_QUESTIONS_TEXT)
    if missing_head:
        return Paused(PAUSED_NO_HEAD, display.PAUSED_NO_HEAD_TEXT)
    return Paused(PAUSED_DISABLED, display.PAUSED_DISABLED_TEXT)


def _operation_head_still_eligible(app, selected, question, enabled_kinds):
    """Recheck the selected trial question before it becomes the live page."""
    from .course_operation_group import device_inputs, enabled, review
    from .practice_round import operation_group
    group = operation_group(app.store)
    if (group is None or question.get("status") != "pending"
            or question.get("kind") not in enabled_kinds
            or selected.get("operation_group_token") != group.preview_token(app.store)):
        return False
    content = selected["content"]
    cid = content["id"]
    if cid in app.learning_store.availability().unavailable_ids:
        return False
    unit = app.learning_store.get_unit(cid, question.get("ability"))
    audio_ready, system_japanese = device_inputs(app)
    resume = group.pending if selected.get("operation_group_resume") else None
    if not enabled(app.store) and (resume is None or resume.question_id != question["id"]):
        return False
    return review(
        {**selected, "question": question, "draft": question.get("draft"), "result": question.get("result"),
         "content": {**content, "units": [unit]}},
        resume=resume, audio_ready=audio_ready, system_japanese=system_japanese,
    ) is not None


def decide_course(app, *, restart_finished, selected_current=None, projection=None, selection=None):
    """Prepare the round and the queue and settle on the learner's next course step; returns it (a CourseStep).

    ``restart_finished``: a press restarts a finished round. ``selected_current``: the head the continue
    action protected or promoted (checked again here). ``projection``: the continue action's read context
    (reused only while nothing was written; None: read live). Draws nothing and arms no timer; the round's
    writes, the remembered head and the batch route's check are made here.
    """
    from .practice_round import begin, seal, mark_finished, sealed
    from . import scheduler_explain
    explanation = scheduler_explain.take(app)
    begin(app.store, restart_finished=restart_finished)
    # Sealed before this action: the queueing below adds nothing.
    sealed_before = sealed(app.store)
    enabled = app.learning_preferences()["enabled"]
    from .learning_questions import WORD_LISTENING_KINDS
    if WORD_LISTENING_KINDS.intersection(enabled):
        app.learning_store.admit_word_listening(enabled_kinds=enabled)
    app.learning_store.ensure_prerequisites()
    # A sealed round queues nothing (_queue_learning_questions returns at once), so the
    # read of the lessons that lack a question is skipped on every later page of the round.
    if not sealed_before:
        app._queue_missing_learning_questions()
    from .new_dispatch import enabled as fair_enabled
    selected = selected_current
    grouped_scope = (selected or {}).get("operation_group_scope")
    scope = {} if grouped_scope is None else {"scope_content_ids": grouped_scope}
    grouped = bool(selected and selected.get("operation_group_anchor_id"))
    day0_selected = bool(selected and selected.get("day0_practice"))
    if day0_selected and (selected.get("type") != "question" or not (selected.get("question") or {}).get("id")
                          or not selected.get("content", {}).get("id")):
        selected = None
    if selected and selected.get('question'):
        # Trial and Day-0 paths publish the freshly read question payload. An
        # ordinary protected head just needs liveness and input capability.
        fresh = app.learning_store.get_question(selected['question']['id'],
            _assessed=bool(day0_selected or grouped or selected.get("intake_step")))
        if not fresh or fresh.get('status') == 'superseded':
            selected = None
        elif fresh.get("result") is None and needs_text(fresh) and app.learning_store.non_typing_only():
            selected = None
        elif day0_selected:
            from .answer_input import available, system_japanese_enabled
            cid = selected["content"]["id"]
            if (fresh.get("status") != "pending" or fresh.get("result") is not None
                    or fresh.get("target_id", cid) != cid or fresh.get("kind") not in enabled
                    or cid in app.learning_store.availability().unavailable_ids
                    or (needs_text(fresh) and not available(fresh, system_japanese=system_japanese_enabled(app.store)))):
                selected = None
            else:
                selected = {**selected, "question": fresh, "draft": fresh.get("draft"), "result": fresh.get("result")}
        elif selected.get("intake_step"):
            from .adaptive_word_intake import SHORT, setting, short_word
            from .practice_round import current_intake_override, word_intake_history
            local = current_intake_override(app.store)
            history = word_intake_history(app.store)
            mode = SHORT if local and local[1] else setting(app.store)
            token = (local, mode, history.last_rated_word if history else None)
            cid = selected["content"]["id"]
            unit = app.learning_store.get_unit(cid, fresh.get("ability"))
            checked = {**selected, "question": fresh, "draft": fresh.get("draft"), "result": fresh.get("result"),
                       "content": {**selected["content"], "units": [unit]}}
            if (selected["intake_step"] != token or fresh.get("status") != "pending"
                    or fresh.get("kind") not in enabled or short_word(checked) != cid
                    or cid in app.learning_store.availability().unavailable_ids):
                projection = None
                selected = None
            else:
                selected = {**selected, "question": fresh}
        elif grouped:
            if _operation_head_still_eligible(app, selected, fresh, enabled):
                selected = {**selected, "question": fresh, "draft": fresh.get("draft"), "result": fresh.get("result")}
            else:
                selected = None
    selected_id = (selected or {}).get("content", {}).get("id")
    if (selected_id and selected.get('question') and not selected['question'].get('result')
            and app.learning_store.content_question_blocked(selected['content'], selected['question'])):
        selected = None
        selected_id = None
    if (selected_id
            and app.learning_store.prerequisite_status(selected_id, selected["content"].get("instruction_scope"))["blocked"]):
        selected = None
    if selected and selected.get("type") == "instruction":
        checkpoint = selected.get("content", {}).get("checkpoint", {})
        frozen_guide = checkpoint.get("guide_question", {})
        if frozen_guide.get("practice") and frozen_guide.get("kind") not in enabled:
            selected = None
    # projection: continue_study_path's read context for this same action
    # (reused only while nothing was written); standalone calls read live.
    if (grouped or day0_selected or (selected_current or {}).get("intake_step")) and selected is None:
        # A stale preview cannot carry its old focus or cached head into a different round.
        projection = None
        scope = {}
    shared = {} if projection is None else {"projection": projection}
    skipped = skipped_teaching_ids(app)
    if skipped and selected and selected.get("type") == "instruction" and selected_id in skipped:
        selected = None
    if selected_current is not None and selected is None:
        explanation = None
    current = selected or app.learning_store.current(enabled, fair_new=fair_enabled(app),
                                                     **({"skip_teaching_ids": skipped} if skipped else {}),
                                                     **shared, **scope)
    if selected_current is None and current and not current.get("input_recovery"):
        from .practice_round import opening_due, record_opening
        from .arrangement.model import Orientation
        from .arrangement.services.preferences import ArrangementPreferences
        from .first_teaching_dispatch import free_opening, opening_lesson
        from .explicit_learning_start import active as explicit_start
        if opening_due(app.store) and getattr(app.store, "practice_lane", "main") == "main":
            intent = explicit_start(app.store)
            free = free_opening(current, current.get("dispatch_priority", (0,)), intent=intent)
            record_opening(app.store, free=free)
        else:
            free = False
        from .study_goal import opening_review, review_selection
        if free and opening_review(current, current.get("dispatch_priority"), intent=intent):
            breadth = ArrangementPreferences(app.store).orientation() is Orientation.BREADTH
            selection = review_selection(current, breadth)
        elif free and ArrangementPreferences(app.store).orientation() is Orientation.BREADTH:
            from .domain import _utc
            first = opening_lesson(app.store, app.learning_store, enabled_kinds=enabled,
                                   kana_kinds=(), now=_utc(None), projection=projection, skipped=skipped,
                                   intent=intent)
            if first is not None:
                current = first[1]
                if not intent and current.get("type") == "instruction":
                    selection = current["question"]["id"], "opening"
    # A withdrawn task form or an unstarted, unassisted retired variant is never shown while a current
    # task can take its place: one the queue pass has not reached (its time budget, a round sealed earlier)
    # is exchanged here. One that already has a started draft, help/reveal, or cannot be exchanged stays.
    from .learning_questions import retired_queued_question, withdrawn_task
    from .learning_replacement import untouched_queued_draft
    exchanged = set()
    pending_exchange = False
    while True:
        q = current.get("question") if current and current.get("type") == "question" else None
        needs_exchange = bool(
            q is not None and not current.get("result")
            and untouched_queued_draft(current.get("draft", {}))
            and (withdrawn_task(q) or retired_queued_question(current.get("content"), q))
        )
        if not needs_exchange:
            break
        # Recheck even the last reselected head. Yield instead of displaying
        # an unchecked task or recursively starting another dispatch.
        if len(exchanged) >= 8 or q["id"] in exchanged:
            pending_exchange = True
            current = None
            break
        if not app._replace_withdrawn_questions(q["id"]):
            break
        exchanged.add(q["id"])
        explanation = None
        projection, shared = None, {}  # the exchange wrote: the shared read context is no longer current
        current = app.learning_store.current(enabled, fair_new=fair_enabled(app),
                                             **({"skip_teaching_ids": skipped} if skipped else {}), **scope)
    seal(app.store)
    from . import course_teaching_runtime as teaching
    if current and current.get("type") in ("question", "instruction"):
        note = display.queue_note(current, selection, refill=getattr(app.store, "_goal_refilling", False))
        if note:
            current = {**current, "queue_note": note}
    teaching.set_head(app, current)
    from .practice_round import note_course_head
    note_course_head(app.store, None)
    if pending_exchange:
        return Wait(pending_exchange=True)
    if current and current['type'] == 'content_blocked' and current.get('reason') == 'library_disabled':
        return LibraryOff(current.get('counts', {}).get('library_unavailable', 0))
    if current and current['type'] == 'content_blocked':
        return MaterialBlocked(current['question_ids'])
    # 四之二: an open batch resumes from its saved cursor.
    if app.route_intro_batch(current, enabled):
        return Batch()
    # course work a sealed round could not queue is not "题型已关闭";
    # end the round like an empty course lane (the next round queues it).
    left_out = getattr(app, "_sealed_round_left_out", None)
    if (sealed_before and current and current.get("type") == "disabled" and callable(left_out)
            and left_out(current, projection)):
        current = None
        teaching.set_head(app, None)
    elif not current:
        counts = app.learning_store.counts(enabled, **shared)
        if counts.get("disabled") or counts.get("unavailable_content"):
            return _unavailable_course(app, enabled, counts, missing_head=True)
    if not current or current.get("type") in {"empty", "done"}:
        mark_finished(app.store)
        return Done()
    if current["type"] == "disabled":
        return _unavailable_course(app, enabled, current.get("counts", {}))
    if current['type'] == 'diagnostic':
        return Diagnostic(current['episode_id'])
    if current["type"] == "waiting":
        return Wait(current.get("due_at_utc"), adaptive_intake=bool(current.get("adaptive_intake_wait")),
                    difficult_count=current.get("intake_difficult_count", 0),
                    intake_mode=current.get("intake_mode", ""), active_count=current.get("intake_active_count", 0),
                    due_first=bool(current.get("intake_due_first")),
                    initial_recall_wait=bool(current.get("initial_recall_wait")),
                    exposure_wait=bool(current.get("exposure_wait")))
    if current["type"] == "prerequisite":
        # Breadth first: a prerequisite already taught is met, not waiting.
        from .learning_dependencies import TAUGHT
        status = current.get("dependency_status")
        deps = (status or {}).get("dependencies", ())
        taught = tuple(entry["title"] for entry in deps if entry.get("status") == TAUGHT)
        readable = ()
        if any(not entry.get("ready") for entry in deps):
            from .read_only_lessons import for_app as read_only_service
            readable = tuple((entry["id"], entry["title"])
                             for entry in read_only_service(app).unread_prerequisites(status))
        return Prerequisite(current["content"], current.get("due_at_utc"), taught, readable)
    if current["type"] == "instruction":
        if explanation:
            teaching.set_head(app, scheduler_explain.attach(current, explanation))
        return Teach(current["content"])
    if current["type"] == "question":
        note_course_head(app.store, current)
        return Ask(scheduler_explain.attach(current, explanation))
    raise ValueError("Unsupported learning dispatch state")


def run_course_action(app, action, widget=None):
    """Make the call a button of the course line's own pages stands for (CourseAction's docstring)."""
    kind = action.kind
    if kind is CourseActionKind.CHECK_WAIT:
        return app.check_learning_wait(widget)
    if kind is CourseActionKind.OPEN_ONE_WORD:
        return app.continue_study_path(widget, _allow_intake=True)
    if kind is CourseActionKind.NEW_ROUND:
        return app.continue_learning(widget)
    if kind is CourseActionKind.ACKNOWLEDGE_PREREQUISITES:
        app.learning_store.acknowledge_prerequisites(action.content_id, instruction_scope=action.instruction_scope)
        app.continue_added_learning()
        return None
    if kind is CourseActionKind.READ_ONLY_LESSON:
        return app.show_read_only_lesson(action.content_id)
    if kind is CourseActionKind.READ_COURSE_REFERENCE:
        return app.show_course_recovery_reference(action.content_id)
    if kind is CourseActionKind.BROWSE_COURSES:
        return app.show_study_path(widget)
    if kind is CourseActionKind.CONTENT_LIBRARIES:
        return app.show_content_libraries(widget)
    if kind is CourseActionKind.LEARNING_SETTINGS:
        return app.show_learning_settings(widget)
    if kind is CourseActionKind.DEVICE_SETTINGS:
        return app.show_settings(widget)
    if kind is CourseActionKind.HOME:
        return app.leave_learning(widget)
    raise ValueError(f"unknown course page action {action!r}")


def perform_course(app, step):
    """Make the one call ``step`` stands for. None, except for the diagnostic line: its own return value."""
    if isinstance(step, (Ask, Teach, Batch, Diagnostic)) and getattr(app.store, "_goal_refilling", False):
        app.store._goal_refilling = False
    from .course_operation_group import device_inputs, enabled, review
    from .practice_round import operation_group, operation_sample, word_intake_history
    grouping = operation_group(app.store)
    sample = operation_sample(app.store, create=isinstance(step, Ask))
    if sample is not None and not isinstance(step, Ask):
        sample.interrupt()
    if grouping is not None and not (isinstance(step, Ask) and step.current.get("operation_group_anchor_id")):
        grouping.interrupt()
    intake = word_intake_history(app.store)
    if intake is not None:
        if isinstance(step, Teach):
            intake.taught(step.content)
        elif isinstance(step, Ask):
            intake.answered(step.current["question"].get("target_id"))
        elif not isinstance(step, Wait):
            intake.interrupt()
    if isinstance(step, Batch):
        app.show_intro_batch()
        return None
    if isinstance(step, Diagnostic):
        return app.continue_diagnostic(step.episode_id)
    if isinstance(step, Teach):
        from . import course_teaching_runtime as teaching, scheduler_explain
        head = teaching.head(app) or {}
        app.show_learning_instruction(step.content)
        if head.get("content") is step.content and teaching.head(app) is head:
            scheduler_explain.course_opened(app.store, head, head.get("question") or {})
        return None
    if isinstance(step, Ask):
        from .study_goal import open_card
        if getattr(getattr(app, "store", None), "_start_study_goal", False):
            open_card(app, step.current["question"])
        if sample is not None:
            head = step.current
            trial = bool(head.get("operation_group_anchor_id"))
            # Compare only fresh, mature reviews. A resumed or bypassed
            # question breaks adjacency, even when the setting is enabled.
            shown = None
            if (head.get("content") and not head.get("operation_group_resume")
                    and not head.get("draft") and trial == enabled(app.store)):
                audio, system = device_inputs(app)
                shown = review(head, audio_ready=audio, system_japanese=system)
            sample.show(shown, trial, anchor_id=head.get("operation_group_anchor_id"))
        # Most next cards can be shown in the rating frame. A text editor
        # also mounts the keyboard and composition handlers. Yield only then,
        # after the same course head and question have already been chosen.
        if (step.current.get("question") or {}).get("input_mode") in ("text", "typing", "free_text"):
            from .course_answer_runtime import after_commit
            after_commit(app, "learning_feedback", lambda: app.show_learning_question(step.current))
        else:
            app.show_learning_question(step.current)
        if grouping is not None and (anchor := step.current.get("operation_group_anchor_id")):
            resume = grouping.pending if step.current.get("operation_group_resume") else None
            candidate = review(step.current, resume=resume)
            if candidate is not None:
                grouping.show(candidate, anchor)
        return None
    from .course_line.ui import line_pages

    def on_action(action, widget=None):
        return run_course_action(app, action, widget)
    if isinstance(step, LibraryOff):
        libraries = callable(getattr(app, "show_content_libraries", None))
        next_content = app.learning_next_content_controls()
        model = display.library_off_model(step.count, libraries=libraries)
        app.screen(model.page, model.title,
                   *line_pages.library_off_page(model, next_content_rows=next_content, on_action=on_action))
        return None
    if isinstance(step, MaterialBlocked):
        replacement = app._learning_replacement_controls(step.question_ids)
        next_content = app.learning_next_content_controls()
        model = display.material_blocked_model()
        app.screen(model.page, model.title,
                   *line_pages.material_blocked_page(model, replacement_rows=replacement,
                                                     next_content_rows=next_content, on_action=on_action))
        return None
    if isinstance(step, Paused):
        from .extra_practice_runtime import practice_page_guard
        from .material_runtime import course_reader_actions
        from .materials.ui.pages import reader_shortcuts
        if step.reason in {PAUSED_ALL_KINDS, PAUSED_NO_QUESTIONS}:
            from . import course_teaching_runtime as teaching
            reference = teaching.service(app).recovery_reference(teaching.item(app))
            model = display.practice_unavailable_model(step.reason, step.text, reference)
            next_content = ()
            offer_reader = True
        else:
            # A listening-only learner may have chosen just one of the opt-in kinds.
            from .learning_questions import LISTENING_KINDS
            next_content = app.learning_next_content_controls()
            listening = set(app._saved_learning_kinds()).intersection(LISTENING_KINDS)
            voice = bool(listening and listening.isdisjoint(app.learning_preferences()["enabled"]))
            model = display.paused_model(step.text, voice=voice)
            offer_reader = voice
        mounted = None
        actions = course_reader_actions(app, lambda: mounted is not None and mounted()) if offer_reader else ()
        next_content = (*reader_shortcuts(actions), *next_content)
        body = app.screen(model.page, model.title,
                          *line_pages.paused_page(model, next_content_rows=next_content, on_action=on_action))
        if actions:
            mounted = practice_page_guard(app, model.page, body)
        return None
    if isinstance(step, Done):
        from . import study_goal
        if study_goal.drained(app):
            return None
        from .home_runtime import round_end_review_line
        due = round_end_review_line(app)
        next_content = app.learning_next_content_controls()
        model = display.done_model(review_line=due)
        app.screen(model.page, model.title,
                   *line_pages.done_page(model, next_content_rows=next_content, on_action=on_action))
        return None
    if isinstance(step, Wait):
        if step.pending_exchange or step.adaptive_intake:
            from .extra_practice_runtime import extra_button_rows, practice_page_guard
            if step.pending_exchange:
                model = display.exchange_wait_model()
            else:
                model = display.wait_model(app._learning_due_label(step.due), adaptive_intake=True,
                                           difficult_count=step.difficult_count, intake_mode=step.intake_mode,
                                           active_count=step.active_count, due_first=step.due_first)

            def wait_action(action, widget=None):
                if not wait_current():
                    return None
                return on_action(action, widget)
            extra = () if step.pending_exchange else extra_button_rows(app, wait_current=lambda: wait_current())
            rows = line_pages.wait_page(model, next_content_rows=(), extra_rows=extra, on_action=wait_action)
            body = app.screen(model.page, model.title, *rows)
            wait_current = practice_page_guard(app, model.page, body)
            app.arm_learning_wait(step.due)
            return None
        from . import study_goal
        if study_goal.drained(app, step.due):
            return None
        if short_wait(step.due):
            # a wait shorter than the exposure guard shows the question when it is ready.
            model = display.wait_model(app._learning_due_label(step.due), short=True)
            app.screen(model.page, model.title,
                       *line_pages.wait_page(model, next_content_rows=(), extra_rows=(), on_action=on_action))
            app.arm_learning_wait(step.due)
            return None
        when = app._learning_due_label(step.due) if step.due else None
        from .extra_practice_runtime import extra_button_rows
        next_content = app.learning_next_content_controls()
        extra = extra_button_rows(app)
        model = display.wait_model(when, initial_recall=step.initial_recall_wait, exposure=step.exposure_wait)
        app.screen(model.page, model.title,
                   *line_pages.wait_page(model, next_content_rows=next_content, extra_rows=extra,
                                         on_action=on_action))
        app.arm_learning_wait(step.due)
        return None
    if isinstance(step, Prerequisite):
        due_label = app._learning_due_label(step.due) if step.due else None
        model = display.prerequisite_model(step.content, due_label, step.taught, step.readable)
        next_content = app.learning_next_content_controls()
        app.screen(model.page, model.title,
                   *line_pages.prerequisite_page(model, next_content_rows=next_content, on_action=on_action))
        app.arm_learning_wait(step.due)
        return None
    raise TypeError(f"unknown course step {step!r}")

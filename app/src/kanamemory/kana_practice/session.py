"""Kana practice session lifecycle, checkpointing and queue preparation.

Owns queue kind resolution, reconcile, collecting-round initial checkpointing,
deduplicated checkpoint writes, resume loading, and show_question step decisions.

Imports neither Toga nor ui_components nor app.
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from typing import Any

from .. import app_clock
from ..domain import any_question_metadata
from ..kana_learning_intro import intro_wait_until
from ..practice_availability import summarize_queue_availability
from ..practice_preferences import (
    ALL_MIXED_KINDS,
    KANA_WORD_PRACTICE_KINDS,
    WORD_PRACTICE_KINDS,
)
from ..word_romaji_practice import WORD_DIRECTION_KINDS, WORD_DRILL_DIRECTIONS
from .evidence import AttemptFacts
from .model import (
    PRACTICE_PAGES,
    WAIT_PAGES,
    CheckpointResult,
    KanaRuntimeState,
    KanaSession,
    KanaStep,
    KanaStepKind,
    ReconcileResult,
    SessionDoneSummary,
)

QUESTION_PAGES = frozenset({"question", "word_question", "ink_question"})


def spelling_draft_digest(state):
    from ..material_workflow import digest
    return digest([state.get(key) for key in (
        "spelling_position_v1", "word_answer", "word_conversion_source",
        "word_conversion_convention", "word_input_mode",
    )])


class KanaPracticeSession:
    """Backend service for the active kana/word practice queue and its checkpoints."""

    def __init__(self, store, repo=None):
        self.store = store
        self.repo = repo

    def lane(self) -> str:
        return getattr(self.store, "practice_lane", "main")

    def lazy_questions(self) -> bool:
        return self.lane() == "main"

    def word_drill_kinds(self) -> tuple[str, ...]:
        preferences = self.store.get_setting("word_drill_preferences", {})
        direction = preferences.get("direction") if isinstance(preferences, dict) else None
        return WORD_DIRECTION_KINDS[WORD_DRILL_DIRECTIONS.get(direction, "mixed")]

    def queue_kinds(self, pending, *, regular_kinds) -> list[str]:
        """Resolve the same effective policy for display and actual resumption."""
        if pending and pending.get("questions") and all(
            q.metadata.get("word_romaji_drill") is True for q in pending["questions"]
        ):
            return list(self.word_drill_kinds())
        regular = list(regular_kinds)
        policy = self.store.get_setting("practice_queue_kinds", {})
        kinds = regular
        if (
            isinstance(policy, dict)
            and policy.get("session_id") == pending["session_id"]
            and policy.get("regular_kinds") == regular
            and isinstance(policy.get("kinds"), list)
            and all(isinstance(kind, str) and kind in ALL_MIXED_KINDS for kind in policy["kinds"])
        ):
            kinds = policy["kinds"]
        return kinds

    def _load_progress(self, lazy: bool):
        return self.store.load_session_progress(lazy_questions=True) if lazy else self.store.load_session_progress()

    def prepared_pending(self, prepared, *, regular_kinds, lazy: bool | None = None):
        """Return the reconcile no-op dict while continue's PreparedKana proof is still current."""
        is_lazy = self.lazy_questions() if lazy is None else lazy
        if prepared is None or not is_lazy:
            return None
        pending = self.store.load_session_progress(lazy_questions=True)
        if not isinstance(pending, dict) or not prepared.current(
            self.store, pending["session_id"], self.queue_kinds(pending, regular_kinds=regular_kinds),
        ):
            return None
        return {**pending, "changed": False, "completed": False, "restored_count": 0}

    def reconcile_kinds(
        self,
        session: KanaSession,
        attempts: AttemptFacts,
        pending=None,
        *,
        regular_kinds,
        lazy: bool | None = None,
    ) -> tuple[KanaSession, ReconcileResult]:
        """Reconcile a pending queue against active kind preferences."""
        is_lazy = self.lazy_questions() if lazy is None else lazy
        pending = self._load_progress(is_lazy) if pending is None else pending
        if not isinstance(pending, dict):
            return session, ReconcileResult(status="ok", pending=pending)
        kinds = self.queue_kinds(pending, regular_kinds=regular_kinds)
        if not kinds:
            return session, ReconcileResult(
                status="refused",
                message="请至少启用一种提问方式，再继续练习。原题单与复习安排已保留。",
            )
        try:
            revised = (
                self.store.reconcile_session_kinds(pending["session_id"], kinds, lazy_questions=True)
                if is_lazy
                else self.store.reconcile_session_kinds(pending["session_id"], kinds)
            )
        except Exception as exc:
            return session, ReconcileResult(status="error", error=exc)
        if not isinstance(revised, dict):
            return session, ReconcileResult(status="ok", pending=pending)
        if revised.get("changed"):
            sid = revised["session_id"]
            questions = revised["questions"]
            idx = revised["question_index"]
            question = questions[idx] if idx < len(questions) else None
            session = replace(
                session,
                session_id=sid,
                questions=questions,
                question_index=idx,
                session_right=revised["session_right"],
                question=question,
            )
            attempts.load_assisted(sid, revised["assisted_indices"], clear_answered=True)
            return session, ReconcileResult(status="ok", pending=revised, changed=True)
        return session, ReconcileResult(status="ok", pending=revised, changed=False)

    def join_collecting_round(self, session: KanaSession, *, lazy: bool) -> tuple[Any, Exception | None]:
        """Save the first checkpoint of a just-started queue while its round still collects."""
        from ..practice_round import collecting
        if not collecting(self.store) or not session.questions:
            return None, None
        try:
            self.store.save_session_progress(session.session_id, 0)
            return self._load_progress(lazy), None
        except Exception as exc:
            return None, exc

    def checkpoint_mark(self, signature):
        """Identify a saved checkpoint; None when revision cannot be proven unchanged."""
        read = getattr(self.store, "read_revision", None)
        if not callable(read) or getattr(self.store, "in_transaction", None) is not False:
            return None
        try:
            return signature, read()
        except Exception:
            return None

    def save_checkpoint(
        self,
        session: KanaSession,
        attempts: AttemptFacts,
        runtime: KanaRuntimeState,
        *,
        page: str | None,
        strokes=(),
        ink_width: int = 360,
        ink_height: int = 210,
        read_selection=None,
        lazy: bool | None = None,
    ) -> CheckpointResult:
        """Persist or deduplicate the current practice checkpoint."""
        if runtime.restoring_practice or not session.session_id:
            return CheckpointResult(ok=True, wrote=False)
        is_lazy = self.lazy_questions() if lazy is None else lazy
        if page not in PRACTICE_PAGES:
            away = ("away", session.session_id, attempts.session_assisted_set(session.session_id))
            mark = self.checkpoint_mark(away)
            saved = runtime.checkpoint_saved_mark
            if (
                mark is not None
                and saved is not None
                and saved[1] == mark[1]
                and saved[0][1] == session.session_id
                and away[2] <= saved[0][4 if saved[0][0] == "page" else 2]
            ):
                return CheckpointResult(ok=True, wrote=False)
            runtime.checkpoint_saved_mark = None
            try:
                pending = self._load_progress(is_lazy)
                if pending and pending["session_id"] == session.session_id:
                    assisted = attempts.session_assisted(session.session_id)
                    from ..session_content import fingerprint
                    index = pending["question_index"]
                    question = pending["questions"][index] if index < len(pending["questions"]) else None
                    self.store.save_session_progress(
                        session.session_id,
                        index,
                        pending["session_right"],
                        assisted,
                        pending["state"],
                        question_fingerprint=fingerprint(question) if question is not None else None,
                    )
                    runtime.checkpoint_saved_mark = self.checkpoint_mark(away)
                    return CheckpointResult(ok=True, wrote=True)
            except Exception as exc:
                return CheckpointResult(ok=False, wrote=False, error=exc)
            return CheckpointResult(ok=True, wrote=False)

        if session.question_index >= len(session.questions):
            runtime.checkpoint_saved_mark = None
            self.store.clear_session_progress()
            return CheckpointResult(ok=True, wrote=True)

        ev = session.evidence
        state: dict[str, Any] = {
            "page": page,
            "answer_revealed": bool(ev.answer_revealed),
            "feedback_pending": page == "feedback",
            "answered_text": ev.answered_text or "",
            "question_audio_ok": bool(ev.question_audio_ok),
            "use_full_keyboard": bool(session.use_full_keyboard),
        }
        if page in WAIT_PAGES:
            state = {"page": page, "use_full_keyboard": bool(session.use_full_keyboard)}
        if page == "feedback" and ev.submitted_at:
            state.update(
                submitted_at_utc=ev.submitted_at,
                answer_duration_ms=ev.duration_ms,
                answer_correct=bool(ev.answer_correct),
            )
        q = session.question
        if page not in WAIT_PAGES and q is not None:
            if q.kind in KANA_WORD_PRACTICE_KINDS | {"romaji_kana_full"}:
                state["word_answer"] = session.word_answer
                if q.kind in WORD_PRACTICE_KINDS:
                    if session.word_input_mode:
                        state["word_input_mode"] = session.word_input_mode
                    state.update(
                        word_conversion_source=session.word_conversion_source,
                        word_conversion_convention=session.word_conversion_convention,
                        word_used_conversion=session.word_used_conversion is True,
                    )
            if q.kind == "word_romaji" and session.word_romaji_unit_mode:
                state["word_romaji_parts"] = list(session.word_romaji_parts)
                state["word_romaji_plan"] = session.word_romaji_plan
            if q.kind == "kana_romaji":
                state["romaji_answer"] = session.romaji_answer
            if q.kind in {"kana_handwriting", "romaji_handwriting"}:
                state.update(strokes=strokes, ink_width=ink_width, ink_height=ink_height)

        assisted = attempts.session_assisted(session.session_id)
        try:
            from ..session_content import fingerprint
            question_fingerprint = fingerprint(q)
            if (page == "word_question" and "word_answer" in state and callable(read_selection)
                    and session.word_input_mode == "keyboard" and not ev.submitted_at):
                pos = read_selection()
                if pos is not None:
                    state["spelling_position_v1"] = [session.session_id, session.question_index,
                                                      question_fingerprint, *pos]
                    state["spelling_draft_digest_v1"] = spelling_draft_digest(state)
            saved_sig = (
                "page",
                session.session_id,
                session.question_index,
                session.session_right,
                frozenset(assisted),
                question_fingerprint,
                json.dumps(state, sort_keys=True, ensure_ascii=False, default=repr),
            )
            mark = self.checkpoint_mark(saved_sig)
            if mark is not None and mark == runtime.checkpoint_saved_mark:
                return CheckpointResult(ok=True, wrote=False)
            runtime.checkpoint_saved_mark = None
            self.store.save_session_progress(
                session.session_id,
                session.question_index,
                session.session_right,
                assisted,
                state,
                question_fingerprint=question_fingerprint,
            )
            runtime.checkpoint_saved_mark = self.checkpoint_mark(saved_sig)
            return CheckpointResult(ok=True, wrote=True)
        except Exception as exc:
            return CheckpointResult(ok=False, wrote=False, error=exc)

    def prepare_open(
        self,
        session: KanaSession,
        attempts: AttemptFacts,
        *,
        regular_kinds,
        audio_available: bool,
        handwriting_available: bool,
        study_path_available: bool,
        has_learning_store: bool = False,
        should_introduce_fn=None,
        restoring: bool = False,
        first_teaching: bool = False,
        first_teaching_targets=None,
        prepared=None,
        lazy: bool | None = None,
        on_reconcile_change=None,
        on_reconcile_error=None,
        on_collecting_error=None,
    ) -> tuple[KanaSession, KanaStep]:
        """Prepare the next step of the active kana queue for show_question."""
        is_lazy = self.lazy_questions() if lazy is None else lazy
        lane = self.lane()
        if first_teaching:
            prepared = None
        pending = self._load_progress(is_lazy) if session.session_id else None
        waiting_until, prepared_row = None, None

        if pending is None and session.session_id and session.question_index == 0 and session.session_right == 0:
            frozen = self.store.get_session_questions(session.session_id, lazy=is_lazy)
            if len(frozen) == len(session.questions):
                session = replace(session, questions=frozen)
            pending, collect_err = self.join_collecting_round(session, lazy=is_lazy)
            if collect_err is not None and on_collecting_error is not None:
                on_collecting_error(collect_err)

        if isinstance(pending, dict) and pending["session_id"] == session.session_id:
            reused = self.prepared_pending(prepared, regular_kinds=regular_kinds, lazy=is_lazy)
            if reused is None:
                prepared = None
                session, rec = self.reconcile_kinds(
                    session, attempts, pending, regular_kinds=regular_kinds, lazy=is_lazy,
                )
                if rec.status != "ok":
                    if on_reconcile_error is not None:
                        on_reconcile_error(rec)
                    return session, KanaStep(KanaStepKind.ABORTED, lane=lane, alert_message=rec.message)
                if rec.changed and on_reconcile_change is not None:
                    on_reconcile_change()
                pending = rec.pending
            else:
                pending = reused

            if not pending.get("completed"):
                if lane == "main":
                    from ..kana_dependency_repair import ensure_kana_prerequisites
                    repaired = ensure_kana_prerequisites(
                        self.repo,
                        self.store,
                        self.queue_kinds(pending, regular_kinds=regular_kinds),
                        lazy_questions=is_lazy,
                        audio_available=audio_available,
                        handwriting_available=handwriting_available,
                    )
                    if repaired["added"]:
                        pending = self.store.load_session_progress(lazy_questions=is_lazy)
                if first_teaching:
                    prepared_row = self.store.prepare_next_question(
                        session.session_id,
                        lazy_questions=is_lazy,
                        fair_new=is_lazy,
                        teaching_only=True,
                        teaching_kinds=self.queue_kinds(pending, regular_kinds=regular_kinds),
                        teaching_targets=first_teaching_targets,
                    )
                if (
                    prepared_row is None
                    and prepared is not None
                    and prepared.current(
                        self.store, session.session_id, self.queue_kinds(pending, regular_kinds=regular_kinds),
                    )
                ):
                    prepared_row = prepared.prepared
                if prepared_row is None:
                    prepared_row = (
                        self.store.prepare_next_question(session.session_id, lazy_questions=True, fair_new=True)
                        if is_lazy
                        else self.store.prepare_next_question(session.session_id)
                    )

            if prepared_row is None:
                session = replace(session, question_index=len(session.questions))
            elif isinstance(prepared_row, dict):
                session = replace(
                    session,
                    questions=prepared_row["questions"],
                    question_index=prepared_row["question_index"],
                    session_right=prepared_row["session_right"],
                )
                attempts.load_assisted(
                    session.session_id,
                    prepared_row["assisted_indices"],
                    revealed_index=(
                        session.question_index if prepared_row["state"].get("answer_revealed") else None
                    ),
                )
                waiting_until = prepared_row.get("waiting_until_utc")

        from ..practice_round import active as fixed_round, mark_finished, seal
        seal(self.store)

        if session.question_index >= len(session.questions):
            if fixed_round(self.store) and study_path_available and lane == "main":
                return session, KanaStep(KanaStepKind.REDIRECT_STUDY_PATH, lane=lane)
            mark_finished(self.store)
            return session, KanaStep(KanaStepKind.SESSION_DONE, lane=lane, session_id=session.session_id)

        question = session.questions[session.question_index]
        session = replace(session, question=question, script=question.script)

        if isinstance(prepared_row, dict) and prepared_row.get("content_blocked"):
            from ..session_content import RETIRE, retired
            old = next(q for q in session.questions[session.question_index:] if retired(q))
            session = replace(session, evidence=session.evidence.clear_blocked())
            return session, KanaStep(
                KanaStepKind.CONTENT_BLOCKED,
                lane=lane,
                question=question,
                session_id=session.session_id,
                receipt_id=old.metadata[RETIRE],
            )

        if isinstance(prepared_row, dict) and prepared_row.get("settings_blocked"):
            session = replace(session, evidence=session.evidence.clear_blocked())
            return session, KanaStep(KanaStepKind.SETTINGS_BLOCKED, lane=lane, question=question)

        if isinstance(prepared_row, dict) and prepared_row.get("dependency_blocked"):
            session = replace(session, evidence=session.evidence.clear_blocked())
            from ..kana_dependency_repair import wait_reasons
            blocked = tuple(prepared_row.get("blocked_prerequisites", ()))
            reasons = wait_reasons(self.store, blocked,
                                   self.queue_kinds(pending, regular_kinds=regular_kinds) if lane == "main" else None,
                                   audio_available, handwriting_available)
            return session, KanaStep(
                KanaStepKind.DEPENDENCY_BLOCKED,
                dependency_reasons=tuple(reasons.items()),
                lane=lane,
                question=question,
                blocked_prerequisites=tuple(prepared_row.get("blocked_prerequisites", ())),
            )

        started_answer = (
            isinstance(prepared_row, dict)
            and prepared_row["state"].get("page") in QUESTION_PAGES | {"feedback"}
        )
        if has_learning_store and not waiting_until and not started_answer:
            if should_introduce_fn is not None and should_introduce_fn(question):
                return session, KanaStep(KanaStepKind.KANA_INTRO, lane=lane, question=question)
            intro_due = intro_wait_until(self.store, question)
            if intro_due and intro_due > app_clock.local_now(intro_due.tzinfo):
                return session, KanaStep(KanaStepKind.KANA_INTRO_WAIT, lane=lane, question=question, due=intro_due)

        config = question.metadata.get("practice_config", {})
        research_enabled = question.metadata.get("research_content", config.get("include_research", False))
        word_table = question.metadata.get("word_table", config.get("word_table"))
        use_full = word_table == "full" if word_table in {"partial", "full"} else session.use_full_keyboard
        session = replace(session, research_enabled=research_enabled, use_full_keyboard=use_full)

        if waiting_until:
            wait_until = app_clock.localize(datetime.fromisoformat(waiting_until))
            session = replace(
                session,
                evidence=session.evidence.clear_blocked(),
                review_wait_until=wait_until,
                review_wait_checked=False,
            )
            waiting_count = summarize_queue_availability(self.store, prepared_row).waiting_count
            return session, KanaStep(
                KanaStepKind.REVIEW_WAIT,
                lane=lane,
                question=question,
                due=wait_until,
                waiting_count=waiting_count,
            )

        if question.kind in WORD_PRACTICE_KINDS and started_answer and not restoring:
            return session, KanaStep(KanaStepKind.RESUME_PARKED_WORD, lane=lane, question=question)

        ready_count = (
            summarize_queue_availability(self.store, prepared_row).ready_count
            if isinstance(prepared_row, dict)
            else len(session.questions) - session.question_index
        )
        return session, KanaStep(
            KanaStepKind.SHOW_QUESTION,
            lane=lane,
            question=question,
            ready_count=ready_count,
            question_index=session.question_index,
            total_count=len(session.questions),
            is_word_romaji_drill=bool(question.metadata.get("word_romaji_drill")),
        )

    def session_done_summary(self, session: KanaSession) -> SessionDoneSummary:
        """Compute completion summary counts after a batch finishes."""
        item_count = len({getattr(q, "content_id", index) for index, q in enumerate(session.questions)})
        summary = self.store.get_session_summary(session.session_id) if session.session_id else None
        answered = len(session.questions)
        skipped = 0
        practised = 0
        if isinstance(summary, dict):
            answered = summary["answered"]
            item_count = summary["content_count"]
            skipped = summary.get("skipped", 0)
            practised = summary.get("practised", 0)
        return SessionDoneSummary(
            lane=self.lane(),
            answered=answered,
            item_count=item_count,
            session_right=session.session_right,
            skipped=skipped,
            practised=practised,
        )

    def begin_resume(
        self,
        session: KanaSession,
        attempts: AttemptFacts,
        *,
        regular_kinds,
        prepared=None,
        lazy: bool | None = None,
        on_reconcile_change=None,
        on_reconcile_error=None,
    ) -> tuple[KanaSession, dict | None, Any, bool]:
        """Begin a practice round and reconcile its pending checkpoint for resume_practice.

        Returns (session, pending_dict_or_None, active_prepared_proof, aborted).
        """
        from ..practice_round import begin
        begin(self.store, restart_finished=True)
        is_lazy = self.lazy_questions() if lazy is None else lazy
        pending = self.prepared_pending(prepared, regular_kinds=regular_kinds, lazy=is_lazy)
        if pending is None:
            prepared = None
            session, rec = self.reconcile_kinds(
                session, attempts, None, regular_kinds=regular_kinds, lazy=is_lazy,
            )
            if rec.status != "ok":
                if on_reconcile_error is not None:
                    on_reconcile_error(rec)
                return session, None, None, True
            if rec.changed and on_reconcile_change is not None:
                on_reconcile_change()
            pending = rec.pending
        if not pending:
            return session, None, prepared, False

        sid = pending["session_id"]
        questions = pending["questions"]
        idx = pending["question_index"]
        right = pending["session_right"]
        if idx >= len(questions):
            session = replace(
                session, session_id=sid, questions=questions, question_index=idx, session_right=right,
            )
            return session, pending, prepared, False

        state = pending["state"]
        session = replace(
            session,
            session_id=sid,
            questions=questions,
            question_index=idx,
            session_right=right,
            script=questions[idx].script,
            research_enabled=any_question_metadata(questions, "research_content"),
            use_full_keyboard=state.get("use_full_keyboard", False),
        )
        attempts.load_assisted(
            sid,
            pending["assisted_indices"],
            revealed_index=idx if state.get("answer_revealed") else None,
            clear_answered=True,
        )
        return session, pending, prepared, False

    def resolve_restored_state(
        self,
        session: KanaSession,
        original_index: int,
        original_question,
        state: dict,
        *,
        lazy: bool | None = None,
    ) -> dict:
        """If dispatch moved past the original question, load the newly active head's state."""
        if (
            state.get("page") in WAIT_PAGES
            or session.question_index != original_index
            or session.question != original_question
        ):
            is_lazy = self.lazy_questions() if lazy is None else lazy
            active = self.store.load_session_progress(lazy_questions=is_lazy)
            state = (
                active["state"]
                if active
                and active["session_id"] == session.session_id
                and active["question_index"] == session.question_index
                and active["questions"][session.question_index] == session.question
                else {}
            )
            if state.get("page") in WAIT_PAGES:
                state = {}
        if "spelling_position_v1" in state:
            from ..session_content import fingerprint
            pos = state["spelling_position_v1"]
            if (not isinstance(pos, list) or len(pos) != 6 or session.question is None
                    or type(pos[1]) is not int or pos[:3] != [session.session_id, session.question_index,
                                                             fingerprint(session.question)]):
                return {}
            if state.get("spelling_draft_digest_v1") != spelling_draft_digest(state):
                # Older unbound ranges and edited drafts still have usable text.
                state = dict(state)
                state.pop("spelling_position_v1")
                state.pop("spelling_draft_digest_v1", None)
        return state

    def replace_content_question(self, session_id: str, receipt_id, *, regular_kinds) -> None:
        from ..session_content import replace as replace_content
        pending = self.store.load_session_progress()
        replace_content(self.store, self.repo, session_id, receipt_id, self.queue_kinds(pending, regular_kinds=regular_kinds))

    def is_content_available(self, content_id: str) -> bool:
        return self.store.is_content_available(content_id) is not False

"""Timing and anti-leak evidence of one kana practice attempt.

AttemptEvidence is frozen and lives on KanaSession: when BackStack captures a
retained page view, that view keeps the evidence snapshot of its own moment
(replacing the seven evidence attributes formerly listed in PRACTICE_BINDINGS).

AttemptFacts is mutable and lives outside BackStack: assisted and answered
attempt keys are session-scoped facts that must never roll back when returning
to a retained view.

Pure module: stdlib only, no store, no Toga, no app.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace

AttemptKey = tuple[object, object]


@dataclass(frozen=True)
class AttemptEvidence:
    """Per-page timing, playback-gate, anti-leak and grading outcome state."""

    question_started: float | None = None
    submitted_at: str | None = None
    duration_ms: int = 0
    answer_revealed: bool = False
    question_audio_ok: bool = False
    answered_text: str | None = None
    answer_correct: bool | None = None
    feedback_audio_text: str = ""

    def for_question(self, *, revealed: bool, audio_ok: bool, started_at: float) -> AttemptEvidence:
        """Fresh evidence when a practice question screen opens."""
        return AttemptEvidence(
            question_started=started_at,
            submitted_at=None,
            duration_ms=0,
            answer_revealed=bool(revealed),
            question_audio_ok=bool(audio_ok),
            answered_text=None,
            answer_correct=self.answer_correct,
            feedback_audio_text=self.feedback_audio_text,
        )

    def clear_blocked(self) -> AttemptEvidence:
        """Reset outcome flags when a content/settings/dependency/review wait page opens."""
        return replace(self, answer_revealed=False, answered_text=None, answer_correct=False)

    def with_audio_ok(self, value: bool = True) -> AttemptEvidence:
        return replace(self, question_audio_ok=bool(value))

    def with_revealed(self, value: bool = True) -> AttemptEvidence:
        return replace(self, answer_revealed=bool(value))

    def with_feedback_audio_text(self, text: str) -> AttemptEvidence:
        return replace(self, feedback_audio_text=text)

    def shift_started(self, elapsed: float) -> AttemptEvidence:
        """Advance question_started by time spent away (e.g. inside the feedback editor)."""
        if self.question_started is None:
            return self
        return replace(self, question_started=self.question_started + elapsed)

    def freeze_submission(
        self,
        *,
        answered_text: str,
        correct: bool,
        revealed: bool,
        submitted_at_utc: str | None,
        now_monotonic: float | None,
    ) -> AttemptEvidence:
        """Freeze retrieval timestamp and duration once; preserve if already frozen."""
        if self.submitted_at:
            submitted_at = self.submitted_at
            duration_ms = self.duration_ms
        else:
            submitted_at = submitted_at_utc
            started = self.question_started
            if started is not None and now_monotonic is not None:
                duration_ms = max(0, int((now_monotonic - started) * 1000))
            else:
                duration_ms = 0
        return replace(
            self,
            answered_text=answered_text,
            answer_correct=bool(correct),
            answer_revealed=bool(revealed),
            submitted_at=submitted_at,
            duration_ms=duration_ms,
        )

    def restore_feedback(
        self,
        *,
        audio_ok: bool,
        submitted_at: str | None,
        duration_ms: int,
    ) -> AttemptEvidence:
        """Restore frozen submission evidence before re-entering feedback on resume."""
        return replace(
            self,
            question_audio_ok=bool(audio_ok),
            submitted_at=submitted_at,
            duration_ms=duration_ms,
        )


@dataclass
class AttemptFacts:
    """Session-scoped attempt facts that never roll back with BackStack."""

    assisted: set[AttemptKey] = field(default_factory=set)
    answered: set[AttemptKey] = field(default_factory=set)

    # Retained views from different sessions can have pending answers at the same time.
    submissions: dict[AttemptKey, tuple[object, AttemptEvidence]] = field(default_factory=dict)

    def first_answer(self, key: AttemptKey, question: object) -> AttemptEvidence | None:
        submission = self.submissions.get(key)
        if submission is not None and submission[0] == question:
            return submission[1]
        return None

    def clear(self) -> None:
        self.submissions.clear()
        self.assisted.clear()
        self.answered.clear()

    def load_assisted(
        self,
        session_id,
        indices: Iterable[int],
        *,
        revealed_index: int | None = None,
        clear_answered: bool = False,
    ) -> None:
        self.assisted = {(session_id, index) for index in indices}
        if revealed_index is not None:
            self.assisted.add((session_id, revealed_index))
        if clear_answered:
            self.submissions.clear()
            self.answered.clear()

    def session_assisted(self, session_id) -> list[int]:
        return [index for sid, index in self.assisted if sid == session_id]

    def session_assisted_set(self, session_id) -> frozenset[int]:
        return frozenset(index for sid, index in self.assisted if sid == session_id)

    def is_assisted(self, key: AttemptKey) -> bool:
        return key in self.assisted

    def is_answered(self, key: AttemptKey) -> bool:
        return key in self.answered

    def mark_assisted(self, key: AttemptKey) -> None:
        self.assisted.add(key)

    def mark_answered(self, key: AttemptKey, *, assisted: bool = False) -> None:
        self.answered.add(key)
        if assisted:
            self.assisted.add(key)

    def return_from_feedback(self, key: AttemptKey) -> None:
        """Returning from feedback to the same question taints it and clears answered."""
        self.assisted.add(key)
        self.answered.discard(key)

    def apply_exposure(self, keys: Iterable[AttemptKey]) -> None:
        self.assisted.update(keys)

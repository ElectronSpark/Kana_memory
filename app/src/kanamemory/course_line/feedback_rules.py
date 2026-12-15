"""Decisions for one read-only feedback view, independent of display and storage."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class FeedbackCase:
    question: dict
    result: dict
    day0: bool
    formal: bool
    eligible: bool
    originally_unresolved: bool

    @classmethod
    def settle(cls, question: dict, original: dict, decision: dict, *, day0: bool) -> FeedbackCase:
        """Project a legacy answer onto current policy without rewriting the first attempt."""
        formal = decision["settlement_channel"] == "formal"
        shown = original
        if not day0 and not formal:
            shown = {**original, "correct": None, "outcome": "unresolved", "assessment": decision}
        return cls(question, shown, day0, formal, decision["assessment_eligible"],
                   original.get("outcome") == "unresolved")

    @property
    def rated(self) -> bool:
        return bool(not self.day0 and self.result.get("correct", False) and not self.result.get("assisted")
                    and self.result.get("outcome") == "correct")

    def reduced(self, probe_pending: Callable[[str], bool]) -> bool:
        """Check before building any explanation or practice that might reveal another probe."""
        return self.rated and bool(probe_pending(self.question["id"]))

    @property
    def allow_correction(self) -> bool:
        result = self.result
        return (self.eligible and result.get("correct", False) is not True
                and result.get("outcome") in {"incorrect", "unresolved"}
                and not result.get("assisted") and not result.get("revealed")
                and not result.get("diagnostic_needs_teaching"))

    @property
    def allow_structure(self) -> bool:
        result = self.result
        return ((self.originally_unresolved or result.get("outcome") == "incorrect")
                and self.eligible and result.get("correct", False) is not True
                and result.get("unresolved_reason") in (None, "other_form")
                and not result.get("assisted") and not result.get("revealed")
                and not result.get("initial_diagnostic") and not result.get("diagnostic_needs_teaching"))

    @property
    def allow_recheck(self) -> bool:
        return self.formal and not self.day0

"""Prepare the first course answer using only the supplied snapshot and draft.

The transaction owner checks eligibility and applies the settlement decision.
These functions never schedule a review or write a learning event.
"""
from __future__ import annotations

from datetime import datetime


def _grade(snapshot, answered_text, outcome, correct, assisted):
    spelling_diagnosis = {}
    from ..learning_questions import scoring_changed
    if outcome in {"correct", "incorrect"} and snapshot.get("input_mode") == "text":
        # A client-supplied boolean must not turn a reviewed alternative into
        # retrieval evidence. The store freezes the same reason as the grader.
        from ..learning_questions import has_unscored_alternatives
        if has_unscored_alternatives(snapshot):
            from ..learning_questions import grade_learning_answer
            if grade_learning_answer(snapshot, answered_text).get("unresolved_reason") == "accepted_unscored":
                return "unresolved", None, {}
    if (snapshot.get("bridge_key") or scoring_changed(snapshot)) and outcome in {"correct", "incorrect", "unresolved"}:
        from ..learning_questions import grade_learning_answer
        result = grade_learning_answer(snapshot, answered_text)
        if result["status"] in ("empty", "invalid"):
            raise ValueError(result["message"])
        return result["status"], result["correct"], {}
    from ..multi_cloze import is_cloze_question, grade_answer as grade_cloze_answer
    if is_cloze_question(snapshot) and outcome not in {'revealed', 'cancelled', 'device_failure'}:
        judgement = grade_cloze_answer(snapshot, answered_text)
        if judgement['status'] in {'empty', 'invalid'}:
            raise ValueError(judgement['message'])
        outcome, correct = judgement['status'], judgement['correct']
        spelling_diagnosis = {key: judgement[key] for key in (
            'slot_results', 'primary_correct', 'primary_scorable', 'overall_correct', 'background_errors')
            if key in judgement}
    from ..pitch_practice import is_pitch_question, grade_answer as grade_pitch_answer
    if is_pitch_question(snapshot) and outcome not in {"revealed", "cancelled", "device_failure"}:
        judgement = grade_pitch_answer(snapshot, answered_text)
        if judgement["status"] in {"empty", "invalid"}:
            raise ValueError(judgement["message"])
        outcome, correct = judgement["status"], judgement["correct"]
        if "pitch_errors" in judgement:
            spelling_diagnosis["pitch_errors"] = judgement["pitch_errors"]
    if (snapshot.get("kind") in {"vocab_reading", "vocab_recall", "vocab_orthography"}
            and outcome in {"correct", "incorrect", "unresolved"} and not assisted):
        from ..learning_questions import grade_learning_answer
        judgement = grade_learning_answer(snapshot, answered_text)
        spelling_diagnosis = {key: judgement[key] for key in (
            "error_category", "error_type", "reading_correct", "spelling_correct", "accepted_spelling")
            if key in judgement}
        if judgement.get("error_category") or judgement.get("accepted_spelling"):
            outcome, correct = judgement["status"], judgement["correct"]
    if outcome == "incorrect" and snapshot.get("kind") in {"vocab_audio_word", "vocab_reading_choice"}:
        from ..learning_questions import ambiguous_sound_question
        if (snapshot.get("input_mode") == "choice" and isinstance(answered_text, str)
                and ambiguous_sound_question(snapshot, selected=answered_text)):
            outcome, correct = "unresolved", None
    return outcome, correct, spelling_diagnosis


def _presentation(snapshot, draft, outcome, correct, presentation):
    """Only persisted audio, option order, translation and reply marks count."""
    if snapshot.get("audio_text"):
        heard = draft.get("audio_ok") is True
        if snapshot.get("bridge_key") or "bridge_plays" in draft:
            count = draft.get("bridge_plays")
            presentation = dict(presentation or {}, audio_used=heard,
                                bridge_plays=count if type(count) is int and count > 0 else 0)
            if snapshot.get("input_mode") == "choice":
                presentation["options_before_audio"] = draft.get("options_before_audio")
        elif isinstance(presentation, dict) and "bridge_plays" in presentation:
            presentation = dict(presentation)
            presentation.pop("bridge_plays")
        if not heard and outcome != "cancelled":
            # An explicit reveal can still expose the answer, but a failed
            # or unplayed mandatory stimulus never proves forgetting.
            outcome, correct = "device_failure", None
        if isinstance(presentation, dict) and "audio_used" in presentation:
            presentation = dict(presentation, audio_used=heard)
    if (snapshot.get("audio_text") and snapshot.get("input_mode", "choice") == "choice"
            and isinstance(presentation, dict) and "options_before_audio" in presentation):
        # Retain the persisted first order, not a claim from a later view.
        presentation = dict(presentation)
        order = draft.get("options_before_audio")
        if type(order) is bool and (order or draft.get("audio_ok") is True):
            presentation["options_before_audio"] = order
        else:
            presentation.pop("options_before_audio")
    if draft.get("translation_opened") is True:
        presentation = dict(presentation or {}, translation_opened=True)
    elif isinstance(presentation, dict) and "translation_opened" in presentation:
        presentation = dict(presentation)
        presentation.pop("translation_opened")
    if isinstance(presentation, dict) and ("reply_prompt_seen" in presentation or "reply_prompt_seen" in draft
                                           or "reply_before_choices" in presentation
                                           or "reply_before_choices" in draft or "reply_identity" in presentation):
        from ..listening_replies import LABELS
        presentation = dict(presentation)
        presentation.pop("reply_before_choices", None)
        presentation.pop("reply_identity", None)
        presentation.pop("reply_prompt_seen", None)
        if (draft.get("reply_prompt_seen") is True and draft.get("audio_ok") is True
                and draft.get("options_before_audio") is False):
            presentation["reply_prompt_seen"] = True
        tier = draft.get("reply_before_choices")
        if (isinstance(tier, str) and tier in LABELS and draft.get("audio_ok") is True
                and draft.get("options_before_audio") is False):
            presentation["reply_before_choices"] = tier
            if "reply_identity" in draft:
                presentation["reply_identity"] = draft["reply_identity"]
    return outcome, correct, presentation


def prepare_result(snapshot: dict, draft: dict, *, answered_text: str, correct: bool | None, assisted: bool,
                   outcome: str | None, presentation: dict | None, duration_ms: int, now: datetime) -> dict:
    """Return a new draft result, before assessment eligibility and observation rules."""
    assisted = assisted or any(draft.get(k) for k in ("assisted", "answer_revealed", "hint_used"))
    outcome = outcome or ("correct" if correct is True else "incorrect" if correct is False else "unresolved")
    outcome, correct, spelling_diagnosis = _grade(snapshot, answered_text, outcome, correct, assisted)
    outcome, correct, presentation = _presentation(snapshot, draft, outcome, correct, presentation)
    if outcome not in {"correct", "incorrect", "revealed", "unresolved", "device_failure", "invalid", "cancelled"}:
        raise ValueError("Invalid outcome")
    if outcome == "correct" and correct is not True or outcome == "incorrect" and correct is not False:
        raise ValueError("Contradictory result")
    result = {"answered_text": answered_text, "correct": correct, "assisted": bool(assisted),
        "outcome": outcome, "duration_ms": duration_ms, "submitted_at_utc": now.isoformat(),
        "presentation": presentation or {}, **spelling_diagnosis}
    if outcome == "unresolved" and not assisted and answered_text:
        # Rederived from the frozen snapshot, never taken from the page.
        from ..learning_questions import grade_learning_answer
        from ..assessment_policy import UNRESOLVED_REASON_MESSAGES
        reason = grade_learning_answer(snapshot, answered_text).get("unresolved_reason")
        if reason in UNRESOLVED_REASON_MESSAGES:
            result["unresolved_reason"] = reason
    return result


def evidence(snapshot: dict, presented: dict, result: dict) -> dict:
    """Compute evidence from the final adjudication and the exact displayed material."""
    from ..assessment_contract import for_question, observations
    from ..assessment_parts import aggregate
    contract = for_question(presented)
    parts = observations(snapshot, {**result, "assessment_contract": contract})
    return {"assessment_contract": contract, "observations": parts, "unit_observations": aggregate(parts)}

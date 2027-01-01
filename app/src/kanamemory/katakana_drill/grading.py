"""One task, one direction. Only explicitly reviewed alternatives can score."""
from dataclasses import dataclass

from ..spelling_input import KEYBOARD, MODES, TAP, SpellingDeck, readings
from ..word_spelling import analyze_spelling


def inputs(card, *, no_text=False):
    if card.choices:
        return ("choice",)
    if no_text:
        return ()
    if card.foreign or len(card.answers) > 12 or readings(card.answers) != list(card.answers):
        return (KEYBOARD,)
    return tuple(MODES)


def deck(card, seed):
    if TAP not in inputs(card):
        raise ValueError("no kana panel")
    return SpellingDeck(card.answers, seed=seed)


@dataclass(frozen=True)
class Grade:
    result: str
    message: str
    errors: tuple = ()

    @property
    def outcome(self):
        return {"correct": "correct", "unknown": "unknown", "inference": "stem"}.get(self.result, "wrong")


def grade(card, value, *, reveal=False):
    if reveal:
        return Grade("unknown", "已查看答案")
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 128 or len(value) > 256:
        raise ValueError("请填写答案或点「不知道」")
    if card.choices and value not in card.choices:
        raise ValueError("请从候选项选择")
    entered = card.norm(value)
    if entered in map(card.norm, card.answers):
        return Grade("correct", "回答正确" if entered == card.norm(card.answers[0]) else "这种写法也成立")
    if entered in map(card.norm, card.inferences):
        return Grade("inference", "推断有依据。这里惯用「" + card.answers[0] + "」。")
    if card.foreign:
        return Grade("wrong", "再看一下原词的写法")
    if readings(card.answers) != list(card.answers):
        return Grade("wrong", "对照标出的变化")
    report = analyze_spelling(card.answers[0], value, "katakana", [], accepted_answers=card.answers)
    return Grade("wrong", "对照标出的变化", tuple(report["errors"]))


def evidence(card, attempt_id, result, method, *, no_text=False, hint=False):
    """Only whole, unassisted typed answers may be shared for spelling review."""
    if method not in inputs(card, no_text=no_text) or not isinstance(attempt_id, str) or not attempt_id.strip():
        raise ValueError("invalid attempt")
    if result.result == "unknown":
        cue = "reveal"
    elif method in (TAP, "choice"):
        cue = "choices"
    elif hint or card.axis == "rule":
        cue = "segment"
    else:
        cue = "none"
    independent = cue == "none" and result.result in ("correct", "wrong")
    return dict(course_id=card.entry.course_id, sense_id=card.entry.sense_id,
                focus_sense_id=card.entry.focus_sense_id,
                source="katakana", span=card.span if card.axis == "rule" else None,
                reading_id=card.entry.reading_id, rule_id=card.rule_id, task_id=card.task_id,
                attempt_id=attempt_id, axis=card.axis, cue=cue, mode="no_text" if no_text else "default",
                result="incorrect" if result.result == "wrong" else result.result,
                restore=card.restore, method=method, hint=hint,
                independent=independent, shareable=independent and card.axis == "spelling")

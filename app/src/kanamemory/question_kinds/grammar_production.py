"""Grammar production: transform, reorder, correct or compose a sentence.

Pure rules: no Toga, database, platform, network or content loading. This
module owns the kind-specific parts of the four grammar kinds whose answer is
a complete sentence the learner produces (grammar_transform,
grammar_reorder, targeted_correction, controlled_sentence_production): the
reorder cues, which prompts are instructions rather than study text (pieces
to order, a requirement to follow) and the romaji composition style. They are
built from the shared grammar legacy builder (question_kinds/grammar_meaning)
or the generic template path and graded by the generic local grader. Their
stimulus may be deliberately wrong or shuffled, so their spec flags (builtin)
bind an order translation to the canonical answer only.
"""
from __future__ import annotations

from ..question_kind_registry import KindPresentation

TRANSFORM_KIND = "grammar_transform"
REORDER_KIND = "grammar_reorder"
CORRECTION_KIND = "targeted_correction"
PRODUCTION_KIND = "controlled_sentence_production"
KINDS = (TRANSFORM_KIND, REORDER_KIND, CORRECTION_KIND, PRODUCTION_KIND)

# Instruction cue; the same literal is study text in question_presentation.
ORDER = "語順"
# Prominent Chinese cue for targeted_correction (ui_cues: keeps Japanese study_cues unchanged).
CORRECTION_CUE = "改错 · 写出完整句子"
_CORRECTION_TAILS = ("只修正标出部分，写完整句子。", "只修正标出部分，写出完整句子。",
                     "只修正标出部分，写完整句子", "只修正标出部分，写出完整句子")
_CORRECTION_INNER_TAILS = ("），写完整句子。", "），写出完整句子。", "），写完整句子", "），写出完整句子")
# input_mode_policy result: convert only Latin runs of the draft.
ROMAJI_RUNS = "runs"


def correction_task_cue(task: str) -> str | None:
    """Shorten authored targeted_correction wording into a prominent cue while keeping extra constraints."""
    if not isinstance(task, str):
        return None
    text = task.strip()
    if text.startswith("只修正标出部分，写") and text.endswith(("的完整句子。", "的完整句子")):
        middle = text.removeprefix("只修正标出部分，写出").removeprefix("只修正标出部分，写")
        speaker = middle.removesuffix("的完整句子。").removesuffix("的完整句子")
        if len(speaker) == 1 and "A" <= speaker <= "Z":
            return f"改错 · 写出{speaker}的完整句子"
    if text.startswith("只修正标出部分（"):
        for tail in _CORRECTION_INNER_TAILS:
            if text.endswith(tail):
                note = text[len("只修正标出部分（"):-len(tail)].strip()
                if note and "（" not in note and "）" not in note:
                    return f"{CORRECTION_CUE}（{note}）"
    for tail in _CORRECTION_TAILS:
        if text.endswith(tail) and len(text) > len(tail):
            head = text[:-len(tail)].strip()
            if head.startswith("（") and head.endswith("）"):
                note = head[1:-1].strip()
                if note and "（" not in note and "）" not in note:
                    return f"{CORRECTION_CUE}（{note}）"
            if head.endswith("。"):
                note = head[:-1].strip()
                if note:
                    return f"{CORRECTION_CUE} · {note}"
    return None


PRESENTATIONS = {
    REORDER_KIND: KindPresentation(plain_tasks=(
        ("排成一句话。", ORDER), ("依次点击词块，拼出句子。", ORDER), ("按词块排列成完整句子", ORDER)),
        prompt_is_instruction=True),
    CORRECTION_KIND: KindPresentation(
        plain_tasks=(
            ("只修正标出部分，写完整句子。", CORRECTION_CUE),
            ("只修正标出部分，写出完整句子。", CORRECTION_CUE),
            ("只修正本课接续或助词的错误，写出完整正确表达。", CORRECTION_CUE),
        ),
        task_cue=correction_task_cue,
        ui_cues=(CORRECTION_CUE,),
    ),
    PRODUCTION_KIND: KindPresentation(prompt_is_instruction=True),
}


def romaji_input(question):
    """input_mode_policy: a sentence draft may mix kanji; convert Latin runs only."""
    return ROMAJI_RUNS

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

from collections.abc import Callable, Mapping
import re
import unicodedata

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
CORRECTION_LOCAL_CUE = "改错 · 修正高亮处或写完整句子"
PARTIAL_CORRECTION_REFUSAL = "本题请写出修改后的完整句子。"
_CORRECTION_TAILS = ("只修正标出部分，写完整句子。", "只修正标出部分，写出完整句子。",
                     "只修正标出部分，写完整句子", "只修正标出部分，写出完整句子")
_CORRECTION_INNER_TAILS = ("），写完整句子。", "），写出完整句子。", "），写完整句子", "），写出完整句子")
_SPEAKER_PREFIX = re.compile(r"^[A-ZＡ-Ｚ][：:]\s*")
_SPEAKER_CUE = re.compile(r"^改错 · 写出([A-Z])的完整句子$")
_SLOT_PUNCT = re.compile(r"[\s。．.!！?？、,，]+")
# input_mode_policy result: convert only Latin runs of the draft.
ROMAJI_RUNS = "runs"


def _slot_normal(text: object) -> str:
    return _SLOT_PUNCT.sub("", unicodedata.normalize("NFKC", str(text)).strip())


def correction_slot(question: object, *, normal: Callable[[object], str] | None = None) -> tuple[str, str, str] | None:
    """Return ``(prefix, wrong_quote, suffix)`` for a single-span targeted_correction aligned with its answer.

    Pure rule (C2): locates the prompt line containing the sole ``practice.target_spans`` entry (stripping a
    leading dialogue speaker label like ``B：`` when the span sits after it) and checks that the canonical
    answer starts with the normalised prefix, ends with the normalised suffix, and leaves a non-empty slot.
    Returns None when the card has no single valid span, crosses lines, has no surrounding context, or does
    not align with ``answer`` — callers then keep strict full-sentence prompting and C1 partial refusal.
    """
    if not isinstance(question, Mapping) or question.get("kind") != CORRECTION_KIND:
        return None
    prompt, answer = question.get("prompt"), question.get("answer")
    if not isinstance(prompt, str) or not isinstance(answer, str) or not prompt or not answer:
        return None
    practice = question.get("practice")
    spans = practice.get("target_spans") if isinstance(practice, Mapping) else None
    if not isinstance(spans, (list, tuple)) or len(spans) != 1 or not isinstance(spans[0], Mapping):
        return None
    span = spans[0]
    start, end = span.get("start"), span.get("end")
    if type(start) is not int or type(end) is not int or not (0 <= start < end <= len(prompt)):
        return None
    selected = prompt[start:end]
    if "\n" in selected:
        return None
    quote = span.get("quote")
    if isinstance(quote, str) and selected != quote:
        return None
    line_start = prompt.rfind("\n", 0, start) + 1
    line_end = prompt.find("\n", end)
    if line_end == -1:
        line_end = len(prompt)
    line = prompt[line_start:line_end]
    rel_start, rel_end = start - line_start, end - line_start
    speaker = _SPEAKER_PREFIX.match(line)
    if speaker and rel_start >= speaker.end():
        line = line[speaker.end():]
        rel_start -= speaker.end()
        rel_end -= speaker.end()
    prefix, wrong, suffix = line[:rel_start], line[rel_start:rel_end], line[rel_end:]
    norm = _slot_normal if normal is None else normal
    np, ns, na = norm(prefix), norm(suffix), norm(answer)
    if not (np or ns):
        return None
    if not (na.startswith(np) and na.endswith(ns) and len(na) > len(np) + len(ns)):
        return None
    return prefix, wrong, suffix


def correction_form_cue(question: object, instruction: str) -> str | None:
    """When targeted_correction accepts local-only or full-sentence input (C2), clarify the cue accordingly."""
    if not isinstance(instruction, str) or correction_slot(question) is None:
        return None
    if instruction.startswith(CORRECTION_CUE):
        return CORRECTION_LOCAL_CUE + instruction[len(CORRECTION_CUE):]
    speaker = _SPEAKER_CUE.fullmatch(instruction)
    if speaker:
        return f"改错 · 修正{speaker.group(1)}的高亮处或写完整句子"
    return None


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
        ("排成一句话。", ORDER), ("按自然语序排成一句话。", ORDER),
        ("依次点击词块，拼出句子。", ORDER), ("按词块排列成完整句子", ORDER)),
        prompt_is_instruction=True),
    CORRECTION_KIND: KindPresentation(
        plain_tasks=(
            ("只修正标出部分，写完整句子。", CORRECTION_CUE),
            ("只修正标出部分，写出完整句子。", CORRECTION_CUE),
            ("找出句中标出部分的错误并改正，输入改正后的完整日语句子。", CORRECTION_CUE),
            ("只修正本课接续或助词的错误，写出完整正确表达。", CORRECTION_CUE),
        ),
        task_cue=correction_task_cue,
        form_cue=correction_form_cue,
        ui_cues=(CORRECTION_CUE,),
    ),
    PRODUCTION_KIND: KindPresentation(prompt_is_instruction=True),
}


def romaji_input(question):
    """input_mode_policy: a sentence draft may mix kanji; convert Latin runs only."""
    return ROMAJI_RUNS

"""Select local feedback without persisting results or opening a page.

Only segment suggestions and item lookups require caller-supplied data.
Independent checks run after local corrections and never replace a more
specific check with a general one.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from ..answer_result_ui import cloze_practice_hint
from ..learning_questions import grade_learning_answer
from ..multi_cloze import is_cloze_question
from ..word_blocks import SENTENCE_END_ERROR
from .answer_display import CorrectionRecall, LocalChoice
from .feedback_rules import FeedbackCase


@dataclass(frozen=True)
class Practice:
    hint: str | None = None
    diagnosis: str | None = None
    retry: tuple[str, str] | None = None
    checks: tuple[LocalChoice, ...] = ()
    correction: CorrectionRecall | None = None
    meaning: LocalChoice | None = None
    spelling: LocalChoice | None = None


PITCH_PRACTICE_HINTS = {
    "morae": "先按示范分拍，再核对音高。",
    "mora_count": "先数清示范里的拍数，再核对音高。",
    "boundaries": "先对照示范核对分组的边界。",
    "accent": "看音高图，找出在哪一拍后下降。没有下降就选 0 型。",
    "levels": "从第一拍开始，对照音高图找出第一处高低不同的地方。",
}


def _answer_practice_hint(question, result, *, pitch):
    if is_cloze_question(question):
        return cloze_practice_hint(question, result)
    if pitch:
        errors = result.get("pitch_errors")
        if isinstance(errors, list) and len(errors) == 1 and isinstance(errors[0], str):
            if (errors[0] in {"accent", "mora_count"}) != (question.get("input_mode") == "pitch_identify"):
                return None
            return PITCH_PRACTICE_HINTS.get(errors[0])
        return None
    from .gap_feedback import scope_feedback
    if scope := scope_feedback(question, result):
        return scope
    if result.get("reading_correct") is True and result.get("spelling_correct") is False:
        return "对照示范核对这个词的假名写法。"
    if result.get("reading_correct") is False:
        return "对照示范核对这个词在本题里的读音。"
    return None


def correction_for(case: FeedbackCase, *, entered, shown_entered, pitch, note, structure_error,
                   explanation, alternative, segment: Callable) -> Practice:
    """An alternative for a correct gap or a local correction for an independent attempt."""
    if not case.allow_correction:
        return Practice(hint=alternative)
    question, result = case.question, case.result
    correct = result.get("correct", False)
    day0, originally_unresolved = case.day0, case.originally_unresolved
    diagnosis = retry = correction = None
    checks = ()
    practice_hint = _answer_practice_hint(question, result, pitch=pitch)
    if (not day0 and originally_unresolved and not note and not structure_error
            and case.formal and not practice_hint):
        from .gap_feedback import unconfirmed_gap_prompt, unconfirmed_kana_hint
        retry = unconfirmed_gap_prompt(question, result)
        practice_hint = unconfirmed_kana_hint(question, result)
    if not day0 and is_cloze_question(question) and case.formal:
        from .gap_feedback import multi_gap_checks
        checks = multi_gap_checks(question, result)
    if structure_error == SENTENCE_END_ERROR and not practice_hint and result.get("outcome") == "incorrect":
        practice_hint = "把带句号「。」的词块放在最后。"
    if (not day0 and not pitch and not is_cloze_question(question)
            and not originally_unresolved and result.get("outcome") == "incorrect"):
        from ..question_presentation import reviewed_partial_completion_cue
        if (question.get("kind") == "targeted_correction" and correct is False
                and not result.get("initial_diagnostic")):
            from .gap_feedback import correction_recall
            correction = correction_recall(question)
        elif (partial := reviewed_partial_completion_cue(question)) and not question.get("requires_audio"):
            # Authored tasks can quote the complete expression, including the answer.
            retry = (partial, question["prompt"])
        elif note:
            from ..question_presentation import sentence_substitution_cue
            if cue := sentence_substitution_cue(question):
                retry = (cue, question["prompt"])
                if correct is False:
                    from .gap_feedback import substitution_checks
                    checks = substitution_checks(question, entered)
            elif correct is False and not result.get("initial_diagnostic"):
                from .gap_feedback import reviewed_error_retry, reviewed_gap_check, verb_ending_check
                retry = reviewed_error_retry(question)
                view = result.get("presentation") or {}
                if (retry and case.formal
                        and isinstance(view, dict) and not view.get("translation_opened")):
                    checks = (verb_ending_check(question, entered, retry)
                              or reviewed_gap_check(question, entered, retry))
        elif (question.get("kind") == "vocab_usage" and correct is False
              and not question.get("guided") and not result.get("initial_diagnostic")):
            short = segment(question, entered)
            if short:
                practice_hint, retry = short
        if practice_hint and not note and not retry:
            from .gap_feedback import recall_prompt
            retry = recall_prompt(question)
    if pitch and practice_hint and shown_entered:
        detail = grade_learning_answer(question, entered)
        if detail.get("pitch_errors") == result["pitch_errors"]:
            if not day0 and correct is False and case.formal:
                from .gap_feedback import pitch_level_check
                checks = pitch_level_check(question, result)
            message = detail.get("message")
            if message and message != explanation:
                diagnosis = message
        else:
            practice_hint = None
    return Practice(hint=practice_hint, diagnosis=diagnosis, retry=retry, checks=checks, correction=correction)


def with_rechecks(case: FeedbackCase, practice: Practice, *, known_wrong, lookup_item: Callable) -> Practice:
    """Supplement formal feedback without changing the stored answer or reading receipt."""
    if not case.allow_recheck:
        return practice
    question, result = case.question, case.result
    if (result.get("outcome") == "revealed" and case.eligible and not question.get("requires_audio")
            and not result.get("initial_diagnostic") and not result.get("diagnostic_needs_teaching")):
        # A public cue can be replayed without attributing a mistake to an unfinished answer.
        from ..question_presentation import reviewed_partial_completion_cue
        from .gap_feedback import correction_recall, reviewed_error_retry
        if cue := reviewed_partial_completion_cue(question):
            return replace(practice, retry=(cue, question["prompt"]))
        return replace(practice, retry=reviewed_error_retry(question), correction=correction_recall(question))
    originally_unresolved, rated = case.originally_unresolved, case.rated
    correct, assisted = result.get("correct", False), result.get("assisted", False)
    checks, practice_hint, diagnosis = practice.checks, practice.hint, practice.diagnosis
    meaning = spelling = None
    if question.get("kind") == "vocab_meaning":
        from .gap_feedback import meaning_recheck
        meaning = meaning_recheck(question, result)
    if question.get("kind") == "vocab_audio_meaning" and not originally_unresolved:
        from .gap_feedback import audio_meaning_recheck
        meaning = audio_meaning_recheck(question, result)
    if question.get("kind") == "vocab_audio_word" and not originally_unresolved and correct is False:
        from .gap_feedback import heard_word_recheck
        meaning = heard_word_recheck(question, result, lookup_item(question["target_id"]))
    if question.get("kind") == "grammar_audio_meaning" and not originally_unresolved:
        from .gap_feedback import heard_expression_recheck
        meaning = heard_expression_recheck(question, result)
    if question.get("kind") == "listening_comprehension" and not originally_unresolved:
        from .gap_feedback import heard_sentence_recheck
        meaning = heard_sentence_recheck(question, result)
    if question.get("kind") in ("pronunciation_rule", "pronunciation_application") and not originally_unresolved:
        from .gap_feedback import pronunciation_recheck
        meaning = pronunciation_recheck(question, result)
    if (question.get("kind") in ("grammar_cloze", "vocab_usage", "vocab_context_choice")
            and not originally_unresolved and not checks):
        from .gap_feedback import cloze_recheck
        meaning = cloze_recheck(question, result)
    if question.get("kind") == "grammar_meaning" and not originally_unresolved:
        from .gap_feedback import grammar_recheck, grammar_record_recall, judgment_recheck, nuance_recheck
        if rated:
            meaning = grammar_record_recall(question, result)
        else:
            meaning = (grammar_recheck(question, result) or judgment_recheck(question, result)
                       or nuance_recheck(question, result))
        if meaning and not practice_hint and not diagnosis and not known_wrong:
            if meaning.focus == "理由":
                practice_hint = "判断相同，理由不同。对照原句再选一次理由。"
            elif meaning.focus == "用法":
                practice_hint = "判断不同。先看说话的场景，再核对理由。"
            elif meaning.focus == "差异":
                practice_hint = "按原顺序读两句，比较语气和用法。"
    if question.get("kind") == "vocab_orthography" and not originally_unresolved:
        from .gap_feedback import spelling_recheck
        spelling = spelling_recheck(question, result)
    if (question.get("kind") == "vocab_reading" and correct is False and not checks
            and not originally_unresolved and not assisted and not result.get("revealed")
            and result.get("reading_correct") is False and question.get("target_id")):
        from .reading_recheck import contextual_reading_check
        contrast = contextual_reading_check(question, result, lookup_item(question["target_id"]))
        if contrast:
            checks = (contrast,)
    if (question.get("kind") == "vocab_recall" and correct is False and not checks
            and not originally_unresolved):
        from ..question_support import course_answer_audio_text
        from .reading_recheck import recall_segment, spelling_segment
        standard = course_answer_audio_text(question, lookup_item=lookup_item)
        segment = (spelling_segment(question, result, standard) if result.get("error_category") == "spelling"
                   else recall_segment(question, result, standard))
        if segment:
            checks = (segment,)
    return replace(practice, checks=checks, hint=practice_hint, meaning=meaning, spelling=spelling)

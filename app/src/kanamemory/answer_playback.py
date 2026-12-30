"""Post-answer speech. Keep the canonical recording separate from the short automatic cue."""
from __future__ import annotations

import re
from typing import NamedTuple

from .answer_speech import clean_utterance
from .reading_alignment import accepted_reading, contextual_sentence, count_group, gap_reading, marked_sentence
from .result_readings import reading_target


class AnswerPlayback(NamedTuple):
    keyword: str = ""
    sentence: str = ""

    @property
    def manual(self):
        """For extra-practice screens with a single replay control."""
        return self.sentence or self.keyword


class AnswerCue(NamedTuple):
    playback: AnswerPlayback
    group: str = ""


_END = re.compile(r"[。！？!?\n]")
_POLITE = re.compile(r"ませんでした|ません|ました|ましょう|ます")
_TAIL = re.compile(rf"[いきぎしちにびみりえけげせてねべめれ]?(?:{_POLITE.pattern})"
                   r"|く?なかった|く?ない|かった|くて|って|った|いて|いた|いで|いだ|んで|んだ|る|て|た")
_STEM = re.compile(r"[一-鿿々]+[ぁ-ゖ]{0,4}$")
_PARTICLES = {"は": "わ", "へ": "え", "を": "お"}


def _pair(word, sentence, group=""):
    if not word or _END.search(word) or len(word) > 24:
        return AnswerCue(AnswerPlayback(sentence=sentence or word))
    if sentence.rstrip("。！？!?") == word:
        sentence = ""
    return AnswerCue(AnswerPlayback(word, sentence), group)


def _gap_word(sentence, start, end, plan):
    """Use an anchored word, then literal verb pieces on either side of a gap."""
    word = sentence[start:end]
    for left, right in plan.get("word_boundaries", ()):
        if left <= start and end <= right and (left, right) != (start, end):
            return sentence[left:right]
    # Ruby can cover less than the word (or include a following auxiliary).
    # Use its surface only when it actually terminates at the filled ending.
    for segment in plan.get("segments", ()):
        if segment["start"] < start and segment["end"] == end:
            word = segment["surface"]
            break
    if suffix := _POLITE.match(sentence, end):
        word += suffix[0]
    if _TAIL.fullmatch(word):
        stem = _STEM.search(sentence[:start])
        if stem and not stem[0].endswith(("は", "が", "を", "へ", "に", "と", "も", "で", "の")):
            word = stem[0] + word
    return word


def _compound_word(question, gap, value):
    """A reviewed compound-tail task can use the stem reading hidden during the question."""
    if "动词后半部分" not in (question.get("task") or ""):
        return ""
    from .learning_practice_policy import practice_metadata_view
    from .question_readings import fixed_stems

    meta = practice_metadata_view(question)
    if (not meta or meta["task_family"] not in ("contextual_completion", "dialogue_response")
            or [(s["start"], s["end"]) for s in meta["target_spans"]] != [gap]):
        return ""
    stems = fixed_stems(question, question["prompt"][:gap[0]])
    return stems[-1] + value if stems else ""


def _gap_audio(question, gaps, values, standard):
    from .question_presentation import reviewed_completion_word
    from .sentence_annotations import sentence_annotation_plan

    if len(gaps) == 1:
        # A mixed-language prompt may have authorized just the gap, not its context.
        if standard == clean_utterance(values[0]) and not _END.search(standard):
            standard = ""
        if whole := reviewed_completion_word(question) or _compound_word(question, gaps[0], values[0]):
            return _pair(clean_utterance(whole), standard)

    # Work in original coordinates, before TTS removes dialogue labels or joins lines.
    sentence = question["prompt"]
    for (start, end), value in reversed(list(zip(gaps, values))):
        sentence = sentence[:start] + value + sentence[end:]
    plan = sentence_annotation_plan(sentence)
    if plan.get("status") != "precomputed" or plan.get("text") != sentence:
        plan = {}
    words = []
    surface = ""
    shift = 0
    for (start, end), value in zip(gaps, values):
        pos = start + shift
        shift += len(value) - (end - start)
        word = _gap_word(sentence, pos, pos + len(value), plan)
        if len(gaps) == 1 and (kana := gap_reading(question, value)):
            if group := count_group(sentence, pos, value, plan):
                left, right, word = group
                surface = sentence[left:right]
                voiced = sentence[:left] + word + sentence[right:]
            elif word in (value, value + "です"):
                voiced = contextual_sentence(sentence, pos, pos + len(value), kana)
                word = kana
            else:
                voiced = sentence
            if standard == clean_utterance(sentence):
                standard = clean_utterance(voiced)
        word = clean_utterance(word)
        if not word or _END.search(word):
            return AnswerCue(AnswerPlayback(sentence=standard))
        # A standalone kana would otherwise be pronounced as a kana name.
        if question.get("kind") == "grammar_cloze":
            word = _PARTICLES.get(word, word)
        words.append(word)
    return _pair("、".join(words), standard, surface)


def answer_playback(question, standard: str, *, result=None) -> AnswerPlayback:
    return answer_cue(question, standard, result=result).playback


def answer_cue(question, standard: str, *, result=None) -> AnswerCue:
    """Split the existing safe answer audio. Neither a submitted answer nor feedback is a speech source."""
    from .learning_practice_policy import practice_metadata_view
    from .learning_questions import LISTENING_KINDS, PRONUNCIATION_KINDS
    from .multi_cloze import is_cloze_question, specification
    from .question_presentation import has_public_prompt
    from .question_support import _ANSWER_GAP, learning_text_role

    if not standard:
        return AnswerCue(AnswerPlayback())
    kind = question.get("kind")
    if kind == "grammar_reorder" or question.get("input_mode") == "reorder":
        return AnswerCue(AnswerPlayback(sentence=standard))
    if kind in LISTENING_KINDS or kind in PRONUNCIATION_KINDS or not has_public_prompt(question):
        return _pair(standard, "")
    if is_cloze_question(question):
        spec = specification(question)
        gaps = [(slot["start"], slot["end"]) for slot in spec["slots"]]
        return _gap_audio(question, gaps, spec["accepted_combinations"][0], standard)

    prompt = question.get("prompt") or ""
    japanese = learning_text_role(question) == "study"
    answer = re.split(r"／| / ", str(question.get("answer") or ""), maxsplit=1)[0].strip()
    if japanese and learning_text_role(question, "answer") == "study":
        gaps = [match.span() for match in _ANSWER_GAP.finditer(prompt)]
        if len(gaps) == 1 and clean_utterance(answer):
            return _gap_audio(question, gaps, [answer], standard)

    if kind in {"vocab_reading", "vocab_reading_choice", "vocab_recall", "vocab_meaning",
                "vocab_orthography", "vocab_zh_ja_contrast"}:
        context = clean_utterance(prompt) if japanese and _END.search(prompt) and not question.get("guided") else ""
        variant = accepted_reading(question, result)
        if variant:
            standard = variant
        if context and kind in {"vocab_reading", "vocab_reading_choice", "vocab_meaning"}:
            mark = reading_target(question)
            exact = kind != "vocab_meaning"
            if mark and not exact:
                from .learning_content import learning_item_view
                cid = question.get("target_id")
                item = learning_item_view(cid) if isinstance(cid, str) else None
                exact = item and mark[2] == item["title"] and standard == item["reading"]
            if mark and exact and re.fullmatch("[ぁ-ゖァ-ヺー]+", standard) and re.search("[一-鿿]", mark[2]):
                context = clean_utterance(marked_sentence(prompt, mark, standard, question=question))
        return _pair(standard, context)

    if kind in {"grammar_transform", "grammar_meaning", "reading_comprehension"}:
        meta = practice_metadata_view(question)
        spans = meta["target_spans"] if meta else ()
        if kind == "grammar_transform" and len(spans) == 1:
            span = spans[0]
            # The older form_transformation family also uses mixed prompts.
            # Only replace a local mark in a readable Japanese sentence.
            if ((japanese or meta["task_family"] == "form_transformation") and clean_utterance(prompt)
                    and _END.search(prompt) and not _END.search(span["quote"]) and not _END.search(standard)):
                context = prompt[:span["start"]] + standard + prompt[span["end"]:]
                return _pair(standard, clean_utterance(context))
        if japanese and kind != "grammar_transform" and spans:
            focus = [clean_utterance(span["quote"]) for span in spans]
            if all(word and word in standard for word in focus):
                return _pair("、".join(_PARTICLES.get(part, part) for part in focus), standard)
    return _pair(standard, "")

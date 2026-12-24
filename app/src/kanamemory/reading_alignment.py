"""Bind spoken teaching text to the precise reading available for this occurrence."""
from __future__ import annotations

import re

from .result_readings import reading_target

_KANA = re.compile("[ぁ-ゖァ-ヺー]+")
_NUMBER = re.compile("[一二三四五六七八九十百千万]+")
_COUNTER = re.compile("[日人円時月分個冊回歳本枚匹年階台杯]")
_QUANTITY = re.compile(_NUMBER.pattern + _COUNTER.pattern)
_CONTEXT = {
    "一日": {"いちにち", "ついたち"}, "十分": {"じゅうぶん", "じゅっぷん", "じっぷん"},
    "一人": {"ひとり"}, "二人": {"ふたり"}, "七つ": {"ななつ"}, "七月": {"しちがつ"},
    "四月": {"しがつ"}, "九月": {"くがつ"}, "四時": {"よじ"}, "七時": {"しちじ", "ななじ"},
    "九時": {"くじ"}, "四": {"し", "よん"}, "七": {"しち", "なな"}, "九": {"きゅう", "く"},
}


def accepted_reading(question, result):
    """Return the licensed kana form, never arbitrary user text or another inflection."""
    if (question.get("kind") != "vocab_reading" or not result or result.get("correct") is not True
            or result.get("revealed") or question.get("guided")):
        return ""
    from .answer_policy.overlay import fold_katakana
    from .answer_policy.source import policy_for

    entered = result.get("answered_text")
    if not isinstance(entered, str):
        return ""
    entered = entered.strip()
    reference = question.get("answer") or ""
    if (not _KANA.fullmatch(entered) or not _KANA.fullmatch(reference)
            or fold_katakana(entered) == fold_katakana(reference)):
        return ""
    mark = reading_target(question)
    ending = re.search("[ぁ-ゖ]+$", mark[2]) if mark else None
    for form in policy_for(question).accepted:
        if (_KANA.fullmatch(form) and fold_katakana(form) == fold_katakana(entered)
                and not (ending and not form.endswith(ending[0]))):
            return form
    return ""


def gap_reading(question, word):
    """Use complete answer ruby, including following kana."""
    if question.get("kind") not in ("vocab_usage", "vocab_context_choice") or word != question.get("answer"):
        return ""
    if not re.search("[一-鿿]", word):
        return ""
    from .answer_furigana import answer_form
    display, spans = answer_form(question)
    if display != word or not spans:
        return ""
    spoken = word
    for a, b, reading in reversed(spans):
        spoken = spoken[:a] + reading + spoken[b:]
    return spoken if _KANA.fullmatch(spoken) else ""


def contextual_sentence(prompt, a, b, reading):
    """Replace one marked word without splitting a following counter or an adjacent compound."""
    if _COUNTER.fullmatch(prompt[a:b]) and _NUMBER.fullmatch(prompt[max(0, a-1):a]):
        return prompt
    if _NUMBER.fullmatch(prompt[a:b]) and (re.match("[一-鿿々]", prompt[b:]) or _NUMBER.fullmatch(prompt[max(0, a-1):a])):
        return prompt
    return prompt[:a] + reading + prompt[b:]


def marked_sentence(prompt, mark, reading):
    """Keep the short answer isolated. Only expand its quantity in full-sentence playback."""
    a, b, word = mark
    text = contextual_sentence(prompt, a, b, reading)
    if text == prompt and (_NUMBER.fullmatch(word) or _COUNTER.fullmatch(word)):
        from .sentence_annotations import sentence_annotation_plan
        if group := count_group(prompt, a, word, sentence_annotation_plan(prompt)):
            left, right, kana = group
            return prompt[:left] + kana + prompt[right:]
    return text


def count_group(sentence, start, value, plan):
    """Bind either part of a split quantity to one whole, attested reading."""
    if plan.get("status") != "precomputed" or plan.get("text") != sentence:
        return None
    for part in plan.get("segments", ()):
        a, b = part["start"], part["end"]
        word, kana = part["surface"], part.get("reading")
        if (0 <= a <= start and start + len(value) <= b <= len(sentence)
                and word != value and sentence[a:b] == word and _QUANTITY.fullmatch(word)
                and not _NUMBER.fullmatch(sentence[max(0, a-1):a])
                and kana and _KANA.fullmatch(kana) and part.get("review_status") != "pending"):
            return a, b, kana
    return None


def example_speech(text, plan):
    """Selected contextual corrections only. Never speak an entire analyzer transcription."""
    if plan.get("text") != text or plan.get("status") not in ("precomputed", "candidate"):
        return text
    for segment in reversed(plan.get("segments", ())):
        surface = segment["surface"]
        fixed = (segment.get("speak_reading") is True
                 and segment.get("reading_source_id") == "curated-reading-reference")
        a, b = segment["start"], segment["end"]
        reading = segment.get("reading")
        if not fixed and reading not in _CONTEXT.get(surface, ()):
            continue
        if (reading and _KANA.fullmatch(reading) and surface == text[a:b]
                and re.search("[一-鿿]", surface) and segment.get("review_status") != "pending"):
            text = contextual_sentence(text, a, b, reading)
    return text

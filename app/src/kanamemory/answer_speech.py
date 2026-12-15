"""Read-only answer speech projection, separate from labels and grading.

Only callers that already know the field's language may pass ordinary Japanese
text. Pronunciation labels have a weaker contract: they can contain Chinese,
IPA, counts or diagrams despite their Japanese typeface. Those labels need a
Japanese answer or an explicit Japanese stimulus; we never read feedback or
guess an utterance from a lesson's unrelated example.
"""
from __future__ import annotations

import re
from unicodedata import normalize

from .multi_cloze import answer_label, is_cloze_question, specification

_KANA = r"ぁ-ゖァ-ヺーゝゞヽヾ"
_HAN = r"\u3400-\u4dbf\u4e00-\u9fff々〆"
_PUNCTUATION = "。、,.！？!?「」『』・… 　"
_CHINESE_PUNCT = re.compile(r"[，；“”‘’]")
_QUOTED_EXPR = re.compile(r"「([^「」]+)」|『([^『』]+)』")
_ANY_KANA = re.compile(rf"[{_KANA}]")
_ANY_HAN = re.compile(rf"[{_HAN}]")
_GAP = re.compile(r"（\s*）|\(\s*\)|_{2,}|＿{2,}|（[①-⑥1-6]）|［[1-6]］")
_ACCENT = re.compile(r"\[[0-9０-９]+\]|［[0-9０-９]+］|[⓪①-⑳]")
_RUBY_WORD = re.compile(rf"([{_HAN}]+[{_KANA}]*)[（(]([{_KANA}]+)[）)]\Z")
_RUBY_KANJI = re.compile(rf"([{_HAN}]+)[（(]([{_KANA}]+)[）)]")
_PARTICLE_NOTE = re.compile(r"(?<=[はへを])[（(](?:wa|e|o|wo)[）)]")
_JAPANESE = re.compile(rf"[{_KANA}{_HAN}0-9０-９{re.escape(_PUNCTUATION)}]+\Z")
# Speaker label of a dialogue line (A：…, B：…): a display mark, never spoken.
_SPEAKER = re.compile(r"^[ \t　]*[A-ZＡ-Ｚ][：:][ \t　]*", re.MULTILINE)
_SPEAKER_INLINE = re.compile(r"(?<=[。！？!?])[ \t　]*[A-ZＡ-Ｚ][：:][ \t　]*")
_KANA_UTTERANCE = re.compile(rf"[{_KANA}{re.escape(_PUNCTUATION)}]+\Z")
# Turn boundary in a dialogue utterance (explicit newline or space inserted after sentence punctuation
# when clean_utterance joins A/B dialogue lines) and textbook polite questions ending with か。.
_TTS_TURN_SPLIT = re.compile(r"\r?\n+|(?<=[。！？!?])[ \t　]+")
_POLITE_QUESTION_PERIOD = re.compile(
    r"(です|ます|ません|ました|ませんでした|でしょう|ましょう|でした)か。"
)
TURN_PAUSE_MS = 320


def is_chinese_narrative(value: str) -> bool:
    """True when ``value`` is Chinese prose (optionally quoting a Japanese expression in 「...」).

    Guards Japanese TTS against Chinese scenario prompts such as:
    ``谈完事情准备起身离开老师的办公室，出门告别时对老师说「失礼ですが」。``
    Pure Japanese sentences (even with long kanji compounds like 毎日二時間勉強します) contain
    kana outside quotes, and short pure-kanji words/dialogues (三百, 先生、乾杯！) carry either
    fewer than 6 Hanzi or the Japanese enumeration comma ``、``.
    """
    if not isinstance(value, str) or not value.strip():
        return False
    if _CHINESE_PUNCT.search(value):
        return True
    outside = _QUOTED_EXPR.sub("", value)
    outside = _SPEAKER.sub("", outside)
    outside = _SPEAKER_INLINE.sub(" ", outside)
    return not _ANY_KANA.search(outside) and "、" not in outside and len(_ANY_HAN.findall(outside)) >= 6


def extract_quoted_japanese(value: str) -> str:
    """Extract spoken Japanese phrase(s) inside 「...」/『...』 from a Chinese scenario prompt."""
    if not isinstance(value, str) or not value.strip():
        return ""
    parts = []
    for match in _QUOTED_EXPR.finditer(value):
        inner = (match.group(1) or match.group(2) or "").strip()
        if not inner or _CHINESE_PUNCT.search(inner):
            continue
        if not _ANY_KANA.search(inner) and len(_ANY_HAN.findall(inner)) > 3:
            continue
        cleaned = clean_utterance(inner)
        if cleaned:
            parts.append(cleaned)
    return "、".join(dict.fromkeys(parts))


def clean_utterance(value: str) -> str:
    """Remove known display marks, or stay silent on unresolved notation.

    Retain lexical digits, Japanese long vowels and small kana. This is not a
    language detector and must not be used as a global TTS text filter.
    """
    if not isinstance(value, str) or not value.strip():
        return ""
    value = normalize("NFC", value).strip()
    if is_chinese_narrative(value):
        return ""
    # A short dialogue is read line after line without its speaker labels.
    value = _SPEAKER.sub("", value)
    value = _SPEAKER_INLINE.sub(" ", value)
    # A missing answer must not become a plausible but incomplete sentence.
    if _GAP.search(value):
        return ""
    # Spaced middot separates answer metadata, never the lexical Japanese ・.
    value = value.split(" · ", 1)[0].strip()
    value = _ACCENT.sub("", value)
    ruby = _RUBY_WORD.fullmatch(value)
    value = ruby[2] if ruby else _RUBY_KANJI.sub(lambda match: match[2], value)
    value = _PARTICLE_NOTE.sub("", value)
    value = re.sub(r"^[✓✔✗✘○×]\s*", "", value)
    value = re.sub(r"[↑↓↗↘ꜛꜜ‾¯_|｜]", "", value)
    # A final arrow can denote a level pitch. An internal arrow is a diagram
    # or a transformation, not a sentence, and is rejected below.
    value = value.rstrip("→ ")
    value = re.sub(r"(?<![0-9０-９])-+(?![0-9０-９])", "", value)
    value = re.sub(r"\s+", " ", value).strip()
    if not _JAPANESE.fullmatch(value) or not re.search(rf"[{_KANA}{_HAN}]", value):
        return ""
    return value


def pronunciation_utterance(question: dict, public_text: str) -> str:
    """Use the current question's speech, never its analytical answer label."""
    if is_cloze_question(question):
        # These exercises often place a word above two analytical response
        # slots (IPA and mora count). Only that explicit stimulus can be read.
        prompt = question.get("prompt", "")
        first_line = prompt.split("\n", 1)[0]
        spec = specification(question)
        slots = spec["slots"]
        if public_text and all(slot["start"] > len(first_line) for slot in slots):
            # A first slot can be the actual reading/contraction, followed by
            # an analytical count. Prefer it over an uncorrected stimulus.
            spoken = _pronunciation_answer(spec["accepted_combinations"][0][0], question)
            if spoken and question.get("text_roles", {}).get("answer") == "study":
                return spoken
            return _pronunciation_stimulus(first_line)
        return ""
    answer = _pronunciation_answer(question.get("answer", ""), question)
    # Typeface alone cannot authorize Chinese rule explanations, IPA or counts.
    if answer and question.get("text_roles", {}).get("answer") == "study":
        if public_text and len(_GAP.findall(public_text)) == 1:
            return clean_utterance(_GAP.sub(lambda match: answer, public_text))
        stimulus = _pronunciation_stimulus(public_text)
        # A mora divider is removable only when the unsegmented current word
        # proves its role. Genuine lexical middots remain intact elsewhere.
        if "・" in answer and answer.replace("・", "") == stimulus:
            return stimulus
        return answer
    return _pronunciation_stimulus(public_text)


def _pronunciation_stimulus(value: str) -> str:
    if not value:
        return ""
    return clean_utterance(value.replace("／", "、").replace(" / ", "、"))


def _pronunciation_answer(value: str, question: dict) -> str:
    variants = [clean_utterance(part.strip()) for part in re.split(r"／| / ", value)]
    # Mixed-writing answers are licensed only for the existing word-form
    # conversion curriculum. Elsewhere a kana can occur in Chinese analysis,
    # so neither its presence nor its typeface establishes speech permission.
    conversion = str(question.get("target_id", "")).startswith("pronunciation:contraction_")
    if not all(part and re.search(rf"[{_KANA}]", part) for part in variants):
        return ""
    if not conversion and any(not _KANA_UTTERANCE.fullmatch(part) for part in variants):
        return ""
    # Alternative pitch annotations can reduce to exactly the same utterance.
    return "、".join(dict.fromkeys(variants))


def completed_cloze_utterance(question: dict) -> str:
    """Canonical Japanese completion; no serialized arrays or classifier rows."""
    return clean_utterance(answer_label(question))


_SCENE = re.compile(r"^（[^（）\r\n]{1,40}）\s*")
_TURN = re.compile(r"([A-ZＡ-Ｚ]|先生|学生|母|子供|医者|田中|李)[：:]\s*(.+)")
_MEANING_SCENE = re.compile(rf"（[{_HAN}{_KANA}]{{1,38}}(?:に|で|を見て|を見ながら|の規則|の紙)）")
_MEANING_SPEAKER = re.compile(
    r"(?:[A-ZＡ-Ｚ]|学生[AB]?|先生|店員|医者|受付(?:の人)?|社長|ニュース|(?:案内|交番|駅)の人|"
    r"田中|山田|李(?:さん)?|母|父|祖母|祖父|子供|兄|姉|弟|妹|男|女|彼女)[：:]"
)


def meaning_scene_utterance(prompt: str, targets, *, passage=False) -> str:
    """Recover complete Japanese lines from a reviewed meaning prompt, never its scene or labels."""
    scene = _MEANING_SCENE.match(prompt)
    offset = scene.end() if scene else 0
    lines = prompt[offset:].split("\n")
    if not targets or not 1 <= len(lines) <= 4:
        return ""
    turns, ranges = [], []
    for line in lines:
        label = _MEANING_SPEAKER.match(line)
        if not label and (not scene or len(lines) != 1):
            return ""
        start = label.end() if label else 0
        text = line[start:].strip()
        if (not text.endswith(("。", "！", "？", "!", "?")) or not _ANY_KANA.search(text)
                or clean_utterance(text) != text):
            return ""
        turns.append(text)
        ranges.append((offset + start, offset + len(line)))
        offset += len(line) + 1
    # Finding a fact can mark the entire passage to avoid hinting at the
    # answer. All turns above must still have intact, speakable bodies.
    whole = passage and len(targets) == 1 and targets[0]["quote"] == prompt
    if not whole and not all(any(a <= span["start"] < span["end"] <= b for a, b in ranges) for span in targets):
        return ""
    return " ".join(turns)


def completed_dialogue_utterance(prompt: str, answer: str) -> str:
    """Recover spoken lines of a reviewed dialogue when labels prevent ordinary completion."""
    script = _SCENE.sub("", prompt.strip(), count=1)
    if len(_GAP.findall(script)) != 1 or not answer:
        return ""
    lines = script.splitlines()
    if not 2 <= len(lines) <= 4:
        return ""
    turns = []
    speakers = set()
    for line in lines:
        match = _TURN.fullmatch(line.strip())
        if not match:
            return ""
        speaker, text = match.groups()
        text = _GAP.sub(lambda _: answer, text)
        if not text.endswith(("。", "！", "？", "!", "?")) or not _ANY_KANA.search(text):
            return ""
        text = clean_utterance(text)
        if not text:
            return ""
        speakers.add(speaker)
        turns.append(text)
    return " ".join(turns) if len(speakers) > 1 else ""


def tts_speech_segments(text: str, language: str = "ja") -> list[str]:
    """Prepare spoken segment(s) for TTS synthesis without mutating display or grading text.

    For Japanese dialogues (multi-line ``A：…\\nB：…`` or space-separated turns produced by
    ``clean_utterance``), splits turns into separate utterances so neural TTS engines do not
    co-articulate/clip the end of turn 1 into turn 2, strips leading speaker labels (``A：``/``B：``),
    and projects textbook polite question endings (``ですか。`` / ``ますか。`` / ``でしょうか。`` etc.)
    to ``？`` at synthesis time so Android Google TTS articulates the final ``か`` clearly instead
    of swallowing it under falling declarative prosody. Non-Japanese text is passed through as-is.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    if language != "ja":
        return [text]
    segments = []
    for raw_part in _TTS_TURN_SPLIT.split(text.strip()):
        part = raw_part.strip()
        if not part:
            continue
        stripped = _SPEAKER.sub("", part).strip()
        if stripped and (_ANY_KANA.search(stripped) or _ANY_HAN.search(stripped)):
            part = stripped
        part = _POLITE_QUESTION_PERIOD.sub(r"\1か？", part)
        if part:
            segments.append(part)
    return segments or [text.strip()]


def answer_replay_segments(utterance: str) -> tuple[str, ...]:
    """Expose only complete Japanese turns already separated by the standard answer TTS."""
    segments = tts_speech_segments(utterance)
    if not 2 <= len(segments) <= 4:
        return ()
    if not all(part.endswith(("。", "！", "？", "!", "?")) and _ANY_KANA.search(part)
               and clean_utterance(part) == part for part in segments):
        return ()
    return tuple(segments)


def word_dialogue_segments(prompt: str) -> tuple[str, ...]:
    """Two explicit speaker turns only. Never turn an unlabeled gloss into word audio."""
    lines = prompt.splitlines()
    if len(lines) != 2:
        return ()
    turns = []
    for label, line in zip(("A", "B"), lines):
        match = _SPEAKER.match(line)
        if not match or normalize("NFKC", match.group().strip())[0] != label:
            return ()
        text = line[match.end():].strip()
        if not text or clean_utterance(text) != text:
            return ()
        turns.append(text)
    segments = answer_replay_segments("\n".join(turns))
    return segments if len(segments) == 2 else ()

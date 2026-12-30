"""Read-only, cross-lesson sentence comparison. Absence never certifies novelty."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from itertools import chain
import json
import re

from ..question_presentation import has_public_prompt, typed_gap_parts
from ..question_sentences import reading_transcript, spoken_segments, spoken_units

KINDS = frozenset({"listening_comprehension", "grammar_audio_meaning"})
_SOURCE_NAMES = ("阅读题", "阅读自测", "听力播放", "讲解例句", "重排答案", "练习记录", "个人摘录")
_GAP = re.compile(r"（\s*）|\(\s*\)|_{2,}|＿{2,}")


def _object(raw):
    if not isinstance(raw, str):
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _field(data, key):
    return data.get(key) if isinstance(data, dict) else None


def _context(question):
    context = _field(question.get("practice"), "context_id")
    return context.strip() if isinstance(context, str) else ""


@dataclass
class Match:
    sources: set[str] = field(default_factory=set)
    other_lesson: bool = False
    shared_part: bool = False
    shared_context: bool = False
    part_sources: set[str] = field(default_factory=set)
    part_numbers: set[int] = field(default_factory=set)

    def lines(self):
        if self.sources:
            scope = "（含其他课）" if self.other_lesson else ""
            return ("相同原句" + scope + " · " + "、".join(s for s in _SOURCE_NAMES if s in self.sources),)
        if self.shared_part:
            labels = "、".join(s for s in _SOURCE_NAMES if s in self.part_sources)
            positions = "、".join(str(n) for n in sorted(self.part_numbers)[:5])
            if positions:
                more = "等" if len(self.part_numbers) > 5 else ""
                return (f"第 {positions} 句{more}也出现在{labels}中，整段不同。",)
            return ("其他记录里有相同句段，整段不同。",)
        if self.shared_context:
            return ("其他题有相同场景标记，未找到相同原句。",)
        return ("保留的课程记录中未找到相同原句。",)


def _complete_prompt(kind, question):
    text = question["prompt"]
    if not _GAP.search(text):
        return text
    answer = question.get("answer")
    if (len(_GAP.findall(text)) != 1 or not isinstance(answer, str) or not answer.strip()
            or any(mark in answer for mark in ("/", "／", "\n", "\r"))):
        return ""
    if kind in ("controlled_sentence_production", "grammar_transform"):
        # These kinds can also require a complete rewrite, even with a visible blank.
        if not typed_gap_parts(dict(question, kind=kind)):
            return ""
    elif kind not in ("grammar_cloze", "vocab_usage", "vocab_context_choice"):
        return ""
    return _GAP.sub(lambda _: answer, text)


def _reconstructed_sentence(question):
    """Only count a complete reviewed sentence that uses each displayed block once."""
    meta = question.get("practice")
    answer, blocks = question.get("answer"), question.get("choices")
    if (question.get("kind") != "grammar_reorder" or question.get("input_mode") != "reorder"
            or not has_public_prompt(question) or question.get("requires_audio")
            or not isinstance(meta, dict) or meta.get("reviewed") is not True
            or meta.get("schema_version") != 1 or meta.get("task_family") != "sentence_reconstruction"
            or not isinstance(answer, str) or not re.search(r"[ぁ-ゖァ-ヺ]", answer)
            or not isinstance(blocks, (list, tuple)) or not 2 <= len(blocks) <= 12
            or not all(isinstance(block, str) and block.strip() for block in blocks)
            or sum(map(len, blocks)) != len(answer)):
        return ""

    @lru_cache(maxsize=None)
    def fits(offset, remaining):
        return not remaining or any(
            answer.startswith(blocks[i], offset)
            and fits(offset + len(blocks[i]), remaining[:j] + remaining[j + 1:])
            for j, i in enumerate(remaining))

    return answer if fits(0, tuple(range(len(blocks)))) else ""


def _remember_template(seen, cid, question):
    if seen is None or question.get("ability") not in ("use", "application"):
        return
    digest = _field(question.get("practice_source"), "template_sha256")
    if isinstance(digest, str) and digest and cid == question.get("target_id"):
        seen.add((cid, digest))


def _lesson_sources(payload, checkpoint):
    """Match supplementary examples only to exact texts in this retained snapshot."""
    if not checkpoint.get("instruction_exposed_at_utc"):
        return
    primary = _field(payload.get("instruction"), "example")
    if isinstance(primary, str) and primary.strip():
        yield primary
    ids = checkpoint.get("shown_example_ids")
    if (payload.get("family") != "grammar" or not isinstance(payload.get("instruction"), dict)
            or not isinstance(ids, list) or not ids or not all(isinstance(key, str) for key in ids)):
        return
    from ..example_catalogue import example_identity
    from ..structured_lessons import grammar_intro_examples
    shown = set(ids)
    for row in grammar_intro_examples(payload):
        text = row["example"]
        if text != primary and row["example_text_role"] == "study" and example_identity(text) in shown:
            yield text


def _sources(rows, exclude_id, *, seen=None):
    for row in rows:
        payload = _object(row["snapshot_json"])
        if row["source"] == "lesson":
            for text in _lesson_sources(payload, _object(row["draft_json"])):
                yield row["content_id"], "讲解例句", text, ""
            continue
        if row["source"] == "practice":
            question = payload.get("assessment_question")
            if not isinstance(question, dict) or (exclude_id and payload.get("question_id") == exclude_id):
                continue
            if exclude_id and question.get("id") == exclude_id:
                continue
            audio = question.get("audio_text")
            if audio and payload.get("course_audio_played") is not True:
                # Legacy practice rows retained the stimulus, not whether playback succeeded.
                continue
            text = audio or (question.get("prompt") if has_public_prompt(question) else "")
            if text:
                _remember_template(seen, row["content_id"], question)
            if not audio and (sentence := _reconstructed_sentence(question)):
                yield row["content_id"], "重排答案", sentence, _context(question)
            if not audio and isinstance(text, str) and _GAP.search(text):
                # An archived blank is not the shorter sentence obtained by deleting the gap.
                text = _complete_prompt(question.get("kind"), question)
            yield row["content_id"], "练习记录", text, _context(question)
            continue
        draft = _object(row["draft_json"])
        result = _object(row["result_json"])
        outcome = result.get("outcome")
        answered = outcome in ("correct", "incorrect", "revealed", "unresolved")
        if payload.get("audio_text"):
            if (draft.get("audio_ok") is True or (outcome not in ("device_failure", "cancelled", "invalid")
                    and _field(result.get("presentation"), "audio_used") is True)):
                yield row["content_id"], "听力播放", payload["audio_text"], _context(payload)
            elif outcome == "cancelled" and draft.get("transcript_shown") is True:
                # The grammar exercise displays the dialogue with its speaker labels.
                # Index the text actually shown, never infer successful audio playback.
                if text := reading_transcript(payload):
                    yield row["content_id"], "阅读自测", text, _context(payload)
            continue
        if not (answered or draft.get("presented") is True) or not has_public_prompt(payload):
            continue
        text = payload.get("prompt")
        if not isinstance(text, str):
            continue
        if text.strip():
            # An opened gap already exposed the exercise even without its solution.
            _remember_template(seen, row["content_id"], payload)
        if outcome in ("correct", "incorrect", "revealed") and (sentence := _reconstructed_sentence(payload)):
            yield row["content_id"], "重排答案", sentence, _context(payload)
        # A displayed gap is not exposure to the completed sentence.
        if _GAP.search(text):
            text = _complete_prompt(payload.get("kind"), payload) if answered else ""
            if not text:
                continue
            channel = "练习记录"
        else:
            channel = "阅读题"
        yield row["content_id"], channel, text, _context(payload)


def course_exposures(rows, *, segments=None):
    """Exact course matches, optionally indexing substantial parts separately in the same scan."""
    seen = set()
    keys = set()
    utterances = set()
    for _, _, text, _ in _sources(rows, "", seen=seen):
        if not isinstance(text, str) or text in utterances:
            continue
        utterances.add(text)
        key, parts = spoken_units(text)
        if key:
            keys.add(key)
            if segments is not None:
                segments.update(parts)
    return frozenset(keys), frozenset(seen)


def merge_exposures(rows, payloads, *, segments):
    """Union newly observed sources with distinct committed sentence facts."""
    keys, seen = course_exposures(rows, segments=segments)
    keys, seen = set(keys), set(seen)
    for (payload,) in payloads:
        texts, templates, parts = json.loads(payload)
        keys.update(texts)
        seen.update(map(tuple, templates))
        segments.update(parts)
    return frozenset(keys), frozenset(seen)


def exposed_utterances(rows):
    return course_exposures(rows)[0]


def transfer_utterance(kind, raw):
    """Compare the original scene, or a single completed gap, with retained course exposures."""
    text = raw.get("prompt")
    if not has_public_prompt(raw) or not isinstance(text, str):
        return ""
    return spoken_units(_complete_prompt(kind, raw))[0]


def compare(queries, candidates, *, exclude_id="", personal_quotes=()):
    """One streaming pass for a batch of candidate stimuli, independent of the recent feed."""
    targets = []
    for candidate in candidates:
        key, parts = spoken_units(candidate.get("audio_text"))
        if not key:
            raise ValueError("没有可核对的听力原句。")
        # Number only the current audio, never show a different lesson or a private quotation.
        targets.append((key, parts, spoken_segments(candidate["audio_text"]),
                        _context(candidate), candidate.get("target_id"), Match()))
    if not targets:
        return ()
    course = _sources(queries.course_sentence_sources(exclude_id), exclude_id)
    personal = ((None, "个人摘录", quote, "") for quote in personal_quotes)
    for cid, channel, text, context in chain(course, personal):
        key, parts = spoken_units(text)
        if not key:
            continue
        for target, units, segments, scene, lesson, match in targets:
            if key == target:
                match.sources.add(channel)
                match.other_lesson |= bool(lesson and cid and cid != lesson)
            elif common := parts.intersection(units):
                match.shared_part = True
                match.part_sources.add(channel)
                match.part_numbers.update(i for i, segment in enumerate(segments, 1) if segment in common)
            elif scene and scene == context:
                match.shared_context = True
    return tuple(entry[-1] for entry in targets)


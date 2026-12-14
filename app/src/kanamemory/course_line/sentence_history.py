"""Read-only, cross-lesson sentence comparison. Absence never certifies novelty."""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import chain
import json
import re

from ..question_presentation import has_public_prompt
from ..question_sentences import spoken_units

KINDS = frozenset({"listening_comprehension", "grammar_audio_meaning"})
_SOURCE_NAMES = ("阅读题", "听力播放", "讲解例句", "练习记录", "个人摘录")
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

    def lines(self):
        if self.sources:
            scope = "（含其他课）" if self.other_lesson else ""
            return ("相同原句" + scope + " · " + "、".join(s for s in _SOURCE_NAMES if s in self.sources),)
        if self.shared_part:
            return ("其他记录里有相同句段，整段不同。",)
        if self.shared_context:
            return ("其他题有相同场景标记，未找到相同原句。",)
        return ("保留的课程记录中未找到相同原句。",)


def _complete_prompt(kind, text, answer):
    if not _GAP.search(text):
        return text
    if (kind not in ("grammar_cloze", "vocab_usage", "vocab_context_choice")
            or len(_GAP.findall(text)) != 1 or not isinstance(answer, str)):
        return ""
    return _GAP.sub(lambda _: answer, text)


def _remember_template(seen, cid, question):
    if seen is None or question.get("ability") not in ("use", "application"):
        return
    digest = _field(question.get("practice_source"), "template_sha256")
    if isinstance(digest, str) and digest and cid == question.get("target_id"):
        seen.add((cid, digest))


def _sources(rows, exclude_id, *, seen=None):
    for row in rows:
        payload = _object(row["snapshot_json"])
        if row["source"] == "lesson":
            if _object(row["draft_json"]).get("instruction_exposed_at_utc"):
                yield row["content_id"], "讲解例句", _field(payload.get("instruction"), "example"), ""
            continue
        if row["source"] == "practice":
            question = payload.get("assessment_question")
            if not isinstance(question, dict) or (exclude_id and payload.get("question_id") == exclude_id):
                continue
            if exclude_id and question.get("id") == exclude_id:
                continue
            text = question.get("audio_text") or (question.get("prompt") if has_public_prompt(question) else "")
            if text:
                _remember_template(seen, row["content_id"], question)
            yield row["content_id"], "练习记录", text, _context(question)
            continue
        draft = _object(row["draft_json"])
        result = _object(row["result_json"])
        outcome = result.get("outcome")
        answered = outcome in ("correct", "incorrect", "revealed", "unresolved")
        if payload.get("audio_text"):
            if draft.get("audio_ok") is True or _field(result.get("presentation"), "audio_used") is True:
                yield row["content_id"], "听力播放", payload["audio_text"], _context(payload)
            continue
        if not (answered or draft.get("presented") is True) or not has_public_prompt(payload):
            continue
        text = payload.get("prompt")
        if not isinstance(text, str):
            continue
        if text.strip():
            # An opened gap already exposed the exercise even without its solution.
            _remember_template(seen, row["content_id"], payload)
        # A displayed gap is not exposure to the completed sentence.
        if _GAP.search(text):
            text = _complete_prompt(payload.get("kind"), text, payload.get("answer")) if answered else ""
            if not text:
                continue
            channel = "练习记录"
        else:
            channel = "阅读题"
        yield row["content_id"], channel, text, _context(payload)


def course_exposures(rows):
    """Exact course matches for one planning pass. No personal material or partial matches."""
    seen = set()
    keys = frozenset(key for _, _, text, _ in _sources(rows, "", seen=seen) if (key := spoken_units(text)[0]))
    return keys, frozenset(seen)


def exposed_utterances(rows):
    return course_exposures(rows)[0]


def transfer_utterance(kind, raw):
    """Compare the original scene, or a single completed gap, with retained course exposures."""
    text = raw.get("prompt")
    if not has_public_prompt(raw) or not isinstance(text, str):
        return ""
    return spoken_units(_complete_prompt(kind, text, raw.get("answer")))[0]


def compare(queries, candidates, *, exclude_id="", personal_quotes=()):
    """One streaming pass for a batch of candidate stimuli, independent of the recent feed."""
    targets = []
    for candidate in candidates:
        key, parts = spoken_units(candidate.get("audio_text"))
        if not key:
            raise ValueError("没有可核对的听力原句。")
        targets.append((key, parts, _context(candidate), candidate.get("target_id"), Match()))
    if not targets:
        return ()
    course = _sources(queries.course_sentence_sources(exclude_id), exclude_id)
    personal = ((None, "个人摘录", quote, "") for quote in personal_quotes)
    for cid, channel, text, context in chain(course, personal):
        key, parts = spoken_units(text)
        if not key:
            continue
        for target, units, scene, lesson, match in targets:
            if key == target:
                match.sources.add(channel)
                match.other_lesson |= bool(lesson and cid and cid != lesson)
            elif parts.intersection(units):
                match.shared_part = True
            elif scene and scene == context:
                match.shared_context = True
    return tuple(entry[-1] for entry in targets)


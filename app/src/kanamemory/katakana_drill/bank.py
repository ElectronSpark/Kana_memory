"""Bind reviewed loanword tasks to existing senses. No inference from the title."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import unicodedata

from ..answer_input import katakana
from ..loanword_origins import language_name
from ..pitch_accent import morae

RULES = frozenset("mora cluster epenthesis long sokuon nasal small clipping shift compound derivation".split())
AXES = ("rule", "spelling", "restore")


def _text(value, limit=128):
    if not (isinstance(value, str) and 0 < len(value) <= limit and value.strip() == value
            and value.replace("　", " ").isprintable() and unicodedata.is_normalized("NFC", value)):
        raise ValueError("invalid loanword field")
    return value


def _sequence(values):
    if not isinstance(values, (tuple, list)):
        raise ValueError("expected an array")
    return tuple(values)


def _strings(values):
    return tuple(_text(x) for x in _sequence(values))


@dataclass(frozen=True)
class Entry:
    course_id: str
    sense_id: str
    reading_id: str
    reading: str
    mora: tuple[str, ...]
    rules: tuple[str, ...]
    sources: tuple[tuple[str, str], ...]
    full_form: str
    focus_sense_id: str


def bind(entry, lesson):
    """Check the supplied active lesson, including the reading variant actually heard."""
    if not isinstance(entry, Mapping) or not isinstance(lesson, Mapping):
        raise ValueError("missing active lesson")
    cid = _text(entry.get("course_id"), 1024)
    sense = _text(entry.get("sense_id"), 1024)
    focus = _text(entry.get("focus_sense_id", sense), 1024)
    reading = _text(entry.get("reading"))
    rid = _text(entry.get("reading_id"), 1024)
    beats = _strings(entry.get("mora"))
    rules = _strings(entry.get("rule_ids"))
    if (lesson.get("family") != "word" or lesson.get("id") != cid
            or lesson.get("content_id", cid) != cid or lesson.get("sense_id") != sense
            or reading not in (lesson.get("reading"), *_sequence(lesson.get("accepted_readings") or ()))
            or rid != _text(entry.get("entry_id"), 880) + "/" + reading
            or not beats or beats != morae(reading) or not set(rules) <= RULES
            or any(not ("ァ" <= c <= "ヺ" or c == "ー") for c in reading)):
        raise ValueError("stale or invalid loanword binding")
    sources = []
    for row in _sequence(entry.get("sources", ())):
        if not isinstance(row, Mapping):
            raise ValueError("invalid source")
        lang = _text(row.get("language"), 16)
        if not language_name(lang):
            raise ValueError("unknown source language")
        # Components of a compound must never become answers for the whole word.
        word = _text(row.get("word"))
        if not row.get("part"):
            sources.append((lang, word))
    full = _text(entry["full_form"]) if entry.get("full_form") else ""
    return Entry(cid, sense, rid, reading, beats, rules, tuple(sources), full, focus)


def normalize(value, foreign):
    # Do not collapse long vowels, small kana, scripts or unreviewed accent differences.
    text = unicodedata.normalize("NFC", value.strip())
    return " ".join(text.lower().split()) if foreign else text


@dataclass(frozen=True)
class Card:
    entry: Entry
    task_id: str
    axis: str
    prompt: str
    rule_id: str
    span: tuple[int, int]
    answers: tuple[str, ...]
    inferences: tuple[str, ...]
    choices: tuple[str, ...]
    explanation: str
    restore: str
    listening: bool

    @property
    def key(self):
        # Stale rounds cannot silently resume against a replacement prompt or key.
        snapshot = asdict(self)
        # A lesson's contextual sense never changes a verified sound-only task.
        if self.entry.focus_sense_id == self.entry.sense_id or self.listening:
            del snapshot["entry"]["focus_sense_id"]
        if not self.listening:
            del snapshot["listening"]
        data = json.dumps(snapshot, ensure_ascii=False, sort_keys=True)
        return sha256(data.encode()).hexdigest()

    @property
    def foreign(self):
        return self.axis == "restore" and self.restore != "full"

    def norm(self, value):
        return normalize(value, self.foreign)

    @property
    def label(self):
        if self.axis == "restore":
            if self.restore == "full":
                return "还原日语全称"
            return "还原原词" if self.restore == "any" else "还原" + language_name(self.restore) + "原词"
        return "写出片假名" if self.axis == "spelling" else "应用规律"

    def front(self):
        return {"prompt": self.prompt, "instruction": self.label, "choices": list(self.choices)}

    def solution(self):
        a, b = self.span
        return {"answers": list(self.answers), "explanation": self.explanation,
                "beats": [{"text": x, "highlight": a <= i < b} for i, x in enumerate(self.entry.mora)]}


def make_card(entry, task_id, axis, prompt, *, rule_id="", span=None, target="", aliases=(),
              inferences=(), choices=(), explanation="", language="", full=False, listening=False):
    """Only call for reviewed tasks. Source/full form are explicit opt-in targets."""
    if (not isinstance(entry, Entry) or axis not in AXES or type(full) is not bool
            or type(listening) is not bool or listening and axis == "restore"):
        raise ValueError("invalid loanword task")
    if axis != "restore" and (language or full) or axis != "rule" and (rule_id or target or span is not None):
        raise ValueError("unrelated task fields")
    if _text(task_id).endswith(".beat") and (axis != "rule" or rule_id not in {"mora", "nasal"}):
        raise ValueError("unexpected abbreviation beat task")
    restore = ""
    left, right = 0, len(entry.mora)
    if axis == "rule":
        if rule_id not in entry.rules:
            raise ValueError("unbound rule")
        left, right = _sequence(span)
        if type(left) is not int or type(right) is not int or not 0 <= left < right <= len(entry.mora):
            raise ValueError("invalid mora span")
        answers = (_text(target) if target else "".join(entry.mora[left:right]),)
    elif axis == "spelling":
        answers = (entry.reading,)
    elif full:
        if language or not entry.full_form:
            raise ValueError("no unambiguous full form")
        answers = (entry.full_form,)
        restore = "full"
    else:
        answers = tuple(w for lang, w in entry.sources if not language or language == lang)
        if not answers or language and not language_name(language):
            raise ValueError("missing reviewed source")
        if language:
            other = {normalize(w, True) for lang, w in entry.sources if lang != language}
            other.difference_update(normalize(w, True) for w in answers)
            if any(normalize(w, True) in other for w in _strings(aliases)):
                raise ValueError("alias belongs to another language")
        restore = language or "any"
    answers = tuple(dict.fromkeys(answers + _strings(aliases)))
    card = Card(entry, task_id, axis, _text(prompt, 320), rule_id, (left, right), answers,
                _strings(inferences), _strings(choices), _text(explanation, 600) if explanation else "",
                restore, listening)
    valid = set(map(card.norm, answers))
    options = set(map(card.norm, card.choices))
    cue = card.norm(prompt)
    if (valid.intersection(map(card.norm, card.inferences)) or cue in valid
            or axis != "rule" and any(answer in cue for answer in valid)
            or (card.foreign and card.inferences)
            or (options and (len(options) != len(choices) or len(options & valid) != 1 or len(options) < 2))):
        raise ValueError("ambiguous or revealing task")
    return card


@dataclass(frozen=True)
class Guide:
    title: str
    summary: str
    rule_id: str
    example: str
    beats: tuple[str, ...]
    focus: tuple[int, int]
    transfer: str
    question: str
    answer: str

    @classmethod
    def from_row(cls, row):
        return cls(row["title"], row["explanation"], row["id"], row["example"],
                   tuple(row["beats"]), tuple(row["focus"]), row["transfer"],
                   row["question"], row["answer"])

    def __post_init__(self):
        for field in (self.title, self.example, self.transfer, self.question, self.answer):
            _text(field)
        _text(self.summary, 600)
        a, b = self.focus
        if (self.rule_id not in RULES or type(a) is not int or type(b) is not int
                or not 0 <= a < b <= len(self.beats) or morae("".join(self.beats)) != self.beats
                or morae(self.example) and morae(katakana(self.example)) != self.beats):
            raise ValueError("invalid rule demonstration")


def index_cards(cards):
    """Reject ambiguous visible prompts before selecting a topic, not after filtering."""
    result, seen, ids = {}, {}, set()
    for card in cards:
        cue = (card.label, card.norm(card.prompt), card.entry.reading if card.listening else "",
               frozenset(map(card.norm, card.choices)))
        identity = (card.entry.course_id, card.entry.sense_id, card.entry.reading_id,
                    card.rule_id, frozenset(map(card.norm, card.answers)))
        if seen.setdefault(cue, identity) != identity or card.task_id in ids:
            raise ValueError("ambiguous prompt or duplicate task id")
        ids.add(card.task_id)
        result[card.key] = card
    return result

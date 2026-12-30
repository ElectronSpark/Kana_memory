"""Optional reviewed, exact short replies. Never use free text as a course grade."""
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
import json
import re
import sqlite3
import unicodedata

NAMESPACE = "listening_replies"
KINDS = {"grammar_audio_meaning", "listening_comprehension"}
TIERS = ("accepted", "partial", "indeterminate", "wrong")
LABELS = {"accepted": "答到要点", "partial": "只答了一部分", "indeterminate": "没能确认要点",
          "wrong": "与原意不符", "unlisted": "说法未收录，不判对错"}


def report(presentation):
    if (isinstance(presentation, dict) and presentation.get("audio_used") is True
            and presentation.get("options_before_audio") is False):
        value = presentation.get("reply_before_choices")
        if isinstance(value, str):
            return LABELS.get(value)
    return None


def reply_identity(row):
    """Bind feedback to the reviewed prompt and tiers, never to the learner's reply."""
    payload = json.dumps(dict(row), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


def optional_row(question):
    """A missing or unreadable supplement cannot block the frozen listening choice."""
    try:
        return find_row(question)
    except (ValueError, KeyError, IndexError, TypeError, OSError, sqlite3.Error):
        return None


@dataclass(frozen=True)
class ReplyCheck:
    """A read-only comparison with the short prompt that was actually shown."""
    example: tuple[str, str]
    entries: tuple[tuple[str, str], ...]
    alternate: str = ""

    def tier(self, text):
        if not isinstance(text, str) or not _text(text.strip(), 64) or not _key(text):
            return None
        return dict(self.entries).get(_key(text), "unlisted")

    def label(self, text):
        return LABELS.get(self.tier(text))


def feedback_check(question, presentation):
    """A content update must not silently rewrite the earlier observation."""
    if not report(presentation) or not presentation.get("reply_identity"):
        return None
    try:
        row = optional_row(question)
        if row and reply_identity(row) == presentation["reply_identity"]:
            entries = tuple(_lookup(row).items())
            first, *others = row["accepted"]
            # Prefer one authored kana-bearing form beside a gloss. No translation or inferred reading.
            kana = re.compile("[ぁ-ゖァ-ヺ]")
            alternate = "" if kana.search(first) else next((text for text in others if kana.search(text)), "")
            return ReplyCheck((row["question"], first), entries, alternate)
    except (ValueError, KeyError, IndexError, TypeError, OSError):
        return None
    return None


def feedback_example(question, presentation):
    check = feedback_check(question, presentation)
    return check.example if check else None


def _key(text):
    # Do not discard long vowels, uncertainty, negation or internal punctuation.
    return unicodedata.normalize("NFKC", text).strip().rstrip("。.!").strip()


def _text(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit and value == value.strip()
            and all(c.isprintable() or c == "　" for c in value))


def _lookup(row):
    if (not isinstance(row, Mapping) or set(row) != {"question", *TIERS}
            or not _text(row["question"], 100)):
        raise ValueError("Invalid listening question")
    found = {}
    for tier in TIERS:
        values = row[tier]
        if (not isinstance(values, list) or len(values) > 64
                or (not values and tier == "accepted")):
            raise ValueError("Invalid listening reply set")
        for value in values:
            if not _text(value, 64) or not (key := _key(value)) or key in {"—", "-"} or "｜" in value:
                raise ValueError("Invalid listening reply")
            if found.setdefault(key, tier) != tier:
                raise ValueError("Ambiguous listening reply")
    return found


def validate_item(content_id, entry):
    if not _text(content_id, 512) or not isinstance(entry, Mapping):
        raise ValueError("Invalid listening item")
    for kind, templates in entry.items():
        if kind not in KINDS or not isinstance(templates, Mapping):
            raise ValueError("Invalid listening kind")
        for digest, row in templates.items():
            if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
                raise ValueError("Invalid listening source")
            _lookup(row)
    return entry


def validate_namespace(value):
    if (not isinstance(value, Mapping) or set(value) != {"schema_version", "items"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or not isinstance(value["items"], Mapping)):
        raise ValueError("Invalid listening replies")
    for cid, entry in value["items"].items():
        validate_item(cid, entry)
    return value


def classify(row, reply):
    """Unlisted replies have no verdict. Do not infer a tier from a substring."""
    if not isinstance(reply, str) or not _text(reply.strip(), 64):
        return None
    return _lookup(row).get(_key(reply))


def find_row(question, *, items=None):
    """Bind to the reviewed source and verify the frozen audio and answer still agree."""
    from . import content_pack, learning_questions as questions
    from .learning_content import get_learning_item
    kind = question.get("kind")
    if (kind not in KINDS or question.get("guided") or question.get("input_mode") != "choice"
            or not question.get("audio_text")):
        return None
    if items is None:
        namespace = content_pack.load_namespace(NAMESPACE, {})
        if not isinstance(namespace, Mapping):
            raise ValueError("Invalid listening replies")
        items = namespace.get("items", {})
    if not isinstance(items, Mapping):
        raise ValueError("Invalid listening items")
    cid = question.get("content_id")
    if not isinstance(cid, str) or question.get("target_id", cid) != cid:
        return None
    entry = items.get(cid)
    if not entry or kind not in entry:
        return None
    validate_item(cid, entry)
    variant = question.get("variant")
    if type(variant) is not int or variant < 0:
        return None
    item = get_learning_item(cid)
    if not item:
        return None
    pool = questions.practice_templates(item).get(kind, ())
    if variant >= len(pool):
        return None
    raw = pool[variant]
    digest = questions.dependency_fingerprint(kind, raw)[1]
    choices = question.get("choices")
    if (any(raw.get(field) != question.get(field) for field in ("prompt", "task", "audio_text", "answer"))
            or not isinstance(choices, (list, tuple)) or not all(isinstance(text, str) for text in choices)
            or sorted(raw.get("choices", ())) != sorted(choices)):
        return None
    return entry[kind].get(digest)


"""Reviewed kana segments for one complete utterance of a post-answer recording."""
import asyncio
from collections.abc import Mapping
import re

from .pitch_accent import morae

NAMESPACE = "reviewed_audio_segments"
KINDS = {"vocab_meaning", "vocab_usage", "grammar_meaning"}


def validate_row(row):
    if (not isinstance(row, Mapping) or set(row) != {"target", "reading", "parts", "pause_ms"}
            or not isinstance(row["target"], str) or not 0 < len(row["target"]) <= 100
            or row["target"] != row["target"].strip() or not row["target"].isprintable()
            or not isinstance(row["reading"], str) or not 1 <= len(row["reading"]) <= 80):
        raise ValueError("Invalid target utterance")
    parts, pauses = row["parts"], row["pause_ms"]
    if (not isinstance(parts, list) or not 2 <= len(parts) <= 4
            or any(not isinstance(p, str) or not 1 <= len(p) <= 24 or p != p.strip()
                   or not morae(p) or p.startswith(("ー", "っ", "ッ")) for p in parts)
            or not isinstance(pauses, list) or len(pauses) != len(parts) - 1
            or any(type(n) is not int or not 80 <= n <= 600 for n in pauses)):
        raise ValueError("Invalid kana segments")
    reading = row["reading"]
    if (reading != "".join(parts)
            or morae(reading) != tuple(m for p in parts for m in morae(p))):
        raise ValueError("Inconsistent kana segmentation")
    written = re.sub("[。、？！!?]", "", row["target"])
    if not written or (morae(written) and written != reading):
        raise ValueError("Inconsistent kana reading")
    return row


def validate_item(content_id, entry):
    if not isinstance(content_id, str) or not 1 <= len(content_id) <= 512 or not isinstance(entry, Mapping):
        raise ValueError("Invalid audio item")
    for kind, templates in entry.items():
        if kind not in KINDS or not isinstance(templates, Mapping):
            raise ValueError("Invalid audio kind")
        for digest, row in templates.items():
            if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
                raise ValueError("Invalid audio fingerprint")
            validate_row(row)
    return entry


def validate_namespace(value):
    if (not isinstance(value, Mapping) or set(value) != {"schema_version", "items"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or not isinstance(value["items"], Mapping)):
        raise ValueError("Invalid audio segments")
    for cid, entry in value["items"].items():
        validate_item(cid, entry)
    return value


def find_row(question, standard, *, items=None):
    from . import content_pack, learning_questions
    from .answer_speech import tts_speech_segments
    from .learning_content import get_learning_item
    kind, cid, variant = (question.get(k) for k in ("kind", "content_id", "variant"))
    if (not standard or not isinstance(cid, str) or not cid or question.get("target_id", cid) != cid
            or kind not in KINDS or type(variant) is not int
            or variant < 0 or question.get("guided")):
        return None
    if items is None:
        items = content_pack.load_namespace(NAMESPACE, {}).get("items", {})
    entry = items.get(cid)
    if not entry or kind not in entry:
        return None
    validate_item(cid, entry)
    item = get_learning_item(cid)
    if not item:
        return None
    pool = learning_questions.practice_templates(item).get(kind, ())
    if variant >= len(pool):
        return None
    raw = pool[variant]
    if raw.get("answer") != question.get("answer") or raw.get("prompt") != question.get("prompt"):
        return None
    row = entry[kind].get(learning_questions.template_fingerprint(raw))
    if not row or row["target"] not in tts_speech_segments(standard):
        return None
    return row


async def play_parts(parts, pauses, *, play, active, sleep=asyncio.sleep):
    """Wait for actual completion, and recheck page and playback ownership after each await."""
    for i, part in enumerate(parts):
        if not active():
            return
        await play(part)
        if i < len(pauses) and active():
            await sleep(pauses[i] / 1000)


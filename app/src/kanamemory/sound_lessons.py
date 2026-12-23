"""Short sound contrasts. Keep every original slot addressable for saved answers."""
from __future__ import annotations

from .material_review import item_fingerprint

LISTEN = "pronunciation_listen"


def lesson(item):
    if (item.get("domain") != "pronunciation" or item.get("ai_generated")
            or item.get("personal_revision")):
        return None
    from .pronunciation_curriculum import SOUND_LESSONS
    row = SOUND_LESSONS.get(item["id"])
    return row if row and row["fingerprint"] == item_fingerprint(item) else None


def apply(catalogue):
    """Use the existing read-only lifecycle. Do not mutate stored lesson snapshots."""
    from .pronunciation_curriculum import SOUND_LESSONS
    for cid in SOUND_LESSONS:
        item = catalogue.get(cid)
        spec = item and lesson(item)
        if not spec:
            continue
        if spec["mode"] != "practice":
            item["abilities"] = []
        item["sound_mode"] = spec["mode"]
        if spec["mode"] == "optional":
            item["optional"] = True


def linked(item):
    if item.get("ai_generated") or item.get("personal_revision"):
        return ()
    from .pronunciation_curriculum import SOUND_LESSONS
    return tuple(row for row in SOUND_LESSONS.values() if item.get("id") in row.get("links", ()))


def _choice(prompt, task, answer, other, feedback, *, audio=""):
    return dict(prompt=prompt, task=task, answer=answer, feedback=feedback, safe=False,
                choices=[answer, other], audio_text=audio,
                text_roles={"prompt": "ui" if audio else "study", "answer": "study"})


def extend(item, table, kinds, fingerprint):
    """Append after the exact old sequence, including all historical withdrawals."""
    row = lesson(item)
    if not row or row["mode"] != "practice":
        return
    for kind, hashes in row["original"].items():
        if kind not in table:
            continue
        variants = table[kind]
        if [fingerprint(raw) for raw in variants[:len(hashes)]] != hashes:
            raise ValueError("Changed pronunciation slots: " + item["id"])
        offset = 0 if kind == "pronunciation_rule" else 2
        table[kind] = [*variants, *(_choice(*q) for q in row["visual"][offset:offset + 2])]
    if (kinds is None or LISTEN in kinds) and "application" in item.get("abilities", ()):
        table[LISTEN] = [
            _choice("听音选词", "刚才听到的是哪个词？", word, other,
                    f"听到的是「{word}」。对照「{other}」，再听一次。", audio=word)
            for a, b in row["pairs"] for word, other in ((a, b), (b, a))
        ]


def superseded(item, table):
    row = lesson(item)
    if row and row["mode"] == "practice":
        for kind, hashes in row["original"].items():
            if kind in table and len(table[kind]) >= len(hashes) + 2:
                yield from ((kind, i) for i in range(len(hashes)))

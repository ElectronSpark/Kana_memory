"""Adapter for approved v1 daily rows. The host owns content selection and access."""
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from .bank import Card, Guide, bind, index_cards, make_card

if TYPE_CHECKING:
    from .mainline import Mainline


@dataclass(frozen=True)
class Catalog:
    cards: tuple[Card, ...]
    guides: tuple[Guide, ...]
    unbound: tuple[str, ...]
    # Course IDs are stable. A host without a focus-aware semantic ledger must
    # keep these context exercises in preview, even if their reading is active.
    sense_previews: tuple[tuple[str, str], ...]
    draft_aliases: tuple[tuple[str, str], ...]
    mainline: "Mainline | None" = None


def _task(entry, spec):
    # In daily v1 only the two forward axes refer to the spoken Japanese word.
    axis = spec["axis"]
    if axis == "restore":
        spec = {**spec, "prompt": entry.reading}
    card = make_card(entry, listening=axis in ("rule", "spelling"), **spec)
    if axis == "rule" and card.span[1] - card.span[0] != 1:
        raise ValueError("daily v1 expects one missing beat")
    if axis == "rule" and card.rule_id in {"clipping", "shift", "compound", "derivation"}:
        raise ValueError("a missing beat cannot demonstrate a lexical rule")
    return card


def _draft_aliases(previous_rows, cards, lookup):
    """Only rebind an identical spelling/full-form task after lesson metadata changes."""
    current = {c.task_id: c for c in cards if c.axis == "spelling" or c.restore == "full"}
    for row in previous_rows:
        for spec in row["drills"]:
            card = current.get(spec["task_id"])
            if (not card or card.entry.course_id != row.get("course_id")
                    or card.entry.sense_id != row.get("sense_id") or card.entry.reading_id != row.get("reading_id")):
                continue
            old_entry = bind(row, lookup(card.entry.course_id))
            if replace(old_entry, rules=card.entry.rules, focus_sense_id=card.entry.focus_sense_id) != card.entry:
                continue
            old = _task(old_entry, spec)
            if replace(old, entry=card.entry) == card and old.key != card.key:
                yield old.key, card.key


def daily(rows, rules, lookup, *, transfers=(), listening=False, previous_rows=()):
    """lookup(course_id) returns the active, approved lesson or None. Never infer IDs."""
    cards, unbound, guides, seen, previews = [], [], [], set(), []
    transfers = tuple(transfers)
    for row in transfers:
        if len(row["drills"]) != 1 or row["drills"][0]["axis"] != "rule":
            raise ValueError("transfer v1 expects one rule drill")
    for row in (*rows, *transfers):
        rid = row["reading_id"]
        if not rid or rid in seen:
            raise ValueError("invalid or repeated reading id")
        seen.add(rid)
        cid = row.get("course_id")
        lesson = lookup(cid) if cid else None
        if lesson is None:
            unbound.append(rid)
            continue
        entry = bind(row, lesson)
        if entry.focus_sense_id != entry.sense_id:
            previews.append((entry.course_id, entry.focus_sense_id))
        for spec in row["drills"]:
            task = _task(entry, spec)
            if listening or not task.listening:
                cards.append(task)
    guides.extend(Guide.from_row(row) for row in rules)
    if len({g.rule_id for g in guides}) != len(guides):
        raise ValueError("repeated rule lesson")
    index_cards(cards)
    return Catalog(tuple(cards), tuple(guides), tuple(unbound), tuple(previews),
                   tuple(_draft_aliases(previous_rows, cards, lookup)))

"""One read-only handoff from a live teaching page to the speaking trial.

Pass the host's existing availability view. Building a new global projection,
enumerating the learner's lessons or mining review history is unnecessary.
"""
from __future__ import annotations

from datetime import datetime
import json
import sqlite3

from .catalogue import SELECTIONS


class VisibleExample:
    """One-use signal from the *visible* example, never from a page builder.

    Give each source page its own opaque owner (object()). Construct a signal
    only after the actual Japanese sentence was visible, then pass it directly
    to project on that page. Discard it on navigation. No saved text or audio.
    """
    def __init__(self, owner, item, text, *, visible):
        self._owner = owner
        self._identity = None
        if (visible is not True or owner is None or not isinstance(text, str)
                or not isinstance(item, dict) or item.get("personal_revision")
                or item.get("ai_generated") or not item.get("introduction_id")):
            return
        from ..example_catalogue import example_identity
        self._identity = (item.get("id"), item.get("revision"), item["introduction_id"],
                          example_identity(text))

    def take(self, owner):
        identity, self._identity = self._identity, None
        return identity if owner is self._owner else None


def _enabled(store, enabled_kinds):
    from ..learning_questions import KIND_ABILITIES, stored_enabled_kinds

    kinds = stored_enabled_kinds(store.get_setting("learning_preferences_v1", {}))
    if not isinstance(kinds, list) or not all(isinstance(k, str) for k in kinds):
        return set()
    selected = set(kinds)
    if enabled_kinds is not None:
        selected.intersection_update(enabled_kinds)
    return {KIND_ABILITIES.get(k) for k in selected}


def _taught(learning, cid, availability, enabled, withheld):
    from ..learning_content import get_learning_item
    from ..material_review import item_fingerprint, reviewed_item
    from ..personal_content_compensation import hold_key
    from ..personal_content_versions import head_key
    from ..retention_session import reservation

    if cid in withheld or availability.available(cid) is not True:
        return None
    item = get_learning_item(cid)
    if not item or item["id"] != cid or item.get("family") not in ("word", "grammar"):
        return None
    # Never borrow the meaning unit's introduction for an added reading unit.
    ability = "reading" if item["family"] == "word" else "understanding"
    if ability not in enabled or ability not in item["abilities"]:
        return None
    unit = learning.queries.enrolled_unit(cid, ability)
    if (unit is None or unit["suspended"] != 0 or unit["instruction_ready"] != 1
            or reservation(learning.store, unit["unit_id"]) is not None):
        return None
    row = learning.ability_instruction_row(cid, ability)
    if (row is None or row["stage"] not in {"bridge", "check", "done"}
            or row["revision"] != item["revision"] or not row["introduction_id"]):
        return None
    head = head_key(cid)
    if any(learning.store.get_setting(k, None) is not None for k in (head, hold_key(head))):
        return None
    checkpoint = json.loads(row["checkpoint_json"])
    # Readiness alone may be a diagnostic bypass. Require an actual exposure
    # in this instruction scope, followed by completion of its teaching phase.
    stamps = [datetime.fromisoformat(s) for s in (
        row["introduced_at_utc"], checkpoint["instruction_exposed_at_utc"], row["guided_at_utc"])]
    if any(t.tzinfo is None for t in stamps) or not stamps[0] <= stamps[1] <= stamps[2]:
        return None
    frozen = reviewed_item(json.loads(row["content_json"]))
    if (frozen.get("id") != cid or frozen.get("revision") != row["revision"]
            or frozen.get("personal_revision") or frozen.get("ai_generated")
            or frozen.get("sense_id") != item.get("sense_id")
            or item_fingerprint(frozen) != item_fingerprint(item)):
        return None
    return row["revision"], row["introduction_id"], frozen


def project(learning, *, availability, enabled_kinds=None, withheld=(), owner=None, visible=None):
    """Return kwargs for Trial. No visibility proof means word modes only.

    availability is the current action's AvailabilityView. withheld contains
    any additional course IDs the host has paused for this action. No projection
    survives a page or settings change. A missing prerequisite hides only its
    sentence, never marks the prerequisite as taught.
    """
    shown = visible.take(owner) if isinstance(visible, VisibleExample) else None
    empty = {"taught": {}, "seen_examples": frozenset()}
    if availability is None:
        return empty
    from ..example_catalogue import example_identity
    from ..example_dependencies import DEPENDENCY_ID_FIELDS, example_requirements

    try:
        enabled = _enabled(learning.store, enabled_kinds)
        blocked = frozenset(withheld)
        taught, seen, cache = {}, set(), {}

        def evidence(cid):
            if cid not in cache:
                try:
                    cache[cid] = _taught(learning, cid, availability, enabled, blocked)
                except (KeyError, ValueError, TypeError, AttributeError):
                    cache[cid] = None
            return cache[cid]

        for pin in SELECTIONS:
            cid = pin.course_id
            result = evidence(cid)
            if result is None:
                continue
            revision, introduction, frozen = result
            taught[cid] = revision
            if shown != (cid, revision, introduction, pin.example_id):
                continue
            if not any(row.get("sense_id") == frozen["sense_id"]
                       and row.get("scope") == "original_example_for_this_sense"
                       and example_identity(row["text"]) == pin.example_id
                       for row in frozen.get("examples", ())):
                continue
            requirements = example_requirements(pin.example_id)
            if not requirements or requirements.get("oov"):
                continue
            ids = {key for field in DEPENDENCY_ID_FIELDS for key in requirements.get(field, ())}
            if cid in ids and all(evidence(key) is not None for key in ids):
                taught.update((key, cache[key][0]) for key in ids)
                seen.add((cid, pin.example_id))
        return {"taught": taught, "seen_examples": frozenset(seen)}
    except (sqlite3.Error, KeyError, TypeError, ValueError):
        return empty

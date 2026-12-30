"""Optional practice-hub action for a host-supplied, released directory."""
from collections.abc import Mapping
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from weakref import WeakKeyDictionary

from ..answer_input import course_non_typing
from ..content_caches import content_cache
from .bank import AXES
from .grading import inputs
from .mainline import InvalidDirectory, Mainline
from .practice import Options, select
from .runtime import Practice


def _section(directory, name):
    values = directory.get(name, ())
    if not isinstance(values, (list, tuple)) or any(not isinstance(v, Mapping) for v in values):
        raise InvalidDirectory(name)
    if name not in ("rows", "transfers"):
        return values
    rows = tuple(row for row in values if row.get("preview_only", False) is False
                 and not row.get("disabled") and not row.get("retired"))
    if any(not isinstance(row.get("reading"), str) for row in rows):
        raise InvalidDirectory(name)
    return rows


def _revisions(directory):
    # A staged export is for preview.inspect only, even if its header was edited.
    if (not isinstance(directory, Mapping) or directory.get("preview_only") is not False
            or directory.get("scope") in ("existing", "trial")
            or directory.get("disabled") or directory.get("retired")):
        return {}
    approved = directory.get("approved_revisions")
    return approved if isinstance(approved, Mapping) else {}


@content_cache
@lru_cache(maxsize=1)
def _exclusions():
    # Drop all leases when the effective library is rebuilt. Never own a profile.
    return WeakKeyDictionary()


def _pending(store, directory, bank, *, claim=False):
    """Only carry negative scheduling constraints. No directory or controller references."""
    records = _exclusions()
    previous = records.get(store)
    if not claim and (not previous or not previous[1]):
        return ()
    pins = sorted((cid, binding[0]) for cid, binding in bank.mainline.bound.items())
    projection = (pins, bank.cards, bank.guides, bank.draft_aliases)
    scope = (id(directory), id(_revisions(directory)), sha256(repr(projection).encode()).digest())
    ids = previous[1] if previous and previous[0] == scope else ()
    if claim:
        # Detach the old screen's set even on an identical rebind.
        ids = set(ids)
        records[store] = scope, ids
    return ids


def _has_tasks(store, bank, directory):
    no_text = course_non_typing(store)
    if not bank.cards:
        return False
    # This bank has just passed the live enrollment checks. Avoid a second lookup per word.
    practice = Practice(store, bank)
    now = practice.clock()
    state = practice.load()
    r = state["round"]
    if r and r["pos"] < len(r["keys"]):
        card = practice.index.get(r["keys"][r["pos"]])
        if card and inputs(card, no_text=no_text):
            return True
    options = Options(axes=AXES, count=1, no_text=no_text)
    return bool(select(state, practice.index, options, store.study_day(now).toordinal(),
                       paused=_pending(store, directory, bank)))


def _live_revision(directory, current, previous_rows):
    """A revision pin alone cannot detect a retired row or a withdrawn draft mapping."""
    slots = {}

    def section(name):
        if name == "previous_rows" and previous_rows is not None:
            return previous_rows
        return directory.get(name, ())

    def fingerprint(row):
        return sha256(repr(row).encode()).digest()

    # Preserve original offsets even when a disabled row was filtered from the bank.
    for name in ("rows", "transfers", "previous_rows"):
        for i, row in enumerate(section(name)):
            if not isinstance(row, Mapping):
                raise InvalidDirectory(name)
            cid = row.get("course_id")
            if isinstance(cid, str):
                slots.setdefault(cid, []).append((name, i, fingerprint(row)))

    def revision(cid):
        if not current():
            return None
        pin = _revisions(directory).get(cid)
        if pin:
            for name, i, expected in slots.get(cid, ()):
                rows = section(name)
                if (not isinstance(rows, (list, tuple)) or i >= len(rows)
                        or fingerprint(rows[i]) != expected):
                    return None
        return pin

    return revision


def _catalog(store, directory, rules, previous_rows, listening, current):
    if not _revisions(directory):
        return None
    rows = _section(directory, "rows")
    transfers = _section(directory, "transfers")
    if rules is None:
        rules = _section(directory, "rules")
    old = _section(directory, "previous_rows") if previous_rows is None else previous_rows
    link = Mainline(store, _live_revision(directory, current, previous_rows), require_enrolled=True)
    bank = link.catalog(rows, rules, transfers=transfers, listening=listening is True, previous_rows=old)
    # A guide reveals both the example and its comparison. Only expose live pairs.
    readings = {c.entry.reading for c in bank.cards}
    guides = tuple(g for g in bank.guides if "".join(g.beats) in readings and g.transfer in readings)
    bank = replace(bank, guides=guides)
    return bank if _has_tasks(store, bank, directory) else None


def bind(app, directory=None, *, rules=None, previous_rows=None, listening=False, back=None, current=lambda: True):
    """Return a zero-argument action or None (hide). Rebind after profile or library changes.

    The host supplies reviewed rows and pinned revisions together. Projection metadata
    (lessons, records and sources) never authorizes a lesson or replaces live lookup.
    """
    store = app.store
    if rules is not None:
        rules = tuple(rules)
    if previous_rows is not None:
        previous_rows = tuple(previous_rows)

    def load():
        if app.store is store and current():
            try:
                return _catalog(store, directory, rules, previous_rows, listening, current)
            except InvalidDirectory:
                return None

    if load() is None:
        return None

    def activate(widget=None):
        bank = load()
        if bank is not None:
            from .ui import open_drill
            pending = _pending(store, directory, bank, claim=True)
            return open_drill(app, bank, back=back, pending=pending)

    return activate


def hub_action(app, *, mounted):
    """The host may attach a released projection to the app. Never search for trial files."""
    directory = getattr(app, "_katakana_directory", None)
    if not _revisions(directory):
        return None
    owner = app.store

    def leave():
        app.show_practice_hub()
        if app.page == "practice_hub":
            app._verb_drill = None

    action = bind(app, directory, back=leave,
                  current=lambda: getattr(app, "_katakana_directory", None) is directory)
    if not action:
        return None

    def visit(widget=None):
        if app.page != "practice_hub" or app.store is not owner or not mounted():
            return
        if action() is None:
            app.show_practice_hub()

    return visit

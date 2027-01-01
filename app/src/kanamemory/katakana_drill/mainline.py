"""Check live catalogue and enrollment without applying mainline scheduling controls."""
from dataclasses import replace
import json

from ..app_clock import utc_now
from ..content_availability import AVAILABLE, Catalogue, content_availability
from ..content_library_service import registry_for_availability
from .catalog import daily


class InvalidDirectory(ValueError):
    """Malformed optional drill data, distinct from application storage errors."""


def _lesson(cid):
    from ..learning_content import learning_item_view
    return learning_item_view(cid)


def _ready(lesson, cid, revision):
    return (isinstance(lesson, dict) and lesson.get("id") == cid and lesson.get("content_id", cid) == cid
            and lesson.get("revision") == revision and not lesson.get("dictionary_only")
            and lesson.get("instruction_status") == "ready" and not lesson.get("instruction_missing")
            and lesson.get("status") not in ("draft", "retired", "disabled", "temporary")
            and not any(lesson.get(flag) for flag in ("retired", "disabled", "temporary", "preview_only")))


def _matches(lesson, cid, revision, sense, readings):
    if not _ready(lesson, cid, revision):
        return False
    variants = lesson.get("accepted_readings") or ()
    return (lesson.get("family") == "word" and lesson.get("sense_id") == sense and isinstance(variants, (tuple, list))
            and all(value == lesson.get("reading") or value in variants for value in readings))


def _library(store):
    registry = registry_for_availability(store)
    catalogue = getattr(store, "content_catalogue", None)
    return catalogue() if callable(catalogue) else catalogue, registry


def _available(lesson, catalogue, registry):
    if registry is None:
        return True
    cid = lesson["id"]
    if catalogue is None:
        # Test membership only for this lesson and its immediate references.
        from ..content_pack import effective_catalogue
        from ..learning_content import catalogue_abilities
        effective = effective_catalogue()
        retirement = effective.retirement(cid) or {}
        ids = (cid, retirement.get("replaced_by"), *(lesson.get("depends_on") or ()))
        catalogue = Catalogue(ids=frozenset(i for i in ids if i and catalogue_abilities(i) is not None),
                              effective=effective)
    return (cid in catalogue.ids and content_availability(
        catalogue, registry, dict(lesson, content_id=cid)) == AVAILABLE)


class Mainline:
    """Explicitly approved course revisions, distinct from the trial rows and learner snapshots."""
    def __init__(self, store, approved_revisions, *, lookup=_lesson, require_enrolled=False):
        self.store = store
        self._revision = approved_revisions if callable(approved_revisions) else approved_revisions.get
        self.lookup = lookup
        self.require_enrolled = require_enrolled
        self.bound = {}

    def _lookup(self, now):
        store = self.store
        catalogue, registry = _library(store)
        enrolled = store.queries.learning_schema_present()

        def read(cid):
            bound = self.bound.get(cid)
            if not bound:
                return None
            if self._revision(cid) != bound[0]:
                return None
            saved = store.queries.queue_lesson(cid) if enrolled else None
            if self.require_enrolled and saved is None:
                return None
            if saved is not None:
                if saved["revision"] != bound[0] or not _matches(json.loads(saved["content_json"]), cid, *bound):
                    return None
                # Require enrolled units regardless of their mainline pause flags.
                if self.require_enrolled and not store.queries.course_suspensions(cid):
                    return None
            lesson = self.lookup(cid)
            if not _matches(lesson, cid, *bound) or not _available(lesson, catalogue, registry):
                return None
            return lesson

        return read

    def catalog(self, rows, rules, *, transfers=(), listening=False, previous_rows=(), now=None):
        """Bind once per owner. A stale approved revision requires a fresh catalogue."""
        if self.bound:
            raise ValueError("请重新加载片假名专项")
        rows, transfers = tuple(rows), tuple(transfers)
        for row in (*rows, *transfers):
            cid = row.get("course_id")
            if not isinstance(cid, str) or not cid.startswith("word:") or not row.get("sense_id"):
                continue
            revision = self._revision(cid)
            if not isinstance(revision, str) or not revision.strip():
                continue
            bound = self.bound.setdefault(cid, (revision, row["sense_id"], set()))
            if bound[1] != row["sense_id"]:
                raise InvalidDirectory("同一词课的课堂义不一致")
            bound[2].add(row["reading"])
        # Read real lessons outside the data parser. Store errors must reach the host.
        read = self._lookup(now or utc_now())
        lessons = {cid: read(cid) for cid in self.bound}
        try:
            bank = daily(rows, rules, lessons.get, transfers=transfers,
                         listening=listening, previous_rows=previous_rows)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise InvalidDirectory("片假名专项资料有误") from exc
        return replace(bank, mainline=self)

    def paused(self, ids, now):
        read = self._lookup(now)
        return {cid for cid in ids if read(cid) is None}

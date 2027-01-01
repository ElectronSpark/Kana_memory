"""The four kinds of focus scope, one small strategy class each.

Every kind answers three questions about one scope id, reading through a
ScopeReads: ``members`` (the content the scope itself names: lesson content
ids and kana entry ids "kana:<id>:<script>"; None when what it names is gone
or disabled), ``title`` (the name to show, None when it cannot be named) and
``sections`` (for the route id and the sections of the scope in route
order with their states, None for a kind that has no sections). A new kind
is one more class registered in KINDS.

Scope ids are model.FocusScope's: a route is its route id; a node is
"<route id>|<node id>" (FocusScope.node / split_node: a stage, unit or
section of that route); a library is its library id; a family is one of
FAMILIES.
"""
from __future__ import annotations

from collections.abc import Iterator

from ..model import FocusScope
from ..settings import SCOPE_SNAPSHOTS_KEY, scope_snapshots_of
from .scope_reads import FAMILIES, ScopeReads

PRESERVED_SCOPE_SUFFIX = "（已保留原内容，路线已更新）"


def _entries(tree) -> Iterator[dict]:
    for stage in tree.get("stages", ()):
        for unit in stage.get("units", ()):
            for section in unit.get("sections", ()):
                yield from section.get("entries", ())


def _node_members(tree) -> frozenset[str]:
    """Lesson content ids and kana entry ids of a route tree or subtree without touching ScopeReads."""
    found = set()
    for entry in _entries(tree):
        if entry.get("kind") in {"learning", "kana"}:
            found.add(entry["content_id"] if entry["kind"] == "learning" else entry["id"])
    return frozenset(found)


def _members(tree, reads: ScopeReads) -> frozenset[str]:
    """Lesson content ids and kana entry ids of a route tree or a node of one (reference pages are not studied).

    Each entry's own prerequisites are noted on ``reads`` for the prerequisite walk.
    """
    found = set()
    for entry in _entries(tree):
        if entry.get("kind") in {"learning", "kana"}:
            identity = entry["content_id"] if entry["kind"] == "learning" else entry["id"]
            found.add(identity)
            reads.note_entry(identity, entry)
    return frozenset(found)


def _find_with_kind(tree, node_id):
    """(wrapped subtree, raw node dict, node kind) of ``node_id`` in ``tree``; else None."""
    for stage in tree.get("stages", ()):
        if stage.get("id") == node_id:
            return {"stages": [stage]}, stage, "stage"
        for unit in stage.get("units", ()):
            if unit.get("id") == node_id:
                return {"stages": [{"units": [unit]}]}, unit, "unit"
            for section in unit.get("sections", ()):
                if section.get("id") == node_id:
                    return {"stages": [{"units": [{"sections": [section]}]}]}, section, "section"
    return None


def _find(tree, node_id):
    """The stage, unit or section of ``tree`` with ``node_id``, wrapped so _entries/_sections walk it; else None."""
    found = _find_with_kind(tree, node_id)
    return None if found is None else (found[0], found[1])


def iter_tree_nodes(tree, kind: str | None = None) -> Iterator[tuple[str, str, str, frozenset[str]]]:
    """Yield ``(node_id, kind, title, members)`` for every node (or nodes of ``kind``) in ``tree``."""
    for stage in tree.get("stages", ()):
        sid = stage.get("id")
        if kind in (None, "stage") and isinstance(sid, str) and sid:
            yield sid, "stage", str(stage.get("title") or sid), _node_members({"stages": [stage]})
        for unit in stage.get("units", ()):
            uid = unit.get("id")
            if kind in (None, "unit") and isinstance(uid, str) and uid:
                yield uid, "unit", str(unit.get("title") or uid), _node_members({"stages": [{"units": [unit]}]})
            for section in unit.get("sections", ()):
                sec_id = section.get("id")
                if kind in (None, "section") and isinstance(sec_id, str) and sec_id:
                    yield (sec_id, "section", str(section.get("title") or sec_id),
                           _node_members({"stages": [{"units": [{"sections": [section]}]}]}))


def match_migrated_node(tree, old_kind: str, old_members: frozenset[str]):
    """Relocate only to a single node of the same kind and exact members."""
    if not old_members or old_kind not in ("stage", "unit", "section"):
        return None
    exact = [row for row in iter_tree_nodes(tree, old_kind) if row[3] == old_members]
    return exact[0] if len(exact) == 1 else None


def _stored_node_snapshot(scope_id: str, route_id: str, node_id: str, reads: ScopeReads, *, legacy: bool) -> dict | None:
    store = reads.store
    if store is not None and callable(getattr(store, "get_setting", None)):
        raw = store.get_setting(SCOPE_SNAPSHOTS_KEY, None)
        if raw is not None:
            try:
                entry = scope_snapshots_of(raw).get(scope_id)
            except ValueError:
                entry = None
            if entry is not None:
                return entry
    if legacy:
        from ...study_routes import CORE_ROUTE_ID
        if route_id == CORE_ROUTE_ID:
            from ...study_path_catalog import legacy_node_snapshot
            return legacy_node_snapshot(node_id)
    return None


def _available_snapshot_members(entry, tree, reads: ScopeReads) -> frozenset[str]:
    """Read only the currently usable members without discarding unavailable IDs from the snapshot."""
    raw_members = frozenset(entry.get("members") or ())
    if not raw_members:
        return frozenset()
    live_members = _node_members(tree) | frozenset(reads.lessons())
    surviving = (raw_members & live_members) - reads.availability().unavailable_ids
    if not surviving:
        return surviving
    for item in _entries(tree):
        if item.get("kind") in {"learning", "kana"}:
            identity = item["content_id"] if item["kind"] == "learning" else item["id"]
            if identity in surviving:
                reads.note_entry(identity, item)
    return surviving


def _sections(tree) -> list[dict]:
    return [section for stage in tree.get("stages", ()) for unit in stage.get("units", ())
            for section in unit.get("sections", ())]


class RouteScope:
    """A study route (core, library or personal); None when it is gone, its library unusable, or it is disabled."""

    kind = "route"

    @staticmethod
    def usable(route_id: str, reads: ScopeReads):
        """The service when ``route_id`` is a usable, enabled route, else None (the core route is always enabled)."""
        service = reads.routes()
        # A service without the route API (a standalone double) names no route that could be resolved.
        if service is None or not isinstance(route_id, str) or not callable(getattr(service, "route_set", None)):
            return None
        try:
            if route_id not in service.route_set() or not service.route_state(route_id)["enabled"]:
                return None
        except (KeyError, ValueError):
            return None
        return service

    @classmethod
    def tree(cls, route_id: str, reads: ScopeReads):
        service = cls.usable(route_id, reads)
        return None if service is None else service.route_set().route(route_id)

    def members(self, scope_id: str, reads: ScopeReads) -> frozenset[str] | None:
        tree = self.tree(scope_id, reads)
        return None if tree is None else _members(tree, reads)

    def title(self, scope_id: str, reads: ScopeReads) -> str | None:
        tree = self.tree(scope_id, reads)
        return None if tree is None else str(tree.get("title") or scope_id)

    def sections(self, scope_id: str, reads: ScopeReads):
        service = self.usable(scope_id, reads)
        if service is None:
            return None
        return scope_id, _sections(_overview(service, scope_id))


def _overview(service, route_id):
    """StudyPathService.overview of a route: the tree with entry and section states."""
    from ...study_routes import CORE_ROUTE_ID
    return service.overview() if route_id == CORE_ROUTE_ID else service.overview(route_id=route_id)


def _split(scope_id: str):
    return FocusScope.split_node(scope_id) or (None, None)


class NodeScope:
    """A stage, unit or section of a route ("<route id>|<node id>"); None when the route is gone or neither
    the live node nor a surviving snapshot resolves."""

    kind = "node"

    def _route_and_node(self, scope_id: str, reads: ScopeReads):
        route_id, node_id = _split(scope_id)
        tree = None if route_id is None else RouteScope.tree(route_id, reads)
        if tree is None:
            return route_id, node_id, None, None
        return route_id, node_id, tree, _find_with_kind(tree, node_id)

    def preserves_members(self, scope_id: str, reads: ScopeReads) -> bool:
        route_id, node_id, tree, found = self._route_and_node(scope_id, reads)
        if tree is None:
            return False
        # Strict section offers must respect a known old range even before reconciliation.
        snapshot = _stored_node_snapshot(scope_id, route_id, node_id, reads, legacy=True)
        return snapshot is not None and (found is None or frozenset(snapshot["members"]) != _node_members(found[0]))

    def preserved_changes(self, scope_id: str, reads: ScopeReads, *, only: bool = False):
        """Compare only direct members. Keep a moved lesson separate from an unavailable one."""
        route_id, node_id, tree, found = self._route_and_node(scope_id, reads)
        if tree is None:
            return None
        snapshot = _stored_node_snapshot(scope_id, route_id, node_id, reads, legacy=only or found is None)
        if snapshot is None:
            return None
        saved = frozenset(snapshot["members"])
        live = _node_members(found[0]) if found is not None else None
        if live == saved:
            return None
        available = _available_snapshot_members(snapshot, tree, reads)
        counts = len(saved), len(available), None if live is None else len(live - saved)
        current = live or frozenset()
        groups = (("retained", available - current), ("added", current - saved),
                  ("unavailable", saved - available))
        changes = []
        for key, members in groups:
            if not members:
                continue
            # Use display titles from the installed tree only. Snapshot identifiers are not titles.
            named = {}
            source = found[0] if key == "added" else tree
            for entry in _entries(source):
                if entry.get("kind") not in ("learning", "kana"):
                    continue
                cid = entry.get("content_id") if entry["kind"] == "learning" else entry.get("id")
                title = entry.get("title")
                if (cid in members and isinstance(title, str) and title.strip()
                        and title.strip() not in (cid, entry.get("id"))):
                    named.setdefault(cid, title.strip())
            changes.append((key, len(members), tuple(named.values())))
        return counts, tuple(changes)

    def members(self, scope_id: str, reads: ScopeReads, *, only: bool = False) -> frozenset[str] | None:
        route_id, node_id, tree, found = self._route_and_node(scope_id, reads)
        if tree is None:
            return None
        snapshot = _stored_node_snapshot(scope_id, route_id, node_id, reads, legacy=only or found is None)
        if snapshot is not None and (found is None or frozenset(snapshot["members"]) != _node_members(found[0])):
            return _available_snapshot_members(snapshot, tree, reads)
        if only and found is None:
            from ...study_routes import CORE_ROUTE_ID
            if route_id == CORE_ROUTE_ID:
                # The active core route is readable, but nothing proves membership.
                # Keep the limit in memory without inventing a saved snapshot.
                return frozenset()
        return None if found is None else _members(found[0], reads)

    def title(self, scope_id: str, reads: ScopeReads) -> str | None:
        route_id, node_id, tree, found = self._route_and_node(scope_id, reads)
        if tree is None:
            return None
        snapshot = _stored_node_snapshot(scope_id, route_id, node_id, reads, legacy=found is None)
        if snapshot is not None and (found is None or frozenset(snapshot["members"]) != _node_members(found[0])):
            return f"{snapshot['title']}{PRESERVED_SCOPE_SUFFIX}"
        return None if found is None else str(found[1].get("title") or node_id)

    def sections(self, scope_id: str, reads: ScopeReads):
        route_id, node_id = _split(scope_id)
        service = None if route_id is None else RouteScope.usable(route_id, reads)
        if service is None:
            return None
        tree = _overview(service, route_id)
        found = _find(tree, node_id)
        snapshot = _stored_node_snapshot(scope_id, route_id, node_id, reads, legacy=found is None)
        if snapshot is not None:
            allowed = frozenset(snapshot["members"])
            if found is None or allowed != _node_members(found[0]):
                sections = []
                for section in _sections(tree):
                    members = _node_members({"stages": [{"units": [{"sections": [section]}]}]})
                    if members and members <= allowed and not any(
                            entry.get("kind") == "reference" and entry.get("state") == "new"
                            for entry in section.get("entries", ())):
                        sections.append(section)
                return route_id, sections
        return None if found is None else (route_id, _sections(found[0]))

    def snapshot(self, scope_id: str, reads: ScopeReads) -> dict | None:
        """{kind, title, members} of a live node; None when the route or live node is absent."""
        _, node_id, tree, found = self._route_and_node(scope_id, reads)
        if tree is None or found is None:
            return None
        wrapped, raw, kind = found
        return {"kind": kind, "title": str(raw.get("title") or node_id), "members": sorted(_node_members(wrapped))}

    def node_kind(self, scope_id: str, reads: ScopeReads) -> str | None:
        """'stage', 'unit', or 'section' of a live node; None when absent."""
        _, _, tree, found = self._route_and_node(scope_id, reads)
        return None if (tree is None or found is None) else found[2]


class LibraryScope:
    """A content library: the enrolled lessons it provides (kana belong to no course library).

    None when the library is not installed, disabled or damaged. Content
    without progress is not listed: it has nothing to schedule, and the
    prerequisites are followed from the enrolled lessons.
    """

    kind = "library"

    @staticmethod
    def usable(library_id: str, reads: ScopeReads) -> bool:
        from ...content_availability import library_usable
        from ...content_library_rules import CORE_LIBRARY_ID
        registry = reads.availability().registry
        if registry is None:
            return library_id == CORE_LIBRARY_ID   # before the first start wrote a registry, only the core exists
        return library_usable(registry, library_id)

    def members(self, scope_id: str, reads: ScopeReads) -> frozenset[str] | None:
        from ...content_availability import ALWAYS_AVAILABLE_PREFIXES, library_of_content
        from ...content_library_rules import CORE_LIBRARY_ID
        if not self.usable(scope_id, reads):
            return None
        catalogue = reads.availability().catalogue
        found = set()
        for content_id in reads.lessons():
            owner = library_of_content(catalogue, content_id)
            if owner is None and not content_id.startswith(ALWAYS_AVAILABLE_PREFIXES):
                owner = CORE_LIBRARY_ID
            if owner == scope_id:
                found.add(content_id)
        return frozenset(found)

    def title(self, scope_id: str, reads: ScopeReads) -> str | None:
        return reads.library_titles().get(scope_id) if self.usable(scope_id, reads) else None

    def sections(self, scope_id: str, reads: ScopeReads):
        return None


class FamilyScope:
    """One family of course content (词汇、语法、读音): the enrolled lessons of that family."""

    kind = "family"
    TITLES = {"word": "词汇", "grammar": "语法", "pronunciation": "读音"}

    def members(self, scope_id: str, reads: ScopeReads) -> frozenset[str] | None:
        if scope_id not in FAMILIES:
            return None
        return frozenset(content_id for content_id, lesson in reads.lessons().items() if lesson.family == scope_id)

    def title(self, scope_id: str, reads: ScopeReads) -> str | None:
        return self.TITLES.get(scope_id)

    def sections(self, scope_id: str, reads: ScopeReads):
        return None


KINDS = {kind.kind: kind for kind in (RouteScope(), NodeScope(), LibraryScope(), FamilyScope())}

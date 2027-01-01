"""StoreScopeCatalog: a focus scope as content, title, next section and choices.

Implements ports.ScopeCatalog over one learner store. ``contents(scope)``
is the scope's own members plus their enrolled prerequisites (``members(scope)``:
without them), as a set of
lesson content ids and kana entry ids ("kana:<id>:<script>", rules/focus.
kana_member); None when the route, node or library it names is gone or
disabled. Strict node limits use only_node_contents so that a missing node
on a live core route does not widen the range. This module does not write.

Routes and nodes need the app's StudyPathService: ``routes`` is a callable
that returns it (study_path_runtime hands over the app's own provider);
without one, route and node scopes resolve to None.

Cache: results are kept per store revision (StudyStore.read_revision: every
local write, rollback or other connection's commit renews it; the route
settings, the library registry and the enrolled lessons the app's service
is built from are all stored, so a new service comes with a new revision);
inside a transaction nothing is kept. Only the last revision is kept, and the
service is asked for only when a route or node scope is resolved. Nothing is
read while no scope is asked about.
"""
from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass

from ..model import FocusScope
from .scope_kinds import (FAMILIES, KINDS, FamilyScope, RouteScope, _node_members, _stored_node_snapshot,
                          match_migrated_node)
from .scope_prerequisites import enrolled_prerequisites
from .scope_reads import ScopeReads


@dataclass(frozen=True)
class NextSection:
    """The next section to offer inside a scope: its route, id and title."""

    route_id: str
    section_id: str
    title: str


@dataclass(frozen=True)
class ScopeChoice:
    """A scope the orientation screen offers, with its title."""

    scope: FocusScope
    title: str


class StoreScopeCatalog:
    """Focus scopes of one learner store; read-only."""

    def __init__(self, store, routes: Callable[[], object] | None = None):
        self._store = store
        self._routes = routes
        self._token = None
        self._reads: ScopeReads | None = None
        self._results: dict = {}

    def _state(self) -> ScopeReads:
        """This revision's reads; a new revision (or a transaction) starts afresh."""
        if getattr(self._store, "in_transaction", False):
            self._token = None
            return ScopeReads(self._store, self._routes)
        token = tuple(self._store.read_revision())
        if token != self._token or self._reads is None:
            self._token, self._reads, self._results = token, ScopeReads(self._store, self._routes), {}
        return self._reads

    def _cached(self, name: str, scope: FocusScope, compute):
        reads = self._state()
        if self._token is None:
            return compute(reads)
        key = (name, scope.kind, scope.id)
        if key not in self._results:
            self._results[key] = compute(reads)
        return self._results[key]

    def contents(self, scope: FocusScope) -> frozenset[str] | None:
        """Members of the scope and their enrolled prerequisites; None when it does not resolve."""
        def compute(reads):
            members = KINDS[scope.kind].members(scope.id, reads)
            return None if members is None else members | enrolled_prerequisites(members, reads)
        return self._cached("contents", scope, compute)

    def unconfirmed_core_section(self, scope: FocusScope) -> bool:
        """A live section with a bare key cannot prove a previous strict selection."""
        from ...study_routes import CORE_ROUTE_ID

        if scope.kind != "node":
            return False
        route_id, node_id = FocusScope.split_node(scope.id) or (None, None)
        if route_id != CORE_ROUTE_ID:
            return False

        def compute(reads):
            return (KINDS["node"].node_kind(scope.id, reads) == "section"
                    and _stored_node_snapshot(scope.id, route_id, node_id, reads, legacy=True) is None)
        return self._cached("unconfirmed_core_section", scope, compute)

    def only_node_contents(self, scope: FocusScope) -> frozenset[str] | None:
        """The strict node limit, distinct from ordinary focus, pause and selection reads."""
        if self.unconfirmed_core_section(scope):
            return frozenset()

        def compute(reads):
            members = KINDS["node"].members(scope.id, reads, only=True)
            return members | enrolled_prerequisites(members, reads) if members else members
        return self._cached("only_node_contents", scope, compute)

    def members(self, scope: FocusScope) -> frozenset[str] | None:
        """The scope's own members, without their prerequisites; None when it does not resolve."""
        return self._cached("members", scope, lambda reads: KINDS[scope.kind].members(scope.id, reads))

    def title(self, scope: FocusScope) -> str | None:
        """The scope's name to show (route, node, library or family title); None when it does not resolve."""
        return self._cached("title", scope, lambda reads: KINDS[scope.kind].title(scope.id, reads))

    def node_snapshot(self, scope: FocusScope) -> dict | None:
        """{kind, title, members} of a live node scope; None for non-node scopes or missing nodes."""
        if scope.kind != "node":
            return None
        return self._cached("node_snapshot", scope, lambda reads: KINDS["node"].snapshot(scope.id, reads))

    def retained_node_snapshot(self, scope: FocusScope) -> dict | None:
        """Backfill an existing strict focus without treating an unrelated edit as a new selection."""
        if self.unconfirmed_core_section(scope):
            return None
        live = self.node_snapshot(scope)
        if live is None:
            return None
        route_id, node_id = FocusScope.split_node(scope.id)
        return _stored_node_snapshot(scope.id, route_id, node_id, self._state(), legacy=True) or live

    def node_kind(self, scope: FocusScope) -> str | None:
        """'stage', 'unit', or 'section' of a live node scope; None for non-node scopes or missing nodes."""
        if scope.kind != "node":
            return None
        return self._cached("node_kind", scope, lambda reads: KINDS["node"].node_kind(scope.id, reads))

    def preserves_node_members(self, scope: FocusScope) -> bool:
        return scope.kind == "node" and self._cached(
            "preserves_node_members", scope, lambda reads: KINDS["node"].preserves_members(scope.id, reads))

    def preserved_changes(self, scope: FocusScope):
        if scope.kind != "node":
            return None
        return self._cached("preserved_changes", scope, lambda reads: KINDS["node"].preserved_changes(scope.id, reads))

    def strict_changes(self, scope: FocusScope):
        """Compare the same historical membership as the strict filter before backfill."""
        if scope.kind != "node":
            return None
        return self._cached("strict_changes", scope,
                            lambda reads: KINDS["node"].preserved_changes(scope.id, reads, only=True))

    def preserved_counts(self, scope: FocusScope) -> tuple[int, int, int | None] | None:
        result = self.preserved_changes(scope)
        return result[0] if result is not None else None

    def live_route_members(self, route_id: str) -> frozenset[str] | None:
        """All members on an enabled route tree plus enrolled lessons; None when the route is unusable."""
        reads = self._state()
        tree = RouteScope.tree(route_id, reads)
        if tree is None:
            return None
        return _node_members(tree) | frozenset(reads.lessons())

    def match_node(self, route_id: str, old_kind: str, old_members: Collection[str]) -> tuple[str, dict] | None:
        """(new_node_id, snapshot) for a unique exact member match on ``route_id``, else None."""
        reads = self._state()
        tree = RouteScope.tree(route_id, reads)
        if tree is None:
            return None
        found = match_migrated_node(tree, old_kind, frozenset(old_members))
        if found is None:
            return None
        node_id, kind, title, members = found
        return node_id, {"kind": kind, "title": title, "members": sorted(members)}

    def next_section(self, scope: FocusScope) -> NextSection | None:
        """Section suggestion inside the scope: its first required section with content not yet added, in route order.

        Only a route or node scope has sections; None for the other kinds,
        when it does not resolve, or when every section is added.
        """
        def compute(reads):
            found = KINDS[scope.kind].sections(scope.id, reads)
            if found is None:
                return None
            route_id, sections = found
            section = next((section for section in sections
                            if section.get("new_count") and not section.get("optional")), None)
            return None if section is None else NextSection(route_id, str(section["id"]), str(section["title"]))
        return self._cached("next_section", scope, compute)

    def choices(self) -> tuple[ScopeChoice, ...]:
        """The scopes the orientation screen offers: each enabled route, each usable library, each family.

        Routes come only when the catalogue has the study path service. Node
        scopes are set from the route pages instead.
        """
        reads = self._state()
        found = []
        service = reads.routes()
        if callable(getattr(service, "route_set", None)):
            for route_id in service.route_set().route_ids():
                scope = FocusScope("route", route_id)
                title = self.title(scope)
                if title is not None:
                    found.append(ScopeChoice(scope, title))
        registry = reads.availability().registry
        libraries = [row["library_id"] for row in (registry or {}).get("libraries", ())] if registry else []
        from ...content_library_rules import CORE_LIBRARY_ID
        for library_id in dict.fromkeys([CORE_LIBRARY_ID, *libraries]):
            scope = FocusScope("library", library_id)
            title = self.title(scope)
            if title is not None:
                found.append(ScopeChoice(scope, title))
        found.extend(ScopeChoice(FocusScope("family", family), FamilyScope.TITLES[family]) for family in FAMILIES)
        return tuple(found)

    def stage_choices(self) -> tuple[ScopeChoice, ...]:
        """Top-level stages of each enabled route, in route order (for 暂不复习 -> 添加…)."""
        reads = self._state()
        service = reads.routes()
        if not callable(getattr(service, "route_set", None)):
            return ()
        from .scope_kinds import RouteScope
        found = []
        for route_id in service.route_set().route_ids():
            tree = RouteScope.tree(route_id, reads)
            if tree is None:
                continue
            for stage in tree.get("stages", ()):
                stage_id = stage.get("id")
                if not isinstance(stage_id, str) or not stage_id:
                    continue
                scope = FocusScope.node(route_id, stage_id)
                title = str(stage.get("title") or stage_id)
                found.append(ScopeChoice(scope, title))
        return tuple(found)

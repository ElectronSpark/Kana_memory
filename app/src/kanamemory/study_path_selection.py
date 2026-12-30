"""Pure hierarchical selection over a path overview, with no learner writes.

Selection belongs to entry identities. Expanding/collapsing the UI therefore
cannot lose choices; new entries can be selected to enroll and already enrolled
entries can be unchecked to stage removal from the study plan.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Literal

from .grammar_taxonomy import GRAMMAR_CATEGORY_KIND, GRAMMAR_SECTION_KIND, build_grammar_taxonomy_tree
from .study_lines import entry_line as _entry_line
from .study_lines import iter_node_entries, route_sections

NodeKey = tuple[str, str]
SelectionState = Literal["none", "all", "partial"]


@dataclass(frozen=True, slots=True)
class NodeSelectionStatus:
    """One immutable read shared by checkbox, description and feedback rendering."""

    total_count: int
    new_count: int
    selected_count: int
    removed_count: int = 0
    separate_count: int = 0
    optional: bool = False

    @property
    def added_count(self) -> int:
        return self.total_count - self.new_count

    @property
    def checked_count(self) -> int:
        return (self.added_count - self.removed_count) + self.selected_count

    @property
    def state(self) -> SelectionState:
        if not self.selected_count:
            return "none"
        return "all" if self.selected_count == self.new_count else "partial"

    @property
    def enabled(self) -> bool:
        return bool(self.total_count)

    def counts(self) -> dict[str, int]:
        result = {
            "total_count": self.total_count,
            "new_count": self.new_count,
            "added_count": self.added_count,
            "selected_count": self.selected_count,
        }
        if self.removed_count:
            result["removed_count"] = self.removed_count
        if self.separate_count:
            result["separate_count"] = self.separate_count
        return result


@dataclass(frozen=True, slots=True)
class NodeReviewStatus:
    """Immutable review-participation status for one tree node (independent of enrollment selection)."""

    total_count: int
    reviewable_count: int
    reviewed_count: int

    @property
    def state(self) -> SelectionState:
        if not self.reviewed_count:
            return "none"
        return "all" if self.reviewed_count == self.reviewable_count else "partial"

    @property
    def enabled(self) -> bool:
        return bool(self.reviewable_count)

    @property
    def paused_count(self) -> int:
        return self.reviewable_count - self.reviewed_count

    def counts(self) -> dict[str, int]:
        return {
            "total_count": self.total_count,
            "reviewable_count": self.reviewable_count,
            "reviewed_count": self.reviewed_count,
            "paused_count": self.paused_count,
        }


def entry_review_member(entry) -> str | None:
    """The ReviewFilter member id of a study-path entry (None for reading-only references)."""
    kind = entry.get("kind")
    if kind == "learning":
        return entry.get("content_id")
    if kind == "kana":
        return entry.get("id")
    return None


def _separate_choices(ids, optional_ids):
    """Mixed groups act on required lessons. A wholly elective group is an explicit choice."""
    excluded = optional_ids.intersection(ids)
    return frozenset(excluded) if len(excluded) < len(ids) else frozenset()


_LEVELS = ("stages", "units", "sections", "entries")


def _node_copy(overview):
    """deepcopy(overview) as plain data for the selection, which changes only nodes and their child lists.

    Every node (stage, unit, section, entry) and child list is new; a node's dict values (a section's
    progress) are deep copies, as is every top-level value that is not a node (next_section is the copy of
    its section, as deepcopy keeps it); the other values of a node (strings, flags, and the lists of the
    route's static values, which the overview shares read-only: study_path.StudyPathService._overview) are
    the overview's.
    """
    copies = {}

    def node(value, level):
        child = _LEVELS[level] if level < len(_LEVELS) else None
        copy = {}
        for key, part in value.items():
            copy[key] = ([node(item, level + 1) for item in part] if key == child
                         else _dict_copy(part) if isinstance(part, dict) else part)
        copies[id(value)] = copy
        return copy
    stages = [node(stage, 1) for stage in overview["stages"]]
    return {key: stages if key == "stages" else copies[id(part)] if isinstance(part, dict) and id(part) in copies
            else deepcopy(part) for key, part in overview.items()}


_ATOMS = (str, int, float, bool, type(None))


def _dict_copy(value):
    """deepcopy(value) of a dict: a flat dict of atoms (a section's progress) is copied flat."""
    if all(type(item) in _ATOMS for item in value.values()):
        return dict(value)
    return deepcopy(value)


# refresh copies the overview's nodes (_node_copy); False deep-copies it (the reference the equivalence test
# compares with).
NODE_COPY = True


def line_shortcut_sections(overview, count, line):
    """For a single-line shortcut, expose only the new lessons it can tick."""
    from .study_lines import open_section, route_sections
    result = []
    for section in route_sections(overview):
        if not open_section(section):
            continue
        entries = [e for e in section["entries"] if e.get("state") == "new" and _entry_line(e) == line]
        if entries:
            result.append(dict(section, entries=entries, new_count=len(entries)))
            if len(result) == count:
                break
    return result


class StudyPathSelection:
    """Selection over one route's overview.

    route_id names that route for the page's service calls (None: the core
    route); refresh() must receive the same route's overview.
    """

    def __init__(self, overview, selected_entry_ids=(), *, route_id=None):
        self.route_id = route_id
        self._selected: set[str] = set()
        self._removed: set[str] = set()
        self._enrolled: set[str] = set()
        self.refresh(overview)
        if isinstance(selected_entry_ids, str):
            selected_entry_ids = [selected_entry_ids]
        self._selected = set(selected_entry_ids) & self._new

    def refresh(self, overview):
        """Keep still-eligible choices when enrollment or the catalogue changes."""
        snapshot = _node_copy(overview) if NODE_COPY else deepcopy(overview)
        # Retired script-specific signs stay in the catalogue for old links,
        # but enrollment offers their one shared rule, not duplicate read flags.
        removed_sections, removed_units = set(), set()
        for stage in snapshot["stages"]:
            for unit in stage["units"]:
                for section in unit["sections"]:
                    previous = bool(section["entries"])
                    section["entries"] = [
                        entry
                        for entry in section["entries"]
                        if not (entry.get("kind") == "reference" and entry.get("reading_rule_id"))
                    ]
                    if previous and not section["entries"]:
                        removed_sections.add(section["id"])
                previous = bool(unit["sections"])
                unit["sections"] = [
                    section for section in unit["sections"] if section["id"] not in removed_sections
                ]
                if previous and not unit["sections"]:
                    removed_units.add(unit["id"])
            stage["units"] = [unit for unit in stage["units"] if unit["id"] not in removed_units]
        nodes, descendants, order, new, enrolled = {}, {}, [], set(), set()
        entry_lines: dict[str, str | None] = {}
        optional_entries: set[str] = set()
        separate: dict[NodeKey, frozenset[str]] = {}

        def visit(kind, value):
            identity = (kind, value["id"])
            if identity in nodes:
                raise ValueError("学习路线含重复的节点标识。")
            nodes[identity] = value
            if kind == "entry":
                eid = value["id"]
                order.append(eid)
                entry_lines[eid] = _entry_line(value)
                if value.get("state") == "new":
                    new.add(eid)
                else:
                    enrolled.add(eid)
                descendants[identity] = (eid,)
            else:
                child_kind, field = {
                    "stage": ("unit", "units"),
                    "unit": ("section", "sections"),
                    "section": ("entry", "entries"),
                }[kind]
                entries = []
                for child in value[field]:
                    entries.extend(visit(child_kind, child))
                if kind == "section" and value.get("optional"):
                    optional_entries.update(entries)
                descendants[identity] = tuple(entries)
            return descendants[identity]

        for stage in snapshot["stages"]:
            visit("stage", stage)
        grammar_taxonomy = build_grammar_taxonomy_tree(snapshot)
        for category in grammar_taxonomy:
            cat_entries: list[str] = []
            for section in category["sections"]:
                sec_eids = tuple(str(entry["id"]) for entry in section["entries"])
                sec_key = (GRAMMAR_SECTION_KIND, section["id"])
                nodes[sec_key] = section
                descendants[sec_key] = sec_eids
                cat_entries.extend(sec_eids)
            cat_key = (GRAMMAR_CATEGORY_KIND, category["id"])
            nodes[cat_key] = category
            descendants[cat_key] = tuple(cat_entries)
        self._optional_groups = set()
        for key, ids in descendants.items():
            if ids and ids[0] in optional_entries and all(eid in optional_entries for eid in ids):
                self._optional_groups.add(key)
            elif key[0] != "entry" and (excluded := _separate_choices(ids, optional_entries)):
                separate[key] = excluded
        self.overview = snapshot
        self.grammar_taxonomy = grammar_taxonomy
        self._nodes, self._descendants = nodes, descendants
        self._separate = separate
        self._order, self._new, self._enrolled = tuple(order), new, enrolled
        self._entry_lines = entry_lines
        self._line_members = {}
        related: dict[str, list[NodeKey]] = {}
        for key, entry_ids in descendants.items():
            for eid in entry_ids:
                related.setdefault(eid, []).append(key)
        self._related = related
        self._node_rank = {key: index for index, key in enumerate(nodes)}
        members: dict[str, list[str]] = {}
        for eid in order:
            member = entry_review_member(nodes[("entry", eid)])
            if member is not None:
                members.setdefault(member, []).append(eid)
        self._entries_by_member = members
        self._selected &= new
        self._removed &= enrolled
        return self.selected_entry_ids

    @property
    def selected_entry_ids(self):
        return [eid for eid in self._order if eid in self._selected]

    @property
    def selected_count(self):
        return len(self._selected)

    @property
    def removed_entry_ids(self):
        return [eid for eid in self._order if eid in self._removed]

    @property
    def removed_count(self):
        return len(self._removed)

    def outside_line_count(self, entry_ids, line_filter: str | None) -> int:
        if line_filter is None:
            return 0
        return sum(self._entry_lines.get(eid) != line_filter for eid in entry_ids)

    def entry_title(self, entry_id: str) -> str | None:
        return self._nodes.get(("entry", entry_id), {}).get("title")

    def entry_state(self, entry_id: str) -> str | None:
        """Persisted state from the latest overview, independent of pending checkmarks."""
        return self._nodes.get(("entry", entry_id), {}).get("state")

    def related_keys(self, entry_ids) -> tuple[NodeKey, ...]:
        keys = {key for eid in entry_ids for key in self._related.get(eid, ())}
        return tuple(sorted(keys, key=self._node_rank.__getitem__))

    def related_selection_keys(self, key, line_filter: str | None) -> tuple[NodeKey, ...]:
        return self.related_keys(self._filtered_descendants(key, line_filter))

    def related_review_keys(self, member_ids) -> tuple[NodeKey, ...]:
        return self.related_keys(eid for member in member_ids for eid in self._entries_by_member.get(member, ()))

    def separate_choices(self, key: NodeKey) -> frozenset[str]:
        return self._separate.get(key, frozenset())

    def _filtered_descendants(self, key: NodeKey, line_filter: str | None = None) -> tuple[str, ...]:
        entries = self._descendants[key]
        excluded = self._separate.get(key)
        if excluded:
            entries = tuple(eid for eid in entries if eid not in excluded)
        if line_filter is None:
            return entries
        return tuple(eid for eid in entries if self._entry_lines.get(eid) == line_filter)

    def has_line(self, key: NodeKey, line_filter: str | None = None) -> bool:
        """Whether ``key`` contains at least one descendant matching ``line_filter``."""
        if line_filter is None:
            return key in self._descendants
        if key not in self._descendants:
            return False
        if key[0] == "entry":
            return self._entry_lines.get(key[1]) == line_filter
        if key not in self._line_members:
            self._line_members[key] = frozenset(self._entry_lines.get(eid) for eid in self._descendants[key])
        return line_filter in self._line_members[key]

    def node_status(self, key: NodeKey, *, line_filter: str | None = None) -> NodeSelectionStatus:
        entries = self._filtered_descendants(key, line_filter)
        separate = self._separate.get(key, ())
        eligible_new = [eid for eid in entries if eid in self._new]
        eligible_enrolled = [eid for eid in entries if eid in self._enrolled]
        return NodeSelectionStatus(
            total_count=len(entries),
            new_count=len(eligible_new),
            selected_count=sum(eid in self._selected for eid in eligible_new),
            removed_count=sum(eid in self._removed for eid in eligible_enrolled),
            separate_count=sum(line_filter is None or self._entry_lines.get(eid) == line_filter for eid in separate),
            optional=key in self._optional_groups,
        )

    def counts(self, key: NodeKey, *, line_filter: str | None = None) -> dict[str, int]:
        return self.node_status(key, line_filter=line_filter).counts()

    def state(self, key: NodeKey, *, line_filter: str | None = None) -> SelectionState:
        return self.node_status(key, line_filter=line_filter).state

    def select(self, key, selected=True, *, line_filter: str | None = None):
        if type(selected) is not bool:
            raise ValueError("选择状态必须是布尔值。")
        entries = set(self._filtered_descendants(key, line_filter))
        eligible_new = entries & self._new
        eligible_enrolled = entries & self._enrolled
        if selected:
            self._selected.update(eligible_new)
            self._removed.difference_update(eligible_enrolled)
        else:
            self._selected.difference_update(eligible_new)
            self._removed.update(eligible_enrolled)
        return self.selected_entry_ids

    def select_many(self, keys, *, line_filter=None) -> set[str]:
        """Stage a batch with one identity pass and return the changed entries."""
        entries = {eid for key in keys for eid in self._filtered_descendants(key, line_filter)}
        added = (entries & self._new) - self._selected
        restored = (entries & self._removed) if line_filter is None else set()
        self._selected.update(added)
        self._removed.difference_update(restored)
        return added | restored

    def toggle(self, key, *, line_filter: str | None = None):
        status = self.node_status(key, line_filter=line_filter)
        if not status.total_count:
            return self.selected_entry_ids
        return self.select(key, status.checked_count < status.total_count, line_filter=line_filter)

    def clear(self):
        self._selected.clear()
        self._removed.clear()
        return self.selected_entry_ids

    def clear_removals(self):
        self._removed.clear()
        return self.removed_entry_ids


class StudyPathReviewSelection:
    """Pure hierarchical review-participation view over a route overview, independent of enrollment.

    Follows the same leaf-owned tri-state rules as StudyPathSelection:
    Mixed parents exclude elective choices before applying a line filter.
    - checked (``all``): every reviewable descendant in scope participates in review;
    - mixed (``partial``): some participate and some are paused;
    - unchecked (``none``): all reviewable descendants are paused;
    - toggling ``all`` pauses all reviewable descendants; toggling ``none`` or
      ``partial`` restores all reviewable descendants.
    """

    def __init__(self, overview, paused_members=(), *, grammar_taxonomy=None):
        self._paused: set[str] = set()
        self._descendant_total: dict[NodeKey, int] = {}
        self._descendant_members: dict[NodeKey, tuple[str, ...]] = {}
        self._descendant_entries: dict[NodeKey, tuple[tuple[str | None, str | None], ...]] = {}
        self.refresh(overview, paused_members, grammar_taxonomy=grammar_taxonomy)

    def refresh(self, overview, paused_members=(), *, grammar_taxonomy=None):
        totals: dict[NodeKey, int] = {}
        members: dict[NodeKey, tuple[str, ...]] = {}
        entries_by_node: dict[NodeKey, tuple[tuple[str | None, str | None], ...]] = {}
        projections: dict[tuple[str | None, str | None], tuple[str | None, str | None]] = {}

        optional = {entry["id"] for section in route_sections(overview) if section.get("optional")
                    for entry in section["entries"]}

        def projection(entry):
            # A lesson occurs at several levels, and can also be displayed
            # in the grammar taxonomy. All readers share its immutable row.
            row = entry_review_member(entry), _entry_line(entry)
            return projections.setdefault(row, row)

        def register(kind, node):
            key = kind, node["id"]
            entries = (node,) if kind == "entry" else tuple(iter_node_entries(node))
            separate = _separate_choices([e["id"] for e in entries], optional) if optional else ()
            rows = tuple(projection(entry) for entry in entries if entry["id"] not in separate)
            totals[key] = len(rows)
            members[key] = tuple(member for member, _ in rows if member)
            entries_by_node[key] = rows

        for stage in overview["stages"]:
            register("stage", stage)
            for unit in stage["units"]:
                register("unit", unit)
                for section in unit["sections"]:
                    register("section", section)
                    for entry in section["entries"]:
                        register("entry", entry)
        if grammar_taxonomy is None:
            grammar_taxonomy = build_grammar_taxonomy_tree(overview)
        for category in grammar_taxonomy:
            register(GRAMMAR_CATEGORY_KIND, category)
            for section in category["sections"]:
                register(GRAMMAR_SECTION_KIND, section)
        self._descendant_total = totals
        self._descendant_members = members
        self._descendant_entries = entries_by_node
        self._paused = set(paused_members)

    def set_paused(self, paused_members) -> set[str]:
        updated = set(paused_members)
        changed = self._paused ^ updated
        self._paused = updated
        return changed

    def _filtered_members(self, key: NodeKey, line_filter: str | None = None) -> tuple[int, tuple[str, ...]]:
        if line_filter is None:
            return self._descendant_total[key], self._descendant_members[key]
        matching = [item for item in self._descendant_entries[key] if item[1] == line_filter]
        return len(matching), tuple(member for member, _ in matching if member)

    def node_status(self, key: NodeKey, *, line_filter: str | None = None) -> NodeReviewStatus:
        total, members = self._filtered_members(key, line_filter)
        reviewed = sum(member not in self._paused for member in members)
        return NodeReviewStatus(
            total_count=total,
            reviewable_count=len(members),
            reviewed_count=reviewed,
        )

    def state(self, key: NodeKey, *, line_filter: str | None = None) -> SelectionState:
        return self.node_status(key, line_filter=line_filter).state

    def toggle_plan(self, key: NodeKey, *, line_filter: str | None = None) -> tuple[tuple[str, ...], bool]:
        """Return ``(member_ids, paused)`` to apply when toggling ``key``."""
        _, members = self._filtered_members(key, line_filter)
        status = self.node_status(key, line_filter=line_filter)
        if not status.reviewable_count:
            return (), False
        should_review = status.state != "all"
        return tuple(dict.fromkeys(members)), not should_review

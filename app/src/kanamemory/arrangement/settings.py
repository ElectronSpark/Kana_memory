"""Shapes of the arrangement settings: strict validation, defaults, conversion.

Pure: no storage access. A missing orientation means THOROUGH (the rule the
app had before), so existing data and test stores keep their behaviour; a
missing focus means no focus; a missing review filter means 只做范围内 off and
nothing paused (design 12 H8, H9); a missing line tilt means 正常 (LS4). The
app never writes any of them on its own.
"""
from __future__ import annotations

from .model import Focus, FocusScope, KanaTilt, LineTilt, Orientation, ReviewFilterSetting, SCOPE_KINDS, Tilt

ORIENTATION_KEY = "study_orientation_v1"
FOCUS_KEY = "study_focus_v1"
REVIEW_FILTER_KEY = "study_review_filter_v1"
# The line tilt between words and grammar (design 12 LS4): its own key, so that study_focus_v1 keeps the
# shape an older app validates; a missing key means 正常 (LineTilt.EVEN).
LINES_KEY = "study_lines_v1"
# New recommendations only. The learner's review share remains a separate setting.
GRAMMAR_FIRST_KEY = "grammar_first_new_v1"
# Member snapshots of saved node focus/pause scopes so future route reorderings remap or preserve members
# automatically while study_focus_v1 keeps its v1 shape.
SCOPE_SNAPSHOTS_KEY = "study_scope_snapshots_v1"
MAX_EXCLUDED = 20   # scopes 暂不复习 can hold (design 12 H9)
MAX_EXCLUDED_MEMBERS = 20000   # individual member ids paused via study-path tree checkboxes
MAX_SCOPE_SNAPSHOTS = 32
NODE_SNAPSHOT_KINDS = ("stage", "unit", "section")
VERSION = 1


def _version(value, fields: set[str], name: str) -> None:
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError(f"Invalid {name}")
    if type(value["version"]) is not int or value["version"] != VERSION:
        raise ValueError(f"Unsupported {name} version")


def validate_orientation(value) -> dict:
    """Return a clean copy of a stored orientation or raise ValueError."""
    _version(value, {"version", "mode"}, "study orientation")
    if value["mode"] not in {mode.value for mode in Orientation}:
        raise ValueError("Unknown study orientation")
    return {"version": VERSION, "mode": value["mode"]}


def orientation_of(value) -> Orientation:
    """The orientation a stored value stands for; nothing stored means THOROUGH."""
    if value is None:
        return Orientation.THOROUGH
    return Orientation(validate_orientation(value)["mode"])


def orientation_value(mode: Orientation) -> dict:
    return {"version": VERSION, "mode": Orientation(mode).value}


def validate_focus(value) -> dict:
    """Return a clean copy of a stored focus or raise ValueError."""
    _version(value, {"version", "tilt", "kana", "scope"}, "study focus")
    if value["tilt"] not in {tilt.value for tilt in Tilt}:
        raise ValueError("Unknown focus tilt")
    if value["kana"] not in {tilt.value for tilt in KanaTilt}:
        raise ValueError("Unknown kana tilt")
    scope = value["scope"]
    if scope is not None:
        scope = _scope_value(scope, "Invalid focus scope")
    return {"version": VERSION, "tilt": value["tilt"], "kana": value["kana"], "scope": scope}


def _scope_value(scope, message: str) -> dict:
    """A clean {kind, id} of a stored scope (the focus scope's kinds and id limits) or ValueError(message)."""
    if (not isinstance(scope, dict) or set(scope) != {"kind", "id"} or scope["kind"] not in SCOPE_KINDS
            or not isinstance(scope["id"], str) or not 1 <= len(scope["id"]) <= 1024):
        raise ValueError(message)
    return {"kind": scope["kind"], "id": scope["id"]}


def focus_of(value) -> Focus:
    """The focus a stored value stands for; nothing stored means no focus."""
    if value is None:
        return Focus()
    clean = validate_focus(value)
    scope = clean["scope"]
    return Focus(Tilt(clean["tilt"]), KanaTilt(clean["kana"]),
                 FocusScope(scope["kind"], scope["id"]) if scope else None)


def focus_value(focus: Focus) -> dict:
    scope = focus.scope
    return {"version": VERSION, "tilt": Tilt(focus.tilt).value, "kana": KanaTilt(focus.kana).value,
            "scope": {"kind": scope.kind, "id": scope.id} if scope else None}


def validate_grammar_first(value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError("Invalid grammar-first preference")
    return value


def validate_lines(value) -> dict:
    """Return a clean copy of a stored line tilt ({"version": 1, "tilt": "<name>"}) or raise ValueError."""
    _version(value, {"version", "tilt"}, "study lines")
    if not isinstance(value["tilt"], str) or value["tilt"] not in {tilt.value for tilt in LineTilt}:
        raise ValueError("Unknown line tilt")
    return {"version": VERSION, "tilt": value["tilt"]}


def lines_of(value) -> LineTilt:
    """The line tilt a stored value stands for; nothing stored means 正常 (EVEN)."""
    if value is None:
        return LineTilt.EVEN
    return LineTilt(validate_lines(value)["tilt"])


def lines_value(tilt: LineTilt) -> dict:
    return {"version": VERSION, "tilt": LineTilt(tilt).value}


def validate_review_filter(value) -> dict:
    """Return a clean copy of a stored review filter (design 12 H8, H9) or raise ValueError.

    {"version": 1, "only": bool, "excluded": [{"kind", "id"}, ...]} with
    optional "excluded_members": [str, ...] (omitted when empty for backward
    compatibility with v1 readers): at most MAX_EXCLUDED scopes and
    MAX_EXCLUDED_MEMBERS member ids, no duplicates.
    """
    required = {"version", "only", "excluded"}
    if not isinstance(value, dict) or not required.issubset(value) or not set(value).issubset(required | {"excluded_members"}):
        raise ValueError("Invalid study review filter")
    if type(value["version"]) is not int or value["version"] != VERSION:
        raise ValueError("Unsupported study review filter version")
    if type(value["only"]) is not bool:
        raise ValueError("Invalid review filter switch")
    excluded = value["excluded"]
    if not isinstance(excluded, list) or len(excluded) > MAX_EXCLUDED:
        raise ValueError("Invalid paused scopes")
    clean, seen = [], set()
    for scope in excluded:
        item = _scope_value(scope, "Invalid paused scope")
        identity = (item["kind"], item["id"])
        if identity in seen:
            raise ValueError("A paused scope is listed twice")
        seen.add(identity)
        clean.append(item)
    result = {"version": VERSION, "only": value["only"], "excluded": clean}
    if "excluded_members" in value:
        raw_members = value["excluded_members"]
        if not isinstance(raw_members, list) or len(raw_members) > MAX_EXCLUDED_MEMBERS:
            raise ValueError("Invalid paused members")
        members, seen_members = [], set()
        for member in raw_members:
            if not isinstance(member, str) or not 1 <= len(member) <= 1024:
                raise ValueError("Invalid paused member")
            if member in seen_members:
                raise ValueError("A paused member is listed twice")
            seen_members.add(member)
            members.append(member)
        if members:
            result["excluded_members"] = members
    return result


def review_filter_of(value) -> ReviewFilterSetting:
    """The review filter a stored value stands for; nothing stored means off and nothing paused."""
    if value is None:
        return ReviewFilterSetting()
    clean = validate_review_filter(value)
    return ReviewFilterSetting(
        clean["only"],
        tuple(FocusScope(item["kind"], item["id"]) for item in clean["excluded"]),
        tuple(clean.get("excluded_members", ())),
    )


def review_filter_value(setting: ReviewFilterSetting) -> dict:
    value = {"version": VERSION, "only": bool(setting.only),
             "excluded": [{"kind": scope.kind, "id": scope.id} for scope in setting.excluded]}
    if setting.excluded_members:
        value["excluded_members"] = list(setting.excluded_members)
    return value


def validate_scope_snapshots(value) -> dict:
    """Return a clean copy of stored node-scope snapshots or raise ValueError.

    {"version": 1, "nodes": {"<route_id>|<node_id>": {"kind": "stage"|"unit"|"section",
    "title": str, "members": [str, ...]}}}.
    """
    _version(value, {"version", "nodes"}, "study scope snapshots")
    raw_nodes = value["nodes"]
    if not isinstance(raw_nodes, dict) or len(raw_nodes) > MAX_SCOPE_SNAPSHOTS:
        raise ValueError("Invalid study scope snapshots")
    clean_nodes = {}
    for scope_id, entry in raw_nodes.items():
        if (not isinstance(scope_id, str) or not 1 <= len(scope_id) <= 1024
                or FocusScope.split_node(scope_id) is None):
            raise ValueError("Invalid scope snapshot identity")
        if not isinstance(entry, dict) or set(entry) != {"kind", "title", "members"}:
            raise ValueError("Invalid scope snapshot entry")
        kind, title, raw_members = entry["kind"], entry["title"], entry["members"]
        if kind not in NODE_SNAPSHOT_KINDS:
            raise ValueError("Unknown scope snapshot node kind")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 512:
            raise ValueError("Invalid scope snapshot title")
        if not isinstance(raw_members, list) or len(raw_members) > MAX_EXCLUDED_MEMBERS:
            raise ValueError("Invalid scope snapshot members")
        members, seen = [], set()
        for member in raw_members:
            if not isinstance(member, str) or not 1 <= len(member) <= 1024:
                raise ValueError("Invalid scope snapshot member")
            if member in seen:
                raise ValueError("A scope snapshot member is listed twice")
            seen.add(member)
            members.append(member)
        clean_nodes[scope_id] = {"kind": kind, "title": title.strip(), "members": members}
    return {"version": VERSION, "nodes": clean_nodes}


def scope_snapshots_of(value) -> dict[str, dict]:
    """The stored node snapshots ({scope_id: {kind, title, members}}); empty when missing."""
    if value is None:
        return {}
    return validate_scope_snapshots(value)["nodes"]


def scope_snapshots_value(nodes: dict[str, dict]) -> dict:
    return validate_scope_snapshots({"version": VERSION, "nodes": nodes})

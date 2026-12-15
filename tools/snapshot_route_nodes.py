"""Snapshot core study-path node members for C2 focus/pause migration (LEGACY_NODE_SNAPSHOTS)
and simulate stage/unit/section overlap migration between two MAIN_ROUTE_ORDER versions.

Usage:
  1. Export pre-reorder node snapshots (stage, unit & section -> {kind, title, members}) for inclusion
     under study_path_catalog["LEGACY_NODE_SNAPSHOTS"]:
       python tools/snapshot_route_nodes.py --order land50_order.json --out legacy_nodes.json
  2. Simulate migration from a baseline order to a candidate new order using the exact runtime
     matching rule (arrangement/sources/scope_kinds.match_migrated_node):
       python tools/snapshot_route_nodes.py --order land50_order.json --test-overlap land51_order.json \
           --overlap-report overlap.tsv
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app/src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_main_route_order as checker  # noqa: E402


def snapshot_tree_nodes(tree, *, kinds=("stage", "unit", "section"), include_optional: bool = False) -> dict[str, dict]:
    """Extract ``{node_id: {"kind": kind, "title": title, "members": [...]}}`` for core route nodes."""
    from kanamemory.arrangement.sources.scope_kinds import _entries, _find_with_kind, iter_tree_nodes
    selected = set(kinds)
    filtered = {"stages": [s for s in tree.get("stages", ()) if include_optional or not s.get("optional")]}
    nodes: dict[str, dict] = {}
    for node_id, kind, title, members in iter_tree_nodes(filtered):
        if kind not in selected or not members:
            continue
        if node_id in nodes:
            raise ValueError(f"Duplicate route node: {node_id}")
        subtree, _, _ = _find_with_kind(filtered, node_id)
        ordered = dict.fromkeys(
            entry["content_id"] if entry["kind"] == "learning" else entry["id"]
            for entry in _entries(subtree) if entry.get("kind") in ("learning", "kana"))
        if set(ordered) != members:
            raise ValueError(f"Inconsistent route node: {node_id}")
        nodes[node_id] = {"kind": kind, "title": title, "members": list(ordered)}
    return nodes


def simulate_overlap(old_nodes: dict[str, dict], new_tree) -> list[dict]:
    """Simulate runtime focus migration for every node in ``old_nodes`` against ``new_tree``."""
    from kanamemory.arrangement.sources.scope_kinds import _find_with_kind, _node_members, match_migrated_node
    live_members = _node_members(new_tree)
    rows: list[dict] = []
    for node_id, entry in sorted(old_nodes.items()):
        kind, title = entry["kind"], entry["title"]
        old_members = frozenset(entry["members"])
        surviving = old_members & live_members
        if (found := _find_with_kind(new_tree, node_id)) is not None:
            subtree, node, current_kind = found
            current = _node_members(subtree)
            same = current == old_members and current_kind == kind
            union = old_members | current
            rows.append({
                "old_id": node_id, "kind": kind, "old_title": title, "old_count": len(old_members),
                "surviving": len(surviving),
                "status": "unchanged_id" if same else "preserved_members" if surviving else "empty",
                "jaccard": round(len(old_members & current) / len(union), 4) if union else 0.0,
                "new_id": node_id, "new_title": str(node.get("title") or node_id),
            })
            continue
        if not surviving:
            rows.append({
                "old_id": node_id, "kind": kind, "old_title": title, "old_count": len(old_members),
                "surviving": 0, "status": "empty", "jaccard": 0.0, "new_id": "", "new_title": "",
            })
            continue
        # A disappearing lesson cannot turn a subset into the unique exact successor.
        matched = match_migrated_node(new_tree, kind, old_members)
        if matched is not None:
            new_id, _, new_title, new_members = matched
            inter = len(surviving & new_members)
            union = len(surviving | new_members)
            rows.append({
                "old_id": node_id, "kind": kind, "old_title": title, "old_count": len(old_members),
                "surviving": len(surviving), "status": "remapped", "jaccard": round(inter / union, 4),
                "new_id": new_id, "new_title": new_title,
            })
        else:
            rows.append({
                "old_id": node_id, "kind": kind, "old_title": title, "old_count": len(old_members),
                "surviving": len(surviving), "status": "preserved_members", "jaccard": 0.0,
                "new_id": "", "new_title": "",
            })
    return rows


def _read_existing_snapshots(path: Path) -> dict[str, dict]:
    from kanamemory.study_path_catalog import LEGACY_NODE_SNAPSHOTS_KEY
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("payload"), dict):
        from kanamemory.content_pack import decode_value
        data = decode_value(data["payload"]).get(LEGACY_NODE_SNAPSHOTS_KEY, {})
    if isinstance(data, dict) and LEGACY_NODE_SNAPSHOTS_KEY in data:
        data = data[LEGACY_NODE_SNAPSHOTS_KEY]
    if not isinstance(data, dict):
        raise ValueError("Expected a dictionary of legacy route snapshots")
    for key, row in data.items():
        if (not key.strip() or not isinstance(row, dict) or row.get("kind") not in ("stage", "unit", "section")
                or not isinstance(row.get("title"), str) or not row["title"].strip()
                or not isinstance(row.get("members"), list) or not row["members"]
                or any(not isinstance(cid, str) or not cid.strip() for cid in row["members"])
                or len(set(row["members"])) != len(row["members"])):
            raise ValueError(f"Invalid legacy route snapshot: {key}")
    return data


def main(argv=None) -> int:
    from kanamemory.learning_content import learning_items
    from kanamemory.study_path_catalog import build_study_path
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--order", type=Path, help="baseline MAIN_ROUTE_ORDER (.json or study_path_catalog.json)")
    parser.add_argument("--namespace", type=Path, help="baseline study_path_catalog namespace JSON")
    parser.add_argument("--merge-existing", type=Path, help="existing LEGACY_NODE_SNAPSHOTS JSON to merge into")
    parser.add_argument("--out", type=Path, help="write LEGACY_NODE_SNAPSHOTS JSON dict to FILE")
    parser.add_argument("--test-overlap", type=Path,
                        help="candidate new MAIN_ROUTE_ORDER (.json or study_path_catalog.json) to test migration")
    parser.add_argument("--overlap-report", type=Path, help="optional TSV output for --test-overlap rows")
    args = parser.parse_args(argv)
    if args.overlap_report and not args.test_overlap:
        parser.error("--overlap-report requires --test-overlap")
    sources = [p for p in (args.order, args.namespace, args.merge_existing, args.test_overlap) if p]
    for output in (args.out, args.overlap_report):
        if output is None:
            continue
        if any(output.resolve() == path.resolve() or (
                output.exists() and path.exists() and output.samefile(path)) for path in sources):
            parser.error("Snapshot and report outputs must be separate from each other and all inputs")
        sources.append(output)

    items = learning_items()
    kana = checker._installed_kana()
    base_order = checker.read_order(args.order, args.namespace)
    base_tree = build_study_path(kana, items, main_route_order=[] if base_order is None else base_order)
    snapshots = snapshot_tree_nodes(base_tree)
    if args.merge_existing:
        # The earliest baseline owns reused IDs. Overwriting it would change old learners' scopes.
        snapshots.update(_read_existing_snapshots(args.merge_existing))

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(
            (json.dumps(snapshots, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        )
        print(f"wrote {len(snapshots)} node snapshots to {args.out}")

    if args.test_overlap is not None:
        new_order = checker.read_order(args.test_overlap)
        new_tree = build_study_path(kana, items, main_route_order=[] if new_order is None else new_order)
        rows = simulate_overlap(snapshots, new_tree)
        for kind in ("stage", "unit", "section"):
            subset = [r for r in rows if r["kind"] == kind]
            counts = {s: sum(1 for r in subset if r["status"] == s)
                      for s in ("unchanged_id", "remapped", "preserved_members", "empty")}
            print(f"{kind}s ({len(subset)}): unchanged={counts['unchanged_id']}, remapped={counts['remapped']}, "
                  f"preserved_members={counts['preserved_members']}, empty={counts['empty']}")
        if args.overlap_report is not None:
            args.overlap_report.parent.mkdir(parents=True, exist_ok=True)
            with args.overlap_report.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=["kind", "old_id", "old_title", "old_count", "surviving",
                                "status", "jaccard", "new_id", "new_title"],
                    delimiter="\t",
                    lineterminator="\n",
                )
                writer.writeheader()
                writer.writerows(rows)
            print(f"wrote overlap report to {args.overlap_report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

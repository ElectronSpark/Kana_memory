"""Read-only bridge from a reviewed private package to existing-course preview.

This is a transient display result, not an admission receipt or stored format.
No generated lesson/example is installed and no learning state is prepared.
"""
from copy import deepcopy

from ..learning_dependencies import build_dependency_plan
from ..material_review import presentation_fingerprint
from .guides import passage
from .model import ReaderPage
from .pack_reader import open_private_pack
from .local_pack import build_pack
from .production import validate_job
from .selection_state import selection_snapshot


def preview_import(service, read_job, read_bytes, entry_ids, *, active, lookup=None):
    if not isinstance(entry_ids, (list, tuple)):
        raise ValueError("请选择当前私用包中的不同片段。")
    entry_ids = tuple(entry_ids)  # Freeze selection before any host callback.
    if (not callable(read_job) or not callable(read_bytes) or not callable(active)
            or not 1 <= len(entry_ids) <= 8 or any(not isinstance(eid, str) for eid in entry_ids)
            or len(set(entry_ids)) != len(entry_ids)):
        raise ValueError("请选择当前私用包中的不同片段。")
    if lookup is None:
        from ..learning_content import learning_item_view
        lookup = learning_item_view
    store, learning = service.store, service.learning_store

    def alive():
        if (active() is not True or service.store is not store or service.learning_store is not learning
                or learning is None or learning.store is not store):
            raise ValueError("导入预览已离开或档案已变化。")

    def checked_lookup(cid):
        alive()
        item = deepcopy(lookup(cid))
        alive()
        return item

    alive()
    job = validate_job(read_job())
    alive()
    # Validate the whole artifact before selection: hidden invalid rows cannot
    # be smuggled through by selecting only a valid-looking excerpt.
    data = read_bytes()
    alive()
    reader = open_private_pack(data, checked_lookup)
    pack = reader.pack
    if build_pack(job, title=reader.title) != pack:
        raise ValueError("候选审校或保留范围已变化，请重新生成私用包。")
    chosen = set(entry_ids)
    entries = [deepcopy(row) for row in pack["payload"]["entries"] if row["id"] in chosen]
    if len(entries) != len(chosen):
        raise ValueError("选择不属于当前私用包，请重新选择。")
    occurrences = {}
    for entry in entries:  # Original source order, independent of checkbox order.
        for mapping in entry["draft"]["mappings"]:
            occurrences.setdefault(mapping["target_id"], []).append({
                "entry_id": entry["id"], "segment_id": entry["segment"]["id"],
                "start": mapping["start"], "end": mapping["end"], "quote": mapping["quote"],
                "hint": mapping["hint"], "reviewed_reading": mapping["reading"],
            })
    target_ids = list(occurrences)
    cached = {}

    def current(cid):
        item = checked_lookup(cid)
        cached[cid] = deepcopy(item)
        return item

    # Fresh read-only connection and bounded reachable closure; preserves
    # Q037/Q041, and never turns material contact into independent evidence.
    alive()
    evidence = selection_snapshot(target_ids, learning, lookup=current)
    alive()
    frozen = {row["id"]: row for row in pack["payload"]["catalog"]}
    for cid in target_ids:
        item = cached.get(cid)
        if not item or presentation_fingerprint(item) != frozen[cid]["target_sha256"]:
            raise ValueError("关联课程修订已变化，请重新审校。")

    # Reuse the existing dependency ordering, with only this checked closure.
    # No learning_store here: avoid broad enrollment/history projections or
    # turning this structural plan into formal admission authorization.
    catalog = [cached[cid] for cid in evidence["prerequisites"]]
    plan = build_dependency_plan(target_ids, catalog, allow_unresolved=True)
    rows = []
    for cid in plan["ordered_ids"]:
        item = cached[cid]
        state = evidence["states"][cid]
        rows.append({"id": cid, "title": item["title"], "meaning": item.get("meaning", ""),
            "role": "target" if cid in occurrences else "prerequisite",
            "enrolled": state.get("enrolled"), "shown_abilities": state.get("shown_abilities", []),
            "practice_ready_abilities": state.get("practice_ready_abilities", []),
            "independent_abilities": state.get("independent_abilities", []),
            "mastery": "not_estimated", "occurrences": occurrences.get(cid, [])})

    # Read back source and exact bounded catalogue after callbacks/evidence
    # collection. A changed artifact cannot inherit the previous round's plan.
    alive()
    data = read_bytes()
    alive()
    again = open_private_pack(data, checked_lookup)
    alive()
    if again.pack != pack:
        raise ValueError("私用包已变化，请重新打开导入预览。")
    latest_job = read_job()
    alive()
    if validate_job(latest_job) != job:
        raise ValueError("候选审校或取舍已变化，请重新查看。")
    if selection_snapshot(target_ids, learning, lookup=checked_lookup) != evidence:
        raise ValueError("关联学习状态已变化，请重新查看导入预览。")
    for cid, item in cached.items():
        if checked_lookup(cid) != item:
            raise ValueError("导入预览的课程或前置已变化，请重新查看。")
    alive()
    return deepcopy({"title": reader.title, "pack_sha256": pack["sha256"],
        "request_id": pack["payload"]["request_id"], "entry_ids": [row["id"] for row in entries],
        "entries": entries, "target_ids": target_ids, "courses": rows,
        "mapped_targets": [{**frozen[cid], "occurrences": occurrences[cid],
                            "state": evidence["states"].get(cid)} for cid in target_ids],
        "ordered_ids": plan["ordered_ids"], "unresolved": plan["unresolved"],
        "not_enrolled_ids": [row["id"] for row in rows if row["enrolled"] is False],
        "evidence": evidence, "admission": "not_evaluated", "persistent_changes": False,
        "source_positions": "package_record_only",
        "reader_page": ReaderPage(passage("\n".join(row["segment"]["quote"] for row in entries)), 0)})

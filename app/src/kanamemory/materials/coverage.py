"""Reviewed material coverage and prerequisite checks, without learner-state writes."""
from __future__ import annotations

import unicodedata

from .production import eligible, fingerprint, text, validate_job


def dependency_report(targets, prerequisites, available_ids):
    """Missing graph nodes are unknown, never silently treated as a leaf.

    available_ids must come from a caller's explicit previously introduced/known
    snapshot, not from the recommendation being produced by this function.
    """
    if (not isinstance(prerequisites, dict) or len(prerequisites) > 512
            or not isinstance(available_ids, (set, frozenset, list, tuple)) or len(available_ids) > 512
            or not isinstance(targets, (set, frozenset, list, tuple)) or len(targets) > 48):
        raise ValueError("前置关系快照超出本批范围。")
    for cid in [*targets, *available_ids]:
        text(cid, 256)
    available = set(available_ids)
    for cid, deps in prerequisites.items():
        text(cid, 256)
        if not isinstance(deps, list) or len(deps) > 48:
            raise ValueError("前置关系列表无效。")
        for dep in deps:
            text(dep, 256)
        if len(set(deps)) != len(deps):
            raise ValueError("前置关系重复。")
    result = {}
    for target in sorted(set(targets)):
        missing, unintroduced, cycles, visited = set(), set(), set(), set()
        # An iterative walk bounds work and handles a long valid chain without recursion.
        stack = [(target, ())]
        while stack:
            node, ancestors = stack.pop()
            if node in ancestors:
                cycles.update((*ancestors[ancestors.index(node):], node))
                continue
            if node in visited:
                continue
            visited.add(node)
            if node not in prerequisites:
                missing.add(node)
                continue
            for dependency in prerequisites[node]:
                if dependency not in available:
                    unintroduced.add(dependency)
                stack.append((dependency, (*ancestors, node)))
        result[target] = {"ready": not (missing or unintroduced or cycles),
                          "missing_graph_ids": sorted(missing),
                          "unintroduced_ids": sorted(unintroduced), "cycle_ids": sorted(cycles)}
    return result


def coverage_report(jobs):
    """Count reviewed opportunities, not completed learning or evidence of mastery.

    Duplicate checkpoints cannot inflate coverage; conflicting versions require
    the caller to select a version instead of relying on list order.
    """
    if not isinstance(jobs, list) or len(jobs) > 32:
        raise ValueError("每次最多汇总 32 个小批。")
    checked, versions = [], {}
    for raw in jobs:
        job = validate_job(raw)
        request_id, version = job["request_id"], fingerprint(job)
        if request_id in versions:
            if versions[request_id] != version:
                raise ValueError("同一任务有多个取舍或审校版本，请先选择当前版本。")
            continue
        versions[request_id] = version
        checked.append(job)
    counters, seen = {}, set()
    states = {"unreviewed": 0, "uncertain_or_rejected": 0, "reviewed": 0, "discarded": 0}
    for job in checked:
        if job["response"] is None:
            states["unreviewed"] += len(job["request"]["segments"])
            continue
        snippets = {s["segment_id"]: s for s in job["request"]["segments"]}
        catalog = {c["id"]: c for c in job["request"]["catalog"]}
        decisions = {d["segment_id"]: d["choice"] for d in job["decisions"]}
        reviewed_ids = {r["segment_id"] for r in job["reviews"]}
        for draft in job["response"]["rows"]:
            sid = draft["segment_id"]
            if decisions.get(sid) == "discard":
                states["discarded"] += 1
                continue
            if not eligible(job, draft):
                states["uncertain_or_rejected" if sid in reviewed_ids or draft["uncertainties"]
                       else "unreviewed"] += 1
                continue
            states["reviewed"] += 1
            snippet = snippets[sid]
            context = unicodedata.normalize("NFC", snippet["quote"])
            source = job["source"]["source_sha256"]
            for mapping in draft["mappings"]:
                cid = mapping["target_id"]
                revision = fingerprint(catalog[cid])
                row = counters.setdefault((cid, revision), {"occurrences": set(), "contexts": set(),
                                                           "kept": set(), "sources": set()})
                anchor = (source, snippet["source_segment_id"], mapping["start"], mapping["end"])
                exact = (cid, revision, *anchor)
                if exact not in seen:
                    row["occurrences"].add(anchor)
                    row["contexts"].add(context)
                    row["sources"].add(source)
                    seen.add(exact)
                if decisions.get(sid) == "keep":
                    row["kept"].add(context)
    return {"version": 1, "counts_are": "reviewed_opportunities_not_learning_progress",
            "job_count": len(checked), "candidate_states": states,
            "targets": [{"target_id": cid, "target_revision": revision,
                         "reviewed_occurrences": len(row["occurrences"]),
                         "distinct_contexts": len(row["contexts"]), "kept_contexts": len(row["kept"]),
                         "source_count": len(row["sources"])} for (cid, revision), row in sorted(counters.items())]}

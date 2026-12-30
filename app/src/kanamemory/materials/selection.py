"""Explainable candidate selection from reviewed mappings, never a mastery update."""
from __future__ import annotations

import math
import unicodedata

from .production import eligible, validate_job


def recommend(job, familiarity, *, limit=4, max_new_targets=2, exposure_counts=None,
              prerequisites=None, available_ids=None):
    """Greedily cover different targets; estimates describe mapped spans only.

    Unmapped vocabulary/grammar is unknown. A high mapped-known ratio is not a
    claim that the learner understands the whole sentence or its media context.
    """
    job = validate_job(job)
    if (type(limit) is not int or not 1 <= limit <= 8 or type(max_new_targets) is not int
            or not 0 <= max_new_targets <= 8 or not isinstance(familiarity, dict)):
        raise ValueError("选材范围无效。")
    catalog = {c["id"] for c in job["request"]["catalog"]}
    if (prerequisites is None) != (available_ids is None):
        raise ValueError("前置关系和已引入项快照必须同时提供。")
    dependency_checks = None
    if prerequisites is not None:
        from .coverage import dependency_report
        dependency_checks = dependency_report(catalog, prerequisites, available_ids)
    for key, value in familiarity.items():
        if (key not in catalog or type(value) not in {int, float}
                or not math.isfinite(value) or not 0 <= value <= 1):
            raise ValueError("熟悉度仅接受当前目录内的 0—1 快照。")
    exposure_counts = {} if exposure_counts is None else exposure_counts
    if (not isinstance(exposure_counts, dict) or any(k not in catalog or type(v) is not int
            or not 0 <= v <= 1_000_000 for k, v in exposure_counts.items())):
        raise ValueError("接触次数无效。")
    if job["response"] is None:
        return []
    discarded = {d["segment_id"] for d in job["decisions"] if d["choice"] == "discard"}
    text_by_id = {s["segment_id"]: s["quote"] for s in job["request"]["segments"]}
    candidates = []
    for row in job["response"]["rows"]:
        if row["segment_id"] in discarded or not eligible(job, row):
            continue
        targets = frozenset(m["target_id"] for m in row["mappings"])
        if dependency_checks is not None and any(not dependency_checks[t]["ready"] for t in targets):
            continue
        known = sum(familiarity.get(target, 0) >= .7 for target in targets)
        if len(targets) - known <= max_new_targets:
            candidates.append((row["segment_id"], targets, known))
    chosen, covered, seen_text = [], set(), set()
    while candidates and len(chosen) < limit:
        def score(candidate):
            sid, targets, known = candidate
            fresh = math.fsum(1 / (1 + exposure_counts.get(t, 0)) for t in sorted(targets - covered))
            # Both terms are bounded and exposed; no opaque model difficulty score.
            return fresh + known / len(targets)
        best = max(candidates, key=score)
        candidates.remove(best)
        sid, targets, known = best
        key = unicodedata.normalize("NFC", text_by_id[sid])
        if key in seen_text:
            continue
        chosen.append({"segment_id": sid, "target_ids": sorted(targets),
                       "mapped_known": known, "mapped_total": len(targets),
                       "new_target_ids": sorted(t for t in targets if familiarity.get(t, 0) < .7),
                       "new_coverage_ids": sorted(targets - covered), "score": round(score(best), 6),
                       "prerequisite_check": "passed" if dependency_checks is not None else "not_assessed",
                       "unmapped_context": "not_assessed"})
        seen_text.add(key)
        covered.update(targets)
    return chosen

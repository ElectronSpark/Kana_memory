"""Read-only diagnostics for preview exports. Never supply a playable bank or authority."""
from dataclasses import dataclass

from .catalog import daily


@dataclass(frozen=True)
class Preview:
    entries: tuple[str, ...]
    transfers: tuple[str, ...]
    task_keys: tuple[tuple[str, str], ...]
    guide_ids: tuple[str, ...]
    sense_previews: tuple[tuple[str, str], ...]


def _collect(part, scope, rows, transfers, lessons, seen):
    trial = scope == "trial"
    if (type(part["schema_version"]) is not int or part["schema_version"] != 1
            or part["scope"] != scope or part["preview_only"] is not True
            or part["approved_revisions"] != {} or (trial and part["transfers"])):
        raise ValueError("expected an unapproved preview export")
    records = part["records"]
    if set(records) & seen or set(part["lessons"]) & lessons.keys():
        raise ValueError("overlapping exports")
    ids, courses = set(), set()
    for group, target in (("rows", rows), ("transfers", transfers)):
        for row in part[group]:
            eid, cid = row["entry_id"], row["course_id"]
            record = records[eid]
            order = record["order"]
            lesson = part["lessons"][cid]
            if (type(order) is not int or order < 0 or order in target or eid in ids
                    or cid != record["course_id"] or not record["revision"]
                    or record["revision"] != lesson["revision"]
                    or record["focus_sense_id"] != row.get("focus_sense_id", row["sense_id"])):
                raise ValueError("invalid preview order or binding")
            if trial and (record["practice_approved"] is not False or record["release_ready"] is not False
                          or record["origin_status"] != "candidate" or row["sources"]):
                raise ValueError("candidate origins cannot authorize answers")
            if not record["source_ids"] or not set(record["source_ids"]) <= part["sources"].keys():
                raise ValueError("missing source references")
            ids.add(eid)
            courses.add(cid)
            target[order] = row
    if ids != records.keys() or courses != part["lessons"].keys():
        raise ValueError("orphaned records or projections")
    seen.update(ids)
    lessons.update(part["lessons"])


def inspect(existing, rules, *, trial=None):
    """Compare task identities without a profile. Daily and transfer orders are independent."""
    rows, transfers, lessons, seen = {}, {}, {}, set()
    try:
        _collect(existing, "existing", rows, transfers, lessons, seen)
        if trial is not None:
            _collect(trial, "trial", rows, transfers, lessons, seen)
        ordered = [rows[i] for i in sorted(rows)]
        extra = [transfers[i] for i in sorted(transfers)]
        bank = daily(ordered, rules, lessons.get, transfers=extra, listening=True)
        if bank.unbound:
            raise ValueError("missing lesson in preview")
        return Preview(tuple(r["entry_id"] for r in ordered), tuple(r["entry_id"] for r in extra),
                       tuple((c.task_id, c.key) for c in bank.cards), tuple(g.rule_id for g in bank.guides),
                       bank.sense_previews)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("malformed preview export") from exc

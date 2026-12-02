"""Rebind varied_practice and context_choice entries after lesson text edits.

When a lesson's text fields (any field in ``material_review.ITEM_FIELDS``:
``revision``, ``title``, ``reading``, ``meaning``, ``instruction``,
``question_templates``, ``source_urls``) change in the teaching sources, its
``item_fingerprint`` changes.  Without rebinding, the runtime's
``_practice_binding()`` stops finding the lesson's authored templates in
``varied_practice.json`` and ``context_choice.json``, and
``template_retirements`` keyed on the old fingerprint stop applying to the new
lesson.

For each rebound lesson ``cid``, this tool:
  1. Archives the current active binding ``{item_fingerprint, item_revision,
     templates, contexts}`` (without nested ``history``) into
     ``items[cid]["history"][old_fp]`` in ``varied_practice.json`` and/or
     ``context_choice.json`` so enrolled learners holding older snapshots stay
     valid.
  2. Updates active ``item_fingerprint`` and ``item_revision`` to the edited
     lesson while keeping active ``templates`` and ``contexts`` (and all
     template SHA-256 hashes) intact.
  3. Keeps ``template_retirements[cid][old_fp]`` in ``varied_practice.json``
     and copies/merges its retirements into ``template_retirements[cid][new_fp]``
     (covering both ``varied_practice`` and ``context_choice`` kinds).
  4. Enforces Rule c: refuses ``--apply`` if a lesson's fingerprint changed
     without bumping ``item["revision"]`` (override with
     ``--allow-unchanged-revision``).
  5. Inspects ``learning_material_review.json`` (``items``,
     ``lesson_presentations.items``, ``target_fingerprints``) and reports any
     references affected by the edited lessons.

Default mode is dry-run; pass ``--apply`` to write changes.  Writing into a git
working tree is refused unless ``--allow-repository`` is passed.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "app" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "app" / "src"))

from kanamemory import content_library_merge, content_pack, material_review

PRACTICE_NAMESPACES = ("varied_practice", "context_choice")
DEFAULT_REVIEW = ROOT / "app" / "src" / "kanamemory" / "resources" / "learning_material_review.json"


class RebindError(ValueError):
    """Input, safety or revision error that aborts rebinding before writing."""


# ------------------------------------------------------------------ JSON formatting style

def _render(doc, style):
    if style["indent"] is None:
        text = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    else:
        text = json.dumps(doc, ensure_ascii=False, indent=style["indent"])
    text += "\n"
    if style["crlf"]:
        text = text.replace("\n", "\r\n")
    return text.encode("utf-8")


def detect_style(raw):
    """(document, style) for a JSON file whose byte style can be preserved."""
    text = raw.decode("utf-8")
    crlf = "\r\n" in text[:400] or text.endswith("\r\n")
    doc = json.loads(text)
    for indent in (2, 1, None):
        style = {"crlf": crlf, "indent": indent}
        if _render(doc, style) == raw:
            return doc, style
    return doc, {"crlf": crlf, "indent": 2}


def _template_digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()


# ------------------------------------------------------------------ repository guard

def _normal(path):
    return Path(os.path.normcase(str(Path(path).resolve())))


def _within(path, root):
    return path == root or root in path.parents


def repository_write_problem(teaching, roots=None):
    """Why writing into this teaching directory is refused without --allow-repository, or None."""
    target = _normal(teaching)
    if roots is None:
        roots = {_normal(ROOT)}
        resources = ROOT / "app" / "src" / "kanamemory" / "resources"
        if resources.exists():
            roots.add(_normal(resources).parents[3])
    for root in sorted(roots):
        if _within(target, root):
            return f"{teaching} is inside the repository {root}"
    for folder in (target, *target.parents):
        if (folder / ".git").exists():
            return f"{teaching} is inside the git working tree {folder}"
    return None


# ------------------------------------------------------------------ loading teaching catalogues

def _load_split_module():
    name = "kanamemory_content_source_split"
    if name in sys.modules:
        return sys.modules[name]
    path = Path(__file__).resolve().parent / "content_source_split.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_catalogue_items(source):
    """Load ``{content_id: raw_item}`` from a flat teaching dir, split source dir, or teaching sqlite pack."""
    path = Path(source)
    if not path.exists():
        raise RebindError(f"Teaching source not found: {path}")
    items = {}
    if path.is_file():
        wanted = frozenset(content_library_merge.CATALOGUE_NAMESPACES)
        for name, payload in content_pack.read_pack_namespaces(path):
            if name in wanted:
                for cid, item in content_library_merge.catalogue_items(payload):
                    items[cid] = item
        if not items:
            raise RebindError(f"No catalogue lessons found in {path}")
        return items

    is_split = (path / "index.json").is_file() or any(
        (path / name / "manifest.json").is_file() for name in content_library_merge.CATALOGUE_NAMESPACES
    )
    splitter = _load_split_module() if is_split else None
    for name in content_library_merge.CATALOGUE_NAMESPACES:
        raw_bytes = None
        flat = path / f"{name}.json"
        split_dir = path / name
        if flat.is_file():
            raw_bytes = flat.read_bytes()
        elif splitter is not None and (split_dir / "manifest.json").is_file():
            raw_bytes = splitter.assemble(split_dir)
        if raw_bytes is None:
            continue
        doc = json.loads(raw_bytes.decode("utf-8"))
        if doc.get("format") != content_pack.NAMESPACE_FORMAT or doc.get("name") != name:
            raise RebindError(f"{path}: unexpected namespace document for {name}")
        payload = content_pack.decode_value(doc["payload"])
        for cid, item in content_library_merge.catalogue_items(payload):
            items[cid] = item
    if not items:
        raise RebindError(f"No catalogue lessons found in {path}")
    return items


# ------------------------------------------------------------------ material_review parity & checks

def load_review_data(path):
    """Read a ``learning_material_review.json`` file, or return None if omitted."""
    if path is None:
        return None
    file_path = Path(path)
    if not file_path.is_file():
        raise RebindError(f"Review overlay file not found: {file_path}")
    return json.loads(file_path.read_text(encoding="utf-8"))


def apply_review_overlay(item, review):
    """Apply ``learning_material_review.json`` identically to ``material_review.reviewed_item()``."""
    result = deepcopy(item)
    if not isinstance(review, dict):
        return result
    cid = item.get("id")
    entry = review.get("items", {}).get(cid)
    if entry and material_review.item_fingerprint(item) in entry.get("input_sha256s", [entry["before_sha256"]]):
        result.update(deepcopy(entry["replacement_fields"]))
        result["material_review"] = review["revision"]
    presentation = review.get("lesson_presentations", {}).get("items", {}).get(cid)
    if (presentation and not result.get("ai_generated")
            and material_review.presentation_fingerprint(result) in presentation.get("input_sha256s", [])):
        fields = presentation.get("replacement_fields", {})
        if not isinstance(fields, dict) or not set(fields) <= material_review.PRESENTATION_REPLACEMENTS:
            raise RebindError(f"{cid}: invalid lesson_presentations replacement in review file")
        candidate = {**result, **deepcopy(fields)}
        if material_review.presentation_fingerprint(candidate) != presentation.get("after_sha256"):
            raise RebindError(f"{cid}: lesson_presentations after_sha256 mismatch in review file")
        result = candidate
    return result


def inspect_review_references(cid, raw_item, effective_item, old_fps, review):
    """Return structured warnings for any references to ``cid`` inside ``learning_material_review.json``."""
    if not isinstance(review, dict):
        return []
    warnings = []
    raw_fp = material_review.item_fingerprint(raw_item)
    new_fp = material_review.item_fingerprint(effective_item)
    new_pres_fp = material_review.presentation_fingerprint(effective_item)

    item_entry = review.get("items", {}).get(cid)
    if isinstance(item_entry, dict):
        inputs = set(item_entry.get("input_sha256s", [item_entry.get("before_sha256")]))
        matched = raw_fp in inputs
        warnings.append({
            "lesson_id": cid,
            "section": "items",
            "still_matches": matched,
            "message": (
                f"{cid}: referenced by learning_material_review.json items "
                f"({'still matches edited raw item' if matched else 'NO LONGER MATCHES edited raw item — verify/retire overlay entry'})"
            ),
        })

    pres_entry = review.get("lesson_presentations", {}).get("items", {}).get(cid)
    if isinstance(pres_entry, dict):
        inputs = set(pres_entry.get("input_sha256s", []))
        matched = new_pres_fp in inputs or new_pres_fp == pres_entry.get("after_sha256")
        warnings.append({
            "lesson_id": cid,
            "section": "lesson_presentations",
            "still_matches": matched,
            "message": (
                f"{cid}: referenced by learning_material_review.json lesson_presentations.items "
                f"({'still matches' if matched else 'NO LONGER MATCHES — verify/retire presentation overlay'})"
            ),
        })

    target_fps = review.get("target_fingerprints", {}).get(cid)
    if isinstance(target_fps, list) and target_fps:
        listed = set(target_fps)
        if new_fp not in listed:
            had_old = bool(listed & set(old_fps))
            warnings.append({
                "lesson_id": cid,
                "section": "target_fingerprints",
                "still_matches": False,
                "had_old_fingerprint": had_old,
                "new_fingerprint": new_fp,
                "message": (
                    f"{cid}: learning_material_review.json target_fingerprints "
                    f"{'lists the old fingerprint but not' if had_old else 'does not list'} "
                    f"the new fingerprint {new_fp[:12]} (update target_fingerprints if added examples/references apply)"
                ),
            })
    return warnings


# ------------------------------------------------------------------ core rebind logic

def _append_unique_templates(current_templates, returning_templates):
    merged = deepcopy(current_templates)
    for kind, rows in (returning_templates or {}).items():
        target_rows = merged.setdefault(kind, [])
        seen = {_template_digest(raw) for raw in target_rows}
        for raw in rows:
            sha = _template_digest(raw)
            if sha not in seen:
                target_rows.append(deepcopy(raw))
                seen.add(sha)
    return merged


def _rebind_record(record, new_fp, new_rev):
    """Return ``(rebound_record, old_fp, old_rev, returned_from_history)``."""
    old_fp = record["item_fingerprint"]
    old_rev = record.get("item_revision")
    if old_fp == new_fp:
        return record, old_fp, old_rev, False

    archived = {key: deepcopy(value) for key, value in record.items() if key != "history"}
    history = deepcopy(record.get("history", {}))
    history[old_fp] = archived
    returning = history.pop(new_fp, None)

    templates = deepcopy(record.get("templates", {}))
    contexts = deepcopy(record.get("contexts", {}))
    if isinstance(returning, dict):
        templates = _append_unique_templates(templates, returning.get("templates"))
        for sha, ctx in (returning.get("contexts") or {}).items():
            contexts.setdefault(sha, deepcopy(ctx))

    rebound = {
        "item_fingerprint": new_fp,
        "item_revision": new_rev,
        "templates": templates,
    }
    if contexts or "contexts" in record:
        rebound["contexts"] = contexts
    rebound["history"] = history
    for key, value in record.items():
        if key not in rebound:
            rebound[key] = deepcopy(value)
    return rebound, old_fp, old_rev, returning is not None


def _copy_retirements(retirements, cid, old_fps, new_fp):
    """Keep every ``old_fp`` retirement entry and copy/merge it into ``new_fp``."""
    bindings = retirements.get(cid)
    if not isinstance(bindings, dict):
        return 0
    copied = 0
    for old_fp in old_fps:
        if old_fp == new_fp or old_fp not in bindings:
            continue
        old_kinds = bindings[old_fp]
        if not isinstance(old_kinds, dict):
            continue
        dest = bindings.setdefault(new_fp, {})
        for kind, hashes in old_kinds.items():
            before = set(dest.get(kind, []))
            merged = sorted(before | set(hashes))
            copied += len(merged) - len(before)
            dest[kind] = merged
    return copied


def _load_practice_namespaces(teaching):
    loaded = {}
    for name in PRACTICE_NAMESPACES:
        file_path = Path(teaching) / f"{name}.json"
        if not file_path.is_file():
            continue
        raw = file_path.read_bytes()
        doc, style = detect_style(raw)
        if doc.get("format") != content_pack.NAMESPACE_FORMAT or doc.get("name") != name:
            raise RebindError(f"{file_path}: not the {name} namespace")
        payload = content_pack.decode_value(doc["payload"])
        loaded[name] = {"path": file_path, "style": style, "payload": payload}
    if not loaded:
        raise RebindError(f"Neither varied_practice.json nor context_choice.json found in {teaching}")
    return loaded


def rebind_teaching(teaching, *, before=None, lesson_ids=None, review=None,
                    allow_unchanged_revision=False, apply=False, allow_repository=False,
                    repo_roots=None):
    """Plan (and optionally apply) practice rebinding for lessons whose fingerprint changed.

    Returns a structured report dict.
    """
    teaching = Path(teaching)
    if apply and not allow_repository:
        problem = repository_write_problem(teaching, roots=repo_roots)
        if problem:
            raise RebindError(f"Refusing to write inside repository ({problem}); pass --allow-repository to override")

    after_raw = load_catalogue_items(teaching)
    after_effective = {cid: apply_review_overlay(item, review) for cid, item in after_raw.items()}
    after_fps = {cid: material_review.item_fingerprint(item) for cid, item in after_effective.items()}

    before_effective = {}
    before_fps = {}
    if before is not None:
        before_raw = load_catalogue_items(before)
        before_effective = {cid: apply_review_overlay(item, review) for cid, item in before_raw.items()}
        before_fps = {cid: material_review.item_fingerprint(item) for cid, item in before_effective.items()}

    namespaces = _load_practice_namespaces(teaching)

    # Discover every lesson whose stored binding or --before snapshot differs from --teaching.
    drifted = set()
    for cid, new_fp in after_fps.items():
        if cid in before_fps and before_fps[cid] != new_fp:
            drifted.add(cid)
        for info in namespaces.values():
            record = info["payload"].get("items", {}).get(cid)
            if isinstance(record, dict) and record.get("item_fingerprint") != new_fp:
                drifted.add(cid)

    if lesson_ids:
        requested = list(dict.fromkeys(lesson_ids))
        missing = [cid for cid in requested if cid not in after_effective]
        if missing:
            raise RebindError(f"Lesson id(s) not found in {teaching}: {', '.join(missing)}")
        targets = requested
        other_drifted = sorted(drifted - set(requested))
    else:
        targets = sorted(drifted)
        other_drifted = []

    rebound_entries = []
    unchanged_targets = []
    revision_errors = []
    review_warnings = []
    modified_namespaces = set()

    for cid in targets:
        eff_item = after_effective[cid]
        raw_item = after_raw[cid]
        new_fp = after_fps[cid]
        new_rev = eff_item.get("revision")

        old_fps = []
        old_revs = {}
        if cid in before_fps and before_fps[cid] != new_fp:
            old_fps.append(before_fps[cid])
            old_revs["before"] = before_effective[cid].get("revision")

        ns_records = {}
        for name, info in namespaces.items():
            record = info["payload"].get("items", {}).get(cid)
            if isinstance(record, dict):
                ns_records[name] = record
                rec_fp = record.get("item_fingerprint")
                if rec_fp and rec_fp != new_fp:
                    if rec_fp not in old_fps:
                        old_fps.append(rec_fp)
                    old_revs[name] = record.get("item_revision")

        if not old_fps:
            unchanged_targets.append(cid)
            continue

        # Rule c check: when item_fingerprint changes, item["revision"] must also change.
        same_rev_sources = [src for src, rev in old_revs.items() if rev == new_rev]
        if same_rev_sources:
            revision_errors.append({
                "lesson_id": cid,
                "revision": new_rev,
                "sources": same_rev_sources,
                "message": (
                    f"{cid}: item_fingerprint changed ({old_fps[0][:12]} -> {new_fp[:12]}) "
                    f"but item['revision'] stayed {new_rev!r} (Rule c: bump revision before rebinding)"
                ),
            })

        review_warnings.extend(inspect_review_references(cid, raw_item, eff_item, old_fps, review))

        updated_in = []
        archived_count = 0
        returned_from_history = []
        for name, record in ns_records.items():
            if record.get("item_fingerprint") == new_fp:
                continue
            new_record, old_fp, _old_rev, returned = _rebind_record(record, new_fp, new_rev)
            namespaces[name]["payload"]["items"][cid] = new_record
            updated_in.append(name)
            archived_count += 1
            if returned:
                returned_from_history.append(name)
            modified_namespaces.add(name)

        copied_retirements = 0
        if "varied_practice" in namespaces:
            retirements = namespaces["varied_practice"]["payload"].get("template_retirements")
            if isinstance(retirements, dict):
                copied_retirements = _copy_retirements(retirements, cid, old_fps, new_fp)
                if copied_retirements:
                    modified_namespaces.add("varied_practice")

        rebound_entries.append({
            "lesson_id": cid,
            "old_fingerprints": old_fps,
            "new_fingerprint": new_fp,
            "old_revisions": old_revs,
            "new_revision": new_rev,
            "namespaces_updated": updated_in,
            "archived_bindings_added": archived_count,
            "returned_from_history": returned_from_history,
            "retirements_copied": copied_retirements,
        })

    # Keep coverage.archived_bindings accurate in varied_practice if present.
    if "varied_practice" in modified_namespaces:
        vp = namespaces["varied_practice"]["payload"]
        coverage = vp.get("coverage")
        if isinstance(coverage, dict) and "archived_bindings" in coverage:
            coverage["archived_bindings"] = sum(
                len(record.get("history", {})) for record in vp.get("items", {}).values()
                if isinstance(record, dict)
            )

    if apply and revision_errors and not allow_unchanged_revision:
        raise RebindError(
            "Refusing --apply because revision did not change for:\n  - "
            + "\n  - ".join(err["message"] for err in revision_errors)
            + "\nBump item['revision'] first, or pass --allow-unchanged-revision."
        )

    written_files = []
    if apply:
        for name in sorted(modified_namespaces):
            info = namespaces[name]
            doc = content_pack.namespace_document(name, info["payload"])
            encoded = _render(doc, info["style"])
            target_path = info["path"]
            temp = target_path.with_name(f".{target_path.name}.{os.getpid()}.tmp")
            temp.write_bytes(encoded)
            temp.replace(target_path)
            written_files.append(str(target_path))

    return {
        "teaching": str(teaching),
        "before": str(before) if before is not None else None,
        "applied": bool(apply),
        "rebound": rebound_entries,
        "unchanged_targets": unchanged_targets,
        "other_drifted_lessons": other_drifted,
        "revision_errors": revision_errors,
        "review_warnings": review_warnings,
        "written_files": written_files,
        "counts": {
            "rebound_lessons": len(rebound_entries),
            "namespaces_modified": len(modified_namespaces),
            "retirements_copied": sum(e["retirements_copied"] for e in rebound_entries),
            "revision_errors": len(revision_errors),
            "review_warnings": len(review_warnings),
            "other_drifted_lessons": len(other_drifted),
        },
    }


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--teaching", type=Path, required=True,
                        help="Flat teaching directory holding edited catalogue JSONs, varied_practice.json and/or context_choice.json")
    parser.add_argument("--before", type=Path, default=None,
                        help="Optional pre-edit catalogue source (flat teaching dir, split content_sources dir, or teaching_content.sqlite3)")
    parser.add_argument("--lesson-id", dest="lesson_ids", action="append", default=None, metavar="CID",
                        help="Restrict rebinding to specific lesson id(s) (repeatable; default: all drifted lessons)")
    parser.add_argument("--review", type=Path, default=None,
                        help="learning_material_review.json to check and apply for fingerprint parity (default: bundled resources file if present)")
    parser.add_argument("--no-review", action="store_true",
                        help="Skip loading learning_material_review.json")
    parser.add_argument("--allow-unchanged-revision", action="store_true",
                        help="Allow --apply even if a lesson's fingerprint changed without bumping item['revision']")
    parser.add_argument("--allow-repository", action="store_true",
                        help="Allow --apply inside a git working tree")
    parser.add_argument("--apply", action="store_true",
                        help="Write updated varied_practice.json / context_choice.json (default: dry-run)")
    parser.add_argument("--json", dest="json_out", type=Path, default=None, metavar="FILE",
                        help="Write the full structured JSON report to FILE")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    review_path = None if args.no_review else (args.review if args.review is not None else (DEFAULT_REVIEW if DEFAULT_REVIEW.is_file() else None))
    try:
        review = load_review_data(review_path)
        report = rebind_teaching(
            args.teaching,
            before=args.before,
            lesson_ids=args.lesson_ids,
            review=review,
            allow_unchanged_revision=args.allow_unchanged_revision,
            apply=args.apply,
            allow_repository=args.allow_repository,
        )
    except RebindError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    counts = report["counts"]
    mode = "APPLIED" if report["applied"] else "DRY-RUN"
    print(
        f"[{mode}] rebound={counts['rebound_lessons']} namespaces={counts['namespaces_modified']} "
        f"retirements_copied={counts['retirements_copied']} "
        f"revision_errors={counts['revision_errors']} review_warnings={counts['review_warnings']}"
    )
    for entry in report["rebound"]:
        old_s = ",".join(fp[:12] for fp in entry["old_fingerprints"])
        ns_s = ",".join(entry["namespaces_updated"]) or "(no practice record)"
        print(
            f"  {entry['lesson_id']}: {old_s} -> {entry['new_fingerprint'][:12]} "
            f"(rev {entry['new_revision']!r}, ns={ns_s}, ret_copied={entry['retirements_copied']})"
        )
    for err in report["revision_errors"]:
        print(f"  REVISION-ERROR: {err['message']}")
    for warn in report["review_warnings"]:
        print(f"  REVIEW-WARNING: {warn['message']}")
    if report["other_drifted_lessons"]:
        print(f"  NOTE: {len(report['other_drifted_lessons'])} other drifted lesson(s) not in --lesson-id: "
              + ", ".join(report["other_drifted_lessons"][:10]))
    if not args.apply and counts["revision_errors"] and not args.allow_unchanged_revision:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

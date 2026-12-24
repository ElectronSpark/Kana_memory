"""Exact, versioned corrections to bundled teaching material.

Corrections are presentation overlays, never learner-state migrations. Stored
content, answers, review events and due dates remain intact. A changed/imported
record is repaired only when its complete teaching fingerprint matches a
reviewed old record. Example and reference replacements get new identities.
"""
from collections.abc import Mapping
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
from pathlib import Path

ITEM_FIELDS = ("id", "revision", "family", "domain", "title", "reading", "meaning",
               "instruction", "question_templates", "source_urls")
PRESENTATION_FIELDS = (*ITEM_FIELDS, "source_ids", "register")
PRESENTATION_REPLACEMENTS = frozenset({"title", "reading", "meaning", "instruction", "question_templates",
                                      "source_ids", "source_urls", "register", "question_template_revision"})
QUESTION_VIEW_FIELDS = ("answer", "accepted_answers", "choices", "options", "feedback", "guide", "task",
                        "retired_ambiguous_answers", "material_review", "assessment_blocked_reason")


def without_order_translations(value):
    """Ignore only the optional display extension when comparing teaching.

    Ordinary text, translations, dependencies and evidence remain untouched.
    For legacy JSON without this field, serialization is byte-for-byte the
    original fingerprint input. This is a detached view, never a saved rewrite.
    A read-only mapping (question templates a library reads on demand) is
    taken as the plain mapping it stands for.
    """
    if isinstance(value, Mapping):
        return {key: without_order_translations(part) for key, part in value.items()
                if key != "order_translation"}
    if isinstance(value, list):
        return [without_order_translations(part) for part in value]
    if isinstance(value, tuple):
        return tuple(without_order_translations(part) for part in value)
    return value


def fingerprint(value):
    return hashlib.sha256(_fingerprint_text(value).encode()).hexdigest()


def _plain_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _mapping_as_dict(value):
    # A read-only mapping (question templates read on demand) is written as the dict it stands for, as the
    # view takes it; anything else JSON cannot write fails as it does for the view.
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _fingerprint_text(value):
    """The text fingerprint() hashes: the JSON of without_order_translations(value).

    That view differs from the value only by the order_translation keys it leaves out, the read-only
    mappings it turns into dicts and the tuples it rebuilds (which JSON writes as lists either way). So when
    the value itself serializes (a read-only mapping written as its dict) and its text has no
    "order_translation" anywhere (no such key at any depth), its own JSON is that text, without building
    the view; anything else takes the view. Under the test
    suite's guard (shared_tables.GUARD) both are made and compared, so every value the tests fingerprint
    proves it.
    """
    if not FINGERPRINT_SHORTCUT:
        return _plain_text(without_order_translations(value))
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
                          default=_mapping_as_dict)
    except (TypeError, ValueError):
        text = None
    if text is None or "order_translation" in text:
        return _plain_text(without_order_translations(value))
    from . import shared_tables
    if shared_tables.GUARD and text != _plain_text(without_order_translations(value)):
        raise AssertionError("fingerprint shortcut differs from the view's text")
    return text


# fingerprint without building without_order_translations' view when the value needs none; False builds it
# always (the reference the equivalence test compares with).
FINGERPRINT_SHORTCUT = True


def item_fingerprint(item):
    return fingerprint({key: item.get(key) for key in ITEM_FIELDS})


def presentation_fingerprint(item):
    """Exact teaching and provenance, excluding transient learner state."""
    return fingerprint({key: item.get(key) for key in PRESENTATION_FIELDS})


def question_explanation_fingerprint(question):
    """Exact old public task/solution/explanation, independent of option order."""
    fields = ("target_id", "revision", "kind", "family", "domain", "prompt", "task", "answer",
              "input_mode", "feedback")
    value = {key: question.get(key) for key in fields}
    if 'multi_cloze' in question:
        value['multi_cloze'] = question['multi_cloze']
    for key in ("choices", "options", "accepted_answers"):
        values = question.get(key, [])
        if not isinstance(values, list) or any(not isinstance(part, str) for part in values):
            return None
        value[key] = sorted(values)  # Retain multiplicity; only UI ordering is irrelevant.
    return fingerprint(value)


REVIEW_FILE = "learning_material_review.json"


def review_data():
    """The review of the active core library when its pack carries one, else the bundled review (design 08
    section 4.1, content_pack.side_file_path)."""
    from .content_pack import side_file_path
    return _review_data(str(side_file_path(REVIEW_FILE)))


_FULL_REVIEW = review_data
COURSE_INDEX = "course_review.idx"


def _course_review():
    """Only the example catalogue consumes the two lists of added records."""
    if review_data is not _FULL_REVIEW:
        return review_data()
    from .content_pack import side_file_path
    return _review_data(str(side_file_path(REVIEW_FILE)), course=True)


def course_index(raw):
    document = json.loads(raw)
    for field in ("added_examples", "added_references"):
        document.pop(field, None)
    payload = json.dumps(document, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(hashlib.sha256(raw).digest() + payload).digest() + payload


def _read_course_index(path):
    try:
        index = path.with_name(COURSE_INDEX)
        if index.stat().st_size > 4 * 1024 * 1024:
            return None
        data = index.read_bytes()
        with path.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").digest()
        if hashlib.sha256(digest + data[32:]).digest() == data[:32]:
            return json.loads(data[32:])
    except (OSError, ValueError, RecursionError):
        return None


@lru_cache(maxsize=2)
def _review_data(path, course=False):
    # Keyed by the path: an installed library's folder names its version and content hash.
    if course:
        data = _read_course_index(Path(path))
        if data is None:
            return _review_data(path)
    else:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("format") != "kanamemory-material-review" or data.get("version") != 1:
        raise ValueError("Unsupported bundled material review")
    return data


_INDEX = {}
_INDEX_FIELDS = (("content_id", "kind"), ("target_id", "kind"))


def _hashable(value):
    try:
        hash(value)
    except TypeError:
        return False
    return True


def _build_index(data):
    """Lookup tables equal to the scans they replace; built once per data object.

    questions: an entry can only match a question whose content_id/target_id and
    kind equal its match values, so it is bucketed by those exact values; any
    entry without them (or with unhashable values) is checked for every
    question. Candidates keep their list order, and each is still checked with
    the full match rule.
    """
    buckets, always = {}, []
    for position, entry in enumerate(data.get("questions", [])):
        match = entry.get("match", {}) if isinstance(entry, dict) else {}
        for fields in _INDEX_FIELDS:
            if isinstance(match, dict) and all(field in match and _hashable(match[field]) for field in fields):
                buckets.setdefault((fields,) + tuple(match[field] for field in fields), []).append(position)
                break
        else:
            always.append(position)
    fingerprints = {}
    for cid, values in data.get("target_fingerprints", {}).items():
        fingerprints[cid] = frozenset(values) if all(_hashable(value) for value in values) else tuple(values)
    payload_changes = {entry["before_payload_sha256"]: entry
                       for entry in data.get("references", {}).values()
                       if entry.get("before_payload_sha256")}
    return {"buckets": buckets, "always": tuple(always), "target_fingerprints": fingerprints,
            "payload_changes": payload_changes}


def review_index(data=None):
    """The precomputed index of review_data() (or of the given data object).

    Review data is immutable once loaded; a replaced object gets a new index.
    """
    data = _course_review() if data is None else data
    entry = _INDEX.get("entry")
    if entry is None or entry[0] is not data:
        entry = (data, _build_index(data))
        _INDEX["entry"] = entry
    return entry[1]


def _question_entries(data, question):
    index = review_index(data)
    positions = set(index["always"])
    for fields in _INDEX_FIELDS:
        key = (fields,) + tuple(question.get(field) for field in fields)
        if _hashable(key):
            positions.update(index["buckets"].get(key, ()))
    entries = data.get("questions", [])
    return [entries[position] for position in sorted(positions)]


def is_reviewed_target(content_id, fingerprint):
    """Whether an item fingerprint is a reviewed target of review_data()."""
    return fingerprint in review_index()["target_fingerprints"].get(content_id, ())


def has_item_review(content_id):
    """Whether review_data() names this item: reviewed_item / example_source_item may change it.

    For every other item both return a plain deepcopy, so a caller that only
    reads can skip the copy (and the fingerprint) without changing a result.
    """
    data = _course_review()
    return (content_id in data.get("items", {})
            or content_id in data.get("lesson_presentations", {}).get("items", {}))


def has_reviewed_targets(content_id):
    """Whether any fingerprint of this item can be a reviewed target (is_reviewed_target)."""
    return content_id in review_index()["target_fingerprints"]


def reviewed_item(item, *, owned=False):
    """The lesson with its reviewed corrections. owned=True: the caller hands over a value nobody else holds (a
    lesson just decoded from its record), which is updated in place instead of copied first."""
    result = item if owned else deepcopy(item)
    entry = _course_review().get("items", {}).get(item.get("id"))
    # A later exact correction can also recognize a previously shipped
    # reviewed snapshot. Identity alone never authorizes a replacement.
    if entry and item_fingerprint(item) in entry.get("input_sha256s", [entry["before_sha256"]]):
        result.update(deepcopy(entry["replacement_fields"]))
        result["material_review"] = _course_review()["revision"]
    # A distinct extension changes introductions and *future* templates only.
    # Existing question snapshots never pass through this function, and the
    # enrolled revision/units/queues/due times are not written or replaced.
    presentation = _course_review().get("lesson_presentations", {}).get("items", {}).get(item.get("id"))
    if (presentation and not result.get("ai_generated")
            and presentation_fingerprint(result) in presentation.get("input_sha256s", [])):
        fields = presentation.get("replacement_fields", {})
        if not isinstance(fields, dict) or not set(fields) <= PRESENTATION_REPLACEMENTS:
            raise ValueError("Invalid exact lesson presentation replacement")
        candidate = {**result, **deepcopy(fields)}
        if presentation_fingerprint(candidate) != presentation.get("after_sha256"):
            raise ValueError("Lesson presentation replacement fingerprint mismatch")
        result = candidate
    return result


def example_source_item(item):
    """Use the pinned authored examples, then apply their reviewed replacements."""
    result = deepcopy(item)
    entry = _course_review().get("items", {}).get(item.get("id"))
    if entry and item_fingerprint(item) == entry["after_sha256"]:
        result.update(deepcopy(entry["original_fields"]))
    return result


def example_source_view(item):
    """example_source_item for a caller that only reads: equal to it, but sharing the item's and the
    review's values instead of copying them (read-only: change a copy of it)."""
    entry = _course_review().get("items", {}).get(item.get("id"))
    if entry and item_fingerprint(item) == entry["after_sha256"]:
        return {**item, **entry["original_fields"]}
    return item


def _card_plan(plan):
    # Supplementary notes have their own binding. They must neither invalidate an
    # exact main-card review nor enter the general view or its feedback.
    return {k: v for k, v in plan.items() if k != "notes_errata"} if "notes_errata" in plan else plan


def reviewed_plan(item_id, plan):
    plan = _card_plan(plan)
    entry = _course_review().get("plans", {}).get(item_id)
    if entry and fingerprint(plan) == entry["before_sha256"]:
        plan = _card_plan(entry["replacement"])
    return deepcopy(plan)


def reviewed_question(question):
    """Correct only ungraded questions with a matching public template.

    Frozen results/history keep the original evidence. Choice order and drafts
    are retained: replacements occupy the same slot, and the answer is never
    inferred from what the learner selected.
    """
    result = deepcopy(question)
    # Only an exact local correction or a frozen previously reviewed result
    # may exempt an attempt. Imported/model-authored flags cannot opt out of
    # assessment on their own.
    result.pop("assessment_blocked_reason", None)
    frozen = (question.get("result") or {}).get("material_view")
    if isinstance(frozen, dict):
        result.update({k: deepcopy(v) for k, v in frozen.items() if k in QUESTION_VIEW_FIELDS})
        return result
    if question.get("status") == "completed" or question.get("result") is not None:
        return result
    if question.get('personal_rubric', {}).get('method') == 'reviewed-exact-rubric-v1':
        # The app-owned assessment gate independently reconstructs this exact
        # receipt-backed rubric. A package overlay must not silently replace it;
        # an imported marker without the receipt remains blocked by that gate.
        return result
    if question.get("domain") == "pronunciation":
        explanations = _course_review().get("question_explanations", {})
        change = explanations.get("items", {}).get(question_explanation_fingerprint(question))
        if change:
            # This extension cannot alter an answer or the learner's input.
            # Future material uses new templates; only this exact old wording
            # gets the plain-language explanation while it remains pending.
            if not isinstance(change.get("feedback"), str) or not change["feedback"].strip():
                raise ValueError("Invalid exact question explanation")
            result["feedback"] = change["feedback"]
            result["material_review"] = explanations["revision"]
    for entry in _question_entries(_course_review(), question):
        def matches_field(key, value):
            actual = question.get(key)
            if actual == value:
                return True
            # A new question can already contain this exact reviewed task.
            # Permit only the declared before/after instruction pair; every
            # identity, stimulus, answer and other matching field stays exact.
            if key != "task":
                return False
            changes = list(entry.get("replacements", {}).get("task", []))
            exact = entry.get("exact_values", {}).get("task")
            if isinstance(exact, dict):
                changes.append(exact)
            return any(change.get("before") == value and change.get("after") == actual
                       for change in changes)
        if any(not matches_field(key, value) for key, value in entry["match"].items()):
            continue
        for key, changes in entry.get("replacements", {}).items():
            old = result.get(key)
            if isinstance(old, str):
                for change in changes:
                    if old == change["before"]:
                        old = change["after"]
                result[key] = old
            elif isinstance(old, list):
                result[key] = [next((c["after"] for c in changes if value == c["before"]), value)
                               for value in old]
        for key, change in entry.get("exact_values", {}).items():
            if result.get(key) == change["before"]:
                result[key] = deepcopy(change["after"])
        if entry.get("retired_ambiguous_answers"):
            result["retired_ambiguous_answers"] = deepcopy(entry["retired_ambiguous_answers"])
        result["material_review"] = _course_review()["revision"]
    return result


def reviewed_pack(pack, *, include_additions=False, known_targets=None, copies=True):
    """Replace only exact known old records; unrelated imported data survives.

    copies=False: the same pack, read-only, whose records are the source pack's and the review data's own
    values instead of copies (a caller that only reads it; shared_tables guards it under the test suite).
    """
    data = review_data() if include_additions else _course_review()
    own = deepcopy if copies else (lambda value: value)
    # Both record lists are rebuilt below. Copy only their sibling metadata
    # here; copying the full pack first discards a second copy of every record.
    # Metadata and every published record still own their mutable children.
    result = deepcopy({key: value for key, value in pack.items()
                       if key not in {"examples", "references"}})
    examples, references = {}, {}
    source_examples = {row["id"]: row for row in pack["examples"]}
    index = review_index(data)
    payload_changes = index["payload_changes"]
    hashes = {change.get("example_before_sha256") for change in payload_changes.values()}
    unanchored = any(not value for value in hashes)
    hashes_by_example = {}

    def example_hash(example_id):
        if example_id not in hashes_by_example:
            example = source_examples.get(example_id)
            hashes_by_example[example_id] = fingerprint(example) if example is not None else None
        return hashes_by_example[example_id]

    for source in pack["examples"]:
        change = data.get("examples", {}).get(source["id"])
        row = (change["replacement"] if change and fingerprint(source) in change.get("input_sha256s", [change["before_sha256"]])
               else source)
        if row is not None:
            examples[row["id"]] = own(row)
    for source in pack["references"]:
        change = data.get("references", {}).get(source["id"])
        exact_match = change and fingerprint(source) in change.get("input_sha256s", [change["before_sha256"]])
        if not exact_match:
            # Importers can reassign IDs. Retiring an exact old annotation must
            # not depend on its ID. If every replacement pins its original
            # example, hash each example once to rule out unrelated references.
            if payload_changes and (unanchored or example_hash(source.get("example_id")) in hashes):
                change = payload_changes.get(fingerprint({k: v for k, v in source.items() if k != "id"}))
            else:
                change = None
            exact_match = change is not None
        # Do not migrate a reference away from user-edited source material.
        if change and change.get("example_before_sha256") and example_hash(source["example_id"]) != change["example_before_sha256"]:
            change = None
        row = change["replacement"] if change and exact_match else source
        if row is not None:
            references[row["id"]] = own(row)
    if include_additions:
        targets = set(known_targets) if known_targets is not None else None
        if isinstance(known_targets, dict):
            # An id the index does not name matches no fingerprint: its item is not fingerprinted at all.
            targets = {cid for cid, item in known_targets.items() if isinstance(item, dict)
                       and cid in index["target_fingerprints"]
                       and item_fingerprint(item) in index["target_fingerprints"][cid]}
        for row in data.get("added_references", []):
            if (targets is None or row["target_id"] in targets) and row["id"] not in references:
                references[row["id"]] = own(row)
        used = {row["example_id"] for row in references.values()}
        for row in data.get("added_examples", []):
            if row["id"] in used and row["id"] not in examples:
                examples[row["id"]] = own(row)
    # Imported snapshots may retain an old, modified reference to old text.
    # Keep that immutable text too instead of inventing a replacement anchor.
    used = {row["example_id"] for row in references.values()}
    for source in pack["examples"]:
        if source["id"] in used and source["id"] not in examples:
            examples[source["id"]] = own(source)
    result["examples"] = sorted(examples.values(), key=lambda row: row["id"])
    result["references"] = sorted(references.values(), key=lambda row: row["id"])
    if not copies:
        from .shared_tables import share
        return share(result)
    return result

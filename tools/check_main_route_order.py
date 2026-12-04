"""Check the given beginning of the main route (study_path_catalog MAIN_ROUTE_ORDER).

The order is a list of units ({"title", "sections": [{"title", "entries"}]}) or
a flat list of content ids. Reports every unknown, repeated or malformed entry,
every lesson an extension library provides (the order is core content), every
lesson listed before one of its prerequisites and every unlisted lesson the
route will place in the beginning to satisfy such a prerequisite chain (each
once) and, for units, every empty or untitled unit or section, every section
over its family's size and every section of several families
(main_route_order.order_problems), against the installed learning catalogue.

A flat list is cut as the app cuts it: consecutive words form sections of up to
8; every grammar lesson opens a unit of its own, so grammar points are never
merged; the rule "up to 4 consecutive lessons of one topic" applies to the
other non-word lessons (reading rules).

The question floor: for every lesson of the beginning, every ability and every
choice key (the abilities over the kinds switched on by default), the gated
questions at its place in the route built with the order are compared with
those at its place in the route built without it (or with --baseline-order
FILE, against that previous MAIN_ROUTE_ORDER). Fewer than min(baseline count,
floor) is an error (floor: MixParams.floor, choice_floor for a choice key);
for a lesson not present in --baseline-order (a new lesson), the absolute
floor applies (every expected ability needs at least floor gated questions,
even if its count without the order was 0). With --min-first-contact N, every
lesson of the beginning must also reach N total gated questions across
abilities (absolute for new lessons or without a baseline; min(baseline total,
N) for lessons already in --baseline-order). The report names the requirements
that block the most questions (the lessons to bring forward).
--readiness-report FILE writes every row as a TSV.

Runs: the longest run of word lessons and of other lessons in the beginning (in
lessons and sections); a warning when the word run exceeds 2 x
MixParams.word_target or the other run 4 x MixParams.nonword_target (the mix
never breaks up the given beginning). --word-run-limit N overrides the
beginning's word-run cap and fails directly when a run exceeds N consecutive
word lessons (e.g. 12 for Month 1). --strict makes warnings fail, and it also
computes the route_mix plan of the route built with the order (mix_route: the
readiness of the installed templates and question dependencies, as the app and
tests/test_route_mix_core_content.py compute it) and fails when a mixable stage
of the mixed route has a run of --mixed-word-run-limit (default WORD_RUN_LIMIT
= 100) or more consecutive word lessons, naming its length and its first and
last lesson (mixed_word_runs, the measure that test asserts). For an order
that is not installed this is exact as long as the templates and
question_dependencies it is installed with are the installed ones: the order
changes only the tree; content landing with it changes the readiness too, so
check it on the tree that holds that content.

The order is read from, in this priority: --order FILE (a .tsv: its ``id``
column as a flat list; a .json: either form, or a study_path_catalog namespace
document), --namespace FILE (an authored study_path_catalog namespace document,
e.g. data/content_packs/full/teaching/study_path_catalog.json), else the
installed study_path_catalog namespace. Exit status 1 when there is an error,
0 otherwise (notes, such as a lesson of the sounds stage keeping its place,
do not fail).
"""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable
import csv
from dataclasses import dataclass
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app/src"))

_BLOCKERS = 3  # requirement ids named per short row


def read_order(order_file=None, namespace_file=None):
    """The MAIN_ROUTE_ORDER value to check (None when there is none)."""
    from kanamemory.main_route_order import ORDER_KEY
    if order_file is not None:
        path = Path(order_file)
        if path.suffix.lower() == ".tsv":
            with path.open(encoding="utf-8", newline="") as handle:
                return [row.get("id", "") for row in csv.DictReader(handle, delimiter="\t")]
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("payload"), dict):
            from kanamemory.content_pack import decode_value
            return decode_value(data["payload"]).get(ORDER_KEY)
        return data
    if namespace_file is not None:
        from kanamemory.content_pack import decode_value
        document = json.loads(Path(namespace_file).read_text(encoding="utf-8"))
        return decode_value(document.get("payload", {})).get(ORDER_KEY)
    from kanamemory.content_pack import load_namespace
    return load_namespace("study_path_catalog", {}).get(ORDER_KEY)


def default_params():
    """The mix parameters of a learner with the default switches (as the app builds its mix)."""
    from kanamemory import learning_questions as questions
    from kanamemory.route_mix.params import MixParams, switched_kinds
    return MixParams(kinds=switched_kinds(questions.stored_enabled_kinds({})))


def given_routes(value, items, kana=(), baseline_order=None):
    """(route built with the order, route built with baseline_order or without an order)."""
    from kanamemory.study_path_catalog import build_study_path
    baseline = [] if baseline_order is None else baseline_order
    return (build_study_path(kana, items, main_route_order=value),
            build_study_path(kana, items, main_route_order=baseline))


def _flat(tree):
    return [section for stage in tree["stages"] for unit in stage["units"] for section in unit["sections"]]


def given_sections(tree):
    from kanamemory.route_mix.params import GIVEN_ORDER
    return [section for section in _flat(tree) if section.get(GIVEN_ORDER)]


def route_positions(tree) -> dict:
    """entry id -> its place in the route (every entry of every stage, in route order)."""
    return {entry["id"]: index for index, entry in enumerate(e for s in _flat(tree) for e in s["entries"])}


def flatten_route_rows(tree) -> list[dict]:
    """Flatten a built study-path tree into the route.json list accepted by derive_question_dependencies
    (--route) and merge_question_batch (--route)."""
    rows = []
    unit_index = section_index = 0
    for stage_index, stage in enumerate(tree["stages"]):
        for unit in stage["units"]:
            unit_index += 1
            for section in unit["sections"]:
                section_index += 1
                for entry in section["entries"]:
                    rows.append({
                        "position": len(rows),
                        "entry_id": entry["id"],
                        "kind": entry["kind"],
                        "content_id": entry.get("content_id"),
                        "family": entry.get("family"),
                        "domain": entry.get("domain"),
                        "title": entry.get("title"),
                        "script": entry.get("script"),
                        "practice_retired": entry.get("practice_retired", False),
                        "stage_index": stage_index,
                        "stage_id": stage["id"],
                        "stage_title": stage["title"],
                        "stage_optional": bool(stage.get("optional")),
                        "unit_index": unit_index,
                        "unit_id": unit["id"],
                        "unit_title": unit["title"],
                        "section_index": section_index,
                        "section_id": section["id"],
                        "section_title": section["title"],
                        "section_optional": bool(section.get("optional")),
                        "depends_on": list(entry.get("depends_on", [])),
                    })
    return rows


def export_route(value, dest, *, items=None, kana=None) -> int:
    """Build the study path for ``value`` and write its flattened route rows to ``dest``."""
    from kanamemory.content import ContentRepository
    from kanamemory.content_pack import lexicon_path
    from kanamemory.learning_content import learning_items
    from kanamemory.study_path_catalog import build_study_path
    if items is None:
        items = learning_items()
    if kana is None:
        with ContentRepository(lexicon_path()) as repo:
            kana = repo.kana_list()
    tree = build_study_path(kana, items, main_route_order=value)
    rows = flatten_route_rows(tree)
    path = Path(dest)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return len(rows)


def key_floor(key, params) -> int:
    """The floor of one readiness key: MixParams.choice_floor for a choice key, else MixParams.floor."""
    from kanamemory.route_mix.readiness import is_choice_key
    return params.choice_floor if is_choice_key(key) else params.floor


def required_count(key, without, params) -> int:
    """The question floor of a lesson of the beginning: min(gated questions without the order, floor)."""
    return min(without, key_floor(key, params))


def counts_before(readiness, cid, positions, at) -> dict:
    """key -> gated questions of ``cid`` at route place ``at`` (requirements placed before ``at`` are learned)."""
    return readiness.counts(cid, lambda r: positions.get(r, at) < at)


def blocking_requirements(templates, known, limit=None) -> tuple:
    """((requirement id, questions it blocks), ...) over the unmet ``templates`` ((fingerprint,
    requirements), ...) of one key, most first (ties by id); ``known``: requirement id -> learned;
    ``limit``: at most that many (None: all)."""
    met = {sha for sha, requires in templates if all(known(r) for r in requires)}
    blocked = Counter(r for r, _ in {(r, sha) for sha, requires in templates if sha not in met
                                     for r in requires if not known(r)})
    ranked = tuple(sorted(blocked.items(), key=lambda pair: (-pair[1], pair[0])))
    return ranked if limit is None else ranked[:limit]


@dataclass(frozen=True)
class FloorRow:
    """One (lesson, key) of the beginning: gated questions without/in baseline and with the order, the
    requirement (min(baseline, floor), or absolute floor for a new lesson absent from baseline_ids) and
    the unmet requirement ids that block the most questions at the lesson's place with the order
    ((id, questions blocked), most first)."""
    lesson: str
    key: str
    without: int
    with_order: int
    required: int
    blockers: tuple
    new_lesson: bool = False

    @property
    def short(self) -> bool:
        return self.with_order < self.required


@dataclass(frozen=True)
class FirstContactRow:
    """Total first-contact gated questions across non-choice abilities for one lesson of the beginning."""
    lesson: str
    baseline: int
    with_order: int
    required: int
    blockers: tuple
    new_lesson: bool = False

    @property
    def short(self) -> bool:
        return self.with_order < self.required


@dataclass(frozen=True)
class EmptyAbilityRow:
    """A listed ability of a beginning lesson that currently has 0 selectable templates."""
    lesson: str
    ability: str
    total_templates: int
    reasons: tuple = ()


def empty_ability_rows(with_tree, items_by_id) -> list[EmptyAbilityRow]:
    """Listed abilities of beginning lessons that have 0 selectable templates under the App's rules.

    Catches lessons where retiring or removing templates left an entire listed ability with no
    selectable questions (which Readiness omits because there are 0 templates to index).
    """
    from kanamemory import learning_questions as lq
    from kanamemory.answer_input import available
    rows = []
    for section in given_sections(with_tree):
        for entry in section["entries"]:
            cid = entry["id"]
            item = items_by_id.get(cid)
            if not item or item.get("domain") == "pronunciation":
                continue
            abilities = item.get("abilities")
            if not isinstance(abilities, list) or not abilities:
                continue
            try:
                templates = lq.practice_templates(item) or {}
            except (ValueError, KeyError, TypeError):
                continue
            offered = set(lq.question_kinds(item, templates=templates))
            retired = lq.retired_practice_variants(item, templates)
            seen = set()
            for ability in abilities:
                if not isinstance(ability, str) or ability in seen:
                    continue
                seen.add(ability)
                total = 0
                selectable = 0
                reasons = Counter()
                for kind, kind_rows in templates.items():
                    if lq.KIND_ABILITIES.get(kind) != ability or not isinstance(kind_rows, list):
                        continue
                    total += len(kind_rows)
                    if kind not in offered:
                        reasons["kind_not_offered"] += len(kind_rows)
                        continue
                    for variant, raw in enumerate(kind_rows):
                        if (kind, variant) in retired:
                            reasons["retired"] += 1
                            continue
                        if not available(
                            dict(raw, kind=kind, family=item.get("family"), domain=item.get("domain")),
                            system_japanese=False,
                        ):
                            reasons["needs_ime"] += 1
                            continue
                        selectable += 1
                if selectable == 0:
                    rows.append(EmptyAbilityRow(cid, ability, total, tuple(sorted(reasons.items()))))
    return rows


def _expected_new_abilities(item, readiness) -> tuple:
    """Non-sound abilities expected for a new lesson so 0-template / all-OOV abilities are still checked."""
    if not item or item.get("domain") == "pronunciation":
        return ()
    abilities = item.get("abilities")
    if not isinstance(abilities, list) or not abilities:
        return ()
    cid = item.get("id")
    existing = set(readiness.abilities(cid)) if cid in readiness else set()
    if item.get("family") == "word":
        # Words' listening ability is normally covered by generated vocab_audio_word (excluded from Readiness).
        return tuple(ab for ab in abilities if isinstance(ab, str) and (ab != "listening" or ab in existing))
    return tuple(ab for ab in abilities if isinstance(ab, str))


def floor_rows(with_tree, without_tree, readiness, params, *, baseline_ids=None, items_by_id=None) -> list:
    """FloorRow of every lesson of the given beginning (route order) and every key the readiness
    table has for it (abilities and choice keys). When ``baseline_ids`` is given, lessons absent from
    it are treated as new lessons and held to the absolute ``key_floor`` (including expected abilities
    whose templates are all OOV / missing from readiness)."""
    new, old = route_positions(with_tree), route_positions(without_tree)
    rows = []
    for section in given_sections(with_tree):
        for entry in section["entries"]:
            cid = entry["id"]
            is_new = baseline_ids is not None and cid not in baseline_ids
            expected = (_expected_new_abilities(items_by_id.get(cid), readiness)
                        if is_new and items_by_id else ())
            if cid not in readiness and not expected:
                continue
            here, there = new[cid], old.get(cid, new[cid])
            known = lambda r, at=here: new.get(r, at) < at  # noqa: E731
            now = counts_before(readiness, cid, new, here) if cid in readiness else {}
            then = counts_before(readiness, cid, old, there) if cid in readiness else {}
            keys = set(now) | set(then) | set(expected)
            for key in sorted(keys):
                req = key_floor(key, params) if is_new else required_count(key, then.get(key, 0), params)
                templates = readiness.abilities(cid).get(key, ()) if cid in readiness else ()
                top = blocking_requirements(templates, known, _BLOCKERS)
                rows.append(FloorRow(cid, key, then.get(key, 0), now.get(key, 0), req, top, new_lesson=is_new))
    return rows


def first_contact_rows(with_tree, without_tree, readiness, min_first_contact, *,
                       baseline_ids=None, items_by_id=None) -> list:
    """FirstContactRow of every lesson of the given beginning against a minimum total first-contact count
    across non-choice abilities. New lessons (or all lessons without ``baseline_ids``) require the full
    ``min_first_contact``; existing baseline lessons require ``min(baseline_total, min_first_contact)``."""
    from kanamemory.route_mix.readiness import is_choice_key
    new, old = route_positions(with_tree), route_positions(without_tree)
    rows = []
    for section in given_sections(with_tree):
        for entry in section["entries"]:
            cid = entry["id"]
            is_new = baseline_ids is not None and cid not in baseline_ids
            expected = (_expected_new_abilities(items_by_id.get(cid), readiness)
                        if is_new and items_by_id else ())
            if cid not in readiness and not expected:
                continue
            here, there = new[cid], old.get(cid, new[cid])
            known = lambda r, at=here: new.get(r, at) < at  # noqa: E731
            now_counts = counts_before(readiness, cid, new, here) if cid in readiness else {}
            then_counts = counts_before(readiness, cid, old, there) if cid in readiness else {}
            now_total = sum(v for k, v in now_counts.items() if not is_choice_key(k))
            then_total = sum(v for k, v in then_counts.items() if not is_choice_key(k))
            req = min_first_contact if (baseline_ids is None or is_new) else min(then_total, min_first_contact)
            all_templates = [row for k, rows_k in (readiness.abilities(cid).items() if cid in readiness else ())
                             if not is_choice_key(k) for row in rows_k]
            top = blocking_requirements(all_templates, known, _BLOCKERS)
            rows.append(FirstContactRow(cid, then_total, now_total, req, top, new_lesson=is_new))
    return rows


def beginning_runs(with_tree) -> dict:
    """The longest run of word lessons and of other lessons in the given beginning:
    {"word": (lessons, sections), "other": (lessons, sections)}."""
    best = {"word": (0, 0), "other": (0, 0)}
    current, family = (0, 0), None
    for section in given_sections(with_tree):
        kind = "word" if all(entry.get("family") == "word" for entry in section["entries"]) else "other"
        current = (current[0] + len(section["entries"]), current[1] + 1) if kind == family else (
            len(section["entries"]), 1)
        family = kind
        best[kind] = max(best[kind], current)
    return best


def beginning_word_run(with_tree) -> WordRun:
    """The longest run of consecutive word lessons in the given beginning, with its first and last lesson."""
    best, length, first = WordRun("beginning", 0, None, None), 0, None
    for section in given_sections(with_tree):
        for entry in section["entries"]:
            if entry.get("family") == "word":
                length, first = length + 1, first if length else entry["id"]
                if length > best.length:
                    best = WordRun("beginning", length, first, entry["id"])
            else:
                length = 0
    return best


# tests/test_route_mix_core_content.py: on every mixable stage of the mixed route the longest run of consecutive
# word lessons stays under this many. --strict holds the order it checks to the same limit (mixed_word_runs).
WORD_RUN_LIMIT = 100


@dataclass(frozen=True)
class WordRun:
    """The longest run of consecutive word lessons of one stage: its length and its first and last lesson."""
    stage_id: str
    length: int
    first: str | None
    last: str | None


def longest_word_run(sections, stage_id="") -> WordRun:
    """The longest run of word entries over route_mix Sections, counted as placement.runs counts it (a non-word
    entry ends a run, section edges do not), with its first and last entry id (the earliest such run)."""
    best, length, first = WordRun(stage_id, 0, None, None), 0, None
    for section in sections:
        for entry, word in zip(section.entries, section.words):
            if word:
                length, first = length + 1, first if length else entry
                if length > best.length:
                    best = WordRun(stage_id, length, first, entry)
            else:
                length = 0
    return best


def mixed_word_runs(mixed, mixable) -> tuple:
    """WordRun of every mixable stage of a mixed route tree: the measure of tests/test_route_mix_core_content.py
    (route_mix.placement.section_of over the stage's sections, no library map)."""
    from kanamemory.route_mix.placement import section_of
    return tuple(longest_word_run([section_of(section, {}) for section in _stage_sections(mixed, stage_id)], stage_id)
                 for stage_id in mixable)


def _stage_sections(tree, stage_id):
    return [section for stage in tree["stages"] if stage["id"] == stage_id for unit in stage["units"]
            for section in unit["sections"]]


def mix_route(tree, items, params, library_of=None, readiness=None):
    """(mixed tree or None, mixable stage ids): the route_mix plan of ``tree`` applied to it, computed as
    tests/test_route_mix_core_content.py (fixture core_plan) and the app compute it: the readiness of every item the
    plan reads (sources.needed_items; ``readiness`` given: that one) over the installed templates and question
    dependencies. None when the plan does not apply to the tree."""
    from kanamemory.route_mix import sources
    from kanamemory.route_mix.plan import apply_plan, plan_mix, snapshot
    detached = snapshot(tree)
    providers = sources.library_entries(detached, library_of)
    mixable = sources.mixable_stage_ids(detached)
    if readiness is None:
        readiness = sources.read_readiness(sources.needed_items(detached, mixable, providers),
                                           {item["id"]: item for item in items}, kinds=params.kinds)
    plan = plan_mix(detached, readiness, mixable=mixable, library_of=providers, key={"test": 1}, params=params)
    return apply_plan(tree, plan, mixable=mixable, providers=providers), mixable


def read_given_readiness(with_tree, items, params):
    """The route_mix readiness of the beginning's lessons (sources.read_readiness, the app's adapter)."""
    from kanamemory.route_mix import sources
    ids = [entry["id"] for section in given_sections(with_tree) for entry in section["entries"]]
    return sources.read_readiness(ids, {item["id"]: item for item in items}, kinds=params.kinds)


def write_report(path, rows, empty_abilities=()):
    with Path(path).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(["lesson", "key", "without_order", "with_order", "required", "short", "blocked_by"])
        seen = set()
        for row in rows:
            seen.add((row.lesson, row.key))
            writer.writerow([row.lesson, row.key, row.without, row.with_order, row.required,
                             "yes" if row.short else "", " ".join(f"{r}:{n}" for r, n in row.blockers)])
        for row in empty_abilities:
            if (row.lesson, row.ability) in seen:
                continue
            detail = " ".join(f"{reason}:{count}" for reason, count in row.reasons) or "no_templates"
            writer.writerow([row.lesson, row.ability, 0, 0, 1, "yes", f"no_selectable_templates({detail})"])


def _installed_kana():
    from kanamemory import content_pack
    from kanamemory.content import ContentRepository
    with ContentRepository(content_pack.lexicon_path()) as repo:
        return repo.kana_list()


def _installed_library_of():
    from kanamemory.content_library_service import availability_catalogue
    from kanamemory.route_mix.sources import route_library_of
    return route_library_of(availability_catalogue())


@dataclass(frozen=True)
class Evaluation:
    """What the check finds in an order: problems (main_route_order.order_problems), the floor rows
    (FloorRow, route order; empty without listed ids), the beginning's runs (beginning_runs; None
    without listed ids), the params used and, when asked for (mix=True), the longest word run of every mixable
    stage of the route mixed with the order (mixed_runs; () when no mixable stages remain or when mix_failed is
    True, None when not computed). Optional fields carry total first-contact rows (when min_first_contact is set),
    the beginning's longest word run span, any listed ability with 0 selectable templates, and mix_failed."""
    problems: dict
    rows: tuple
    runs: dict | None
    params: object
    mixed_runs: tuple | None = None
    first_contact: tuple = ()
    beginning_word_span: WordRun | None = None
    empty_abilities: tuple = ()
    mix_failed: bool = False


def evaluate(value, items=None, *, kana=None, readiness=None, library_of: Callable | None = None,
             params=None, mix=False, baseline_order=None, min_first_contact: int | None = None,
             check_empty_abilities: bool | None = None) -> Evaluation:
    """The findings of ``check`` (``value`` not None; arguments as there), unformatted. mix: also compute the
    route_mix plan of the route built with the order (mix_route; with a given ``readiness`` that table is the
    plan's too) and its longest word runs."""
    from kanamemory import main_route_order as given
    from kanamemory.learning_content import learning_items
    from kanamemory.study_path_catalog import STAGES, _REFERENCE_STAGE, study_path_records
    if items is None:
        items = learning_items()
        kana = _installed_kana() if kana is None else kana
    kana = [] if kana is None else kana
    library_of = _installed_library_of() if library_of is None else library_of
    records = study_path_records([], items)
    problems = given.order_problems(value, records, first_stage=1, optional_stage=_REFERENCE_STAGE,
                                    library_of=library_of,
                                    reserved_stage_ids=tuple(stage_id for stage_id, _ in STAGES))
    params = default_params() if params is None else params
    if not given.order_ids(value):
        return Evaluation(problems, (), None, params)
    with_tree, without_tree = given_routes(value, items, kana, baseline_order=baseline_order)
    given_readiness = readiness
    if readiness is None:
        readiness = read_given_readiness(with_tree, items, params)
    if check_empty_abilities is None:
        check_empty_abilities = given_readiness is None
    baseline_ids = set(given.order_ids(baseline_order)) if baseline_order is not None else None
    items_by_id = {item["id"]: item for item in items}
    rows = tuple(floor_rows(with_tree, without_tree, readiness, params,
                            baseline_ids=baseline_ids, items_by_id=items_by_id))
    fc_rows = (tuple(first_contact_rows(with_tree, without_tree, readiness, min_first_contact,
                                        baseline_ids=baseline_ids, items_by_id=items_by_id))
               if min_first_contact is not None else ())
    empty_ab = tuple(empty_ability_rows(with_tree, items_by_id)) if check_empty_abilities else ()
    mixed_runs = None
    mix_failed = False
    if mix:
        mixed, mixable = mix_route(with_tree, items, params, library_of, given_readiness)
        mix_failed = mixed is None
        mixed_runs = () if mixed is None else mixed_word_runs(mixed, mixable)
    return Evaluation(problems, rows, beginning_runs(with_tree), params, mixed_runs,
                      first_contact=fc_rows, beginning_word_span=beginning_word_run(with_tree),
                      empty_abilities=empty_ab, mix_failed=mix_failed)


def check(value, items=None, *, kana=None, readiness=None, library_of: Callable | None = None, params=None,
          strict=False, report=None, baseline_order=None, min_first_contact: int | None = None,
          word_run_limit: int | None = None, mixed_word_run_limit: int | None = None,
          check_empty_abilities: bool | None = None):
    """(error count, report lines) of an order over the catalogue (default: the installed one).

    kana: the kana rows of the routes (default: the installed ones with the installed catalogue, none
    with ``items``); readiness: route_mix Readiness of the beginning's lessons (default: read with the
    app's adapter); library_of: content id -> extension library or None (default: the installed
    catalogue's providers); params: MixParams (default: a learner with the default switches); strict:
    warnings count as errors; report: a path for the TSV of every floor row; baseline_order: previous
    MAIN_ROUTE_ORDER to compare moves against (lessons absent from it use absolute floors);
    min_first_contact: minimum total gated questions across abilities per lesson; word_run_limit:
    maximum consecutive word lessons allowed in the given beginning (fails directly when exceeded);
    mixed_word_run_limit: maximum consecutive word lessons on mixable stages under --strict (default
    WORD_RUN_LIMIT); check_empty_abilities: report any listed ability of a beginning lesson with 0
    selectable templates (default True when readiness is read from the catalogue)."""
    from kanamemory import main_route_order as given
    from kanamemory.study_path_catalog import STAGES
    if value is None:
        return 0, [f"{given.ORDER_KEY}: absent (the route is built as before)"]
    found = evaluate(value, items, kana=kana, readiness=readiness, library_of=library_of, params=params,
                     mix=strict, baseline_order=baseline_order, min_first_contact=min_first_contact,
                     check_empty_abilities=check_empty_abilities)
    problems, params = found.problems, found.params
    errors = given.problem_count(problems)
    lines = given.describe_problems(problems)
    warnings = 0
    if found.runs is not None:
        rows = found.rows
        if report is not None:
            write_report(report, rows, empty_abilities=found.empty_abilities)
        for row in rows:
            if row.short:
                errors += 1
                blockers = ", ".join(f"{r} ({n})" for r, n in row.blockers) or "nothing on the route"
                if baseline_order is None:
                    ref = f", {row.without} without the order, needs {row.required}"
                elif row.new_lesson:
                    ref = f" (new lesson, needs {row.required})"
                else:
                    ref = f", {row.without} in baseline, needs {row.required}"
                lines.append(f"{row.lesson}: {row.with_order} gated {row.key} questions at its place"
                             f"{ref}; blocked most by {blockers}")
        for row in found.empty_abilities:
            errors += 1
            detail = ", ".join(f"{reason}: {count}" for reason, count in row.reasons) or "no templates"
            lines.append(f"{row.lesson}: 0 selectable {row.ability} templates "
                         f"({row.total_templates} total; {detail})")
        for row in found.first_contact:
            if row.short:
                errors += 1
                blockers = ", ".join(f"{r} ({n})" for r, n in row.blockers) or "nothing on the route"
                if baseline_order is None:
                    ref = f" (needs {row.required})"
                elif row.new_lesson:
                    ref = f" (new lesson, needs {row.required})"
                else:
                    ref = f" ({row.baseline} in baseline, needs {row.required})"
                lines.append(f"{row.lesson}: {row.with_order} gated first-contact questions total at its place"
                             f"{ref}; blocked most by {blockers}")
        (words, word_sections), (others, other_sections) = found.runs["word"], found.runs["other"]
        lines.append(f"longest runs in the beginning: {words} word lessons ({word_sections} sections), "
                     f"{others} other lessons ({other_sections} sections)")
        if word_run_limit is not None:
            if words > word_run_limit:
                errors += 1
                span = found.beginning_word_span
                where = f", from {span.first} to {span.last}" if span and span.first and span.last else ""
                lines.append(f"error: a run of {words} word lessons in the beginning{where} "
                             f"(limit {word_run_limit})")
        elif words > 2 * params.word_target:
            warnings += 1
            lines.append(f"warning: a run of {words} word lessons, more than 2 x {params.word_target} "
                         "(the mix never breaks up the beginning)")
        if others > 4 * params.nonword_target:
            warnings += 1
            lines.append(f"warning: a run of {others} other lessons, more than 4 x {params.nonword_target} "
                         "(the mix never breaks up the beginning)")
    mixed_limit = WORD_RUN_LIMIT if mixed_word_run_limit is None else mixed_word_run_limit
    if found.mix_failed:
        errors += 1
        lines.append("the route_mix plan does not apply to the route built with this order: the longest word run "
                     "of the mixed route cannot be measured")
    elif found.mixed_runs:
        longest = max(found.mixed_runs, key=lambda run: (run.length, -found.mixed_runs.index(run)))
        lines.append(f"longest run of word lessons on the mixed route: {longest.length} (stage {longest.stage_id}, "
                     f"{longest.first} … {longest.last}; limit {mixed_limit})")
        for run in found.mixed_runs:
            if run.length >= mixed_limit:
                errors += 1
                lines.append(f"error: stage {run.stage_id} of the mixed route has a run of {run.length} word lessons, "
                             f"from {run.first} to {run.last} (must stay under {mixed_limit})")
    elif found.mixed_runs == ():
        lines.append("mixed route: no remaining mixable stages (all orderable stages are given)")
    if strict:
        errors += warnings
    if given.is_staged(value):
        form = f"{len(value)} stages"
        place_note = f"stands before stage {STAGES[1][1]}"
    else:
        form = "units" if given.is_structured(value) else "a flat list"
        place_note = f"opens stage {STAGES[1][1]}"
    head = (f"{given.ORDER_KEY} ({form}): {len(given.order_ids(value))} lessons listed, {errors} errors, "
            f"{warnings} warnings, {len(problems['kept_in_place']) + len(problems['lifted'])} notes; "
            f"the beginning {place_note}")
    return errors, [head, *lines]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--order", type=Path, help="a .tsv with an id column or a .json list/namespace")
    parser.add_argument("--namespace", type=Path, help="an authored study_path_catalog namespace document")
    parser.add_argument("--baseline-order", type=Path,
                        help="previous MAIN_ROUTE_ORDER (.tsv, .json, or study_path_catalog.json) to compare "
                             "against; lessons absent from it use absolute floors")
    parser.add_argument("--min-first-contact", type=int, default=None, metavar="N",
                        help="minimum total gated first-contact questions across abilities per lesson "
                             "(e.g. 5 for content rule R-C5)")
    parser.add_argument("--word-run-limit", type=int, default=None, metavar="N",
                        help="maximum consecutive word lessons allowed in the given beginning "
                             "(e.g. 12 for Month 1; fails directly when exceeded)")
    parser.add_argument("--mixed-word-run-limit", type=int, default=None, metavar="N",
                        help=f"maximum consecutive word lessons on mixable stages under --strict "
                             f"(default {WORD_RUN_LIMIT})")
    parser.add_argument("--readiness-report", type=Path, help="write every (lesson, key) floor row as a TSV")
    parser.add_argument("--export-route", type=Path, default=None, metavar="FILE",
                        help="export the flattened study-path route JSON (for derive_question_dependencies --route "
                             "and merge_question_batch --route) and exit without running floor checks unless --strict")
    parser.add_argument("--strict", action="store_true", help="warnings (long runs) fail too")
    args = parser.parse_args(argv)
    order = read_order(args.order, args.namespace)
    if args.export_route is not None:
        count = export_route(order, args.export_route)
        print(f"exported route ({count} entries) to {args.export_route}")
        if not args.strict and args.readiness_report is None and args.baseline_order is None:
            return 0
    baseline = read_order(args.baseline_order) if args.baseline_order is not None else None
    errors, lines = check(order, strict=args.strict,
                          report=args.readiness_report, baseline_order=baseline,
                          min_first_contact=args.min_first_contact, word_run_limit=args.word_run_limit,
                          mixed_word_run_limit=args.mixed_word_run_limit)
    print("\n".join(lines))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

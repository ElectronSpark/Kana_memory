"""Read-only course planning; snapshot writes remain owned by LearningStore."""
from copy import deepcopy
from collections.abc import Iterable, Iterator
from typing import NamedTuple, Protocol
from .learning_questions import KIND_ABILITIES, question_kinds, build_learning_question, variant_template
from .intro_batch import ROUTE, ROUTE_KEY
from .question_delta import disabled_slots

def review_id(content_id, ability, attempt):
    """Shared queue slot, known before the worker selects a concrete exercise."""
    return f"{content_id}:{ability}:review:{attempt}"


class CourseQuestionPlan(NamedTuple):
    unit: dict | None
    question: dict


class CourseQueries(Protocol):
    def pending_abilities(self, content_id: str) -> set[str]: ...
    def instruction_ready_ids(self) -> Iterable[str]: ...
    # Optional: introduced_kana_ids(), read via getattr (design 11 section 5, D5).
    # Optional: course_ids(), the enrolled content ids, read via getattr (design 11 section 18, Q6).


def known_ids(queries) -> frozenset[str]:
    """The dependency gate's known set: instruction-ready items plus introduced kana.

    Kana ids are "kana:<kana id>:<script>" (StudyQueries.introduced_kana_ids),
    the form question_dependencies "kana" lists use. A reader without that
    query contributes ready items only.
    """
    kana = getattr(queries, "introduced_kana_ids", None)
    return frozenset({*queries.instruction_ready_ids(), *(kana() if callable(kana) else ())})


class PassFacts:
    """The facts of one planning pass that no write inside it changes, each read once for the whole pass.

    A pass (the queue pass, the unqueued preview, the add page's existing work) plans many lessons; each
    lesson read the dependency gate's known set (every instruction-ready lesson, every read lesson, every
    introduced kana) and the enrolled ids again, and the opening rule (early_rules.in_opening) counted
    the known set once per template. Read once here instead: known() and course_ids() on first use,
    opening(item_id) from one count. The only writes inside a pass are the questions it appends
    (LearningStore.append_questions, the round's question ids): they change no unit's instruction
    state, no read lesson, no kana card and no enrolled lesson, so nothing here is read again after
    them. A pass that teaches, enrolls or answers inside itself must not share one.
    """

    def __init__(self, queries):
        self._queries = queries
        self._known = self._ids = self._count = None
        self._non_typing = None
        self._word_answers = None
        self._grammar_answers = {}
        self._exposures = None
        self._segments = set()
        self._template_item = self._template_table = None

    def templates(self, item):
        """Share the current lesson's table between selection and snapshot construction."""
        if item is not self._template_item:
            from .learning_questions import practice_templates
            self._template_table = practice_templates(item)
            self._template_item = item
        return self._template_table

    def course_exposures(self):
        """Scan only when a listening or cross-word preference can apply, once per pass."""
        if self._exposures is None:
            from .course_line.sentence_history import course_exposures, merge_exposures
            indexed = getattr(type(self._queries), "course_sentence_index", None)
            if callable(indexed):
                self._exposures, self._segments = indexed(self._queries, course_exposures, combine=merge_exposures)
            else:
                reader = getattr(self._queries, "course_sentence_sources", None)
                self._exposures = course_exposures(reader() if callable(reader) else (), segments=self._segments)
        return self._exposures

    def exposed_audio(self):
        return self.course_exposures()[0]

    def exposed_segments(self):
        self.course_exposures()
        return self._segments

    def word_answers(self):
        """Share current word evidence across introductions, listening and transfer checks."""
        if self._word_answers is None:
            reader = getattr(self._queries, "word_background_answers", None)
            words = {cid for cid in self.known() if cid.startswith("word:")}
            self._word_answers = reader(words) if words and callable(reader) else {}
        return self._word_answers

    def listening_background(self, required):
        """Require both word directions and a rule comprehension answer for a reserved sentence."""
        rules = {cid for cid in required if cid.startswith("grammar:")}
        missing = rules - self._grammar_answers.keys()
        if missing:
            reader = getattr(self._queries, "grammar_background_answers", None)
            found = reader(missing) if callable(reader) else {}
            self._grammar_answers.update((cid, found.get(cid, ())) for cid in missing)
        if any("understanding" not in self._grammar_answers[cid] for cid in rules):
            return False
        words = {cid for cid in required if cid.startswith("word:")}
        answers = self.word_answers() if words else {}
        return all({"understanding", "reading"}.issubset(answers.get(cid, ())) for cid in words)

    def non_typing(self, learning_store):
        if self._non_typing is None:
            self._non_typing = _non_typing(learning_store)
        return self._non_typing

    def known(self) -> frozenset[str]:
        """known_ids(queries) as at the pass's first question."""
        if self._known is None:
            self._known = known_ids(self._queries)
        return self._known

    def opening(self, item_id: str) -> bool:
        """early_rules.in_opening of the known set with this lesson in it, from one count of the set."""
        from .early_rules import EARLY_LESSON_LIMIT, counts_in_opening
        if self._count is None:
            self._count = sum(1 for cid in self.known() if counts_in_opening(cid))
        extra = counts_in_opening(item_id) and item_id not in self.known()
        return self._count + extra <= EARLY_LESSON_LIMIT

    def enrolled_reader(self):
        """enrolled_ids_reader's reader, read once for the pass (None: the queries have no course_ids)."""
        course_ids = getattr(self._queries, "course_ids", None)
        if not callable(course_ids):
            return None

        def read():
            if self._ids is None:
                self._ids = tuple(course_ids())
            return self._ids
        return read


def _non_typing(learning_store, facts=None):
    """Optional for projections without course settings, read once per planning pass."""
    if facts is not None:
        return facts.non_typing(learning_store)
    read = getattr(learning_store, "non_typing_only", None)
    return callable(read) and read() is True


def enrolled_ids_reader(queries):
    """The stem-gloss tier's reader of enrolled ids (learning_practice_policy._enrolled_reader), or None.

    queries.course_ids() is read at most once, on the first call, so one planned
    lesson costs at most one read for all its abilities, and none unless a
    template is otherwise eligible for the tier. A reader without that query
    gives None: the tier stays off (the practice deck's one-ability reader).
    """
    course_ids = getattr(queries, "course_ids", None)
    if not callable(course_ids):
        return None
    cell = []

    def read():
        if not cell:
            cell.append(tuple(course_ids()))
        return cell[0]
    return read


class CourseProgressReader(Protocol):
    def get_unit(self, content_id: str, ability: str) -> dict | None: ...
    def practice_history(self, content_id: str, ability: str) -> list[dict]: ...
    # Optional: batch_ability_gate(content_id, enabled_kinds), read via getattr.
    # Optional: queued_questions(content_id) -> [(ability, snapshot)], read via getattr (one sentence per lesson).


def preview_question_plans(cache: dict | None, content_id: str, load_item, *, enabled_kinds: Iterable[str],
                           system_japanese_input: bool, unavailable_ids: Iterable[str] = (),
                           **reader) -> list[CourseQuestionPlan]:
    # ``facts`` (in reader): the caller's PassFacts; it is no part of the key (the same state plans the same).
    """iter_question_plans of one saved lesson for a read-only preview, planned once per learner state.

    Home's counts and the add page's existing-work line both plan a question
    for every lesson that lacks one, the second a moment after the first and
    from the same records. ``cache`` is a dict its owner keeps for exactly one
    unchanged learner database (None: nothing is kept); planning reads no
    clock, so the plans of that state do not age. The same plans are handed
    out again: a caller reads them and never changes them. An append plans for
    itself (iter_question_plans), at the moment it writes.
    load_item() gives the saved lesson; it is called only when the lesson has
    to be planned.
    """
    def plans():
        from .course_practice_source import for_planning
        return list(iter_question_plans(for_planning(load_item()), enabled_kinds=enabled_kinds,
                                        system_japanese_input=system_japanese_input,
                                        unavailable_ids=unavailable_ids, **reader))
    if cache is None:
        return plans()
    key = _plan_key(content_id, enabled_kinds, system_japanese_input, unavailable_ids,
                    _non_typing(reader.get("learning_store"), reader.get("facts")))
    if key not in cache:
        cache[key] = plans()
    return cache[key]


def _plan_key(content_id, enabled_kinds, system_japanese_input, unavailable_ids, non_typing_only):
    return (content_id, frozenset(enabled_kinds), bool(system_japanese_input), frozenset(unavailable_ids),
            non_typing_only)


def kept_question_plans(cache: dict | None, content_id: str, *, enabled_kinds: Iterable[str],
                        system_japanese_input: bool, unavailable_ids: Iterable[str] = (),
                        non_typing_only: bool = False) -> list | None:
    """The plans preview_question_plans keeps in ``cache`` for these arguments, or None when it keeps none."""
    if cache is None:
        return None
    return cache.get(_plan_key(content_id, enabled_kinds, system_japanese_input, unavailable_ids, non_typing_only))


class _LessonSentences:
    """What the learner has met in one lesson, for one planning pass (one sentence per lesson).

    The sentences of the questions in every ability's bounded practice history (any role, any outcome),
    of the lesson's questions queued for other abilities, and of the plans made earlier in this pass.
    Nothing is read until a selection asks for it (reader()); then each ability's history is read once
    and kept, so the planned abilities reuse it as their own history (history()), and the queued
    questions are read once, only when the pass found an ability with a pending question.
    """

    def __init__(self, item, admitted, pending, learning_store):
        self._id, self._admitted, self._store = item["id"], tuple(admitted), learning_store
        self._queued_abilities = frozenset(pending)
        self._histories = {}
        self._base = None          # (met of all histories, [(ability, met of a queued question)])
        self._chosen = []          # [question, its met (made when first asked)] of each plan made in this pass

    def history(self, ability):
        if ability not in self._histories:
            self._histories[ability] = self._store.practice_history(self._id, ability)
        return self._histories[ability]

    def chosen(self, question):
        self._chosen.append([question, None])

    def reader(self, ability):
        return lambda: self._met(ability)

    def _met(self, ability):
        from .learning_practice_policy import met_sentences
        if self._base is None:
            from .practice_rotation import recent_scene_rows
            rows = [row for other in self._admitted for row in self.history(other) or () if isinstance(row, dict)]
            seen = [row.get("question") for row in recent_scene_rows(rows)]
            read = getattr(self._store, "queued_questions", None)
            rows = read(self._id) if self._queued_abilities and callable(read) else ()
            queued = [(row[0], met_sentences([row[1]])) for row in rows if isinstance(row, tuple) and len(row) == 2] \
                if isinstance(rows, list) else []
            self._base = (met_sentences(seen), queued)
        base, queued = self._base
        for entry in self._chosen:
            if entry[1] is None:
                entry[1] = met_sentences([entry[0]])
        parts = [m for other, m in queued if other != ability] + [entry[1] for entry in self._chosen]
        if not parts:
            return base
        merged = {unit: set(prints) for unit, prints in base.items()}
        for part in parts:
            for unit, prints in part.items():
                merged.setdefault(unit, set()).update(prints)
        return {unit: frozenset(prints) for unit, prints in merged.items()}


def lesson_sentences_reader(item: dict, ability: str, learning_store: CourseProgressReader, *,
                            pending: Iterable[str] = (), shown: Iterable[dict] = ()):
    """The met_sentences reader of one selection outside a planning pass (select_practice_plan's
    state["met_sentences"]), by the planning pass's own rule (_LessonSentences): every ability's practice
    history, the lesson's questions queued for other abilities (``pending``: the abilities with a queued
    question), and ``shown``, questions the learner has also met (a replacement: the question it replaces).
    Nothing is read until the selection asks."""
    admitted = item.get("enrolled_abilities", item.get("abilities", []))
    sentences = _LessonSentences(item, admitted, pending, learning_store)
    for question in shown:
        sentences.chosen(question)
    return sentences.reader(ability)


class PlannableUnit(NamedTuple):
    state: dict
    kinds: tuple[str, ...]


def plannable_abilities(item: dict, *, enabled_kinds: Iterable[str], queries: CourseQueries,
                        learning_store: CourseProgressReader, system_japanese_input: bool,
                        abilities: Iterable[str], unavailable_ids: Iterable[str] = (),
                        facts: PassFacts | None = None) -> dict | None:
    """{ability: PlannableUnit(its unit state, the kinds its selection chooses from)} of those of ``abilities`` that iter_question_plans(item, ...) with the same
    arguments (no unit_states, no avoid_templates) yields a plan for, without planning; None when this cannot
    be told without planning.

    It follows iter_question_plans step by step up to the selection, and asks only whether the selection
    would choose a task (learning_practice_policy.has_practice_candidate), which does not depend on the
    history, the sentences met or the plans made before it. None for a lesson without a template table (the
    legacy builders), a lesson of the batch route (its gate) and an asked unit without a rating (its plan may
    be an open probe). Read only.
    """
    unavailable_ids = frozenset(unavailable_ids)
    if item["id"] in unavailable_ids:
        return {}
    enabled = set(enabled_kinds)
    pending = queries.pending_abilities(item["id"])
    admitted = item.get("enrolled_abilities", item.get("abilities", []))
    if set(admitted) <= pending:
        return {}
    served = {KIND_ABILITIES[kind] for kind in enabled if kind in KIND_ABILITIES}
    if not any(ability in served for ability in admitted if ability not in pending):
        return {}
    if (item.get("checkpoint") or {}).get(ROUTE_KEY) == ROUTE:
        return None
    from . import bridge_tasks
    background = facts if facts is not None else PassFacts(queries)
    extension, active = bridge_tasks.for_pass(background, getattr(learning_store, "store", None), item)
    if extension and (active or extension["profiles"]):
        # Variant eligibility can depend on listening evidence and material exposure.
        wanted = set(abilities)
        return {q["ability"]: PlannableUnit(unit, (q["kind"],))
                for unit, q in iter_question_plans(item, enabled_kinds=enabled, queries=queries,
                    learning_store=learning_store, system_japanese_input=system_japanese_input,
                    unavailable_ids=unavailable_ids, facts=background) if q["ability"] in wanted}
    from .learning_practice_policy import has_practice_candidate
    from .learning_questions import practice_templates
    templates = practice_templates(item)
    if templates is None:
        return None
    available = question_kinds(item, templates=templates)
    wanted, found, known = set(abilities), {}, None
    disabled = disabled_slots(learning_store, item, templates, background)
    enrolled = enrolled_ids_reader(queries) if facts is None else facts.enrolled_reader()
    for ability in admitted:
        if ability in pending or ability not in wanted:
            continue
        kinds = [k for k in available if KIND_ABILITIES[k] == ability and k in enabled]
        if not kinds:
            continue
        state = learning_store.get_unit(item["id"], ability)
        if state is None or state.get("suspended"):
            continue
        if not state.get("review_count"):
            return None
        policy_state = dict(state, disabled_slots=disabled)
        policy_state["system_japanese_input"] = system_japanese_input
        policy_state["non_typing_only"] = _non_typing(learning_store, facts)
        if known is None:
            known = (background.known() - unavailable_ids) | {item["id"]}
        policy_state["known_background_ids"] = known
        if facts is not None:
            policy_state["early_opening"] = facts.opening(item["id"])
        policy_state["early_allowance"] = True
        if enrolled is not None:
            policy_state["gloss_allowance"] = True
            policy_state["enrolled_ids"] = enrolled
        if has_practice_candidate(item, ability, kinds, policy_state, templates=templates, shared=True):
            found[ability] = PlannableUnit(state, tuple(kinds))
    return found


def selectable_kinds(item: dict, ability: str, *, enabled_kinds: Iterable[str], queries: CourseQueries,
                     learning_store: CourseProgressReader | None = None, system_japanese_input: bool = False,
                     unit_state: dict | None = None, facts: PassFacts | None = None) -> frozenset[str]:
    """Enabled question kinds that can actually produce a candidate for ``(item, ability)`` now (design 12 N5)."""
    from .learning_practice_policy import has_practice_candidate
    from .learning_questions import practice_templates
    enabled = set(enabled_kinds)
    if not enabled:
        return frozenset()
    templates = practice_templates(item)
    available = question_kinds(item, templates=templates)
    gate = None
    if learning_store is not None and (item.get("checkpoint") or {}).get(ROUTE_KEY) == ROUTE:
        reader = getattr(learning_store, "batch_ability_gate", None)
        gate = reader(item["id"], enabled) if callable(reader) else None
    closed_kinds = gate["closed_kinds"] if gate else frozenset()
    kinds = [k for k in available if KIND_ABILITIES[k] == ability and k in enabled and k not in closed_kinds]
    if not kinds:
        return frozenset()
    state = unit_state if unit_state is not None else (
        learning_store.get_unit(item["id"], ability) if learning_store is not None else None)
    if (state is None and learning_store is not None) or (state is not None and state.get("suspended")):
        return frozenset()
    policy_state = dict(state or {}, disabled_slots=disabled_slots(learning_store, item, templates, facts))
    policy_state["system_japanese_input"] = system_japanese_input
    policy_state["non_typing_only"] = _non_typing(learning_store, facts)
    known = (known_ids(queries) if facts is None else facts.known()) | {item["id"]}
    policy_state["known_background_ids"] = known
    if facts is not None:
        policy_state["early_opening"] = facts.opening(item["id"])
    policy_state["early_allowance"] = True
    enrolled = enrolled_ids_reader(queries) if facts is None else facts.enrolled_reader()
    if enrolled is not None:
        policy_state["gloss_allowance"] = True
        policy_state["enrolled_ids"] = enrolled
    return frozenset(k for k in kinds if has_practice_candidate(
        item, ability, (k,), policy_state, templates=templates, shared=True))


def carry_selection_reason(plan, question):
    """Carry display provenance only, never a learner's answers or an evidence marker."""
    reason = plan.get("selection_reason")
    if reason in ("low_load", "grammar_transfer", "segment_followup", "kana_recovery", "cued_step", "after_cue", "context_retrieval",
                  "meaning_in_context", "meaning_alone", "word_sentence_change", "requested_again",
                  "reading_in_context", "reading_alone", "reading_context_return", "reading_uncertain",
                  "reading_before_choices", "change_after_misses", "check_another_form",
                  "listening_background_wait", "listening_background_practice",
                  "background_reading", "background_word", "listening_sentence_change", "listening_part_change",
                  "later_day_grammar", "later_day_word"):
        question["selection_reason"] = reason


def iter_question_plans(item: dict, *, enabled_kinds: Iterable[str], queries: CourseQueries,
                        learning_store: CourseProgressReader, system_japanese_input: bool,
                        unit_states: dict | None = None,
                        unavailable_ids: Iterable[str] = (),
                        avoid_templates: dict | None = None,
                        refresh_templates: dict | None = None,
                        refresh_history=None, refresh_current=None,
                        facts: PassFacts | None = None) -> Iterator[CourseQuestionPlan]:
    """Read missing ability candidates; existing snapshots remain owners.

    Explicit templates carry the response mode and reviewed scaffold needed
    to preview a due time. Build their full question only on continuation.
    The few legacy template-free lessons use the original builder directly.
    unit_states is an explicit caller-owned projection from this synchronous
    read action, never a saved preview used to authorize a later append.
    unavailable_ids (the caller's AvailabilityView.unavailable_ids, design 08
    section 8.2): content of a disabled/missing library plans nothing, before
    any template or queue read.
    facts: the caller's PassFacts (one pass over many lessons): the known set, the opening and the
    enrolled ids are read once for the pass; None reads them for this lesson.
    """
    unavailable_ids = frozenset(unavailable_ids)
    if item["id"] in unavailable_ids:
        return
    enabled = set(enabled_kinds)
    pending = queries.pending_abilities(item["id"])
    admitted = item.get("enrolled_abilities", item.get("abilities", []))
    if refresh_templates is not None:
        # A refresh is scoped to replaceable pending units. Other pending units
        # still supply sentence history, and ordinary gaps are filled on continue.
        admitted = [a for a in admitted if a in pending and a in refresh_templates]
        pending = pending.difference(admitted)
    if set(admitted) <= pending:
        return
    # No enabled kind tests any of the missing abilities (a listening direction while the heard-word kind is
    # off or has no voice): nothing can be planned whatever the lesson's tasks are, so its table is not built.
    # Such a lesson stays "needing a question" and was planned in vain on every queue pass and preview.
    served = {KIND_ABILITIES[kind] for kind in enabled if kind in KIND_ABILITIES}
    if not any(ability in served for ability in admitted if ability not in pending):
        return
    from .learning_practice_policy import select_practice_plan
    from .learning_questions import practice_templates
    # One table for the whole lesson: its kinds and every ability's plan read it (they used to rebuild it,
    # and copy the lesson, once each).
    templates = practice_templates(item) if facts is None else facts.templates(item)
    available = question_kinds(item, templates=templates)
    # 四之二: a batch-introduced word offers its written reading only after a
    # formal reading choice. Other items keep every enabled kind.
    gate = None
    if (item.get("checkpoint") or {}).get(ROUTE_KEY) == ROUTE:
        reader = getattr(learning_store, "batch_ability_gate", None)
        gate = reader(item["id"], enabled) if callable(reader) else None
    closed_kinds = gate["closed_kinds"] if gate else frozenset()
    known = None
    background = facts if facts is not None else PassFacts(queries)
    enrolled = enrolled_ids_reader(queries) if facts is None else facts.enrolled_reader()
    # One sentence per lesson: what the learner met in this lesson's questions, read once for the pass.
    sentences = _LessonSentences(item, item.get("enrolled_abilities", admitted), pending, learning_store)
    from . import bridge_tasks
    extension, active = bridge_tasks.for_pass(background, getattr(learning_store, "store", None), item)
    disabled = disabled_slots(learning_store, item, templates, background)
    seen = bridge_tasks.exposure_check(background, item, templates) if extension else None
    audio_kind = bridge_tasks.KINDS.get(item.get("family"))
    clips = (extension["listening"] if extension and active and avoid_templates is None
             and audio_kind in enabled and audio_kind not in closed_kinds else ())
    for ability in admitted:
        if ability in pending:
            continue
        kinds = [k for k in available if KIND_ABILITIES[k] == ability and k in enabled and k not in closed_kinds]
        audio = [row for row in clips if row["ability"] == ability]
        if not kinds and not audio:
            continue
        state = (learning_store.get_unit(item["id"], ability) if unit_states is None
                 else unit_states.get(ability))
        if state is None or state.get("suspended"):
            continue
        count = int(state.get("attempt_count", 0))
        policy_state = dict(state, disabled_slots=disabled)
        if "_enrolled_revision" in item:
            policy_state["enrolled_revision"] = item["_enrolled_revision"]
        if refresh_templates is not None:
            policy_state["refresh_template"] = refresh_templates[ability]
        if refresh_history or refresh_current:
            recent = (refresh_history or {}).get((item["id"], ability), ())
            old = (refresh_current or {}).get(ability)
            if old:
                from .practice_rotation import visible
                policy_state["refresh_prompt"] = visible(old)
                policy_state["refresh_presented"] = bool(old.get("_was_presented"))
            if recent:
                policy_state["refresh_recent"] = recent
        policy_state["system_japanese_input"] = system_japanese_input
        policy_state["non_typing_only"] = _non_typing(learning_store, facts)
        # The dependency gate (design 11 section 5, D3) always receives the
        # known set: items whose explanation has been shown, introduced kana
        # and this item. Read once per planned item; it does not manufacture
        # mastery or alter those items' review dates.
        if known is None:
            known = (background.known() - unavailable_ids) | {item["id"]}
        policy_state["known_background_ids"] = known
        if (not count and not state.get("review_count") and item.get("family") == "grammar"
                and item.get("domain") not in {"pronunciation", "expression"}):
            policy_state["word_answers"] = background.word_answers
            if avoid_templates is None:
                policy_state["explain_selection"] = True
        if facts is not None:
            # early_rules.in_opening of exactly this known set, counted once for the pass.
            policy_state["early_opening"] = facts.opening(item["id"])
        # Design 11 section 5, D8: only this formal course path lets a simple rule appear
        # before its lesson while the learner is at the very start (the page shows a hint).
        policy_state["early_allowance"] = True
        # Design 11 section 18: the unit's review_count (in the unit row) releases leveled templates (Q5),
        # and this path may serve a template with one or two glossed stem words the learner has not
        # enrolled (Q6; the course question page shows the template's reviewed glosses, Q7).
        if enrolled is not None:
            policy_state["gloss_allowance"] = True
            policy_state["enrolled_ids"] = enrolled
        history = sentences.history(ability)
        bridge_history = bridge_tasks.current_history(history, extension)
        clip = bridge_tasks.select(audio, known, bridge_history, item["revision"], count, seen=seen) if audio else None
        # Rotate with a usable original task. A listed kind can still have
        # no legal variant after prerequisites, holdouts and input filtering.
        prefer_clip = clip and (not kinds or not history or not (history[-1].get("question") or {}).get("bridge_key"))
        if not kinds and not clip:
            continue
        policy_state["bridge_active"] = active and avoid_templates is None
        if policy_state["bridge_active"]:
            policy_state["bridge_timings"] = getattr(getattr(learning_store, "store", None), "_bridge_timings", {})
        policy_state["bridge_profiles"] = {
            (r["kind"], r["variant"]): r for r in (extension["profiles"] if extension else ())}
        if policy_state["bridge_profiles"]:
            policy_state["bridge_history"] = bridge_history
            policy_state["bridge_seen"] = seen
        if (history and ability == "understanding" and item.get("family") == "grammar"
                and item.get("domain") not in {"pronunciation", "expression"}
                and "grammar_meaning" in kinds and avoid_templates is None):
            policy_state["due_on_later_day"] = getattr(learning_store, "due_on_later_day", None)
            policy_state["grammar_exposures"] = getattr(background, "course_exposures", None)
            policy_state["exposed_segments"] = getattr(background, "exposed_segments", None)
            policy_state["explain_selection"] = True
        if history and avoid_templates is None and history[-1].get("rating") == 1:
            policy_state["explain_selection"] = True
        if ability == "use" and item.get("family") == "word" and history:
            policy_state["segment_attempt"] = getattr(queries, "word_segment_attempt", None)
            policy_state["word_recovery_attempts"] = getattr(queries, "word_recovery_attempts", None)
        if (ability == "application" and item.get("family") == "grammar" and len(history or ()) >= 2
                and item.get("domain") not in {"pronunciation", "expression"}):
            policy_state["transfer_attempts"] = getattr(queries, "grammar_transfer_attempts", None)
            policy_state["transfer_heard"] = getattr(queries, "heard_transfer_words", None)
            policy_state["transfer_answers"] = background.word_answers
        if history and ability in ("application", "use"):
            policy_state["transfer_exposures"] = getattr(background, "course_exposures", None)
            policy_state["explain_selection"] = True
        if (history and ability in ("reading", "use", "understanding") and item.get("family") == "word"
                and avoid_templates is None and not item.get("personal_reading") and not item.get("ai_generated")):
            policy_state["word_sentence_exposures"] = getattr(background, "course_exposures", None)
            policy_state["due_on_later_day"] = getattr(learning_store, "due_on_later_day", None)
            policy_state["explain_selection"] = True
        if history and ability == "understanding" and item.get("family") == "word" and avoid_templates is None:
            policy_state["alternate_meaning"] = True
            policy_state["explain_selection"] = True
        policy_state["met_sentences"] = sentences.reader(ability)
        policy_state["practice_rotation"] = avoid_templates is None
        if (ability == "use" and history and avoid_templates is None and item.get("family") == "word"
                and "reading" in item.get("abilities", ()) and not item.get("personal_revision")
                and not item.get("ai_generated")):
            from .learning_practice_policy import stable_evidence
            policy_state["stable_reading"] = stable_evidence(sentences.history("reading"))
        if "listening_comprehension" in kinds and avoid_templates is None:
            policy_state["listening_background"] = getattr(background, "listening_background", None)
            policy_state["unavailable_background"] = unavailable_ids
        if "listening_comprehension" in kinds or "grammar_audio_meaning" in kinds:
            policy_state["exposed_audio"] = getattr(background, "exposed_audio", None)
            policy_state["exposed_segments"] = getattr(background, "exposed_segments", None)
            if avoid_templates is None:
                policy_state["explain_selection"] = True
        # avoid_templates ({ability: (kind, variant)}): only the consolidation deck passes it (design 12 N5).
        selected = None if prefer_clip else select_practice_plan(
            item, ability, kinds, policy_state, history, templates=templates,
            shared=True, avoid=(avoid_templates or {}).get(ability))
        if selected is None:
            if clip:
                q = bridge_tasks.build(item, clip, count)
                q["id"] = q["question_id"] = review_id(item["id"], ability, count)
                sentences.chosen(q)
                yield CourseQuestionPlan(state, q)
            continue
        kind, variant = selected["kind"], selected["variant"]
        if templates is not None:
            q = {"target_id": item["id"], "ability": ability, "kind": kind,
                 "variant": variant,
                 "input_mode": selected["input_mode"]}
            raw = variant_template(item, kind, variant, templates)
            if "practice" in raw:
                # Scaffold validation includes public prompt spans. Keep
                # the exact metadata shape, including invalid values, so
                # this projection cannot become legacy free retrieval.
                q["prompt"] = raw.get("prompt", "")
                q["practice"] = deepcopy(raw["practice"])
            if isinstance(raw, dict):
                sentences.chosen(dict(raw, kind=kind))
        else:
            q = build_learning_question(item, kind, variant=variant)
            sentences.chosen(q)
        meta = policy_state.get("bridge_profiles", {}).get((kind, variant))
        if meta:
            q.update(bridge_tasks.tags(meta))
        carry_selection_reason(selected, q)
        q["id"] = review_id(item["id"], ability, count)
        yield CourseQuestionPlan(state, q)

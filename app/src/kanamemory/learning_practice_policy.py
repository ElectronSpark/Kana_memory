"""Bounded, deterministic selection of the next unsaved course question.

This is a teaching policy, not a mastery score or a second scheduler. It reads
the enabled candidate set, at most 24 completed observations and optional
pass-local sets of previously exposed sentences. Existing
questions, drafts and due dates are never inputs that this module can mutate.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
import json
import unicodedata

HISTORY_LIMIT = 24
SCAFFOLDS = ("recognition", "cued", "retrieval")
_TEXT_MODES = {"text", "typing", "free_text"}
# Reviewed partial-completion families whose early templates used retrieval
# for every text response. Keep their signed metadata and interpret the cue.
_PARTIAL_TEXT_FAMILIES = frozenset({"partial_segment_completion", "initial_mora_completion"})


def practice_metadata(question):
    """Return usable author metadata, never promote a supplied choice to recall."""
    from .learning_questions import validate_practice
    try:
        return validate_practice(question, target_id=question.get("target_id"))
    except (ValueError, TypeError, KeyError):
        return None


def practice_metadata_view(question):
    """practice_metadata for a caller that only reads it: the question's own validated metadata, not a copy."""
    from .learning_questions import checked_practice
    try:
        return checked_practice(question, target_id=question.get("target_id"))
    except (ValueError, TypeError, KeyError):
        return None


def question_scaffold(question):
    """Describe evidence from the actual control, with conservative legacy fallbacks."""
    mode = question.get("input_mode", question.get("response", "choice"))
    return _question_scaffold(mode, practice_metadata_view(question))


def _question_scaffold(mode, meta):
    if not isinstance(mode, str):
        return "cued"
    if mode == "choice":
        return "recognition"
    if mode in {"reorder", "multi_cloze"}:
        return "cued"
    if mode in _TEXT_MODES:
        if meta:
            if meta["task_family"] in _PARTIAL_TEXT_FAMILIES:
                return "cued"
            return meta["scaffold"]
        # Stored legacy text tasks already own the free-retrieval probe
        # contract. Only new explicit metadata may distinguish cued text;
        # reclassifying old transform kinds would postpone their existing probe.
        return "retrieval"
    # Pitch actions are specific applications of a given model, not proof of
    # independent sentence/word production. Their own grading stays unchanged.
    return "cued"


def _fingerprint(question):
    def normalized(value):
        return "".join(unicodedata.normalize("NFKC", str(value or "")).split())
    # A heard twin (a derived kind) shows its source's sentence, options and answer: one stimulus with its
    # source, for a template and a stored question alike (learning_questions.derived_stimulus).
    question = _stimulus_question(question)
    kind = question.get("kind")
    fields = (kind, question.get("input_mode", "choice"),
              normalized(question.get("prompt")), normalized(question.get("task")),
              normalized(question.get("answer")))
    if kind in {"vocab_audio_word", "vocab_reading_choice"}:
        # These share a stimulus by design; their options are the variation.
        fields = (*fields, sorted(normalized(choice) for choice in question.get("choices", ())))
    elif question.get("audio_text") and kind in _heard_stimulus_kinds():
        # Heard-meaning tasks share prompt and task: what is read aloud is the stimulus.
        # Every other kind, and a question without audio text, keeps its former digest
        # (history matching depends on it).
        fields = (*fields, normalized(question["audio_text"]))
    return sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def _stimulus_question(question):
    """The source's stimulus fields of a question of a derived kind; any other question (or an unknown twin)
    unchanged."""
    from .learning_questions import DERIVED_KINDS, derived_stimulus
    if question.get("kind") in DERIVED_KINDS:
        source = derived_stimulus(question)
        if source is not None:
            return source
    return question


def _heard_stimulus_kinds():
    """Registry kinds that need audio (LISTENING_KINDS); the heard-word task is told apart by its options."""
    from .learning_questions import LISTENING_KINDS
    return LISTENING_KINDS


def _descriptor(question):
    meta = practice_metadata_view(question)
    mode = question.get("input_mode", question.get("response", "choice"))
    scaffold = _question_scaffold(mode, meta)
    fingerprint = _fingerprint(question)
    return {"fingerprint": fingerprint, "stage": SCAFFOLDS.index(scaffold),
            "cued_text": scaffold == "cued" and isinstance(mode, str) and mode in _TEXT_MODES,
            "family": meta["task_family"] if meta else question.get("kind", ""),
            "context": meta["context_id"] if meta else "legacy:" + fingerprint}


def question_context(question):
    """The context a guided/formal question practises (author id, else its content)."""
    return _descriptor(question)["context"]


def not_relaxed(descriptor, template=None):
    """admit filter for paths that never take the relaxed tier (design 11 section 5, D4).

    A check-only trial of new content (retention_check) measures the target
    alone, so an item x ability whose only templates have unmet requirements
    is skipped there, as before R1.
    """
    return not descriptor.get("relaxed")


# Design 11 section 18, Q6: a template is servable with glosses for at most this many unmet stem-only words.
STEM_GLOSS_LIMIT = 2


def review_count(state):
    """The scheduled reviews of the unit being planned (learning_unit.review_count; design 11 section 18, Q5).

    A caller that gives no count, or an unusable one (a bool, None, a negative number), plans as for a unit
    without reviews: such paths (guides, the intro quiz, checks, diagnostics, the tutor) see level 0 only.
    """
    count = state.get("review_count")
    return count if type(count) is int and count >= 0 else 0


def _opens_later(meta, reviews):
    """Q5: the template's validated practice.opens_after_reviews is above the unit's reviews so far."""
    return meta is not None and meta.get("opens_after_reviews", 0) > reviews


def _enrolled_reader(state):
    """The caller's enrolled ids for the stem-gloss tier (Q6), read at most once; None: the tier is off.

    Only a caller that sets state["gloss_allowance"] to True and gives state["enrolled_ids"], a callable
    returning the learner's enrolled content ids, has the tier. The ids are read the first time a template
    is otherwise eligible; content without stem facts never reads them. A reader returning anything but a
    collection of ids counts every word as enrolled (nothing is glossed).
    """
    reader = state.get("enrolled_ids") if state.get("gloss_allowance") is True else None
    if not callable(reader):
        return None
    cell = []

    def enrolled():
        if not cell:
            ids = reader()
            cell.append(frozenset(x for x in ids if isinstance(x, str))
                        if isinstance(ids, (list, tuple, set, frozenset)) else None)
        return cell[0]
    return enrolled


def _stem_gloss(unmet, stem_only, raw, enrolled):
    """Q6: what a template may be served with glossed (sorted word ids and bare oov surfaces), else ().

    Its unmet requirements number 1..STEM_GLOSS_LIMIT and are all glossed stem-only words of its entry
    (TemplateFacts.stem_only), none of them a word the learner has enrolled, it is not a listening /
    hidden-transcript task (which cannot display word glosses before answering), and it is not a
    multi-gap question (a filled gap and its stem cannot be told apart). A rule, a kana or an unmarked
    word among them leaves the template to the relaxed pass as before.
    """
    from .learning_questions import LISTENING_KINDS, OOV_TOKEN_PREFIX
    if (not 1 <= len(unmet) <= STEM_GLOSS_LIMIT or not unmet <= stem_only
            or raw.get("kind") in LISTENING_KINDS
            or raw.get("requires_audio") is True
            or raw.get("audio_only") is True
            or raw.get("has_hidden_transcript") is True
            or raw.get("input_mode") == "multi_cloze" or "multi_cloze" in raw):
        return ()
    words = [cid for cid in unmet if not cid.startswith(OOV_TOKEN_PREFIX)]
    if words:
        ids = enrolled()
        if ids is None or not ids.isdisjoint(words):
            return ()
    return tuple(sorted(cid[len(OOV_TOKEN_PREFIX):] if cid.startswith(OOV_TOKEN_PREFIX) else cid
                        for cid in unmet))


def _known_set(item, state):
    """The dependency gate's known set of one selection: the caller's known_background_ids and the item itself."""
    known = state.get("known_background_ids", ())
    known = {x for x in known if isinstance(x, str)} if isinstance(known, (list, tuple, set, frozenset)) else set()
    known.add(item["id"])
    return known


def _enabled_kinds(item, ability, kinds, templates, shared):
    """The caller's kinds that the item allows for ``ability``, in the caller's order, once each."""
    from . import learning_questions as questions
    if shared:
        allowed = set(questions.question_kinds(item, ability=ability, templates=templates))
    else:
        allowed = set(questions.question_kinds(item, ability=ability))
    return list(dict.fromkeys(k for k in kinds if isinstance(k, str) and k in allowed))


def _usable_templates(item, ability, kinds, state, known, *, templates=None, shared=False):
    """The templates of item x ability that _candidate_questions considers, in its order, lazily.

    (kind, variant, raw template with its kind, requires, stem_only, practice metadata view) of every template
    of an allowed, enabled kind that is not retired, that is a template (a dict; a legacy lesson's built
    question), whose answer mode is available, whose practice metadata is valid and that is released for the
    unit's reviews (Q5). Shared by _candidate_questions and has_practice_candidate.
    """
    from . import learning_questions as questions
    enabled = _enabled_kinds(item, ability, kinds, templates, shared)
    # The provider may append independently reviewed practice templates without
    # rewriting a stored lesson or moving its original variant indices.
    if not shared:
        provider = getattr(questions, "practice_templates", None)
        templates = provider(item) if provider else item.get("question_templates")
    retired = questions.retired_practice_variants(item, templates)
    reviews = review_count(state)
    from .answer_input import available, needs_text
    non_typing = state.get("non_typing_only") is True
    for kind in enabled:
        variants = templates.get(kind, []) if isinstance(templates, dict) else None
        sound = dict(questions.sound_variants(item, kind, known)) if kind in questions.SOUND_KINDS else None
        if sound is not None and not sound:
            # No variant for this learner yet (sound_variants), or no sound task for this word at all: never
            # the bank's unknown words instead, also for a lesson without a template table (variants is None).
            continue
        numbers = (list(sound) if sound and (variants is None or variants)
                   else range(len(variants) if variants is not None else 4))
        for variant in numbers:
            if (kind, variant) in retired:
                continue
            if variants is None:
                try:
                    raw = questions.build_learning_question(item, kind, variant=variant)
                except (ValueError, KeyError, TypeError):
                    continue
            else:
                raw = sound[variant] if sound else variants[variant]
                if not isinstance(raw, dict):
                    continue
            # Filter before the dependency tiers and retrieval preference. A typed
            # variant must neither crowd out a choice nor be restored by a fallback.
            if non_typing and needs_text(raw):
                continue
            # The dependency entry is keyed by the raw template as stored.
            requires, stem_only = questions.template_facts(item, kind, raw)
            template = raw if variants is not None and not sound else None  # a raw template: its overlay row
            raw = dict(raw, kind=kind)
            if not available(dict(raw, family=item.get("family"), domain=item.get("domain"),
                                  target_id=raw.get("target_id", item.get("id"))),
                             system_japanese=state.get("system_japanese_input") is True, template=template):
                continue
            meta = practice_metadata_view(raw)   # read only here and in _descriptor
            if "practice" in raw and meta is None:
                continue  # Malformed metadata is not a legacy escape hatch.
            if _opens_later(meta, reviews):
                continue  # Q5: not yet released for this unit, so not a gap either.
            yield kind, variant, raw, requires, stem_only, meta


def has_practice_candidate(item, ability, kinds, state, *, templates=None, shared=False):
    """Whether select_practice_plan(item, ability, kinds, state, history, templates=, shared=) chooses a task.

    It returns None exactly when _candidate_questions (without ``admit``) yields nothing, and that yields
    something exactly when one usable template (_usable_templates) has a string prompt and answer: such a
    template becomes an entry of the met, fallback, early, stem-gloss or relaxed pass, and whichever of them
    is not empty yields at least one entry (a duplicate is dropped only next to the entry it duplicates). The
    history and the order do not matter for that, so this reads the templates only up to the first such one
    and ranks nothing. Read only, like the selection; a content gap is recorded only by a selection.
    """
    known = _known_set(item, state)
    return any(isinstance(raw.get("prompt"), str) and isinstance(raw.get("answer"), str)
               for _kind, _variant, raw, *_facts in _usable_templates(
                   item, ability, kinds, state, known, templates=templates, shared=shared))


def _candidate_questions(item, ability, kinds, state, admit=None, templates=None, shared=False):
    """Enabled, available, dependency-safe descriptors for one item x ability.

    Dependency gate (design 11 section 5, D3/D4): a template whose declared
    requirements (learning_questions.template_requires: reviewed background
    ids plus the question_dependencies entry) are all in the known set is a
    gated candidate. Templates declaring nothing are fallback candidates and
    are offered when no gated template qualifies, so an ability never
    starves on a bare word variant; a thin gated pass (fewer than two distinct
    stimuli, or a kind with fewer than two) is topped up with them (that kind's)
    after the gated ones, each carrying
    "top_up": True, so the learner does not repeat one task (guided paths skip
    top-ups and keep their own order). When neither pass yields anything, one
    allowed-field content_gap diagnostic is recorded and a third, relaxed pass
    (design 11 section 5, D4/D5, R1) keeps the item x ability from deadlocking:
    the templates with the fewest unmet requirements (one unmet = the 1T rule,
    else the smallest count available), each descriptor carrying
    "relaxed": <unmet count>. Selection only: evidence, assistance, snapshots
    and history are unchanged. Guided exposure paths (guides, the intro quiz)
    skip relaxed candidates and keep their own fallbacks. Nothing is served
    only when the item x ability has no usable template at all. Missing
    knowledge is not inferred from enrollment.

    Opening allowance (design 11 section 5, D8; early_rules): only when the
    caller sets state["early_allowance"] to True (the formal course path), a
    declared template whose unmet requirements are all rule lessons that may
    appear early is servable while the learner is in the opening. It is
    appended after everything the passes yield without it (met tasks and
    top-ups, or the fallbacks), carrying "early_rules": [the unmet rule ids]
    and never "relaxed"; when nothing is met it comes instead of the relaxed
    pass. Callers that do not set the flag (guides, the intro quiz, checks,
    the tutor) see the strict gate as before.

    Release by reviews (design 11 section 18, Q5): a template whose practice
    opens_after_reviews is above review_count(state) is no candidate at all:
    it yields nothing in any pass, adds nothing to the content gap and never
    enters the relaxed pass; every rule above is applied to the rest.

    Stem-gloss tier (design 11 section 18, Q6): only when the caller sets
    state["gloss_allowance"] to True and gives state["enrolled_ids"] (the
    formal course path; see _enrolled_reader), a declared template the opening
    allowance did not take, whose one or two unmet requirements are glossed
    stem-only words the learner has not enrolled (_stem_gloss), is servable
    with "stem_gloss": [word ids, bare oov surfaces] and never "relaxed". It
    is placed like the opening allowance: after everything else that pass
    yields (after the early tasks too), deduplicated by stimulus against all
    of them, and instead of the relaxed pass when nothing is met.

    Generated sound kinds (WP-K2) take their variants from sound_variants: with
    three or more known candidates their options are known words only (an
    encoded variant number); with fewer, the reading-choice kind keeps its
    bank variants (kana options) and the heard-word kind offers nothing yet
    (its options are written words; it waits for three known ones). They
    require nothing beyond their target, so the gate never removes them.

    admit: optional caller rule, admit(descriptor, template) -> bool, where
    template is the raw template (with its kind) and a relaxed descriptor
    already carries "relaxed". It runs on every descriptor before a pass is
    chosen, so a stricter caller still gets the next pass it can serve
    instead of an empty one. A content_gap is recorded only when the content
    itself has no met template, never because a caller refused one.

    shared=True: ``templates`` is practice_templates(item), already built by
    the caller for this very lesson (course_planning plans every ability of a
    lesson from one table); it is read here, never changed.
    """
    known = _known_set(item, state)
    gated, early_gated, gloss_gated, fallback, relaxed, missing = [], [], [], [], [], set()
    met_any = False
    seen = {True: set(), False: set()}
    early_allowance = state.get("early_allowance") is True
    # The opening of this known set as a planning pass counted it once (state["early_opening"]); None:
    # early_rules counts it for each template that asks.
    opening = state.get("early_opening") if type(state.get("early_opening")) is bool else None
    enrolled = _enrolled_reader(state)
    sentence_aware = callable(state.get("met_sentences"))
    for kind, variant, raw, requires, stem_only, meta in _usable_templates(
            item, ability, kinds, state, known, templates=templates, shared=shared):
        unmet = requires - known if requires is not None else frozenset()
        missing |= unmet
        if not isinstance(raw.get("prompt"), str) or not isinstance(raw.get("answer"), str):
            continue
        descriptor = _descriptor(raw)
        declared = requires is not None
        entry = {**descriptor, "kind": kind, "variant": variant,
                 "input_mode": raw.get("input_mode", "choice"),
                 "reviewed_practice": meta is not None, "fallback": not declared}
        if sentence_aware:
            entry["sentence_source"] = raw  # pass-local only, never returned in the selected plan
        if callable(state.get("word_answers")) and declared:
            entry["background_words"] = frozenset(cid for cid in requires if cid.startswith("word:"))
        early = gloss = ()
        if unmet and early_allowance:
            from .early_rules import early_rules
            early = early_rules(unmet, known, target=item, kind=kind, question=raw, opening=opening)
        if unmet and not early and enrolled is not None and stem_only:
            gloss = _stem_gloss(unmet, stem_only, raw, enrolled)
        if early:
            entry["early_rules"] = list(early)
        elif gloss:
            entry["stem_gloss"] = list(gloss)
        elif unmet:
            entry["relaxed"] = len(unmet)
        else:
            met_any = True
        if admit is not None and not admit(entry, raw):
            continue
        if unmet and not early and not gloss:
            relaxed.append(entry)
            continue
        if early or gloss:
            (early_gated if early else gloss_gated).append(entry)
            continue
        if (descriptor["fingerprint"], kind) in seen[declared]:
            continue
        seen[declared].add((descriptor["fingerprint"], kind))
        (gated if declared else fallback).append(entry)
    # Opening allowance: purely additive. The passes below are computed from the fully met
    # templates exactly as without it; a task that shows a not yet taught rule (with its
    # hint) is appended after them and never hides, replaces or precedes a task that needs
    # no hint (nor turns a requirement-free fallback into an unneeded top-up). The stem-gloss
    # tier (Q6) is additive in the same way and comes after the early tasks.
    early_extra, early_seen = [], seen[True] | seen[False]
    for entry in (*early_gated, *gloss_gated):
        if (entry["fingerprint"], entry["kind"]) not in early_seen:
            early_seen = early_seen | {(entry["fingerprint"], entry["kind"])}
            early_extra.append(entry)
    if gated or fallback:
        yield from gated
        stimuli = {candidate["fingerprint"] for candidate in gated}
        if not gated:
            yield from fallback
        else:
            # Design 11 section 5, D4: a thin pass is topped up with requirement-free
            # fallback tasks after the met ones: the whole pass when it has fewer than
            # two tasks, else each kind whose met tasks are fewer than two (so one
            # family is not pinned to a single example).
            by_kind = defaultdict(set)
            for candidate in gated:
                by_kind[candidate["kind"]].add(candidate["fingerprint"])
            thin = {kind for kind, prints in by_kind.items() if len(prints) < 2}
            yield from ({**candidate, "top_up": True} for candidate in fallback
                        if candidate["fingerprint"] not in stimuli
                        and (len(stimuli) < 2 or candidate["kind"] in thin))
        yield from early_extra
        return
    if missing and not met_any:
        from .content_gaps import record_gap
        record_gap(item["id"], ability, len(missing), _enabled_kinds(item, ability, kinds, templates, shared))
    if early_extra:
        # No fully met template: a simple rule with its hint, or a stem word with its gloss, is nearer
        # than the relaxed pass.
        yield from early_extra
        return
    if not relaxed:
        return
    # Fewest unmet first; duplicates are dropped only within that tier so a
    # lower-count copy of a stimulus is never hidden by a higher-count one.
    least = min(candidate["relaxed"] for candidate in relaxed)
    tier = set()
    for candidate in relaxed:
        if candidate["relaxed"] == least and (candidate["fingerprint"], candidate["kind"]) not in tier:
            tier.add((candidate["fingerprint"], candidate["kind"]))
            yield candidate


def practice_candidates(item, kinds, *, known_background_ids=(), system_japanese=False, availability=None,
                        admit=None, non_typing_only=False):
    """Public read-only descriptors shared by course, tutor and retention paths.

    admit: the optional caller rule of _candidate_questions (for example
    not_relaxed); None keeps every pass.

    availability: the caller's content_availability.AvailabilityView (design 08
    section 8.2). Content it does not serve (disabled/missing library,
    blocked dependency, retired) yields no candidate; None checks nothing.
    """
    if availability is not None and not availability.available(
            item["id"], {"dictionary_only": item.get("dictionary_only") is True}):
        return
    from .learning_questions import KIND_ABILITIES
    state = {"known_background_ids": known_background_ids,
             "system_japanese_input": system_japanese, "non_typing_only": non_typing_only}
    for ability in dict.fromkeys(KIND_ABILITIES[k] for k in kinds if k in KIND_ABILITIES):
        yield from _candidate_questions(item, ability, kinds, state, **({} if admit is None else {"admit": admit}))


def met_sentences(questions):
    """{sentence unit: frozenset of the stimulus fingerprints that showed it} of questions a learner has met.

    questions: question snapshots or raw templates, each with its kind, prompt and answer
    (question_sentences); anything else is skipped. The fingerprint lets select_practice_plan tell a
    candidate's own earlier exposures (repetition, ordered by its own criteria) from another question
    that showed the same sentence.
    """
    from .question_sentences import question_sentences
    met = defaultdict(set)
    for question in questions:
        if not isinstance(question, dict) or not isinstance(question.get("kind"), str):
            continue
        units = question_sentences(question["kind"], question)
        if units:
            fingerprint = _fingerprint(question)
            for unit in units:
                met[unit].add(fingerprint)
    return {unit: frozenset(prints) for unit, prints in met.items()}


def _sentence_met(candidate, met):
    """The candidate shows a sentence unit that another question of the lesson already showed."""
    from .question_sentences import question_sentences
    source = candidate.get("sentence_source")
    if source is None:
        return False
    own = candidate["fingerprint"]
    return any(met.get(unit, frozenset()) - {own} for unit in question_sentences(candidate["kind"], source))


def _repeated_audio(candidates, observations):
    """Changing the prompt or the distractors doesn't change what the learner hears.

    Only rotate when another recording is available. A word with one reading
    still gets its usual variation of choices, and old snapshots without audio
    retain the fingerprint-based ordering.
    """
    from .question_sentences import spoken_units
    if not observations or len(candidates) < 2:
        return set()
    previous = spoken_units(observations[-1]["question"].get("audio_text"))[0]
    if not previous:
        return set()
    keys = [spoken_units(c.get("sentence_source", {}).get("audio_text"))[0] for c in candidates]
    if not any(key and key != previous for key in keys):
        return set()
    return {i for i, key in enumerate(keys) if key == previous}


def _task_peer(candidate, chosen):
    """Vary a recording or prompt without switching tasks or adding support."""
    return all(candidate.get(name) == chosen.get(name) for name in (
        "kind", "stage", "input_mode", "family", "early_rules", "stem_gloss", "fallback", "top_up", "relaxed"))


def _exposed_alternatives(pool, chosen, reader):
    """Prefer a different whole sentence within the chosen short-listening task.

    An empty history is not evidence of novelty. Keep the usual ordering when
    nothing or everything matches, and never trade the task for a word drill.
    """
    if chosen["kind"] not in {"listening_comprehension", "grammar_audio_meaning"} or not callable(reader):
        return set()
    from .question_sentences import spoken_units
    keys = {i: spoken_units(c.get("sentence_source", {}).get("audio_text"))[0]
            for i, c in pool if _task_peer(c, chosen)}
    if "" in keys.values() or len(set(keys.values())) < 2:
        return set()
    exposed = reader()
    return {i for i, key in keys.items() if key in exposed}


def marked_word_form(question):
    """The same written and spoken surface, in the same direction, with an explicit target."""
    from .question_presentation import has_public_prompt
    from .question_sentences import spoken_units
    if (not has_public_prompt(question) or question.get("requires_audio") or question.get("guided")
            or not all(isinstance(question.get(k), str) and question[k].strip()
                       for k in ("prompt", "task", "answer", "input_mode"))):
        return None
    kind, mode = question.get("kind"), question.get("input_mode")
    if kind == "vocab_reading" and mode in _TEXT_MODES:
        family, scaffold = "contextual_reading", "retrieval"
    elif kind == "vocab_orthography" and mode == "choice":
        family, scaffold = "contextual_orthography", "recognition"
    else:
        return None
    meta = practice_metadata_view(question)
    if (not meta or meta.get("reviewed") is not True or meta["task_family"] != family or meta["scaffold"] != scaffold
            or len(meta["target_spans"]) != 1):
        return None
    word = meta["target_spans"][0]["quote"]
    sentence, _ = spoken_units(question.get("prompt"))
    if not sentence or sentence == spoken_units(word)[0] or question["answer"] in question["prompt"]:
        return None
    return (kind, mode, word, question["answer"], question.get("task")), sentence


def _word_sentence_peers(pool, chosen, previous, read):
    """Try another sentence only among equivalent marked tasks after an unassisted success."""
    if (not callable(read) or previous.get("retracted") or previous.get("assisted") is not False
            or type(previous.get("rating")) is not int or previous["rating"] not in (2, 3, 4)
            or any(chosen.get(k) for k in ("relaxed", "fallback", "top_up", "stem_gloss", "early_rules"))):
        return {}
    current = marked_word_form(chosen.get("sentence_source") or {})
    if not current:
        return {}
    prior = marked_word_form(previous["question"])
    if not prior or current[0] != prior[0]:
        return {}
    peers = {}
    for i, candidate in pool:
        if _task_peer(candidate, chosen):
            form = marked_word_form(candidate.get("sentence_source") or {})
            if form and form[0] == current[0]:
                peers[i] = form[1]
    if len(set(peers.values())) < 2:
        return {}
    utterances, _ = read()
    if current[1] not in utterances:
        return {}
    return {i: key in utterances or key == prior[1] for i, key in peers.items()}


def _unmatched_contexts(item, candidates, indices, reader, templates):
    """Withdraw only the extra context preference. The usual selection pool stays intact."""
    if not indices or not callable(reader):
        return indices
    from .course_line.sentence_history import transfer_utterance
    from .learning_questions import practice_templates, template_fingerprint
    utterances, seen = reader()
    # sentence_source is decorated with kind. Its hash cannot identify the stored template.
    if seen and templates is None:
        templates = practice_templates(item)
    result = set()
    for i in indices:
        candidate = candidates[i]
        raw = candidate["sentence_source"]
        key = transfer_utterance(candidate["kind"], raw)
        if not key or key in utterances:
            continue
        if seen:
            forms = templates.get(candidate["kind"], ())
            index = candidate["variant"]
            if index < len(forms) and (item["id"], template_fingerprint(forms[index])) in seen:
                continue
        result.add(i)
    return result


def _meaning_form(question):
    from .question_presentation import kana_meaning_cue
    if not kana_meaning_cue(question):
        return None
    word = question["practice"]["target_spans"][0]["quote"]
    return ("bare" if word == question["prompt"] else "context"), word


def _last_meaning_form(observations):
    """Other successful meaning choices can intervene. A break in the evidence stops the search."""
    from .question_presentation import has_public_prompt
    for row in reversed(observations):
        question = row["question"]
        choices = question.get("choices")
        if (row.get("role") != "primary" or row.get("scheduled") is not True or row.get("retracted")
                or row.get("assisted") is not False or row.get("correct") is not True
                or row.get("outcome") != "correct" or type(row.get("rating")) is not int
                or row["rating"] not in (2, 3, 4)
                or question.get("guided") or question.get("kind") != "vocab_meaning"
                or question.get("input_mode") != "choice" or not has_public_prompt(question)
                or question.get("requires_audio") or not isinstance(question.get("prompt"), str)
                or not question["prompt"].strip() or not isinstance(choices, (list, tuple)) or len(choices) < 2
                or not all(isinstance(c, str) and c.strip() for c in choices)
                or len({c.strip() for c in choices}) != len(choices)
                or not isinstance(question.get("answer"), str) or question["answer"] not in choices):
            return None
        if row["family"] == "kana_form_meaning":
            return question
        if "practice" in question and not practice_metadata_view(question):
            return None
    return None


def _alternate_meaning(pool, chosen, observations, item, templates):
    """Only compare peers of a kana meaning task already selected for review."""
    if (chosen["kind"] != "vocab_meaning" or chosen["family"] != "kana_form_meaning"
            or chosen.get("relaxed") or chosen.get("early_rules") or chosen.get("stem_gloss")):
        return set()
    source = _last_meaning_form(observations)
    form = _meaning_form(source) if source else None
    if not form:
        return set()
    direction, word = form
    current = None

    def matches(candidate, expected):
        nonlocal current
        task = candidate.get("sentence_source", {})
        target = _meaning_form(task)
        if not target or target[0] != expected:
            return False
        if target[1] == word:
            return True
        # Pool members already passed the current lesson's eligibility checks.
        # Also bind the earlier, possibly inflected, word to its active template.
        if current is None:
            from .learning_questions import matches_current_meaning
            current = matches_current_meaning(item, source, templates)
        return current and task.get("answer") == source["answer"]

    if not matches(chosen, direction):
        return set()
    other = "context" if direction == "bare" else "bare"
    return {i for i, c in pool if _task_peer(c, chosen) and matches(c, other)}


def _background_costs(candidates, reader):
    """Prefer fewer unsupported word meanings and readings, without changing eligibility.

    No tie-break when no relevant evidence exists. An undeclared template,
    early rule or gloss is not proof of a smaller vocabulary requirement.
    """
    if not callable(reader) or len(candidates) < 2:
        return {}
    declared = {i: c["background_words"] for i, c in enumerate(candidates)
                if "background_words" in c and not (c.get("relaxed") or c.get("stem_gloss") or c.get("early_rules"))}
    if len(set(declared.values())) < 2:
        return {}
    answers = reader()
    if not any(answers.get(cid) for words in declared.values() for cid in words):
        return {}
    costs = {}
    for i, words in declared.items():
        meaning = sum("understanding" not in answers.get(cid, ()) for cid in words)
        reading = sum("reading" not in answers.get(cid, ()) for cid in words)
        costs[i] = (meaning + reading, reading)
    return costs


def select_practice_plan(item, ability, kinds, state, history, *, templates=None, shared=False, avoid=None):
    """Choose one enabled, background-safe task, or None when none is available.

    History is oldest to newest, as returned by LearningStore.practice_history.
    The caller may add known_background_ids to the unit state. Missing knowledge
    is not inferred from enrollment; unknown extra targets remain excluded.
    A row is recognised as a candidate's stimulus by _fingerprint: a heard-meaning
    row needs its audio_text and a sound-kind row its choices for that.
    shared / templates: see _candidate_questions.
    avoid: a (kind, variant) not to choose while another candidate remains (the consolidation deck,
    design 12 N5: never the template of the state's most recent exposure when it has another).
    state["met_sentences"] (optional; the formal course path, course_planning.iter_question_plans): a
    callable returning met_sentences() of the questions the learner has met in this lesson (every
    ability's practice history, its other abilities' queued questions, the plans made before this one in
    the same pass). It is called at most once, and only when two or more candidates remain. One criterion
    of the order then ranks a candidate showing a sentence another question already showed after one
    showing none (one sentence per lesson): after the criteria that decide which kind of task is due
    (support, stage and recent stimulus, the coverage slot, the last two contexts, the targeted error
    family and known background on first grammar exposure), before those that only spread repetition.
    The candidates are ordered, never filtered.
    """
    state = state or {}
    candidates = list(_candidate_questions(item, ability, kinds, state, templates=templates, shared=shared))
    if not candidates:
        return None
    bank_size = len(candidates)
    observations = []
    transfer_start = 0
    for row in list(history or ())[-HISTORY_LIMIT:]:
        if not isinstance(row, dict) or not isinstance(row.get("question"), dict):
            transfer_start = len(observations)
            continue
        q = row["question"]
        if (q.get("target_id") != item["id"] or q.get("ability") != ability
                or str(q.get("revision")) != str(item["revision"])):
            transfer_start = len(observations)
            continue
        # An opened translation counts as support for future task selection.
        # Keep the saved event, grade and review schedule unchanged.
        observation = {**row, **_descriptor(q)}
        if row.get("translation_opened") is True:
            observation["assisted"] = True
        observations.append(observation)
    assessed = [r for r in observations if r.get("role") == "primary" and r.get("scheduled") is True
                and r.get("outcome") in {"correct", "incorrect", "revealed"}]
    latest = assessed[-1] if assessed else None
    support = bool(latest and (latest.get("assisted") or latest["outcome"] != "correct"))
    successes = 0
    for row in reversed(assessed):
        if row.get("assisted") or row["outcome"] != "correct" or row.get("correct") is not True:
            break
        successes += 1
    desired = max(0, latest["stage"] - 1) if support else min(2, successes)

    # A miss, reveal or assisted answer breaks the streak. Give reviewed
    # cued typing its own step when the selected ability has it. Two clean
    # successes keep the established free-recall check even without that step.
    recent_successes = assessed[-min(successes, 4):] if successes else []
    recalled = any(r["stage"] == 2 for r in recent_successes)
    cued = [c for c in candidates if c["cued_text"]]
    recovering = successes == 1 and len(assessed) > 1 and latest["stage"] < 2
    passed_cue = any(r["cued_text"] for r in recent_successes) and not recovering
    retrieval = [c for c in candidates if c["stage"] == 2 and c["input_mode"] in _TEXT_MODES]
    require_retrieval = bool(retrieval and not recalled and
                             (passed_cue or len(recent_successes) >= 2))
    awaiting_cue = bool(cued and successes and not recalled and not passed_cue and not require_retrieval)
    if require_retrieval:
        candidates = retrieval
        desired = 2
    elif awaiting_cue:
        # After succeeding on the cue, prefer a different supported stimulus
        # during recovery. If it is the only support, vary the stimulus at the
        # next check rather than repeatedly using the same cue.
        if recovering and latest["cued_text"]:
            alternatives = [c for c in candidates if c["fingerprint"] != latest["fingerprint"]]
            candidates = [c for c in alternatives if c["stage"] < 2] or alternatives or candidates
        elif recovering and latest["stage"] == 1:
            # Two adjacent recovery cycles can otherwise replay the sole typed
            # cue, even when it was just passed before the next retrieval miss.
            # Keep the level of support and the number of steps unchanged.
            passed = set()
            for row in reversed(assessed[-4:-2]):
                if (row.get("correct") is not True or row["outcome"] != "correct"
                        or row.get("assisted") is not False or row["stage"] == 2):
                    break
                if row["cued_text"]:
                    passed.add(row["fingerprint"])
            if (assessed[-2]["outcome"] == "incorrect" and assessed[-2]["stage"] == 2
                    and assessed[-2].get("assisted") is False
                    and all(c["fingerprint"] in passed for c in cued)):
                seen = {row["fingerprint"] for row in assessed[-5:]}
                candidates = [c for c in candidates if c["stage"] == 1 and c["reviewed_practice"]
                              and c["fingerprint"] not in seen
                              and not any(c.get(k) for k in ("early_rules", "stem_gloss", "relaxed", "top_up",
                                                            "fallback"))] or cued
            else:
                candidates = cued
        else:
            candidates = cued
        desired = 1
    elif cued and (support or latest is None):
        # Prefer recognition on the first encounter and after a difficult
        # cued response. If recognition is off, the local cue remains usable.
        candidates = [c for c in candidates if c["stage"] < 2]
        desired = max(desired, min(c["stage"] for c in candidates))
    support_first = (support or awaiting_cue or (cued and latest is None)
                     or (recovering and any(c["stage"] == 1 for c in candidates)))

    families = Counter(r["family"] for r in observations)
    contexts = Counter(r["context"] for r in observations)
    fingerprints = Counter(r["fingerprint"] for r in observations)
    recent_fingerprints = {r["fingerprint"] for r in observations[-3:]}
    repeated = _repeated_audio(candidates, observations) if ability == "listening" else set()
    # A multi-blank or reorder cue is not a typed cue. When there is no
    # typed step to reserve, vary equally supported practice across both
    # recovery cycles before using the task-family tie breaker.
    last_cue = None
    if (recovering and not cued and latest["stage"] == 1 and len(assessed) >= 4
            and assessed[-2]["stage"] == 2 and assessed[-2]["outcome"] == "incorrect"
            and all(r["stage"] == 1 and r.get("correct") is True and r.get("assisted") is False
                    for r in assessed[-4:-2])):
        last_cue = assessed[-4]["fingerprint"]
    recent_contexts = {r["context"] for r in observations[-2:]}
    # Once per four completions prefer an underused task family. Error followup
    # is bounded to its own slot and a changed example, not endless redrilling.
    count = state.get("attempt_count", len(observations))
    count = count if type(count) is int and count >= 0 else len(observations)
    coverage = count % 4 == 3 and not support_first and not require_retrieval
    targeted = count % 4 == 1
    errors = {r["family"] for r in assessed[-4:] if r["outcome"] == "incorrect" and not r.get("assisted")}

    # Recent evidence is deliberately bounded. Sorting every remaining tie by
    # the lowest variant would therefore recycle the first ~25 contexts forever
    # and starve later appended practice. Rotate only this final tie using the
    # existing completed-attempt count; no new progress state or queue mutation
    # is needed, and restarting a pending attempt cannot advance the rotation.
    # Shift one position after each bank-length cycle as well. Otherwise a
    # family offered only every fourth completion could remain locked to the
    # same modulo-four positions when the bank length is divisible by four.
    # Each family/control has its own ring, so other kinds' contiguous template
    # blocks do not bias its coverage slot back towards its first variant.
    buckets = defaultdict(list)
    for index, candidate in enumerate(candidates):
        buckets[candidate["family"], candidate["stage"], candidate["input_mode"]].append(index)
    rotating_rank = {}
    for indexes in buckets.values():
        rotation = (count + count // bank_size) % len(indexes)
        for position, index in enumerate(indexes):
            rotating_rank[index] = (position - rotation) % len(indexes)

    # One sentence per lesson: a candidate whose sentence the learner met in another question of the
    # lesson comes after one whose sentences are new (read lazily; nothing is read for a single candidate).
    met_reader = state.get("met_sentences")
    met = met_reader() if callable(met_reader) and len(candidates) > 1 else None
    sentence_met = ({index for index, candidate in enumerate(candidates) if _sentence_met(candidate, met)}
                    if met else set())
    # On the first grammar task of this ability, a familiar sentence or
    # supported rearrangement can avoid an extra word or rule. Never push the
    # learner into typing for that reason. Rechecks keep their usual priorities.
    first_grammar = (item.get("family") == "grammar" and not count and not observations
                     and not review_count(state))
    def direct_tap(candidate):
        return (candidate["input_mode"] in {"choice", "reorder", "multi_cloze"}
                and not any(candidate.get(flag) for flag in ("stem_gloss", "early_rules", "fallback", "relaxed")))
    prefer_direct = (first_grammar and any(c.get("stem_gloss") or c.get("early_rules") for c in candidates)
                     and any(direct_tap(candidate) for candidate in candidates))
    background = _background_costs(candidates, state.get("word_answers")) if first_grammar else {}
    unknown_cost = max(background.values(), default=(0, 0))
    # A repeated, confirmed form error may pick a third familiar word.
    # Respect the existing support level, availability and repetition guards.
    transfer = set()
    if (support or require_retrieval) and ability == "application" and state.get("transfer_attempts"):
        from .grammar_transfer import preferred
        transfer = preferred(item, candidates, observations[transfer_start:], templates, _known_set(item, state),
                             state.get("transfer_answers"), state["transfer_attempts"], heard=state.get("transfer_heard"),
                             exposures=state.get("transfer_exposures"))
    verify_in_context = bool(cued and (require_retrieval or (recalled and latest["stage"] == 2 and not coverage)))
    transfer_contexts = set()
    if verify_in_context:
        from .question_sentences import question_sentences
        transfer_contexts = {
            index for index, c in enumerate(candidates)
            if c["stage"] == 2 and c["context"] not in contexts and index not in sentence_met
            and c["family"] != "expression_recall" and question_sentences(None, c.get("sentence_source") or {})
        }
        transfer_contexts = _unmatched_contexts(item, candidates, transfer_contexts, state.get("transfer_exposures"),
                                                templates if shared else None)

    segment = None
    if (support and ability == "use" and latest["stage"] == 2 and latest is observations[-1]
            and callable(state.get("segment_attempt"))
            and any(c["family"] == "partial_segment_completion" for c in candidates)):
        from .segment_recall import preferred_segment
        segment = preferred_segment(item, latest, candidates, state["segment_attempt"], templates)

    exposed = set()
    other_form = set()

    def key(candidate, index, *, compare_words=True, compare_segment=True, compare_context=True):
        stage_gap = abs(candidate["stage"] - desired)
        recent = candidate["fingerprint"] in recent_fingerprints or index in repeated
        family_count = min(4, families[candidate["family"]])
        # After a miss, keep a suitable level of support during recovery, preferring
        # fresh stimuli before repeating a recent cued task.
        # Otherwise prefer a fresh task before repeating the same stimulus.
        needs_higher = candidate["stage"] > desired
        first = (needs_higher, recent, stage_gap) if support_first else (False, recent, 0 if coverage else stage_gap)
        return (bool(compare_context and transfer_contexts and index not in transfer_contexts),
                prefer_direct and not direct_tap(candidate), *first, index in repeated,
                compare_segment and segment is not None and
                (candidate["kind"], candidate["variant"]) != ("vocab_usage", segment),
                family_count if coverage else 0,
                candidate["context"] in recent_contexts,
                candidate["fingerprint"] == last_cue,
                bool(compare_words and transfer and index not in transfer),
                -int(targeted and candidate["family"] in errors),
                background.get(index, unknown_cost),
                index in sentence_met, index in exposed,
                bool(other_form and index not in other_form),
                family_count, min(4, contexts[candidate["context"]]),
                min(4, fingerprints[candidate["fingerprint"]]),
                # All else equal, a task without a not yet taught rule (design 11, D8) or a glossed
                # stem word (section 18, Q6) comes first.
                bool(candidate.get("early_rules") or candidate.get("stem_gloss")),
                stage_gap, rotating_rank[index])

    pool = _filter_avoid(candidates, avoid) or list(enumerate(candidates))
    index, chosen = min(pool, key=lambda pair: key(pair[1], pair[0]))
    kana_recovery = None
    if (require_retrieval and ability == "use" and successes == 2 and not transfer_contexts
            and chosen["family"] != "kana_reading_recall" and state.get("word_recovery_attempts")):
        from .segment_recall import preferred_kana_recovery
        kana_recovery = preferred_kana_recovery(
            item, observations[transfer_start:], pool, state["word_recovery_attempts"], templates if shared else None)
        if kana_recovery is not None:
            index, chosen = kana_recovery, candidates[kana_recovery]
    exposed = _exposed_alternatives(pool, chosen, state.get("exposed_audio"))
    changed_word_sentence = False
    if index in exposed:
        peers = (pair for pair in pool if _task_peer(pair[1], chosen))
        index, chosen = min(peers, key=lambda pair: key(pair[1], pair[0]))
    elif (chosen["kind"] in ("vocab_reading", "vocab_orthography") and successes
            and latest is observations[-1] and transfer_start < len(observations)):
        word_peers = _word_sentence_peers(pool, chosen, latest, state.get("word_sentence_exposures"))
        if word_peers and not all(word_peers.values()):
            exposed = {i for i, was_seen in word_peers.items() if was_seen}
            peers = (pair for pair in pool if pair[0] in word_peers)
            index, chosen = min(peers, key=lambda pair: key(pair[1], pair[0]))
            changed_word_sentence = index not in exposed
    if (state.get("alternate_meaning") is True and ability == "understanding" and item.get("family") == "word"
            and successes and latest is observations[-1] and transfer_start < len(observations)):
        other_form = _alternate_meaning(pool, chosen, observations[transfer_start:], item, templates if shared else None)
        if other_form:
            peers = (pair for pair in pool if pair[0] == index or pair[0] in other_form)
            index, chosen = min(peers, key=lambda pair: key(pair[1], pair[0]))
    plan = {name: chosen[name] for name in ("kind", "variant", "input_mode")}
    if state.get("explain_selection") is True:
        def changed_without(**criteria):
            return min(pool, key=lambda pair: key(pair[1], pair[0], **criteria))[0] != index

        if index == kana_recovery:
            plan["selection_reason"] = "kana_recovery"
        elif changed_word_sentence:
            plan["selection_reason"] = "word_sentence_change"
        elif index in other_form:
            plan["selection_reason"] = "meaning_in_context" if _meaning_form(
                chosen["sentence_source"])[0] == "context" else "meaning_alone"
        elif index in transfer and changed_without(compare_words=False):
            plan["selection_reason"] = "grammar_transfer"
        elif (segment is not None and (chosen["kind"], chosen["variant"]) == ("vocab_usage", segment)
              and changed_without(compare_segment=False)):
            plan["selection_reason"] = "segment_followup"
        elif index in transfer_contexts and changed_without(compare_context=False):
            plan["selection_reason"] = "context_retrieval"
        elif awaiting_cue and chosen["cued_text"]:
            plan["selection_reason"] = "cued_step"
        elif require_retrieval and passed_cue and chosen["stage"] == 2:
            plan["selection_reason"] = "after_cue"
    return plan


def _filter_avoid(candidates, avoid):
    """Filter candidate pairs by ``avoid``: either one (kind, variant) tuple or {"recent": set, "last": tuple}."""
    if not avoid:
        return []
    if isinstance(avoid, dict):
        recent = avoid.get("recent") or ()
        if recent:
            pool = [pair for pair in enumerate(candidates) if (pair[1]["kind"], pair[1]["variant"]) not in recent]
            if pool:
                return pool
        last = avoid.get("last")
        if last is not None:
            return [pair for pair in enumerate(candidates) if (pair[1]["kind"], pair[1]["variant"]) != last]
        return []
    return [pair for pair in enumerate(candidates) if (pair[1]["kind"], pair[1]["variant"]) != avoid]


def validate_practice_guide(content_id, revision, checkpoint, *, item=None, validate_result=True, judged_now=False,
                            allow_archived_template=False):
    """Check the new generic frozen guide extension; leave legacy guides alone.

    judged_now: the checkpoint's guide_correct was given in the write being checked (then, and only
    then, it must agree with the judge).
    allow_archived_template: for an already completed (stage='done') historical checkpoint loaded from
    backup, keep all structural/draft checks while allowing the frozen guide snapshot to differ from
    later content-pack template revisions.
    """
    q = checkpoint.get("guide_question")
    sequence = checkpoint.get("guide_sequence")
    source_item = checkpoint.get("guide_source_item")
    if source_item is not None:
        if (not isinstance(source_item, dict) or source_item.get("id") != content_id
                or source_item.get("revision") != revision
                or any(key in source_item for key in ("units", "checkpoint", "stage", "introduction_id",
                                                       "due_at_utc", "retrieval_at_utc", "introduced_at_utc"))):
            raise ValueError("Invalid frozen guide source")
        item = source_item
    if sequence is not None:
        index = checkpoint.get("guide_index")
        completed = checkpoint.get("guide_completed_ids")
        if (not isinstance(sequence, list) or len(sequence) != 2
                or any(not isinstance(value, dict) for value in sequence)
                or type(index) is not int or index not in (0, 1)
                or not isinstance(completed, list)
                or any(not isinstance(value, str) for value in completed)
                or q != sequence[index]):
            raise ValueError("Invalid practice guide sequence")
        ids = [value.get("id") for value in sequence]
        if (any(not isinstance(value, str) for value in ids) or len(set(ids)) != 2
                or completed not in (ids[:index], ids if index == 1 else ids[:index])):
            raise ValueError("Invalid completed practice guides")
        for value in sequence:
            validate_practice_guide(content_id, revision, {"guide_question": value,
                **({"guide_source_item": source_item} if source_item is not None else {})}, item=item,
                allow_archived_template=allow_archived_template)
        sources = [value.get("practice_source", {}).get("item_fingerprint") for value in sequence]
        if sources[0] != sources[1]:
            raise ValueError("Practice guides belong to different lesson sources")
        if sequence[0]["practice"]["context_id"] == sequence[1]["practice"]["context_id"]:
            raise ValueError("Practice guides require different contexts")
    if not isinstance(q, dict) or "practice" not in q:
        if sequence is not None or source_item is not None or isinstance(q, dict) and "practice_source" in q:
            raise ValueError("Practice sequence lacks reviewed guides")
        return
    from .learning_questions import KIND_ABILITIES
    if (practice_metadata(q) is None or q.get("target_id") != content_id
            or q.get("revision") != revision or q.get("guided") is not True
            or q.get("evidence_mode") != "exposure_only"
            or not isinstance(q.get("kind"), str) or q["kind"] not in KIND_ABILITIES
            or q.get("ability") != KIND_ABILITIES[q["kind"]]
            or not isinstance(q.get("prompt"), str) or not isinstance(q.get("answer"), str)
            or not isinstance(q.get("input_mode"), str)
            or q["input_mode"] not in {"choice", "text", "reorder", "multi_cloze"}):
        raise ValueError("Invalid frozen practice guide")
    if item is not None and sequence is None and not allow_archived_template:
        from .learning_questions import build_learning_question
        variant = q.get("variant")
        if type(variant) is not int or variant < 0:
            raise ValueError("Invalid practice guide variant")
        try:
            if "practice_source" in q:
                from .learning_questions import rebuild_practice_question
                expected = rebuild_practice_question(q, item)
            else:
                expected = build_learning_question(item, q["kind"], variant=variant, guided=True)
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError("Practice guide is not in the reviewed lesson") from exc
        if q != expected:
            raise ValueError("Practice guide differs from its reviewed template")
    mode = q["input_mode"]
    choices = q.get("choices", [])
    if not isinstance(choices, list) or any(not isinstance(x, str) for x in choices):
        raise ValueError("Invalid practice guide choices")
    if mode == "choice" and q["answer"] not in choices:
        raise ValueError("Practice guide answer is absent")
    draft = checkpoint.get("guide_draft", {})
    from .multi_cloze import validate_snapshot, validate_draft
    validate_snapshot(q)
    validate_draft(q, draft)
    if not isinstance(draft, dict) or not isinstance(draft.get("answer", ""), str):
        raise ValueError("Invalid practice guide draft")
    if "kana_script" in draft and (mode not in ("text", "typing", "free_text")
                                   or draft["kana_script"] not in ("hiragana", "katakana")):
        raise ValueError("Invalid practice guide kana script")
    if "demonstration_open" in draft and type(draft["demonstration_open"]) is not bool:
        raise ValueError("Invalid practice guide demonstration state")
    if len(draft.get("answer", "")) > 10000:
        raise ValueError("Practice guide draft is too long")
    if mode == "choice" and draft.get("answer") and draft["answer"] not in choices:
        raise ValueError("Invalid practice guide selection")
    if mode == "reorder":
        used, parts = draft.get("used", []), draft.get("parts", [])
        if (not isinstance(used, list) or not isinstance(parts, list)
                or any(type(i) is not int or i < 0 or i >= len(choices) for i in used)
                or len(set(used)) != len(used) or parts != [choices[i] for i in used]
                or draft.get("answer", "") != "".join(parts)):
            raise ValueError("Invalid practice guide word order")
    if checkpoint.get("guide_answer") is not None:
        if (not isinstance(checkpoint["guide_answer"], str)
                or "answer" in draft and checkpoint["guide_answer"] != draft["answer"]):
            raise ValueError("Practice guide answer and draft differ")
    if "guide_correct" in checkpoint:
        if type(checkpoint["guide_correct"]) is not bool:
            raise ValueError("Invalid practice guide result")
        if validate_result:
            answer = checkpoint.get("guide_answer")
            if checkpoint["guide_correct"] and not (isinstance(answer, str) and answer.strip()):
                raise ValueError("Practice guide result disagrees with its answer")
        if validate_result and judged_now:
            # Only a verdict given in this very write is checked against the judge, with the answer
            # policy current now. A stored verdict is never judged again (design 03): the judge
            # (reading forms since 2026-11-18, the typed-answer rules) and the answer overlay may have
            # changed since it was given, and the verdict stays what it was.
            from .learning_questions import grade_learning_answer
            judged = answer is not None and grade_learning_answer(q, answer).get("status") == "correct"
            if checkpoint["guide_correct"] != judged:
                raise ValueError("Practice guide result disagrees with its answer")


def guided_practice_sequence(item, kinds, *, known_background_ids=(), system_japanese=False, non_typing_only=False):
    """Two reviewed examples for one introduction, not two scheduled reviews."""
    from .learning_questions import KIND_ABILITIES, LISTENING_KINDS, build_learning_question
    choices = []
    for ability in item.get("abilities", ()):
        allowed = [kind for kind in kinds if isinstance(kind, str)
                   and KIND_ABILITIES.get(kind) == ability and kind not in LISTENING_KINDS]
        for candidate in _candidate_questions(item, ability, allowed,
                                               {"known_background_ids": known_background_ids,
                                                "non_typing_only": non_typing_only,
                                                "system_japanese_input": system_japanese is True}):
            # Guided exposure never shows unmet material (relaxed is for
            # formal selection only; design 11 section 5, D4) and keeps its
            # order without the formal top-up of a thin gated pass. Its state
            # sets neither allowance, so no early or stem-gloss task comes here.
            if candidate["reviewed_practice"] and not candidate.get("relaxed") and not candidate.get("top_up"):
                choices.append(candidate)
    choices.sort(key=lambda candidate: (candidate["stage"], candidate["variant"]))
    if not choices:
        return []
    first = choices[0]
    remaining = [candidate for candidate in choices if candidate["context"] != first["context"]]
    if not remaining:
        return []
    # Prefer a changed operation with less help, using another actual context.
    second = min(remaining, key=lambda candidate: (
        candidate["stage"] <= first["stage"],
        candidate["family"] == first["family"], candidate["stage"], candidate["variant"]))
    return [build_learning_question(item, candidate["kind"], variant=candidate["variant"], guided=True)
            for candidate in (first, second)]

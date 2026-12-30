"""Deterministic, inspectable local vocabulary and grammar questions.

Question snapshots contain separate stimulus and answer fields. This module does
not schedule cards and does not write learner data. Unsupported free responses
are unresolved, not confidently marked wrong by a string mismatch.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import pickle
import random
import re
import sys
import threading
from typing import NamedTuple
import unicodedata

from .content_caches import content_cache, register as register_content_cache
from .content_pack import (load_namespace, QUESTION_DEPENDENCIES, DEPENDENCY_ID_FIELDS, LayeredNamespace, ShardedNamespace,
                           validate_question_dependency_requirements)
from .learning_content import get_learning_item
from . import cjk_forms, kana_orthography
from . import pitch_practice
from . import multi_cloze
from . import reading_form_answers
from . import shared_tables
from .answer_policy import overlay as answer_overlay, source as answer_source
from .answer_policy.numbers import fold_numbers

_CONTENT = load_namespace("learning_questions", {})
_PRACTICE = load_namespace("varied_practice", {})
_SOUND_MIX = load_namespace("word_sound_mix", {})
# Reviewed Chinese-free context choice; its own namespace keeps the size of
# varied_practice and every existing template position unchanged.
_CONTEXT_CHOICE = load_namespace("context_choice", {})
# Optional per-template dependency sets keyed by raw template sha256.
# Absent in demo builds and in packs built before dependency support.
_DEPENDENCIES = load_namespace(QUESTION_DEPENDENCIES, {})
_SHARDED_PRACTICE = (ShardedNamespace, LayeredNamespace)


@content_cache
@lru_cache(maxsize=1)
def _bundled_retirements():
    from .content_pack import bundled_inventory_source
    if source := bundled_inventory_source():
        return _PRACTICE.indexed_object("template_retirements", source[0].resolve().with_name("retirements.idx"))
    return _PRACTICE.get("template_retirements", {})


def practice_retirements():
    # Library overlays, unsharded packs and callers injecting their own
    # templates retain their ordinary merge and validation behaviour.
    if isinstance(_PRACTICE, ShardedNamespace):
        return _bundled_retirements()
    return _PRACTICE.get("template_retirements", {})


# An out-of-vocabulary surface counts as one unknown item. The token holds a
# NUL so that no content id (and therefore no known set) can ever contain it.
OOV_TOKEN_PREFIX = "\x00oov:"
# Optional reviewed practice keys that pace and group a template. Like every practice
# key they are part of the template's fingerprint, so they are set when a template is written, never added later.
# opens_after_reviews: the scheduled reviews its item x ability needs before the template is offered (absent: 0).
# scenario_id: the life scene the question is set in, an id of the optional question_scenarios namespace.
PRACTICE_PACING_KEYS = ("opens_after_reviews", "scenario_id")
MAX_OPENS_AFTER_REVIEWS = 40
_SCENARIO_ID = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
from . import word_sound_questions as sound_questions
from .question_kinds import REGISTRY as KIND_REGISTRY
from .question_kinds import vocab_choice as _vocab_choice
from .question_kinds import vocab_sound as _vocab_sound

# Kind tables are derived from the question-kind registry (question_kinds/builtin);
# names, values and order are unchanged and pinned by test_question_kind_registry.
AUDIO_WORD_KIND = sound_questions.AUDIO_WORD
READING_CHOICE_KIND = sound_questions.READING_CHOICE
SENTENCE_READING_KIND = KIND_REGISTRY.by_template_source("sentence_review_only")[0]
SOUND_KINDS = KIND_REGISTRY.by_template_source("sound")
# Kinds whose templates a provider derives from lesson fields alone, so they
# also exist for lessons without reviewed templates (today: SOUND_KINDS).
_GENERATED_KINDS = KIND_REGISTRY.generated()
# {derived kind: source kind}: a variant is its source variant plus audio_text (question_kinds/
# grammar_audio_meaning). Content tools leave these kinds out: their texts and facts are the source's.
DERIVED_KINDS = KIND_REGISTRY.derived()
CONTEXT_CHOICE_KIND = KIND_REGISTRY.by_template_source("context_choice")[0]
# Practice and Tutor only: a retention check prefers choices, so these would
# silently replace what a check measures.
PRACTICE_ONLY_KINDS = KIND_REGISTRY.practice_only()
AUTHORED_WORD_KINDS = KIND_REGISTRY.by_family("word", template_source="authored")
WORD_KINDS = KIND_REGISTRY.by_family("word")
GRAMMAR_KINDS = KIND_REGISTRY.by_family("grammar")
PRONUNCIATION_KINDS = KIND_REGISTRY.by_family("pronunciation")
KIND_LABELS = KIND_REGISTRY.labels()
EXPERIMENTAL_KINDS = KIND_REGISTRY.experimental()
# Heard-meaning tasks stay opt-in. The heard-word task is on by default but still
# needs a working voice, which the UI checks through audio_ready_kinds.
OPT_IN_LISTENING_KINDS = KIND_REGISTRY.opt_in_listening()
LISTENING_KINDS = KIND_REGISTRY.listening()
WORD_LISTENING_KINDS = frozenset(WORD_KINDS).intersection(LISTENING_KINDS)
TEXT_KINDS = KIND_REGISTRY.text()
DEFAULT_KINDS = KIND_REGISTRY.default_kinds()
SOUND_PREFERENCE_VERSION = "sound_kinds_version"
# Kinds a saved list may not have known about, by the version that added them.
KINDS_ADDED_AT = KIND_REGISTRY.added_at()
PREFERENCE_VERSION = max(KINDS_ADDED_AT)
KIND_ABILITIES = KIND_REGISTRY.abilities()
# Cross-family snapshot rules restated as registry spec flags (question_kinds/
# builtin); their former literal values are pinned by test_question_kind_registry.
SAFE_SUPPORT_KINDS = KIND_REGISTRY.safe_support()
BACKGROUND_SUPPORT_KINDS = KIND_REGISTRY.background_support()
ORDER_TRANSLATION_SOURCES = KIND_REGISTRY.order_translation_sources()
DICTIONARY_LESSON_KINDS = KIND_REGISTRY.dictionary_lesson()
READS_WRITTEN_FORM_KINDS = KIND_REGISTRY.reads_written_form()


def stored_enabled_kinds(raw):
    """Project the existing reading switch only at the preference boundary."""
    # Never migrate an orphan internal name into permission for either task.
    saved = raw.get("enabled") if isinstance(raw, dict) else None
    if isinstance(saved, list) and SENTENCE_READING_KIND in saved:
        raw = dict(raw, enabled=[k for k in saved if k != SENTENCE_READING_KIND])
        if READING_CHOICE_KIND not in saved:
            return raw["enabled"]
    enabled = _saved_kinds(raw)
    if isinstance(enabled, list) and all(isinstance(k, str) for k in enabled) and READING_CHOICE_KIND in enabled:
        return [*enabled, SENTENCE_READING_KIND]
    return enabled


def _saved_kinds(raw):
    """Enabled kinds from the saved setting, before any device capability check.

    A list saved before a kind existed gains it once: leaving it out then was
    not a choice. Saving the settings page records the current version, so
    switching a kind off afterwards stays off. An opt-in listening kind starts
    off, so it joins only a list that already holds another opt-in listening
    kind in that older version. The switches are now independent. Nothing is
    switched on that the learner left off. An empty list was a choice to
    practise nothing, and a malformed value stays malformed for its caller to
    refuse. Reading never writes the setting.
    """
    if not isinstance(raw, dict):
        return []
    if "enabled" not in raw:
        return list(DEFAULT_KINDS)
    enabled = raw["enabled"]
    saved = raw.get(SOUND_PREFERENCE_VERSION)
    saved = saved if type(saved) is int else 0
    if not isinstance(enabled, list) or not enabled or saved >= PREFERENCE_VERSION:
        return enabled
    listening = any(kind in OPT_IN_LISTENING_KINDS for kind in enabled if isinstance(kind, str))
    added = [kind for version, kinds in sorted(KINDS_ADDED_AT.items()) if version > saved for kind in kinds
             if listening or kind not in OPT_IN_LISTENING_KINDS]
    if "pronunciation_application" not in enabled or not any(k in LISTENING_KINDS for k in enabled if isinstance(k, str)):
        added = [k for k in added if k != "pronunciation_listen"]
    return list(dict.fromkeys([*enabled, *added]))


def audio_ready_kinds(kinds, audio_ready):
    """Filter out kinds that require a Japanese voice when none is ready."""
    return [kind for kind in kinds if audio_ready or not isinstance(kind, str) or kind not in LISTENING_KINDS]


def missing_listening_audio(question):
    """A frozen listening question cannot become a reading task when its recording is missing."""
    if not (question.get("kind") in LISTENING_KINDS or question.get("requires_audio") or question.get("audio_only")):
        return False
    text = question.get("audio_text")
    return not isinstance(text, str) or not text.strip()


def learning_order_translation_source(question):
    """Resolve an answer-only reference from a locally defined sentence field.

    This does not establish that model-authored Japanese is semantically sound.
    It only binds the reference to the actual stimulus or completed answer,
    without trusting another model-provided source or display-safety flag.
    Fragments, ambiguous blanks, mixed instructions and hidden audio stay out.
    """
    if not isinstance(question, dict):
        return None
    kind = question.get("kind")
    if (kind in LISTENING_KINDS or question.get("requires_audio")
            or question.get("audio_only") or question.get("has_hidden_transcript")):
        return None
    field = "prompt"
    # Each kind's sentence source is its spec's order_translation_source.
    source = ORDER_TRANSLATION_SOURCES.get(kind)
    if multi_cloze.is_cloze_question(question):
        text = multi_cloze.answer_label(question)
        field = "answer"
    elif source == "gap":
        prompt, answer = question.get("prompt"), question.get("answer")
        if not isinstance(prompt, str) or not isinstance(answer, str) or prompt.count("（　）") != 1:
            return None
        text = prompt.replace("（　）", answer)
    elif source == "answer":
        # The stimulus may deliberately be wrong or contain only shuffled
        # pieces. A complete canonical answer is the only useful source here.
        field, text = "answer", question.get("answer")
    elif source == "prompt":
        text = question.get("prompt")
    else:
        return None
    roles = question.get("text_roles")
    if isinstance(roles, dict) and roles.get(field) == "ui":
        return None
    # This deliberately conservative shape check does not guess a sentence
    # from a bare word or split a composite instruction/quotation. Such cases
    # retain their ordinary answer and may simply leave this extension null.
    if (not isinstance(text, str) or not re.search(r"[ぁ-ゖァ-ヶ]", text)
            or not text.rstrip().rstrip("」』\"'").endswith(("。", "！", "？", "!", "?"))
            or re.search(r"[A-Za-z_＿□■◯○{}<>→⇒：:\n\r]|[（(\[【]\s*[）)\]】]|\.\.\.|…", text)
            or any(part in text for part in ("选择", "写出", "请用", "改成", "的意思", "怎么读"))):
        return None
    return text


def _item(value, item=None, *, copy=True):
    result = item or (value if isinstance(value, dict) else get_learning_item(value))
    if not result:
        raise ValueError(f"Unknown learning item: {value}")
    return deepcopy(result) if copy else result


def validate_practice(raw, *, target_id=None):
    """Validate presentation/planning facts; this is not an authorship grant.

    Spans always address the public prompt (a completion marks its visible
    gap). Source anchors and authoring decisions remain in the content pack.
    A reviewed flag alone cannot attach an extension to a changed lesson.
    Returns a copy of the metadata (checked_practice: the same checks, the metadata itself).
    """
    value = checked_practice(raw, target_id=target_id)
    return None if value is None else deepcopy(value)


def checked_practice(raw, *, target_id=None):
    """validate_practice without the copy: the template's own metadata, for a caller that only reads it.

    The metadata of a template in a shared table is checked once per prompt, control and target (it is
    read-only, so its verdict cannot change); any other metadata is checked at every call.
    """
    value = raw.get("practice")
    if value is None:
        return None
    facts = _SHARED_FACTS.get(id(value))
    key = (raw.get("prompt", ""), raw.get("input_mode", "choice"), target_id)
    if facts is None or facts[0] is not value or not all(type(part) in (str, type(None)) for part in key):
        return _checked_practice(raw, value, target_id)
    verdict = facts[1].get(key)
    if verdict is None:
        try:
            _checked_practice(raw, value, target_id)
            verdict = facts[1][key] = (True, None)
        except ValueError as error:
            verdict = facts[1][key] = (False, error.args)
    if not verdict[0]:
        raise ValueError(*verdict[1])
    return value


def _checked_practice(raw, value, target_id):
    required = {"schema_version", "task_family", "context_id", "scaffold",
                "target_spans", "background_ids", "reviewed"}
    if (not isinstance(value, dict) or not required <= set(value)
            or set(value) - required - {"example_id", "coverage_scope", "assessed_ids", *PRACTICE_PACING_KEYS}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or value["reviewed"] is not True):
        raise ValueError("Unsupported reviewed practice metadata")
    if "opens_after_reviews" in value and (type(value["opens_after_reviews"]) is not int
                                           or not 0 <= value["opens_after_reviews"] <= MAX_OPENS_AFTER_REVIEWS):
        raise ValueError("Invalid practice release level")
    if "scenario_id" in value and (not isinstance(value["scenario_id"], str)
                                   or not _SCENARIO_ID.fullmatch(value["scenario_id"])):
        raise ValueError("Invalid practice scenario")
    for name in ("task_family", "context_id", "example_id"):
        if name in value and (not isinstance(value[name], str) or not value[name]
                              or len(value[name]) > 256):
            raise ValueError("Invalid practice identity")
    if value["scaffold"] not in {"recognition", "cued", "retrieval"}:
        raise ValueError("Invalid practice scaffold")
    mode = raw.get("input_mode", "choice")
    if ((mode == "choice" and value["scaffold"] != "recognition")
            or (mode in {"reorder", "multi_cloze"} and value["scaffold"] != "cued")
            or (mode == "text" and value["scaffold"] == "recognition")):
        raise ValueError("Practice scaffold disagrees with response control")
    backgrounds = value["background_ids"]
    if (not isinstance(backgrounds, list) or len(backgrounds) > 40
            or any(not isinstance(cid, str) or not cid or len(cid) > 1024
                   or cid == target_id for cid in backgrounds)
            or len(set(backgrounds)) != len(backgrounds)):
        raise ValueError("Invalid practice background targets")
    if "coverage_scope" in value or "assessed_ids" in value:
        assessed = value.get("assessed_ids")
        if (value.get("coverage_scope") not in {"focused", "cumulative"}
                or not isinstance(assessed, list) or not 1 <= len(assessed) <= 8
                or any(not isinstance(cid, str) or not cid or len(cid) > 1024 for cid in assessed)
                or len(set(assessed)) != len(assessed)
                or target_id is not None and (target_id not in assessed
                    or not set(assessed) <= {target_id, *backgrounds})
                or value["coverage_scope"] == "focused" and len(assessed) != 1
                or value["coverage_scope"] == "cumulative" and len(assessed) < 2):
            raise ValueError("Invalid reviewed coverage scope")
    spans, prompt = value["target_spans"], raw.get("prompt", "")
    if not isinstance(spans, list) or not 1 <= len(spans) <= 20 or not isinstance(prompt, str):
        raise ValueError("Practice needs explicit public target spans")
    for span in spans:
        if (not isinstance(span, dict) or set(span) != {"start", "end", "quote"}
                or type(span["start"]) is not int or type(span["end"]) is not int
                or not 0 <= span["start"] < span["end"] <= len(prompt)
                or prompt[span["start"]:span["end"]] != span["quote"]):
            raise ValueError("Practice target span does not match its prompt")
    return value


def _practice_binding(item, source=None, *, transient=False):
    from .material_review import item_fingerprint
    source = _PRACTICE if source is None else source
    if item.get("ai_generated") or source.get("schema_version") != 1:
        return None
    if transient and isinstance(source, _SHARDED_PRACTICE):
        extension = source.read_item_once(item.get("id"))
    else:
        extension = source.get("items", {}).get(item.get("id"), {})
    if not isinstance(extension, dict) or not extension:
        return None
    identity = item_fingerprint(item)
    if extension.get("item_fingerprint") == identity:
        return extension
    old = extension.get("history", {}).get(identity)
    return old if isinstance(old, dict) and old.get("item_fingerprint") == identity else None


def _template_fingerprint(raw):
    facts = _SHARED_FACTS.get(id(raw))
    if facts is not None and facts[0] is raw:
        # A template of a shared table: read-only, so its fingerprint is computed once.
        if facts[1] is None:
            facts[1] = _fingerprint_of(raw)
        return facts[1]
    return _fingerprint_of(raw)


def _fingerprint_of(raw):
    return hashlib.sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def template_fingerprint(raw):
    """The raw template's sha256: the key of retirements and question_dependencies."""
    return _template_fingerprint(raw)


def source_template(kind, raw):
    """The stored template shared by dependency and reading annotations."""
    if kind in DERIVED_KINDS and isinstance(raw, dict):
        return DERIVED_KINDS[kind], _derived_source(raw)
    return kind, raw


def dependency_fingerprint(kind, raw):
    """(kind, sha256) under which question_dependencies declares raw asked as kind: its own, except that a heard
    twin (a derived kind) is declared by its stored source (template_facts reads the same entry)."""
    kind, raw = source_template(kind, raw)
    return kind, _template_fingerprint(raw)


def derived_templates(item):
    """{derived kind: variants} of one lesson, as practice_templates lists them (each derived kind's own
    template provider; a kind without variants is absent). For readers that build the other kinds themselves."""
    result = {}
    for kind in DERIVED_KINDS:
        variants = _provided_templates(item, KIND_REGISTRY.get(kind))
        if variants:
            result[kind] = variants
    return result


def _namespace_covers(content_id):
    """The v1 question_dependencies namespace has an entry for this item."""
    return (isinstance(content_id, str) and _DEPENDENCIES.get("schema_version") == 1
            and isinstance(_DEPENDENCIES.get("items", {}).get(content_id), dict))


def _dependency_requirements(content_id, kind, raw):
    """The validated question_dependencies requirements of one raw template, or None when absent.

    A malformed entry is an invalid pack (ValueError), never a silent pass.
    """
    if not isinstance(content_id, str) or _DEPENDENCIES.get("schema_version") != 1:
        return None
    entry = _DEPENDENCIES.get("items", {}).get(content_id)
    templates = entry.get(kind) if isinstance(entry, dict) else None
    if not isinstance(templates, dict):
        return None
    try:
        requirements = templates.get(_template_fingerprint(raw))
    except (TypeError, ValueError):
        return None  # A built legacy question, not a stored raw template.
    if requirements is None:
        return None
    return validate_question_dependency_requirements(requirements, target_id=content_id)


def _requirement_ids(requirements):
    """The required ids of one entry: its word, grammar and kana ids and an opaque token per oov surface."""
    ids = {cid for field in DEPENDENCY_ID_FIELDS for cid in requirements.get(field, ())}
    ids.update(OOV_TOKEN_PREFIX + surface for surface in requirements.get("oov", ()))
    return ids


def _stem_only_ids(requirements):
    """The entry's glossed stem-only words in the form _requirement_ids gives them."""
    return frozenset((*requirements.get("stem_words", ()),
                      *(OOV_TOKEN_PREFIX + surface for surface in requirements.get("stem_oov", ()))))


class TemplateFacts(NamedTuple):
    """What the question gate reads of one raw template: template_requires, and the members of it that the
    template shows only in its stem and glosses there (question_dependencies stem_words / stem_oov; empty
    without them, for sound kinds and for undeclared templates)."""
    requires: frozenset | None
    stem_only: frozenset


_NO_FACTS = frozenset()


def template_facts(item, kind, raw):
    """TemplateFacts of one raw template: its dependency entry is found and validated once for both."""
    content_id = item.get("id") if isinstance(item, dict) else None
    if kind in DERIVED_KINDS and isinstance(raw, dict):
        # A heard twin's facts are its source template's: the dependency entry is keyed by the stored source.
        return template_facts(item, DERIVED_KINDS[kind], _derived_source(raw))
    if kind in SOUND_KINDS:
        # Generated sound tasks need only their target: the options are other
        # written forms or kana, and with a known set they are drawn from known
        # words (sound_variants). They are declared (and always met) wherever
        # the pack's namespace covers the item, else undeclared as before.
        return TemplateFacts(frozenset() if _namespace_covers(content_id) else None, _NO_FACTS)
    requirements = _dependency_requirements(content_id, kind, raw) if isinstance(raw, dict) else None
    practice = raw.get("practice") if isinstance(raw, dict) else None
    background = practice.get("background_ids") if isinstance(practice, dict) else None
    if (requirements is None and not isinstance(background, list)
            and kind == _vocab_choice.AUDIO_MEANING_KIND
            and _vocab_choice.is_derived_audio_meaning(item, raw)):
        # Bare-word derived heard-meaning tasks need only the target word's own reading and meaning.
        return TemplateFacts(frozenset() if _namespace_covers(content_id) else None, _NO_FACTS)
    if requirements is None and not isinstance(background, list):
        return TemplateFacts(None, _NO_FACTS)
    result = _requirement_ids(requirements) if requirements is not None else set()
    if isinstance(background, list):
        result.update(cid for cid in background if isinstance(cid, str))
    result.discard(content_id)
    stem = _stem_only_ids(requirements) if requirements else _NO_FACTS
    return TemplateFacts(frozenset(result), stem)


def template_requires(item, kind, raw):
    """Content a raw template needs besides its target, or None when undeclared.

    The union of the template's reviewed practice.background_ids and its
    question_dependencies entry; "oov" surfaces
    become opaque tokens that no known set contains, so they stay unknown. The
    target item is never required. None means nothing is declared: such a
    template is a fallback question (eligible only when no declared template
    is), not a gated one. Selection only: snapshots and history are unchanged.
    """
    return template_facts(item, kind, raw).requires


def question_template(item, question, *, apply_review=True):
    """(lesson, raw template) of a built question, located by kind and variant; None without one.

    A frozen reviewed task (practice_source) is matched by its template
    sha256; legacy builder questions have no template.
    """
    target = _item(item)
    if apply_review:
        from .material_review import reviewed_item
        target = reviewed_item(target)
    kind, variant = question.get("kind"), question.get("variant")
    if (kind == SENTENCE_READING_KIND and question.get("enrolled_revision")
            and target.get("revision") != question.get("revision")):
        from .course_practice_source import for_assessment
        target = for_assessment(target, question)
    templates = practice_templates(target)
    variants = templates.get(kind) if isinstance(templates, dict) else None
    if not isinstance(variants, list) or not variants or type(variant) is not int or variant < 0:
        return None
    if kind == SENTENCE_READING_KIND and "practice_source" not in question:
        return None
    if "practice_source" in question:
        source = question["practice_source"]
        if not isinstance(source, dict) or not isinstance(source.get("template_sha256"), str):
            return None
        # The ordinal can now name a different sentence. A missing frozen
        # template cannot borrow that sentence's dependencies or readings.
        raw = next((candidate for candidate in variants
                    if _template_fingerprint(candidate) == source["template_sha256"]), None)
        if raw is None:
            return None
        if kind == SENTENCE_READING_KIND and not _same_sentence(question, target, raw):
            return None
    else:
        try:
            raw = variant_template(target, kind, variant, templates)
        except (ValueError, KeyError, TypeError):
            return None
    return target, raw


def question_requires(item, question, *, apply_review=True):
    """template_requires for a built question; legacy builder questions without templates declare nothing."""
    located = question_template(item, question, apply_review=apply_review)
    return None if located is None else template_requires(located[0], question.get("kind"), located[1])


def template_background_ids(item, kind, raw):
    """Lesson ids (word/grammar/pronunciation) a raw template needs besides its target.

    Combines authored practice.background_ids with derived word/grammar entries
    from question_dependencies (excluding kana ids and opaque oov tokens). Used
    by callers that check lesson-level background readiness or content impact
    when practice.background_ids carries only authored needs and assessed_ids.
    """
    requires = template_requires(item, kind, raw)
    if requires is None:
        return frozenset()
    return frozenset(cid for cid in requires
                     if not cid.startswith("kana:") and not cid.startswith(OOV_TOKEN_PREFIX))


def question_background_ids(item, question, *, apply_review=True):
    """template_background_ids for a built question (falling back to practice.background_ids)."""
    target_id = (item.get("id") if isinstance(item, dict)
                 else (question.get("target_id") if isinstance(question, dict) else None))
    located = question_template(item, question, apply_review=apply_review) if isinstance(item, dict) else None
    if located is not None:
        return template_background_ids(located[0], question.get("kind"), located[1])
    practice = question.get("practice") if isinstance(question, dict) else None
    background = practice.get("background_ids") if isinstance(practice, dict) else None
    if isinstance(background, list):
        return frozenset(cid for cid in background if isinstance(cid, str) and cid != target_id)
    return frozenset()


def _valid_retired_fingerprints(values):
    return isinstance(values, list) and all(
        isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None for value in values)


def retired_practice_variants(item, templates):
    """Future selection exclusions, bound to exact lesson and raw template.

    Retirements pinned to this lesson fingerprint are exclusions. Historical
    matches are tracked separately because the current lesson may reintroduce
    an unchanged template as an active task.
    """
    from .material_review import item_fingerprint
    if item.get('ai_generated') or not isinstance(templates, dict):
        return frozenset()
    result = set(_cognate_mapping_variants(item, templates))
    # A homograph's other attested reading is not a new distractor.
    # Check the assessed headword, not the whole prompt. Frozen choices stay intact.
    for n, raw in enumerate(templates.get(SENTENCE_READING_KIND, ())):
        if sound_questions.ambiguous_sound_choices(
                READING_CHOICE_KIND, dict(raw, prompt=item["title"]), _word_pool(), for_selection=True):
            result.add((SENTENCE_READING_KIND, n))
    if item.get("domain") == "pronunciation":
        from .sound_lessons import superseded
        result.update(superseded(item, templates))
    for kind in SOUND_KINDS:
        rows = templates.get(kind)
        if isinstance(rows, (list, tuple)) and rows:
            result.update((kind, n) for n, raw in enumerate(rows) if isinstance(raw, Mapping)
                          and sound_questions.ambiguous_sound_choices(kind, raw, _word_pool(), for_selection=True))
    entries = practice_retirements().get(item.get('id'), {})
    if not entries:
        return _with_retired_twins(result, templates)
    current = entries.get(item_fingerprint(item), {})
    if not isinstance(current, dict):
        raise ValueError('Invalid exact template retirement')
    for kind, hashes in current.items():
        if not _valid_retired_fingerprints(hashes):
            raise ValueError('Invalid retired template fingerprints')
        fingerprints = set(hashes)
        for variant, raw in enumerate(templates.get(kind, [])):
            if _template_fingerprint(raw) in fingerprints:
                result.add((kind, variant))
    return _with_retired_twins(result, templates)


def historically_retired_variants(item, templates):
    """Current template positions whose exact source is on an older retirement list."""
    if (item.get("ai_generated") or item.get("personal_revision") or not isinstance(templates, dict)
            or not practice_retirements().get(item.get("id"))):
        return frozenset()
    from .material_review import item_fingerprint
    current_fingerprint = item_fingerprint(item)
    result = set()
    for kind, raws in templates.items():
        fingerprints = _retired_template_hashes(item["id"], kind, except_fingerprint=current_fingerprint)
        if not fingerprints or not isinstance(raws, (list, tuple)):
            continue
        for variant, raw in enumerate(raws):
            if (_template_fingerprint(raw) in fingerprints
                    or kind in DERIVED_KINDS and dependency_fingerprint(kind, raw)[1] in fingerprints):
                result.add((kind, variant))
    return frozenset(result)


def _derived_source(raw):
    """The source template of a derived variant: without its audio_text, with its source's own task back.

    The variant carries that task as source_task (None: the source had no task) only in the template; a
    built question shows the fixed heard task (question_kinds/grammar_audio_meaning).
    """
    source = {key: value for key, value in raw.items() if key not in {"audio_text", "task", "source_task"}}
    task = raw.get("source_task", raw.get("task"))
    if task is not None:
        source["task"] = task
    return source


def listening_background(question):
    """Expose vocabulary only for the same recorded dialogue and clip edition."""
    from .bridge_tasks import current_clip
    clip = current_clip(question)
    if not clip or question.get("audio_text") != "\n".join(clip["lines"]):
        return ()
    return tuple(cid for cid in clip["background"] if cid.startswith("word:"))


def heard_expression_prompt(question):
    """Restore the original speakers only when they surround the exact recorded utterance."""
    from .question_sentences import without_speaker_labels
    prompt, audio = question.get("prompt"), question.get("audio_text")
    if (question.get("kind") == "grammar_audio_meaning" and question.get("requires_audio") is True
            and isinstance(prompt, str) and isinstance(audio, str) and audio.strip()
            and without_speaker_labels(prompt) == audio.strip()):
        return prompt
    return None


def derived_stimulus(question):
    """The stimulus fields its source has, for a template or a built question of a derived kind; else None.

    {kind, input_mode, prompt, task, answer, choices}: what learning_practice_policy._fingerprint reads, so
    that a heard twin and its source are one stimulus. A template carries the source's task; a built
    question finds it in the lesson's current templates by its target, revision and variant (and the same
    prompt and answer). None when the source cannot be found (another revision, a removed template).
    """
    source_kind = DERIVED_KINDS.get(question.get("kind")) if isinstance(question, dict) else None
    if source_kind is None:
        return None
    if "source_task" in question:
        task = question["source_task"]
    else:
        task = _source_task(question.get("target_id"), str(question.get("revision")), question.get("variant"),
                            source_kind, question.get("prompt"), question.get("answer"))
        if task is _NO_SOURCE:
            return None
    return {"kind": source_kind, "input_mode": question.get("input_mode", "choice"),
            "prompt": question.get("prompt"), "task": task or "", "answer": question.get("answer"),
            "choices": question.get("choices", [])}


_NO_SOURCE = object()


@content_cache
@lru_cache(maxsize=512)
def _source_task(target_id, revision, variant, source_kind, prompt, answer):
    """The task of a stored derived question's source template, or _NO_SOURCE."""
    if not isinstance(target_id, str) or type(variant) is not int or variant < 0:
        return _NO_SOURCE
    from .material_review import reviewed_item
    item = get_learning_item(target_id)
    if not item:
        return _NO_SOURCE
    item = reviewed_item(item)
    if str(item.get("revision")) != revision:
        return _NO_SOURCE
    variants = (practice_templates(item) or {}).get(source_kind) or []
    raw = variants[variant] if variant < len(variants) else None
    if not isinstance(raw, dict) or raw.get("prompt") != prompt or raw.get("answer") != answer:
        return _NO_SOURCE
    return raw.get("task")


def _with_retired_twins(result, templates):
    """A derived variant is retired with its source, and so is one whose source cannot be heard (no audio_text)."""
    for kind, source in DERIVED_KINDS.items():
        for variant, raw in enumerate(templates.get(kind, ())):
            if (source, variant) in result or not (isinstance(raw, dict) and raw.get("audio_text")):
                result.add((kind, variant))
    return frozenset(result)


COGNATE_CLASSES = ("S", "P", "D", "E")


def cognate_class(item):
    """The reviewed cognate class (S/P/D/E) of a bundled word, else None.

    word_sound_mix.cognate_words binds id, title and reading, so an edited
    word has no class. A listed entry without a class is reported as "P",
    the rule every listed word followed before classes existed.
    """
    entry = _SOUND_MIX.get("cognate_words", {}).get(item.get("id")) if isinstance(item, dict) else None
    if (not isinstance(entry, dict) or entry.get("title") != item.get("title")
            or entry.get("reading") != item.get("reading")):
        return None
    value = entry.get("class", "P")
    if value not in COGNATE_CLASSES:
        raise ValueError("Invalid cognate class")
    return value


def _cognate_mapping_variants(item, templates):
    """Word-to-Chinese tasks that a shared written form makes nearly automatic.

    Classification by the word’s cognate class:
    S (transparent same form): every vocab_meaning task but one bare one (the
    word alone, no practice metadata; without one, the first-ranked task, which
    prefers needing no other word, so understanding never starves on this
    rule) and, of the vocab_recall tasks other than base-form recall from a
    sentence, those whose shown text shows the written form (_recall_shows_form:
    then "write the word" is only a reading question; any other gloss stays);
    P (and a listed word without a class): two meaning tasks that need no other
    known word, and every vocab_recall task except base-form recall from a
    sentence; D and E: nothing. Base-form recall stays: it tests the form, not a
    translation. For S and P, meaning tasks whose practice family is
    KANA_FORM_MEANING always stay: they write the word in kana (alone or
    inside a sentence), so the meaning must come from the reading, not the
    shared characters; when an S word has one, its
    kanji-prompt bare task is retired as a copy task, and a P word keeps one
    sentence task beside them. Explicit reviewed kana reading recall stays
    when the learner must supply the reading and cannot copy it. Selection
    only: saved questions, drafts and history still rebuild as before.
    """
    group = cognate_class(item)
    if group in (None, "D", "E"):
        return ()
    meaning = templates.get("vocab_meaning", [])
    kana_form = {index for index, raw in enumerate(meaning) if _kana_form_meaning(raw)}
    recall = [("vocab_recall", i) for i, raw in enumerate(templates.get("vocab_recall", []))
              if not (isinstance(raw, dict) and "基本形是" in str(raw.get("task", "")))
              and (group != "S" or _recall_shows_form(item, raw))
              and not _explicit_kana_reading_recall(item, raw)]
    def keep_order(pair):
        raw = pair[1]
        practice = raw.get("practice") if isinstance(raw, dict) else None
        if isinstance(raw, dict):
            req = template_requires(item, "vocab_meaning", raw)
            needs_background = (any(not cid.startswith("kana:") for cid in req)
                                if req is not None else bool(practice and practice.get("background_ids")))
        else:
            needs_background = False
        return (needs_background, not practice, pair[0])
    # A bare base task always exists and needs nothing, so the second place goes to it.
    ranked = [index for index, _ in sorted(enumerate(meaning), key=keep_order)]
    if group == "S":
        # With a kana-form task the kanji-prompt bare task (学生 -> 学生) is a
        # copy task and goes too; without one it stays so understanding never starves.
        bare = [index for index, raw in enumerate(meaning) if isinstance(raw, dict)
                and not raw.get("practice") and raw.get("prompt") == item.get("title")]
        kept = kana_form or set(bare[:1] or ranked[:1])
        return [*(("vocab_meaning", i) for i in range(len(meaning)) if i not in kept), *recall]
    bare = [index for index in ranked if not (isinstance(meaning[index], dict) and meaning[index].get("practice"))]
    if kana_form:
        # P: the kana-form tasks plus one sentence task; no kanji-prompt bare task.
        sentence = [index for index in ranked if index not in bare and index not in kana_form]
        kept = kana_form | set(sentence[:1])
    else:
        kept = {*ranked[:1], *bare[:1]} if bare else set(ranked[:2])
    return [*(("vocab_meaning", i) for i in range(len(meaning)) if i not in kept), *recall]


# The template fields the question page shows before the answer: the prompt, the task (its
# Chinese hint line, which question_presentation may fold behind the hint button, is shown
# too) and the options.
SHOWN_TEXT_FIELDS = ("prompt", "task", "choices")


def shown_text(raw):
    """Every text a template shows before the answer, one field (or option) per line."""
    if not isinstance(raw, dict):
        return ""
    parts = []
    for field in SHOWN_TEXT_FIELDS:
        value = raw.get(field)
        if isinstance(value, (list, tuple)):
            parts.extend(str(entry) for entry in value)
        elif value is not None:
            parts.append(str(value))
    return "\n".join(parts)


def _recall_shows_form(item, raw):
    """Whether a recall task's shown text contains the lesson's written form (its title as written)
    in Japanese or simplified Chinese spelling (cjk_forms). Fail safe: a title with a kanji that has
    no Chinese spelling counts as shown, so its tasks stay withheld."""
    shown = cjk_forms.shows_form(str(item.get("title", "")), shown_text(raw))
    return True if shown is None else shown


def _explicit_kana_reading_recall(item, raw):
    """A reviewed recall template that scores only a kana reading, with none shown before input."""
    if not isinstance(raw, dict) or raw.get("input_mode") != "text":
        return False
    practice = raw.get("practice")
    if (not isinstance(practice, dict) or practice.get("task_family") != "kana_reading_recall"
            or practice.get("scaffold") != "retrieval"):
        return False
    try:
        checked_practice(raw, target_id=item.get("id"))
    except (ValueError, TypeError, KeyError):
        return False
    if any(raw.get(key) for key in ("audio_text", "optional_audio_text", "choices", "audio_only", "requires_audio")):
        return False
    reading = item.get("reading")
    if kana_orthography.kana_sound_key(reading) is None:
        return False
    forms = {sound_questions.normal_reading(form) for form in kana_orthography.allowed_word_spellings(reading)}
    row = answer_source.template_row(item.get("id"), "vocab_recall", raw)
    policy = answer_overlay.effective(raw, row)
    if not policy.strict or any(
            kana_orthography.kana_sound_key(value) is None or sound_questions.normal_reading(value) not in forms
            for value in (raw.get("answer"), *policy.accepted)):
        return False
    displayed = "\n".join((shown_text(raw), str(raw.get("hint") or ""), str(raw.get("context_hint") or "")))
    kana_shown = re.sub(r"[^ぁ-ゖァ-ヺー]", "", sound_questions.normal_reading(displayed))
    return not any(form in kana_shown for form in forms)


# Practice family of a meaning task that writes the target in kana inside a
# Japanese sentence; kept for cognate words.
KANA_FORM_MEANING = "kana_form_meaning"


def _kana_form_meaning(raw):
    practice = raw.get("practice") if isinstance(raw, dict) else None
    return isinstance(practice, dict) and practice.get("task_family") == KANA_FORM_MEANING


def _template_namespace(name):
    """Separately loaded template namespaces, by a spec's template_source.

    Content loading stays here (looked up at call time); kinds whose source is
    not listed bind through varied_practice.
    """
    return {"context_choice": _CONTEXT_CHOICE}.get(name) if isinstance(name, str) else None


def _kind_source(kind):
    spec = KIND_REGISTRY.get(kind) if isinstance(kind, str) else None
    return None if spec is None else _template_namespace(spec.template_source)


class _TemplateEnv:
    """question_kind_registry.BuildEnv for template providers and builders."""

    @staticmethod
    def word_pool():
        return _word_pool()

    @staticmethod
    def practice_binding(item, namespace):
        source = _template_namespace(namespace)
        return None if source is None else _practice_binding(item, source)

    @staticmethod
    def legacy_word_base(item):
        return _legacy_word_base(item)

    @staticmethod
    def legacy_word_lessons(item):
        return _legacy_word_lessons(item)

    @staticmethod
    def content(name, default):
        return deepcopy(_CONTENT.get(name, default))

    @staticmethod
    def reading_normal(text):
        return _reading_normal(text)

    @staticmethod
    def legacy_grammar_variants(item, kind):
        return deepcopy(_CONTENT.get("GRAMMAR_QUESTIONS", {}).get(item["id"], {}).get(kind, []))

    @staticmethod
    def source_templates(item, kind):
        templates = _reviewed_templates(item)
        variants = templates.get(kind) if isinstance(templates, dict) else None
        return variants if isinstance(variants, list) else []

    @staticmethod
    def spoken_prompt(item, kind, raw):
        return _spoken_prompt(item, kind, raw)


_TEMPLATE_ENV = _TemplateEnv()


def _spoken_prompt(item, kind, raw):
    """What the question page would speak (朗读题干) for raw's prompt asked as kind, or None.

    The prompt support is made exactly as build_learning_question makes it for a new, unguided question and
    handed to question_support.prompt_audio_text; nothing else is built (no identity, variant or review overlay).
    """
    prompt, mode = raw.get("prompt"), raw.get("input_mode", "choice")
    if (not isinstance(prompt, str) or not prompt or kind not in KIND_ABILITIES
            or pitch_practice.is_pitch_question(raw) or multi_cloze.is_cloze_question(raw)):
        return None
    safe = bool(raw.get("safe") and mode == "choice" and kind in SAFE_SUPPORT_KINDS)
    readings = raw.get("readings", {}) if (item.get("question_templates") is not None
                                           or raw.get("practice") is not None) else None
    question = {"id": "spoken-prompt", "question_id": "spoken-prompt", "kind": kind, "prompt": prompt,
                "input_mode": mode, "response": mode, "support": _support(prompt, item, safe, readings),
                "revision": item["revision"], "content_revision": item["revision"], "family": item["family"],
                "ability": KIND_ABILITIES[kind], "target_id": item["id"], "content_id": item["id"]}
    from .question_support import prompt_audio_text
    return prompt_audio_text(question)


def _practice_source(item, kind, raw):
    binding = _practice_binding(item, _kind_source(kind))
    if binding is None:
        return None
    fingerprint = _template_fingerprint(raw)
    if any(_template_fingerprint(candidate) == fingerprint
           for candidate in binding.get("templates", {}).get(kind, [])):
        return {"schema_version": 1, "item_fingerprint": binding["item_fingerprint"],
                "template_sha256": fingerprint}
    return None


def rebuild_practice_question(question, item, *, apply_review=False):
    """Reconstruct a frozen task from retained reviewed raw material.

    The old ordinal is retained for identity/shuffle, but never reduced modulo
    a newly extended pool. A self-supplied hash is insufficient: its exact raw
    template and lesson binding must still exist in the trusted content pack.
    For a saved reviewed view, run both lesson and question review in factory order.
    """
    source = question.get("practice_source")
    if (not isinstance(source, dict)
            or set(source) != {"schema_version", "item_fingerprint", "template_sha256"}
            or type(source.get("schema_version")) is not int or source["schema_version"] != 1):
        raise ValueError("Invalid frozen practice source")
    kind = question.get("kind")
    binding = _practice_binding(item, _kind_source(kind))
    if binding is None or binding["item_fingerprint"] != source["item_fingerprint"]:
        raise ValueError("Frozen practice lesson binding is unavailable")
    raw = next((candidate for candidate in binding.get("templates", {}).get(kind, [])
                if _template_fingerprint(candidate) == source["template_sha256"]), None)
    variant = question.get("variant")
    if raw is None or type(variant) is not int or variant < 0:
        raise ValueError("Frozen practice template is unavailable")
    restored = build_learning_question(item, kind, variant=variant,
        guided=question.get("guided") is True, apply_review=apply_review, _practice_template=raw)
    if kind == SENTENCE_READING_KIND:
        if (not _same_sentence(question, item, raw)
                or type(question.get("guided")) is not bool
                or not isinstance(question.get("id"), str) or not question["id"]
                or question.get("id") != question.get("question_id")
                or any(question.get(k) != restored.get(k) for k in (
                    "guided", "family", "task", "feedback", "choices", "options", "accepted_answers",
                    "alternative_answers", "known_wrong", "option_notes", "strict", "requires_audio",
                    "audio_text", "optional_audio_text", "response", "guide", "evidence_mode"))):
            raise ValueError("Frozen sentence question differs from its source")
    return restored


ANSWER_FORM_KEYS = ("answer_display", "answer_reading")
OPTION_NOTES_KEY = "option_notes"
_RESULT_ONLY_CONTEXT_KEYS = (*ANSWER_FORM_KEYS, OPTION_NOTES_KEY)
MAX_OPTION_NOTE_CHARS = 240


def validate_option_notes(notes, choices):
    """Validate optional per-option result explanations ({choice: short note})."""
    if not isinstance(notes, dict) or not notes:
        raise ValueError("Option notes must be a non-empty object mapping options to notes")
    choice_set = set(choices or ())
    cleaned = {}
    for option, note in notes.items():
        if not isinstance(option, str) or option not in choice_set:
            raise ValueError(f"Option note key {option!r} is not one of the choices")
        if not isinstance(note, str) or not note.strip() or len(note.strip()) > MAX_OPTION_NOTE_CHARS:
            raise ValueError(f"Option note for {option!r} must be 1..{MAX_OPTION_NOTE_CHARS} characters")
        cleaned[option] = note.strip()
    return cleaned


def reviewed_practice_context(question):
    """Read verified background glosses; never trust imported display flags.

    Result-only fields (ANSWER_FORM_KEYS, option_notes) are left out: they are for the result
    page only (reviewed_answer_form, reviewed_option_notes), never shown while the question is open.
    """
    context = _reviewed_context(question)
    return None if context is None else {key: value for key, value in context.items()
                                         if key not in _RESULT_ONLY_CONTEXT_KEYS}


def has_unscored_alternatives(question):
    return bool((answer_source.question_row(question) or {}).get("accepted_unscored"))


def scoring_changed(question):
    """A locally replaced answer set supersedes the core variant's aliases and distractor notes."""
    edit = question.get("local_edit")
    return isinstance(edit, dict) and any(k in edit.get("fields", ()) for k in ("answer", "accepted_answers", "choices"))


def reviewed_option_notes(question):
    """{option: note} for a choice question's result page: snapshot, reviewed context, derived source, or sound catalog.

    Result pages only (result_explanations); {} when absent or malformed.
    """
    if not isinstance(question, dict):
        return {}
    if scoring_changed(question):
        return {}
    choices = question.get("choices") or question.get("options") or ()
    if not isinstance(choices, (list, tuple)) or not choices:
        return {}
    raw = question.get(OPTION_NOTES_KEY)
    if not isinstance(raw, dict):
        try:
            context = _reviewed_context(question)
        except (AttributeError, KeyError, TypeError):
            context = None
        if context is None and question.get("kind") in DERIVED_KINDS:
            try:
                context = _reviewed_derived_context(question)
            except (AttributeError, KeyError, TypeError):
                context = None
        raw = context.get(OPTION_NOTES_KEY) if isinstance(context, dict) else None
    if not isinstance(raw, dict) and question.get("kind") in SOUND_KINDS:
        try:
            raw = _sound_option_notes(question, choices)
        except (AttributeError, KeyError, TypeError, ValueError):
            raw = None
    if not isinstance(raw, dict):
        return {}
    choice_set = set(choices)
    return {opt: note.strip() for opt, note in raw.items()
            if isinstance(opt, str) and opt in choice_set
            and isinstance(note, str) and 0 < len(note.strip()) <= MAX_OPTION_NOTE_CHARS}


def template_hint(question):
    """Read-only Chinese sentence hint of a reorder/cloze question from the question or its installed template.

    Never mutates ``question`` or changes snapshots/fingerprints; returns "" when absent or when the
    installed template no longer matches this question's own answer and identity.
    """
    if not isinstance(question, dict):
        return ""
    direct = question.get("hint")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    if question.get("ai_generated") or question.get("kind") not in {"grammar_reorder", "grammar_cloze"}:
        return ""
    target_id = question.get("target_id")
    if not isinstance(target_id, str) or not target_id:
        return ""
    try:
        item = get_learning_item(target_id)
        located = question_template(item, question) if item is not None else None
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        return ""
    if located is None or not isinstance(located[1], dict):
        return ""
    lesson, raw = located
    if raw.get("answer") != question.get("answer"):
        return ""
    source = question.get("practice_source")
    frozen = source.get("template_sha256") if isinstance(source, dict) else None
    if frozen is not None:
        try:
            if template_fingerprint(raw) != frozen:
                return ""
        except (TypeError, ValueError):
            return ""
    elif (lesson.get("revision") != question.get("content_revision", question.get("revision"))
          and raw.get("prompt") != question.get("prompt")):
        return ""
    hint = raw.get("hint")
    return hint.strip() if isinstance(hint, str) and hint.strip() else ""


def _derived_source_sha(question, source_kind):
    """Exact template_sha256 of the source variant when the current lesson revision matches, else None."""
    cid = question.get("target_id")
    variant = question.get("variant")
    if not isinstance(cid, str) or type(variant) is not int or variant < 0:
        return None
    from .material_review import reviewed_item
    item = get_learning_item(cid)
    if not isinstance(item, dict):
        return None
    item = reviewed_item(item)
    if item.get("revision") != question.get("revision"):
        return None
    variants = (practice_templates(item) or {}).get(source_kind) or ()
    raw = variants[variant] if variant < len(variants) else None
    if (not isinstance(raw, dict) or raw.get("prompt") != question.get("prompt")
            or raw.get("answer") != question.get("answer")
            or raw.get("practice") != question.get("practice")):
        return None
    return _template_fingerprint(raw)


def _reviewed_derived_context(question):
    """Look up the source template's reviewed context for a derived kind (e.g. grammar_audio_meaning)."""
    source_kind = DERIVED_KINDS.get(question.get("kind"))
    cid = question.get("target_id")
    if not source_kind or not isinstance(cid, str) or question.get("content_id") != cid:
        return None
    source_pack = _kind_source(source_kind)
    item_record = (_PRACTICE if source_pack is None else source_pack).get("items", {}).get(cid)
    if not isinstance(item_record, dict):
        return None
    records = [item_record]
    history = item_record.get("history")
    if isinstance(history, dict):
        records.extend(rec for rec in history.values() if isinstance(rec, dict))
    revision = question.get("revision")
    choices = question.get("choices")
    options = question.get("options")
    if (not isinstance(choices, list) or not isinstance(options, list)
            or any(not isinstance(v, str) for v in choices) or any(not isinstance(v, str) for v in options)):
        return None
    sorted_choices = sorted(choices)
    if sorted(options) != sorted_choices:
        return None
    exact_sha = _derived_source_sha(question, source_kind)
    family = "word" if source_kind in WORD_KINDS else "grammar"
    for rec in records:
        if rec.get("item_revision") != revision:
            continue
        contexts = rec.get("contexts")
        if not isinstance(contexts, dict):
            continue
        if exact_sha and isinstance(contexts.get(exact_sha), dict):
            if any(isinstance(r, dict) and _template_fingerprint(r) == exact_sha
                   for r in rec.get("templates", {}).get(source_kind, ())):
                return deepcopy(contexts[exact_sha])
        matches = []
        for raw in rec.get("templates", {}).get(source_kind, ()):
            if not isinstance(raw, dict):
                continue
            mode = raw.get("input_mode", "choice")
            expected = {"prompt": raw.get("prompt"), "answer": raw.get("answer"),
                        "input_mode": mode, "family": family,
                        "ability": KIND_ABILITIES[source_kind], "practice": raw.get("practice"),
                        "feedback": raw.get("feedback"),
                        "strict": raw.get("strict", mode in {"choice", "reorder"})}
            if any(question.get(key) != value for key, value in expected.items()):
                continue
            if sorted(raw.get("choices", [])) != sorted_choices:
                continue
            accepted = list(dict.fromkeys([raw["answer"], *raw.get("accepted_answers", [])]))
            if (question.get("accepted_answers") != accepted
                    or question.get("alternative_answers", []) != raw.get("alternative_answers", [])):
                continue
            sha = _template_fingerprint(raw)
            ctx = contexts.get(sha)
            if isinstance(ctx, dict):
                matches.append((raw, ctx))
        if not matches:
            continue
        if len(matches) == 1:
            return deepcopy(matches[0][1])
        source_task = _source_task(cid, str(revision), question.get("variant"),
                                   source_kind, question.get("prompt"), question.get("answer"))
        if source_task is not _NO_SOURCE:
            narrowed = [ctx for raw, ctx in matches if raw.get("task") == source_task]
            if len(narrowed) == 1:
                return deepcopy(narrowed[0])
    return None


@content_cache
@lru_cache(maxsize=1)
def _word_option_index():
    """Bundled word lookup tables for dynamic SOUND_KINDS result option_notes, built once per catalogue."""
    from .learning_content import learning_item_views
    by_title = {}
    by_reading = {}
    for item in learning_item_views("word"):
        cid = item.get("id")
        title = str(item.get("title") or "").strip()
        reading = str(item.get("reading") or "").strip()
        meaning = str(item.get("meaning") or "").strip()
        if not isinstance(cid, str) or not title or not meaning:
            continue
        by_title.setdefault(title, []).append((cid, reading, meaning))
        if reading:
            norm = sound_questions.normal_reading(reading)
            if norm:
                by_reading.setdefault(norm, []).append((cid, title, meaning))
    return (
        {key: tuple(rows) for key, rows in by_title.items()},
        {key: tuple(rows) for key, rows in by_reading.items()},
    )


def _clip_option_note(text):
    text = str(text or "").strip()
    if len(text) <= MAX_OPTION_NOTE_CHARS:
        return text
    return text[:MAX_OPTION_NOTE_CHARS - 1].rstrip("；、，。 ") + "…"


def _sound_option_notes(question, choices):
    """Dynamic per-option notes for SOUND_KINDS (vocab_audio_word / vocab_reading_choice) from the word catalog."""
    if question.get("input_mode", "choice") != "choice":
        return {}
    kind = question.get("kind")
    cid = question.get("target_id")
    if kind not in SOUND_KINDS or not isinstance(cid, str):
        return {}
    target = get_learning_item(cid)
    if not isinstance(target, dict) or target.get("family") != "word":
        return {}
    target_title = str(target.get("title") or "").strip()
    target_reading = str(target.get("reading") or "").strip()
    target_meaning = str(target.get("meaning") or "").strip()
    if not target_title or not target_reading:
        return {}
    answer = question.get("answer")
    variant = question.get("variant")
    is_kana_reading_mode = (
        kind == sound_questions.READING_CHOICE
        or question.get("task") == sound_questions.AUDIO_KANA_TASK
        or (type(variant) is int and variant >= sound_questions.KANA_VARIANT_BASE)
    )
    by_title, by_reading = _word_option_index()
    notes = {}
    if not is_kana_reading_mode:
        # vocab_audio_word: options are written words from the catalog.
        for opt in choices:
            if not isinstance(opt, str):
                continue
            if opt == answer:
                if target_meaning:
                    notes[opt] = _clip_option_note(f"{target_meaning}。")
                continue
            entries = list(dict.fromkeys(
                (reading, meaning) for item_id, reading, meaning in by_title.get(opt, ())
                if item_id != cid
            ))
            if not entries:
                continue
            distinct_readings = {r for r, _ in entries if r}
            if len(distinct_readings) > 1:
                body = "；".join(f"读作 {r}：{m}" for r, m in entries[:3])
            else:
                body = "；".join(dict.fromkeys(m for _, m in entries[:3]))
            notes[opt] = _clip_option_note(body.rstrip("。") + "。")
        return notes
    # vocab_reading_choice (and legacy withdrawn kana-spelling variants): options are kana readings.
    target_attested = sound_questions.word_readings(target)
    for opt in choices:
        if not isinstance(opt, str):
            continue
        if opt == answer:
            notes[opt] = _clip_option_note(
                f"本题正确读音（{target_meaning}）。" if target_meaning else "本题正确读音。"
            )
            continue
        reason = sound_questions.near_miss_reason(target_reading, opt)
        if reason:
            notes[opt] = _clip_option_note(f"{reason}，非本题读音。")
            continue
        norm = sound_questions.normal_reading(opt)
        if not norm or norm in target_attested:
            continue
        matched = list(dict.fromkeys(
            (title, meaning) for item_id, title, meaning in by_reading.get(norm, ())
            if item_id != cid
        ))
        if matched:
            parts = [f"「{t}」" if m == t else f"「{t}」（{m}）" for t, m in matched[:2]]
            suffix = "等词的读音，非本题读音。" if len(matched) > 2 else "的读音，非本题读音。"
            notes[opt] = _clip_option_note("这是" + "、".join(parts) + suffix)
    return notes


def reviewed_answer_form(question):
    """{answer_display, answer_reading} the content gives the question's template, for its result page.

    Owner 2026-11-18: the answer is shown in its standard spelling with kana above it. Looked up from the
    content by the content id, kind and template fingerprint of the stored question, never copied into the
    snapshot; {} when nothing is found (older content, a retired template, a generated question).
    """
    if isinstance(question, dict) and scoring_changed(question):
        return {}
    try:
        context = _reviewed_context(question)
    except (AttributeError, KeyError, TypeError):  # a malformed snapshot or template: no display form
        context = None
    if context is None:
        return {}
    return {key: context[key] for key in ANSWER_FORM_KEYS
            if isinstance(context.get(key), str) and context[key].strip()}


def _reviewed_context(question, *, omissions_only=False):
    source = question.get("practice_source")
    if (not isinstance(source, dict)
            or set(source) != {"schema_version", "item_fingerprint", "template_sha256"}
            or type(source.get("schema_version")) is not int or source["schema_version"] != 1):
        return None
    cid, kind = question.get("target_id"), question.get("kind")
    # The kind's own template namespace (context choice), else varied_practice.
    source_pack = _kind_source(kind)
    record = (_PRACTICE if source_pack is None else source_pack).get("items", {}).get(cid, {})
    if record.get("item_fingerprint") != source["item_fingerprint"]:
        record = record.get("history", {}).get(source["item_fingerprint"], {})
    if (not record or record.get("item_fingerprint") != source["item_fingerprint"]
            or question.get("revision") != record.get("item_revision")
            or question.get("content_id") != cid):
        return None
    if omissions_only:
        # Most questions have no erratum. Don't scan templates or load retirements for them.
        sha = source["template_sha256"]
        if not isinstance(sha, str):
            return None
        context = record.get("contexts", {}).get(sha)
        if not isinstance(context, dict) or not context.get("omit_auto_glosses"):
            return None
        if sha not in practice_retirements().get(cid, {}).get(source["item_fingerprint"], {}).get(kind, ()):
            return None
    raw = next((r for r in record.get("templates", {}).get(kind, [])
                if _template_fingerprint(r) == source["template_sha256"]), None)
    if raw is None:
        return None
    mode = raw.get("input_mode", "choice")
    family = "word" if kind in WORD_KINDS else "grammar"
    expected = {"prompt": raw["prompt"], "task": raw.get("task", ""),
                "answer": raw["answer"], "input_mode": mode, "family": family,
                "ability": KIND_ABILITIES[kind], "practice": raw["practice"],
                "strict": raw.get("strict", mode in {"choice", "reorder"})}
    if 'multi_cloze' in raw or 'multi_cloze' in question:
        expected['multi_cloze'] = raw.get('multi_cloze')
    if any(question.get(key) != value for key, value in expected.items()):
        return None
    choices = raw.get("choices", [])
    for key in ("choices", "options"):
        actual = question.get(key)
        if (not isinstance(actual, list) or any(not isinstance(v, str) for v in actual)
                or sorted(actual) != sorted(choices)):
            return None
    accepted = list(dict.fromkeys([raw["answer"], *raw.get("accepted_answers", [])]))
    # Reviewed practice freezes every allowed form in its signed raw template.
    # A later global reading-map update must not change a pending question.
    if (question.get("accepted_answers") != accepted
            or question.get("alternative_answers", []) != raw.get("alternative_answers", [])):
        return None
    context = record.get("contexts", {}).get(source["template_sha256"])
    if isinstance(context, dict):
        if omissions_only:
            return context["omit_auto_glosses"]
        return deepcopy({k: v for k, v in context.items() if k != "omit_auto_glosses"})
    return None


def retired_gloss_omissions(question):
    """Read only reviewed, positional errata for an exact, frozen, retired template."""
    if (not isinstance(question, dict) or question.get("ai_generated") or question.get("local_edit")
            or question.get("personal_content_revision") or question.get("personal_rubric")):
        return ()
    rows = _reviewed_context(question, omissions_only=True)
    return rows if isinstance(rows, list) else ()


@content_cache
@lru_cache(maxsize=1)
def _word_pool():
    """The bundled catalogue is fixed for a process; options must not rescan it."""
    from .learning_content import learning_item_views, OWN_ITEM_VIEWS, word_sound_sources, uses_startup_catalogue
    if uses_startup_catalogue():
        from .content_pack import bundled_inventory_source, library_layers
        if not library_layers() and (source := bundled_inventory_source()):
            path = source[0].with_name("word_sounds.idx")
            if path.is_file():
                from .learning_conditions import _index_key
                pool = sound_questions.read_pool(path, _index_key())
                if pool is not None:
                    return pool
    # word_pool stores only strings and frozensets. Do not copy every
    # instruction and lesson diagram to extract a spelling and its readings.
    views = word_sound_sources() if learning_item_views is OWN_ITEM_VIEWS else learning_item_views("word")
    return sound_questions.word_pool(views)


def unique_sound_option_reading(title):
    """One attested reading across all catalogue senses, including alternate readings."""
    if not isinstance(title, str) or not title:
        return ""
    readings = {value for _, spelling, _, attested, *_ in _word_pool() if spelling == title for value in attested}
    return next(iter(readings)) if len(readings) == 1 else ""


def _provided_templates(item, spec):
    return spec.template_provider(item, spec, _TEMPLATE_ENV)


def _sound_templates(item, kind):
    """Generated tasks (question_kinds/vocab_sound); never AI or custom text."""
    return _provided_templates(item, KIND_REGISTRY.get(kind))


def sound_variants(item, kind, known_ids=None):
    """(variant, raw template) pairs of a generated sound kind for one learner.

    Without a known set (None: tools, the pack builder) these are the bank
    variants. With one the options come only from
    known words. A bank-equal variant keeps its number; any other carries an
    encoded variant that build_learning_question rebuilds from the lesson
    alone, so snapshots and canonical rebuilds never need the known set.

    With fewer than three known candidates the heard-word kind has no variant
    yet ([]: it waits until three of its candidates are known; the options
    are written words and would otherwise be words never taught), while the
    reading-choice kind keeps the bank variants, whose options are kana.
    The start is the one exception: a learner who knows fewer than three
    words at all has nothing to choose known options from, and a learner whose
    only word kind is this one could then never begin a first word; until the
    third word is known the heard-word kind therefore uses its bank.

    The heard-word task's kana-spelling variants of 0.34.0 are withdrawn
    (2026-11-12, owner: hearing a word and picking among kana spellings tests
    no mapping between how a word is written and how it sounds), and pure-kana
    words are withdrawn from the heard-word task for the same reason (they use
    vocab_audio_meaning instead). They are never selected; a stored one is
    still rebuilt by variant_template, and withdrawn_task names it so a queued
    one can be replaced.
    """
    if kind == sound_questions.AUDIO_WORD and sound_questions.is_kana_written_word(item):
        return []
    bank = _sound_templates(item, kind) if kind in SOUND_KINDS else []

    def available_bank():
        return [(n, raw) for n, raw in enumerate(bank)
                if not sound_questions.ambiguous_sound_choices(kind, raw, _word_pool(), for_selection=True)]

    if not bank or known_ids is None:
        return available_bank()
    spec = KIND_REGISTRY.get(kind)
    known = {value for value in known_ids if isinstance(value, str)} - {item.get("id")}
    chosen = (None if len(known) < sound_questions.OPTION_COUNT - 1
              else _vocab_sound.known_variants(item, spec, _TEMPLATE_ENV, known))
    if chosen is None:
        if kind == sound_questions.AUDIO_WORD and _known_words(known) >= sound_questions.OPTION_COUNT - 1:
            return []
        return available_bank()
    return chosen


def _known_words(known):
    """How many course words the learner knows (the target is not in ``known``), counted up to three."""
    count = 0
    for row in _TEMPLATE_ENV.word_pool():
        if row[0] in known:
            count += 1
            if count >= sound_questions.OPTION_COUNT - 1:
                break
    return count


def ambiguous_sound_question(question, *, selected=None, for_selection=False):
    """The saved choices now contain another valid reading or spelling in the catalogue."""
    kind = question.get("kind")
    return (isinstance(kind, str) and kind in SOUND_KINDS and not question.get("personal_rubric")
            and not question.get("ai_generated")
            and sound_questions.ambiguous_sound_choices(kind, question, _word_pool(), selected=selected,
                                                       for_selection=for_selection))


def withdrawn_task(question):
    """A task form the app no longer asks: kana-spelling or pure-kana heard-word tasks (see sound_variants)."""
    return bool(isinstance(question, dict) and sound_questions.is_kana_audio_word_question(question))


def _retired_template_hashes(content_id, kind, *, except_fingerprint=None):
    """Union of retired template SHA-256 hashes for ``content_id`` and ``kind`` (plus derived source kind)."""
    entries = practice_retirements().get(content_id, {})
    if not isinstance(entries, dict) or not entries:
        return frozenset()
    kinds = (kind, DERIVED_KINDS[kind]) if kind in DERIVED_KINDS else (kind,)
    return frozenset(value for fingerprint, retired in entries.items()
                     if fingerprint != except_fingerprint and isinstance(retired, dict)
                     for check_kind in kinds
                     if isinstance(values := retired.get(check_kind), list)
                     for value in values if isinstance(value, str) and value)


def _historical_templates(content_id, kind):
    """Raw templates archived under ``history`` for ``content_id`` and ``kind``."""
    source_pack = _kind_source(kind)
    record = (_PRACTICE if source_pack is None else source_pack).get("items", {}).get(content_id, {})
    history = record.get("history") if isinstance(record, dict) else None
    if not isinstance(history, dict):
        return []
    found = []
    for entry in history.values():
        if not isinstance(entry, dict):
            continue
        raws = (entry.get("templates") or {}).get(kind)
        if isinstance(raws, list):
            found.extend(raw for raw in raws if isinstance(raw, dict))
    return found


def retired_queued_question(item, question):
    """Whether an untouched pending snapshot ``question`` of ``item`` is retired by ``retired_practice_variants``.

    Applies to every non-AI, non-personal question kind so that queued, unstarted, unassisted
    pending snapshots whose template has since been retired (including templates from prior lesson
    revisions / ``history`` fingerprints and derived twins whose source is retired or unhearable)
    are silently exchanged via ``LearningReplacementStore`` before presentation, while drafted or
    assisted questions, completed history, and user-edited or AI-authored lessons remain untouched.
    A source pinned to the current fingerprint, or an exact current-revision
    slot for an unpinned snapshot, follows the current lesson's exclusions.
    """
    if (not isinstance(item, dict) or not isinstance(question, dict)
            or item.get("ai_generated") or item.get("personal_revision") or question.get("personal_rubric")):
        return False
    cid = item.get("id")
    if question.get("target_id") != cid:
        return False
    kind, variant = question.get("kind"), question.get("variant")
    if not isinstance(kind, str) or type(variant) is not int or variant < 0:
        return False
    if kind in SOUND_KINDS:
        if ambiguous_sound_question(question, for_selection=True):
            return True
        if sound_questions.is_known_variant(variant):
            return False

    practice_source = question.get("practice_source")
    source_sha = practice_source.get("template_sha256") if isinstance(practice_source, dict) else None
    retired_hashes = _retired_template_hashes(cid, kind)
    if ((retired_hashes or kind == SENTENCE_READING_KIND) and question.get("enrolled_revision")
            and item.get("revision") != question.get("revision")):
        # A retired historical template can have a valid reviewed twin in the
        # current edition. Verify the binding and contract before comparing
        # fingerprints, just as when grading a queued cross-edition exercise.
        from .course_practice_source import for_assessment
        item = for_assessment(item, question)

    if kind == SENTENCE_READING_KIND:
        # An old ordinal is neither a retirement nor a source. This also
        # rejects an imported snapshot with a copied hash but a different key.
        if question.get("guided") is not False:
            return False
        try:
            rebuild_practice_question(question, item, apply_review=True)
        except (KeyError, ValueError, TypeError, IndexError):
            return False
    if isinstance(source_sha, str) and source_sha:
        templates = practice_templates(item)
        variants = (templates or {}).get(kind, [])
        if not isinstance(variants, list) or not variants:
            return source_sha in retired_hashes
        retired = retired_practice_variants(item, templates)
        if not retired and source_sha not in retired_hashes:
            return False
        index = next(
            (i for i, raw in enumerate(variants)
             if isinstance(raw, dict)
             and (_template_fingerprint(raw) == source_sha
                  or (kind in DERIVED_KINDS and dependency_fingerprint(kind, raw)[1] == source_sha))),
            None,
        )
        if index is not None and (kind, index) in retired:
            return True
        if source_sha not in retired_hashes:
            return False
        from .material_review import item_fingerprint
        return index is None or practice_source.get("item_fingerprint") != item_fingerprint(item)

    templates = practice_templates(item)
    variants = (templates or {}).get(kind, [])
    retired = retired_practice_variants(item, templates) if isinstance(variants, list) and variants else frozenset()
    if not retired and not retired_hashes:
        return False

    prompt, answer = question.get("prompt"), question.get("answer")
    q_choices = question.get("choices")

    def _matches_raw(raw):
        if not (isinstance(raw, dict) and raw.get("prompt") == prompt and raw.get("answer") == answer):
            return False
        if isinstance(q_choices, list) and q_choices:
            r_choices = raw.get("choices")
            if not isinstance(r_choices, list) or sorted(r_choices) != sorted(q_choices):
                return False
        return True

    def _is_retired_raw(raw, idx=None):
        if idx is not None and (kind, idx) in retired:
            return True
        if not retired_hashes:
            return False
        if _template_fingerprint(raw) in retired_hashes:
            return True
        if kind in DERIVED_KINDS and dependency_fingerprint(kind, raw)[1] in retired_hashes:
            return True
        return False

    if isinstance(variants, list) and variants:
        # Template slots can change across content releases while keeping the lesson revision.
        # A legacy snapshot without a source hash is retired only when every matching slot is retired.
        matched = [i for i, raw in enumerate(variants) if _matches_raw(raw)]
        if matched:
            if (variant in matched and (kind, variant) not in retired
                    and str(question.get("revision")) == str(item.get("revision"))):
                return False
            return all(_is_retired_raw(variants[i], i) for i in matched)

    if retired_hashes:
        hist_matched = [raw for raw in _historical_templates(cid, kind) if _matches_raw(raw)]
        if hist_matched:
            return all(_is_retired_raw(raw) for raw in hist_matched)
    return False


def _known_sound_template(item, kind, variant):
    """The template of an encoded sound variant (known-word positions or a kana-spelling number)."""
    return _vocab_sound.variant_template(item, KIND_REGISTRY.get(kind), _TEMPLATE_ENV, variant)


def variant_template(item, kind, variant, templates=None):
    """The raw template a (kind, variant) plan names, as build_learning_question uses it.

    Encoded sound variants (known-word and kana-spelling) are rebuilt from the
    lesson; every other variant indexes the kind's templates (pass
    practice_templates(item) to reuse it).
    """
    if kind in SOUND_KINDS and sound_questions.is_known_variant(variant):
        return _known_sound_template(item, kind, variant)
    templates = practice_templates(item) if templates is None else templates
    variants = templates[kind]
    if kind == SENTENCE_READING_KIND:
        if type(variant) is not int or not 0 <= variant < len(variants):
            raise ValueError("Invalid sentence reading slot")
        return variants[variant]
    return variants[variant % len(variants)]


def practice_templates(item):
    """Reviewed tasks for an exact lesson, plus each provider kind's tasks.

    Provider kinds (sound, context choice) follow in registration order.

    The validated table of a lesson is built once and shared (the template table cache): every
    caller gets the same object and only reads it; a caller that needs a changed template copies that
    template (shared_tables). The key is everything the table is built from: the lesson's whole value as
    the caller has it (its revision, a reviewed overlay, a personal version and every other field enter
    that way) and the content namespaces it reads (by identity, kept alive by the entry); the catalogue's
    caches drop the table with every other content cache (content_caches.clear_all). A lesson whose value
    cannot be keyed is built for that call alone. A refused table (ValueError) is never kept.
    """
    key = _table_key(item)
    if key is None:
        return shared_tables.share(_built_templates(item))
    with _TABLES_LOCK:
        entry = _TABLES.get(key)
        if entry is not None:
            _TABLES.move_to_end(key)
            return entry[0]
        generation = _TABLES_GENERATION
    table = shared_tables.share(_built_templates(item))
    inputs = _table_inputs()
    with _TABLES_LOCK:
        if generation is not _TABLES_GENERATION or key[:-1] != tuple(map(id, inputs)):
            return table
        entry = _TABLES.get(key)
        if entry is not None:
            _TABLES.move_to_end(key)
            return entry[0]
        while len(_TABLES) >= TEMPLATE_TABLE_LIMIT:
            _forget_facts(_TABLES.popitem(last=False)[1][0])
        _TABLES[key] = (table, inputs)
        _register_facts(table)
    return table


# Facts of the templates of the shared tables, computed once: {id(object): [object, facts]} for every raw
# template (facts: its fingerprint, None until asked) and every practice metadata (facts: {(prompt, control,
# target): verdict}), and the table itself (facts: {name: value} of table_fact). The entry holds its object,
# so an id is never another object's while it is listed; a table that leaves the cache takes its entries with it.
_SHARED_FACTS = {}


def table_fact(table, name, compute):
    """``compute(table)`` of a template table, computed once while the table is shared (practice_templates' cache):
    a fact of the table's own contents, which never change. Any other table is computed at each call."""
    facts = _SHARED_FACTS.get(id(table))
    if facts is None or facts[0] is not table:
        return compute(table)
    if name not in facts[1]:
        facts[1][name] = compute(table)
    return facts[1][name]


def _table_objects(table):
    if isinstance(table, dict):
        yield table, {}
    for variants in (table or {}).values() if isinstance(table, dict) else ():
        for raw in variants if isinstance(variants, list) else ():
            if isinstance(raw, dict):
                yield raw, None
                if isinstance(raw.get("practice"), dict):
                    yield raw["practice"], {}


def _register_facts(table):
    for value, facts in _table_objects(table):
        _SHARED_FACTS.setdefault(id(value), [value, facts])


def _forget_facts(table):
    for value, _ in _table_objects(table):
        if _SHARED_FACTS.get(id(value), (None,))[0] is value:
            del _SHARED_FACTS[id(value)]


# The shared template tables: {key: (table, the namespace objects the key names)}, least recently used first.
_TABLES = OrderedDict()
_TABLES_LOCK = threading.Lock()
_TABLES_GENERATION = object()
# The active lesson and its neighbours are re-used frequently. Retaining
# every table visited by an Android queue pass doubles up with pack shards.
TEMPLATE_TABLE_LIMIT = 48 if hasattr(sys, "getandroidapilevel") else 384


def _clear_template_tables():
    global _TABLES_GENERATION
    with _TABLES_LOCK:
        _TABLES.clear()
        _SHARED_FACTS.clear()
        _TABLES_GENERATION = object()


register_content_cache(_clear_template_tables, "learning_questions._TABLES")


def _table_inputs():
    """The module-level content a table is built from (load_namespace at import, the kind registry)."""
    return (_CONTENT, _PRACTICE, _CONTEXT_CHOICE, KIND_REGISTRY)


# Runtime progress fields attached by LearningStore._item() that never enter template construction.
_RUNTIME_ITEM_KEYS = frozenset({
    "checkpoint", "enrolled_abilities", "introduced_at_utc", "introduction_id",
    "read_only", "retrieval_at_utc", "stage", "teaching_revision", "units",
})


def _table_key(item):
    """(identities of _table_inputs, digest of the lesson), or None for unsupported values."""
    keyed = ({k: v for k, v in item.items() if k not in _RUNTIME_ITEM_KEYS}
             if isinstance(item, dict) and not _RUNTIME_ITEM_KEYS.isdisjoint(item) else item)
    try:
        value = pickle.dumps(keyed, protocol=pickle.HIGHEST_PROTOCOL)
    except Exception:  # a value the pickle cannot write is planned without the cache
        return None
    return (*map(id, _table_inputs()), hashlib.sha256(value, usedforsecurity=False).digest())


def _built_templates(item):
    return _template_view(item)


def _template_view(item, *, kinds=None, copy_templates=True):
    """Build only the requested kinds (and their source kinds) for a read-only inventory."""
    requested = kinds
    if kinds is not None:
        kinds = kinds | {source for kind, source in DERIVED_KINDS.items() if kind in kinds}
        if _vocab_choice.AUDIO_MEANING_KIND in kinds:
            kinds = kinds | {_vocab_choice.MEANING_KIND}
    result = _reviewed_templates(item, kinds=kinds, copy_templates=copy_templates)
    if result is None:
        return None
    if item.get("domain") == "pronunciation":
        from .sound_lessons import extend
        extend(item, result, requested, _template_fingerprint)
    if ((requested is None or _vocab_choice.AUDIO_MEANING_KIND in requested)
            and not result.get(_vocab_choice.AUDIO_MEANING_KIND)
            and result.get(_vocab_choice.MEANING_KIND)):
        derived = _vocab_choice.derived_audio_meaning_templates(
            item, result[_vocab_choice.MEANING_KIND])
        if derived:
            result[_vocab_choice.AUDIO_MEANING_KIND] = derived
    for spec in KIND_REGISTRY.with_template_provider():
        if requested is not None and spec.kind not in requested:
            continue
        variants = _provided_templates(item, spec)
        if variants:
            result[spec.kind] = variants
    return result


def _listed_kinds(item, templates):
    """The lesson's own templates without the kinds of abilities it does not list, else unchanged.

    Only a lesson with an explicit ability list is filtered (an empty one keeps nothing); kinds the registry
    does not know stay as they are. Stored questions and snapshots of a dropped kind are history.
    """
    abilities = item.get("abilities") if isinstance(item, dict) else None
    if not isinstance(templates, Mapping) or not isinstance(abilities, (list, tuple)):
        return templates
    return {kind: value for kind, value in templates.items()
            if kind not in KIND_ABILITIES or KIND_ABILITIES[kind] in abilities}


def practice_kind_allowed(item, kind):
    """Whether reviewed practice of ``kind`` may be bound to ``item``.

    The kind belongs to the lesson's family (or its pronunciation domain) and
    asks for an ability the lesson has: added practice never creates a memory
    ability. _reviewed_templates skips a bound kind that breaks this (an ability the lesson
    no longer lists); content tools use the same rule to refuse such a question before it is merged.
    """
    allowed = (PRONUNCIATION_KINDS if item.get("domain") == "pronunciation" else
               WORD_KINDS if item["family"] == "word" else GRAMMAR_KINDS)
    return kind in allowed and KIND_ABILITIES[kind] in item.get("abilities", [])


_PLAIN_ATOMS = (str, int, float, bool, type(None))


def _copy_json_tree(value):
    """Independent deep copy for plain JSON-shaped trees; falls back to deepcopy for other types."""
    typ = type(value)
    if typ in _PLAIN_ATOMS:
        return value
    if typ is dict:
        return {k: (v if type(v) in _PLAIN_ATOMS else _copy_json_tree(v)) for k, v in value.items()}
    if typ is list:
        return [v if type(v) in _PLAIN_ATOMS else _copy_json_tree(v) for v in value]
    return deepcopy(value)


def _sentence_lesson(item, binding):
    return (binding is not None and binding.get("item_revision") == item.get("revision")
            and item.get("family") == "word" and item.get("domain") != "pronunciation"
            and item.get("approved", True) is True
            and not any(item.get(k) for k in ("ai_generated", "personal_revision", "personal_reading",
                                              "dictionary_only", "local_edit", "pending_practice"))
            and practice_kind_allowed(item, SENTENCE_READING_KIND))


def _check_sentence(item, raw):
    """Only a reviewed, focused recognition of this exact written word."""
    if not isinstance(raw, dict) or set(raw) - {
            "prompt", "task", "feedback", "answer", "choices", "input_mode", "safe",
            "practice", OPTION_NOTES_KEY}:
        raise ValueError("Unexpected sentence reading fields")
    meta = checked_practice(raw, target_id=item["id"])
    title, answer = item.get("title"), item.get("reading")
    prompt, options = raw.get("prompt"), raw.get("choices")
    if (not meta or meta["task_family"] != "reading_recognition"
            or meta.get("assessed_ids") != [item["id"]] or meta.get("coverage_scope") != "focused"
            or raw.get("input_mode") != "choice" or raw.get("safe") is not False
            or not all(isinstance(x, str) and x.strip() for x in
                       (prompt, title, answer, raw.get("task"), raw.get("feedback")))
            or raw.get("answer") != answer or _reading_normal(title) == _reading_normal(answer)
            or len(meta["target_spans"]) != 1 or meta["target_spans"][0]["quote"] != title
            or prompt.find(title) != prompt.rfind(title) or _normal(prompt) == _normal(title)
            or _reading_normal(answer) in _reading_normal(prompt + raw["task"])
            or not isinstance(options, list) or len(options) != 4 or answer not in options
            or not all(isinstance(c, str) and re.fullmatch("[ぁ-ゖァ-ヺー]+", c) for c in options)
            or len({_reading_normal(c) for c in options}) != len(options)
            or set(validate_option_notes(raw.get(OPTION_NOTES_KEY), options)) != set(options)):
        raise ValueError("Invalid focused sentence reading")


def _same_sentence(question, item, raw):
    # The slot and the saved opportunity ID are not provenance.
    source = question.get("practice_source")
    return (isinstance(source, dict) and type(source.get("schema_version")) is int
            and source == _practice_source(item, SENTENCE_READING_KIND, raw)
            and question.get("content_id") == question.get("target_id") == item["id"]
            and question.get("content_revision") == question.get("revision") == item["revision"]
            and question.get("ability") == "reading" and not question.get("local_edit")
            and not question.get("personal_rubric") and not question.get("ai_generated")
            and not question.get("personal_content_revision")
            and question.get("practice") == raw["practice"]
            and question["practice"].get("reviewed") is True
            and all(question.get(k) == raw[k] for k in ("prompt", "answer", "input_mode")))



def _reviewed_templates(item, *, kinds=None, copy_templates=True):
    """Reviewed append-only tasks for an exact lesson, without changing it.

    Existing template positions, revision, examples and saved queue snapshots
    remain owners. Missing packs and stale/custom lessons keep legacy behavior.
    """
    base = item.get("question_templates")
    extension = _practice_binding(item) if copy_templates else _practice_binding(item, transient=True)
    if extension is not None and base is None:
        base = _CONTENT.get("GRAMMAR_QUESTIONS", {}).get(item.get("id"))
    if (extension is not None and base is None and item.get("family") == "word"
            and item.get("id") in _CONTENT.get("LEGACY_WORD_IDS", ())
            and not item.get("dictionary_only")):
        # Keep the original variant slots ahead of the reviewed additions.
        base = {}
        for kind in AUTHORED_WORD_KINDS:
            if KIND_ABILITIES[kind] in item.get("abilities", []) and (kinds is None or kind in kinds):
                raw = _word_question(item, kind, 0)  # Legacy raw ignores variant.
                base[kind] = [_copy_json_tree(raw) for _ in range(4)]
    if base is None:
        return None  # No guessed template replacement for dictionary fallback.
    listed = _listed_kinds(item, base)
    if kinds is None and copy_templates:
        result = _copy_json_tree(listed)
    else:
        result = {
            kind: _copy_json_tree(rows) if copy_templates else rows
            for kind, rows in listed.items()
            if kinds is None or kind in kinds
        }
    # Never import this kind from the lesson's own template slots.
    result.pop(SENTENCE_READING_KIND, None)
    if extension is None:
        return result
    for kind, additions in extension.get("templates", {}).items():
        if kind == SENTENCE_READING_KIND and not _sentence_lesson(item, extension):
            continue
        if kinds is not None and kind not in kinds:
            continue
        if not practice_kind_allowed(item, kind):
            # a kind of an ability the lesson does not list (one a content update took away, or none at
            # all for a lesson that is only read) is skipped as if it did not exist. It never creates a memory
            # ability; new questions of such a kind are refused where they are authored (merge_question_batch).
            continue
        if not isinstance(additions, list):
            raise ValueError("Invalid practice extension templates")
        for raw in additions:
            if kind == SENTENCE_READING_KIND:
                _check_sentence(item, raw)
                continue
            if checked_practice(raw, target_id=item["id"]) is None:
                raise ValueError("Practice extension lacks reviewed metadata")
        if copy_templates:
            result.setdefault(kind, []).extend(_copy_json_tree(additions))
        else:
            result[kind] = [*result.get(kind, ()), *additions]
    return result


def _plain_sound_base(item, kind):
    """A base table whose sound inventory may come from the generated bank."""
    base = item.get("question_templates")
    if (not isinstance(base, Mapping) or kind in base or item.get("personal_revision")
            or _PRACTICE.get("schema_version", 1) != 1):
        return False
    content_id = item.get("id")
    retirements = practice_retirements()
    if not isinstance(retirements, Mapping):
        return False
    versions = retirements.get(content_id, {})
    if (not isinstance(versions, Mapping) or any(
            not isinstance(version, Mapping) or kind in version or any(
                not _valid_retired_fingerprints(values) for values in version.values())
            for version in versions.values())):
        return False
    return True


def _authored_sound_kinds(current):
    """One small shared projection for both sound filters, including old revisions."""
    if not isinstance(current, Mapping):
        return SOUND_KINDS
    history = current.get("history", {})
    if not isinstance(history, Mapping):
        return SOUND_KINDS
    found = set()
    for version in (current, *history.values()):
        if not isinstance(version, Mapping):
            return SOUND_KINDS
        authored = version.get("templates", {})
        if not isinstance(authored, Mapping):
            return SOUND_KINDS
        found.update(kind for kind in SOUND_KINDS if kind in authored)
    return frozenset(found)


def prefetch_sound_inventory(items, kind):
    """Keep only the presence of overrides, never the entire bank of templates."""
    if isinstance(_PRACTICE, _SHARDED_PRACTICE) and kind in SOUND_KINDS:
        words = {item["id"]: item for item in items
                 if item.get("family") == "word" and item.get("domain") != "pronunciation"
                 and isinstance(item.get("id"), str)}
        _PRACTICE.prefetch_items(words, include=lambda identity: _plain_sound_base(words[identity], kind),
                                 project=_authored_sound_kinds)


def _plain_sound_bank(item, kind):
    if not _plain_sound_base(item, kind):
        return False
    items = _PRACTICE.get("items", {})
    if not isinstance(items, Mapping):
        return False
    identity = item.get("id")
    if isinstance(_PRACTICE, _SHARDED_PRACTICE):
        ready = _PRACTICE.item_projection(identity, _authored_sound_kinds)
        if ready is not None:
            return kind not in ready
        return kind not in _authored_sound_kinds(_PRACTICE.read_item_once(identity) or {})
    return kind not in _authored_sound_kinds(items.get(identity, {}))


def active_practice_counts(item, *, kind=None):
    """Count the bank's non-retired templates without caching complete tables or copying their contents.

    None identifies a lesson with no template table. A present table with no
    active entries yields an empty dict and must not use the legacy builders.
    """
    if kind in SOUND_KINDS and _plain_sound_bank(item, kind):
        if not _vocab_sound.eligible(item, KIND_ABILITIES[kind]):
            return {}
        count_fn = (sound_questions.audio_word_template_count if kind == AUDIO_WORD_KIND
                    else sound_questions.reading_choice_template_count)
        count = count_fn(item, _word_pool())
        return {kind: count} if count else {}
    templates = _template_view(item, kinds=None if kind is None else {kind}, copy_templates=False)
    return _active_template_counts(item, templates, kind)


def related_inventory_counts(item, kind):
    """Share one shard decode across the non-sound filters of an ordinary lesson.

    Return explicit zeros for other applicable filters. Unbundled, legacy
    and edited lessons continue through the single-filter path.
    """
    if (not isinstance(_PRACTICE, _SHARDED_PRACTICE) or kind in SOUND_KINDS
            or str(item.get("id", "")).startswith("local:") or item.get("id") not in _PRACTICE.get("items", {})
            or item.get("personal_revision") or item.get("ai_generated")
            or item.get("instruction_status") == "instruction_missing"
            or not isinstance(item.get("question_templates"), Mapping)):
        return None
    allowed = (PRONUNCIATION_KINDS if item.get("domain") == "pronunciation" else
               WORD_KINDS if item.get("family") == "word" else GRAMMAR_KINDS)
    # Context choices live in their own large namespace. Loading them here
    # would make an unrelated filter read and retain every context shard.
    if kind not in allowed or kind == CONTEXT_CHOICE_KIND:
        return None
    kinds = set(allowed).difference(SOUND_KINDS, (CONTEXT_CHOICE_KIND,))
    try:
        templates = _template_view(item, kinds=kinds, copy_templates=False)
        counts = _active_template_counts(item, templates, None)
        if counts is None:
            return None
        active = set(question_kinds(item, templates=counts))
        return {name: counts[name] if name in active else 0 for name in kinds}
    except (ValueError, KeyError, TypeError):
        # A bad unrelated template must not disable the requested filter.
        return None


def _active_template_counts(item, templates, kind):
    if templates is None:
        return None
    retired = retired_practice_variants(item, templates)
    counts = {}
    for name, rows in templates.items():
        if (kind is not None and name != kind) or not isinstance(rows, (list, tuple)):
            continue
        count = sum(isinstance(raw, Mapping) and (name, i) not in retired for i, raw in enumerate(rows))
        if count:
            counts[name] = count
    return counts


NO_TEMPLATES = object()  # "not given": None is a real answer (a lesson without reviewed templates)


@content_cache
@lru_cache(maxsize=2048)
def _content_json_question_kinds(table_input_ids, content_json):
    """Cached full question_kinds tuple for a raw learning_content.content_json payload."""
    del table_input_ids  # included in the key so monkeypatched namespaces never hit stale entries
    return tuple(question_kinds(json.loads(content_json)))


def content_json_question_kinds(content_json):
    """Fast cached question_kinds(json.loads(content_json)) for batch-gate and queue checks."""
    return _content_json_question_kinds(tuple(map(id, _table_inputs())), content_json)


def question_kinds(content_id, dimension=None, *, ability=None, item=None, templates=NO_TEMPLATES):
    """The kinds this lesson can be asked in (optionally of one ability).

    ``templates``: practice_templates of this very lesson, when the caller
    already has them. Planning one lesson asks for its kinds once per ability
    and for its templates again each time; each of those copied the whole
    lesson and rebuilt every reviewed and generated task. With the templates
    given the lesson is only read.
    """
    if templates is NO_TEMPLATES:
        target = _item(content_id, item)
        templates = practice_templates(target)
    else:
        target = item or content_id
    if templates is not None:
        allowed = (PRONUNCIATION_KINDS if target.get("domain") == "pronunciation" else
                   WORD_KINDS if target["family"] == "word" else GRAMMAR_KINDS)
        kinds = [kind for kind in allowed if templates.get(kind)]
    elif target.get("domain") == "pronunciation":
        # Pronunciation has no inferred exercises or guessed distractors.
        kinds = []
    else:
        kinds = DICTIONARY_LESSON_KINDS if target.get("dictionary_only") else (
            AUTHORED_WORD_KINDS if target["family"] == "word" else GRAMMAR_KINDS)
        kinds = (*kinds, *(kind for kind in _GENERATED_KINDS if _sound_templates(target, kind)))
    wanted = ability or dimension
    copy_reading = (target["family"] == "word" and target.get("reading")
                    and _reading_normal(target["title"]) == _reading_normal(target["reading"]))
    return [k for k in kinds if (wanted is None or KIND_ABILITIES[k] == wanted)
            and not (copy_reading and k in READS_WRITTEN_FORM_KINDS)]


def _normal(text):
    text = unicodedata.normalize("NFKC", str(text)).strip()
    return re.sub(r"[\s。．.!！?？、,，]+", "", text)


def _space_normal(text):
    text = unicodedata.normalize("NFKC", str(text)).strip()
    text = re.sub(r"[。．.!！?？、,，]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _choice_whitespace_matters(question):
    if question.get("input_mode") != "choice":
        return False
    choices = [c for c in (question.get("choices") or question.get("options") or ()) if isinstance(c, str)]
    if len(choices) < 2:
        return False
    if question.get("kind") in PRONUNCIATION_KINDS:
        return any(" " in _space_normal(c) for c in choices)
    return len({_normal(c) for c in choices}) < len({_space_normal(c) for c in choices})


def _reading_normal(text):
    return "".join(chr(ord(c) - 0x60) if 0x30A1 <= ord(c) <= 0x30F6 else c for c in _normal(text))


def _typed_normal(text):
    """_normal with kanji numerals folded into digits (answer_policy.numbers): typed answers only."""
    return fold_numbers(_normal(text))


def _numbers_too(normal):
    return lambda value: fold_numbers(normal(value))


def typed_answer_normal(question):
    """The normal form the judge compares this question's answers in (both sides).

    By kind: the reading form (vocab_reading), the curated grammar fold (typed and ordered grammar),
    whitespace-preserving match for pronunciation/boundary choices whose options differ by spacing,
    else _normal; a typed answer (input_mode text) also folds kanji numerals. Comparison only.
    """
    kind = question.get("kind")
    spec = KIND_REGISTRY.get(kind) if isinstance(kind, str) else None
    grader = None if spec is None else spec.grader
    if grader is not None and grader.normalizer == "reading":
        normal = _reading_normal
    elif (question.get("family") == "grammar" and question.get("domain") != "pronunciation"
          and question.get("input_mode") in {"text", "reorder"}):
        normal = lambda value: _normal(_grammar_kana(str(value)))  # noqa: E731
    elif _choice_whitespace_matters(question):
        normal = _space_normal
    else:
        normal = _normal
    return _numbers_too(normal) if question.get("input_mode") == "text" else normal


def _grammar_kana(text):
    """Curated readings for these exact examples, not a general kanji guesser."""
    table = _CONTENT.get('GRAMMAR_READINGS', {})
    key = tuple(table.items())  # the table as it is now; its pattern is compiled once per table
    compiled = _GRAMMAR_FOLD.get(key)
    if compiled is None:
        forms = dict(key)
        compiled = (re.compile("|".join(re.escape(x) for x in sorted(forms, key=len, reverse=True)) or r"(?!)"),
                    forms)
        _GRAMMAR_FOLD.clear()
        _GRAMMAR_FOLD[key] = compiled
    pattern, forms = compiled
    return pattern.sub(lambda match: forms[match.group()], text)


_GRAMMAR_FOLD = {}


_LATIN = re.compile(r"[A-Za-z]")
# Particle kana typed by sound (wa/o/e) instead of the particle spelling.
_PARTICLE_SWAPS = (("わ", "は", "particle_ha_typed_wa"), ("お", "を", "particle_wo_typed_o"),
                   ("え", "へ", "particle_he_typed_e"))
_PARTICLE_SWAP_LIMIT = 8


def _unresolved_reason(question, answer, value, normal, accepted):
    """Diagnose a non-strict mismatch; an added code, never a new status."""
    raw = unicodedata.normalize("NFKC", str(answer))
    expected = [str(x) for x in question.get("accepted_answers", [question.get("answer", "")])]
    if _LATIN.search(raw) and not any(_LATIN.search(unicodedata.normalize("NFKC", x)) for x in expected):
        return "latin_in_kana"
    # A lexical は or へ can also be the first syllable of a noun. A kana
    # substitution alone cannot identify a particle in a vocabulary answer.
    if question.get("family") != "grammar":
        return "other_form"
    swaps = {typed: (particle, code) for typed, particle, code in _PARTICLE_SWAPS}
    positions = [index for index, char in enumerate(value) if char in swaps][:_PARTICLE_SWAP_LIMIT]
    for mask in range(1, 1 << len(positions)):
        chars, used = list(value), set()
        for bit, index in enumerate(positions):
            if mask >> bit & 1:
                particle, code = swaps[chars[index]]
                chars[index] = particle
                used.add(code)
        if normal("".join(chars)) in accepted:
            return next(code for _, _, code in _PARTICLE_SWAPS if code in used)
    return "other_form"


def _support(prompt, target, enabled=False, readings=None):
    """Only reviewed exact spans from the public question, never its answer."""
    known = deepcopy(_CONTENT.get('SUPPORT_READINGS', {}))
    if readings is not None:
        # New lessons provide explicit readings for their actual sentence.
        # Do not guess readings of arbitrary compounds from the old tiny map.
        known = {surface: (reading, None, "kanamemory-local-curriculum-v1")
                 for surface, reading in readings.items() if surface and reading}
    if target["family"] == "word":
        personal = target.get('personal_reading')
        known[target["title"]] = (target["reading"], None if personal else target.get("accent"),
                                   'personal-reading:' + personal['version_id'] if personal else
                                   target.get("reading_source_id", "kanamemory-learning-foundation-v1"))
    segments = []
    position = 0
    for match in re.finditer("|".join(re.escape(x) for x in sorted(known, key=len, reverse=True)) or r"(?!)", prompt):
        if match.start() > position:
            segments.append({"start": position, "end": match.start(), "surface": prompt[position:match.start()]})
        surface = match.group(); reading, accent, source = known[surface]
        segment = {"start": match.start(), "end": match.end(), "surface": surface,
                   "reading": reading, "reading_source_id": source, "role": "background",
                   "reading_safe": enabled, "accent_safe": enabled, "scope": "word"}
        if target.get('personal_reading') and surface == target.get('title'):
            segment['accent_safe'] = False
        if accent is not None:
            segment.update(accent_number=accent, accent_source_id="kanjium-pitch-accent",
                           accent_surface=surface, accent_reading=reading)
        segments.append(segment); position = match.end()
    if position < len(prompt):
        segments.append({"start": position, "end": len(prompt), "surface": prompt[position:]})
    return {"reviewed": True, "content_revision": target["revision"], "prompt": prompt,
            "reading_safe": enabled, "accent_safe": enabled, "audio_safe": enabled,
            "has_gap": "（　）" in prompt or "___" in prompt,
            "reading_ambiguity": False, "segments": segments if enabled else []}


def _bundled_teaching_target(target):
    """Only exact local teaching material may use automatic background spans."""
    if target.get("ai_generated") or target.get("dictionary_only"):
        return False
    original = get_learning_item(target.get("id"))
    if not original:
        return False
    fields = ("id", "family", "domain", "revision", "title", "reading", "instruction", "question_templates")
    candidate, authored = ({key: value.get(key) for key in fields} for value in (target, original))
    if candidate == authored:
        return True
    from .material_review import without_order_translations
    return without_order_translations(candidate) == without_order_translations(authored)


def _background_support(prompt, target, raw, kind, *, guided=False):
    from .question_support import background_support
    if guided or kind not in BACKGROUND_SUPPORT_KINDS:
        return None
    authored = raw.get("readings")
    explicit = _support(prompt, target, True, authored)["segments"] if isinstance(authored, dict) else []
    return background_support(prompt, target, raw, kind, explicit=explicit,
        bundled=_bundled_teaching_target(target), guided=guided)


def _legacy_word_lessons(item):
    # This path serves the original four lessons and conservative dictionary
    # recall. Expanded lessons own reviewed templates; cloning their full
    # catalogue just to obtain three old distractors is unnecessary work.
    return [] if item.get("dictionary_only") else [value for key in _CONTENT.get("LEGACY_WORD_IDS", ())
        if (value := get_learning_item(key)) is not None]


def _legacy_word_base(item):
    """The shared legacy word question; kind builders update a fresh copy."""
    # Every legacy word question needs these fields; a missing one fails here.
    form, _reading, meaning, _instruction = (item["title"], item["reading"], item["meaning"],
                                             item["instruction"])
    other_meanings = [x["meaning"] for x in _legacy_word_lessons(item)
                      if x["id"] != item["id"] and x["meaning"] != meaning]
    return dict(prompt=form, task="这个词在本课中的意思是？", answer=meaning,
                choices=[meaning, *other_meanings[:3]], feedback=meaning, safe=True)


def _word_question(item, kind, variant):
    if kind in _GENERATED_KINDS:
        if kind in SOUND_KINDS and sound_questions.is_known_variant(variant):
            return _known_sound_template(item, kind, variant)
        variants = _sound_templates(item, kind)
        if not variants:
            raise ValueError("No sound task is available for this word")
        return variants[variant % len(variants)]
    # Authored kinds build from the lesson's own fields in their family module
    # (question_kinds/vocab_choice, vocab_text).
    spec = KIND_REGISTRY.get(kind)
    if spec is None or spec.builder is None:
        return _legacy_word_base(item)
    return spec.builder(item, spec, _TEMPLATE_ENV, variant)


def _grammar_question(item, kind, variant):
    # Grammar lessons without reviewed templates use their original authored
    # variants through the family builder (question_kinds/grammar_meaning).
    spec = KIND_REGISTRY.get(kind)
    if spec is None or spec.builder is None:
        raise ValueError("No reviewed question templates are available")
    return spec.builder(item, spec, _TEMPLATE_ENV, variant)


def build_learning_question(content_id, kind=None, *, variant=0, guided=False, item=None, apply_review=True,
                            _practice_template=None, templates=NO_TEMPLATES, _defer_assessment=False):
    """``templates``: practice_templates of this lesson as the caller planned from it (the planning pass
    builds from the table its plan was chosen from); left out, the shared table of the lesson is read."""
    target = _item(content_id, item, copy=not apply_review)
    if apply_review:
        from .material_review import reviewed_item
        target = reviewed_item(target)
    if target.get("instruction_status") == "instruction_missing":
        raise ValueError("Learning material is not ready for this reading/sense")
    # One table for this build: its kinds are read from it (asking for the kinds alone copied the lesson
    # and built the same table a second time for every question).
    if templates is NO_TEMPLATES:
        templates = practice_templates(target)
    kinds = question_kinds(target, templates=templates)
    if not kinds:
        raise ValueError("No reviewed question templates are available")
    kind = kind or kinds[variant % len(kinds)]
    if kind not in kinds:
        raise ValueError(f"Question kind {kind!r} is not available for {target['id']}")
    if templates is not None:
        if kind == SENTENCE_READING_KIND and _practice_template is not None:
            # The old ordinal may be outside the new table. Check the digest below.
            raw = _practice_template
        else:
            raw = deepcopy(variant_template(target, kind, variant, templates))
        if kind in DERIVED_KINDS and not raw.get("audio_text"):
            raise ValueError("This meaning question cannot be heard as a whole")
        if _practice_template is not None:
            if _practice_source(target, kind, _practice_template) is None:
                raise ValueError("Unregistered frozen practice template")
            raw = deepcopy(_practice_template)
        if kind == SENTENCE_READING_KIND:
            # A caller-supplied table is a cache, not a new source of authority.
            binding = _practice_binding(target)
            if not _sentence_lesson(target, binding):
                raise ValueError("Unbound sentence reading")
            _check_sentence(target, raw)
            if _practice_template is None:
                rows = binding.get("templates", {}).get(kind, ())
                if (variant >= len(rows)
                        or _template_fingerprint(raw) != _template_fingerprint(rows[variant])):
                    raise ValueError("Wrong sentence reading slot")
        if pitch_practice.is_pitch_question(raw):
            if target.get("domain") != "pronunciation" or kind not in PRONUNCIATION_KINDS:
                raise ValueError("Pitch exercises require a pronunciation learning item")
            expected = pitch_practice.canonical_answer(raw)
            if raw.get("answer") != expected:
                raise ValueError("Pitch template answer disagrees with its reviewed model")
        if multi_cloze.is_cloze_question(raw):
            expected = multi_cloze.canonical_answer(dict(raw, target_id=target['id'],
                                                         ability=KIND_ABILITIES[kind]))
            if raw.get('answer') != expected:
                raise ValueError('Multi-gap answer disagrees with its reviewed combinations')
        if not raw.get("prompt") or not raw.get("answer") or not raw.get("feedback"):
            raise ValueError("A local question requires a prompt, answer and explanation")
        if raw.get("input_mode", "choice") == "choice":
            choices = raw.get("choices", [])
            if (len(choices) < 2 or len(set(choices)) != len(choices)
                    or raw["answer"] not in choices):
                raise ValueError("A choice template requires distinct options including the answer")
    else:
        raw = (_word_question if target["family"] == "word" else _grammar_question)(target, kind, variant)
    legacy_word_fields = (target['family'] == 'word' and (templates is None or
        target.get('question_templates') is None and 'practice' not in raw
        and raw == _word_question(target, kind, variant)))
    if (guided and target.get("question_templates") is None
            and target["family"] == "word" and kind == "vocab_meaning"
            and "practice" not in raw):
        example = target["instruction"]["example"]
        raw["prompt"] = (example if example != target["title"] else
                         f"{target['title']}（{target['reading']}）\n{target['meaning']}")
        raw["task"] = "对照讲解，选择例词在这里的意思。"
    # Legacy guides retain a small choice control, including dictionary recall.
    # Reviewed application tasks keep their actual input operation. Both remain
    # explicitly assisted exposure; their demonstration is never SRS evidence.
    practice = validate_practice(raw, target_id=target["id"])
    if (guided and practice is None and raw.get("input_mode", "choice") != "choice"
            and not pitch_practice.is_pitch_question(raw)):
        raw.update(input_mode="choice", choices=[raw["answer"], "还不清楚，回看讲解"],
                   task="对照上方示范，选择本题的表达。", safe=False)
    identity = f"{target['id']}|{target['revision']}|{kind}|{variant}|{'guided' if guided else 'retrieval'}"
    question_id = "learning:" + hashlib.sha256(identity.encode()).hexdigest()[:24]
    choices = list(raw.get("choices", []))
    random.Random(identity).shuffle(choices)
    prompt = raw["prompt"]
    mode = raw.get("input_mode", "choice")
    safe = bool(raw.get("safe") and mode == "choice" and not guided and kind in SAFE_SUPPORT_KINDS)
    # Appending private variants must not remove the old exact-span readings
    # from foundation lessons whose base templates are synthesized in code.
    explicit_readings = raw.get("readings", {}) if (target.get("question_templates") is not None or practice is not None) else None
    support = _support(prompt, target, safe, explicit_readings)
    if not safe:
        background = _background_support(prompt, target, raw, kind, guided=guided)
        if background:
            support = background
    result = {
        "id": question_id, "question_id": question_id,
        "target_id": target["id"], "content_id": target["id"],
        "family": target["family"], "ability": KIND_ABILITIES[kind],
        "dimension": KIND_ABILITIES[kind], "kind": kind, "label": KIND_LABELS[kind],
        "revision": target["revision"], "content_revision": target["revision"],
        "prompt": prompt, "task": raw.get("task", ""), "answer": raw["answer"],
        "accepted_answers": list(dict.fromkeys([raw["answer"], *raw.get("accepted_answers", [])])),
        "alternative_answers": raw.get("alternative_answers", []),
        "choices": choices, "options": choices, "input_mode": mode, "response": mode,
        "audio_text": raw.get("audio_text", ""),
        "optional_audio_text": prompt if safe else "",
        "support": support, "spans": support["segments"],
        "guide": (target["instruction"]["rule"] + "\n" + target["instruction"]["example"]
                  + "\n本题示范：" + (pitch_practice.answer_label(raw)
                      if pitch_practice.is_pitch_question(raw) else multi_cloze.answer_label(raw)
                      if multi_cloze.is_cloze_question(raw) else raw["answer"])) if guided else "",
        "feedback": raw["feedback"], "evidence_mode": "exposure_only" if guided else "primary",
        "strict": raw.get("strict", mode in ("choice", "reorder")),
        "known_wrong": raw.get("known_wrong", []), "guided": guided,
        "requires_audio": kind in LISTENING_KINDS,
        "exposure_group": target["id"] + ":" + target["revision"],
        "variant": variant,
    }
    if OPTION_NOTES_KEY in raw and raw[OPTION_NOTES_KEY] is not None:
        if mode != "choice":
            raise ValueError("Option notes require a choice template")
        result[OPTION_NOTES_KEY] = validate_option_notes(raw[OPTION_NOTES_KEY], choices)
    if practice is not None:
        result["practice"] = practice
        source = _practice_source(target, kind, raw)
        if kind == SENTENCE_READING_KIND and source is None:
            raise ValueError("Missing sentence reading source")
        if source is not None:
            result["practice_source"] = source
    if multi_cloze.is_cloze_question(raw):
        result['multi_cloze'] = multi_cloze.specification(raw)
        result.update(optional_audio_text='', audio_text='', requires_audio=False, has_gap=True)
        multi_cloze.validate_snapshot(result)
    if support.get("background_support_version"):
        result["background_support_version"] = support["background_support_version"]
    # Only the reviewed listening kind may speak a pronunciation stimulus.
    finisher = KIND_REGISTRY.get(kind).snapshot_finisher
    if finisher is not None:
        finisher(result, raw, target)
    if pitch_practice.is_pitch_question(raw):
        result.update(pitch_practice=pitch_practice.specification(raw), tests_pitch=True,
                      strict=True, audio_text="", optional_audio_text="", requires_audio=False)
        if result["pitch_practice"]["version"] in (2, 3):
            result["task"] = pitch_practice.public_task(result)
        pitch_practice.validate_snapshot(result)
    if 'prosody_cue' in raw:
        from .prosody_cue import validate_cue
        if target.get('domain') != 'pronunciation' or mode != 'choice' or practice is None or practice['task_family'] != 'prosody_observation':
            raise ValueError('A contour stimulus requires a reviewed pronunciation observation')
        result['prosody_cue'] = validate_cue(raw['prosody_cue'], prompt)
        result['tests_pitch'] = True
    if (practice is None and target["family"] == "grammar"
            and target.get("domain") != "pronunciation" and mode in {"text", "reorder"}):
        # Grammar application does not test kanji orthography. A correct kana
        # rendering must not be penalized merely for using an unconverted IME.
        result["accepted_answers"] = list(dict.fromkeys([
            *result["accepted_answers"], _grammar_kana(raw["answer"])]))
    if "order_translation" in raw:
        reference = raw["order_translation"]
        if reference is not None:
            from .order_translations import validate_order_translation
            source = learning_order_translation_source({**raw, **result})
            if source is None:
                raise ValueError("An experimental translation requires a complete local sentence source")
            reference = validate_order_translation(reference, source_text=source, source_translation="")
        # Separate metadata, never a support channel, answer or identity input.
        result["order_translation"] = reference
    from .learning_conditions import for_question
    result.update(for_question(result))
    from .question_dependencies import attach as attach_field_dependencies
    attach_field_dependencies(result, target, templates=not legacy_word_fields)
    if apply_review:
        # New and guided questions use the same reviewed presentation as a
        # pending stored question. This never changes an existing snapshot.
        from .material_review import reviewed_question
        result = reviewed_question(result)
    from .personal_question import apply as apply_personal_rubric
    result = apply_personal_rubric(result, target)
    if not guided and not _defer_assessment:
        from .assessment_contract import for_question as assessment_contract
        result["assessment_contract"] = assessment_contract(result)
    return result


def reorder_cue(question) -> str:
    """The first block a cued reorder prompt already shows (李さんは ＿＿ ＿＿), else "".

    Only when the shown text is one of the blocks and the prompt has exactly one
    blank per remaining block: then the blanks ask for the other blocks alone.
    A blank is a run of two or more underscores (＿＿＿＿ is one blank, not two).
    """
    from .word_blocks import reorder_cue_index
    index = reorder_cue_index(question)
    return question["choices"][index] if index is not None else ""


_KANJI_CHAR = re.compile(r"[㐀-䶿一-鿿豈-﫿々]")
# Compiled reading forms of the questions judged last (built when an answer is judged, never before).
# Their readings come from the course word table (result_readings): dropped with it (content_caches).
_READING_FORMS = {}
_READING_FORMS_SIZE = 16
register_content_cache(lambda: _READING_FORMS.clear(), "learning_questions._READING_FORMS")


def _reading_forms(question):
    """The right answers as compiled pieces (reading_form_answers.compile_form); only when an answer is judged.

    The answer's standard spelling when the content gives one (reviewed_answer_form), read from the kana
    answer or from answer_reading (result_readings.word_spans), else typed as it stands. Then each accepted
    answer with kanji, with the readings its result page shows (result_readings.annotation_reader) when the
    content's own kana forms confirm them (reading_form_answers.agrees: the all-kana accepted answers, a kana
    answer, answer_reading); unconfirmed spans are dropped. An accepted answer that is already one spelling
    of a form found before is skipped (most listed answers are spellings of one sentence). Pieces are
    normalised with _typed_normal only (kanji numerals folded): the curated single-kanji fold
    (_grammar_kana) belongs to the exact comparison, never to a reading form. The last few questions' forms are kept (_READING_FORMS).
    """
    answer = question.get("answer")
    accepted = question.get("accepted_answers", [answer])
    texts = list(dict.fromkeys(x for x in (accepted if isinstance(accepted, list) else [answer])
                               if isinstance(x, str)))
    form = reviewed_answer_form(question)
    display = form.get("answer_display", "").strip()
    reading = answer if reading_form_answers.all_kana(answer) else form.get("answer_reading", "").strip()
    # What the forms are built from, so that other content (a library installed or removed while the app
    # runs) never reuses them: the lesson, kind and template, the answers and the standard spelling.
    source = question.get("practice_source")
    key = (question.get("target_id"), question.get("kind"),
           source.get("template_sha256") if isinstance(source, dict) else None,
           answer, tuple(texts), display, reading)
    if key in _READING_FORMS:
        _READING_FORMS[key] = _READING_FORMS.pop(key)  # most recent last
        return _READING_FORMS[key]
    from .result_readings import annotation_reader, word_spans
    references = [*(x for x in texts if reading_form_answers.all_kana(x)), *([reading] if reading else [])]
    forms, complete = [], []  # complete: forms whose every kanji has a reading

    def add(text, spans):
        pieces = reading_form_answers.compile_form(text, spans, _typed_normal)
        forms.append(pieces)
        if reading_form_answers.reads_every_kanji(text, spans):
            complete.append(pieces)

    if display and display not in texts:
        add(display, word_spans(display, reading) if reading else [])
    read = annotation_reader(question)
    for text in sorted((x for x in texts if _KANJI_CHAR.search(x)), key=lambda x: -len(_KANJI_CHAR.findall(x))):
        if any(reading_form_answers.walk(_typed_normal(text), pieces) for pieces in complete):
            continue  # one spelling of a form whose every kanji has its confirmed reading
        spans = read(text)
        if reading_form_answers.clean_spans(text, spans) and reading_form_answers.agrees(
                text, spans, references, _typed_normal):
            add(text, spans)
    forms = tuple(forms)
    _READING_FORMS[key] = forms
    while len(_READING_FORMS) > _READING_FORMS_SIZE:
        del _READING_FORMS[next(iter(_READING_FORMS))]
    return forms


def _reading_form_match(question, answer):
    """The typed answer (normalised with _typed_normal, never the single-kanji fold) is one reading form."""
    plain = _typed_normal(answer)
    return any(reading_form_answers.walk(plain, pieces) for pieces in _reading_forms(question))


def _targeted_correction_match(question, answer, value, normal, accepted, known_wrong, *, typed, reading_forms):
    """For aligned targeted_correction cards, splice a local-only entry into its prompt slot.

    Returns ``(status, matched_value)`` where ``status`` is ``"correct"``, ``"known_wrong"`` or ``None``.
    Explicit raw ``known_wrong`` entries are never overridden; only entries that did not already match
    as a full sentence are spliced.
    """
    from .question_kinds.grammar_production import correction_slot
    if question.get("kind") != "targeted_correction" or value in known_wrong:
        return None, ""
    slot = correction_slot(question, normal=normal)
    if slot is None:
        return None, ""
    spliced_raw = f"{slot[0]}{answer}{slot[2]}"
    spliced_value = normal(spliced_raw)
    if not spliced_value or spliced_value == value:
        return None, ""
    if spliced_value in known_wrong:
        return "known_wrong", spliced_value
    script_fold = (typed and "targeted_correction" in answer_overlay.SCRIPT_FOLD_KINDS
                   and answer_overlay.fold_katakana(spliced_value)
                   in {answer_overlay.fold_katakana(x) for x in accepted})
    if spliced_value in accepted or script_fold or (
            reading_forms and reading_form_answers.applies(question)
            and _reading_form_match(question, spliced_raw)):
        return "correct", spliced_value
    return None, ""


def correction_partial_refusal(question: dict, answer, *, policy=None) -> str | None:
    """Pre-submit refusal guard for non-aligned targeted_correction cards given a short fragment.

    When a targeted_correction card cannot accept local-only input (no single aligned slot) and has a
    sentence-length canonical answer, an obvious short partial entry that matches neither accepted nor
    known-wrong answers is refused before grading so the learner is asked to write the full sentence
    rather than silently penalized.
    """
    from .question_kinds.grammar_production import PARTIAL_CORRECTION_REFUSAL, correction_slot
    if not isinstance(question, dict) or question.get("kind") != "targeted_correction":
        return None
    if question.get("input_mode") != "text":
        return None
    if question.get("personal_rubric", {}).get("method") == "reviewed-exact-rubric-v1":
        return None
    if question.get("assessment_blocked_reason"):
        return None
    if isinstance(answer, (list, tuple)):
        answer = "".join(map(str, answer))
    from .material_review import reviewed_question
    question = reviewed_question(question)
    policy = policy if policy is not None else answer_source.policy_for(question)
    if policy is not None:
        question = answer_overlay.view(question, policy)
    normal = typed_answer_normal(question)
    if correction_slot(question, normal=normal) is not None:
        return None
    value = normal(answer)
    target = normal(question.get("answer", ""))
    if not value or len(target) < 6 or len(value) * 2 > len(target):
        return None
    accepted = {normal(x) for x in question.get("accepted_answers", [question.get("answer", "")])}
    known_wrong = {normal(x) for x in question.get("known_wrong", [])}
    if value in known_wrong or value in accepted:
        return None
    if (answer_overlay.fold_katakana(value) in {answer_overlay.fold_katakana(x) for x in accepted}
            or (reading_form_answers.applies(question) and _reading_form_match(question, answer))):
        return None
    return PARTIAL_CORRECTION_REFUSAL


def _incomplete_reorder(question, value, normal, cue):
    """True when a closed block reorder submission omits one or more required blocks."""
    if question.get("input_mode") != "reorder":
        return False
    choices = [c for c in (question.get("choices") or ()) if isinstance(c, str)]
    if len(choices) < 2:
        return False
    total_len = sum(len(normal(c)) for c in choices)
    min_len = total_len - (len(normal(cue)) if cue else 0)
    return min_len > 0 and len(value) < min_len


def matches_current_meaning(item, question, templates=None):
    """A marked sentence may use a different surface from the headword. Never infer a conjugation."""
    return (question.get("kind") == "vocab_meaning" and bool(_kana_form_meaning(question))
            and matches_current_word_template(item, question, templates))


def matches_current_word_template(item, question, templates=None):
    """Require the same active exercise and marked occurrence, even across same-revision edits."""
    kind = question.get("kind")
    variant = question.get("variant")
    if (type(variant) is not int or variant < 0 or not item.get("reading")
            or kind not in ("vocab_meaning", "vocab_orthography", "vocab_reading", "vocab_recall",
                            READING_CHOICE_KIND, AUDIO_WORD_KIND, _vocab_choice.AUDIO_MEANING_KIND,
                            _vocab_choice.LISTENING_COMPREHENSION_KIND)
            or item.get("id") != question.get("target_id") or item.get("revision") != question.get("revision")):
        return False
    try:
        if ambiguous_sound_question(question):
            return False
        if kind in SOUND_KINDS and sound_questions.is_known_variant(variant):
            # Encoded sound variants name generated choices, never a slot in the bank.
            current = _known_sound_template(item, kind, variant)
        else:
            table = templates if templates is not None else practice_templates(item)
            if isinstance(table, dict):
                rows = table.get(kind, ())
                if (kind, variant) in retired_practice_variants(item, table):
                    return False
            elif table is None and kind in SOUND_KINDS:
                rows = _sound_templates(item, kind)
            else:
                return False
            if variant >= len(rows):
                return False
            current = rows[variant]
        if not isinstance(current, dict) or current.get("task", "") != question.get("task", ""):
            return False
        if kind in (AUDIO_WORD_KIND, _vocab_choice.LISTENING_COMPREHENSION_KIND):
            # A reordered display is fine, a substituted distractor is a different contrast.
            if sorted(current.get("choices", ())) != sorted(question.get("choices", ())):
                return False
        if kind in (AUDIO_WORD_KIND, _vocab_choice.AUDIO_MEANING_KIND, _vocab_choice.LISTENING_COMPREHENSION_KIND):
            if (not current.get("audio_text") or current["audio_text"] != question.get("audio_text")
                    or current.get("input_mode", "choice") != "choice" or question.get("input_mode") != "choice"):
                return False
        return all(current.get(k) == question.get(k) for k in ("prompt", "practice", "answer"))
    except (KeyError, ValueError, TypeError):
        return False


def reviewed_meaning_background(item, question, word_id):
    """Require the current exercise, its authored background and its keyed dependency to agree."""
    from .material_review import item_fingerprint
    source = question.get("practice_source")
    if (question.get("kind") != "vocab_meaning" or not isinstance(source, dict)
            or source.get("item_fingerprint") != item_fingerprint(item)
            or question.get("local_edit") or question.get("personal_rubric")
            or question.get("personal_content_revision") or item.get("personal_revision")
            or item.get("ai_generated") or reviewed_practice_context(question) is None):
        return False
    templates = practice_templates(item)
    if not templates or not matches_current_word_template(item, question, templates):
        return False
    kind = question["kind"]
    raw = templates[kind][question["variant"]]
    background = raw["practice"].get("background_ids")
    if (source.get("template_sha256") != template_fingerprint(raw)
            or not isinstance(background, list) or word_id not in background):
        return False
    requirements = _dependency_requirements(item["id"], kind, raw)
    return bool(requirements and word_id in requirements.get("words", ()))


def has_single_choice_answer(question):
    """A contrast or self-check may show a single answer only if effective grading agrees."""
    choices = question.get("choices")
    answer = question.get("answer")
    if (not isinstance(choices, (list, tuple)) or not 2 <= len(choices) <= 6
            or not all(isinstance(c, str) and c.strip() == c and c for c in choices)
            or len(set(choices)) != len(choices) or answer not in choices):
        return False
    return all(grade_learning_answer(question, choice).get("correct") is (choice == answer) for choice in choices)


def grade_learning_answer(question: dict, answer, *, reading_forms: bool = True, policy=None) -> dict:
    """Judge a typed or chosen answer of a question snapshot.

    The answer policy is the effective one (answer_policy.overlay.effective): the question's strict,
    accepted and known-wrong answers with the installed overlay row of its own template and, for
    vocab_recall, the lesson reading; read now, never stored. ``policy``: that policy when the
    caller already has it. A typed answer also matches with kanji numerals as digits; a typed grammar
    answer may use either kana script unless it is a known-wrong answer as written.
    Edit distance is a presentation aid only. It never supplies a negative example.
    reading_forms=False: the judge before 2026-11-18, without answers that write kanji words as their
    readings (reading_form_answers). Only for checking a result stored by that judge.
    """
    from .material_review import reviewed_question
    question = reviewed_question(question)
    if question.get("bridge_key") and not question.get("assessment_blocked_reason"):
        from .bridge_tasks import grade
        return grade(question, answer)
    if multi_cloze.is_cloze_question(question):
        reason = question.get('assessment_blocked_reason')
        if isinstance(reason, str) and reason:
            return {'status': 'unresolved', 'correct': None, 'message': reason, 'scorable': False}
        return multi_cloze.grade_answer(question, answer)
    if pitch_practice.is_pitch_question(question):
        reason = question.get("assessment_blocked_reason")
        if isinstance(reason, str) and reason:
            return {"status": "unresolved", "correct": None, "message": reason, "scorable": False}
        return pitch_practice.grade_answer(question, answer)
    if isinstance(answer, (list, tuple)):
        answer = "".join(map(str, answer))
    local = scoring_changed(question)
    personal = question.get('personal_rubric', {}).get('method') == 'reviewed-exact-rubric-v1' or local
    # A reviewed personal rubric keeps its own exact answer set (personal_question): no overlay.
    policy = None if personal else policy if policy is not None else answer_source.policy_for(question)
    if policy is not None:
        question = answer_overlay.view(question, policy)
    # Kind-specific grading steps (question_kinds/vocab_text); None is generic.
    kind = question["kind"]
    spec = KIND_REGISTRY.get(kind) if isinstance(kind, str) else None
    grader = None if spec is None else spec.grader
    normal = typed_answer_normal(question)
    typed = question.get("input_mode") == "text"
    value = normal(answer)
    if not value:
        return {"status": "empty", "correct": None, "message": "请先作答。", "scorable": False}
    reason = question.get("assessment_blocked_reason")
    if isinstance(reason, str) and reason:
        return {"status": "unresolved", "correct": None, "message": reason, "scorable": False}
    retired = {_typed_normal(x) if typed else normal(x) for x in question.get("retired_ambiguous_answers", [])}
    if value in retired:
        return {"status": "unresolved", "correct": None,
                "message": "旧题的这个选项也可成立，不能作为错误答案。本次不调整复习间隔。", "scorable": False,
                "unresolved_reason": "retired_ambiguous"}
    if grader is not None and grader.visible_answer is not None:
        visible = grader.visible_answer(question, normal)
        if visible is not None:
            return visible
    if answer_overlay.accepted_without_credit(policy, question, answer, normal):
        from .assessment_policy import UNRESOLVED_REASON_MESSAGES
        return {"status": "unresolved", "correct": None, "scorable": False,
                "unresolved_reason": "accepted_unscored", "message": UNRESOLVED_REASON_MESSAGES["accepted_unscored"]}
    accepted = {normal(x) for x in question.get("accepted_answers", [question["answer"]])}
    cue = reorder_cue(question)
    if cue:
        # The prompt already shows the first block: the remaining blocks in order are the same answer
        # as tapping the shown block first (0.34.0 native retest).
        accepted |= {normal(x[len(cue):]) for x in question.get("accepted_answers", [question["answer"]])
                     if isinstance(x, str) and x.startswith(cue) and x[len(cue):].strip()}
    if personal:
        if local and value in accepted:
            return {"status": "correct", "correct": True, "scorable": True, "message": question["feedback"]}
        # These are explicitly reviewed alternatives for this exact target and
        # context, separate from dictionary readings for another usage. The
        # store still rederives eligibility before granting scheduling credit.
        from .personal_question import grade
        return grade(question, value, normal)
    if grader is not None and grader.match is not None:
        # Only the installed, fingerprint-bound row can authorize another
        # reading. Historical snapshots also listed dictionary alternatives.
        reviewed = policy.row.get("accepted", ()) if policy and policy.row else ()
        matched, accepted = grader.match(question, value, normal, accepted, reviewed=reviewed)
        if matched is not None:
            return matched
    known_wrong = {normal(x) for x in question.get("known_wrong", [])}
    # the typed grammar kinds test the grammar, not the kana script (a romaji draft cannot mix scripts).
    script_fold = (typed and kind in answer_overlay.SCRIPT_FOLD_KINDS and value not in known_wrong
                   and answer_overlay.fold_katakana(value) in {answer_overlay.fold_katakana(x) for x in accepted})
    if value in accepted or script_fold or (
            reading_forms and value not in known_wrong and reading_form_answers.applies(question)
            and _reading_form_match(question, answer)):
        return {"status": "correct", "correct": True, "message": question.get("feedback", "正确。"), "scorable": True}
    # A started draft survives a catalogue update. A second valid option in
    # its frozen choices cannot establish a miss, even on a strict question.
    if (kind in SOUND_KINDS and isinstance(answer, str) and question.get("input_mode") == "choice"
            and ambiguous_sound_question(question, selected=answer)):
        from .assessment_policy import UNRESOLVED_REASON_MESSAGES
        return {"status": "unresolved", "correct": None, "scorable": False,
                "message": UNRESOLVED_REASON_MESSAGES["retired_ambiguous"],
                "unresolved_reason": "retired_ambiguous"}
    spliced_status, spliced_value = _targeted_correction_match(
        question, answer, value, normal, accepted, known_wrong, typed=typed, reading_forms=reading_forms)
    if spliced_status == "correct":
        return {"status": "correct", "correct": True, "message": question.get("feedback", "正确。"), "scorable": True}
    from .answer_input import invalid_romaji_submission
    invalid_romaji = invalid_romaji_submission(question, answer) if typed else None
    incomplete_reorder = _incomplete_reorder(question, value, normal, cue)
    if (question.get("strict") or value in known_wrong or spliced_status == "known_wrong"
            or invalid_romaji is not None or incomplete_reorder):
        message = question.get("feedback", "请核对答案。")
        lookup = spliced_value if spliced_status == "known_wrong" else value
        own = answer_overlay.row_feedback(policy, lookup, normal) if policy is not None else ""
        if own:
            # The row's feedback for this very wrong answer comes before the template's own.
            message = own + ("\n" + message if isinstance(message, str) and message.strip() else "")
        elif invalid_romaji is not None:
            prefix = f"包含无效罗马音组合（{invalid_romaji[:24]}）。"
            message = prefix + ("\n" + message if isinstance(message, str) and message.strip() else "")
        elif incomplete_reorder:
            prefix = "词块未选完整。"
            message = prefix + ("\n" + message if isinstance(message, str) and message.strip() else "")
        result = {"status": "incorrect", "correct": False, "message": message, "scorable": True}
        if grader is not None:
            result.update(grader.incorrect_fields)
        return result
    return {"status": "unresolved", "correct": None,
            "message": "你的表达可能有其它合理写法。本题暂不计入复习，请与示例核对。", "scorable": False,
            "unresolved_reason": _unresolved_reason(question, answer, value, normal, accepted)}

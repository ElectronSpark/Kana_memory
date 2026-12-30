"""Derived word/grammar/kana dependencies of shared teaching examples (optional v1 namespace).

Pure rules: no Toga, learner database, clock, platform or app import.
The optional teaching namespace ``example_dependencies`` (version 1) is::

    {"schema_version": 1, "examples": {example_id: requirements}}

where each ``requirements`` mapping uses the same bounded fields as
``question_dependencies``: ``words``, ``grammar``, ``kana`` (content ids) and
``oov`` (unmatched word surfaces). Empty lists are omitted.

The namespace is never required: when absent or missing an example, callers
fall back cleanly to explicit ``references`` on that example. It is loaded
lazily on first access, never at import time.
"""
from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache

from .content_caches import content_cache

NAMESPACE = "example_dependencies"
SCHEMA_VERSION = 1
DEPENDENCY_ID_FIELDS = ("words", "grammar", "kana")
DEPENDENCY_FIELDS = (*DEPENDENCY_ID_FIELDS, "oov")
_MAX_ENTRIES = 40
_MAX_ID_CHARS = 1024
_MAX_SURFACE_CHARS = 64


class ExampleDependencyError(ValueError):
    """An example_dependencies entry or namespace breaks the v1 schema."""


def validate_requirements(value):
    """Validate one example's dependency dict: {"words"/"grammar"/"kana": [ids], "oov": [surfaces]}."""
    if not isinstance(value, Mapping) or set(value) - set(DEPENDENCY_FIELDS):
        raise ExampleDependencyError("Invalid example dependency requirements")
    for field, values in value.items():
        limit = _MAX_SURFACE_CHARS if field == "oov" else _MAX_ID_CHARS
        if (
            not isinstance(values, list)
            or len(values) > _MAX_ENTRIES
            or any(not isinstance(v, str) or not v.strip() or len(v) > limit for v in values)
            or len(set(values)) != len(values)
        ):
            raise ExampleDependencyError("Invalid example dependency list: " + field)
    return value


def validate_namespace(value):
    """Validate the whole optional namespace (v1): {"schema_version": 1, "examples": {example_id: reqs}}."""
    if (
        not isinstance(value, Mapping)
        or set(value) != {"schema_version", "examples"}
        or type(value["schema_version"]) is not int
        or value["schema_version"] != SCHEMA_VERSION
        or not isinstance(value["examples"], Mapping)
    ):
        raise ExampleDependencyError("Unsupported example dependencies namespace")
    for example_id, entry in value["examples"].items():
        if (
            not isinstance(example_id, str)
            or not example_id.strip()
            or len(example_id) > _MAX_ID_CHARS
            or any(c.isspace() for c in example_id)
        ):
            raise ExampleDependencyError("Invalid example dependency id")
        validate_requirements(entry)
    return value


@content_cache
@lru_cache(maxsize=1)
def _loaded_examples() -> Mapping:
    from .content_pack import load_namespace

    raw = load_namespace(NAMESPACE, {})
    if not isinstance(raw, Mapping) or raw.get("schema_version") != SCHEMA_VERSION:
        return {}
    examples = raw.get("examples")
    return examples if isinstance(examples, Mapping) else {}


def example_requirements(example_id: str) -> Mapping | None:
    """Validated dependency requirements for one example_id, or None when absent/invalid."""
    if not isinstance(example_id, str) or not example_id:
        return None
    entry = _loaded_examples().get(example_id)
    if entry is None:
        return None
    try:
        return validate_requirements(entry)
    except ExampleDependencyError:
        return None


def teaching_requirements(text, reviewed_identity=None):
    """Prefer the original text identity, then a confirmed replacement in the current lesson."""
    from .example_catalogue import example_identity
    identity = example_identity(text)
    requirements = example_requirements(identity)
    if requirements is None and reviewed_identity is not None:
        replacement = reviewed_identity(text)
        if replacement and replacement != identity:
            return replacement, example_requirements(replacement)
    return identity, requirements


def unlearned_dependencies(
    example_id: str,
    target_id: str,
    known_ids,
    *,
    reference_targets=(),
    requirements: Mapping | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return ``(missing_ids, oov_surfaces)`` an example requires beyond ``target_id`` and ``known_ids``.

    Combines explicit ``reference_targets`` with derived ``example_dependencies``
    (or an explicit ``requirements`` override for tests). The target lesson
    itself is never counted as unlearned.
    """
    known = frozenset({target_id, *known_ids}) if target_id else frozenset(known_ids)
    needed = {cid for cid in reference_targets if isinstance(cid, str) and cid}
    reqs = example_requirements(example_id) if requirements is None else requirements
    oov: tuple[str, ...] = ()
    if isinstance(reqs, Mapping):
        for field in DEPENDENCY_ID_FIELDS:
            for cid in reqs.get(field, ()):
                if isinstance(cid, str) and cid:
                    needed.add(cid)
        raw_oov = reqs.get("oov", ())
        if raw_oov:
            oov = tuple(s for s in raw_oov if isinstance(s, str) and s.strip())
    if target_id:
        needed.discard(target_id)
    missing = tuple(sorted(cid for cid in needed if cid not in known))
    return missing, oov


def is_example_ready(
    example_id: str,
    target_id: str,
    known_ids,
    *,
    reference_targets=(),
    requirements: Mapping | None = None,
) -> bool:
    """True when every referenced/derived word, grammar, kana and OOV surface is known."""
    missing, oov = unlearned_dependencies(
        example_id,
        target_id,
        known_ids,
        reference_targets=reference_targets,
        requirements=requirements,
    )
    return not missing and not oov

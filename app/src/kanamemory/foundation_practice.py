"""Small steps within the first two course stages. No extra mastery state."""
from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache

from .content_caches import content_cache


@content_cache
@lru_cache(maxsize=1)
def foundation_ids():
    from .content_pack import load_namespace
    from .main_route_order import ORDER_KEY, order_ids

    path = load_namespace("study_path_catalog", {})
    order = path.get(ORDER_KEY) if isinstance(path, Mapping) else None
    if not isinstance(order, (list, tuple)):
        return frozenset()
    stages = [stage for stage in order if isinstance(stage, Mapping)
              and stage.get("id") in ("stage:foundation_1", "stage:foundation_2")]
    return frozenset(order_ids(stages))


def applies(item):
    return (not item.get("personal_revision") and not item.get("ai_generated")
            and item.get("id") in foundation_ids())


def load_band(question, candidate):
    """Public workload within a scaffold. Never inspect the solution or option order."""
    mode = candidate["input_mode"]
    if candidate["family"] == "translation_wordbank":
        return 2
    if mode == "reorder":
        parts = question.get("choices")
        count = len(parts) if isinstance(parts, (tuple, list)) else 0
        return 0 if count <= 4 else 1 if count <= 6 else 2
    if mode == "multi_cloze":
        return 2
    if candidate["family"] == "polite_stem_completion":
        return 0
    prompt = question["prompt"]
    if len(prompt) > 36 or prompt.count("\n") > 1:
        return 2
    if ("\n" in prompt or len(prompt) > 15 or candidate["kind"] in
            ("vocab_context_choice", "controlled_sentence_production", "grammar_transform")):
        return 1
    return 0


def self_contained(content_id, candidate, template):
    """Only reward a reviewed scene. A short prompt alone cannot prove it is sufficient."""
    if candidate["kind"] == "vocab_context_choice" or candidate["family"] == "polite_stem_completion":
        return True
    if template is None or candidate["kind"] not in ("grammar_cloze", "grammar_reorder", "vocab_usage"):
        return False
    from .answer_policy.source import row
    from .learning_questions import template_fingerprint
    policy = row(content_id, candidate["kind"], template_fingerprint(template))
    return bool(policy and policy.get("fold"))


def rank(candidate, successes, *, support=False):
    """Light start, one change of scene, then independent use and ordinary rotation."""
    if successes >= 3:
        return (0, 0, 0)
    band = candidate["load_band"]
    needs_cue = not candidate["self_contained"]
    if support or not successes:
        return (band == 2, needs_cue, band)
    if successes == 1:
        # An actual partial response beats guessing another word's spelling.
        if candidate["family"] == "polite_stem_completion":
            return (0, 0, 0)
        if candidate["stage"] == 0:
            return (band == 2, needs_cue, abs(band - 1))
        return (1, needs_cue, band)
    # Independent production first in a short sentence, before long dialogues.
    # Choice-only learners can also move on to richer material.
    if candidate["stage"] == 2:
        return (band == 2, needs_cue, band)
    return (abs(band - 1), needs_cue, 0)

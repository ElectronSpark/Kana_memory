"""Use reviewed exercises of the same lesson without rewriting an enrolment.

Teaching checkpoints, ability additions and past observations bind the original
snapshot. A later exercise keeps its actual catalogue revision. Its additional
enrolment marker is only a lookup hint, never authority to grade a different task.
"""
from __future__ import annotations

from . import learning_content, learning_questions, material_review


def compatible_background_word(saved, current):
    """A saved lesson may cover only the word intended by the current grammar task."""
    if not saved or not current or current.get("family") != "word" or not current.get("revision"):
        return False
    for abilities in (saved.get("abilities"), current.get("abilities")):
        if not isinstance(abilities, (list, tuple)) or not all(isinstance(a, str) for a in abilities):
            return False
    if set(saved["abilities"]) != set(current["abilities"]):
        return False
    if saved.get("revision") == current["revision"]:
        return all(saved.get(key) == current.get(key)
                   for key in ("id", "family", "domain", "title", "reading", "meaning"))
    return _current(saved, current=current) is not None


def _current(saved, *, current=None):
    if (not saved or saved.get("family") not in ("word", "grammar")
            or any(saved.get(k) for k in ("ai_generated", "personal_revision", "personal_question_versions",
                                          "dictionary_only", "material_qualification"))):
        return None
    cid = saved.get("id")
    if not isinstance(cid, str) or not cid.startswith(("word:", "grammar:", "pronunciation:")):
        return None
    if current is None:
        current = learning_content.learning_item_view(cid)
    if not current or current.get("revision") == saved.get("revision"):
        return None
    from .kana_rule_evidence import TEACHING_RULE_IDS, teaching_overlay
    rule = cid in TEACHING_RULE_IDS and saved.get("domain") == "pronunciation"
    if rule:
        saved = teaching_overlay(saved)
    # No aliases, removed senses, changes to the reading or new prerequisites.
    if (any(saved.get(k) != current.get(k) for k in (
            "id", "family", "domain", "title", "reading", "meaning", "source_ids", "source_urls"))
            or any((saved.get(k) or []) != (current.get(k) or [])
                   for k in ("depends_on", "curriculum_route_dependencies"))
            or not set(saved.get("abilities", ())) <= set(current.get("abilities", ()))
            or current.get("ai_generated") or current.get("personal_revision")):
        return None
    binding = learning_questions._practice_binding(current)
    if (not binding or binding.get("item_revision") != current.get("revision")
            or not isinstance(binding.get("history", {}), dict)):
        return None
    if rule:
        # These introductory pronunciation rules already follow a dedicated
        # teaching overlay. It must reproduce the entire current lesson fingerprint.
        projected = dict(saved, revision=current["revision"])
        return current if material_review.item_fingerprint(projected) == binding["item_fingerprint"] else None
    if saved.get("prerequisite_revision") != current.get("prerequisite_revision"):
        return None
    # Both full lesson fingerprints must belong to the same reviewed chain.
    fingerprint = material_review.item_fingerprint(saved)
    history = binding.get("history", {}).get(fingerprint)
    if (not isinstance(history, dict) or history.get("item_fingerprint") != fingerprint
            or history.get("item_revision") != saved.get("revision")):
        return None
    return current


def _with_progress(current, item):
    state = {k: item[k] for k in ("stage", "checkpoint", "enrolled_abilities", "units",
                                  "introduction_id", "exposure_group", "introduced_at_utc",
                                  "retrieval_at_utc", "instruction_scope", "read_only") if k in item}
    return {**current, **state}


def for_planning(item):
    """Only independent exercises of completed teaching, only enrolled abilities."""
    if not item or item.get("stage") != "done" or not item.get("enrolled_abilities"):
        return item
    current = _current(item)
    if current is None or not set(item["enrolled_abilities"]) <= set(current["abilities"]):
        return item
    # The projection is local to a queue pass, never serialized as a lesson.
    return dict(_with_progress(current, item), _enrolled_revision=item["revision"])


def for_assessment(saved, question):
    """Resolve a cross-revision queue entry or let the normal mismatch check refuse it."""
    if (not saved or not question.get("enrolled_revision")
            or question["enrolled_revision"] != saved.get("revision")
            or saved.get("id") != question.get("target_id")
            or question.get("guided") or question.get("ai_generated") or question.get("personal_rubric")):
        return saved
    current = _current(material_review.reviewed_item(saved))
    if question.get("kind") == learning_questions.SENTENCE_READING_KIND and current is not None:
        # This may be a frozen opportunity whose slot now holds another
        # sentence. Reconstruct only from the reviewed chain, never from a
        # snapshot-supplied lesson. A revision-only projection must itself
        # match the full lesson fingerprint in the retained registry.
        revision = question.get("revision")
        if not isinstance(revision, str) or revision == saved.get("revision"):
            return saved
        sources = (current,) if revision == current["revision"] else (
            dict(material_review.reviewed_item(saved), revision=revision),
            dict(current, revision=revision))
        for source in sources:
            try:
                learning_questions.rebuild_practice_question(question, source, apply_review=True)
            except (ValueError, KeyError, TypeError, IndexError):
                continue
            return _with_progress(source, saved)
        return saved
    if (current is None or current["revision"] != question.get("revision")
            or question.get("content_revision") != current["revision"]):
        return saved
    from .material_eligibility import exact_question
    return _with_progress(current, saved) if exact_question(current, question) else saved

"""Read-only host checks for optional lesson reviews. Never infer mastery from exposure."""
from collections.abc import Mapping
from datetime import datetime
import json

from .. import question_delta
from ..question_presentation import has_public_prompt
from .lesson_reviews import LessonReviews
from .mainline import _available, _library, _ready


def taught_lessons(link, revisions, now):
    """Require every pinned lesson and scope. These small sets use indexed reads only."""
    store = link.store
    if (not isinstance(revisions, Mapping) or not 0 < len(revisions) <= 32
            or not all(isinstance(cid, str) and cid.startswith(("word:", "grammar:"))
                       and isinstance(rev, str) and rev.strip()
                       for cid, rev in revisions.items())
            or not store.queries.learning_schema_present()
            or store.queries.taught_course_ids(revisions) != set(revisions)):
        return {}
    library = _library(store)
    lessons = {}
    for row in store.queries.queue_lessons(revisions):
        cid = row["content_id"]
        rev = revisions[cid]
        if row["revision"] != rev or not store.is_content_available(cid, now):
            return {}
        units = store.queries.course_suspensions(cid)
        if not units or any(units.values()):
            return {}  # No authority to disregard a partially paused lesson.
        saved, current = json.loads(row["content_json"]), link.lookup(cid)
        if (not _ready(saved, cid, rev) or not _ready(current, cid, rev)
                or current.get("family") != cid.partition(":")[0]
                or any(saved.get(k) != current.get(k) for k in ("family", "sense_id", "reading"))
                or any(item.get(k) for item in (saved, current)
                       for k in ("personal_revision", "ai_generated", "personal_reading"))
                or not _available(current, *library)):
            return {}
        lessons[cid] = current
    return lessons if len(lessons) == len(revisions) else {}


def _original(lesson, source):
    from .. import bridge_tasks, learning_questions as bank

    # The source index is local to the reviewed additions, not the runtime slot.
    binding = bank._practice_binding(lesson)
    kind = source.kind
    # Some additions carry only the exact lesson fingerprint (checked by the binding).
    if not binding or binding.get("item_revision") not in (None, lesson["revision"]):
        return None
    rows = binding.get("templates", {}).get(kind, ())
    if source.index >= len(rows) or bank.template_fingerprint(rows[source.index]) != source.sha256:
        return None
    templates = bank.practice_templates(lesson)
    slots = [i for i, raw in enumerate((templates or {}).get(kind, ()))
             if bank.template_fingerprint(raw) == source.sha256]
    if len(slots) != 1:
        return None
    slot = kind, slots[0]
    if (slot in bank.retired_practice_variants(lesson, templates)
            or bridge_tasks.profiles_for(lesson).get(slot, {}).get("holdout")):
        return None
    return bank.build_learning_question(lesson, kind, variant=slots[0], templates=templates)


def _public(q, source):
    return (isinstance(q, dict) and q.get("target_id") == source.course_id
            and q.get("kind") == source.kind and q.get("prompt") == source.prompt
            and q.get("prompt_visible", True) is True and has_public_prompt(q)
            and question_delta.eligible(q) and not q.get("local_edit") and not q.get("bridge_holdout")
            and not q.get("requires_audio"))


def sentence_seen(store, lesson, source, now):
    """Exact public sentence in a retained primary answer. This says nothing about correctness."""
    try:
        original = _original(lesson, source)
    except (ValueError, KeyError, TypeError):
        return False  # Not addressable as a reviewed task in this edition.
    if (not _public(original, source) or store.get_setting(question_delta.key(original)) is not None
            or (original.get("practice_source") or {}).get("template_sha256") != source.sha256):
        return False
    for event in store.queries.course_answer_history(source.course_id):
        if (event["transfer_disputed"] or not event["snapshot_json"]
                or event["rating"] not in (1, 2, 3, 4) or datetime.fromisoformat(event["occurred_at_utc"]) > now):
            continue
        q = json.loads(event["snapshot_json"])
        if (_public(q, source) and q.get("id") == event["question_id"]
                and all(q.get(k) == original[k] for k in ("revision", "content_id", "family", "ability",
                                                         "variant", "practice_source"))):
            return True
    return False


def bindings_match(check, pins):
    """A source may be a different lesson. Its revision cannot stand in for the reference."""
    return (isinstance(pins, Mapping) and bool(pins)
            and (not check.reference or pins.get(check.reference[0]) == check.reference[1])
            and (not check.sentence or check.sentence.course_id in pins)
            and all(value in pins for kind, value in check.requirements if kind == "course"))


def host_ready(link, check, pins, now):
    """Host facts alone, never permission to show a check."""
    if not bindings_match(check, pins):
        return False
    lessons = taught_lessons(link, pins, now)
    sentence = check.sentence
    return bool(lessons) and (not sentence or sentence_seen(
        link.store, lessons[sentence.course_id], sentence, now))


class StoreReviews(LessonReviews):
    """One owner and pin. Only the host supplies live permissions, prerequisites and revisions."""

    def __init__(self, owner, raw, existing, rules, *, expected_sha256, revisions=None,
                 permitted=None, evidence=None):
        super().__init__(owner, raw, existing, rules, expected_sha256=expected_sha256,
                         permitted=permitted, evidence=evidence)
        self.revisions = revisions

    def _qualified(self, check, practice):
        link = practice.mainline
        if (link.store is not self.owner or not isinstance(self.revisions, Mapping)
                or not isinstance(self.evidence, Mapping)):
            return False
        sentence = check.sentence
        for kind, value in check.requirements:
            if kind == "course" or (kind == "source" and sentence and value == sentence.sha256):
                continue
            if self.evidence.get((check.rule, kind, value)) is not True:
                return False
        return host_ready(link, check, self.revisions.get(check.rule), practice.clock())

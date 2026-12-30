"""Host-only permissions for ungraded checks. A content directory cannot grant access."""
import re
import unicodedata

from ..answer_input import katakana
from .selfcheck import load


class LessonReviews:
    """The host owns the hash pin, revocable per-rule permission and teaching evidence."""

    def __init__(self, owner, raw, existing, rules, *, expected_sha256, permitted, evidence):
        self.owner = owner
        self.digest = expected_sha256
        self.checks = load(raw, existing, rules, expected_sha256=expected_sha256)
        self.permitted = permitted
        self.evidence = evidence

    def _qualified(self, check, practice):
        return check.available(self.evidence)

    def visible(self, practice):
        link = practice.mainline
        if (self.owner is not practice.store or not link or not link.require_enrolled
                or not callable(self.permitted)):
            return ()
        eligible = [c for c in self.checks if self.permitted(self.digest, c.rule) is True
                    and self._qualified(c, practice)]
        if not eligible:
            return ()
        active = practice.load()["round"]
        keys = active["keys"] if active else ()
        if any(key not in practice.index for key in keys):
            # An unresolved old draft may already contain this example.
            return ()
        current = {practice.index[key].entry.course_id for key in keys}
        references = {c.reference[0] for c in eligible if c.reference}
        paused = link.paused(practice.courses | references, practice.clock())
        if not practice.courses.difference(paused):
            return ()
        return tuple(c for c in eligible if _bound(c, link, paused) and restoration_bound(c, practice)
                     and current.isdisjoint(example_courses(c, practice))
                     and practice.isolated(protected_courses(c, practice)))


def _bound(check, link, paused):
    if not check.reference:
        return True  # Same-word derivation has no attributed lesson.
    cid, revision, sense, reading = check.reference
    bound = link.bound.get(cid)
    return (cid not in paused and bound is not None and bound[:2] == (revision, sense)
            and reading in bound[2])


def full_forms(practice, *fields):
    """Full kana and a mora-by-mora reading both disclose the restoration answer."""
    def compact(text):
        return re.sub(r"[\s・·|｜/／]+", "", katakana(unicodedata.normalize("NFKC", text)))

    text = "\0".join(map(compact, fields))
    return {c.entry.course_id for c in practice.index.values() if c.restore == "full"
            and c.entry.full_form and compact(c.entry.full_form) in text}


def restoration_bound(check, practice):
    ids = [v for kind, v in check.requirements if kind == "separated"]
    if not ids:
        return True
    matches = [c for c in practice.index.values() if c.task_id in ids and c.restore == "full"]
    return bool(check.reference and len(matches) == len(ids) == 1
                and matches[0].entry.course_id == check.reference[0] and not practice.blocked(matches[0]))


def protected_courses(check, practice):
    protected = full_forms(practice, check.title, check.prompt, check.answer, check.why, check.explanation,
                           "".join(r for _, _, r in check.readings))
    if check.reference and any(kind == "separated" for kind, _ in check.requirements):
        protected.add(check.reference[0])
    return protected


def example_courses(check, practice):
    """Keep all directions of a disclosed example apart, including homographs."""
    examples = {katakana(example) for example in check.examples}
    disclosed = " ".join((check.prompt, check.answer, check.why, check.explanation))
    # A short reading inside an unrelated, longer loanword is not an example.
    examples.update(re.findall(r"[ァ-ヺー]{2,}", disclosed))
    return protected_courses(check, practice) | {
        c.entry.course_id for c in practice.index.values()
        if c.entry.reading in examples or check.reference and c.entry.course_id == check.reference[0]}

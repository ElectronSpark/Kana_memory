"""Page-local observations. Never install them as permissions or teaching evidence."""
from collections.abc import Mapping

from .lesson_reviews import LessonReviews, example_courses, restoration_bound


def _separated(practice, check):
    """Two known rounds and an existing next-round exclusion, not a prediction."""
    excluded = example_courses(check, practice)
    return (restoration_bound(check, practice) and excluded <= practice.shown_examples
            and practice.isolated(excluded))


def guide_reader(view, guide):
    access = getattr(view.app, "_katakana_reviews", None)
    if isinstance(access, LessonReviews) and guide in view.guides:
        for check in access.checks:
            if check.guide == guide:
                return observe(view, check, "guide")


def observe(view, check, kind):
    """Bind while opening a trusted page. The caller attaches the reader only after reveal."""
    practice, app = view.practice, view.app
    access = getattr(app, "_katakana_reviews", None)
    if (not practice or not isinstance(access, LessonReviews) or check not in access.checks
            or not practice.mainline or not practice.mainline.require_enrolled):
        return None
    values = [value for name, value in check.requirements if name == kind]
    if len(values) != 1 or kind not in ("guide", "separated"):
        return None
    digest = access.digest
    # Only the old unversioned interface lacks the attribute. None is a missing host pin.
    unversioned = object()
    versions = getattr(access, "revisions", unversioned)
    pins = versions.get(check.rule) if isinstance(versions, Mapping) else None
    if versions is not unversioned and not isinstance(pins, Mapping):
        return None
    pins = dict(pins) if pins is not None else None

    def round_stamp():
        active = practice.load()["round"]
        return active and (active["id"], active["pos"], tuple(active["keys"]), tuple(active["results"]))

    previous = round_stamp()

    def live():
        current = getattr(access, "revisions", unversioned)
        if not (app._verb_drill is view and app.store is practice.store is access.owner
                and getattr(app, "_katakana_reviews", None) is access and access.digest == digest
                and check in access.checks and callable(access.permitted) and round_stamp() == previous):
            return False
        if versions is unversioned:
            if current is not unversioned:
                return False
        elif not isinstance(current, Mapping) or current.get(check.rule) != pins:
            return False
        if kind == "separated":
            # The reveal must still be independently authorized, including the separation prerequisite.
            return check in access.visible(practice)
        if access.permitted(digest, check.rule) is not True:
            return False
        if versions is unversioned:
            return True
        from .review_host import host_ready
        return host_ready(practice.mainline, check, pins, practice.clock())

    if not live():
        return None
    key = check.rule, kind, values[0]
    valid = True

    def read():
        nonlocal valid
        if not valid:
            return None
        # A host callback asking for this very observation cannot use it to authorize itself.
        valid = False
        if getattr(view, "_review_observation", None) is not read or app.page != "verb_chapter" or not live():
            return None
        if kind == "guide":
            valid = check.guide in view.guides and practice.guide_available(check.guide)
        else:
            valid = _separated(practice, check)
        return key if valid else None

    return read


def observed(app):
    """At most one local fact, scoped to the currently displayed full comparison or answer."""
    view = getattr(app, "_verb_drill", None)
    reader = getattr(view, "_review_observation", None)
    if callable(reader):
        key = reader()
        if key and (key[1] != "guide" or view._guide_confirmed):
            return key
    return None

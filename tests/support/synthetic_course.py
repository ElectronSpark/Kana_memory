"""A real course store with invented lessons, for tests of saving, settling and restoring answers."""
from datetime import datetime, timedelta, timezone

import pytest

from kanamemory import material_review
from kanamemory.domain import StudyStore
from kanamemory.learning_store import LearningStore

KIND, ABILITY = "vocab_meaning", "understanding"
NOW = datetime(2026, 10, 3, 12, tzinfo=timezone.utc)


def question(cid, attempt=1):
    return dict(id=f"test-{cid}-{attempt}", target_id=cid, ability=ABILITY, kind=KIND,
                prompt=cid, answer="yes", choices=["yes", "no"], input_mode="choice")


def add(learning, *ids, now=NOW):
    """Enrol lessons, finish their teaching and queue one question each."""
    past = now - timedelta(hours=2)
    learning.enroll([dict(id=cid, family="word", abilities=[ABILITY], instruction={"name": cid})
                     for cid in ids], now=past)
    for cid in ids:
        learning.advance_instruction(cid, "bridge", now=past, skip_guide=True)
        learning.advance_instruction(cid, "check", now=past + timedelta(minutes=10))
    learning.append_questions([question(cid) for cid in ids], now=past + timedelta(minutes=20))


def review(learning, cid, attempt, right, now, rating=3):
    """Answer and settle one question at ``now``; returns the saved event."""
    q = question(cid, attempt)
    if attempt > 1:
        learning.append_questions([q], now=now)
    learning.submit(q["id"], "yes" if right else "no", right, now=now)
    return learning.finalize(q["id"], rating if right else None, now=now)


@pytest.fixture
def course(tmp_path, monkeypatch):
    # The source-only build has no lesson pack; the invented ids have no correction overlay.
    monkeypatch.setattr(material_review, "review_data", lambda *args, **kwargs: {})
    with StudyStore(tmp_path / "learner", "UTC") as store:
        yield LearningStore(store)

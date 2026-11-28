"""Pure unit and import-guard tests for kana_practice.evidence / model / runtime (design 13, S6.1 A3/A4/A5).

Public: pure dataclasses and synthetic namespaces only.
"""
from __future__ import annotations

import ast
import pathlib
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from kanamemory import kana_practice_runtime as rt
from kanamemory.kana_practice.evidence import AttemptEvidence, AttemptFacts
from kanamemory.kana_practice.model import KanaSession

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory"


def _imported_names(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text("utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            prefix = "." * node.level + (node.module or "")
            names.add(prefix)
            for alias in node.names:
                names.add(f"{prefix}.{alias.name}")
    return names


@pytest.mark.parametrize(
    "rel",
    [
        "kana_practice/__init__.py",
        "kana_practice/evidence.py",
        "kana_practice/model.py",
    ],
)
def test_pure_kana_practice_modules_have_no_ui_store_or_app_imports(rel):
    imports = _imported_names(APP_ROOT / rel)
    forbidden = ("toga", "ui_components", "app", "domain", "learning_store", "sqlite3")
    for name in imports:
        for bad in forbidden:
            assert bad not in name.split("."), f"{rel} must not import {name}"


def test_kana_practice_runtime_imports_neither_toga_nor_ui_nor_app():
    imports = _imported_names(APP_ROOT / "kana_practice_runtime.py")
    for name in imports:
        parts = set(name.split("."))
        assert not (parts & {"toga", "ui_components", "app"}), f"runtime must not import {name}"


def test_attempt_evidence_is_frozen_and_transitions_return_new_instances():
    ev = AttemptEvidence()
    with pytest.raises(FrozenInstanceError):
        ev.answer_revealed = True  # type: ignore[misc]

    started = ev.for_question(revealed=False, audio_ok=True, started_at=100.0)
    assert started.question_started == 100.0
    assert started.submitted_at is None
    assert started.duration_ms == 0
    assert started.question_audio_ok is True
    assert started.answer_revealed is False
    assert started.answered_text is None

    shifted = started.shift_started(12.5)
    assert shifted.question_started == pytest.approx(112.5)
    assert started.question_started == 100.0

    # shift_started with None started stays None
    assert AttemptEvidence().shift_started(5.0).question_started is None

    # freeze_submission clamps negative monotonic delta to 0 and freezes once
    frozen = shifted.freeze_submission(
        answered_text="shi",
        correct=True,
        revealed=False,
        submitted_at_utc="2026-11-28T10:00:00+00:00",
        now_monotonic=115.0,
    )
    assert frozen.submitted_at == "2026-11-28T10:00:00+00:00"
    assert frozen.duration_ms == 2500
    assert frozen.answered_text == "shi"
    assert frozen.answer_correct is True
    assert frozen.answer_revealed is False

    # Re-freezing preserves original timestamp and duration
    refrozen = frozen.freeze_submission(
        answered_text="ki",
        correct=False,
        revealed=True,
        submitted_at_utc="2026-11-28T11:00:00+00:00",
        now_monotonic=999.0,
    )
    assert refrozen.submitted_at == "2026-11-28T10:00:00+00:00"
    assert refrozen.duration_ms == 2500
    assert refrozen.answered_text == "ki"
    assert refrozen.answer_correct is False
    assert refrozen.answer_revealed is True

    # Negative delta clamps to 0
    clamped = started.freeze_submission(
        answered_text="a", correct=True, revealed=False,
        submitted_at_utc="2026-11-28T10:00:00+00:00", now_monotonic=90.0,
    )
    assert clamped.duration_ms == 0

    blocked = frozen.clear_blocked()
    assert (blocked.answer_revealed, blocked.answered_text, blocked.answer_correct) == (False, None, False)

    restored = blocked.restore_feedback(audio_ok=True, submitted_at="2026-11-28T09:00:00+00:00", duration_ms=1800)
    assert restored.question_audio_ok is True
    assert restored.submitted_at == "2026-11-28T09:00:00+00:00"
    assert restored.duration_ms == 1800

    with_audio = restored.with_feedback_audio_text("シ")
    assert with_audio.feedback_audio_text == "シ"


def test_attempt_facts_lifecycle_and_session_scoping():
    facts = AttemptFacts()
    facts.load_assisted("s1", [1, 3], revealed_index=2, clear_answered=False)
    assert facts.assisted == {("s1", 1), ("s1", 2), ("s1", 3)}
    assert sorted(facts.session_assisted("s1")) == [1, 2, 3]
    assert facts.session_assisted("s2") == []
    assert facts.session_assisted_set("s1") == frozenset({1, 2, 3})

    facts.mark_answered(("s1", 0), assisted=False)
    assert facts.is_answered(("s1", 0))
    assert not facts.is_assisted(("s1", 0))

    facts.return_from_feedback(("s1", 0))
    assert facts.is_assisted(("s1", 0))
    assert not facts.is_answered(("s1", 0))

    facts.apply_exposure([("s2", 4)])
    assert facts.is_assisted(("s2", 4))

    facts.mark_answered(("s1", 5), assisted=True)
    assert facts.is_answered(("s1", 5)) and facts.is_assisted(("s1", 5))

    facts.load_assisted("s1", [7], clear_answered=True)
    assert facts.assisted == {("s1", 7)}
    assert facts.answered == set()

    facts.clear()
    assert facts.assisted == set() and facts.answered == set()


def test_runtime_snapshots_are_immutable_while_attempt_facts_persist():
    app = SimpleNamespace(session_id="s1", question_index=0)
    rt.begin_question_evidence(app, ("s1", 0), audio_ok=False, started_at=50.0)
    captured_question_snapshot = rt.kana_session(app)
    assert isinstance(captured_question_snapshot, KanaSession)
    assert captured_question_snapshot.evidence.question_audio_ok is False
    assert captured_question_snapshot.evidence.question_started == 50.0

    rt.mark_audio_played(app, True)
    assert rt.kana_evidence(app).question_audio_ok is True
    # Earlier BackStack-style snapshot is unchanged.
    assert captured_question_snapshot.evidence.question_audio_ok is False

    # Freeze submission
    fixed_now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
    rt.freeze_submission(
        app, ("s1", 0), answered_text="shi", correct=True, revealed=False,
        now_monotonic=53.25, utc_now_fn=lambda: fixed_now,
    )
    assert rt.kana_evidence(app).submitted_at == fixed_now.isoformat()
    assert rt.kana_evidence(app).duration_ms == 3250
    assert rt.kana_attempts(app).is_answered(("s1", 0))

    # Lookup on an already-answered attempt does NOT taint it
    assert rt.mark_lookup_assisted(app, ("s1", 0)) is False
    assert not rt.kana_attempts(app).is_assisted(("s1", 0))

    # Simulating BackStack restore: session rolls back, AttemptFacts does NOT
    rt.set_session(app, captured_question_snapshot)
    assert rt.kana_evidence(app).submitted_at is None
    rt.return_from_feedback(app, ("s1", 0))
    assert rt.sync_revealed(app, ("s1", 0)) is True
    assert rt.kana_evidence(app).answer_revealed is True
    assert not rt.kana_attempts(app).is_answered(("s1", 0))

    # Exposure marks assisted and reveals only when current key is hit
    rt.begin_question_evidence(app, ("s1", 1), audio_ok=True, started_at=60.0)
    rt.apply_exposure(app, [("s1", 2)], current_key=("s1", 1))
    assert rt.kana_evidence(app).answer_revealed is False
    assert rt.kana_attempts(app).is_assisted(("s1", 2))
    rt.apply_exposure(app, [("s1", 1)], current_key=("s1", 1))
    assert rt.kana_evidence(app).answer_revealed is True

"""Headless service and import-guard tests for kana_practice.answering (design 13, S6.3 A3/A4/A5).

Directly exercises KanaAnswering without fake UI or Toga.
Public: synthetic questions and temporary stores only.
"""
from __future__ import annotations

import ast
import pathlib
import sqlite3
from datetime import datetime, timezone
from unittest.mock import Mock

from kanamemory.domain import Question, StudyStore
from kanamemory.kana_practice.answering import (
    GradeRefused,
    Graded,
    KanaAnswering,
    PractisedOn,
    RateBusy,
    Rated,
    RateRefused,
)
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


def _kana_q(cid="kana-shi", kind="kana_choice", *, answer="shi", symbol="し", metadata_extra=None):
    meta = {"kana_symbol": symbol, "romaji": "shi", "meaning_hint": "poem", "content_version": "test"}
    if metadata_extra:
        meta.update(metadata_extra)
    return Question(cid, kind, "hiragana", "", answer, options=["shi", "ki", "i"], audio_text=symbol, metadata=meta)


def _word_q(cid="word-asa", kind="word_kana", *, answer="あさ"):
    return Question(
        cid, kind, "hiragana", "", answer, options=["あ", "さ", "き"], audio_text=answer,
        metadata={"kana_symbol": answer, "romaji": "asa", "meaning_hint": "morning",
                  "word_table": "partial", "content_version": "test"},
    )


def _repo():
    repo = Mock()
    repo.kana_list.return_value = [
        {"id": "kana-shi", "hiragana": "し", "katakana": "シ", "romaji": "shi", "category": "basic"},
        {"id": "kana-a", "hiragana": "あ", "katakana": "ア", "romaji": "a", "category": "basic"},
        {"id": "kana-sa", "hiragana": "さ", "katakana": "サ", "romaji": "sa", "category": "basic"},
    ]
    repo.get_kana.side_effect = lambda cid: next((r for r in repo.kana_list() if r["id"] == cid), None)
    return repo


def test_answering_and_display_have_no_toga_ui_or_app_imports():
    for rel in ("kana_practice/display.py", "kana_practice/answering.py"):
        imports = _imported_names(APP_ROOT / rel)
        for name in imports:
            parts = set(name.split("."))
            assert not (parts & {"toga", "ui_components", "app"}), f"{rel} must not import {name}"


def test_grade_refuses_unheard_audio_and_blank_unrevealed(tmp_path):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        q = _kana_q()
        svc = KanaAnswering(store, _repo())
        attempts = AttemptFacts()

        s0 = KanaSession(session_id="s1", questions=[q], question=q, evidence=AttemptEvidence(question_audio_ok=False))
        _, out1 = svc.grade(
            s0, attempts, "shi", preferences={}, handwriting_available=True, audio_available=True,
            monotonic_fn=lambda: 10.0,
        )
        assert isinstance(out1, GradeRefused) and "播放声音" in out1.message

        s1 = KanaSession(session_id="s1", questions=[q], question=q, evidence=AttemptEvidence(question_audio_ok=True))
        _, out2 = svc.grade(
            s1, attempts, "   ", preferences={}, handwriting_available=True, audio_available=True,
            monotonic_fn=lambda: 10.0,
        )
        assert isinstance(out2, GradeRefused) and "输入答案" in out2.message


def test_grade_assembles_kana_and_word_models_and_freezes_timing_once(tmp_path):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        q = _kana_q()
        svc = KanaAnswering(store, _repo())
        attempts = AttemptFacts()
        t0 = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        s0 = KanaSession(
            session_id="s1", questions=[q], question=q,
            evidence=AttemptEvidence(question_audio_ok=True, question_started=50.0),
        )
        s1, out = svc.grade(
            s0, attempts, "shi", preferences={}, handwriting_available=True, audio_available=True,
            monotonic_fn=lambda: 52.5, utc_now_fn=lambda: t0,
        )
        assert isinstance(out, Graded)
        assert out.model.correct is True and out.model.title == "作答结果"
        assert [a.rating for a in out.model.actions] == [1, 2, 3, 4]
        assert out.model.audio_text == "シ"
        assert s1.evidence.submitted_at == t0.isoformat() and s1.evidence.duration_ms == 2500
        assert attempts.is_answered(("s1", 0)) and not attempts.is_assisted(("s1", 0))

        # Word with conversion shows conversion note and single 保存并继续 action
        wq = _word_q()
        sw0 = KanaSession(
            session_id="s1", questions=[wq], question=wq, word_used_conversion=True,
            evidence=AttemptEvidence(question_audio_ok=True, question_started=60.0),
        )
        _, wout = svc.grade(
            sw0, AttemptFacts(), "あさ", preferences={"scopes": ("清音",)},
            handwriting_available=True, audio_available=True,
            monotonic_fn=lambda: 61.0, utc_now_fn=lambda: t0,
        )
        assert isinstance(wout, Graded) and wout.model.title == "拼写反馈"
        assert "转换辅助 · 本题不调整假名间隔" in wout.model.notes
        assert [(a.rating, a.label) for a in wout.model.actions] == [(None, "保存并继续")]


def test_rate_enforces_revealed_commits_16_args_handles_lock_and_practice_only(tmp_path, monkeypatch):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        q = _kana_q()
        sid = store.start_session([q])
        qs = store.get_session_questions(sid)
        svc = KanaAnswering(store, _repo())
        t0 = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        t1 = datetime(2026, 11, 28, 12, 1, tzinfo=timezone.utc)

        # Revealed kana refuses rating != 1
        s_rev = KanaSession(
            session_id=sid, questions=qs, question_index=0, question=qs[0],
            evidence=AttemptEvidence(
                question_audio_ok=True, answer_revealed=True, answer_correct=False,
                answered_text="shi", submitted_at=t0.isoformat(), duration_ms=1750,
            ),
        )
        _, refused = svc.rate(
            s_rev, AttemptFacts(assisted={(sid, 0)}), 3,
            preferences={}, handwriting_available=True, audio_available=True, lazy=True, utc_now_fn=lambda: t1,
        )
        assert isinstance(refused, RateRefused)

        # Practice-only settled path calls go_on and advances without touching record_review
        practice = Mock()
        practice.settled.return_value = object()
        s_prac, pout = svc.rate(
            s_rev, AttemptFacts(assisted={(sid, 0)}), None,
            preferences={}, handwriting_available=True, audio_available=True, lazy=True,
            utc_now_fn=lambda: t1, existing_practice=practice,
        )
        assert isinstance(pout, PractisedOn) and s_prac.question_index == 1
        practice.go_on.assert_called_once_with(sid, 0, 0, [0], t1)

        # Database locked returns RateBusy without advancing
        errors = []
        svc_err = KanaAnswering(store, _repo(), record_error=lambda *a: errors.append(a))
        monkeypatch.setattr(store, "record_review", Mock(side_effect=sqlite3.OperationalError("database is locked")))
        s_busy, bout = svc_err.rate(
            s_rev, AttemptFacts(assisted={(sid, 0)}), 1,
            preferences={}, handwriting_available=True, audio_available=True, lazy=True, utc_now_fn=lambda: t1,
        )
        assert isinstance(bout, RateBusy) and s_busy.question_index == 0 and len(errors) == 1

        # Real commit passes exact frozen timing and advances
        monkeypatch.undo()
        s_done, rout = svc.rate(
            s_rev, AttemptFacts(assisted={(sid, 0)}), 1,
            preferences={}, handwriting_available=True, audio_available=True, lazy=True, utc_now_fn=lambda: t1,
        )
        assert isinstance(rout, Rated) and s_done.question_index == 1 and s_done.session_right == 0
        row = store._db.execute("SELECT rating, duration_ms, assisted, occurred_at_utc FROM review_event").fetchone()
        assert (row["rating"], row["duration_ms"], row["assisted"], row["occurred_at_utc"]) == (1, 1750, 1, t0.isoformat())

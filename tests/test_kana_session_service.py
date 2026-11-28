"""Headless service and import-guard tests for kana_practice.session (design 13, S6.2 A3/A4/A5).

Directly exercises KanaPracticeSession without fake UI or Toga.
Public: synthetic questions and temporary stores only.
"""
from __future__ import annotations

import ast
import pathlib
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from kanamemory.domain import Question, StudyStore
from kanamemory.kana_practice.evidence import AttemptEvidence, AttemptFacts
from kanamemory.kana_practice.model import KanaRuntimeState, KanaSession, KanaStepKind
from kanamemory.kana_practice.session import KanaPracticeSession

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


def _q(cid="kana-shi", kind="kana_romaji", *, answer="shi", symbol="し", romaji="shi", script="hiragana"):
    return Question(
        cid, kind, script, "", answer, options=[], audio_text=symbol,
        metadata={"kana_symbol": symbol, "romaji": romaji, "meaning_hint": "poem", "content_version": "test"},
    )


def test_session_service_imports_neither_toga_nor_ui_nor_app():
    imports = _imported_names(APP_ROOT / "kana_practice" / "session.py")
    for name in imports:
        parts = set(name.split("."))
        assert not (parts & {"toga", "ui_components", "app"}), f"session.py must not import {name}"


def test_checkpoint_save_dedup_away_merge_and_clear(tmp_path):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        q = _q()
        sid = store.start_session([q])
        qs = store.get_session_questions(sid)
        svc = KanaPracticeSession(store)
        session = KanaSession(
            session_id=sid,
            questions=qs,
            question_index=0,
            session_right=0,
            question=qs[0],
            romaji_answer="sh",
            use_full_keyboard=True,
            evidence=AttemptEvidence(question_audio_ok=True, answer_revealed=False),
        )
        attempts = AttemptFacts()
        runtime = KanaRuntimeState()

        # First save writes to DB and records dedup mark
        r1 = svc.save_checkpoint(session, attempts, runtime, page="question")
        assert r1.ok and r1.wrote and runtime.checkpoint_saved_mark is not None
        rev1 = store.read_revision()

        # Identical second save skips DB write
        r2 = svc.save_checkpoint(session, attempts, runtime, page="question")
        assert r2.ok and not r2.wrote
        assert store.read_revision() == rev1

        # Away page without new assisted indices skips write
        r3 = svc.save_checkpoint(session, attempts, runtime, page="home")
        assert r3.ok and not r3.wrote
        assert store.read_revision() == rev1

        # Away page with new assisted index merges assisted without losing draft
        attempts.mark_assisted((sid, 0))
        r4 = svc.save_checkpoint(session, attempts, runtime, page="home")
        assert r4.ok and r4.wrote
        loaded = store.load_session_progress()
        assert loaded["assisted_indices"] == [0]
        assert loaded["state"]["romaji_answer"] == "sh"

        # Completed queue clears progress
        done_session = KanaSession(session_id=sid, questions=[q], question_index=1, session_right=1)
        r5 = svc.save_checkpoint(done_session, attempts, runtime, page="session_done")
        assert r5.ok and r5.wrote
        assert store.load_session_progress() is None


def test_reconcile_refuses_empty_kinds_and_updates_changed_session(tmp_path):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        q = _q()
        sid = store.start_session([q])
        store.save_session_progress(sid, 0, 0, [], {})
        svc = KanaPracticeSession(store)
        session = KanaSession(session_id=sid, questions=[q])
        attempts = AttemptFacts(answered={(sid, 0)})

        # Empty kinds -> refused without clearing answered
        s2, rec = svc.reconcile_kinds(session, attempts, regular_kinds=[])
        assert rec.status == "refused" and "提问方式" in (rec.message or "")
        assert attempts.is_answered((sid, 0))

        # Valid kinds -> ok
        s3, rec2 = svc.reconcile_kinds(s2, attempts, regular_kinds=["kana_romaji"])
        assert rec2.status == "ok" and not rec2.changed


def test_prepare_open_decisions_blocked_wait_done_and_ready(tmp_path, monkeypatch):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        q = _q()
        sid = store.start_session([q])
        store.save_session_progress(sid, 0, 0, [], {})
        repo = Mock()
        repo.kana_list.return_value = [{"id": "kana-shi", "hiragana": "し", "katakana": "シ", "romaji": "shi", "category": "basic"}]
        svc = KanaPracticeSession(store, repo)
        session = KanaSession(session_id=sid, questions=store.get_session_questions(sid))
        attempts = AttemptFacts()

        # Ready question
        s_ready, step = svc.prepare_open(
            session, attempts, regular_kinds=["kana_romaji"],
            audio_available=True, handwriting_available=True, study_path_available=False,
        )
        assert step.kind is KanaStepKind.SHOW_QUESTION
        assert step.question.content_id == "kana-shi"
        assert step.ready_count == 1
        assert s_ready.script == "hiragana"

        pending = store.load_session_progress()
        # Settings blocked
        monkeypatch.setattr(store, "prepare_next_question", lambda *a, **kw: {**pending, "settings_blocked": True})
        s_blk, step_blk = svc.prepare_open(
            s_ready, attempts, regular_kinds=["kana_romaji"],
            audio_available=True, handwriting_available=True, study_path_available=False,
        )
        assert step_blk.kind is KanaStepKind.SETTINGS_BLOCKED
        assert s_blk.evidence.answer_revealed is False

        # Dependency blocked
        monkeypatch.setattr(store, "prepare_next_question", lambda *a, **kw: {
            **pending, "dependency_blocked": True, "blocked_prerequisites": ["kana:kana-a:hiragana"],
        })
        _, step_dep = svc.prepare_open(
            s_ready, attempts, regular_kinds=["kana_romaji"],
            audio_available=True, handwriting_available=True, study_path_available=False,
        )
        assert step_dep.kind is KanaStepKind.DEPENDENCY_BLOCKED
        assert step_dep.blocked_prerequisites == ("kana:kana-a:hiragana",)

        # Review wait
        due = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        monkeypatch.setattr(store, "prepare_next_question", lambda *a, **kw: {**pending, "waiting_until_utc": due})
        s_wait, step_wait = svc.prepare_open(
            s_ready, attempts, regular_kinds=["kana_romaji"],
            audio_available=True, handwriting_available=True, study_path_available=False,
        )
        assert step_wait.kind is KanaStepKind.REVIEW_WAIT
        assert s_wait.review_wait_until is not None and s_wait.review_wait_checked is False

        # Completed -> SESSION_DONE + summary
        monkeypatch.setattr(store, "prepare_next_question", lambda *a, **kw: None)
        s_done, step_done = svc.prepare_open(
            s_ready, attempts, regular_kinds=["kana_romaji"],
            audio_available=True, handwriting_available=True, study_path_available=False,
        )
        assert step_done.kind is KanaStepKind.SESSION_DONE
        summary = svc.session_done_summary(s_done)
        assert summary.lane == "main" and summary.answered == 0


def test_begin_resume_and_resolve_restored_state(tmp_path):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        q = _q()
        sid = store.start_session([q])
        store.save_session_progress(sid, 0, 0, [0], {"page": "question", "romaji_answer": "sh", "use_full_keyboard": True})
        svc = KanaPracticeSession(store)
        attempts = AttemptFacts(answered={(sid, 0)})
        s, pending, _, aborted = svc.begin_resume(KanaSession(), attempts, regular_kinds=["kana_romaji"])
        assert not aborted and pending is not None
        assert s.session_id == sid and s.use_full_keyboard is True
        assert attempts.is_assisted((sid, 0)) and not attempts.is_answered((sid, 0))
        from dataclasses import replace
        q0 = s.questions[0]
        s_shown = replace(s, question=q0)
        resolved = svc.resolve_restored_state(s_shown, 0, q0, pending["state"])
        assert resolved["romaji_answer"] == "sh"

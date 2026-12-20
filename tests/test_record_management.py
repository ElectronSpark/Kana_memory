"""Tests for multi-JSON ZIP backups, scoped learning-record exports, progress-preserving cleanup, and manager UI."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
from types import SimpleNamespace
import zipfile

import pytest

from kanamemory import practice_archive, progress_backup, record_management, record_transport
from kanamemory.backup import display as backup_display
from kanamemory.backup.ui import manage_pages
from kanamemory.backup_worker import BackupJob
from kanamemory.domain import Question, StudyStore
from kanamemory.learning_content import learning_items
from kanamemory.learning_questions import build_learning_question, question_kinds
from kanamemory.learning_reset import clear_learning_data
from kanamemory.learning_store import LearningStore
from kanamemory.record_management import CleanupOptions, ScopedExportOptions
from kanamemory.tutor_store import AITutorStore
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service


def _table_rows(store: StudyStore) -> dict[str, list[tuple]]:
    # Backups reconstruct derived rows by key. Compare every value in those
    # tables, keeping row order significant for all authoritative data.
    return {
        name: [tuple(row) for row in store._db.execute(
            f"SELECT * FROM {name} ORDER BY " + ("1,2" if name == "dispatch_bridge" else
                "1" if name.startswith("dispatch_") else "rowid"))]
        for (name,) in store._db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    }


def _kana_question(cid: str = "kana-3042", prompt: str = "あ", answer: str = "a") -> Question:
    return Question(cid, "kana_choice", "hiragana", prompt, answer, options=["a", "ka", "sa", "ta"], audio_text=prompt)


def _seed_rich_history(store: StudyStore, now: datetime) -> dict[str, str]:
    learning = LearningStore(store)
    AITutorStore(store)
    item = next(
        it for it in learning_items(family="grammar")
        if "grammar_meaning" in question_kinds(it)
    )
    ability = item["abilities"][0]
    start = now - timedelta(days=60)
    learning.enroll(item, now=start)
    learning.advance_instruction(item["id"], "intro_done", now=start)
    learning.advance_instruction(item["id"], "guide_correct", now=start)
    learning.advance_instruction(item["id"], "check", now=start + timedelta(minutes=2))
    unit_id = store._db.execute(
        "SELECT unit_id FROM learning_unit WHERE content_id=? AND ability=?",
        (item["id"], ability),
    ).fetchone()[0]

    # 1. Seed 5 historical primary course reviews using real reviewed questions (all legitimately due).
    t = start + timedelta(days=1)
    for idx in range(5):
        due_row = store._db.execute("SELECT due_at_utc FROM learning_unit WHERE unit_id=?", (unit_id,)).fetchone()
        if due_row and due_row[0]:
            due_dt = datetime.fromisoformat(due_row[0])
            if due_dt > t:
                t = due_dt + timedelta(hours=1)
        q = build_learning_question(item, "grammar_meaning")
        q["id"] = f"q-hist-{idx}"
        learning.append_questions(q, now=t)
        ok = idx != 1
        learning.submit(q["id"], answered_text=q["answer"] if ok else "错误答案", correct=ok, now=t)
        learning.finalize(q["id"], rating=2 if ok else 1, now=t)
        t += timedelta(days=2)

    # 2. Seed two real practice_archive receipts via archive_previous_rounds (1 old + 1 recent), before pending_q.
    arch_q_old = {
        "id": "q-archived-old",
        "target_id": item["id"],
        "ability": ability,
        "kind": "grammar_meaning",
        "prompt": "Archived prompt " + ("x" * 2048),
        "answer": "是",
        "input_mode": "choice",
        "options": ["是", "不是"],
        "revision": item["revision"],
    }
    learning.append_questions(arch_q_old, now=now - timedelta(days=14))
    learning.save_draft(arch_q_old["id"], {"answer": "是"})
    practice_archive.archive_previous_rounds(store, now=now - timedelta(days=14))
    old_receipt_key = practice_archive._course_key(arch_q_old["id"])

    arch_q_recent = {
        "id": "q-archived-recent",
        "target_id": item["id"],
        "ability": ability,
        "kind": "grammar_meaning",
        "prompt": "Recent archived prompt",
        "answer": "是",
        "input_mode": "choice",
        "options": ["是", "不是"],
        "revision": item["revision"],
    }
    learning.append_questions(arch_q_recent, now=now - timedelta(hours=12))
    learning.save_draft(arch_q_recent["id"], {"answer": "是"})
    practice_archive.archive_previous_rounds(store, now=now - timedelta(hours=12))
    recent_receipt_key = practice_archive._course_key(arch_q_recent["id"])

    # One recent pending question (must survive cleanup).
    pending_q = {
        "id": "q-pending-live",
        "target_id": item["id"],
        "ability": ability,
        "kind": "grammar_meaning",
        "prompt": "Pending prompt",
        "answer": "是",
        "input_mode": "choice",
        "options": ["是", "不是"],
        "revision": item["revision"],
    }
    learning.append_questions(pending_q, now=now - timedelta(hours=2))

    # 3. Seed exposure evidence through the real LearningStore API (1 old + 1 recent).
    #    The 5 finalized course reviews above already created real eligible primary evidence rows
    #    with embedded assessment_question snapshots in details_json.
    exp_q = {
        "id": "q-exposure-sample",
        "target_id": item["id"],
        "ability": ability,
        "kind": "grammar_meaning",
        "prompt": "Exposure prompt",
        "answer": "是",
        "input_mode": "choice",
        "options": ["是", "不是"],
        "revision": item["revision"],
    }
    learning.record_practice_exposure(
        "exp-old",
        exp_q,
        {"correct": True, "outcome": "correct", "assisted": False},
        now=now - timedelta(days=20),
    )
    learning.record_practice_exposure(
        "exp-recent",
        exp_q,
        {"correct": True, "outcome": "correct", "assisted": False},
        now=now - timedelta(hours=6),
    )

    # 4. Seed kana sessions:
    #    - 1 old session with 1 answered question + 4 unreached tail questions (no checkpoint).
    #    - 1 abandoned old empty session (0 reviews, no checkpoint).
    #    - 1 active session with checkpoint (must survive completely).
    old_q = _kana_question()
    old_sid = store.start_session([old_q for _ in range(5)], now=now - timedelta(days=20))
    store.record_review(
        old_q.content_id,
        old_q.kind,
        old_q.script,
        3,
        answered_text="a",
        session_id=old_sid,
        question_index=0,
        now=now - timedelta(days=20),
    )
    store.clear_session_progress()

    empty_sid = store.start_session([_kana_question() for _ in range(3)], now=now - timedelta(days=18))
    store.clear_session_progress()

    act_q = _kana_question("kana-3044", "い", "i")
    active_sid = store.start_session([act_q] + [_kana_question() for _ in range(3)], now=now - timedelta(hours=3))
    store.record_review(
        act_q.content_id,
        act_q.kind,
        act_q.script,
        3,
        answered_text="i",
        session_id=active_sid,
        question_index=0,
        now=now - timedelta(hours=3),
    )
    store.save_session_progress(active_sid, 1, state={"romaji_answer": "draft-keep"})
    # Complete the synthetic direct SQL inserts just as the normal archive writer does.
    from kanamemory.dispatch_state import checkpoint
    if not store._db.in_transaction:
        store._db.execute("BEGIN IMMEDIATE")
    checkpoint(store._db)
    store._db.commit()
    return {
        "item_id": item["id"],
        "unit_id": unit_id,
        "old_sid": old_sid,
        "empty_sid": empty_sid,
        "active_sid": active_sid,
        "old_receipt_key": old_receipt_key,
        "recent_receipt_key": recent_receipt_key,
    }


def test_multi_json_zip_format_roundtrip_and_legacy_stream_compat(tmp_path):
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    with StudyStore(tmp_path / "src", time_zone="UTC") as src:
        _seed_rich_history(src, now)
        expected = _table_rows(src)
        zip_bytes = src.export_backup()
        assert record_transport.is_zip_archive(zip_bytes)
        assert not progress_backup.is_legacy_backup(zip_bytes)

        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            names = set(zf.namelist())
            assert "manifest.json" in names
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert manifest["format"] == record_transport.FORMAT
            assert manifest["container"] == record_transport.ZIP_CONTAINER
            assert manifest["version"] == record_transport.VERSION
            assert len(manifest["tables"]) == len(record_transport.names())
            for entry in manifest["tables"]:
                assert entry["file"] == f"tables/{entry['name']}.json"
                assert entry["file"] in names
                parsed = json.loads(zf.read(entry["file"]).decode("utf-8"))
                assert isinstance(parsed, list)
                assert len(parsed) == entry["rows"]

        # Legacy chunked NDJSON stream remains 100% importable.
        with src._db:
            src._db.execute("BEGIN")
            legacy_ndjson = record_transport.encode(src, outer_limit=progress_backup.MAX_BYTES, legacy_stream=True)
        assert legacy_ndjson.startswith(record_transport.PREFIX)

    with StudyStore(tmp_path / "dst_zip", time_zone="UTC") as dst_zip:
        summary = dst_zip.inspect_backup(zip_bytes)
        assert summary["cards"] >= 2
        res = dst_zip.import_backup(zip_bytes)
        assert res["rollback_path"].endswith(".zip")
        assert _table_rows(dst_zip) == expected
        assert dst_zip.previous_backup() is not None
        assert record_transport.is_zip_archive(dst_zip.previous_backup())

    with StudyStore(tmp_path / "dst_ndjson", time_zone="UTC") as dst_ndjson:
        dst_ndjson.import_backup(legacy_ndjson)
        assert _table_rows(dst_ndjson) == expected


@pytest.mark.parametrize(
    "fault",
    [
        "bad_sha256",
        "extra_member",
        "missing_table",
        "path_traversal",
        "row_count_mismatch",
        "duplicate_json_key",
        "nonfinite",
        "truncated_array",
        "expanded_limit",
    ],
)
def test_corrupt_or_malicious_zip_backup_rejected_cleanly(tmp_path, monkeypatch, fault):
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    with StudyStore(tmp_path / "live", time_zone="UTC") as store:
        _seed_rich_history(store, now)
        store.set_setting("sentinel", "untouched")
        good = store.export_backup()
        before = _table_rows(store)

        with zipfile.ZipFile(io.BytesIO(good), "r") as zin:
            files = {name: zin.read(name) for name in zin.namelist()}

        manifest = json.loads(files["manifest.json"].decode("utf-8"))
        if fault == "bad_sha256":
            manifest["tables"][0]["sha256"] = "0" * 64
            files["manifest.json"] = json.dumps(manifest).encode("utf-8")
        elif fault == "extra_member":
            files["tables/evil.json"] = b"[]\n"
        elif fault == "missing_table":
            del files["tables/study_card.json"]
        elif fault == "path_traversal":
            files["../evil.json"] = b"[]\n"
        elif fault == "row_count_mismatch":
            manifest["tables"][0]["rows"] += 1
            files["manifest.json"] = json.dumps(manifest).encode("utf-8")
        elif fault == "duplicate_json_key":
            files["manifest.json"] = files["manifest.json"].replace(b'"version": 1', b'"version": 1, "version": 1', 1)
        elif fault == "nonfinite":
            files["tables/app_setting.json"] = b'[{"key":"x","value_json":NaN}]\n'
        elif fault == "truncated_array":
            files["tables/app_setting.json"] = files["tables/app_setting.json"][:-5]
        elif fault == "expanded_limit":
            monkeypatch.setattr(record_transport, "EXPANDED_LIMIT", 128)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for name, raw in files.items():
                zout.writestr(name, raw)
        bad = buf.getvalue()

        with pytest.raises(ValueError):
            store.import_backup(bad)
        assert _table_rows(store) == before
        assert not list(store.data_dir.glob(".backup-stage-*"))
        assert not list(store.data_dir.glob("learning-before-restore-*"))


def test_scoped_exports_filter_correctly_and_refuse_restore(tmp_path):
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    with StudyStore(tmp_path / "store", time_zone="UTC") as store:
        _seed_rich_history(store, now)

        # Preset 'all' delegates to full restorable ZIP.
        full = store.export_scoped_records(ScopedExportOptions(preset="all"), now=now)
        assert full["restorable"] is True
        assert record_transport.is_zip_archive(full["data"])
        assert store.inspect_backup(full["data"])["cards"] >= 2

        # Preset '3d' includes only recent events/evidence + live progress snapshot.
        recent = store.export_scoped_records(ScopedExportOptions(preset="3d", include_progress=True), now=now)
        assert recent["restorable"] is False
        assert recent["scope_tag"] == "3d"
        with zipfile.ZipFile(io.BytesIO(recent["data"]), "r") as zf:
            names = set(zf.namelist())
            assert "manifest.json" in names and "summary.json" in names
            summary = json.loads(zf.read("summary.json").decode("utf-8"))
            assert summary["restorable"] is False
            assert summary["scope"]["preset"] == "3d"
            # Old 20-day kana review excluded, 3-hour review included.
            rev = json.loads(zf.read("tables/review_event.json").decode("utf-8"))
            assert len(rev) == 1
            # Live cards preserved in snapshot.
            cards = json.loads(zf.read("tables/study_card.json").decode("utf-8"))
            assert len(cards) >= 2
            # Only recent evidence (3-hour kana review + 6-hour exposure) included; old rows excluded.
            ev = json.loads(zf.read("tables/learning_evidence.json").decode("utf-8"))
            ev_ids = {row["event_id"] for row in ev}
            assert "exp-recent" in ev_ids and "exp-old" not in ev_ids and len(ev) == 2

        # Scoped export must never be accepted for overwrite-restore.
        with pytest.raises(ValueError, match="按范围导出"):
            store.inspect_backup(recent["data"])
        with pytest.raises(ValueError, match="按范围导出"):
            store.import_backup(recent["data"])

        # Preset 'progress_only' excludes historical events and evidence.
        prog = store.export_scoped_records(ScopedExportOptions(preset="progress_only"), now=now)
        with zipfile.ZipFile(io.BytesIO(prog["data"]), "r") as zf:
            assert json.loads(zf.read("tables/review_event.json").decode("utf-8")) == []
            assert json.loads(zf.read("tables/learning_event.json").decode("utf-8")) == []
            assert json.loads(zf.read("tables/learning_evidence.json").decode("utf-8")) == []
            assert len(json.loads(zf.read("tables/study_card.json").decode("utf-8"))) >= 2
            assert len(json.loads(zf.read("tables/learning_unit.json").decode("utf-8"))) >= 1

        # Custom date range validation.
        custom = store.export_scoped_records(
            ScopedExportOptions(preset="custom", start_date="2026-11-10", end_date="2026-11-25", include_progress=False),
            now=now,
        )
        with zipfile.ZipFile(io.BytesIO(custom["data"]), "r") as zf:
            assert json.loads(zf.read("tables/study_card.json").decode("utf-8")) == []
            assert len(json.loads(zf.read("tables/review_event.json").decode("utf-8"))) == 1
        with pytest.raises(ValueError, match="结束日期不能早于开始日期"):
            store.export_scoped_records(
                ScopedExportOptions(preset="custom", start_date="2026-12-06", end_date="2026-12-01"),
                now=now,
            )


def test_history_cleanup_preserves_live_progress_and_supports_rollback_removal_reset(tmp_path):
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    with StudyStore(tmp_path / "live", time_zone="UTC") as store:
        ids = _seed_rich_history(store, now)
        before_all = _table_rows(store)
        live_tables = (
            "study_card",
            "learning_content",
            "learning_unit",
            "learning_evidence_pattern",
            "session_checkpoint",
        )
        before_live = {tbl: before_all[tbl] for tbl in live_tables}

        ov = store.record_management_overview(now=now)
        assert ov["db_bytes"] > 0
        assert ov["archived_receipts"] == 2
        assert ov["earliest_local_date"] is not None
        assert ov["latest_local_date"] is not None

        opts = CleanupOptions(preset="keep_7d")
        preview = store.preview_record_cleanup(opts, now=now)
        assert preview["total_items"] > 0
        assert preview["counts"]["archived_receipts"] == 1
        assert preview["counts"]["evidence_exposure_deleted"] >= 1
        assert preview["counts"]["evidence_snapshots_stripped"] >= 1
        assert preview["counts"]["course_events_deleted"] >= 1
        assert preview["counts"]["kana_empty_sessions"] == 1
        assert preview["counts"]["kana_tail_questions"] >= 3

        result = store.clean_learning_history(opts, now=now)
        assert result["cleaned"] is True
        assert result["counts"] == preview["counts"]

        # 1. All live progress tables are 100% byte-identical.
        after_all = _table_rows(store)
        for tbl in live_tables:
            assert after_all[tbl] == before_live[tbl], f"Live table mutated: {tbl}"
        # Pending question & active checkpoint draft intact; recent receipt intact; old receipt gone.
        assert store._db.execute("SELECT COUNT(*) FROM learning_question WHERE question_id='q-pending-live'").fetchone()[0] == 1
        assert store.load_session_progress()["state"]["romaji_answer"] == "draft-keep"
        assert store.get_setting(ids["recent_receipt_key"]) is not None
        assert store.get_setting(ids["old_receipt_key"]) is None
        # Stripped old primary evidence kept its eligible rows & patterns, only removed assessment_question.
        ev_rows = store._db.execute("SELECT snapshot_json FROM learning_evidence WHERE role='primary'").fetchall()
        assert len(ev_rows) == 5
        assert all("assessment_question" not in json.loads(row[0]) for row in ev_rows)
        # history_compaction_v1 recorded compacted primary review count so review_count invariant holds.
        compacted = record_management.load_compacted_primary_counts(store._db)
        assert compacted.get(ids["unit_id"], 0) == result["counts"]["course_events_deleted"]

        # 2. Cleaned DB exports & restores cleanly with full validation.
        cleaned_zip = store.export_backup()
        with StudyStore(tmp_path / "restored", time_zone="UTC") as restored:
            restored.import_backup(cleaned_zip)
            assert _table_rows(restored) == after_all

        # 3. Rollback ZIP was automatically saved and restores exact pre-cleanup state.
        rollback = store.previous_backup()
        assert rollback is not None and record_transport.is_zip_archive(rollback)
        with StudyStore(tmp_path / "undo", time_zone="UTC") as undo:
            undo.import_backup(rollback)
            assert _table_rows(undo) == before_all

        # 4. Removing the enrolled item prunes history_compaction_v1 cleanly so backup stays valid.
        stub_path = SimpleNamespace(entry_sections={}, route_set=lambda: SimpleNamespace(route_ids=lambda: ()))
        store.remove_study_path_entries(
            stub_path,
            [{"kind": "learning", "id": ids["item_id"], "content_id": ids["item_id"]}],
        )
        assert record_management.load_compacted_primary_counts(store._db) == {}
        after_remove_zip = store.export_backup()
        with StudyStore(tmp_path / "post_remove", time_zone="UTC") as post_remove:
            post_remove.import_backup(after_remove_zip)

        # 5. Full learning reset removes history_compaction_v1 too.
        store.set_setting(
            record_management.COMPACTION_SETTING,
            {
                "version": 1,
                "compacted_at_utc": now.isoformat(),
                "course_pruned_primary_by_unit": {},
            },
        )
        clear_learning_data(store)
        assert store.get_setting(record_management.COMPACTION_SETTING) is None


def test_backup_job_worker_scoped_export_and_cleanup(tmp_path):
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    with StudyStore(tmp_path, time_zone="UTC") as store:
        _seed_rich_history(store, now)

    export_job = BackupJob("export_scoped", tmp_path, "UTC", options=ScopedExportOptions(preset="progress_only"))
    export_res = asyncio.run(export_job.run())
    assert export_res.committed is False
    assert export_res.value["restorable"] is False
    assert record_transport.is_zip_archive(export_res.value["data"])

    clean_job = BackupJob("clean_history", tmp_path, "UTC", options=CleanupOptions(preset="all_cleanable"))
    clean_res = asyncio.run(clean_job.run())
    assert clean_res.committed is True
    assert clean_res.value["cleaned"] is True


def test_record_manager_page_c4_contract_and_controls(monkeypatch):
    path = Path(manage_pages.__file__).resolve()
    assert_page_module_holds_no_app_store_or_service(path)

    class FakeWidget:
        def __init__(self, *children, text="", value=None, on_change=None, on_press=None, items=None, **kwargs):
            self.children = list(children)
            self.text = text
            self.value = value
            self.on_change = on_change
            self.on_press = on_press
            self.items = list(items or ())
            self.enabled = True

    def sync_children(box, desired):
        box.children = list(desired)

    fake_u = SimpleNamespace(
        GREEN="#000",
        MUTED="#666",
        Pack=lambda **kw: kw,
        label=lambda text, **kw: FakeWidget(text=text),
        button=lambda text, on_press, **kw: FakeWidget(text=text, on_press=on_press),
        col=lambda *children, **kw: FakeWidget(*children),
        selection=lambda items=(), value=None, on_change=None, **kw: FakeWidget(
            items=items, value=value, on_change=on_change
        ),
        switch=lambda text, value=False, on_change=None, **kw: FakeWidget(
            text=text, value=value, on_change=on_change
        ),
        sync_children=sync_children,
        toga=SimpleNamespace(
            TextInput=lambda **kw: FakeWidget(**kw),
            ConfirmDialog=lambda title, body: ("confirm", title, body),
        ),
    )
    monkeypatch.setattr(manage_pages, "u", fake_u)

    overview = {
        "db_bytes": 5 * 1024 * 1024,
        "cards": 100,
        "kana_reviews": 500,
        "sessions": 10,
        "course_items": 20,
        "course_units": 50,
        "course_events": 200,
        "compacted_course_reviews": 30,
        "pending_course_questions": 5,
        "completed_course_questions": 300,
        "evidence_rows": 400,
        "archived_receipts": 60,
        "earliest_local_date": "2026-10-10",
        "latest_local_date": "2026-12-06",
        "cleanable_all_bytes": {"total": 2 * 1024 * 1024},
    }
    preview = {
        "label": "保留最近 7 天，清理更早历史",
        "total_items": 15,
        "counts": {"archived_receipts": 10, "course_events_deleted": 5},
        "estimated_bytes": {"total": 1024 * 1024},
    }
    model = backup_display.record_manager_model(
        overview,
        preview,
        default_start="2026-11-30",
        default_end="2026-12-06",
        default_cutoff="2026-11-29",
    )
    handles = manage_pages.build_record_manager_page(
        model,
        heading_builder=lambda t: FakeWidget(text=t),
        note_builder=lambda t: FakeWidget(text=t),
        entry_card_builder=lambda *c, **kw: FakeWidget(*c),
        on_export_change=lambda *a, **k: None,
        on_export_scoped=lambda *a, **k: None,
        on_cleanup_change=lambda *a, **k: None,
        on_cleanup_run=lambda *a, **k: None,
        on_export_full=lambda *a, **k: None,
        on_import_backup=lambda *a, **k: None,
        on_export_previous=lambda *a, **k: None,
        on_convert_legacy=lambda *a, **k: None,
    )
    assert handles.cleanup_button.enabled is True
    assert handles.export_custom_box.children == []
    manage_pages.sync_export_controls(handles, show_custom=True, show_progress_toggle=False, hint_text="自定义")
    assert len(handles.export_custom_box.children) == 4
    assert handles.export_progress_box.children == []
    assert handles.export_hint_label.text == "自定义"
    manage_pages.sync_cleanup_controls(handles, show_custom=True, preview_text="无可清理", can_clean=False)
    assert len(handles.cleanup_custom_box.children) == 2
    assert handles.cleanup_button.enabled is False
    dlg = manage_pages.build_cleanup_confirm_dialog(backup_display.cleanup_confirm_model(preview))
    assert dlg[0] == "confirm" and dlg[1] == "确认清理学习历史"

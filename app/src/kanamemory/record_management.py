"""Scoped learning-record export and progress-preserving historical cleanup.

Live learning progress (FSRS cards/units, review counts, schedules, prerequisites,
active queues, checkpoints, and user settings) is always preserved. Historical
details (archived unrated practice receipts, exposure logs, redundant question
snapshots inside evidence, superseded intermediate course events, unreached
session tails, and finished old diagnostics) can be exported by date range or
safely compacted in one atomic transaction with pre-cleanup rollback backup.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

from . import app_clock, record_transport

COMPACTION_SETTING = "history_compaction_v1"
COMPACTION_VERSION = 1
_RECENT_SAFETY_WINDOW = timedelta(hours=48)
_READING_KINDS = frozenset({"vocab_reading", "vocab_reading_choice"})
_BULKY_HISTORY_SETTING_PREFIXES = (
    "practice_archive_v1:",
    "learning_replacement_v1:",
    "retention_check_v1:",
    "retention_check_v2:",
    "retention_ai_v1:",
    "retention_dialogue_v1:",
    "retention_dialogue_form_v1:",
    "retention_scope_ai_v1:",
    "retention_scope_form_v1:",
    "retention_source_guard_v1:",
    "retention_confirmation_v1:",
    "content_history_v1:",
    "content_history_status_v1:",
)

EXPORT_PRESETS: tuple[tuple[str, str], ...] = (
    ("all", "全部记录（完整可恢复备份）"),
    ("1d", "最近 24 小时（滚动）"),
    ("3d", "最近 3 天"),
    ("7d", "最近 7 天"),
    ("30d", "最近 30 天"),
    ("progress_only", "仅当前学习进度（不含历史明细）"),
    ("custom", "自定义日期范围"),
)

CLEANUP_PRESETS: tuple[tuple[str, str], ...] = (
    ("keep_7d", "保留最近 7 天，清理更早历史"),
    ("keep_30d", "保留最近 30 天，清理更早历史"),
    ("keep_3d", "保留最近 3 天，清理更早历史"),
    ("keep_1d", "保留最近 1 天，清理更早历史"),
    ("all_cleanable", "清理全部可清理历史（保留全部进度）"),
    ("before_date", "自定义：清理此日期之前"),
)


@dataclass(frozen=True)
class CleanupOptions:
    preset: str = "keep_7d"
    cutoff_date: str | None = None
    archived_practice: bool = True
    evidence_history: bool = True
    course_history: bool = True
    kana_and_diagnostics: bool = True
    # Freeze only eligibility while the confirmation dialog is open.
    preview_at: datetime | None = None
    old_queue: bool | None = None
    diagnostics: bool | None = None
    unscored: bool | None = None
    tutor_logs: bool | None = None


@dataclass(frozen=True)
class ScopedExportOptions:
    preset: str = "7d"
    start_date: str | None = None
    end_date: str | None = None
    include_progress: bool = True


def _table_exists(db: sqlite3.Connection, name: str) -> bool:
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _utc(dt: datetime | None = None) -> datetime:
    value = app_clock.utc_now() if dt is None else dt
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("时间缺少时区信息。")
    return value.astimezone(timezone.utc)


def _parse_iso_utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return dt.astimezone(timezone.utc)


def _parse_local_date(raw: str | None, label: str) -> date:
    text = (raw or "").strip()
    if not text:
        raise ValueError(f"请输入{label}（格式 YYYY-MM-DD）。")
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{label}格式不正确，请使用 YYYY-MM-DD（例如 2026-12-06）。") from exc


def _zone(tz: Any) -> Any:
    if tz is None:
        return timezone.utc
    if isinstance(tz, str):
        try:
            return ZoneInfo(tz)
        except Exception:  # noqa: BLE001
            return timezone.utc
    return tz


def validate_compaction_setting(value: Any, db: sqlite3.Connection | None = None) -> dict[str, Any]:
    """Validate ``app_setting['history_compaction_v1']`` strictly before restore/use."""
    if (
        not isinstance(value, dict)
        or set(value) != {"version", "compacted_at_utc", "course_pruned_primary_by_unit"}
        or type(value["version"]) is not int
        or value["version"] != COMPACTION_VERSION
    ):
        raise ValueError("历史精简标记格式不正确。")
    if _parse_iso_utc(value["compacted_at_utc"]) is None:
        raise ValueError("历史精简时间格式不正确。")
    counts = value["course_pruned_primary_by_unit"]
    if not isinstance(counts, dict) or len(counts) > 1000000:
        raise ValueError("历史精简计数格式不正确。")
    for unit_id, count in counts.items():
        if (
            not isinstance(unit_id, str)
            or not unit_id
            or len(unit_id) > 256
            or type(count) is not int
            or not 1 <= count <= 10**9
        ):
            raise ValueError("历史精简单元计数无效。")
    if db is not None and counts and _table_exists(db, "learning_unit"):
        existing = {row[0] for row in db.execute("SELECT unit_id FROM learning_unit")}
        if not set(counts) <= existing:
            raise ValueError("历史精简标记引用了不存在的学习能力。")
    return value


def load_compacted_primary_counts(db: sqlite3.Connection) -> dict[str, int]:
    """Read validated per-unit compacted primary course review counts, or empty dict."""
    row = db.execute("SELECT value_json FROM app_setting WHERE key=?", (COMPACTION_SETTING,)).fetchone()
    if row is None:
        return {}
    data = validate_compaction_setting(json.loads(row[0]), db=db)
    return dict(data["course_pruned_primary_by_unit"])


def prune_compacted_units(db: sqlite3.Connection, removed_unit_ids: Iterable[str]) -> None:
    """Remove deleted units from ``history_compaction_v1`` inside the caller's transaction."""
    removed = set(removed_unit_ids)
    if not removed:
        return
    row = db.execute("SELECT value_json FROM app_setting WHERE key=?", (COMPACTION_SETTING,)).fetchone()
    if row is None:
        return
    try:
        data = validate_compaction_setting(json.loads(row[0]))
    except ValueError:
        db.execute("DELETE FROM app_setting WHERE key=?", (COMPACTION_SETTING,))
        return
    counts = {uid: cnt for uid, cnt in data["course_pruned_primary_by_unit"].items() if uid not in removed}
    if len(counts) == len(data["course_pruned_primary_by_unit"]):
        return
    if not counts:
        db.execute("DELETE FROM app_setting WHERE key=?", (COMPACTION_SETTING,))
        return
    updated = {**data, "course_pruned_primary_by_unit": counts}
    db.execute(
        "INSERT INTO app_setting VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
        (COMPACTION_SETTING, json.dumps(updated, ensure_ascii=False, allow_nan=False)),
    )


def _chunks(values: Iterable[str], size: int = 400):
    items = list(values)
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _setting_timestamp(key: str, value: Any) -> datetime | None:
    if not isinstance(value, dict):
        return None
    for field in (
        "archived_at_utc",
        "created_at_utc",
        "completed_at_utc",
        "updated_at_utc",
        "started_at_utc",
        "decided_at_utc",
        "occurred_at_utc",
        "at_utc",
        "at",
    ):
        dt = _parse_iso_utc(value.get(field))
        if dt is not None:
            return dt
    before = value.get("before")
    if isinstance(before, dict):
        for field in ("updated_at_utc", "created_at_utc"):
            dt = _parse_iso_utc(before.get(field))
            if dt is not None:
                return dt
    return None


def _resolve_export_window(
    options: ScopedExportOptions,
    *,
    now: datetime,
    tz: Any,
) -> tuple[datetime | None, datetime | None, str, str]:
    preset = options.preset
    zone = _zone(tz)
    local_now = now.astimezone(zone)
    if preset == "all":
        return None, None, "all", "全部记录（完整可恢复备份）"
    if preset == "progress_only":
        return now, now, "progress", "仅当前学习进度（不含历史明细）"
    if preset in {"1d", "3d", "7d", "30d"}:
        days = int(preset[:-1])
        start_utc = now - timedelta(days=days)
        label = f"最近 {days} 天"
        return start_utc, now + timedelta(seconds=1), preset, label
    if preset == "custom":
        start_d = _parse_local_date(options.start_date, "开始日期")
        end_d = _parse_local_date(options.end_date, "结束日期")
        if end_d < start_d:
            raise ValueError("结束日期不能早于开始日期。")
        start_local = datetime.combine(start_d, time.min, tzinfo=zone)
        end_local = datetime.combine(end_d + timedelta(days=1), time.min, tzinfo=zone)
        tag = f"{start_d.isoformat()}_{end_d.isoformat()}"
        label = f"{start_d.isoformat()} 至 {end_d.isoformat()}"
        return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc), tag, label
    raise ValueError(f"不支持的导出范围：{preset}")


def _resolve_cleanup_cutoff(
    options: CleanupOptions,
    *,
    now: datetime,
    tz: Any,
) -> tuple[datetime, str]:
    if options.preview_at is not None:
        now = min(now, _utc(options.preview_at))
    preset = options.preset
    zone = _zone(tz)
    if preset in {"keep_1d", "keep_3d", "keep_7d", "keep_30d"}:
        days = int(preset.split("_")[1][:-1])
        return now - timedelta(days=days), f"保留最近 {days} 天，清理更早历史"
    if preset == "all_cleanable":
        return now + timedelta(seconds=1), "清理全部可清理历史（保留全部进度）"
    if preset == "before_date":
        cut_d = _parse_local_date(options.cutoff_date, "截止日期")
        cut_local = datetime.combine(cut_d, time.min, tzinfo=zone)
        return cut_local.astimezone(timezone.utc), f"清理 {cut_d.isoformat()} 之前的历史"
    raise ValueError(f"不支持的清理范围：{preset}")


def _database_disk_bytes(db: sqlite3.Connection, data_dir: Path | None) -> int:
    total = 0
    if data_dir is not None:
        for suffix in ("progress.sqlite3", "progress.sqlite3-wal", "progress.sqlite3-shm"):
            p = Path(data_dir) / suffix
            try:
                if p.is_file():
                    total += p.stat().st_size
            except OSError:
                pass
    if total > 0:
        return total
    page_count = db.execute("PRAGMA page_count").fetchone()[0]
    page_size = db.execute("PRAGMA page_size").fetchone()[0]
    return int(page_count) * int(page_size)


def _table_schema_columns(db: sqlite3.Connection, name: str) -> list[str]:
    if _table_exists(db, name):
        return [row[1] for row in db.execute("PRAGMA table_info(" + name + ")")]
    from .learning_store import ensure_schema
    from . import learning_evidence, tutor_memory
    schema = sqlite3.connect(":memory:")
    try:
        if name in ("practice_attempt", "word_spelling_attempt"):
            # ZIP needs a real column list even when this legacy table has no rows.
            from .record_schema import create_base
            create_base(schema)
            return [row[1] for row in schema.execute("PRAGMA table_info(" + name + ")")]
        ensure_schema(schema)
        learning_evidence.ensure_schema(schema)
        tutor_memory.ensure_schema(schema)
        return [row[1] for row in schema.execute("PRAGMA table_info(" + name + ")")]
    finally:
        schema.close()


def _in_window(raw_ts: str | None, start_utc: datetime | None, end_utc: datetime | None) -> bool:
    if start_utc is None or end_utc is None:
        return True
    if start_utc >= end_utc:
        return False
    dt = _parse_iso_utc(raw_ts)
    if dt is None:
        return False
    return start_utc <= dt < end_utc


def _evidence_history_plan(db, effective_exposure_cutoff, protected_ev_delete, protected_ev_aq):
    """Separate removing exposure events from stripping redundant assessment snapshots."""
    delete_evidence_ids: set[str] = set()
    strip_evidence_aq_ids: set[str] = set()
    evidence_bytes = 0
    for row in db.execute(
        "SELECT event_id, role, occurred_at_utc, snapshot_json FROM learning_evidence"
    ).fetchall():
        eid = row["event_id"]
        dt = _parse_iso_utc(row["occurred_at_utc"])
        if row["role"] == "exposure":
            if eid not in protected_ev_delete and (dt is None or dt < effective_exposure_cutoff):
                delete_evidence_ids.add(eid)
                evidence_bytes += len(row["snapshot_json"].encode("utf-8")) + 180
                continue
        if eid not in protected_ev_aq and (dt is None or dt < effective_exposure_cutoff):
            raw_snap = row["snapshot_json"]
            if '"assessment_question"' in raw_snap:
                snap = json.loads(raw_snap)
                if isinstance(snap, dict) and "assessment_question" in snap:
                    stripped = {k: v for k, v in snap.items() if k != "assessment_question"}
                    saved = len(raw_snap.encode("utf-8")) - len(
                        json.dumps(stripped, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    )
                    if saved > 0:
                        strip_evidence_aq_ids.add(eid)
                        evidence_bytes += saved
    return delete_evidence_ids, strip_evidence_aq_ids, evidence_bytes


def _diagnostic_receipts_plan(db, cutoff_utc, effective_exposure_cutoff):
    """Keep the latest attempt on each pair without a formal review."""
    delete_practice_attempt_ids: set[str] = set()
    delete_tutor_app_ids: set[str] = set()
    kana_bytes = 0
    reviewed_pairs = {
        (r[0], r[1])
        for r in db.execute("SELECT DISTINCT content_id, script FROM study_card WHERE review_count > 0")
    }
    latest_unreviewed: dict[tuple[str, str], str] = {}
    attempts = db.execute(
        "SELECT attempt_id, content_id, script, occurred_at_utc FROM practice_attempt ORDER BY rowid"
    ).fetchall()
    for r in attempts:
        pair = (r["content_id"], r["script"])
        if pair not in reviewed_pairs:
            latest_unreviewed[pair] = r["attempt_id"]
    keep_attempts = set(latest_unreviewed.values())
    for r in attempts:
        if r["attempt_id"] in keep_attempts:
            continue
        dt = _parse_iso_utc(r["occurred_at_utc"])
        if dt is None or dt < effective_exposure_cutoff:
            delete_practice_attempt_ids.add(r["attempt_id"])
            kana_bytes += 120

    if _table_exists(db, "tutor_memory_application"):
        for r in db.execute("SELECT request_id, created_at_utc FROM tutor_memory_application").fetchall():
            dt = _parse_iso_utc(r["created_at_utc"])
            if dt is None or dt < cutoff_utc:
                delete_tutor_app_ids.add(r["request_id"])
                kana_bytes += 120
    return delete_practice_attempt_ids, delete_tutor_app_ids, kana_bytes


def _collect_cleanup_plan(
    db: sqlite3.Connection,
    options: CleanupOptions,
    *,
    now: datetime,
    cutoff_utc: datetime,
) -> dict[str, Any]:
    """Compute the exact safe-to-clean row sets without mutating the database."""
    selected = (options.old_queue, options.diagnostics, options.unscored, options.tutor_logs)
    legacy = all(flag is None for flag in selected)
    queue, diagnostics, attempts, logs = ((options.kana_and_diagnostics,) * 4
                                         if legacy else tuple(map(bool, selected)))
    has_learning = _table_exists(db, "learning_content") and _table_exists(db, "learning_event")
    has_evidence = _table_exists(db, "learning_evidence")
    has_tutor = _table_exists(db, "tutor_memory_claim")

    # Always protect the live 60-second feedback cooldown window; for date/day cutoffs honor cutoff_utc directly.
    eligibility = min(now, _utc(options.preview_at)) if options.preview_at is not None else now
    cooldown_floor = eligibility - timedelta(seconds=60)
    effective_event_cutoff = min(cutoff_utc, cooldown_floor) if options.preset != "all_cleanable" else cutoff_utc
    effective_exposure_cutoff = min(cutoff_utc, cooldown_floor) if options.preset != "all_cleanable" else cutoff_utc

    # 1. Inspect app_setting references that anchor historical rows.
    active_sessions = {row[0] for row in db.execute("SELECT session_id FROM session_checkpoint")}
    bridge_sessions: set[str] = set()
    content_history_locators: set[str] = set()
    content_history_evidence: set[str] = set()
    material_validity_evidence: set[str] = set()
    material_validity_questions: set[str] = set()
    kana_probe_evidence: set[str] = set()
    kana_probe_retired_ids: set[str] = set()
    session_content_sessions: set[str] = set()
    content_queue_questions: set[str] = set()
    active_retention_ep: str | None = None
    retention_episodes: dict[str, tuple[str, dict[str, Any]]] = {}
    retention_protected_eps: set[str] = set()
    retention_dependents_by_ep: dict[str, list[str]] = {}
    retention_confirmation_by_ep: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    replacement_rows: dict[str, tuple[str, dict[str, Any]]] = {}  # old_qid -> (key, data)
    archive_course_rows: list[tuple[str, str, datetime | None, int]] = []  # (key, qid, ts, size)
    archive_session_rows: dict[str, list[tuple[str, datetime | None, int]]] = {}  # sid -> [(key, ts, size)]

    for key, raw in db.execute("SELECT key, value_json FROM app_setting").fetchall():
        size = len(key.encode("utf-8")) + len(raw.encode("utf-8"))
        if key == "kana_ability_bridges_v1":
            data = json.loads(raw)
            for u in (data.get("units") or {}).values():
                if isinstance(u, dict) and u.get("native_session_id"):
                    bridge_sessions.add(str(u["native_session_id"]))
        elif key == "retention_active_v2":
            val = json.loads(raw)
            if isinstance(val, str) and val:
                active_retention_ep = val
                retention_protected_eps.add(val)
        elif key.startswith(("retention_check_v1:", "retention_check_v2:")):
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("id"):
                retention_episodes[str(data["id"])] = (key, data)
        elif key.startswith("retention_reservation_v1:"):
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("episode_id"):
                retention_protected_eps.add(str(data["episode_id"]))
        elif key.startswith("retention_handoff_v1:"):
            data = json.loads(raw)
            if isinstance(data, dict):
                if data.get("episode_id"):
                    retention_protected_eps.add(str(data["episode_id"]))
                if data.get("question_id"):
                    content_queue_questions.add(str(data["question_id"]))
        elif key.startswith("material_study_v1:"):
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("diagnostic_id"):
                retention_protected_eps.add(str(data["diagnostic_id"]))
        elif key.startswith("diagnostic_replacement_v1:"):
            data = json.loads(raw)
            if isinstance(data, dict):
                for field in ("episode_id", "diagnostic_id"):
                    if data.get(field):
                        retention_protected_eps.add(str(data[field]))
        elif key.startswith("retention_confirmation_v1:"):
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("episode_id"):
                ep_id = str(data["episode_id"])
                retention_confirmation_by_ep.setdefault(ep_id, []).append((key, data))
                if not data.get("consumed_by") and data.get("status") not in {"consumed", "expired", "cancelled"}:
                    retention_protected_eps.add(ep_id)
        elif key.startswith((
            "retention_ai_v1:",
            "retention_dialogue_v1:",
            "retention_dialogue_form_v1:",
            "retention_scope_ai_v1:",
            "retention_scope_form_v1:",
            "retention_source_guard_v1:",
        )):
            data = json.loads(raw)
            if isinstance(data, dict):
                ep_id = data.get("episode_id") or data.get("diagnostic_id")
                if ep_id:
                    retention_dependents_by_ep.setdefault(str(ep_id), []).append(key)
        elif key.startswith("content_history_v1:"):
            data = json.loads(raw)
            cand = data.get("candidate") if isinstance(data, dict) else None
            if isinstance(cand, dict):
                loc = str(cand.get("locator") or "")
                if loc:
                    content_history_locators.add(loc)
                    if loc.startswith("learning_evidence:"):
                        content_history_evidence.add(loc[18:])
        elif key.startswith("material_validity_history_v1:"):
            data = json.loads(raw)
            if isinstance(data, dict):
                if data.get("event_id"):
                    material_validity_evidence.add(str(data["event_id"]))
                if data.get("question_id"):
                    material_validity_questions.add(str(data["question_id"]))
        elif key == "kana_rule_probes_v1":
            data = json.loads(raw)
            for entry in (data.get("rules") or {}).values():
                if isinstance(entry, dict) and entry.get("trigger_event_id"):
                    kana_probe_evidence.add(str(entry["trigger_event_id"]))
        elif key.startswith("kana_rule_probe_history_v1:"):
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("successor_event_id"):
                kana_probe_evidence.add(str(data["successor_event_id"]))
        elif key.startswith("kana_rule_probe_retired_v1:"):
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("retirement_id"):
                kana_probe_retired_ids.add(str(data["retirement_id"]))
        elif key.startswith("session_content_replacement_v1:"):
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("session_id"):
                session_content_sessions.add(str(data["session_id"]))
        elif key.startswith("content_queue_v1:"):
            data = json.loads(raw)
            if isinstance(data, dict):
                entry = data.get("entry")
                if isinstance(entry, dict) and entry.get("course_question_id"):
                    content_queue_questions.add(str(entry["course_question_id"]))
                if data.get("session_id"):
                    session_content_sessions.add(str(data["session_id"]))
                if data.get("key") and str(data["key"]).startswith(("retention_check_v1:", "retention_check_v2:")):
                    ep_id = str(data["key"]).split(":", 1)[1]
                    retention_protected_eps.add(ep_id)
        elif key.startswith("learning_replacement_v1:question:"):
            data = json.loads(raw)
            if isinstance(data, dict):
                before = data.get("before")
                if isinstance(before, dict) and before.get("question_id"):
                    replacement_rows[str(before["question_id"])] = (key, data)
        elif key.startswith("practice_archive_v1:course:"):
            data = json.loads(raw)
            if isinstance(data, dict):
                before = data.get("before")
                if isinstance(before, dict) and before.get("question_id"):
                    archive_course_rows.append(
                        (key, str(before["question_id"]), _parse_iso_utc(data.get("archived_at_utc")), size)
                    )
        elif key.startswith(("practice_archive_v1:native:", "practice_archive_v1:prefix:")):
            data = json.loads(raw)
            if isinstance(data, dict):
                sid = data.get("session_id") or ((data.get("before") or {}).get("session_id") if isinstance(data.get("before"), dict) else None)
                if sid:
                    archive_session_rows.setdefault(str(sid), []).append(
                        (key, _parse_iso_utc(data.get("archived_at_utc")), size)
                    )

    # 2. Decide which completed retention diagnostics can be cleaned (Category 4).
    delete_retention_setting_keys: set[str] = set()
    delete_retention_episodes: set[str] = set()
    retention_bytes = 0
    if diagnostics:
        for ep_id, (ep_key, data) in retention_episodes.items():
            if ep_id in retention_protected_eps or ep_id == active_retention_ep:
                continue
            status = data.get("status")
            if status in {"active", "open", "pending", "in_progress"}:
                continue
            ep_ts = _setting_timestamp(ep_key, data)
            if ep_ts is not None and ep_ts >= cutoff_utc:
                continue
            delete_retention_episodes.add(ep_id)
            delete_retention_setting_keys.add(ep_key)
            for dep_key in retention_dependents_by_ep.get(ep_id, ()):
                delete_retention_setting_keys.add(dep_key)
            for conf_key, _ in retention_confirmation_by_ep.get(ep_id, ()):
                delete_retention_setting_keys.add(conf_key)

    # Build references still held by SURVIVING retention episodes.
    surviving_ret_questions: set[str] = set(content_queue_questions)
    surviving_ret_events: set[str] = set()
    surviving_ret_evidence: set[str] = set()
    for ep_id, (ep_key, data) in retention_episodes.items():
        if ep_id in delete_retention_episodes:
            continue
        for entry in data.get("entries") or ():
            if not isinstance(entry, dict):
                continue
            if entry.get("course_question_id"):
                surviving_ret_questions.add(str(entry["course_question_id"]))
            if entry.get("anchor_event_id"):
                surviving_ret_events.add(str(entry["anchor_event_id"]))
            if entry.get("event_id"):
                ev_id = str(entry["event_id"])
                surviving_ret_events.add(ev_id)
                surviving_ret_evidence.add("course:" + ev_id)
        for conf_key, cdata in retention_confirmation_by_ep.get(ep_id, ()):
            if conf_key in delete_retention_setting_keys:
                continue
            for field in ("anchor_event_id", "consumed_by"):
                if cdata.get(field):
                    surviving_ret_events.add(str(cdata[field]))
        for dep_key in retention_dependents_by_ep.get(ep_id, ()):
            if dep_key in delete_retention_setting_keys or not dep_key.startswith("retention_ai_v1:"):
                continue
            raw_ai = db.execute("SELECT value_json FROM app_setting WHERE key=?", (dep_key,)).fetchone()
            if raw_ai is None:
                continue
            adata = json.loads(raw_ai[0])
            req = adata.get("request") if isinstance(adata, dict) else None
            if isinstance(req, dict):
                for item in req.get("evidence") or ():
                    if isinstance(item, dict) and item.get("id"):
                        surviving_ret_evidence.add(str(item["id"]))

    if delete_retention_setting_keys:
        for chunk in _chunks(delete_retention_setting_keys):
            marks = ",".join("?" * len(chunk))
            retention_bytes += db.execute(
                f"SELECT COALESCE(SUM(LENGTH(key)+LENGTH(value_json)), 0) FROM app_setting WHERE key IN ({marks})",
                chunk,
            ).fetchone()[0]

    # 3. Collect protected course events & questions + Category 1 (archived_practice) + Category 3 (course_history).
    delete_archive_setting_keys: set[str] = set()
    delete_archive_question_ids: set[str] = set()
    archived_bytes = 0

    delete_course_event_ids: set[str] = set()
    delete_course_question_ids: set[str] = set()
    delete_replacement_setting_keys: set[str] = set()
    pruned_primary_delta: dict[str, int] = {}
    course_bytes = 0

    # References from learning_aux_adjustment & tutor_memory_claim.
    aux_course_anchors: set[str] = set()
    aux_evidence_ids: set[str] = set()
    if has_evidence:
        for row in db.execute("SELECT event_id, card_kind, anchor_event_id FROM learning_aux_adjustment").fetchall():
            aux_evidence_ids.add(row["event_id"])
            if row["card_kind"] == "course":
                aux_course_anchors.add(row["anchor_event_id"])

    tutor_claim_evidence: set[str] = set()
    if has_tutor:
        for (raw_ids,) in db.execute("SELECT evidence_ids_json FROM tutor_memory_claim").fetchall():
            for eid in json.loads(raw_ids or "[]"):
                if isinstance(eid, str):
                    tutor_claim_evidence.add(eid)

    if has_learning:
        # Pending questions & replacement chains reaching pending questions are always protected.
        pending_qids = {
            row[0] for row in db.execute("SELECT question_id FROM learning_question WHERE status='pending'")
        }
        # Map new_qid -> old_qid for replacement chains so any kept new_qid keeps its whole chain.
        new_to_old_repl: dict[str, str] = {}
        old_to_new_repl: dict[str, str] = {}
        for old_qid, (_rkey, rdata) in replacement_rows.items():
            new_q = rdata.get("question")
            if isinstance(new_q, dict) and new_q.get("id"):
                new_id = str(new_q["id"])
                new_to_old_repl[new_id] = old_qid
                old_to_new_repl[old_qid] = new_id

        def expand_repl_chain(seed_qids: Iterable[str]) -> set[str]:
            kept = set(seed_qids)
            stack = list(seed_qids)
            while stack:
                cur = stack.pop()
                for nxt in (new_to_old_repl.get(cur), old_to_new_repl.get(cur)):
                    if nxt and nxt not in kept:
                        kept.add(nxt)
                        stack.append(nxt)
            return kept

        protected_events: set[str] = set(aux_course_anchors) | set(surviving_ret_events)
        for loc in content_history_locators:
            if loc.startswith("learning_event:"):
                protected_events.add(loc[15:])

        # Keep critical per-unit primary event anchors: earliest, latest, latest independent pass,
        # latest reading-kind independent pass, and everything within the recent safety window.
        events_by_unit_primary: dict[str, list[sqlite3.Row]] = {}
        all_events = db.execute(
            """SELECT e.event_id, e.question_id, e.unit_id, e.occurred_at_utc, e.rating, e.role,
                      e.outcome, e.assisted, q.kind,
                      LENGTH(e.state_before_json) + LENGTH(e.state_after_json) +
                      LENGTH(e.review_log_json) + LENGTH(e.result_json) AS ev_bytes,
                      LENGTH(q.snapshot_json) + LENGTH(COALESCE(q.result_json, '')) +
                      LENGTH(q.draft_json) AS q_bytes
               FROM learning_event e JOIN learning_question q ON q.question_id = e.question_id
               ORDER BY e.rowid"""
        ).fetchall()
        for ev in all_events:
            if ev["role"] == "primary":
                events_by_unit_primary.setdefault(ev["unit_id"], []).append(ev)
            ev_dt = _parse_iso_utc(ev["occurred_at_utc"])
            if ev_dt is not None and ev_dt >= effective_event_cutoff:
                protected_events.add(ev["event_id"])
            if ("learning_question:" + ev["question_id"]) in content_history_locators:
                protected_events.add(ev["event_id"])
            if ev["question_id"] in surviving_ret_questions or ev["question_id"] in material_validity_questions:
                protected_events.add(ev["event_id"])
            if ("course:" + ev["event_id"]) in surviving_ret_evidence:
                protected_events.add(ev["event_id"])

        for _uid, evs in events_by_unit_primary.items():
            protected_events.add(evs[0]["event_id"])   # earliest primary (RecentFirsts / first_primary_rating)
            protected_events.add(evs[-1]["event_id"])  # latest primary (scheduler_state_json anchor)
            for ev in reversed(evs):
                if ev["outcome"] == "correct" and not ev["assisted"] and (ev["rating"] or 0) > 1:
                    protected_events.add(ev["event_id"])  # latest independent pass (prerequisites / example badges)
                    break
            for ev in reversed(evs):
                if (
                    ev["kind"] in _READING_KINDS
                    and ev["outcome"] == "correct"
                    and not ev["assisted"]
                    and (ev["rating"] or 0) > 1
                ):
                    protected_events.add(ev["event_id"])  # reading-kind batch_ability_gate pass
                    break

        # Protect any event whose question belongs to a replacement chain reaching a pending/protected question.
        protected_qids = set(pending_qids) | set(surviving_ret_questions) | set(material_validity_questions)
        for loc in content_history_locators:
            if loc.startswith("learning_question:"):
                protected_qids.add(loc[18:])
        for ev in all_events:
            if ev["event_id"] in protected_events:
                protected_qids.add(ev["question_id"])
        protected_qids = expand_repl_chain(protected_qids)
        for ev in all_events:
            if ev["question_id"] in protected_qids:
                protected_events.add(ev["event_id"])

        # Category 1: archived unrated course questions (practice_archive_v1:course:*).
        event_qids = {ev["question_id"] for ev in all_events}
        if options.archived_practice:
            q_sizes = {}
            arch_qids = [qid for _, qid, _, _ in archive_course_rows]
            for chunk in _chunks(arch_qids):
                marks = ",".join("?" * len(chunk))
                for r in db.execute(
                    f"SELECT question_id, status, LENGTH(snapshot_json)+LENGTH(COALESCE(result_json,''))+LENGTH(draft_json) "
                    f"FROM learning_question WHERE question_id IN ({marks})",
                    chunk,
                ).fetchall():
                    if r[1] == "completed":
                        q_sizes[r[0]] = r[2]
            for akey, qid, ats, asize in archive_course_rows:
                if qid in protected_qids or qid in event_qids:
                    continue
                if ats is not None and ats >= cutoff_utc:
                    continue
                if qid in q_sizes:
                    delete_archive_setting_keys.add(akey)
                    delete_archive_question_ids.add(qid)
                    archived_bytes += asize + q_sizes[qid]

        # Category 3: superseded old course learning_event + completed learning_question rows.
        if options.course_history:
            for ev in all_events:
                if ev["event_id"] in protected_events:
                    continue
                delete_course_event_ids.add(ev["event_id"])
                delete_course_question_ids.add(ev["question_id"])
                course_bytes += int(ev["ev_bytes"] or 0) + int(ev["q_bytes"] or 0)
                if ev["role"] == "primary":
                    pruned_primary_delta[ev["unit_id"]] = pruned_primary_delta.get(ev["unit_id"], 0) + 1
            # Any replacement receipts whose ENTIRE chain is now being deleted can also be removed cleanly.
            for old_qid, (rkey, rdata) in replacement_rows.items():
                chain = expand_repl_chain([old_qid])
                if not (chain & protected_qids) and (chain & delete_course_question_ids):
                    delete_replacement_setting_keys.add(rkey)
                    delete_course_question_ids.update(chain)

    # 4. Category 2: learning_evidence cleanup (old role='exposure' deletions + stripping assessment_question blobs).
    delete_evidence_ids: set[str] = set()
    strip_evidence_aq_ids: set[str] = set()
    evidence_bytes = 0
    if options.evidence_history and has_evidence:
        protected_ev_delete = (
            set(aux_evidence_ids)
            | set(tutor_claim_evidence)
            | set(surviving_ret_evidence)
            | set(content_history_evidence)
            | set(material_validity_evidence)
            | set(kana_probe_evidence)
        )
        protected_ev_aq = set(content_history_evidence) | set(material_validity_evidence)
        delete_evidence_ids, strip_evidence_aq_ids, evidence_bytes = _evidence_history_plan(
            db, effective_exposure_cutoff, protected_ev_delete, protected_ev_aq)

    # 5. Category 4 (part B): Finished kana sessions (unreached tail session_question + empty sessions)
    #    + old practice_attempt + old tutor_memory_application receipts.
    delete_empty_sessions: set[str] = set()
    trim_session_tails: dict[str, int] = {}  # session_id -> delete question_index > max_kept
    delete_session_archive_keys: set[str] = set()
    delete_practice_attempt_ids: set[str] = set()
    delete_tutor_app_ids: set[str] = set()
    kana_tail_rows = 0
    kana_bytes = 0

    if queue or options.archived_practice:
        # Sessions referenced by content_history_v1:* cannot have their session_questions trimmed.
        ch_sessions: set[str] = set()
        for loc in content_history_locators:
            if loc.startswith(("session_answer:", "session_question:")):
                parts = loc.split(":")
                if len(parts) >= 2:
                    ch_sessions.add(parts[1])
        protected_sessions = active_sessions | bridge_sessions | session_content_sessions | ch_sessions

        session_max_ref: dict[str, int] = {}
        for sid, mx in db.execute(
            "SELECT session_id, MAX(question_index) FROM session_answer GROUP BY session_id"
        ).fetchall():
            session_max_ref[sid] = max(session_max_ref.get(sid, -1), int(mx))
        for sid, mx in db.execute(
            "SELECT session_id, MAX(question_index) FROM word_spelling_attempt GROUP BY session_id"
        ).fetchall():
            session_max_ref[sid] = max(session_max_ref.get(sid, -1), int(mx))
        sessions_with_reviews = {
            row[0] for row in db.execute("SELECT DISTINCT session_id FROM review_event")
        }

        for row in db.execute(
            """SELECT s.session_id, s.started_at_utc,
                      COUNT(q.question_index) AS q_cnt,
                      MAX(q.question_index) AS q_max,
                      COALESCE(SUM(LENGTH(q.snapshot_json)), 0) AS q_bytes
               FROM study_session s
               LEFT JOIN session_question q ON q.session_id = s.session_id
               GROUP BY s.session_id"""
        ).fetchall():
            sid = row["session_id"]
            if sid in protected_sessions:
                continue
            sdt = _parse_iso_utc(row["started_at_utc"])
            if sdt is not None and sdt >= cutoff_utc:
                continue
            # A receipt can be newer than its session. Retained native and prefix
            # receipts need the original session and question snapshots for validation.
            receipts = archive_session_rows.get(sid, ())
            if options.archived_practice:
                for akey, ats, asize in receipts:
                    if ats is not None and ats < cutoff_utc:
                        delete_session_archive_keys.add(akey)
                        archived_bytes += asize
            if any(akey not in delete_session_archive_keys for akey, _, _ in receipts):
                continue
            max_ref = session_max_ref.get(sid, -1)
            q_cnt = int(row["q_cnt"] or 0)
            q_max = -1 if row["q_max"] is None else int(row["q_max"])
            if max_ref < 0 and sid not in sessions_with_reviews:
                # Abandoned/empty finished session with zero answers and zero review events.
                if queue or (legacy and options.archived_practice):
                    delete_empty_sessions.add(sid)
                    kana_tail_rows += q_cnt
                    kana_bytes += int(row["q_bytes"] or 0) + 120
            elif queue and q_max > max_ref:
                # Trim only unreached tail questions (question_index > max_ref).
                trim_session_tails[sid] = max_ref
                tail_cnt, tail_b = db.execute(
                    "SELECT COUNT(*), COALESCE(SUM(LENGTH(snapshot_json)), 0) FROM session_question "
                    "WHERE session_id=? AND question_index>?",
                    (sid, max_ref),
                ).fetchone()
                kana_tail_rows += int(tail_cnt or 0)
                kana_bytes += int(tail_b or 0)

    listening = 0
    if attempts or logs:
        eligible, applications, _ = _diagnostic_receipts_plan(db, cutoff_utc, effective_exposure_cutoff)
        if attempts:
            from .domain import LISTENING_SKILLS
            delete_practice_attempt_ids = eligible
            listening = sum(skill in LISTENING_SKILLS for aid, skill in
                            db.execute("SELECT attempt_id, skill FROM practice_attempt") if aid in eligible)
        if logs:
            delete_tutor_app_ids = applications
        kana_bytes += 120 * (len(delete_practice_attempt_ids) + len(delete_tutor_app_ids))

    return {
        "cutoff_utc": cutoff_utc.isoformat(),
        "delete_archive_setting_keys": delete_archive_setting_keys,
        "delete_archive_question_ids": delete_archive_question_ids,
        "delete_course_event_ids": delete_course_event_ids,
        "delete_course_question_ids": delete_course_question_ids,
        "delete_replacement_setting_keys": delete_replacement_setting_keys,
        "pruned_primary_delta": pruned_primary_delta,
        "delete_evidence_ids": delete_evidence_ids,
        "strip_evidence_aq_ids": strip_evidence_aq_ids,
        "delete_empty_sessions": delete_empty_sessions,
        "trim_session_tails": trim_session_tails,
        "delete_session_archive_keys": delete_session_archive_keys,
        "delete_practice_attempt_ids": delete_practice_attempt_ids,
        "delete_retention_episodes": delete_retention_episodes,
        "delete_retention_setting_keys": delete_retention_setting_keys,
        "delete_tutor_app_ids": delete_tutor_app_ids,
        "counts": {
            "archived_practice_rows": len(delete_archive_question_ids),
            "archived_receipts": len(delete_archive_setting_keys) + len(delete_session_archive_keys),
            "evidence_exposure_deleted": len(delete_evidence_ids),
            "evidence_snapshots_stripped": len(strip_evidence_aq_ids),
            "course_events_deleted": len(delete_course_event_ids),
            "course_questions_deleted": len(delete_course_question_ids),
            "kana_empty_sessions": len(delete_empty_sessions),
            "kana_tail_questions": kana_tail_rows,
            "practice_attempts_deleted": len(delete_practice_attempt_ids),
            "listening_attempts_deleted": listening,
            "diagnostics_deleted": len(delete_retention_episodes),
            "tutor_apps_deleted": len(delete_tutor_app_ids),
        },
        "estimated_bytes": {
            "archived_practice": archived_bytes,
            "evidence_history": evidence_bytes,
            "course_history": course_bytes,
            "kana_and_diagnostics": kana_bytes + retention_bytes,
            "total": archived_bytes + evidence_bytes + course_bytes + kana_bytes + retention_bytes,
        },
    }


def overview(db: sqlite3.Connection, *, data_dir: Path | None = None, tz: Any = None, now: datetime | None = None) -> dict[str, Any]:
    """Read-only storage & history overview for the learning-record manager page."""
    now_utc = _utc(now)
    zone = _zone(tz)
    db_bytes = _database_disk_bytes(db, data_dir)
    cards = db.execute("SELECT COUNT(*) FROM study_card").fetchone()[0]
    kana_reviews = db.execute("SELECT COUNT(*) FROM review_event").fetchone()[0]
    word_skills = ("word_kana", "word_meaning_kana", "word_romaji")
    word_cards = db.execute(
        "SELECT COUNT(*) FROM study_card WHERE skill IN (?,?,?)", word_skills
    ).fetchone()[0]
    word_reviews = db.execute(
        "SELECT COUNT(*) FROM review_event JOIN study_card USING(card_id) WHERE skill IN (?,?,?)",
        word_skills,
    ).fetchone()[0]
    sessions = db.execute("SELECT COUNT(*) FROM study_session").fetchone()[0]
    active_sessions = db.execute("SELECT COUNT(*) FROM session_checkpoint").fetchone()[0]
    session_questions = db.execute("SELECT COUNT(*) FROM session_question").fetchone()[0]

    has_learning = _table_exists(db, "learning_content") and _table_exists(db, "learning_event")
    course_items = db.execute("SELECT COUNT(*) FROM learning_content").fetchone()[0] if has_learning else 0
    course_units = db.execute("SELECT COUNT(*) FROM learning_unit").fetchone()[0] if has_learning else 0
    course_events = db.execute("SELECT COUNT(*) FROM learning_event").fetchone()[0] if has_learning else 0
    pending_course_questions = (
        db.execute("SELECT COUNT(*) FROM learning_question WHERE status='pending'").fetchone()[0] if has_learning else 0
    )
    completed_course_questions = (
        db.execute("SELECT COUNT(*) FROM learning_question WHERE status='completed'").fetchone()[0] if has_learning else 0
    )

    has_evidence = _table_exists(db, "learning_evidence")
    evidence_rows = db.execute("SELECT COUNT(*) FROM learning_evidence").fetchone()[0] if has_evidence else 0
    archived_receipts = db.execute(
        "SELECT COUNT(*) FROM app_setting WHERE key GLOB 'practice_archive_v1:*'"
    ).fetchone()[0]
    diagnostics_count = db.execute(
        "SELECT COUNT(*) FROM app_setting WHERE key GLOB 'retention_check_v[12]:*'"
    ).fetchone()[0]

    # Include both optional attempt streams that are visible in scoped exports.
    spelling = _table_exists(db, "word_spelling_attempt")
    practice = _table_exists(db, "practice_attempt")
    min_dt: datetime | None = None
    max_dt: datetime | None = None
    # SQL text extrema lose interior rows with other UTC offsets. Stream all
    # available sources and compare instants before formatting in the display zone.
    for name, present in (
        ("review_event", True),
        ("learning_event", has_learning),
        ("learning_evidence", has_evidence),
        ("word_spelling_attempt", spelling),
        ("practice_attempt", practice),
    ):
        if not present:
            continue
        for (raw,) in db.execute("SELECT occurred_at_utc FROM " + name):
            try:
                dt = _parse_iso_utc(raw)
                if dt is None:
                    continue
                # A valid UTC instant can still be outside the local calendar.
                if dt.year in (1, 9999):
                    dt.astimezone(zone)
            except (ValueError, OverflowError):
                continue
            if min_dt is None or dt < min_dt:
                min_dt = dt
            if max_dt is None or dt > max_dt:
                max_dt = dt

    # Older stores cannot safely preview branches whose reference tables are missing.
    preview = CleanupOptions(preset="all_cleanable")
    if not spelling or not practice:
        preview = CleanupOptions(preset="all_cleanable", archived_practice=spelling, old_queue=spelling,
                                 diagnostics=True, unscored=practice, tutor_logs=practice)
    plan_all = _collect_cleanup_plan(
        db, preview, now=now_utc, cutoff_utc=now_utc + timedelta(seconds=1)
    )
    compacted_counts = load_compacted_primary_counts(db)
    return {
        "db_bytes": db_bytes,
        "cards": int(cards),
        "kana_reviews": int(kana_reviews),
        "word_cards": int(word_cards),
        "word_reviews": int(word_reviews),
        "sessions": int(sessions),
        "active_sessions": int(active_sessions),
        "session_questions": int(session_questions),
        "course_items": int(course_items),
        "course_units": int(course_units),
        "course_events": int(course_events),
        "compacted_course_reviews": int(sum(compacted_counts.values())),
        "pending_course_questions": int(pending_course_questions),
        "completed_course_questions": int(completed_course_questions),
        "evidence_rows": int(evidence_rows),
        "archived_receipts": int(archived_receipts),
        "diagnostics_count": int(diagnostics_count),
        "earliest_local_date": min_dt.astimezone(zone).date().isoformat() if min_dt is not None else None,
        "latest_local_date": max_dt.astimezone(zone).date().isoformat() if max_dt is not None else None,
        "cleanable_all_counts": plan_all["counts"],
        "cleanable_all_bytes": plan_all["estimated_bytes"],
    }


def preview_cleanup(
    db: sqlite3.Connection,
    options: CleanupOptions,
    *,
    tz: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Dry-run summary of what ``clean_history`` will remove for ``options``."""
    now_utc = _utc(now)
    cutoff_utc, label = _resolve_cleanup_cutoff(options, now=now_utc, tz=tz)
    plan = _collect_cleanup_plan(db, options, now=now_utc, cutoff_utc=cutoff_utc)
    return {
        "label": label,
        "cutoff_utc": plan["cutoff_utc"],
        "counts": plan["counts"],
        "estimated_bytes": plan["estimated_bytes"],
        "total_items": (
            plan["counts"]["archived_practice_rows"]
            + plan["counts"]["archived_receipts"]
            + plan["counts"]["course_questions_deleted"]
            + plan["counts"]["evidence_exposure_deleted"]
            + plan["counts"]["evidence_snapshots_stripped"]
            + plan["counts"]["course_events_deleted"]
            + plan["counts"]["kana_tail_questions"]
            + plan["counts"]["kana_empty_sessions"]
            + plan["counts"]["practice_attempts_deleted"]
            + plan["counts"]["diagnostics_deleted"]
            + plan["counts"]["tutor_apps_deleted"]
        ),
    }


def clean_history(
    store,
    db: sqlite3.Connection,
    options: CleanupOptions,
    *,
    tz: Any = None,
    now: datetime | None = None,
    cancel_check=None,
) -> dict[str, Any]:
    """Atomically clean selected historical records while preserving all live progress.

    Writes an automatic pre-cleanup recovery backup first, executes all deletions
    inside one ``BEGIN IMMEDIATE`` transaction, verifies foreign-key and backup
    integrity, and runs ``VACUUM`` outside the transaction to reclaim disk space.
    """
    from .progress_backup import _export_locked_snapshot, _recovery_path, _write_recovery_file
    from .learning_store import validate_backup_rows as validate_learning_rows
    from . import learning_evidence

    if db.in_transaction:
        raise RuntimeError("Cannot clean history inside another transaction")
    check = cancel_check or (lambda: None)
    check()
    now_utc = _utc(now)
    cutoff_utc, label = _resolve_cleanup_cutoff(options, now=now_utc, tz=tz)
    before_bytes = _database_disk_bytes(db, getattr(store, "data_dir", None))

    rollback_path: Path | None = None
    with db:
        db.execute("BEGIN IMMEDIATE")
        check()
        plan = _collect_cleanup_plan(db, options, now=now_utc, cutoff_utc=cutoff_utc)
        total_ops = (
            len(plan["delete_archive_setting_keys"])
            + len(plan["delete_archive_question_ids"])
            + len(plan["delete_course_event_ids"])
            + len(plan["delete_course_question_ids"])
            + len(plan["delete_replacement_setting_keys"])
            + len(plan["delete_evidence_ids"])
            + len(plan["strip_evidence_aq_ids"])
            + len(plan["delete_empty_sessions"])
            + len(plan["trim_session_tails"])
            + len(plan["delete_session_archive_keys"])
            + len(plan["delete_practice_attempt_ids"])
            + len(plan["delete_retention_setting_keys"])
            + len(plan["delete_tutor_app_ids"])
        )
        if total_ops == 0:
            return {
                "cleaned": False,
                "label": label,
                "counts": plan["counts"],
                "estimated_bytes": plan["estimated_bytes"],
                "before_bytes": before_bytes,
                "after_bytes": before_bytes,
                "rollback_path": None,
            }

        # Always save a pre-cleanup recovery ZIP before mutating learner rows.
        data_dir = getattr(store, "data_dir", None)
        if data_dir is not None:
            rollback_path = _recovery_path(Path(data_dir), now_utc)
            snapshot = _export_locked_snapshot(store)
            check()
            _write_recovery_file(rollback_path, snapshot)
            del snapshot
            check()

        # 1. Delete archived course receipts + their ungraded completed learning_question rows.
        for chunk in _chunks(plan["delete_archive_setting_keys"]):
            marks = ",".join("?" * len(chunk))
            db.execute(f"DELETE FROM app_setting WHERE key IN ({marks})", chunk)
        for chunk in _chunks(plan["delete_archive_question_ids"]):
            marks = ",".join("?" * len(chunk))
            db.execute(f"DELETE FROM learning_question WHERE question_id IN ({marks})", chunk)

        # 2. Delete superseded old course events + their completed learning_question rows + dead replacement receipts,
        #    and accumulate compacted primary review counts in history_compaction_v1.
        for chunk in _chunks(plan["delete_replacement_setting_keys"]):
            marks = ",".join("?" * len(chunk))
            db.execute(f"DELETE FROM app_setting WHERE key IN ({marks})", chunk)
        for chunk in _chunks(plan["delete_course_event_ids"]):
            marks = ",".join("?" * len(chunk))
            db.execute(f"DELETE FROM learning_event WHERE event_id IN ({marks})", chunk)
        for chunk in _chunks(plan["delete_course_question_ids"]):
            marks = ",".join("?" * len(chunk))
            db.execute(f"DELETE FROM learning_question WHERE question_id IN ({marks})", chunk)
        if plan["pruned_primary_delta"]:
            existing_counts = load_compacted_primary_counts(db)
            for uid, delta in plan["pruned_primary_delta"].items():
                existing_counts[uid] = existing_counts.get(uid, 0) + int(delta)
            payload = {
                "version": COMPACTION_VERSION,
                "compacted_at_utc": now_utc.isoformat(),
                "course_pruned_primary_by_unit": existing_counts,
            }
            validate_compaction_setting(payload, db=db)
            db.execute(
                "INSERT INTO app_setting VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                (COMPACTION_SETTING, json.dumps(payload, ensure_ascii=False, allow_nan=False)),
            )

        # 3. Clean old evidence exposure rows and strip bulky assessment_question snapshots from old evidence.
        for chunk in _chunks(plan["delete_evidence_ids"]):
            marks = ",".join("?" * len(chunk))
            db.execute(f"DELETE FROM learning_evidence WHERE event_id IN ({marks})", chunk)
        if plan["strip_evidence_aq_ids"]:
            for chunk in _chunks(plan["strip_evidence_aq_ids"]):
                check()
                marks = ",".join("?" * len(chunk))
                rows = db.execute(
                    f"SELECT event_id, snapshot_json FROM learning_evidence WHERE event_id IN ({marks})", chunk
                ).fetchall()
                updates = []
                for row in rows:
                    snap = json.loads(row["snapshot_json"])
                    if isinstance(snap, dict) and "assessment_question" in snap:
                        snap.pop("assessment_question", None)
                        updates.append(
                            (json.dumps(snap, ensure_ascii=False, allow_nan=False, separators=(",", ":")), row["event_id"])
                        )
                if updates:
                    db.executemany("UPDATE learning_evidence SET snapshot_json=? WHERE event_id=?", updates)
        if plan["delete_evidence_ids"] or plan["strip_evidence_aq_ids"]:
            learning_evidence._bump(db)

        # 4. Delete optional session archive receipts, trim unreached session tails, remove empty sessions,
        #    old practice attempts, completed old diagnostics, and old tutor idempotency receipts.
        for chunk in _chunks(plan["delete_session_archive_keys"]):
            marks = ",".join("?" * len(chunk))
            db.execute(f"DELETE FROM app_setting WHERE key IN ({marks})", chunk)
        for sid, max_kept in plan["trim_session_tails"].items():
            db.execute(
                "DELETE FROM session_question WHERE session_id=? AND question_index>?",
                (sid, max_kept),
            )
        for chunk in _chunks(plan["delete_empty_sessions"]):
            marks = ",".join("?" * len(chunk))
            db.execute(f"DELETE FROM session_question WHERE session_id IN ({marks})", chunk)
            db.execute(f"DELETE FROM study_session WHERE session_id IN ({marks})", chunk)
        for chunk in _chunks(plan["delete_practice_attempt_ids"]):
            marks = ",".join("?" * len(chunk))
            db.execute(f"DELETE FROM practice_attempt WHERE attempt_id IN ({marks})", chunk)
        for chunk in _chunks(plan["delete_retention_setting_keys"]):
            marks = ",".join("?" * len(chunk))
            db.execute(f"DELETE FROM app_setting WHERE key IN ({marks})", chunk)
        for chunk in _chunks(plan["delete_tutor_app_ids"]):
            marks = ",".join("?" * len(chunk))
            db.execute(f"DELETE FROM tutor_memory_application WHERE request_id IN ({marks})", chunk)

        # 5. Verify referential and course/evidence invariants before committing!
        check()
        if _table_exists(db, "dispatch_meta"):
            from .dispatch_state import checkpoint
            checkpoint(db)
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("清理校验失败：外键关系不一致，已自动回滚。")
        if _table_exists(db, "learning_meta"):
            validate_learning_rows(db)
        if _table_exists(db, "evidence_meta"):
            learning_evidence.validate_backup_rows(db)
        check()

    # Reclaim disk space on device (VACUUM requires autocommit outside transaction).
    try:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error:
        pass
    try:
        db.execute("VACUUM")
    except sqlite3.Error:
        pass
    after_bytes = _database_disk_bytes(db, getattr(store, "data_dir", None))
    if hasattr(store, "reset_choice_history"):
        store.reset_choice_history()
    return {
        "cleaned": True,
        "label": label,
        "cutoff_utc": plan["cutoff_utc"],
        "counts": plan["counts"],
        "estimated_bytes": plan["estimated_bytes"],
        "before_bytes": before_bytes,
        "after_bytes": after_bytes,
        "rollback_path": str(rollback_path) if rollback_path is not None else None,
    }


def export_scoped_records(
    store,
    db: sqlite3.Connection,
    options: ScopedExportOptions,
    *,
    tz: Any = None,
    now: datetime | None = None,
    cancel_check=None,
) -> dict[str, Any]:
    """Export either a full restorable ZIP backup (preset='all') or a scoped multi-JSON ZIP."""
    from .domain import ALGORITHM_VERSION
    from .progress_backup import MAX_BYTES, _empty_teaching_tables, export_backup

    check = cancel_check or (lambda: None)
    check()
    now_utc = _utc(now)
    start_utc, end_utc, scope_tag, scope_label = _resolve_export_window(options, now=now_utc, tz=tz)

    if options.preset == "all":
        payload = export_backup(store)
        return {
            "data": payload,
            "restorable": True,
            "scope_tag": "all",
            "scope_label": scope_label,
            "bytes": len(payload),
        }

    if db.in_transaction:
        raise RuntimeError("Cannot export scoped records inside another transaction")

    include_progress = True if options.preset == "progress_only" else bool(options.include_progress)
    defaults = _empty_teaching_tables()
    defaults["learning_meta"] = [{"key": "schema_version", "value": "1"}]

    with db:
        db.execute("BEGIN")
        check()
        total_counts: dict[str, int] = {}
        exported_rows: dict[str, list[dict[str, Any]]] = {}
        columns_by_table: dict[str, list[str]] = {}

        for name in record_transport.names():
            cols = _table_schema_columns(db, name)
            columns_by_table[name] = cols
            if _table_exists(db, name):
                total_counts[name] = int(db.execute("SELECT COUNT(*) FROM " + name).fetchone()[0])
            else:
                total_counts[name] = len(defaults.get(name, []))
            exported_rows[name] = []

        def fetch_all(name: str) -> list[dict[str, Any]]:
            if not _table_exists(db, name):
                return list(defaults.get(name, []))
            return [dict(row) for row in db.execute("SELECT * FROM " + name + " ORDER BY rowid")]

        # 1. Always-small metadata tables.
        for meta_table in ("learner_record_meta", "learning_meta", "evidence_meta", "tutor_memory_meta"):
            exported_rows[meta_table] = fetch_all(meta_table)

        # 2. Progress state tables (included when include_progress=True).
        active_session_ids: set[str] = set()
        if include_progress:
            for tbl in ("study_card", "learning_content", "learning_unit", "learning_evidence_pattern", "session_checkpoint"):
                if _table_exists(db, tbl):
                    exported_rows[tbl] = fetch_all(tbl)
            active_session_ids = {row["session_id"] for row in exported_rows["session_checkpoint"]}

        # 3. Time-scoped historical tables.
        keep_session_ids: set[str] = set(active_session_ids)
        keep_session_q_keys: set[tuple[str, int]] = set()
        keep_learning_qids: set[str] = set()

        if _table_exists(db, "learning_question") and include_progress:
            for row in db.execute("SELECT * FROM learning_question WHERE status='pending' ORDER BY rowid"):
                keep_learning_qids.add(row["question_id"])

        if options.preset != "progress_only":
            # Kana review events + answers + word spelling attempts + practice attempts.
            review_event_ids: set[str] = set()
            for row in db.execute("SELECT * FROM review_event ORDER BY rowid"):
                if _in_window(row["occurred_at_utc"], start_utc, end_utc):
                    d = dict(row)
                    exported_rows["review_event"].append(d)
                    review_event_ids.add(d["event_id"])
                    keep_session_ids.add(d["session_id"])
            if review_event_ids:
                for row in db.execute("SELECT * FROM session_answer ORDER BY rowid"):
                    if row["event_id"] in review_event_ids:
                        d = dict(row)
                        exported_rows["session_answer"].append(d)
                        keep_session_ids.add(d["session_id"])
                        keep_session_q_keys.add((d["session_id"], int(d["question_index"])))
            for row in (db.execute("SELECT * FROM word_spelling_attempt ORDER BY rowid")
                        if _table_exists(db, "word_spelling_attempt") else ()):
                if _in_window(row["occurred_at_utc"], start_utc, end_utc):
                    d = dict(row)
                    exported_rows["word_spelling_attempt"].append(d)
                    keep_session_ids.add(d["session_id"])
                    keep_session_q_keys.add((d["session_id"], int(d["question_index"])))
            for row in (db.execute("SELECT * FROM practice_attempt ORDER BY rowid")
                        if _table_exists(db, "practice_attempt") else ()):
                if _in_window(row["occurred_at_utc"], start_utc, end_utc):
                    exported_rows["practice_attempt"].append(dict(row))

            # Course events + matching questions.
            if _table_exists(db, "learning_event"):
                for row in db.execute("SELECT * FROM learning_event ORDER BY rowid"):
                    if _in_window(row["occurred_at_utc"], start_utc, end_utc):
                        d = dict(row)
                        exported_rows["learning_event"].append(d)
                        keep_learning_qids.add(d["question_id"])

            # Evidence + auxiliary adjustments.
            if _table_exists(db, "learning_evidence"):
                for row in db.execute("SELECT * FROM learning_evidence ORDER BY rowid"):
                    if _in_window(row["occurred_at_utc"], start_utc, end_utc):
                        exported_rows["learning_evidence"].append(dict(row))
            if _table_exists(db, "learning_aux_adjustment"):
                for row in db.execute("SELECT * FROM learning_aux_adjustment ORDER BY rowid"):
                    if _in_window(row["occurred_at_utc"], start_utc, end_utc):
                        exported_rows["learning_aux_adjustment"].append(dict(row))

            # Tutor memory tables.
            for tbl in ("tutor_user_message", "tutor_memory_claim", "tutor_memory_application"):
                if _table_exists(db, tbl):
                    for row in db.execute("SELECT * FROM " + tbl + " ORDER BY rowid"):
                        if _in_window(row["created_at_utc"], start_utc, end_utc):
                            exported_rows[tbl].append(dict(row))

        # 4. app_setting: keep live settings when include_progress=True; bulky historical setting keys
        #    only when their timestamp falls in [start_utc, end_utc).
        for row in db.execute("SELECT key, value_json FROM app_setting ORDER BY rowid"):
            key, raw = row["key"], row["value_json"]
            is_bulky_hist = key.startswith(_BULKY_HISTORY_SETTING_PREFIXES)
            if not is_bulky_hist:
                if include_progress:
                    exported_rows["app_setting"].append({"key": key, "value_json": raw})
                continue
            if options.preset == "progress_only":
                continue
            ts = _setting_timestamp(key, json.loads(raw))
            if ts is not None and start_utc is not None and end_utc is not None and start_utc <= ts < end_utc:
                exported_rows["app_setting"].append({"key": key, "value_json": raw})
                if key.startswith("practice_archive_v1:course:"):
                    before = json.loads(raw).get("before")
                    if isinstance(before, dict) and before.get("question_id"):
                        keep_learning_qids.add(str(before["question_id"]))

        # 5. Populate referenced study_session, session_question, and learning_question rows.
        if keep_session_ids:
            for chunk in _chunks(sorted(keep_session_ids)):
                marks = ",".join("?" * len(chunk))
                for row in db.execute(f"SELECT * FROM study_session WHERE session_id IN ({marks}) ORDER BY rowid", chunk):
                    exported_rows["study_session"].append(dict(row))
            for row in db.execute("SELECT * FROM session_question ORDER BY rowid"):
                sid = row["session_id"]
                if sid in active_session_ids or (sid, int(row["question_index"])) in keep_session_q_keys:
                    exported_rows["session_question"].append(dict(row))

        if keep_learning_qids and _table_exists(db, "learning_question"):
            for chunk in _chunks(sorted(keep_learning_qids)):
                marks = ",".join("?" * len(chunk))
                for row in db.execute(
                    f"SELECT * FROM learning_question WHERE question_id IN ({marks}) ORDER BY rowid", chunk
                ):
                    exported_rows["learning_question"].append(dict(row))

        zone = _zone(tz)
        scope_meta = {
            "preset": options.preset,
            "label": scope_label,
            "include_progress": include_progress,
            "start_utc": start_utc.isoformat() if start_utc is not None and options.preset != "progress_only" else None,
            "end_utc": end_utc.isoformat() if end_utc is not None and options.preset != "progress_only" else None,
            "start_local": start_utc.astimezone(zone).isoformat() if start_utc is not None and options.preset != "progress_only" else None,
            "end_local": end_utc.astimezone(zone).isoformat() if end_utc is not None and options.preset != "progress_only" else None,
            "timezone": str(zone),
            "timezone_fallback": isinstance(tz, str) and zone is timezone.utc,
        }
        summary = {
            "format": record_transport.SCOPED_EXPORT_FORMAT,
            "restorable": False,
            "exported_at_utc": now_utc.isoformat(),
            "scope": scope_meta,
            "table_counts": {
                name: {"exported": len(exported_rows[name]), "total_in_db": total_counts[name]}
                for name in record_transport.names()
            },
        }
        summary_bytes = (json.dumps(summary, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
        specs = (
            (name, columns_by_table[name], exported_rows[name])
            for name in record_transport.names()
        )
        payload = record_transport.encode_zip_tables(
            specs,
            format_name=record_transport.SCOPED_EXPORT_FORMAT,
            version=record_transport.VERSION,
            algorithm_version=ALGORITHM_VERSION,
            created_at_utc=now_utc.isoformat(),
            outer_limit=MAX_BYTES,
            extra_files={"summary.json": summary_bytes},
            manifest_extra={"restorable": False, "scope": scope_meta},
            cancel_check=check,
        )
    return {
        "data": payload,
        "restorable": False,
        "scope_tag": scope_tag,
        "scope_label": scope_label,
        "summary": summary,
        "bytes": len(payload),
    }

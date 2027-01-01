"""Unit tests for content_library display builders and application service (Design 13 S7.6b)."""
from __future__ import annotations

from types import SimpleNamespace

from kanamemory.content_library import display
from kanamemory.content_library.service import ContentLibraryAppService


def test_libraries_page_model_builds_bundled_and_imported_rows():
    rows = [
        {
            "library_id": "kanamemory.core",
            "title": "核心库",
            "version": "1.0",
            "check": "已通过",
            "source_kind": "bundled",
            "bundled_version": "20261128",
            "families": {"word": 10, "grammar": 2},
            "route_count": 1,
            "routes_ignored": 0,
            "routes_ignored_reasons": (),
            "learned": 3,
            "orphaned": 0,
            "status_text": "",
            "is_core": True,
            "removable": False,
            "enabled": True,
        },
        {
            "library_id": "author.extra",
            "title": "拓展库",
            "version": "2.0",
            "check": "已通过",
            "source_kind": "file",
            "source_name": "extra.kmlib",
            "installed_at_utc": "2026-11-28T10:00:00+00:00",
            "source_sha256": "abcdef1234567890",
            "signature_status": "unsigned",
            "key_fingerprint": "",
            "families": {"word": 5},
            "route_count": 0,
            "routes_ignored": 1,
            "routes_ignored_reasons": (("r1", "bad"),),
            "learned": 0,
            "orphaned": 0,
            "status_text": "未启用",
            "is_core": False,
            "removable": True,
            "enabled": False,
        },
    ]
    model = display.build_libraries_page_model(
        rows,
        working=False,
        status_phase=None,
        status_file_name=None,
        wait_note="请稍候",
        pending=True,
        restart_note=None,
        can_restart=True,
        mismatch=True,
        replaced={"bundled_version": "2.0", "replaced_version": "1.0"},
    )
    assert model.has_imported is True
    assert model.restart_notice is not None and model.restart_notice.can_restart is True
    assert model.mismatch_note and model.replaced_note
    assert len(model.rows) == 2
    assert model.rows[0].core_note == "核心库始终启用，不可移除"
    assert model.rows[0].show_switch is False
    assert model.rows[1].show_switch is True and model.rows[1].show_remove is True
    assert any("警告：未签名" in line.text for line in model.rows[1].origin_lines)


def test_precheck_page_model_refusal_vs_installable():
    manifest = {
        "title": "样例库",
        "library_id": "author.sample",
        "library_version": "1.0",
        "provides": {"items": [{"id": "w1", "family": "word"}]},
    }
    check = SimpleNamespace(
        replaces_version=None,
        replaces_core=False,
        bundled_error="",
        same_version_error="",
        merge_errors=(),
        new_item_count=1,
        same_fingerprint_ids=(),
        conflicting_ids=("w1",),
        missing_required_references=(),
        missing_optional_references=(),
        retired_learned_ids=(),
        missing_libraries=(),
        warnings=(),
        route_count=0,
        route_entry_counts=(),
        route_external_required=(),
        route_external_optional=(),
        route_external_undeclared=(),
        route_errors=(),
        blocking_reasons=lambda: (),
    )
    sig_ok = SimpleNamespace(
        refused=False,
        status="unsigned",
        status_text=lambda: "未签名",
        lines=lambda: ("签名：未签名",),
        trust=None,
    )
    model = display.build_precheck_page_model(
        manifest,
        check,
        source_name="sample.kmlib",
        source_sha256="0123456789abcdef",
        signature=sig_ok,
        differences={"overrides": ("w1",), "checked_at": "2026-11-28T00:00:00+00:00"},
        can_trust=False,
    )
    assert model.refusal is None
    assert model.override_button_label is not None and "1 项" in model.override_button_label

    refused_model = display.build_precheck_page_model(
        manifest,
        check,
        source_name="sample.kmlib",
        source_sha256="0123456789abcdef",
        signature=sig_ok,
        differences={"revision_errors": ("w1",)},
        can_trust=False,
    )
    assert refused_model.refusal is not None and refused_model.refusal.heading == "不能安装"


def test_app_service_load_overview():
    stub = SimpleNamespace(
        libraries=lambda: [{"library_id": "core"}],
        pending_restart=lambda: True,
        root_mismatch=lambda: False,
        bundled_notice=lambda: None,
    )
    svc = ContentLibraryAppService(stub)
    overview = svc.load_overview()
    assert overview["pending"] is True and overview["rows"] == [{"library_id": "core"}]

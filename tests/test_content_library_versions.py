"""Multi-version content library retention, selection, App-update rules, sorting, and batch deletion."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory import content_library_rules as rules
from kanamemory import content_pack
from kanamemory.content_availability import Catalogue, build_view
from kanamemory.content_library_service import ContentLibraryService
from kanamemory.domain import StudyStore
from kanamemory.learning_store import LearningStore, validate_backup_rows
from kanamemory.material_review import item_fingerprint
from support.app_fixtures import setup_app, question_app  # noqa: F401
from support.content_library_support import CORE_ITEMS, build_core_resources, extension_namespaces, pack_bytes
from support.content_library_support import no_ambient_bundled_stamp  # noqa: F401
from support.fake_ui import descendants, text_of
from support.learning_fixtures import learning_app, click  # noqa: F401


def _utc(year, month, day, hour=0, minute=0, second=0):
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)


def _stamp_resources(resources, monkeypatch, version, scheme="date"):
    monkeypatch.setattr(content_pack, "_resources", lambda: resources)
    monkeypatch.setattr(content_pack, "bundled_teaching", lambda: (resources, resources / "teaching_content.sqlite3"))
    sha = content_pack.validate_pack(resources / "teaching_content.sqlite3")["content_sha256"]
    stamp = rules.make_bundled_stamp(version, scheme, sha)
    (resources / rules.BUNDLED_STAMP_FILE).write_text(json.dumps(stamp), encoding="utf-8")
    return stamp


def _core_pack(resources, tmp_path, version, *, tag="a"):
    from package_library_pack import package

    output = tmp_path / f"core-{version}-{tag}.kmlib"
    package(resources, output, library_version=version)
    return output.read_bytes()


def _ext_pack(library_id, version, *, revision=1, meaning="动词敬体"):
    namespaces = extension_namespaces()
    namespaces["lesson"]["_ITEMS"]["grammar:ext:masu"]["revision"] = revision
    namespaces["lesson"]["_ITEMS"]["grammar:ext:masu"]["meaning"] = meaning
    return pack_bytes(library_id, namespaces, version=version)


@pytest.fixture
def world(tmp_path, monkeypatch):
    resources = build_core_resources(tmp_path / "resources")
    root = tmp_path / "libraries"
    monkeypatch.setenv("KANAMEMORY_TEACHING_PACK", str(resources / "teaching_content.sqlite3"))
    monkeypatch.setenv("KANAMEMORY_LIBRARY_ROOT", str(root))
    content_pack.clear_cache()
    store = StudyStore(tmp_path / "learner", time_zone="UTC")
    LearningStore(store)
    learned = set()
    state = {"catalogue": lambda: set(CORE_ITEMS), "learned": lambda: learned}

    def availability():
        return build_view(
            Catalogue(ids=frozenset(state["catalogue"]())),
            store.get_setting(rules.REGISTRY_SETTING, None),
            [{"content_id": cid} for cid in sorted(learned)],
        )

    service = ContentLibraryService(
        store,
        catalogue_ids=state["catalogue"],
        catalogue_fingerprints=lambda: {cid: item_fingerprint(i) for cid, i in CORE_ITEMS.items()},
        learned_ids=state["learned"],
        word_exists=lambda _word_id: False,
        availability=availability,
    )
    yield {"store": store, "service": service, "root": root, "resources": resources, "learned": learned}
    store.close()
    content_pack.clear_cache()


@pytest.fixture
def version_app(learning_app, tmp_path, monkeypatch):
    app = learning_app
    resources = build_core_resources(tmp_path / "resources")
    root = tmp_path / "libraries"
    monkeypatch.setenv("KANAMEMORY_TEACHING_PACK", str(resources / "teaching_content.sqlite3"))
    monkeypatch.setenv("KANAMEMORY_LIBRARY_ROOT", str(root))
    content_pack.clear_cache()
    app.go_back = Mock()
    service = app.content_library_service()
    service._catalogue_ids = lambda: set(CORE_ITEMS)
    service._catalogue_fingerprints = lambda: {cid: item_fingerprint(i) for cid, i in CORE_ITEMS.items()}
    yield app, resources, root
    content_pack.clear_cache()


def _buttons(app):
    return [view for view in descendants(app.body) if view.on_press]


def _button_map(app):
    return {view.text: view for view in _buttons(app)}


def _labels(app):
    return [view.text for view in descendants(app.body) if getattr(view, "text", None) and not view.on_press]


# ------------------------------------------------------------------ 1. Multi-version retention & most-recent default


def test_extension_retains_all_imported_versions_and_defaults_to_most_recently_imported(world):
    service, root = world["service"], world["root"]
    v1 = service.install(service.inspect_bytes(_ext_pack("author.ext", "20260101", revision=1, meaning="v1"), "v1.kmlib"),
                         now=_utc(2026, 11, 1, 10, 0))
    v3 = service.install(service.inspect_bytes(_ext_pack("author.ext", "20260301", revision=2, meaning="v3"), "v3.kmlib"),
                         now=_utc(2026, 11, 2, 10, 0))
    v2 = service.install(service.inspect_bytes(_ext_pack("author.ext", "20260201", revision=3, meaning="v2"), "v2.kmlib"),
                         now=_utc(2026, 11, 3, 10, 0))

    entry = rules.registry_entry(service.registry(), "author.ext")
    assert entry["library_version"] == "20260201"
    assert entry["path"] == v2["path"]  # most recently imported is selected even when version number is smaller
    retained = rules.library_versions(entry)
    assert [r["library_version"] for r in retained] == ["20260101", "20260301", "20260201"]
    for record in retained:
        assert (root / record["path"] / "manifest.json").is_file()

    # Switching to v1 retains all three versions and marks pending_restart.
    res = service.select_version("author.ext", v1["path"])
    assert res["changed"] and res["needs_restart"]
    entry = rules.registry_entry(service.registry(), "author.ext")
    assert entry["path"] == v1["path"] and len(rules.library_versions(entry)) == 3
    # Switching to v3 works too.
    service.select_version("author.ext", v3["path"])
    assert rules.registry_entry(service.registry(), "author.ext")["path"] == v3["path"]


def test_exact_same_version_import_requires_extra_confirmation_and_keeps_distinct_copies(world):
    service, root = world["service"], world["root"]
    first = service.install(service.inspect_bytes(_ext_pack("author.ext", "20260102"), "first.kmlib"),
                            now=_utc(2026, 11, 1, 8, 0))
    insp = service.inspect_bytes(_ext_pack("author.ext", "20260102"), "dup.kmlib")
    assert insp.precheck.needs_duplicate_confirmation and insp.precheck.duplicate_exact_content
    with pytest.raises(ValueError, match="需要额外确认"):
        service.install(insp)
    # After explicit confirmation, a second copy is retained in its own folder and selected as newest import.
    insp2 = service.inspect_bytes(_ext_pack("author.ext", "20260102"), "dup.kmlib")
    second = service.install(insp2, confirm_duplicate=True, now=_utc(2026, 11, 5, 9, 30))
    assert second["path"] != first["path"]
    assert (root / first["path"]).is_dir() and (root / second["path"]).is_dir()
    entry = rules.registry_entry(service.registry(), "author.ext")
    assert entry["path"] == second["path"] and len(rules.library_versions(entry)) == 2


# ------------------------------------------------------------------ 2. Core App-update vs ordinary restart & extensions


def test_core_app_update_selects_highest_version_retains_imports_and_never_touches_extensions(world, tmp_path, monkeypatch):
    service, root, resources = world["service"], world["root"], world["resources"]
    monkeypatch.delenv("KANAMEMORY_TEACHING_PACK")
    _stamp_resources(resources, monkeypatch, "20261120")
    monkeypatch.setattr("kanamemory.build_info.VERSION", "0.36.36")
    service.startup_sync()

    # Install two versions of an extension library AND two versions of core (one older, one newer than 20261121).
    ext_v1 = service.install(service.inspect_bytes(_ext_pack("author.ext", "20260101", revision=1, meaning="e1"), "e1.kmlib"),
                             now=_utc(2026, 11, 1, 1, 0))
    ext_v2 = service.install(service.inspect_bytes(_ext_pack("author.ext", "20260201", revision=2, meaning="e2"), "e2.kmlib"),
                             now=_utc(2026, 11, 2, 1, 0))
    core_high = service.install(service.inspect_bytes(_core_pack(resources, tmp_path, "20261124"), "c-high.kmlib"),
                                now=_utc(2026, 11, 3, 1, 0))
    core_old = service.install(service.inspect_bytes(_core_pack(resources, tmp_path, "20261118"), "c-old.kmlib"),
                               now=_utc(2026, 11, 4, 1, 0))
    # Default selection on import is most recently imported (20261118).
    assert rules.registry_entry(service.registry(), rules.CORE_LIBRARY_ID)["path"] == core_old["path"]

    # Ordinary restart on the SAME App version + same bundled content MUST respect manual/recent selection (20261118).
    content_pack.clear_cache()
    service.startup_sync()
    core = rules.registry_entry(service.registry(), rules.CORE_LIBRARY_ID)
    assert core["source"]["kind"] == "file" and core["library_version"] == "20261118"
    assert service.bundled_notice() is None

    # App update #1: 0.36.37 ships bundled core 20261121. Highest among {20261121, 20261124, 20261118} is imported 20261124!
    _stamp_resources(resources, monkeypatch, "20261121")
    monkeypatch.setattr("kanamemory.build_info.VERSION", "0.36.37")
    content_pack.clear_cache()
    service.startup_sync()
    core = rules.registry_entry(service.registry(), rules.CORE_LIBRARY_ID)
    assert core["source"]["kind"] == "file" and core["library_version"] == "20261124" and core["path"] == core_high["path"]
    assert {r["path"] for r in rules.library_versions(core)} == {core_high["path"], core_old["path"]}
    assert (root / core_old["path"]).is_dir() and (root / core_high["path"]).is_dir()
    notice = service.bundled_notice()
    assert notice is not None and notice["selected_version"] == "20261124" and notice["selected_kind"] == "file"
    # Extension library and ALL its versions are untouched!
    ext = rules.registry_entry(service.registry(), "author.ext")
    assert ext is not None and ext["path"] == ext_v2["path"]
    assert {r["path"] for r in rules.library_versions(ext)} == {ext_v1["path"], ext_v2["path"]}

    # App update #2: 0.36.38 ships bundled core 20261130. Highest among {20261130, 20261124, 20261118} is bundled 20261130!
    _stamp_resources(resources, monkeypatch, "20261130")
    monkeypatch.setattr("kanamemory.build_info.VERSION", "0.36.38")
    content_pack.clear_cache()
    service.startup_sync()
    core = rules.registry_entry(service.registry(), rules.CORE_LIBRARY_ID)
    assert core["source"]["kind"] == "bundled" and core["library_version"] == "20261130"
    assert {r["path"] for r in rules.library_versions(core)} == {core_high["path"], core_old["path"]}
    assert (root / core_old["path"]).is_dir() and (root / core_high["path"]).is_dir()
    # Extension library still untouched!
    ext = rules.registry_entry(service.registry(), "author.ext")
    assert ext is not None and len(rules.library_versions(ext)) == 2

    # User manually switches back to older core 20261118 on 0.36.38 -> ordinary restart keeps 20261118!
    service.select_version(rules.CORE_LIBRARY_ID, core_old["path"])
    content_pack.clear_cache()
    service.startup_sync()
    core = rules.registry_entry(service.registry(), rules.CORE_LIBRARY_ID)
    assert core["source"]["kind"] == "file" and core["library_version"] == "20261118"


# ------------------------------------------------------------------ 3. Sorting & grouping rules


def test_sort_and_group_rules_cover_import_time_version_and_version_grouped():
    records = [
        {"version_key": "__bundled__", "is_bundled": True, "library_version": "20261120", "version_scheme": "date",
         "installed_at_utc": None, "path": ""},
        {"version_key": "a", "is_bundled": False, "library_version": "20261119", "version_scheme": "date",
         "installed_at_utc": "2026-11-01T10:00:00+00:00", "path": "kanamemory.core/20261119.aaa"},
        {"version_key": "b", "is_bundled": False, "library_version": "20261125", "version_scheme": "date",
         "installed_at_utc": "2026-11-02T10:00:00+00:00", "path": "kanamemory.core/20261125.bbb"},
        {"version_key": "c", "is_bundled": False, "library_version": "20261119", "version_scheme": "date",
         "installed_at_utc": "2026-11-05T10:00:00+00:00", "path": "kanamemory.core/20261119.ccc"},
        {"version_key": "d", "is_bundled": False, "library_version": "20261119.2", "version_scheme": "date",
         "installed_at_utc": "2026-11-03T10:00:00+00:00", "path": "kanamemory.core/20261119.2.ddd"},
    ]

    # Mode 1: import_time (bundled pinned first; imported ordered by installed_at_utc)
    by_time_desc = rules.sort_library_versions(records, mode="import_time", descending=True)
    assert [r["version_key"] for r in by_time_desc] == ["__bundled__", "c", "d", "b", "a"]
    by_time_asc = rules.sort_library_versions(records, mode="import_time", descending=False)
    assert [r["version_key"] for r in by_time_asc] == ["__bundled__", "a", "b", "d", "c"]

    # Mode 2: version (highest version first, ties broken by import time)
    by_ver_desc = rules.sort_library_versions(records, mode="version", descending=True)
    assert [r["version_key"] for r in by_ver_desc] == ["b", "__bundled__", "d", "c", "a"]
    by_ver_asc = rules.sort_library_versions(records, mode="version", descending=False)
    assert [r["version_key"] for r in by_ver_asc] == ["a", "c", "d", "__bundled__", "b"]

    # Mode 3: version_grouped (grouped by version number, ordered by import time inside each group)
    grouped_desc = rules.group_library_versions(records, descending=True)
    assert [(ver, [m["version_key"] for m in members]) for ver, members in grouped_desc] == [
        ("20261125", ["b"]),
        ("20261120", ["__bundled__"]),
        ("20261119.2", ["d"]),
        ("20261119", ["c", "a"]),
    ]
    grouped_asc = rules.group_library_versions(records, descending=False)
    assert [(ver, [m["version_key"] for m in members]) for ver, members in grouped_asc] == [
        ("20261119", ["a", "c"]),
        ("20261119.2", ["d"]),
        ("20261120", ["__bundled__"]),
        ("20261125", ["b"]),
    ]

    # Semver natural ordering (release > prerelease, 1.10.0 > 1.2.0)
    assert rules.compare_library_versions("1.10.0", "semver", "1.2.0", "semver") == 1
    assert rules.compare_library_versions("1.2.0", "semver", "1.2.0-rc.1", "semver") == 1


# ------------------------------------------------------------------ 4. Deletion, batch delete & bundled protection


def test_bundled_core_cannot_be_deleted_and_batch_delete_frees_inactive_immediately(world, tmp_path):
    service, root, resources = world["service"], world["root"], world["resources"]
    c1 = service.install(service.inspect_bytes(_core_pack(resources, tmp_path, "20261118"), "c1.kmlib"),
                         now=_utc(2026, 11, 1, 1, 0))
    c2 = service.install(service.inspect_bytes(_core_pack(resources, tmp_path, "20261119"), "c2.kmlib"),
                         now=_utc(2026, 11, 2, 1, 0))
    c3 = service.install(service.inspect_bytes(_core_pack(resources, tmp_path, "20261120"), "c3.kmlib"),
                         now=_utc(2026, 11, 3, 1, 0))

    # Built-in bundled core can never be deleted.
    with pytest.raises(ValueError, match="内置核心库不能删除"):
        service.delete_versions(rules.CORE_LIBRARY_ID, [rules.BUNDLED_VERSION_KEY])
    with pytest.raises(ValueError, match="内置核心库不能删除"):
        service.deletion_notice(rules.CORE_LIBRARY_ID, [c1["path"], rules.BUNDLED_VERSION_KEY])

    # Batch-delete inactive c1 and c2: freed from disk immediately without touching active c3!
    res = service.delete_versions(rules.CORE_LIBRARY_ID, [c1["path"], c2["path"]])
    assert not res["active_changed"] and not (root / c1["path"]).exists() and not (root / c2["path"]).exists()
    assert (root / c3["path"]).is_dir()
    core = rules.registry_entry(service.registry(), rules.CORE_LIBRARY_ID)
    assert core["path"] == c3["path"] and [r["path"] for r in rules.library_versions(core)] == [c3["path"]]

    # Deleting the last imported core version falls back to built-in bundled core.
    res = service.delete_versions(rules.CORE_LIBRARY_ID, [c3["path"]])
    assert res["active_changed"] and res["new_active_kind"] == "bundled" and not res["library_removed"]
    core = rules.registry_entry(service.registry(), rules.CORE_LIBRARY_ID)
    assert core["source"]["kind"] == "bundled" and rules.library_versions(core) == []


def test_deleting_active_extension_version_falls_back_to_most_recent_remaining_or_removes_library(world):
    service, root, learned = world["service"], world["root"], world["learned"]
    learned.add("grammar:ext:masu")
    v1 = service.install(service.inspect_bytes(_ext_pack("author.ext", "20260101", revision=1, meaning="v1"), "v1.kmlib"),
                         now=_utc(2026, 11, 1, 1, 0))
    v2 = service.install(service.inspect_bytes(_ext_pack("author.ext", "20260201", revision=2, meaning="v2"), "v2.kmlib"),
                         now=_utc(2026, 11, 2, 1, 0))
    v3 = service.install(service.inspect_bytes(_ext_pack("author.ext", "20260301", revision=3, meaning="v3"), "v3.kmlib"),
                         now=_utc(2026, 11, 3, 1, 0))
    assert rules.registry_entry(service.registry(), "author.ext")["path"] == v3["path"]

    # Deleting active v3 falls back to v2 (the most recently imported remaining version).
    res = service.delete_versions("author.ext", [v3["path"]])
    assert res["active_changed"] and res["new_active_version"] == "20260201" and not res["library_removed"]
    assert rules.registry_entry(service.registry(), "author.ext")["path"] == v2["path"]
    assert not (root / v3["path"]).exists()

    # Batch-deleting all remaining versions removes the extension library while preserving progress.
    res = service.delete_versions("author.ext", [v1["path"], v2["path"]])
    assert res["library_removed"] and rules.registry_entry(service.registry(), "author.ext") is None
    assert not (root / "author.ext").exists()
    assert "grammar:ext:masu" in learned


# ------------------------------------------------------------------ 5. UI: quick bundled button, sorting, batch delete


def test_ui_quick_bundled_button_and_version_sorting_and_batch_management(version_app, tmp_path, monkeypatch):
    app, resources, root = version_app
    _stamp_resources(resources, monkeypatch, "20261120")
    service = app.content_library_service()
    service.startup_sync()

    # Import 3 core versions including a duplicate of 20261119 to verify grouping.
    c1_bytes = _core_pack(resources, tmp_path, "20261119", tag="c1")
    c1 = service.install(service.inspect_bytes(c1_bytes, "c1.kmlib"),
                         now=_utc(2026, 11, 1, 9, 0))
    c2 = service.install(service.inspect_bytes(_core_pack(resources, tmp_path, "20261125", tag="c2"), "c2.kmlib"),
                         now=_utc(2026, 11, 2, 9, 0))
    c3 = service.install(service.inspect_bytes(c1_bytes, "c3.kmlib"),
                         confirm_duplicate=True, now=_utc(2026, 11, 3, 9, 0))
    assert c3["path"] != c1["path"]

    # Libraries page shows dedicated "快速选择内建核心库" button & "版本管理" button on core card.
    app.show_content_libraries()
    assert app.page == "content_libraries"
    btns = _button_map(app)
    assert "版本管理" in btns and "快速选择内建核心库" in btns and btns["快速选择内建核心库"].enabled

    # Clicking the quick bundled button switches core to built-in while retaining all 3 imported versions!
    click(app, "快速选择内建核心库")
    core = rules.registry_entry(service.registry(), rules.CORE_LIBRARY_ID)
    assert core["source"]["kind"] == "bundled" and len(rules.library_versions(core)) == 3
    btns = _button_map(app)
    assert "当前已使用内建核心库" in btns and not btns["当前已使用内建核心库"].enabled

    # Open version management page for core library.
    click(app, "版本管理")
    assert app.page == "content_library_versions"
    text = text_of(app.body)
    assert "已导入 3 个版本（另含不可删除的内建核心库）" in text and "内建核心库不可删除" in text

    # Switch sort modes: import_time -> version -> version_grouped + direction toggle.
    click(app, "按版本号")
    labels_ver = [t for t in _labels(app) if t.startswith(("版本 ", "内建核心库 · 版本 "))]
    assert labels_ver[0].startswith("版本 20261125")
    assert labels_ver[1].startswith("内建核心库 · 版本 20261120")

    click(app, "按版本号分组")
    text_grouped = text_of(app.body)
    assert "版本 20261119（共 2 份）" in text_grouped and "版本 20261125（共 1 份）" in text_grouped
    # Toggle direction (asc -> desc)
    click(app, "新版本与新导入优先 ↓")
    assert "旧版本与早导入优先 ↑" in _button_map(app)

    # Select c2 via version page, then use the version page's dedicated "快速选择内建核心库" button.
    service.select_version(rules.CORE_LIBRARY_ID, c2["path"])
    app.show_content_library_versions(rules.CORE_LIBRARY_ID)
    assert "快速选择内建核心库" in _button_map(app) and _button_map(app)["快速选择内建核心库"].enabled
    click(app, "快速选择内建核心库")
    assert rules.registry_entry(service.registry(), rules.CORE_LIBRARY_ID)["source"]["kind"] == "bundled"

    # Enter batch management, select all deletable (only the 3 imported versions; bundled core excluded!), and delete.
    app.show_content_library_versions(rules.CORE_LIBRARY_ID)
    click(app, "批量管理")
    assert "全选可删" in _button_map(app) and "仅选非当前" in _button_map(app) and "清空选择" in _button_map(app)
    click(app, "全选可删")
    assert "删除所选（3 个版本）" in _button_map(app)
    click(app, "清空选择")
    assert "删除所选（0 个版本）" in _button_map(app) and not _button_map(app)["删除所选（0 个版本）"].enabled
    click(app, "仅选非当前")
    assert "删除所选（3 个版本）" in _button_map(app)

    app.main_window.dialog = AsyncMock(return_value=True)
    click(app, "删除所选（3 个版本）")
    app.main_window.dialog.assert_awaited_once()
    core = rules.registry_entry(service.registry(), rules.CORE_LIBRARY_ID)
    assert core["source"]["kind"] == "bundled" and rules.library_versions(core) == []
    assert not (root / c1["path"]).exists() and not (root / c2["path"]).exists() and not (root / c3["path"]).exists()


def test_ui_duplicate_import_confirm_dialog_cancel_and_accept(version_app):
    app, _resources, _root = version_app
    data = _ext_pack("author.ext", "20260102")
    app.platform.import_library_pack = AsyncMock(return_value=data)
    app.show_content_libraries()
    asyncio.run(app.add_content_library())
    click(app, "安装")
    assert len(rules.library_versions(rules.registry_entry(app.content_library_service().registry(), "author.ext"))) == 1

    # Import exact same file again: shows duplicate warning + "确认重复导入" button.
    asyncio.run(app.add_content_library())
    assert app.page == "content_library_precheck"
    assert "重复版本提醒" in text_of(app.body) and "确认重复导入" in _button_map(app)

    # Declining extra confirmation dialog keeps the user on precheck and installs nothing.
    app.main_window.dialog = AsyncMock(return_value=False)
    click(app, "确认重复导入")
    app.main_window.dialog.assert_awaited_once()
    assert app.page == "content_library_precheck"
    assert len(rules.library_versions(rules.registry_entry(app.content_library_service().registry(), "author.ext"))) == 1

    # Accepting extra confirmation installs the second retained copy.
    app.main_window.dialog = AsyncMock(return_value=True)
    click(app, "确认重复导入")
    assert app.page == "content_libraries"
    assert len(rules.library_versions(rules.registry_entry(app.content_library_service().registry(), "author.ext"))) == 2


# ------------------------------------------------------------------ 6. Legacy 0.36.36 registry & backup compatibility


def test_legacy_registry_without_versions_or_marker_validates_and_backs_up_cleanly(world):
    service, store = world["service"], world["store"]
    sha = "a" * 64
    legacy = {
        "version": 1,
        "libraries": [
            rules.core_entry(),
            {
                "library_id": "author.legacy",
                "library_version": "20260101",
                "profile": "extension",
                "content_sha256": sha,
                "enabled": True,
                "installed_at_utc": "2026-11-01T00:00:00+00:00",
                "source": {"kind": "file", "name": "legacy.kmlib", "sha256": sha, "signature_status": "unsigned"},
                "path": "author.legacy/20260101.aaaaaaaa",
                "state": "ready",
                "summary": {"title": "旧版导入库"},
            },
        ],
        "priority": [rules.CORE_LIBRARY_ID, "author.legacy"],
        "trusted_keys": [],
    }
    validated = rules.validate_registry(legacy)
    store.set_setting(rules.REGISTRY_SETTING, validated)
    versions_info = service.versions_of("author.legacy")
    assert len(versions_info["versions"]) == 1 and versions_info["versions"][0]["library_version"] == "20260101"
    # Backup validation accepts both legacy and multi-version registries seamlessly.
    validate_backup_rows(store._db)
    upgraded = rules.with_installed_version(
        validated,
        {
            "library_version": "20260201",
            "version_scheme": "date",
            "content_sha256": "b" * 64,
            "installed_at_utc": "2026-11-10T00:00:00+00:00",
            "source": {"kind": "file", "name": "new.kmlib", "sha256": "b" * 64, "signature_status": "unsigned"},
            "path": "author.legacy/20260201.bbbbbbbb",
            "summary": {"title": "旧版导入库"},
        },
        profile="extension",
        library_id="author.legacy",
    )[0]
    store.set_setting(rules.REGISTRY_SETTING, upgraded)
    validate_backup_rows(store._db)

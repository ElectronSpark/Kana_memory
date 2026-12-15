"""Contracts for test selection, early failures and disposable regression inputs."""
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace

import pytest

from tools import check_python as checks


def test_selection_keeps_node_ids_and_never_expands_to_all_tests(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_demo.py").touch()
    (tmp_path / "test_outside.py").touch()
    node = "tests/test_demo.py::test_row[one]"
    assert checks.selected_tests([node, node], tmp_path) == [node]
    assert checks.selected_tests([node, "tests/test_demo.py"], tmp_path) == ["tests/test_demo.py"]
    for target in ("tests", "tests/test_demo.py::", "tests/test_missing.py", "-x", "test_outside.py"):
        with pytest.raises(ValueError):
            checks.selected_tests([target], tmp_path)


def test_default_checks_still_include_distribution_and_build(tmp_path):
    steps = checks.commands_for("gate", checks.SMOKE_TESTS, tmp_path, tmp_path)
    assert [s[0] for s in steps] == ["ruff", "tools.check_architecture", "tools.build_environment", "pytest"]
    assert {"tests/test_public_distribution.py", "tests/test_build_environment.py"} <= set(steps[-1])
    full, = checks.commands_for("full", ["tests"], tmp_path, tmp_path)
    assert full[:2] == ("pytest", "tests") and "-m" not in full and "-k" not in full


def _database(path, table, key, value):
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE metadata(key, value)")
        db.execute("INSERT INTO metadata VALUES (?, ?)", (key, value))
        db.execute(f"CREATE TABLE {table}(id)")
        db.execute(f"INSERT INTO {table} VALUES (1)")
        db.commit()


def test_full_preflight_rejects_missing_or_demo_data(tmp_path):
    with pytest.raises(ValueError, match="content.sqlite3"):
        checks.check_resources(tmp_path)
    assert not list(tmp_path.iterdir())
    marker = tmp_path / "public-content-manifest.json"
    marker.touch()
    with pytest.raises(ValueError, match="Demo resources"):
        checks.check_resources(tmp_path)
    marker.unlink()
    _database(tmp_path / "content.sqlite3", "kana", "content_version", "version")
    teaching = tmp_path / "teaching_content.sqlite3"
    _database(teaching, "namespace", "content_sha256", "abc")
    with closing(sqlite3.connect(teaching)) as db:
        db.execute("INSERT INTO metadata VALUES ('profile', 'demo')")
        db.commit()
        with pytest.raises(ValueError, match="demo"):
            checks.check_resources(tmp_path)
        db.execute("UPDATE metadata SET value='personal' WHERE key='profile'")
        db.commit()
    assert checks.check_resources(tmp_path) == {"content_version": "version", "content_sha256": "abc"}


def test_staging_never_replaces_bundled_data_or_silently_omits_a_test(tmp_path):
    root, source, project = (tmp_path / name for name in ("root", "full", "project"))
    source.mkdir()
    (root / checks.RESOURCES).mkdir(parents=True)
    (root / checks.RESOURCES / "data").write_bytes(b"demo")
    (source / "data").write_bytes(b"full")
    (root / "tools").mkdir()
    (root / "tests").mkdir()
    (root / "tests/test_new.py").touch()
    for name in ("clean-source-manifest.json", ".gitignore", "README.txt"):
        (root / name).touch()
    manifest = root / "tools/public_source_files.txt"
    manifest.write_text("", "utf8")
    with pytest.raises(ValueError, match="test_new"):
        checks.stage_project(root, source, project)
    manifest.write_text("tests/test_new.py\n", "utf8")
    checks.stage_project(root, source, project)
    assert (project / "tests/test_new.py").is_file()
    assert (project / checks.RESOURCES / "data").read_bytes() == b"full"
    assert (root / checks.RESOURCES / "data").read_bytes() == b"demo"
    manifest.write_text("tests/test_new.py\n../unreviewed.py\n", "utf8")
    with pytest.raises(ValueError, match="Invalid public project file"):
        checks.stage_project(root, source, tmp_path / "invalid")
    assert not (tmp_path / "invalid" / checks.RESOURCES / "data").exists()


def test_selected_mode_propagates_failures_and_owns_only_its_scratch(tmp_path, monkeypatch):
    scratch = tmp_path / "work"
    scratch.mkdir()
    (scratch / "keep.txt").touch()
    calls = []

    def invoke(command, *, cwd, env, check):
        calls.append(command)
        assert "PYTEST_ADDOPTS" not in env
        return SimpleNamespace(returncode=5)

    monkeypatch.setenv("PYTEST_ADDOPTS", "-m slow")
    monkeypatch.setattr(checks, "subprocess", SimpleNamespace(run=invoke))
    monkeypatch.setattr(checks, "ROOT", tmp_path)
    monkeypatch.setattr(checks, "INPUTS", ())
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_one.py").touch()
    args = ["--tests", "tests/test_one.py", "--temp-root", str(scratch)]
    assert checks.main(args) == 5
    assert len(calls) == 1 and "tests/test_one.py" in calls[0]
    assert list(scratch.iterdir()) == [scratch / "keep.txt"]
    evidence, = (tmp_path / ".test_runs").glob("*/run.json")
    report = json.loads(evidence.read_text("utf8"))
    assert report["status"] == "failed" and report["mode"] == "selected"
    assert report["commands"][0]["exit_code"] == 5


def test_full_preflight_failure_never_starts_pytest(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "ROOT", tmp_path)
    monkeypatch.setattr(checks, "INPUTS", ())
    monkeypatch.setattr(checks, "run_commands", lambda *args: pytest.fail("unexpected pytest launch"))
    monkeypatch.delenv("KANAMEMORY_TEACHING_PACK", raising=False)
    monkeypatch.delenv("KANAMEMORY_LIBRARY_ROOT", raising=False)
    assert checks.main(["--full"]) == 2
    evidence, = (tmp_path / ".test_runs").glob("*/run.json")
    report = json.loads(evidence.read_text("utf8"))
    assert report["status"] == "failed" and report["commands"] == []
    assert "content.sqlite3" in report["error"]

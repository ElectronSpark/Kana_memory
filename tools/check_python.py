"""Run the default engineering gate, selected tests, or a full regression."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__:
    from .run_evidence import RunEvidence
else:
    from run_evidence import RunEvidence

ROOT = Path(__file__).resolve().parents[1]
RESOURCES = Path("app/src/kanamemory/resources")
INPUTS = ("pytest.ini", "app/pyproject.toml", "config/build_environment.json",
          "environment/windows-py313.lock.txt", "environment/android-runtime.lock.txt",
          "tools/architecture_policy.json", "tools/public_source_files.txt",
          "tools/check_python.py", "tools/run_evidence.py", "tools/build_environment.py")
SMOKE_TESTS = (
    "tests/test_architecture.py",
    "tests/test_app_clock.py",
    "tests/test_release_checks.py",
    "tests/test_keyboard_insets_ui.py::test_answer_focus_waits_for_mount_and_does_not_overwrite_or_steal",
    "tests/test_keyboard_insets_ui.py::test_phone_dock_and_atomic_option_order",
    "tests/test_course_answer_pages.py::test_android_feedback_keeps_the_advance_action_separate_and_restores_it_after_recall",
    "tests/test_course_answer_pages.py::test_android_ratings_do_not_move_when_changing_supplementary_material",
    "tests/test_study_path_selection.py",
    "tests/test_public_distribution.py",
    "tests/test_build_environment.py",
    "tests/test_check_python.py",
    "tests/test_run_evidence.py",
    "tests/test_run_bounded_validation.py",
    "tests/test_draft_debounce.py::test_requeue_keeps_a_failed_timer_write_for_the_next_forced_flush",
    "tests/test_draft_debounce.py::test_requeue_never_replaces_a_newer_pending_draft",
    "tests/test_question_bank_inventory.py::test_legacy_no_table_falls_back_but_retired_template_stays_retired",
    "tests/test_question_alignment.py",
    "tests/test_web_m1_loop.py::test_card_manager_reads_kana_before_and_after_store_reopen",
    "tests/test_web_m1_loop.py::test_practice_setup_start_answer_rate_and_anti_spoiler",
    "tests/test_learning_removal.py::test_mixed_path_failure_preserves_all_progress",
    "tests/test_learning_removal.py::test_mixed_path_refuses_removing_needed_prerequisite",
    "tests/test_browse_bank.py::test_first_unassisted_success_and_next_day_are_per_ability_and_local",
)


def selected_tests(targets, root):
    """Only accept explicit, existing test files and their pytest node IDs."""
    selected = []
    for target in targets:
        filename, sep, node = target.partition("::")
        path = (root / filename).resolve()
        if (not path.is_relative_to(root / "tests") or not path.is_file()
                or not path.match("test_*.py") or (sep and not node)):
            raise ValueError(f"Expected tests/test_*.py or a node in that file: {target}")
        selected.append(path.relative_to(root).as_posix() + sep + node)
    # A whole-file selection already includes any individual nodes from it.
    unique = dict.fromkeys(selected)
    return [target for target in unique if "::" not in target or target.partition("::")[0] not in unique]


def check_resources(directory):
    """Read only metadata and one row per required table. Never create a missing file."""
    if (directory / "public-content-manifest.json").is_file():
        raise ValueError("Demo resources detected. Use --content-root with the assembled full ContentRoot.")
    found = {}
    for filename, table, key in (("content.sqlite3", "kana", "content_version"),
                                 ("teaching_content.sqlite3", "namespace", "content_sha256")):
        path = directory / filename
        if not path.is_file():
            raise ValueError(f"Missing {filename}. Assemble the public ContentRoot before --full.")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            value = db.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
            if not value or not value[0] or not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                raise ValueError(f"Missing {key} or empty {table} in {filename}")
            found[key] = value[0]
            if filename == "teaching_content.sqlite3":
                profile = db.execute("SELECT value FROM metadata WHERE key='profile'").fetchone()
                if profile != ("personal",):
                    raise ValueError("Expected a full teaching database, not the demo. Use --content-root.")
    return found


def stage_project(root, content, destination):
    """Copy only reviewed project files and the requested runtime data into a fresh directory."""
    names = {line.strip() for line in (root / "tools/public_source_files.txt").read_text("utf8").splitlines()
             if line.strip() and not line.strip().startswith("#")}
    for directory in ("app/src", "tests", "tools"):
        for path in (root / directory).rglob("*.py"):
            if path.relative_to(root).as_posix() not in names:
                raise ValueError(f"Unlisted Python file: {path.relative_to(root)}")
    destination.mkdir()
    def copy_source(name):
        relative = Path(name)
        path = root / relative
        if (relative.anchor or ".." in relative.parts
                or not path.resolve().is_relative_to(root) or not path.is_file()):
            raise ValueError(f"Invalid public project file: {name}")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)

    # Independent files only. Keep the full input scan, fail on worker errors
    # and finish all writes before overlaying or validating the content.
    sources = sorted(names | {"clean-source-manifest.json", ".gitignore", "README.txt"})
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(copy_source, sources))

    def reject_links(folder, entries):
        for entry in entries:
            child = Path(folder) / entry
            if child.is_symlink() or child.is_junction():
                raise ValueError(f"Unexpected link in ContentRoot: {entry}")
        return ()

    shutil.copytree(content, destination / RESOURCES, ignore=reject_links)


def prepare_project(content_root, scratch, record):
    if os.environ.get("KANAMEMORY_TEACHING_PACK") or os.environ.get("KANAMEMORY_LIBRARY_ROOT"):
        raise ValueError("Unset teaching pack and library root overrides before checking full content")
    content = content_root.resolve() if content_root else ROOT / RESOURCES
    record.value["resources"] = check_resources(content)
    check_scratch(scratch)
    if not content_root:
        return ROOT
    if scratch.is_relative_to(content):
        raise ValueError("The scratch directory must be outside ContentRoot")
    project = scratch / "project"
    stage_project(ROOT, content, project)
    if check_resources(project / RESOURCES) != record.value["resources"]:
        raise ValueError("Content changed while preparing the test copy")
    return project


def check_scratch(parent):
    """Exercise the journal at a nested pytest-style path before a long run."""
    with tempfile.TemporaryDirectory(dir=parent, prefix="test_backup_restore_preflight_") as path:
        probe = Path(path) / "learner" / "restore" / "nested" / "probe.sqlite3"
        probe.parent.mkdir(parents=True)
        with closing(sqlite3.connect(probe)) as db:
            db.execute("CREATE TABLE probe(value)")
            db.execute("INSERT INTO probe VALUES(1)")
            db.commit()
        with closing(sqlite3.connect(probe)) as db:
            if db.execute("SELECT value FROM probe").fetchone() != (1,):
                raise ValueError("SQLite scratch readback failed")


def commands_for(mode, selected, run, scratch):
    checks = []
    if mode == "gate":
        checks.extend([
            ("ruff", "check", "app/src/kanamemory", "tools", "tests"),
            ("tools.check_architecture",),
            ("tools.build_environment",),
        ])
    checks.append(("pytest", *selected, "-q", "--tb=short", "--durations=10",
                   f"--basetemp={scratch / 't'}", f"--junitxml={run / 'results.xml'}"))
    return checks


def run_commands(commands, project, scratch, record):
    for command in commands:
        print(f"Running: python -m {' '.join(command)}", flush=True)
        index = record.begin_command(['python', '-X', 'utf8', '-m', *command])
        env = os.environ.copy()
        if command[0] == "pytest":
            # Avoid silently narrowing the requested suite via inherited options.
            env.pop("PYTEST_ADDOPTS", None)
            env["TMP"] = env["TEMP"] = str(scratch)
        result = subprocess.run([sys.executable, "-X", "utf8", "-m", *command],
                                cwd=project, env=env, check=False)
        record.end_command(index, result.returncode)
        if result.returncode:
            return result.returncode
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--tests", nargs="+", metavar="FILE[::NODE]",
                        help="Run these tests only, relative to the repository root")
    choice.add_argument("--full", action="store_true", help="Run all pytest tests with assembled resources")
    parser.add_argument("--content-root", type=Path, help="Test an isolated copy with this full ContentRoot")
    parser.add_argument("--temp-root", type=Path, help="Existing short parent for a new private pytest directory")
    args = parser.parse_args(argv)
    mode = "full" if args.full else "selected" if args.tests else "gate"
    if args.content_root and mode == "gate":
        parser.error("--content-root needs --full or --tests")
    selected = ("tests",) if args.full else SMOKE_TESTS
    if args.tests:
        try:
            selected = selected_tests(args.tests, ROOT)
        except ValueError as exc:
            parser.error(str(exc))
    if args.temp_root and not args.temp_root.is_dir():
        parser.error("--temp-root must be an existing directory")
    runs = ROOT / ".test_runs"
    runs.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="q-", dir=runs))
    inputs = INPUTS + tuple(dict.fromkeys(t.partition("::")[0] for t in selected)) if args.tests else INPUTS
    record = RunEvidence(ROOT, run, inputs=inputs)
    record.value["mode"] = mode
    print(f"Test mode: {mode}. Evidence: {run}", flush=True)
    outcome = 'interrupted'
    try:
        with tempfile.TemporaryDirectory(prefix="km-", dir=args.temp_root or run) as temporary:
            scratch = Path(temporary).resolve()
            project = ROOT
            if args.full or args.content_root:
                project = prepare_project(args.content_root, scratch, record)
            commands = commands_for(mode, selected, run, scratch)
            code = run_commands(commands, project, scratch, record)
        outcome = "failed" if code else "passed"
        return code
    except (OSError, sqlite3.Error, ValueError) as exc:
        outcome = "failed"
        record.value["error"] = str(exc)
        print(f"Check failed: {exc}", file=sys.stderr)
        if isinstance(exc, (OSError, sqlite3.Error)):
            print("For path length errors, specify a short --temp-root.", file=sys.stderr)
        return 2
    finally:
        record.finish(outcome, evidence=("results.xml",))


if __name__ == "__main__":
    raise SystemExit(main())

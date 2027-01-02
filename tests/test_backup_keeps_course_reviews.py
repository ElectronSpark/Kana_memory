"""Restoring a backup brings back every course review, and refuses a backup of another version."""
from datetime import datetime, timedelta
from io import BytesIO
import json
import zipfile

import pytest

from kanamemory import progress_backup, record_transport
from kanamemory.domain import StudyStore
from kanamemory.learning_store import LearningStore, TABLES as COURSE_TABLES
from record_test_support import decode_current, encode_current
from support.synthetic_course import ABILITY, NOW, add, course, review  # noqa: F401


def rows(store):
    """Every saved course record by table, as the learner's database holds it."""
    return {name: [tuple(row) for row in store._db.execute("SELECT * FROM " + name + " ORDER BY rowid")]
            for name in COURSE_TABLES}


@pytest.fixture
def studied(course):
    """Three lessons, seven settled reviews: right and wrong, several for the same lesson."""
    add(course, "A", "B", "C")
    for cid, answers in (("A", (True, False, True)), ("B", (False, True, True)), ("C", (True,))):
        at = NOW
        for attempt, right in enumerate(answers, 1):
            event = review(course, cid, attempt, right, at)
            assert event["scheduled"]
            at = datetime.fromisoformat(event["due_at_utc"]) + timedelta(days=1)
    assert len(course.history()) == 7
    return course


def test_every_course_review_survives_the_restore(studied, tmp_path):
    data = studied.store.export_backup()
    expected = rows(studied.store)
    assert len(expected["learning_event"]) == len(expected["learning_question"]) == 7
    with StudyStore(tmp_path / "other", "UTC") as target:
        LearningStore(target)
        summary = target.import_backup(data)
        assert summary["learning_reviews"] == 7
        restored = rows(target)
        for name in expected:
            assert restored[name] == expected[name], name
        learning = LearningStore(target)
        assert learning.history() == studied.history()
        for cid, count in (("A", 3), ("B", 3), ("C", 1)):
            unit = learning.get_unit(cid, ABILITY)
            assert unit == studied.get_unit(cid, ABILITY) and unit["review_count"] == count
            assert len(learning.history(cid)) == count


def test_restoring_over_newer_reviews_returns_exactly_the_backed_up_ones(studied):
    store = studied.store
    data, expected = store.export_backup(), studied.history()
    due = datetime.fromisoformat(studied.get_unit("C", ABILITY)["due_at_utc"]) + timedelta(days=1)
    review(studied, "C", 2, True, due)
    newer = studied.history()
    assert len(newer) == 8
    store.import_backup(data)
    assert LearningStore(store).history() == expected
    store.import_backup(store.previous_backup())
    assert LearningStore(store).history() == newer


def rewrite_manifest(data, **changes):
    """The same archive, with other values in the root manifest."""
    output = BytesIO()
    with zipfile.ZipFile(BytesIO(data)) as source, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            raw = source.read(info)
            if info.filename == "manifest.json":
                raw = json.dumps({**json.loads(raw), **changes}, ensure_ascii=False).encode("utf-8")
            target.writestr(info.filename, raw)
    return output.getvalue()


def assert_refused(tmp_path, data, message=None):
    with StudyStore(tmp_path / "other", "UTC") as target:
        LearningStore(target)
        target.set_setting("mine", "keep")
        before = tuple(target._db.iterdump())
        for action in (target.inspect_backup, target.import_backup):
            with pytest.raises(ValueError, match=message):
                action(data)
        assert tuple(target._db.iterdump()) == before
        assert target.previous_backup() is None


def test_rewriting_the_manifest_alone_keeps_a_valid_backup(studied, tmp_path):
    data = rewrite_manifest(studied.store.export_backup())
    with StudyStore(tmp_path / "other", "UTC") as target:
        assert target.import_backup(data)["learning_reviews"] == 7


@pytest.mark.parametrize("version", [record_transport.VERSION + 1, 0, True, "1"])
def test_a_zip_backup_of_another_format_version_is_refused(studied, tmp_path, version):
    assert_refused(tmp_path, rewrite_manifest(studied.store.export_backup(), version=version), "清单头无效")


@pytest.mark.parametrize("version", [record_transport.VERSION + 1, True])
def test_a_stream_backup_of_another_format_version_is_refused(studied, tmp_path, version):
    document = decode_current(studied.store.export_backup())
    document["version"] = version
    assert_refused(tmp_path, encode_current(document), "分块头无效")


@pytest.mark.parametrize("algorithm", ["another-algorithm", "", None])
def test_a_backup_of_another_review_algorithm_is_refused(studied, tmp_path, algorithm):
    data = rewrite_manifest(studied.store.export_backup(), algorithm_version=algorithm)
    assert_refused(tmp_path, data, "复习算法版本不兼容")


@pytest.mark.parametrize("changes", [{"version": record_transport.VERSION + 1}, {"version": True},
                                     {"format": "another-format"}])
def test_the_restore_step_checks_the_version_itself(studied, changes):
    """The reader above already refuses these; the step that replaces records must not rely on it."""
    store = studied.store
    payload = record_transport.decode(store.export_backup(), store, outer_limit=progress_backup.MAX_BYTES)
    try:
        with pytest.raises(ValueError, match="格式或版本不兼容"):
            progress_backup._validated_payload(store, {**payload, **changes})
    finally:
        payload["tables"].close()


def test_a_course_schedule_of_another_algorithm_is_refused(studied, tmp_path):
    document = decode_current(studied.store.export_backup())
    document["tables"]["learning_unit"][1]["scheduler_version"] = "another-algorithm"
    assert_refused(tmp_path, encode_current(document))

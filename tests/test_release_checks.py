"""Small synthetic release fixtures; no Android, real signing keys or personal data."""
import hashlib
import json
from zipfile import ZipFile

import pytest

from tools import release_checks as checks


def test_build_rejects_padded_apk_and_flags_growth(tmp_path):
    path = tmp_path / "demo.apk"
    with ZipFile(path, "w") as z:
        z.writestr("app", b"source")
    assert checks.apk_layout(path, previous_bytes=10)["growth_review"]
    original = path.read_bytes()
    path.write_bytes(bytes(3 * checks.MIB) + original)
    with pytest.raises(ValueError, match="padding"):
        checks.apk_layout(path)


def test_release_logs_are_immutable_across_runs(tmp_path):
    path = checks.new_run(tmp_path, "1.0", "20261215.1", "first")
    (path / "gate.log").write_bytes(b"original")
    with pytest.raises(FileExistsError):
        checks.new_run(tmp_path, "1.0", "20261215.1", "first")
    assert checks.new_run(tmp_path, "1.1", "20261215.1", "first") != path
    assert (path / "gate.log").read_bytes() == b"original"
    for bad in ("../some", ".", "..", "a/b", " "):
        with pytest.raises(ValueError):
            checks.new_run(tmp_path, bad, "1", "test")


def test_summary_keeps_skips_and_failing_parameters_distinct(tmp_path):
    path = tmp_path / "report.xml"
    path.write_text('<testsuites><testsuite><testcase/><testcase classname="m" name="test[a]">'
                    '<failure>private trace</failure></testcase><testcase><skipped/></testcase>'
                    '</testsuite></testsuites>', encoding="utf8")
    assert checks.test_summary(path) == {"total": 3, "counts": {"passed": 1, "failure": 1, "skipped": 1},
                                         "problems": [{"case": "m::test[a]", "outcome": "failure"}]}


def test_pair_rejects_stale_index_even_if_the_bytes_match_the_apk(tmp_path):
    core = tmp_path / "demo.kmlib"
    stamp = {"library_id": "demo", "library_version": "1", "teaching_content_sha256": "ab"}
    audit = {"identity": {"version": "1.0", "build_number": 12}, "passed": True,
             "complete_application_inventory_checked": True, "bundled_library_stamp": stamp, "resource_sha256": {}}
    resources = audit["resource_sha256"]
    files = {}
    with ZipFile(core, "w") as z:
        for member in ("teaching/teaching_content.sqlite3", "lexicon/content.sqlite3"):
            digest = hashlib.sha256(member.encode()).hexdigest()
            files[member] = {"sha256": digest}
            resources["kanamemory/resources/" + member.split("/")[1]] = digest
            z.writestr(member, member)
        z.writestr("manifest.json", json.dumps({**stamp, "files": files}))
    raw = b'[1,"1.0","ab",{"lesson":1}]'
    (tmp_path / "question_inventory.idx").write_bytes(hashlib.sha256(raw).hexdigest().encode() + b"\n" + raw)
    for build in (12, 13):
        with ZipFile(tmp_path / "route_readiness.idx", "w") as z:
            z.writestr("lesson", b"[]")
            z.comment = f"1/1.0/{build}/5/ab".encode()
        for path in tmp_path.glob("*.idx"):
            resources["kanamemory/resources/" + path.name] = checks.file_hash(path)
        kwargs = dict(version="1.0", build=12, route_algorithm=5)
        if build == 12:
            assert checks.check_pair(audit, core, tmp_path, **kwargs)["route_lessons"] == 1
        else:
            with pytest.raises(ValueError, match="route index"):
                checks.check_pair(audit, core, tmp_path, **kwargs)

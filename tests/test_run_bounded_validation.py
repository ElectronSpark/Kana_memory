"""Resource sampling should not dominate a short local validation."""
import json
import sys

from tools import run_bounded_validation as validation


def test_storage_includes_nested_output_and_separate_files(tmp_path):
    directory = tmp_path / "run"
    (directory / "nest").mkdir(parents=True)
    (directory / "a").write_bytes(b"abc")
    (directory / "nest/b").write_bytes(b"12")
    single = tmp_path / "file"
    single.write_bytes(b"tail")
    assert validation.size([directory, single, tmp_path / "missing"]) == 9
    assert validation.size([]) == 0


def test_short_child_cannot_pass_with_an_oversized_final_file(tmp_path, monkeypatch):
    monkeypatch.setattr(validation, "ROOT", tmp_path)
    output = tmp_path / "done"
    result = validation.monitor(
        [sys.executable, "-c", "from pathlib import Path; Path('done').write_bytes(b'12345')"],
        ledger=tmp_path / "ledger.json", report=tmp_path / "report.json", log=tmp_path / "child.log",
        seconds=20, paths=[output], storage_bytes=4,
    )
    assert result["status"] == "inconclusive" and result["reason"] == "storage_cap"
    assert result["peak_storage_bytes"] == 5
    assert json.loads((tmp_path / "ledger.json").read_text("utf8"))["runs"] == [result]

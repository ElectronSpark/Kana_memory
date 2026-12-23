"""Build-only contract checks. No real library, network or model is needed."""
import pytest

from compile_bridge import compile_index, next_history, rebuild
from kanamemory.bridge_contract import binding, canonical, digest

CARD = dict(content_id="word:test", kind="vocab_reading", variant=1, ability="reading",
            input_mode="text", prompt="雨", task="读音", answer="あめ")
PROFILE = dict(target="word:test", kind="vocab_reading", variant=1, ability="reading",
               background=[], facet="sound", scaffold="retrieval", holdout=False, bind=binding(CARD))
CHOICE = dict(target="grammar:test", ability="understanding", id="sample", facet="weather",
              background=["word:test"], holdout=False, lines=["雨です。"], focus=0,
              intent="meaning", mode="choice", options=["下雨", "下雪"], solutions=[[0]], why="雨。")
ABILITIES = {"word:test": ["reading"], "grammar:test": ["understanding"]}


def write_bank(folder, profile=PROFILE, listening=(CHOICE,)):
    folder.mkdir()
    manifest = dict(format="kanamemory.bridge", major=1)
    for name, rows in (("profiles", [profile]), ("listening", listening)):
        data = b"".join(canonical(row) + b"\n" for row in rows)
        (folder / (name + ".jsonl")).write_bytes(data)
        manifest[name] = digest(data)
    (folder / "manifest.json").write_bytes(canonical(manifest) + b"\n")


def test_absent_bank_is_optional_but_partial_bank_cannot_replace_current(tmp_path):
    folder = tmp_path / "bridge"
    current = tmp_path / "teaching_content.sqlite3"
    current.write_bytes(b"prior")
    ledger = tmp_path / "history.json"
    ledger.write_bytes(canonical(dict(version=1, active={}, retired=[])) + b"\n")
    assert rebuild(folder, tmp_path, tmp_path, ledger=ledger) is None
    write_bank(folder)
    assert len(compile_index(folder, ABILITIES, lambda *_: CARD)["items"]) == 2
    part = folder / "listening.jsonl"
    for damaged in (b"", None):
        if damaged is None:
            part.unlink()
        else:
            part.write_bytes(damaged)
        with pytest.raises(ValueError):
            rebuild(folder, tmp_path, tmp_path, ledger=ledger)
        assert current.read_bytes() == b"prior"


@pytest.mark.parametrize("change", [
    {"profile": dict(PROFILE, bind="0" * 64)},
    {"listening": (CHOICE, CHOICE)},
    {"listening": (dict(CHOICE, background=["absent"]),)},
    {"listening": (dict(CHOICE, intent="unknown"),)},
    {"listening": (dict(CHOICE, solutions=[[2]]),)},
    {"listening": (dict(CHOICE, holdout=True),)},
])
def test_invalid_increments_are_not_partially_accepted(tmp_path, change):
    folder = tmp_path / "bridge"
    write_bank(folder, **change)
    with pytest.raises(ValueError):
        compile_index(folder, ABILITIES, lambda *_: CARD)


def test_demonstration_keeps_exact_profile_and_can_be_taught_as_background(tmp_path):
    folder = tmp_path / "bridge"
    write_bank(folder)
    active = {**ABILITIES, "word:test": []}
    past = {"word:test": ["reading"]}
    index = compile_index(folder, active, lambda *_: CARD, archived=past)
    assert index["items"]["word:test"]["profiles"] == [PROFILE]
    assert active["word:test"] == []
    with pytest.raises(ValueError, match="stale binding"):
        compile_index(folder, active, lambda *_: dict(CARD, answer="くも"), archived=past)
    for unknown in ({}, {"word:test": ["use"]}):
        with pytest.raises(ValueError, match="unknown target"):
            compile_index(folder, active, lambda *_: CARD, archived=unknown)
    with pytest.raises(ValueError, match="unknown target"):
        compile_index(folder, {"grammar:test": ["understanding"]}, lambda *_: CARD, archived=past)


def test_historical_profile_cannot_enable_listening_or_a_holdout(tmp_path):
    folder = tmp_path / "bridge"
    write_bank(folder)
    with pytest.raises(ValueError, match="unknown target"):
        compile_index(folder, {**ABILITIES, "grammar:test": []}, lambda *_: CARD, archived=ABILITIES)
    held = tmp_path / "held"
    write_bank(held, profile=dict(PROFILE, holdout=True))
    with pytest.raises(ValueError, match="unknown target"):
        compile_index(held, {**ABILITIES, "word:test": []}, lambda *_: CARD, archived=ABILITIES)


def test_retired_or_reassigned_key_cannot_return(tmp_path):
    folder = tmp_path / "bridge"
    write_bank(folder)
    ledger = tmp_path / "ids"
    for active, retired in (({}, ["sample"]), ({"sample": ["another", "reading", "sound", "meaning"]}, [])):
        ledger.write_bytes(canonical(dict(version=1, active=active, retired=retired)) + b"\n")
        with pytest.raises(ValueError, match="reused id"):
            next_history(folder, ledger)

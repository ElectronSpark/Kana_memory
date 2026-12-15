"""Reviewed kana replays and interruption between parts."""
import asyncio

import pytest

from kanamemory import content_pack, reviewed_audio as audio


def example():
    return {"target": "切手を買って。", "reading": "きってをかって", "parts": ["きってを", "かって"],
            "pause_ms": [160]}


@pytest.mark.parametrize("changes", [
    {"pause_ms": []}, {"pause_ms": [True]}, {"pause_ms": [50000]},
    {"parts": ["きってを", "かて"]}, {"parts": ["き", "ってをかって"]},
    {"reading": "きょう", "parts": ["き", "ょう"]}, {"target": "きてをかって"},
    {"target": "切手\n"}, {"target": "きてをかって。"}, {"unexpected": "x"},
])
def test_reject_unusable_or_inconsistent_chunks(changes):
    row = example()
    ns = {"schema_version": 1, "items": {"word:id": {"vocab_usage": {"1" * 64: row}}}}
    audio.validate_namespace(ns)
    row.update(changes)
    with pytest.raises(content_pack.ContentPackError):
        content_pack._validate_shard_value(audio.NAMESPACE, content_pack.WHOLE_KEY, ns)


def test_segments_do_not_follow_another_target_with_the_same_surface(monkeypatch):
    from kanamemory import learning_content, learning_questions

    cid, kind = "word:sample", "vocab_usage"
    raw = dict(prompt="切手を（　）。", answer="買って")
    question = dict(raw, content_id=cid, target_id=cid, kind=kind, variant=0)
    items = {cid: {kind: {learning_questions.template_fingerprint(raw): example()}}}
    monkeypatch.setattr(learning_content, "get_learning_item", lambda _: {"id": cid})
    monkeypatch.setattr(learning_questions, "practice_templates", lambda _: {kind: [raw]})
    assert audio.find_row(question, example()["target"], items=items) == example()
    assert audio.find_row(dict(question, target_id="word:different"), example()["target"], items=items) is None


def test_reviewed_segments_follow_the_frozen_template_and_never_a_replacement_slot(monkeypatch):
    from kanamemory import learning_content, learning_questions

    cid, kind = "word:sample", "vocab_usage"
    raw = dict(prompt="切手を（　）。", answer="買って")
    replacement = dict(raw, task="别的题")
    digest = learning_questions.template_fingerprint(raw)
    changed = learning_questions.template_fingerprint(replacement)
    row = example()
    items = {cid: {kind: {digest: row, changed: dict(row, pause_ms=[350])}}}
    question = dict(raw, content_id=cid, kind=kind, variant=0, revision="1")
    pool = [replacement, raw]
    retired = set()
    monkeypatch.setattr(learning_content, "get_learning_item", lambda _: {"id": cid, "revision": "2"})
    monkeypatch.setattr(learning_questions, "practice_templates", lambda _: {kind: pool})
    monkeypatch.setattr(learning_questions, "retired_practice_variants", lambda *_: retired)

    def read(**changes):
        return audio.find_row({**question, **changes}, row["target"], items=items)

    assert read() is None
    assert read(revision="2")["pause_ms"] == [350]
    question["practice_source"] = {"template_sha256": digest}
    assert read() == row
    assert not read(personal_rubric={"method": "other"})
    assert not read(ai_generated=True)
    assert not read(practice_source={})
    retired.add((kind, 1))
    assert read() is None
    pool.pop()
    assert read() is None


def test_word_recall_requires_an_active_identical_utterance_and_unique_segmentation(monkeypatch):
    from kanamemory import learning_content, learning_questions

    cid, kind = "word:groups", "vocab_usage"
    row = example()
    item = dict(id=cid, revision="1", title="切手を買って", family="word", reading=row["reading"])
    raw = dict(prompt="切手を（　）。", answer="買って")
    other = dict(prompt="（　）", answer="切手を買って")
    fingerprint = learning_questions.template_fingerprint
    by_id = {fingerprint(raw): row}
    items = {cid: {kind: by_id}}
    retired = set()
    monkeypatch.setattr(learning_content, "get_learning_item", lambda _: item)
    monkeypatch.setattr(learning_questions, "practice_templates", lambda _: {kind: [raw, other]})
    monkeypatch.setattr(learning_questions, "retired_practice_variants", lambda *_: retired)

    def read(lesson=item, voice=item["reading"]):
        return audio.word_groups(lesson, voice, items=items)

    assert read() == (("きってを", "かって"), (160,))
    for changes in (dict(title="切手"), dict(revision="2"), dict(personal_reading={"pending": True}),
                    dict(personal_revision=2), dict(family="grammar")):
        assert not read(dict(item, **changes))
    assert not read(voice="きってをかいます")
    retired.add((kind, 0))
    assert not read()
    by_id[fingerprint(other)] = dict(row, pause_ms=[260])
    assert read()[1] == (260,)
    retired.clear()
    assert not read()
    by_id.clear()
    by_id["1" * 64] = row
    assert not read()
    by_id[fingerprint(raw)] = dict(row, pause_ms=[False])
    assert not read()


@pytest.mark.parametrize("stop", [None, "during_audio", "during_pause", "before"])
def test_waits_for_completion_and_checks_ownership_after_each_step(stop):
    active = stop != "before"
    events = []

    async def play(text):
        nonlocal active
        events.append(text)
        if stop == "during_audio":
            active = False

    async def sleep(seconds):
        nonlocal active
        events.append(seconds)
        if stop == "during_pause":
            active = False

    row = example()
    asyncio.run(audio.play_parts(row["parts"], row["pause_ms"], play=play, sleep=sleep, active=lambda: active))
    sequence = ["きってを", 0.16, "かって"]
    assert events == sequence[:{None: 3, "during_audio": 1, "during_pause": 2, "before": 0}[stop]]


@pytest.mark.parametrize("reading,parts,split", [
    ("コーヒーをのむ", ["コーヒーを", "のむ"], ["コ", "ーヒーをのむ"]),
    ("きってをみる", ["きってを", "みる"], ["き", "ってをみる"]),
    ("きょうはあめ", ["きょうは", "あめ"], ["き", "ょうはあめ"]),
])
def test_vowel_geminate_and_contracted_units_play_intact(reading, parts, split):
    row = {"target": reading, "reading": reading, "parts": parts, "pause_ms": [200]}
    assert audio.validate_row(row) == row
    with pytest.raises(ValueError):
        audio.validate_row({**row, "parts": split})
    events = []

    async def play(text):
        events.append(text)

    async def pause(seconds):
        events.append(seconds)

    asyncio.run(audio.play_parts(parts, row["pause_ms"], play=play, sleep=pause, active=lambda: True))
    assert events == [parts[0], 0.2, parts[1]]


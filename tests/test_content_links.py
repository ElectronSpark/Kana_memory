"""Integrity of bindings, including when the side table is reused unchanged."""

import pytest

from kanamemory import content_links, content_pack as pack
from kanamemory.learning_questions import template_fingerprint

CID, KIND = "word:a", "vocab_usage"
RAW = dict(prompt="昨日は（　）。", answer="食べた", input_mode="text", accepted_answers=["たべた"],
           practice={"background_ids": ["word:b"]})
SPAN = {"fields": {"prompt": [[0, 2, "きのう", -1]]}}


def check(raw=RAW, *, record=SPAN, deps=None, policy=None, complete=True, retired=False):
    sha = template_fingerprint(raw)
    item = {"item_fingerprint": "f" * 64, "templates": {KIND: [raw]}}
    def bind(row):
        return {KIND: {sha: row}} if row is not None else {}
    review = []
    stopped = {"f" * 64: {KIND: [sha]}} if retired else {}
    content_links.check_lesson(CID, [("varied_practice", item)], stopped, bind(record), bind(deps),
                               bind(policy), {CID: {}, "word:b": {}}, complete=complete, review=review)
    return [r["reason"] for r in review]


def test_background_union_and_retired_or_external_scope():
    assert check(deps={"words": ["word:b"], "oov": ["ひも"], "kana": ["か"]}) == []
    bad = {"grammar": ["grammar:missing"]}
    with pytest.raises(pack.ContentPackError, match="grammar:missing"):
        check(deps=bad)
    assert check(deps=bad, retired=True) == []
    assert check(deps=bad, complete=False) == ["external"]
    with pytest.raises(pack.ContentPackError, match="background_ids"):
        check(dict(RAW, practice={"background_ids": ["word:lost"]}))
    with pytest.raises(pack.ContentPackError, match="conflicting words"):
        check(deps={"words": ["grammar:x"]})
    with pytest.raises(pack.ContentPackError, match="target"):
        check(dict(RAW, target_id="word:b"))


def test_spans_masking_and_optional_credit():
    assert check(record=None) == ["missing_reading"]
    assert check(record={"fields": {"prompt": [[0, 1, "き", -1], [1, 2, "のう", -1]]}}) == []
    assert check(dict(RAW, practice={"target_spans": [{"start": 0, "end": 2, "quote": "昨日"}]}),
                 record=None) == []
    assert check(dict(RAW, prompt="昨日。"), record=None) == []
    assert check(dict(RAW, prompt="きのう。"), record=None) == []
    for rec in ({"fields": {"old_prompt": SPAN["fields"]["prompt"]}},
                {"fields": {"prompt": [[2, 3, "は", -1]]}}):
        with pytest.raises(pack.ContentPackError, match="question_readings"):
            check(record=rec)
    assert check(policy={"accepted_unscored": ["食べました"]}) == []
    with pytest.raises(pack.ContentPackError, match="accepted_unscored"):
        check(policy={"accepted_unscored": [" たべた "]})

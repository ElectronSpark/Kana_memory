"""Pre-answer meaning clues share one guard across reviewed and automatic hints."""
from copy import deepcopy

import pytest

from kanamemory import learning_content, learning_dependencies, question_support as support
from kanamemory.course_line.context_support import build_context_support_data


@pytest.fixture
def price(monkeypatch):
    lessons = {
        "word:label": dict(title="値段", reading="ねだん", meaning="价格；价钱"),
        "word:cost": dict(title="高い", reading="たかい", meaning="贵；价格高"),
    }
    monkeypatch.setattr(learning_content, "get_learning_item", lessons.get)
    monkeypatch.setattr(learning_dependencies, "independent_ready_ids", lambda _: set())
    monkeypatch.setattr(support, "shared_requirements", lambda _: lambda: {"word:cost"})
    return dict(kind="vocab_meaning", target_id="word:label", ability="understanding", input_mode="choice",
                prompt="値段が高い。", choices=["天气", "价格；价钱", "时间"], answer="价格；价钱",
                feedback="値段表示价格。", practice={"target_spans": [{"start": 0, "end": 2, "quote": "値段"}]})


@pytest.mark.parametrize("probe", [True, False])
def test_missing_and_reviewed_sense_not_in_answer_text_or_accessible_hint(price, monkeypatch, probe):
    before = deepcopy(price)
    assert not support.unmet_requirement_glosses(price, (), requires=lambda: {"word:cost"})
    monkeypatch.setattr(support, "_background_context", lambda _: dict(
        background_glosses=[dict(surface="高い", meaning="贵，价格高", start=3, end=5)], context_hint="考虑价格高低"))
    data = build_context_support_data(None, None, price, known=set(), probe=probe)
    assert not data.gloss_text and not data.context_hint and not data.gloss_study_ranges
    assert before == price


@pytest.mark.parametrize("choices,answer", [
    (["价格；价钱", "价格上限", "日期"], "价格；价钱"),
    (["东西太贵", "太大", "太低"], "东西太贵"),
    (["天气", "价格；价钱", "新旧"], "天气"),
])
def test_shared_weak_and_distractor_clues_survive(price, choices, answer):
    q = dict(price, choices=choices, answer=answer)
    assert build_context_support_data(None, None, q, known=set()).gloss_text == "高い：贵；价格高"
    for flag in ("requires_audio", "tests_reading", "audio_only"):
        assert not support.unmet_requirement_glosses(dict(q, **{flag: True}), (), requires=lambda: {"word:cost"})
    assert not support.unmet_requirement_glosses(q, {"word:cost"}, requires=lambda: {"word:cost"})

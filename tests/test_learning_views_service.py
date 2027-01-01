"""Unit tests for learning display builders and LearningViewService (Design 13 S7.7a)."""
from __future__ import annotations

from kanamemory.learning import display
from kanamemory.learning.service import LearningViewService
from support.learning_store_fixtures import stores


def test_kana_intro_and_settings_display_builders():
    fam = display.build_kana_familiarity_model(
        script_label="平假名",
        prompt="听写 あ",
        handwriting_audio_text="あ",
    )
    assert fam.study_ranges == ((3, 4),) and fam.audio_text == "あ" and len(fam.options) == 3

    intro = display.build_kana_intro_model(
        {
            "symbol": "あ",
            "script_label": "平假名",
            "romaji": "a",
            "audio_label": "发音",
            "audio_text": "あ",
            "note": "注意笔顺",
            "example": {"form": "あめ", "reading": "あめ", "meaning": "雨"},
        },
        familiarity_level="new",
        diagram={"kind": "stroke"},
    )
    assert intro.title == "初次学习" and intro.diagram == {"kind": "stroke"} and intro.example is not None

    compact = display.build_kana_intro_model(
        {"symbol": "あ", "script_label": "平假名", "romaji": "a", "audio_text": "", "note": "", "example": {"form": "あめ", "reading": "あめ", "meaning": "雨"}},
        familiarity_level="some",
        diagram={"kind": "stroke"},
    )
    assert compact.title == "快速回顾" and compact.diagram is None and compact.example is None

    settings = display.build_learning_settings_model(
        {"组一": {"k1", "k2"}, "组二": {"k3"}},
        {"k1": "题1", "k2": "题2", "k3": "组二"},
        {"k1": "题1", "k2": "题2", "k3": "组二"},
        {"k1"},
        system_japanese=True,
        batch_sizes={"word": 5, "grammar": 3},
        size_ranges={"word": (3, 8), "grammar": (2, 5)},
    )
    assert settings.groups[0].enabled is True and settings.groups[0].member_summary == "题1、题2"
    assert settings.groups[1].enabled is False and settings.groups[1].member_summary is None
    assert settings.word_picker.selected == "5" and settings.grammar_picker.selected == "3"


def test_learning_view_service_preferences_roundtrip(stores):
    store, learning = stores
    svc = LearningViewService(store, learning)
    svc.set_learning_kinds(["vocab_meaning", "grammar_meaning"])
    assert svc.saved_learning_kinds({"vocab_meaning": "词义", "grammar_meaning": "语法"}) == [
        "vocab_meaning",
        "grammar_meaning",
    ]
    svc.set_system_japanese(True)
    assert svc.system_japanese() is True
    svc.set_intro_batch_sizes(6, 2)
    sizes = svc.intro_batch_sizes()
    assert sizes["word"] == 6 and sizes["grammar"] == 2
    svc.set_prompt_preferences(furigana=False, number=True)
    assert svc.prompt_preferences() == {"furigana": False, "number": True}


def test_feedback_related_items_collects_question_dependencies_and_prerequisites(stores, monkeypatch):
    from kanamemory import learning_questions, question_support

    store, learning = stores
    svc = LearningViewService(store, learning)
    items = {
        "grammar:syn:base": {
            "id": "grammar:syn:base",
            "revision": "r1",
            "family": "grammar",
            "title": "基础规则",
            "depends_on": [],
            "instruction": {"summary": "基础", "rule": "基础规则说明"},
        },
        "grammar:syn:mid": {
            "id": "grammar:syn:mid",
            "revision": "r1",
            "family": "grammar",
            "title": "中间规则",
            "depends_on": ["grammar:syn:base"],
            "instruction": {"summary": "中间", "rule": "中间规则说明"},
        },
        "grammar:syn:target": {
            "id": "grammar:syn:target",
            "revision": "r1",
            "family": "grammar",
            "title": "目标规则",
            "depends_on": ["grammar:syn:mid"],
            "instruction": {"summary": "目标", "rule": "目标规则说明"},
        },
        "grammar:syn:topic": {
            "id": "grammar:syn:topic",
            "revision": "r1",
            "family": "grammar",
            "title": "话题助词",
            "depends_on": [],
            "instruction": {"summary": "话题", "rule": "话题助词说明"},
        },
        "word:syn:pronoun": {
            "id": "word:syn:pronoun",
            "revision": "r1",
            "family": "word",
            "title": "彼",
            "reading": "かれ",
            "meaning": "他",
            "depends_on": [],
            "instruction": {"summary": "他", "rule": "代词"},
        },
        "word:syn:unverified": {
            "id": "word:syn:unverified",
            "revision": "r1",
            "family": "word",
            "title": "未核验词",
            "reading": "みけんしょう",
            "meaning": "未核验",
            "depends_on": [],
            "instruction": {"summary": "未核验", "rule": "草稿"},
        },
    }
    monkeypatch.setattr(svc, "teaching_allowed", lambda item: item["id"] != "word:syn:unverified")
    monkeypatch.setattr(
        learning_questions,
        "question_requires",
        lambda _target, _q: frozenset({
            "grammar:syn:topic",
            "word:syn:pronoun",
            "word:syn:unverified",
            "kana:kana-3042:hiragana",
            "grammar:syn:target",
        }),
    )
    monkeypatch.setattr(
        question_support,
        "learning_question_display",
        lambda q: {**q, "background_glosses": [{"target_id": "word:syn:pronoun"}]},
    )

    q = {"id": "q-1", "target_id": "grammar:syn:target", "kind": "grammar_cloze"}
    q_items, prereqs = svc.feedback_related_items(q, items["grammar:syn:target"], get_catalogue_item=items.get)
    assert [entry["id"] for entry in q_items] == ["grammar:syn:topic", "word:syn:pronoun"]
    assert [entry["id"] for entry in prereqs] == ["grammar:syn:mid", "grammar:syn:base"]
    assert display.related_item_caption(items["word:syn:pronoun"]) == "彼（かれ）"
    assert display.related_item_caption(items["grammar:syn:topic"]) == "话题助词"

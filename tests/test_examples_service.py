"""Headless A3 unit tests for kanamemory.examples.display and ExampleAppService (design 13, S7.2).

Calls pure display rules and ExampleAppService directly without Toga or fake UI.
"""
from __future__ import annotations

from kanamemory.domain import StudyStore
from kanamemory.examples.display import (
    authored_example_order,
    build_background_hints,
    build_editor_form,
    build_example_sources_model,
    build_hint_rows,
    build_lexical_provenance_model,
    build_lexical_source_credit,
    build_lexical_sources_model,
    build_sentence_source_items,
    filter_redundant_explanation,
    format_lexical_association_caption,
    resolve_detail_selection,
    select_intro_card_examples,
    title_highlight,
    validate_editor_preview,
)
from kanamemory.examples.model import ExampleRuntimeState
from kanamemory.examples.service import ExampleAppService


def test_hint_rows_dedup_surface_and_background_hints():
    hints = [
        {"kind": "meaning", "text": "老师"},
        {"kind": "reading", "text": "せんせい"},
        {"kind": "rule", "text": "先生（せんせい）", "surface": True},
        {"kind": "reading", "text": "みる", "scope": "lemma"},
    ]
    rows = build_hint_rows(hints, already_shown=("老师",))
    # surface suppresses non-lemma/lemma reading hints, and already_shown skips 老师
    assert [r.caption for r in rows] == ["用法：先生（せんせい）"]

    rows_no_surface = build_hint_rows(
        [{"kind": "reading", "text": "みる", "scope": "lemma"}, {"kind": "meaning", "text": "看"}],
    )
    assert [r.caption for r in rows_no_surface] == ["基本形读法：みる", "词义：看"]

    ref = {"target_id": "g1", "spans": [{"start": 0, "end": 2, "quote": "私は"}]}
    refs = [
        ref,
        {
            "target_id": "w1",
            "spans": [{"start": 2, "end": 4, "quote": "学生"}],
            "target": {"family": "word"},
            "hints": [{"kind": "meaning", "text": "学生"}, {"kind": "reading", "text": "がくせい"}],
        },
        {
            "target_id": "w2",
            "spans": [{"start": 4, "end": 6, "quote": "です"}],
            "target": {"family": "grammar"},
            "hints": [{"kind": "meaning", "text": "是"}],
        },
        {
            "target_id": "w3",
            "spans": [{"start": 1, "end": 3, "quote": "は学"}],  # overlaps ref
            "target": {"family": "word"},
            "hints": [{"kind": "meaning", "text": "重叠"}],
        },
    ]
    bg = build_background_hints("ex1", ref, refs)
    assert len(bg) == 1
    assert bg[0].caption == "学生 · がくせい"
    assert bg[0].study_end == 2


def test_detail_selection_redundant_explanation_and_title_highlight():
    refs = [
        {"id": "r1", "target_id": "t1", "library_unavailable": False},
        {"id": "r2", "target_id": "t2", "library_unavailable": False},
        {"id": "r3", "target_id": "t3", "library_unavailable": True},
    ]
    sel, linked, choices, cands = resolve_detail_selection(refs, None, ["r2"])
    assert sel["id"] == "r2" and choices is None and [c["id"] for c in cands] == ["r1"]

    sel2, _, choices2, cands2 = resolve_detail_selection(refs, "r1", ["r1", "r2"])
    assert sel2["id"] == "r1" and choices2 == ["r1", "r2"] and [c["id"] for c in cands2] == ["r2"]

    example = {"text": "先生です。", "translation": "是老师。"}
    selected = {
        "spans": [{"quote": "先生"}],
        "target": {"family": "word", "meaning": "老师"},
        "explanation": "先生：老师。是老师。",
    }
    assert filter_redundant_explanation(example, selected, [], ("是老师。",)) == ""
    selected_custom = {**selected, "explanation": "是老师。\n礼貌说法。"}
    assert filter_redundant_explanation(example, selected_custom, [], ("是老师。",)) == "礼貌说法。"

    assert title_highlight({"family": "word", "title": "先生"}, "先生です。") == [
        {"start": 0, "end": 2, "quote": "先生"}
    ]
    assert title_highlight({"family": "grammar", "title": "です"}, "先生です。") == []


def test_editor_form_and_preview_validation():
    item = {"id": "w1", "family": "word", "title": "先生", "meaning": "老师", "reading": "せんせい"}
    form = build_editor_form(item, None)
    assert form.screen_title == "添加例句" and len(form.fields) == 7
    assert form.fields[0].readonly is False and form.fields[0].study_role is True

    existing = {"id": "ex1", "text": "先生は先生です。", "translation": "老师是老师。"}
    form2 = build_editor_form(item, existing)
    assert form2.screen_title == "添加关联" and form2.fields[0].readonly is True and form2.fields[1].readonly is True

    bad_empty = validate_editor_preview({"text": "", "translation": "", "focus": ""}, None)
    assert not bad_empty.ok and "日文" in bad_empty.error

    bad_missing = validate_editor_preview(
        {"text": "先生です", "translation": "老师", "focus": "学生", "meaning": "学生"}, None
    )
    assert not bad_missing.ok and "完全一致" in bad_missing.error

    bad_hint = validate_editor_preview(
        {"text": "先生です", "translation": "老师", "focus": "先生", "meaning": "", "rule": ""}, None
    )
    assert not bad_hint.ok and "词义或用法提示" in bad_hint.error

    ok = validate_editor_preview({"focus": "先生", "meaning": "老师"}, existing)
    assert ok.ok and ok.starts == (0, 3)


def test_sources_and_lexical_provenance_models():
    sent = build_sentence_source_items(
        [{"surface": "先生", "reading_pending": True, "reason": "待审"}],
        [{"title": "词典", "note": "说明", "url": "https://example.org"}],
    )
    assert len(sent) == 2 and sent[0].title == "先生 · 读法、调号待核"

    credit = build_lexical_source_credit({
        "attribution": "Tatoeba",
        "license": "CC-BY",
        "attribution_url": "https://example.org/a",
        "license_url": "javascript:bad",
        "text": "先生",
    })
    assert credit.credit_text == "Tatoeba · CC-BY" and len(credit.links) == 1

    assert format_lexical_association_caption("先生", "老师", "uncertain", "せんせい") == "先生 · 老师（关联待核）"
    assert format_lexical_association_caption("先生", "老师", "confirmed", None) == "先生 · 老师（具体读法待核）"

    lex_ex = {
        "text": "先生です。",
        "payload": {"text": "先生だ。", "translations": [{"text": "Teacher.", "language": "en"}], "content_origin": "ai_generated"},
        "review": {
            "notes": "审校备注",
            "japanese": {"status": "corrected", "reason": "礼貌体"},
            "chinese_translation": {"text": "是老师。", "reason": ""},
            "translations": [{"index": 0, "status": "reviewed", "text": "Teacher.", "reason": ""}],
            "associations": [{"status": "confirmed", "reason": "匹配", "resolved_reading": None}],
            "sources": ["https://example.org/ref"],
        },
    }
    lex_model = build_lexical_sources_model("lex-1", lex_ex)
    assert lex_model.current_jp == "先生です。"
    assert lex_model.ai_generated_note is True
    assert lex_model.associations[0].reading_pending_note is True
    assert lex_model.verify_urls == ("https://example.org/ref",)

    prov = build_lexical_provenance_model(
        {
            "review_id": "rev-1",
            "original": {"text": "先生だ。", "translations": [{"text": "Teacher.", "language": "en"}]},
            "reviewed_text": "先生です。",
            "chinese_translation": "是老师。",
            "notes": "注",
            "sources": ["https://example.org/p"],
        },
        shown_review_pair=("other", "other"),
    )
    assert prov.show_review_rows is True and prov.reviewed_jp == "先生です。"

    ex_src = build_example_sources_model(
        {"text": "先生です。", "translation": "是老师。", "source_ids": ["s1"], "lexical_review_ids": ["r1", "r2"]},
        sentence_items=sent,
        learning_sources_map={"s1": {"title": "来源一", "url": "https://example.org/s1"}},
        local_review_ids={"r1"},
    )
    assert [e.kind for e in ex_src.entries] == ["source", "lexical_button", "lexical_label"]


def test_example_app_service_filter_and_access_token_uses_public_store_api(tmp_path):
    store = StudyStore(tmp_path)
    svc = ExampleAppService(store)
    page = svc.filter_picker_targets(
        "sensei",
        [
            {"id": "w1", "title": "先生", "meaning": "老师", "reading": "せんせい"},
            {"id": "w2", "title": "学生", "meaning": "学生", "reading": "がくせい"},
        ],
    )
    assert [it.target_id for it in page.items] == ["w1"]
    assert not page.has_prev and not page.has_next

    rt = ExampleRuntimeState()
    in_tx, token = svc._access_token()
    assert in_tx is False and token is not None and rt.cache_key is None
    store.close()


def test_authored_example_order_and_select_intro_card_examples():
    item = {
        "id": "g1",
        "instruction": {
            "example": "主句一。",
            "examples": [{"text": "主句一。"}, {"text": "主句二。"}, {"text": "短。"}],
        },
        "examples": [{"text": "例句零。"}],
    }
    assert authored_example_order(item) == {"主句一。": 0, "例句零。": 1, "主句二。": 2, "短。": 3}

    entries = [
        {"id": "exp_unann", "text": "扩充无标。"},
        {"id": "exp_known", "text": "扩充已知。"},
        {"id": "a2", "text": "短。"},
        {"id": "a0", "text": "主句一。"},
    ]
    refs = {
        "exp_unann": set(),
        "exp_known": {"w:known"},
        "a2": {"w:known"},
        "a0": {"w:known"},
    }
    known = {"w:known"}
    shown, excluded = select_intro_card_examples(
        item,
        entries,
        limit=2,
        is_background_known=lambda e: refs[e["id"]] <= known,
        other_targets=lambda e: refs[e["id"]],
        authored_only=True,
    )
    assert [e["id"] for e in shown] == ["a0", "a2"]
    assert excluded == []

    # When only 1 authored example passes: authored_only=True does NOT pad with expansions;
    # authored_only=False pads with explicitly annotated known shared examples, never unannotated ones.
    refs["a2"] = {"w:unknown"}
    shown_strict, excl_strict = select_intro_card_examples(
        item,
        entries,
        limit=2,
        is_background_known=lambda e: refs[e["id"]] <= known,
        other_targets=lambda e: refs[e["id"]],
        authored_only=True,
    )
    assert [e["id"] for e in shown_strict] == ["a0"]
    assert [e["id"] for e in excl_strict] == ["a2"]

    shown_detail, excl_detail = select_intro_card_examples(
        item,
        entries,
        limit=2,
        is_background_known=lambda e: refs[e["id"]] <= known,
        other_targets=lambda e: refs[e["id"]],
        authored_only=False,
    )
    assert [e["id"] for e in shown_detail] == ["a0", "exp_known"]
    assert [e["id"] for e in excl_detail] == ["a2", "exp_unann"]

"""Headless service, display and runtime tests for kanamemory.materials (design 13, S7.3 A3).

Imports neither Toga nor fake UI widgets: exercises pure display builders,
``MaterialAppService`` backed by ``StudyStore(tmp_path)``, and read-only
``material_runtime`` guards directly.
"""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from kanamemory import material_runtime as rt
from kanamemory.ai_ui_state import AI_FORM_SETTING
from kanamemory.learning_store import LearningStore
from kanamemory.materials import display
from kanamemory.materials.model import (
    MaterialPageBinding,
    MaterialRuntimeState,
    REFERENCE_BUSY_STATUS,
)
from kanamemory.materials.service import (
    MaterialAppService,
    classify_reference_commit_lock,
    classify_selection_lock,
)
from kanamemory.domain import StudyStore


def test_guided_reader_uses_active_exact_rows_and_ignores_broken_supplements(monkeypatch):
    from kanamemory import learning_content as lc
    from kanamemory.materials.guides import available_guides
    row = dict(schema_version=1, lesson_id="grammar:a", text="春です。\n夏です。", reading="はるです。なつです。",
               translation="是春天。是夏天。", main_clause="春です", modifiers=[], omitted_elements=[],
               obstacle_content_ids=["grammar:b", "grammar:b", "missing", "other"],
               transfer_retest_sentence="秋です。", source_attribution="作者", license="CC0")
    source = dict(id="grammar:a", title="季节", reading_guide=row)
    related = dict(id="grammar:b", title="です", meaning="判断")
    items = {source["id"]: source, related["id"]: related, "other": dict(related, id="alias")}
    monkeypatch.setattr(lc, "_ITEMS", items)
    monkeypatch.setattr(lc, "learning_item_view", items.get)
    for i, change in enumerate((dict(lesson_id="wrong"), dict(schema_version=True), dict(text=""),
                                dict(text="あ" * 2000), dict(modifiers=[None]), dict(omitted_elements="invalid"))):
        ident = f"other:{i}"
        items[ident] = dict(source, id=ident, reading_guide={**row, "lesson_id": ident, **change})
    guide, = available_guides()
    assert guide.related == (("です", "判断"),)
    assert [line.text for line in guide.passage.lines] == ["春です。", "夏です。"]
    assert guide.transfer.lines[0].text == "秋です。"
    del items[source["id"]]
    assert not available_guides()


def test_share_inbox_display_model_and_pagination():
    rows = [
        {"id": f"id-{i}", "text": f"段落 {i} " + ("あ" * 120), "status": "opened" if i == 0 else "pending"}
        for i in range(15)
    ]
    assert display.pending_share_count(rows) == 14

    first_page = display.build_share_inbox_model(rows, offset=0, sync_error=True)
    assert first_page.sync_error is True
    assert len(first_page.items) == 12
    assert first_page.items[0].action_label == "继续编辑"
    assert first_page.items[1].action_label == "编辑并解析"
    assert len(first_page.items[0].preview) == 100
    assert first_page.has_prev is False and first_page.has_next is True

    second_page = display.build_share_inbox_model(rows, offset=12, sync_error=False)
    assert len(second_page.items) == 3
    assert second_page.has_prev is True and second_page.has_next is False


def test_selection_scope_caption_and_page_model():
    full = "第一段。\n\n第二段。"
    assert display.selection_scope_caption(full, {"spans": [{"start": 0, "end": len(full)}]}, full) == "发送全文"
    partial = display.selection_scope_caption(full, {"spans": [{"start": 0, "end": 4}]}, "第一段。")
    assert partial == "只发送所选 1 段，共 4 字"

    model = display.build_selection_page_model(
        full,
        paragraph_ranges=[(0, 4), (6, 10)],
        saved_spans=[{"start": 6, "end": 10}],
    )
    assert [p.checked for p in model.paragraphs] == [False, True]
    assert [p.text for p in model.paragraphs] == ["第一段。", "第二段。"]


def test_enrollment_classification_and_actions_display_models():
    assert display.classify_enrollment_action({"ready": True, "target_ids": ["a"], "blocked": []}, None).kind == "enroll"
    assert (
        display.classify_enrollment_action(
            {"ready": False, "target_ids": [], "blocked": [{"reason": "not_retained"}]},
            None,
            proposal_id="prop-1",
        ).proposal_id
        == "prop-1"
    )
    assert (
        display.classify_enrollment_action(
            {"ready": False, "target_ids": [], "blocked": []},
            None,
            has_admission_options=True,
        ).kind
        == "admission"
    )
    assert (
        display.classify_enrollment_action({"ready": False, "target_ids": [], "blocked": []}, None).kind == "blocked"
    )

    actions = display.build_material_actions_model(
        has_sense_options=True,
        has_targets=True,
        check_count=3,
        has_state=True,
        episode={"status": "completed"},
        extension_count=2,
        extra_check_count=1,
    )
    assert actions.check_label == "查看检查结果"
    assert actions.study_label == "继续看讲解"
    assert actions.extension_count == 2 and actions.extra_check_count == 1

    active_actions = display.build_material_actions_model(
        has_sense_options=False,
        has_targets=False,
        check_count=1,
        has_state=False,
        episode={"status": "active"},
        extension_count=0,
        extra_check_count=0,
    )
    assert active_actions.check_label == "继续材料检查"


def test_enrollment_admission_and_reference_claim_display_models():
    enroll_model = display.build_enrollment_page_model(
        {"to_enroll": [], "target_ids": ["w1"]},
        [({"id": "w1", "title": "学校", "family": "word", "abilities": ["understanding", "reading"]}, True, frozenset({"understanding"}))],
    )
    assert enroll_model.message == "选择要补充学习的能力。"
    assert enroll_model.confirm_label == "确认并继续学习"
    assert [(a.ability, a.checked, a.enabled) for a in enroll_model.items[0].abilities] == [
        ("understanding", True, False),
        ("reading", False, True),
    ]

    status = display.format_admission_status(
        {"to_enroll": ["c1", "pre1"], "mappings": [{"canonical_id": "c1"}]}
    )
    assert status.startswith("会先学习所需前置内容。")

    claim = {"id": "cl1", "facet": "meaning", "value": "学校"}
    expected = {"proposal_id": "p1", "claim": claim, "revision": 2}
    sources = [{"id": "s1", "label": "大辞林", "text": "がっこう：学校のこと。"}]
    form = display.build_reference_claim_form_model(
        expected=expected,
        claim=claim,
        sources=sources,
        old=None,
        draft={
            "expected": {"proposal_id": "p1", "revision": 1},
            "source_id": "s1",
            "excerpt": "学校のこと",
            "status": "supported",
            "reason": "明确一致",
            "comparison": "一致",
            "checks": {"c1": "ok"},
        },
        check_items={"c1": "核对项"},
        model_note="模型说明",
    )
    assert form.initial_source_index == 0
    assert form.initial_reference_text == "がっこう：学校のこと。"
    assert form.initial_state_label == "所列参考支持本项"
    assert form.stale_draft_notice is not None
    assert form.model_note == "模型说明"
    assert display.build_claim_citations(sources, 0, "学校のこと") == [
        {"source_id": "s1", "start": 5, "end": 10, "quote": "学校のこと"}
    ]


def test_material_service_share_and_selection_persistence(tmp_path):
    store = StudyStore(tmp_path)
    learning = LearningStore(store)
    svc = MaterialAppService(store, learning)

    incoming = [{"id": "a" * 32, "text": "今日は晴れています。", "received_ms": 1793570000000}]
    assert svc.ingest_shared_materials(incoming) == ["a" * 32]
    active = svc.list_active_shared_materials()
    assert len(active) == 1 and active[0]["id"] == "a" * 32

    svc.discard_shared_material("a" * 32)
    assert svc.list_active_shared_materials() == []

    text = "第一段。\n\n第二段。"
    draft_key = "analyze:test"
    store.set_setting(AI_FORM_SETTING, {"drafts": {draft_key: {"source_text": text}}})
    full = svc.validate_full_selection(text)
    assert svc.selection_scope_caption(text, draft_key=draft_key) == "发送全文"

    ranges = svc.paragraph_ranges(text)
    svc.save_selection(draft_key, expected_text=text, full_selection=full, chosen_ranges=[ranges[0]])
    assert svc.selection_scope_caption(text, draft_key=draft_key) == f"只发送所选 1 段，共 {len(text[ranges[0][0]:ranges[0][1]])} 字"

    # Mutating the draft invalidates stale selection saves
    store.set_setting(AI_FORM_SETTING, {"drafts": {draft_key: {"source_text": "已改写。"}}})
    with pytest.raises(ValueError, match="原文已修改"):
        svc.save_selection(draft_key, expected_text=text, full_selection=full, chosen_ranges=[ranges[0]])


def test_local_reader_binds_bookmark_to_exact_source_and_draft_without_copying_text(tmp_path):
    from kanamemory import material_input as mi

    text = "  「学校へ行く！？」\r\n　猫です。 猫です。  \n終わり"
    key = "analyze:"
    with StudyStore(tmp_path) as store:
        svc = MaterialAppService(store)
        store.set_setting(AI_FORM_SETTING, {"drafts": {key: {"source_text": text}}})
        page = svc.local_reader(text, key)
        assert [line.text for line in page.lines] == ["「学校へ行く！？」", "猫です。", "猫です。", "終わり"]
        assert all(text[line.start:line.end] == line.text for line in page.lines)
        assert page.lines[0].terms == ("学校", "行") and page.initial == 0
        svc.bookmark_line(key, text, page.lines[2].start)
        mark = store.get_setting(mi.READER_SETTING)
        assert set(mark) == {"version", "anchor", "offset"}
        assert store.get_setting(mi.SELECTION_SETTING, None) is None
        assert svc.local_reader(text, key + "another").initial == svc.local_reader(text + "。", key).initial == 0
        with pytest.raises(ValueError):
            svc.bookmark_line(key, text, page.lines[2].start + 1)
        with pytest.raises(ValueError):
            svc.bookmark_line(key, text + "。", page.lines[2].start)
        with pytest.raises(ValueError):
            mi.validate_reader_mark(dict(mark, offset=True))
        with pytest.raises(ValueError):
            svc.local_reader("　 \n", key)
    with StudyStore(tmp_path) as store:
        assert MaterialAppService(store).local_reader(text, key).initial == 2


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_local_subtitles_preserve_offsets_across_reopen_and_backup(tmp_path, newline):
    from kanamemory import material_input as mi
    from kanamemory.progress_backup import export_backup, import_backup

    key = mi.LOCAL_READER
    text = newline.join(["1", "00:00:08,750 --> 00:00:10,100", "　駅です。ここです！", "",
                         "2", "00:00:10,100 --> 00:00:13,950", "昨日の話。", "駅です。"])
    with StudyStore(tmp_path / "first") as store:
        svc = MaterialAppService(store)
        svc.save_local_source("", text)
        lines = svc.local_reader(text, key).lines
        assert [line.text for line in lines] == ["駅です。", "ここです！", "昨日の話。", "駅です。"]
        assert [line.timestamp for line in lines] == ["00:00:08.750"] * 2 + ["00:00:10.100"] * 2
        assert all(text[x.start:x.end] == x.text and "-->" not in x.speech for x in lines)
        assert not any(x.timestamp for x in svc.local_reader(text, "other").lines)
        with pytest.raises(ValueError):
            svc.bookmark_line(key, text, text.index("00:00:10,100 -->"))
        store.set_setting(mi.READER_SETTING, dict(version=1, anchor=mi.reader_anchor(key, text),
                                                  offset=text.index("00:00:10,100 -->")))
        assert svc.local_reader(text, key).initial == 2
        svc.bookmark_line(key, text, lines[-1].start)
        assert svc.clip_deck().add(key, text, lines[-1])
        assert store.get_setting(AI_FORM_SETTING, None) is None
        assert store.get_setting(mi.SELECTION_SETTING, None) is None
        backup = export_backup(store)
    with StudyStore(tmp_path / "second") as other:
        import_backup(other, backup)
        svc = MaterialAppService(other)
        page = svc.local_reader(svc.local_source(), key)
        assert page.lines == lines and page.initial == 3
        card, = svc.clip_deck().cards(key, text, page.lines)
        assert card.source == 3 and card.item.offset == text.rindex("駅です。")
        assert card.item.text == "駅です。"
        changed = text.replace("08,750", "08,000")
        svc.save_local_source(text, changed)
        page = svc.local_reader(changed, key)
        assert page.initial == 0 and svc.clip_deck().cards(key, changed, page.lines)[0].source is None


def test_reader_supports_plain_vtt_and_preserves_non_subtitle_text():
    from kanamemory.material_input import reader_passages, reader_ranges
    good = "\ufeffWEBVTT\n\n00:01.000 --> 00:02.000\nこんにちは。\n123\n\n00:02.000 --> 00:03.000\nまたね。\n"
    assert [(good[a:b], t) for a, b, t in reader_passages(good, subtitles=True)] == [
        ("こんにちは。", "00:01.000"), ("123", "00:01.000"), ("またね。", "00:02.000")]
    for text in (good.replace("00:03.000", "00:01.000"), good.replace("00:02.000", "00:62.000"),
                 good.replace("\n\n00:02", "\n00:02"), good.replace("またね。", ""),
                 good + "\nその他のメモ。", "1\n漫画の台詞。\n次 --> ここ。"):
        assert reader_passages(text, subtitles=True) == [(a, b, "") for a, b in reader_ranges(text)]


def test_local_sentence_title_matches_keep_alternatives_without_guessing_a_sense(monkeypatch):
    from kanamemory import learning_content

    def grammar(title, **extra):
        return dict(id="grammar:test:" + title, title=title, **extra)
    records = [grammar("てしまう：完成"), grammar("てしまう：意外与遗憾"), grammar("しまう：短片段"),
               grammar("なくちゃ／なきゃ：义务"), grammar("は：主题"), grammar("日本語：语言"),
               grammar("一人で：独自", unavailable=True), grammar("最後に：顺序", domain="pronunciation"),
               grammar("それでも：让步", ai_generated=True), grammar("だけど：转折", personal_withdrawal_id="x"),
               dict(id="local:private", title="それでも：私有")]
    monkeypatch.setattr(learning_content, "learning_item_views", lambda family, shared: records)
    svc = MaterialAppService(None)
    before, after = svc.reader_grammar_hints("一人で読まなきゃ。また忘れてしまう。")
    assert before[0].quote == "なきゃ" and before[1] == ("なくちゃ／なきゃ：义务",)
    assert after[0].masked == "一人で読まなきゃ。また忘れ＿＿。"
    assert after[1] == ("てしまう：完成", "てしまう：意外与遗憾")
    assert not svc.reader_grammar_hints("それでも最後に日本語は一人で。だけど。")
    assert not svc.reader_grammar_hints("忘れてしまう。食べてしまう。")
    assert not svc.reader_grammar_hints("【なきゃ】")
    records.extend(grammar(t + "：候选") for t in ("てみる", "ておく", "ています", "てから"))
    assert len(svc.reader_grammar_hints("食べてみる。見てから待っています。先に読んでおく。なきゃ。")) == 3


def test_reader_locates_exact_repeated_and_split_references_without_translation_leaks():
    from unittest.mock import Mock

    examples = Mock()
    svc = MaterialAppService(None, example_store_getter=lambda: examples)
    text = "雨でも雪でも行く。"
    examples.bundled_for_text.return_value = dict(
        id="sample", text=text, translation="下雨下雪都去。", personal_revision=True)

    def ref(*spans, title="でも", hint="举例", **kwargs):
        return dict(target=dict(title=title), hints=[dict(kind="rule", text=hint)],
                    spans=[dict(start=i, end=j, quote=q) for i, j, q in spans], **kwargs)

    first, second = (1, 3, "でも"), (4, 6, "でも")
    examples.references.return_value = [
        ref((0, 3, "でも")), ref(first, first), ref(second, first), ref((0, 40, text)),
        ref(first, hint="翻译 下雨 下雪都去！"), ref(first, personal_withdrawal_id="retired"),
        ref(second), ref(first, second, title="でも…でも"), ref(second), ref(first),
    ]
    aid = svc.reader_support(text)
    assert [loc.quote for loc in aid.locations] == ["でも…でも", "でも", "でも"]
    assert [loc.marked for loc in aid.locations] == [
        "雨【でも】雪【でも】行く。", "雨【でも】雪でも行く。", "雨でも雪【でも】行く。"]
    assert [title for title, _ in aid.hints] == ["でも…でも", "でも", "でも"]
    assert "翻译" not in repr(aid.hints)


def test_reader_aligns_two_readings_of_the_same_surface_to_their_own_positions(monkeypatch):
    from unittest.mock import Mock
    from kanamemory import sentence_annotations
    text = "一日は一日中休みです。"
    examples = Mock()
    examples.bundled_for_text.return_value = dict(id="ex", text=text, translation="一号一整天都休息。")
    examples.references.return_value = []
    svc = MaterialAppService(None, example_store_getter=lambda: examples)
    monkeypatch.setattr(sentence_annotations, "sentence_annotation_plan", lambda _: {"segments": [
        dict(surface="昨日", start=0, end=2, reading="きのう"),
        dict(surface="一日", start=0, end=2, reading="ついたち"),
        dict(surface="一日", start=3, end=5, reading="いちにち"),
        dict(surface="一日", start=1, end=90, reading="いちにち"),
    ]})
    aid = svc.reader_support(text)
    assert aid.word_readings == (("一日", "ついたち"), ("一日", "いちにち"))
    assert [p.marked for p in aid.reading_locations] == ["【一日】は一日中休みです。", "一日は【一日】中休みです。"]
    examples.bundled_for_text.return_value["personal_reading"] = {"pending": True}
    assert not svc.reader_support(text).reading_locations


def test_local_reader_requires_exact_live_example_and_limits_support_to_three_less_familiar_targets():
    from unittest.mock import Mock

    examples = Mock()
    svc = MaterialAppService(None, example_store_getter=lambda: examples)
    source = "駅にいます。"
    row = dict(id="old-catalogue-id", text=source, reading="えきにいます。", translation="在车站。")
    for old in (None, dict(row, text="駅にいます！"), dict(row, personal_content_unavailable=True),
                dict(row, personal_withdrawal_id="retired")):
        examples.bundled_for_text.return_value = old
        assert svc.reader_support(source) is None
    examples.references.assert_not_called()
    examples.bundled_for_text.return_value = row
    examples.references.return_value = [
        dict(target=dict(title=f"词条{i}", unavailable=i == 0), familiarity=i / 10,
             hints=[{"kind": "reading", "text": "えき"}]) for i in reversed(range(5))]
    result = svc.reader_support(source)
    examples.bundled_for_text.assert_called_with(source)
    examples.references.assert_called_once_with(row["id"])
    assert [title for title, _ in result.hints] == ["词条1", "词条2", "词条3"]
    assert result.reading == row["reading"] and result.translation
    assert MaterialAppService(None).reader_support(source) is None


def test_reader_uses_reviewed_text_with_opaque_ids_skips_personal_readings_and_translation_hints(
        tmp_path, monkeypatch):
    from kanamemory import sentence_annotations
    from kanamemory.example_store import ExampleStore
    from kanamemory.learning_store import LearningStore
    from support.example_store_support import pack, targets

    data = pack()
    source = data["examples"][0]
    source["id"] = "example:retained"
    for ref in data["references"]:
        ref["example_id"] = source["id"]
    with StudyStore(tmp_path) as store:
        ex = ExampleStore(store, LearningStore(store), targets(), bundled_pack=data)
        svc = MaterialAppService(store, example_store_getter=lambda: ex)
        assert svc.reader_support(source["text"] + "！") is None
        assert svc.reader_support(source["text"]).translation == source["translation"]
        monkeypatch.setattr(sentence_annotations, "sentence_annotation_plan", lambda _: {"segments": [
            dict(surface="私", start=0, end=1, reading="わたし"),
            dict(surface="学生", start=2, end=4, reading="がくせい")]})
        monkeypatch.setattr(ex, "references", lambda _: [
            dict(target=dict(title="学生"), personal_reading={"pending": True},
                 spans=[dict(start=2, end=4)], hints=[dict(kind="rule", text="提示 " + source["translation"])])])
        aid = svc.reader_support(source["text"])
        assert not aid.hints and aid.word_readings == (("私", "わたし"),)


def test_local_draft_save_rejects_stale_page_and_invalid_text(tmp_path):
    with StudyStore(tmp_path) as store:
        svc = MaterialAppService(store)
        assert svc.local_source() == ""
        svc.save_local_source("", "晴れた。")
        for old, new in [("", "雨。"), ("晴れた。", "あ" * 4001), ("晴れた。", "あ\x00")]:
            with pytest.raises(ValueError):
                svc.save_local_source(old, new)
        assert svc.local_source() == "晴れた。"
        assert store.get_setting(AI_FORM_SETTING) is None


def test_personal_clips_reopen_dedupe_and_keep_the_first_source_and_due_date(tmp_path, monkeypatch):
    from datetime import date
    from kanamemory.materials import clips

    key, text = "analyze:", "本です。駅です。駅です。"
    with StudyStore(tmp_path) as store:
        svc = MaterialAppService(store)
        store.set_setting(AI_FORM_SETTING, {"drafts": {key: {"source_text": text}}})
        lines = svc.local_reader(text, key).lines
        deck = svc.clip_deck()
        monkeypatch.setattr(deck, "today", lambda: date(2026, 12, 31))
        assert deck.add(key, text, lines[2])
        assert not deck.add(key, text, lines[1])
        card, = deck.cards(key, text, lines)
        assert card.due and card.source == 2 and card.item.text == "駅です。"
        assert "本です" not in str(store.get_setting(clips.SETTING))
        deck.change(card.item, "tomorrow")
        assert not deck.add(key, text, lines[1])
        later, = deck.cards(key, text, lines)
        assert not later.due and later.item.due == "2027-01-01"
        with pytest.raises(ValueError, match="还没到期"):
            deck.change(later.item, "week")
        assert deck.items() == (later.item,)
        assert deck.cards(key, text + "。", lines)[0].source is None
        assert deck.cards("other", text, lines)[0].source is None
        with pytest.raises(ValueError):
            deck.change(card.item, "remove")
        deck.change(later.item, "remove")
        assert not deck.items()
        deck.undo()
        assert deck.items() == (later.item,)
        with pytest.raises(ValueError):
            deck.undo()
        assert deck.add(key, text, lines[0], ("本", "ほん", "书"))
        other = svc.clip_deck()
        other.change(later.item, "remove")
        with pytest.raises(ValueError):
            deck.undo()
        other.undo()
        store.set_setting(AI_FORM_SETTING, {})
        with pytest.raises(ValueError):
            deck.add(key, text, lines[0])
        saved = store.get_setting(clips.SETTING)
        for bad in (dict(saved, version=True), dict(saved, items=saved["items"] * 2),
                    dict(saved, items=[dict(saved["items"][0], due="2026-02-30")])):
            with pytest.raises(ValueError):
                clips.validate(bad)
    with StudyStore(tmp_path) as store:
        deck = MaterialAppService(store).clip_deck()
        monkeypatch.setattr(deck, "today", lambda: date(2027, 1, 1))
        cards = deck.cards(key, "", ())
        assert len(cards) == 2 and all(c.due and c.source is None for c in cards)
        assert cards[0].speech == "ほん"
        assert not clips.reader_speech("これは · 例文")


def test_clipped_word_in_context_needs_an_exact_anchor_and_meaningful_remainder():
    from kanamemory.materials.clips import Clip, original_context
    from kanamemory.materials.model import ClipCard, ReaderLine

    def source(text, term, index=0, offset=4):
        clip = Clip("a" * 64, offset, term, term, "候选", "2026-01-02")
        return original_context(ClipCard(clip, True, term, index), (ReaderLine(4, 20, text, "", ()),))

    assert source("駅から駅まで。", "駅").masked == "＿＿から＿＿まで。"
    assert source("がくせいです。", "がくせい").masked == "＿＿です。"
    assert source("あああです。", "ああ").masked == "＿＿です。"
    assert not source("駅です。", "駅", index=None)
    assert not source("駅です。", "駅", offset=0)
    assert not source("駅です。", "えき")
    assert not source("駅！", "駅")
    assert not source("駅＿＿です。", "駅")


def test_listening_sources_use_only_audible_distinct_sentences_not_detached_words():
    from kanamemory.materials.clips import Clip, listening_sources
    from kanamemory.materials.model import ClipCard, ReaderLine

    def card(term, voice, source=None, reading=""):
        return ClipCard(Clip("a" * 64, 0, term, reading, "", "2026-12-14"), True, voice, source)

    line = ReaderLine(0, 5, "駅に着く。", "えきにつく", ())
    word = card("駅", "えき", 0, "えき")
    quote = card("家に帰る。", "いえにかえる")
    cards = (word, card("着く", "つく", 0, "つく"), card("先", "さき", None, "さき"),
             card("駅に着く。", "駅に着く。"), card("読めない", ""), quote)
    assert listening_sources(cards, (line,)) == (
        (word.item, line.text, line.speech), (quote.item, quote.item.text, quote.speech))
    assert not listening_sources(cards[:3], ())


def test_context_drill_uses_distinct_written_lines_not_punctuation_or_gloss(tmp_path):
    from kanamemory.materials.clips import Clip, other_contexts
    from kanamemory.materials.model import ClipCard
    with StudyStore(tmp_path) as store:
        lines = MaterialAppService(store).local_reader(
            "スーパーに行く。スーパーに行く！スパに行く。スーパーとスーパー。スーパー。", "a").lines
    item = Clip("a" * 64, 0, "スーパー", "スーパー", "超市", "2026-12-13")
    word = ClipCard(item, True, "スーパー", 0)
    quote = ClipCard(Clip("b" * 64, 2, "スーパーで買う。", "", "", item.due), True, "", None)
    cards = (word, quote)
    other = other_contexts(word, lines, cards)
    assert [(c.masked, c.source) for c in other] == [("＿＿と＿＿。", 3), ("＿＿で買う。", None)]
    assert not other_contexts(ClipCard(item, True, "", None), lines, cards)
    assert len(other_contexts(quote, lines, cards)) == 2
    assert not other_contexts(quote, (), (quote,))


def test_reader_hints_offer_only_exact_spellings_preserve_ambiguity_and_stop_at_three():
    from unittest.mock import Mock

    repo = Mock()
    rows = {
        "学校": [("学校前", "がっこうまえ", "学校前方")],
        "今日": [("今日", "きょう", "今天"), ("今日", "こんにち", "如今"), ("今日", "きょう", "今天")],
        "駅": [("駅", "えき", "车站")],
        "バス": [("バス", "バス", "公交车")],
    }
    repo.word_list_page.side_effect = lambda term, limit: {
        "words": [dict(form=f, reading=r, gloss=g) for f, r, g in rows[term][:limit]]}
    svc = MaterialAppService(None, repo=repo)
    result = svc.reader_word_hints("学校で今日は駅にバスで行く。")
    assert result == (("今日", tuple(rows["今日"][:2])), ("駅", tuple(rows["駅"])), ("バス", tuple(rows["バス"])))
    repo.word_list_page.reset_mock()
    assert svc.reader_word_hints("今日は駅にバスで。学校は？") == result
    assert repo.word_list_page.call_count == 3
    assert not svc.reader_word_hints("そうです。")
    assert not MaterialAppService(None).reader_word_hints("学校。")


def test_local_dictionary_uses_only_bounded_queries_and_handles_missing_content():
    from unittest.mock import Mock

    repo = Mock()
    repo.word_list_page.return_value = {"words": [{"form": "学校", "reading": "がっこう", "chinese_gloss": "学校"}]}
    svc = MaterialAppService(None, repo=repo)
    assert svc.reader_dictionary(" 学校 ") == (("学校", "がっこう", "学校"),)
    for invalid in ("", "a" * 49, "A\0"):
        with pytest.raises(ValueError):
            svc.reader_dictionary(invalid)
    repo.word_list_page.assert_called_once_with("学校", limit=4)
    with pytest.raises(ValueError):
        MaterialAppService(None).reader_dictionary("学校")


def test_material_service_reference_draft_and_lock_classification(tmp_path):
    store = StudyStore(tmp_path)
    svc = MaterialAppService(store)

    key, initial = svc.load_reference_source_draft("prop-1")
    assert key == "material_reference_form_v1:prop-1" and initial == {}

    assert svc.persist_reference_draft(key, {"label": "国语辞典", "locator": "p.3", "text": "例文"}) is True
    assert store.get_setting(key) == {"label": "国语辞典", "locator": "p.3", "text": "例文"}

    svc.clear_reference_draft(key)
    assert store.get_setting(key) == {}

    locked = sqlite3.OperationalError("database is locked")
    other = sqlite3.OperationalError("disk I/O error")
    assert classify_selection_lock(locked) is True
    assert classify_selection_lock(other) is False
    assert classify_reference_commit_lock(locked) is True
    assert classify_reference_commit_lock(other) is False
    assert REFERENCE_BUSY_STATUS


def test_material_runtime_peek_helpers_do_not_mutate_bare_objects():
    bare = SimpleNamespace()
    assert rt.peek_page_binding(bare) is None
    assert rt.peek_runtime(bare) is None
    assert rt.selection_context(bare) is None
    assert rt.study_id(bare) is None
    assert rt.reference_owner(bare) is None
    assert rt.reference_save(bare) is None
    assert rt.reference_feedback(bare) is None
    assert rt.sense_owner(bare) is None
    assert rt.file_busy(bare) is False
    assert rt.share_sync_error(bare) is False
    assert rt.peek_reference_draft(bare) is None
    assert rt.ensure_reference_draft_debouncer(bare, lambda: None) is None
    assert vars(bare) == {}

    # Mutations use explicit typed containers
    owner = rt.begin_reference_form(bare, key="k1", note=object(), saved_text="ok", save_draft=lambda: True)
    assert isinstance(bare._material_page, MaterialPageBinding)
    assert rt.reference_owner(bare) is owner
    rt.clear_reference_save(bare)
    assert rt.reference_save(bare) is None

    rt.set_file_busy(bare, True)
    assert isinstance(bare._material_runtime, MaterialRuntimeState)
    assert rt.file_busy(bare) is True

"""Optional word-note display corrections never enter a main card or an enrolment."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from kanamemory import card_quote_readings, content_pack, learning_content, material_review
from kanamemory import structured_lessons as lessons, structured_lessons_words as words
from kanamemory import ui_components as ui
from kanamemory.content_library_index import LazyMapping, LazyTable, LibraryIndexError, SharedMapping
from kanamemory.content_library_merge import EffectiveCatalogue
from kanamemory.content_library_rules import CORE_LIBRARY_ID
from kanamemory.lesson_notes import corrected_sections
from kanamemory.structured_lesson_ui import original_notes, teaching_block
from support.fake_ui import descendants

CID = "word:demo:river"
ITEM = dict(id=CID, revision="v1", family="word", title="川", reading="かわ", meaning="河流",
            instruction={"rule": "记住「川」的读法。", "steps": ["川（かわ）", "记住「川」的读法。"]})
PLAN = {"focus": "流动的河水", "blocks": [{"kind": "pattern", "label": "例", "text": "「長い川」"}]}


@pytest.fixture
def edit(monkeypatch):
    value = {"revision": "v1", "presentation_sha256": material_review.presentation_fingerprint(ITEM),
             "original_sha256": material_review.fingerprint(lessons.original_sections(ITEM)),
             "sections": [["用法", ["请留意「川」的读音。"]], ["步骤", ["川（かわ）"]]]}
    monkeypatch.setattr(words, "LESSONS", {CID: deepcopy(PLAN)})
    monkeypatch.setattr(words, "NOTES_ERRATA", {CID: value})
    monkeypatch.setattr(learning_content, "learning_item_view", lambda cid: deepcopy(ITEM))
    monkeypatch.setattr(content_pack, "effective_catalogue", lambda: EffectiveCatalogue(core_ids={CID}))
    return value


@pytest.mark.parametrize("on", [True, False])
def test_only_expanded_notes_change_with_matching_feedback_and_readings(edit, monkeypatch, on):
    from kanamemory import question_readings
    item = dict(deepcopy(ITEM), units=[], stage="intro", introduction_id="local")
    saved = deepcopy((item, edit))
    monkeypatch.setattr(question_readings, "course_words", lambda: {("川", "かわ"): {CID}})
    monkeypatch.setattr(card_quote_readings, "quotes_for", lambda cid, field: (
        {"川": [[0, 1, "かわ", "course", ["川", "かわ"]]]} if field == "notes.0.0" else None))
    notes = original_notes(ui, item, furigana=on, known_ids={CID})
    toggle = notes.children[0]
    toggle.on_press()
    texts = [n.text for n in descendants(notes) if getattr(n, "text", None)]
    assert ("请留意「川（かわ）」的读音。" if on else "请留意「川」的读音。") in texts
    assert texts.count("川（かわ）") == 1
    assert notes._feedback_fragment == {
        "kind": "original_notes", "target_id": CID, "expanded": True,
        "sections": [("用法", ["请留意「川」的读音。"]), ("步骤", ["川（かわ）"])]}
    toggle.on_press()
    assert not notes._feedback_fragment["expanded"]
    notes._feedback_fragment["sections"][0][1].clear()
    assert (item, edit) == saved
    assert lessons.original_sections(item) == [("用法", ["记住「川」的读法。"]), ("步骤", ["川（かわ）"])]


def test_review_compares_the_original_main_plan_and_exposes_no_mapping(edit, monkeypatch):
    main = dict(PLAN, focus="主卡修订")
    review = {"plans": {CID: {"before_sha256": material_review.fingerprint(PLAN), "replacement": main}}}
    monkeypatch.setattr(material_review, "_course_review", lambda: review)
    monkeypatch.setattr(lessons, "_sources", lambda: (words.LESSONS,))
    assert lessons.lesson_view(ITEM) == dict(main, format=lessons.FORMAT, version=lessons.VERSION, authored=True)
    other = dict(PLAN, focus="其他")
    assert material_review.reviewed_plan(CID, other) == other
    feedback = teaching_block(ui, ITEM, compact=True)._feedback_fragment
    assert feedback["plan"] == lessons.lesson_view(ITEM)
    monkeypatch.setattr(words, "NOTES_ERRATA", {})
    assert teaching_block(ui, ITEM, compact=True)._feedback_fragment == feedback
    assert words.LESSONS[CID] == PLAN


def test_no_metadata_retains_the_original_and_needs_no_catalogue(edit, monkeypatch):
    monkeypatch.setattr(words, "NOTES_ERRATA", {})
    monkeypatch.setattr(words, "LESSONS", {CID: dict(PLAN, notes_errata=edit)})
    monkeypatch.setattr(content_pack, "effective_catalogue", lambda: pytest.fail("no review needed"))
    source = lessons.original_sections(ITEM)
    assert corrected_sections(ITEM, source) is source


@pytest.mark.parametrize("change", [
    {"id": "word:other"}, {"content_id": "word:other"}, {"family": "grammar"}, {"revision": "v2"},
    {"title": "河"}, {"personal_revision": "local"}, {"personal_reading": {}}, {"ai_generated": True},
    {"imported": True}, {"local_edit": True}, {"source_ids": ["other"]}, {"unknown_origin": True},
])
def test_edited_or_unverified_item_retains_its_own_text(edit, change):
    source = lessons.original_sections(ITEM)
    assert corrected_sections(dict(ITEM, **change), source) is source


@pytest.mark.parametrize("change", [
    {"revision": "v2"}, {"presentation_sha256": "0" * 64}, {"original_sha256": "0" * 64},
    {"unknown": True}, {"sections": None}, {"sections": []},
    {"sections": [["用法", ["改「川」"]], ["步骤", ["川（がわ）"]]]},
    {"sections": [["用法", ["改「川」"]], ["步骤", ["别的（かわ）"]]]},
    {"sections": [["用法", ["改「川」"]], ["步骤", ["川（かわ）", "记住「川」的读法。"]]]},
    {"sections": [["辨别", ["改「川」"]], ["步骤", ["川（かわ）"]]]},
])
def test_invalid_record_never_partly_applies(edit, change):
    edit.update(change)
    source = lessons.original_sections(ITEM)
    assert corrected_sections(ITEM, source) is source


@pytest.mark.parametrize("text", [
    None, "  ", "改「河」", "「川」「川」", "改「川」（かわ）", "改「川」。川（かわ）", "「川」和「",
])
def test_quote_changes_and_malformed_lines_are_rejected(edit, text):
    edit["sections"][0][1][0] = text
    source = lessons.original_sections(ITEM)
    assert corrected_sections(ITEM, source) is source


@pytest.mark.parametrize("step", ["改用法", "河流", "旧用法"])
def test_no_repetition_of_a_rule_a_summary_or_the_displaced_original(edit, monkeypatch, step):
    item = dict(ITEM, instruction={"rule": "旧用法", "steps": ["说明", "旧用法"]})
    monkeypatch.setattr(learning_content, "learning_item_view", lambda cid: item)
    source = lessons.original_sections(item)
    edit.update(presentation_sha256=material_review.presentation_fingerprint(item),
                original_sha256=material_review.fingerprint(source),
                sections=[["用法", ["改用法"]], ["步骤", [step]]])
    assert corrected_sections(item, source) is source


@pytest.mark.parametrize("override", ["owner", "LESSONS", "NOTES_ERRATA"])
def test_extension_cannot_supply_or_replace_an_erratum(edit, monkeypatch, override):
    table = {} if override == "owner" else {override: SharedMapping({CID: edit})}
    catalogue = EffectiveCatalogue(library_ids=(CORE_LIBRARY_ID, "ext"), core_ids={CID},
        owners={CID: "ext"} if override == "owner" else {},
        payloads={"ext": {"structured_lessons_words": table}}, accepted_overrides={"ext"})
    monkeypatch.setattr(content_pack, "effective_catalogue", lambda: catalogue)
    source = lessons.original_sections(ITEM)
    assert corrected_sections(ITEM, source) is source


def test_only_the_requested_lazy_entry_is_read_and_unrelated_extensions_are_harmless(edit, monkeypatch):
    catalogue = EffectiveCatalogue(library_ids=(CORE_LIBRARY_ID, "ext"), core_ids={CID},
        payloads={"ext": {"structured_lessons_words": {"NOTES_ERRATA": {"word:other": {}}}}})
    monkeypatch.setattr(content_pack, "effective_catalogue", lambda: catalogue)
    row = LazyMapping(SimpleNamespace(shared=lambda _: edit), (0, 1, "hash"))
    reads = []

    def read(ref):
        reads.append(ref)
        return row

    table = LazyTable(SimpleNamespace(shared=read), {CID: 1, "word:other": 2})
    monkeypatch.setattr(words, "NOTES_ERRATA", table)
    monkeypatch.setattr(words, "LESSONS", SharedMapping({CID: SharedMapping(PLAN)}))
    source = lessons.original_sections(ITEM)
    assert corrected_sections(ITEM, source)[0][1] == edit["sections"][0][1]
    assert reads == [1]


@pytest.mark.parametrize("bad", [None, [], {CID: None}, {CID: []}, {CID: {"revision": "v1"}}])
def test_unrecognized_table_or_record_falls_back(edit, monkeypatch, bad):
    monkeypatch.setattr(words, "NOTES_ERRATA", bad)
    source = lessons.original_sections(ITEM)
    assert corrected_sections(ITEM, source) is source


def test_missing_plan_or_unreadable_lazy_record_keeps_original(edit, monkeypatch):
    def damaged(ref):
        raise LibraryIndexError("Unreadable slice")

    source = lessons.original_sections(ITEM)
    monkeypatch.setattr(words, "NOTES_ERRATA", LazyTable(SimpleNamespace(shared=damaged), {CID: 1}))
    assert corrected_sections(ITEM, source) is source
    monkeypatch.setattr(words, "NOTES_ERRATA", {CID: edit})
    monkeypatch.setattr(words, "LESSONS", {})
    assert corrected_sections(ITEM, source) is source

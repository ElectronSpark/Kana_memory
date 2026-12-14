"""C4 page-contract tests for kanamemory.materials.ui.pages (design 13, S7.3 A3/A4).

Constructs ONLY hand-written display models — no app, no store, no service.
Verifies the shared page-module contract (assert_page_module_holds_no_app_store_or_service)
and pure-import guards.
"""
from __future__ import annotations

import ast
import pathlib
from types import SimpleNamespace

import pytest

from kanamemory import ui_components as u
from kanamemory.materials.model import (
    AdmissionAbilityOption,
    AdmissionItemModel,
    AdmissionPageModel,
    CandidateFactsModel,
    EnrollmentAbilityOption,
    EnrollmentActionModel,
    EnrollmentPageModel,
    EnrollmentTargetModel,
    LessonRevisionModel,
    MaterialActionsModel,
    ReferenceCheckField,
    ReferenceClaimFormModel,
    ReferenceClaimRow,
    ReferenceSourceFormModel,
    ReferencesPageModel,
    SelectionPageModel,
    SelectionParagraph,
    SenseCandidateGroup,
    SenseOptionItem,
    SensesPageModel,
    ShareInboxItem,
    ShareInboxModel,
    StudyLessonModel,
)
from kanamemory.materials.ui import pages
from support.fake_ui import View, descendants, text_of
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory"


@pytest.fixture
def fake_ui(monkeypatch):
    def box(kind):
        def make(*children, **style):
            return View(*children, style=(kind, style))
        return make

    fake_toga = SimpleNamespace(
        Switch=lambda text="", value=False, on_change=None, **kw: View(
            text=text, value=value, on_change=on_change, **kw
        ),
        TextInput=lambda placeholder="", value="", on_change=None, **kw: View(
            placeholder=placeholder, value=value, on_change=on_change, **kw
        ),
        MultilineTextInput=lambda placeholder="", value="", on_change=None, **kw: View(
            placeholder=placeholder, value=value, on_change=on_change, **kw
        ),
    )
    monkeypatch.setattr(u, "toga", fake_toga)
    monkeypatch.setattr(u, "Pack", lambda **style: style)
    monkeypatch.setattr(u, "label", lambda text, **style: View(text=text, style=("label", style)))
    monkeypatch.setattr(u, "button", lambda text, handler, **style: View(text=text, on_press=handler, style=("button", style)))
    monkeypatch.setattr(u, "speaker_button", lambda handler, **style: View(text="🔊", on_press=handler, style=("speaker", style)))
    monkeypatch.setattr(u, "switch", lambda text, value=False, on_change=None, **style: View(text=text, value=value, on_change=on_change, enabled=True, style=("switch", style)))
    monkeypatch.setattr(u, "selection", lambda items, value=None, on_change=None, **style: View(items=list(items), value=value, on_change=on_change, style=("selection", style)))
    monkeypatch.setattr(u, "row", box("row"))
    monkeypatch.setattr(u, "col", box("col"))


def _imported_names(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text("utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            prefix = "." * node.level + (node.module or "")
            names.add(prefix)
            for alias in node.names:
                names.add(f"{prefix}.{alias.name}")
    return names


def _click_in(widgets: list, caption: str) -> None:
    root = View(*widgets)
    for node in descendants(root):
        if getattr(node, "text", None) == caption and callable(getattr(node, "on_press", None)):
            node.on_press(node)
            return
    raise AssertionError(f"button {caption!r} not found in {text_of(root)!r}")


def test_local_reader_keeps_help_optional_hides_context_and_disarms_old_actions(fake_ui):
    from kanamemory.materials.model import ReaderLine, ReaderPage

    model = ReaderPage((ReaderLine(0, 3, "学校。", "学校。", ("学校",)),
                        ReaderLine(3, 6, "先生。", "先生。", ("先生",))), 0)
    calls = []
    live = True
    widgets = pages.build_reader_page(
        model, active=lambda: live, on_back=lambda w: calls.append("back"), on_mark=calls.append,
        on_speak=calls.append, on_lookup=lambda term: [(term, "がっこう", "学校释义")])
    root = View(*widgets)
    old = next(n for n in descendants(root) if getattr(n, "text", "") == "听这一句")
    assert "学校。" in text_of(root) and "先生。" not in text_of(root)
    _click_in(widgets, "本地词典")
    _click_in(widgets, "学校")
    assert "学校释义" in text_of(root)
    _click_in(widgets, "隐藏原文")
    assert "学校。" not in text_of(root) and "学校释义" not in text_of(root)
    _click_in(widgets, "下一句")
    assert "先生。" not in text_of(root)
    old.on_press(old)
    _click_in(widgets, "听这一句")
    _click_in(widgets, "看原文")
    _click_in(widgets, "记住位置")
    _click_in(widgets, "上下文与选句")
    assert "学校。" in text_of(root)
    assert calls == ["先生。", 3]
    live = False
    _click_in(widgets, "听这一句")
    _click_in(widgets, "返回原稿")
    assert calls == ["先生。", 3]


def test_listening_first_keeps_silent_lines_hidden_and_stops_audio_on_navigation(fake_ui):
    from kanamemory.materials.model import ReaderLine, ReaderPage

    model = ReaderPage((ReaderLine(0, 3, "学校。", "学校。", ("学校",)),
                        ReaderLine(3, 6, "秘密。", "", ("秘密",))), 0)
    calls = []
    widgets = pages.build_reader_page(
        model, active=lambda: True, on_back=lambda w: calls.append("back"), on_mark=None,
        on_speak=calls.append, on_lookup=None, listen_first=True, on_stop=lambda: calls.append("stop"))
    root = View(*widgets)
    old = next(n for n in descendants(root) if getattr(n, "text", "") == "听这一句")
    assert not calls and "学校。" not in text_of(root)
    _click_in(widgets, "听这一句")
    _click_in(widgets, "下一句")
    old.on_press(old)
    assert calls == ["学校。", "stop"]
    assert "秘密。" not in text_of(root) and "听这一句" not in text_of(root)
    assert "暂时无法朗读" in text_of(root)
    _click_in(widgets, "看原文")
    assert "秘密。" in text_of(root)
    _click_in(widgets, "上一句")
    assert "学校。" not in text_of(root)
    _click_in(widgets, "听这一句")
    _click_in(widgets, "返回学习库")
    assert calls == ["学校。", "stop", "学校。", "stop", "back"]


def test_reader_lookup_summary_counts_completed_searches_and_can_return_blind(fake_ui):
    from kanamemory.materials.model import ReaderLine, ReaderPage

    model = ReaderPage((ReaderLine(0, 3, "学校。", "学校。", ("学校",)),
                        ReaderLine(3, 6, "先生。", "先生。", ("先生",))), 0)
    calls = []

    def lookup(term):
        if not term:
            raise ValueError("先选一个词")
        return ((term, "せんせい", "老师"),) if term == "先生" else ()

    def open_session():
        return pages.build_reader_page(model, active=lambda: True, on_back=None, on_mark=calls.append,
                                       on_speak=calls.append, on_lookup=lookup, listen_first=True)

    widgets = open_session()
    root = View(*widgets)
    for caption in ("看原文", "本地词典", "查词"):
        _click_in(widgets, caption)
    assert "先选一个词" in text_of(root) and "本次查词" not in text_of(root)
    _click_in(widgets, "学校")
    _click_in(widgets, "本次查词 1 次")
    old = next(n for n in descendants(root) if getattr(n, "text", "") == "回到第 1 句 · 查词 1 次")
    _click_in(widgets, "收起查词记录")
    old.on_press(old)
    assert "学校。" in text_of(root)
    for caption in ("下一句", "看原文", "本地词典", "先生", "查词", "本次查词 3 次"):
        _click_in(widgets, caption)
    assert "涉及 2 句，未查到 1 次" in text_of(root)
    _click_in(widgets, "回到第 1 句 · 查词 1 次")
    old.on_press(old)
    assert "第 1 / 2 句" in text_of(root) and "学校。" not in text_of(root) and "老师" not in text_of(root)
    assert "本次查词 3 次" in text_of(root) and not calls
    assert "本次查词" not in text_of(View(*open_session()))


def test_lookup_summary_only_retains_numbers_and_limits_return_buttons():
    from kanamemory.materials.model import ReaderLookups

    lookups = ReaderLookups()
    for pos in (3, 1, 4, 1, 4, 4, 2):
        lookups.record(pos, found=pos != 3)
    assert vars(lookups) == {"counts": {1: 2, 2: 1, 3: 1, 4: 3}, "empty": 1}
    assert lookups.frequent() == [4, 1, 2]


def test_reader_dictionary_picks_without_typing_and_keeps_original_voicing_marks(fake_ui):
    from kanamemory.material_input import reader_units
    from kanamemory.materials.model import ReaderLine, ReaderPage

    s = "あいうえおかきくけこさ食べる。"
    model = ReaderPage((ReaderLine(0, len(s), s, s, (), reader_units(s)),), 0)
    calls = []
    widgets = pages.build_reader_page(
        model, active=lambda: True, on_back=None, on_mark=None, on_speak=lambda _: None,
        on_lookup=lambda term: calls.append(term) or [])
    for action in ("本地词典", "从原句选词", "后一段", "前一段"):
        _click_in(widgets, action)
    old = next(n for n in descendants(View(*widgets)) if getattr(n, "text", "") == "あ")
    _click_in(widgets, "食")
    old.on_press(old)
    assert not calls
    _click_in(widgets, "る")
    assert calls == ["食べる"]
    for action in ("从原句选词", "食", "重选", "食", "食"):
        _click_in(widgets, action)
    assert calls[-1] == "食"
    _click_in(widgets, "隐藏原文")
    assert "从原句选词" not in text_of(View(*widgets))


def test_exact_sentence_aids_never_show_whole_translation_before_request(fake_ui):
    from kanamemory.materials.model import ReaderLine, ReaderPage, ReaderSupport

    aid = ReaderSupport((("駅", ("读音 えき",)),), "えきです。", "这是车站。", "车站 是。", (("駅", "えき"),))
    lookups = []
    model = ReaderPage((ReaderLine(0, 4, "駅です。", "駅です。", ()),
                        ReaderLine(4, 8, "猫です。", "猫です。", ())), 0)
    widgets = pages.build_reader_page(
        model, active=lambda: True, on_mark=None, on_back=None, on_speak=lambda _: None, on_lookup=None,
        on_support=lambda s: lookups.append(s) or (aid if s == "駅です。" else None))
    root = View(*widgets)
    assert not lookups
    _click_in(widgets, "查本地例句讲解")
    assert lookups == ["駅です。"] and "读音 えき" in text_of(root)
    assert aid.reading not in text_of(root) and aid.translation not in text_of(root)
    _click_in(widgets, "句中读音")
    assert "駅　えき" in text_of(root) and aid.translation not in text_of(root)
    _click_in(widgets, "整句译文")
    assert aid.translation in text_of(root) and aid.order not in text_of(root)
    _click_in(widgets, "收起整句译文")
    assert aid.translation not in text_of(root)
    _click_in(widgets, "隐藏原文")
    assert "查本地例句讲解" not in text_of(root) and "车站" not in text_of(root)
    _click_in(widgets, "下一句")
    _click_in(widgets, "看原文")
    _click_in(widgets, "查本地例句讲解")
    assert "没有这句" in text_of(root) and "整句译文" not in text_of(root)


def test_review_only_reveals_selected_word_after_press_and_inert_old_buttons(fake_ui):
    from kanamemory.materials.model import ClipCard, ReaderPage
    from kanamemory.materials.clips import Clip

    clip = Clip("a" * 64, 0, "駅", "えき", "车站", "2026-01-02")
    calls = []
    actions = pages.ClipActions(lambda: (ClipCard(clip, True, "えき", None),),
                                None, lambda item, action: calls.append(action), None)
    widgets = pages.build_reader_page(ReaderPage((), 0), active=lambda: True, on_mark=None,
                                      on_speak=calls.append, on_lookup=None, on_back=None,
                                      clips=actions, review=True)
    root = View(*widgets)
    assert "駅" not in text_of(root) and "车站" not in text_of(root)
    _click_in(widgets, "听摘录")
    _click_in(widgets, "看摘录")
    assert "车站" in text_of(root)
    old = next(n for n in descendants(root) if getattr(n, "text", "") == "移出摘录")
    _click_in(widgets, "跳过这条")
    old.on_press(old)
    assert calls == ["えき"]


@pytest.mark.parametrize("audio", [True, False])
def test_word_review_can_recall_from_form_without_speech_or_a_grade(fake_ui, audio):
    from kanamemory.materials.model import ClipCard, ReaderPage
    from kanamemory.materials.clips import Clip

    clip = Clip("a" * 64, 0, "駅", "えき", "车站", "2026-01-02")
    calls = []
    actions = pages.ClipActions(lambda: (ClipCard(clip, True, "えき", None),),
                                None, lambda item, action: calls.append(action), None)
    widgets = pages.build_reader_page(ReaderPage((), 0), active=lambda: True, on_mark=None,
                                      on_speak=calls.append if audio else None, on_lookup=None,
                                      on_back=None, clips=actions, review=True)
    root = View(*widgets)
    if audio:
        _click_in(widgets, "先看词形")
    assert "駅" in text_of(root) and "えき" not in text_of(root) and "车站" not in text_of(root)
    assert "听摘录" not in text_of(root)
    _click_in(widgets, "核对读音和词义")
    assert "えき" in text_of(root) and "车站" in text_of(root)
    assert not calls


def test_clip_reveal_and_context_return_track_the_item_not_the_head_of_the_queue(fake_ui):
    from kanamemory.materials.clips import Clip
    from kanamemory.materials.model import ClipCard, ReaderLine, ReaderPage

    first = Clip("a" * 64, 0, "駅", "えき", "车站", "2026-01-02")
    other = Clip("a" * 64, 4, "猫", "ねこ", "小猫", "2026-01-01")
    cards = [ClipCard(first, False, "えき", 0)]
    actions = pages.ClipActions(lambda: tuple(cards), None, None, None)
    model = ReaderPage((ReaderLine(0, 4, "駅です。", "", ()),), 0)
    widgets = pages.build_reader_page(model, active=lambda: True, on_mark=None, on_back=None,
                                      on_lookup=None, on_speak=lambda _: None, clips=actions, review=True)
    root = View(*widgets)
    _click_in(widgets, "查看全部摘录")
    cards.insert(0, ClipCard(other, True, "ねこ", None))
    _click_in(widgets, "先看词形")
    assert "駅" in text_of(root) and "猫" not in text_of(root)
    _click_in(widgets, "核对读音和词义")
    assert "车站" in text_of(root) and "小猫" not in text_of(root)
    _click_in(widgets, "回到原句")
    _click_in(widgets, "回到这条摘录")
    assert "只练到期" in text_of(root) and "车站" in text_of(root)
    _click_in(widgets, "回到原句")
    cards.pop()
    _click_in(widgets, "回到这条摘录")
    assert "已变化" in text_of(root) and "小猫" not in text_of(root)
    _click_in(widgets, "重新打开摘录")
    assert "小猫" not in text_of(root)
    _click_in(widgets, "看摘录")
    assert "小猫" in text_of(root)


def test_word_speech_stale_results_and_undo_buttons(fake_ui):
    from kanamemory.materials.model import ReaderLine, ReaderPage

    model = ReaderPage((ReaderLine(0, 3, "駅前。", "駅前。", ("駅", "前")),), 0)
    calls = []
    actions = pages.ClipActions(None, lambda line, word: calls.append(word[0]) or True,
                                None, lambda: calls.append("undo"))
    widgets = pages.build_reader_page(
        model, active=lambda: True, on_mark=None, on_back=None, on_speak=calls.append, clips=actions,
        on_lookup=lambda term: [(term, "えき" if term == "駅" else "まえ／ぜん", "")])
    root = View(*widgets)

    def find(label):
        return next(n for n in descendants(root) if getattr(n, "text", "") == label)

    for action in ("本地词典", "駅", "听读音", "摘录这个词"):
        _click_in(widgets, action)
    old = [find(t) for t in ("听读音", "摘录这个词", "撤销加入")]
    _click_in(widgets, "前")
    assert "听读音" not in text_of(root)
    _click_in(widgets, "摘录这个词")
    for w in old:
        w.on_press(w)
    assert calls == ["えき", "駅", "前"]
    _click_in(widgets, "撤销加入")
    assert calls[-1] == "undo"


def test_materials_ui_modules_are_c4_pure():
    assert_page_module_holds_no_app_store_or_service(APP_ROOT / "materials" / "ui" / "pages.py")
    forbidden = {
        "app",
        "domain",
        "learning_store",
        "sqlite3",
        "service",
        "material_runtime",
        "material_study",
        "material_reference",
        "material_share",
        "material_senses",
        "material_admission",
    }
    for rel in ("materials/ui/__init__.py", "materials/ui/pages.py"):
        imports = _imported_names(APP_ROOT / rel)
        for name in imports:
            assert not (set(name.split(".")) & forbidden), f"{rel} must not import {name}"


def test_share_inbox_and_selection_pages_render_and_dispatch(fake_ui):
    events = []
    inbox = ShareInboxModel(
        sync_error=True,
        items=(ShareInboxItem(identity="s1", preview="今日は晴れ", action_label="编辑并解析"),),
        offset=12,
        total=30,
        has_prev=True,
        has_next=True,
    )
    widgets = pages.build_share_inbox_page(
        inbox,
        on_open=lambda sid: events.append(("open", sid)),
        on_discard=lambda sid: events.append(("discard", sid)),
        on_page=lambda off: events.append(("page", off)),
        on_refresh=lambda w: events.append(("refresh",)),
        on_back=lambda w: events.append(("back",)),
    )
    rendered = text_of(View(*widgets))
    assert "部分系统分享尚未取回" in rendered and "今日は晴れ" in rendered
    _click_in(widgets, "编辑并解析")
    _click_in(widgets, "舍弃草稿")
    _click_in(widgets, "上一页")
    _click_in(widgets, "下一页")
    assert events == [("open", "s1"), ("discard", "s1"), ("page", 0), ("page", 24)]

    sel_model = SelectionPageModel(
        paragraphs=(SelectionParagraph(text="第一段。", start=0, end=4, checked=True),)
    )
    sel_widgets, controls, status = pages.build_selection_page(
        sel_model,
        on_apply_selected=lambda: events.append(("selected",)),
        on_apply_full=lambda: events.append(("full",)),
    )
    assert len(controls) == 1 and controls[0][0].value is True and status.text == ""
    _click_in(sel_widgets, "使用所选段落")
    _click_in(sel_widgets, "使用全文")
    assert events[-2:] == [("selected",), ("full",)]


def test_study_enrollment_admission_and_actions_pages(fake_ui):
    events = []
    enroll_widgets = pages.build_enrollment_action_widgets(
        EnrollmentActionModel(kind="retain", proposal_id="p9"),
        on_enroll=lambda: events.append("enroll"),
        on_retain=lambda pid: events.append(("retain", pid)),
        on_admission=lambda: events.append("admission"),
    )
    _click_in(enroll_widgets, "选择保留材料")
    assert events == [("retain", "p9")]

    action_widgets = pages.build_material_actions_widgets(
        MaterialActionsModel(
            show_sense_button=True,
            has_study_or_check=True,
            check_count=2,
            check_label="先检查，再决定",
            has_targets=True,
            study_label="先看讲解",
            extension_count=1,
            extra_check_count=3,
        ),
        enrollment_widgets=[],
        on_senses=lambda: events.append("senses"),
        on_pretest=lambda: events.append("pretest"),
        on_study=lambda: events.append("study"),
        on_extend=lambda: events.append("extend"),
        on_pretest_added=lambda: events.append("added"),
    )
    _click_in(action_widgets, "选择对应词义")
    _click_in(action_widgets, "先看讲解")
    _click_in(action_widgets, "追加新核实内容（1 项）")
    _click_in(action_widgets, "只检查新增内容（3 项）")
    assert events[1:] == ["senses", "study", "extend", "added"]

    lesson_widgets = pages.build_study_lesson_page(
        StudyLessonModel(
            progress_text="1/3",
            feedback_fragment={"kind": "material_prelearn", "target_id": "t1"},
            dictionary_only=True,
            title="学校",
            reading="がっこう",
            meaning="学校",
            show_dictionary_note=True,
        ),
        on_speak=lambda text: events.append(("speak", text)),
        on_advance=lambda: events.append("advance"),
        on_later=lambda: events.append("later"),
    )
    assert lesson_widgets[0]._feedback_fragment == {"kind": "material_prelearn", "target_id": "t1"}
    _click_in(lesson_widgets, "🔊")
    _click_in(lesson_widgets, "继续")
    assert events[-2:] == [("speak", "がっこう"), "advance"]

    facts = pages.build_candidate_facts_page(
        CandidateFactsModel(title="学校", meaning="学校", reading="がっこう"),
        on_speak=lambda: events.append("fact_speak"),
        on_back=lambda: events.append("fact_back"),
    )
    _click_in(facts, "🔊")
    _click_in(facts, "回到材料")
    assert events[-2:] == ["fact_speak", "fact_back"]

    rev = pages.build_lesson_revision_page(
        LessonRevisionModel(title="学校"),
        on_refresh=lambda: events.append("rev_refresh"),
        on_later=lambda: events.append("rev_later"),
    )
    _click_in(rev, "使用已核实的新讲解")
    assert events[-1] == "rev_refresh"

    adm_widgets, adm_controls, _status, _confirm = pages.build_admission_page(
        AdmissionPageModel(
            items=(
                AdmissionItemModel(
                    candidate_id="c1",
                    title="学校",
                    meaning="学校",
                    abilities=(AdmissionAbilityOption(ability="understanding", label="词义"),),
                    waiting_text="读音暂不加入",
                ),
            )
        ),
        on_toggle=lambda w: events.append("toggle"),
        on_confirm=lambda: events.append("adm_confirm"),
        on_cancel=lambda: events.append("adm_cancel"),
    )
    assert "c1" in adm_controls and "读音暂不加入" in text_of(View(*adm_widgets))
    _click_in(adm_widgets, "加入并继续学习")
    assert events[-1] == "adm_confirm"

    enr_widgets, enr_controls, _estatus = pages.build_enrollment_page(
        EnrollmentPageModel(
            message="将加入 1 项。",
            items=(
                EnrollmentTargetModel(
                    target_id="w1",
                    title="学校",
                    text_role="study",
                    abilities=(EnrollmentAbilityOption(ability="understanding", label="理解", checked=True, enabled=True),),
                ),
            ),
            confirm_label="加入并继续学习",
        ),
        on_confirm=lambda: events.append("enr_confirm"),
        on_cancel=lambda: events.append("enr_cancel"),
    )
    assert enr_controls["w1"]["understanding"].enabled is True
    _click_in(enr_widgets, "加入并继续学习")
    assert events[-1] == "enr_confirm"


def test_senses_references_and_claim_form_pages(fake_ui):
    events = []
    sense_widgets, _status = pages.build_senses_page(
        SensesPageModel(
            groups=(
                SenseCandidateGroup(
                    row_index=0,
                    title="橋",
                    meaning="桥",
                    options=(SenseOptionItem(source_id="src1", caption="1. はし · 桥"),),
                ),
            )
        ),
        on_choose=lambda idx, sid: events.append(("choose", idx, sid)),
        on_cancel=lambda: events.append("cancel"),
    )
    _click_in(sense_widgets, "1. はし · 桥")
    assert events == [("choose", 0, "src1")]

    ref_widgets = pages.build_references_page(
        ReferencesPageModel(
            show_sense_button=True,
            source_count_text="1 份参考 · 逐项核对后才用于学习",
            rows=(ReferenceClaimRow(claim_id="cl1", caption="○ 学校 · 词义"),),
            offset=0,
            has_prev=False,
            has_next=False,
        ),
        on_senses=lambda: events.append("senses"),
        on_add_source=lambda: events.append("add"),
        on_open_claim=lambda cid: events.append(("claim", cid)),
        on_page=lambda off: events.append(("page", off)),
        on_back=lambda: events.append("back"),
    )
    _click_in(ref_widgets, "○ 学校 · 词义")
    assert events[-1] == ("claim", "cl1")

    src_widgets, src_controls = pages.build_reference_source_page(
        ReferenceSourceFormModel(label="辞典", locator="p.1", text="摘录"),
        on_change=lambda w: events.append("src_change"),
        on_save=lambda: events.append("src_save"),
        on_save_draft=lambda: events.append("src_draft"),
        on_back=lambda: events.append("src_back"),
    )
    src_controls.label.on_change(src_controls.label)
    _click_in(src_widgets, "保存参考")
    assert events[-2:] == ["src_change", "src_save"]

    claim_widgets, claim_controls = pages.build_reference_claim_page(
        ReferenceClaimFormModel(
            facet_label="词义",
            claim_value_text="学校",
            source_labels=("请选择参考", "1. 辞典"),
            source_texts=("原文摘录",),
            initial_source_index=-1,
            initial_reference_text="",
            initial_excerpt="",
            initial_state_label="仍待核实",
            initial_reason="",
            initial_comparison="",
            check_fields=(ReferenceCheckField(key="c1", label="核对项", value=""),),
            model_note="复核说明",
            stale_draft_notice=None,
        ),
        on_change=lambda w: events.append("claim_change"),
        on_save=lambda: events.append("claim_save"),
        on_back=lambda: events.append("claim_back"),
    )
    claim_controls.source.value = "1. 辞典"
    claim_controls.source.on_change(claim_controls.source)
    assert claim_controls.reference_text.text == "原文摘录"
    _click_in(claim_widgets, "保存本项核据")
    assert events[-2:] == ["claim_change", "claim_save"]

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


@pytest.mark.parametrize("narrow", [True, False])
def test_guided_passage_disclosure_transfer_and_disarmed_actions(fake_ui, monkeypatch, narrow):
    from kanamemory.materials.model import ReaderLine, ReaderPage, ReadingGuide
    monkeypatch.setattr(u, "narrow_controls", lambda: narrow)
    def story(value):
        return ReaderPage((ReaderLine(0, len(value), value, value, ()),), 0)
    guide = ReadingGuide("lesson", "试读", story("本です。"), story("雨です。"), "ほんです", "是书。",
                         "本です", ("修饰说明",), ("省略说明",), (("です", "礼貌说法"),), "作者", "许可")
    calls = []
    widgets = pages.build_guide_page(guide, active=lambda: True, on_back=lambda _: calls.append("back"),
                                     on_speak=calls.append, on_stop=lambda: calls.append("stop"), on_lookup=lambda _: ())
    def press(text):
        _click_in(widgets, text)
    panel, = widgets
    assert "本です。" in text_of(panel) and "是书。" not in text_of(panel)
    old = next(n for n in descendants(panel) if getattr(n, "text", "") == "听全文")
    press("听全文")
    press("看主句")
    assert old in descendants(panel)
    press("修饰与省略")
    assert "省略说明" in text_of(panel) and "修饰说明" in text_of(panel)
    press("相关语法")
    assert "礼貌说法" in text_of(panel) and "省略说明" not in text_of(panel)
    press("看译文")
    assert "是书。" in text_of(panel) and "雨です。" not in text_of(panel)
    press("理解了")
    assert "用过提示" in text_of(panel)
    press("换一句试试")
    old.on_press(old)
    assert calls == ["本です。", "stop"]
    assert "雨です。" in text_of(panel) and "本です。" not in text_of(panel)
    assert "看译文" not in text_of(panel) and "用过提示" not in text_of(panel)
    press("理解了")
    assert "用过提示" not in text_of(panel)
    press("逐句读与查词")
    assert "记住位置" not in text_of(panel) and "摘录原句" not in text_of(panel)
    press("返回短篇")
    press("回看原文")
    assert "用过提示" in text_of(panel) and "是书。" not in text_of(panel)
    press("返回选读")
    assert calls[-1] == "back"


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


def test_subtitle_time_picker_keeps_all_dialogue_hidden_until_reveal(fake_ui):
    from kanamemory.materials.model import ReaderLine, ReaderPage
    model = ReaderPage((ReaderLine(40, 43, "学校。", "学校。", (), timestamp="00:10.000"),
                        ReaderLine(90, 93, "秘密。", "秘密。", (), timestamp="00:25.000")), 0)
    calls = []
    widgets = pages.build_reader_page(model, active=lambda: True, on_back=lambda _: None,
                                      on_mark=calls.append, on_speak=calls.append,
                                      on_lookup=None, listen_first=True)
    root = View(*widgets)
    _click_in(widgets, "按时间选句")
    picker = next(w for w in descendants(root) if getattr(w, "items", None))
    assert picker.items == ["1　00:10.000", "2　00:25.000"]
    picker.value = picker.items[1]
    _click_in(widgets, "读这一句")
    assert "00:25.000" in text_of(root)
    assert "学校" not in text_of(root) and "秘密" not in text_of(root)
    _click_in(widgets, "听这一句")
    _click_in(widgets, "记住位置")
    assert calls == ["秘密。", 90]
    _click_in(widgets, "看原文")
    _click_in(widgets, "上下文与选句")
    assert "学校。" in text_of(root) and "秘密。" in text_of(root)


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


def test_listen_later_replays_only_marked_lines_and_returns_blind_without_writing(fake_ui):
    from kanamemory.materials.model import ReaderLine, ReaderPage

    model = ReaderPage((ReaderLine(0, 3, "学校。", "学校。", ("学校",)),
                        ReaderLine(3, 6, "静か。", "", ()),
                        ReaderLine(6, 9, "先生。", "先生。", ("先生",))), 2)
    calls = []
    widgets = pages.build_reader_page(model, active=lambda: True, on_back=lambda w: calls.append("back"),
        on_mark=lambda *_: pytest.fail("bookmark write"), on_speak=calls.append,
        on_stop=lambda: calls.append("stop"), on_lookup=None, listen_first=True)
    root = View(*widgets)

    def click(text):
        node = next(n for n in descendants(root) if getattr(n, "text", None) == text)
        node.on_press(node)
        return node

    click("听这一句")
    old = click("稍后复听")
    old.on_press(old)
    assert calls == ["先生。"] and "只复听 1 句" in text_of(root)
    click("上一句")
    assert calls == ["先生。", "stop"] and "稍后复听" not in text_of(root)
    click("上一句")
    click("稍后复听")
    click("取消复听")
    click("稍后复听")
    click("下一句")
    click("只复听 2 句")
    assert "复听 1 / 2 · 原稿第 1 句" in text_of(root) and "学校。" not in text_of(root)
    stale = click("听这一句")
    click("看原文")
    assert "学校。" in text_of(root)
    click("下一条复听")
    stale.on_press(stale)
    assert "先生。" not in text_of(root) and "学校。" not in text_of(root)
    click("听这一句")
    click("回到原稿第 2 句")
    assert "静か。" not in text_of(root) and "第 2 / 3 句" in text_of(root)
    click("只复听 2 句")
    drop = click("移出复听")
    drop.on_press(drop)
    assert "复听 1 / 1 · 原稿第 3 句" in text_of(root)
    click("移出复听")
    assert "第 2 / 3 句" in text_of(root) and "复听" not in text_of(root)
    click("下一句")
    click("稍后复听")
    click("只复听 1 句")
    last = click("听这一句")
    click("返回学习库")
    last.on_press(last)
    assert calls == ["先生。", "stop", "学校。", "stop", "先生。", "stop", "先生。", "stop", "back"]


@pytest.mark.parametrize("listen_first", [False, True])
def test_reader_retell_is_optional_per_line_blind_and_only_for_one_visit(fake_ui, listen_first):
    from kanamemory.materials.model import ReaderLine, ReaderPage

    model = ReaderPage((ReaderLine(0, 3, "学校。", "学校。", ("学校",)),
                        ReaderLine(3, 6, "先生。", "先生。", ("先生",))), 0)
    calls = []

    def session():
        return pages.build_reader_page(model, active=lambda: True, on_back=lambda _: calls.append("back"),
                                       on_mark=calls.append, on_speak=calls.append if listen_first else None,
                                       on_stop=lambda: calls.append("stop"), on_lookup=lambda _: (),
                                       listen_first=listen_first)

    widgets = session()
    root = View(*widgets)

    def click(caption):
        _click_in(widgets, caption)

    if listen_first:
        assert "试着复述" not in text_of(root)
        click("听这一句")
        click("看原文")
    click("试着复述")
    assert "学校" not in text_of(root) and "说清了" not in text_of(root)
    click("返回这句")
    assert "本次自评" not in text_of(root)
    click("试着复述")
    click("对照原句")
    assert "学校。" in text_of(root)
    stale = next(v for v in descendants(root) if getattr(v, "text", "") == "说清了")
    click("还不确定")
    stale.on_press(stale)
    assert "1 句中说清了 0 句，查过词 0 句" in text_of(root)
    click("本地词典")
    click("学校")
    click("查词")
    assert "查过词 1 句" in text_of(root)
    click("下一句")
    if listen_first:
        assert "本次自评" not in text_of(root) and "先生" not in text_of(root)
        click("看原文")
    click("试着复述")
    click("对照原句")
    click("说清了")
    assert "2 句中说清了 1 句，查过词 1 句" in text_of(root)
    click("回看没说清的第 1 句")
    if listen_first:
        assert "学校" not in text_of(root)
        click("看原文")
    click("再复述一次")
    click("对照原句")
    click("说清了")
    assert "2 句中说清了 2 句" in text_of(root)
    click("再复述一次")
    click("清除这句自评")
    assert "1 句中说清了 1 句，查过词 0 句" in text_of(root)
    click("返回学习库" if listen_first else "返回原稿")
    assert calls == (["学校。", "stop", "back"] if listen_first else ["back"])
    assert "本次自评" not in text_of(View(*session()))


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


def test_local_parse_keeps_exact_spans_hides_all_other_cues_and_never_records_them(fake_ui):
    from kanamemory.material_input import reader_units
    from kanamemory.materials.model import ReaderLine, ReaderPage

    lines = ("何を食べた？", "昨日買ったパンを昨日食べた。", "どうだった？")
    model = ReaderPage(tuple(ReaderLine(i, i + len(s), s, s, (), reader_units(s))
                             for i, s in enumerate(lines)), 1)
    calls = []
    widgets = pages.build_reader_page(model, active=lambda: True, on_back=None, on_mark=calls.append,
                                      on_speak=calls.append, on_lookup=calls.append, listen_first=True)
    root = View(*widgets)
    assert "自己拆句" not in text_of(root)
    for caption in ("看原文", "自己拆句", "选主句", "日", "取消选取",
                    "选主句", "食", "た", "选修饰语", "昨", "た"):
        _click_in(widgets, caption)
    assert "【食べた】" in text_of(root) and "【昨日買った】パン" in text_of(root)
    assert lines[0] not in text_of(root)
    _click_in(widgets, "看上下句找省略")
    assert lines[0] in text_of(root) and lines[2] in text_of(root)
    stale = next(n for n in descendants(root) if getattr(n, "text", "") == "收起上下句")
    _click_in(widgets, "遮住修饰语")
    stale.on_press(stale)
    assert "＿＿パンを昨日食べた。" in text_of(root)
    assert "買" not in text_of(root) and lines[0] not in text_of(root)
    _click_in(widgets, "核对修饰语")
    _click_in(widgets, "遮住主句")
    assert "食" not in text_of(root)
    _click_in(widgets, "结束拆句")
    assert lines[1] in text_of(root) and "【" not in text_of(root)
    assert not calls


def test_rebuild_own_clause_then_modifier_and_transfer_without_moving_or_saving(fake_ui):
    from kanamemory.material_input import reader_units
    from kanamemory.materials.model import ReaderLine, ReaderPage
    from kanamemory.materials.clips import matching_lines

    lines = ("昨日買ったパンを食べた。", "朝ごはんを食べた。")
    model = ReaderPage(tuple(ReaderLine(i, i + len(s), s, s, (), reader_units(s))
                             for i, s in enumerate(lines)), 0)
    writes, speech = [], []
    widgets = pages.build_reader_page(model, active=lambda: True, on_back=None, on_mark=writes.append,
                                      on_speak=speech.append, on_lookup=writes.append, on_matching_lines=matching_lines)
    root = View(*widgets)

    def press(*titles):
        for title in titles:
            _click_in(widgets, title)

    press("自己拆句", "选主句", "食", "た", "选修饰语", "食", "た")
    assert "两处有重叠" in text_of(root) and "分两步还原原句" not in text_of(root)
    press("重选修饰语", "昨", "た", "分两步还原原句")
    assert "〔修饰语〕パンを〔主句〕。" in text_of(root) and "買" not in text_of(root)
    stale = next(v for v in descendants(root) if v.text == "听完整句")
    press("核对主句")
    assert "〔修饰语〕パンを【食べた】。" in text_of(root)
    stale.on_press(stale)
    press("核对修饰语", "听完整句")
    assert "【昨日買った】パンを【食べた】。" in text_of(root) and speech == [lines[0]]
    press("再还原一次", "回到拆句", "换句回想主句片段 · 1 句")
    assert "朝ごはんを＿＿。" in text_of(root) and "食" not in text_of(root)
    press("核对原句")
    assert all(line in text_of(root) for line in lines)
    press("回到拆句")
    assert "分两步还原原句" in text_of(root) and not writes


def test_reader_can_compare_an_unlisted_phrase_and_return_without_persisting_or_counting_twice(fake_ui):
    from kanamemory.material_input import reader_units
    from kanamemory.materials.model import ReaderLine, ReaderPage
    from kanamemory.materials.clips import matching_lines

    texts = ("学校に行く。", "学校から学校まで。", "駅に行く。", "昔の学校。")
    model = ReaderPage(tuple(ReaderLine(i, i + len(s), s, s, ("学校",), reader_units(s))
                             for i, s in enumerate(texts)), 0)
    calls = []
    widgets = pages.build_reader_page(model, active=lambda: True, on_back=None, on_mark=calls.append,
                                      on_speak=calls.append, on_stop=lambda: calls.append("stop"),
                                      on_lookup=lambda term: calls.append(term) or (), on_matching_lines=matching_lines)
    root = View(*widgets)
    for label in ("本地词典", "学校", "在另 2 句里回想"):
        _click_in(widgets, label)
    assert "＿＿から＿＿まで。" in text_of(root) and "学校" not in text_of(root)
    old = next(n for n in descendants(root) if getattr(n, "text", "") == "核对原句")
    _click_in(widgets, "听整句")
    _click_in(widgets, "后一处")
    old.on_press(old)
    assert "昔の＿＿。" in text_of(root) and "学校" not in text_of(root)
    _click_in(widgets, "核对原句")
    assert texts[0] in text_of(root) and texts[3] in text_of(root)
    _click_in(widgets, "回到查词结果")
    assert "本次查词 1 次" in text_of(root) and "没查到" in text_of(root)
    for label in ("在另 2 句里回想", "核对原句", "到原稿读这句"):
        _click_in(widgets, label)
    assert "第 2 / 4 句" in text_of(root) and texts[1] in text_of(root)
    assert calls == ["学校", texts[1], "stop"]
    voiced = ReaderLine(0, 5, "食べた。", "", ())
    assert not matching_lines((voiced,), 1, "へ")
    assert matching_lines((voiced,), 1, "べ")[0].masked == "食＿＿た。"
    assert matching_lines((ReaderLine(0, 4, "ははは。", "", ()),), 1, "はは")[0].masked == "＿＿。"


def test_dictionary_second_context_records_only_explicit_local_explanations(fake_ui):
    from kanamemory.material_input import reader_units
    from kanamemory.materials.clips import matching_lines
    from kanamemory.materials.model import ReaderLine, ReaderPage

    lines = tuple(ReaderLine(i, i + len(s), s, s, ("学校",), reader_units(s))
                  for i, s in enumerate(("学校に行く。", "学校から帰る。")))
    widgets = pages.build_reader_page(
        ReaderPage(lines, 0), active=lambda: True, on_back=None, on_mark=None, on_speak=None,
        on_lookup=lambda term: [("学校", "がっこう", "学校")], on_matching_lines=matching_lines)
    root = View(*widgets)
    for label in ("本地词典", "学校", "在另 1 句里回想"):
        _click_in(widgets, label)
    assert "先用自己的话说说这个词" in text_of(root)
    assert "能说清" not in text_of(root) and "学校" not in text_of(root)
    for label in ("核对原句", "能说清"):
        _click_in(widgets, label)
    assert "本处自评 · 能说清" in text_of(root)
    _click_in(widgets, "到原稿读这句")
    assert "换句回想 · 自报能说清 1/1 处" in text_of(root)
    assert "本次自评 · 0 句" in text_of(root)


def test_dictionary_can_cover_the_chosen_sense_in_the_exact_original_occurrence(fake_ui):
    from kanamemory.material_input import reader_units
    from kanamemory.materials.model import ReaderLine, ReaderPage

    s = "学校の前を通って駅まで歩き、学校へ戻る。"
    model = ReaderPage((ReaderLine(0, len(s), s, s, ("学校",), reader_units(s)),), 0)
    calls = []
    widgets = pages.build_reader_page(
        model, active=lambda: True, on_back=None, on_mark=None, on_speak=calls.append,
        on_lookup=lambda term: calls.append(term) or [("学校", "がっこう", "学校机构"), ("学校名", "がっこうめい", "校名")])
    root = View(*widgets)
    for caption in ("本地词典", "学校"):
        _click_in(widgets, caption)
    assert "放回原句回想" not in text_of(root)
    for caption in ("从原句选词", "后一段", "学", "校"):
        _click_in(widgets, caption)
    assert text_of(root).count("放回原句回想") == 1
    old = next(n for n in descendants(root) if getattr(n, "text", "") == "听读音")
    _click_in(widgets, "放回原句回想")
    old.on_press(old)
    assert "学校の前を通って駅まで歩き、【学校】へ戻る。" in text_of(root)
    assert not any(x in text_of(root) for x in ("がっこう", "学校机构", "校名"))
    _click_in(widgets, "核对词典候选")
    assert "学校机构" in text_of(root) and "校名" not in text_of(root)
    _click_in(widgets, "听读音")
    _click_in(widgets, "再遮一次")
    assert "学校机构" not in text_of(root)
    _click_in(widgets, "回到查词结果")
    assert "校名" in text_of(root) and "本次查词 2 次" in text_of(root)
    assert calls == ["学校", "学校", "がっこう"]
    _click_in(widgets, "隐藏原文")
    assert "学校" not in text_of(root)


def test_reader_can_recall_chosen_lookup_occurrences_without_requery_or_saving(fake_ui):
    from kanamemory.materials.model import ReaderLine, ReaderPage

    lines = ("駅まで歩く。", "学校に着いた。", "家に帰る。")
    model = ReaderPage(tuple(ReaderLine(i, i + len(text), text, text, (term,))
                             for i, (text, term) in enumerate(zip(lines, ("駅", "学校", "家")))), 0)
    calls = []
    words = {"駅": ("えき", "车站"), "学校": ("がっこう", "学校机构")}
    widgets = pages.build_reader_page(
        model, active=lambda: True, on_back=lambda _: calls.append("left"), on_mark=calls.append,
        on_lookup=lambda term: calls.append(term) or [(term, *words[term])],
        on_speak=calls.append, on_stop=lambda: calls.append("stopped"))
    root = View(*widgets)

    def click(*labels):
        for label in labels:
            _click_in(widgets, label)

    for term in ("駅", "学校"):
        click("本地词典", term, "放回原句回想", "稍后回想这个词", "取消稍后回想", "稍后回想这个词",
              "回到查词结果", "下一句")
    assert "本次查词 2 次" in text_of(root)
    click("隐藏原文")
    assert "回想查过的词" not in text_of(root)
    click("看原文", "回想查过的词 · 2 处")
    assert "【駅】まで歩く。" in text_of(root) and "えき" not in text_of(root)
    click("核对词典候选", "听读音")
    old = next(w for w in descendants(root) if getattr(w, "text", "") == "想起了，移出")
    click("保留再想")
    old.on_press(old)
    assert "【学校】に着いた。" in text_of(root) and "学校机构" not in text_of(root)
    click("核对词典候选", "想起了，移出", "再想保留的 1 处")
    assert "【駅】まで歩く。" in text_of(root)
    click("回到刚才读的位置")
    assert lines[2] in text_of(root) and "本次查词 2 次" in text_of(root)
    click("回想查过的词 · 1 处", "核对词典候选", "想起了，移出", "回到刚才读的位置")
    assert "回想查过的词" not in text_of(root)
    assert calls == ["駅", "学校", "えき", "stopped"]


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


def test_local_hints_are_optional_and_never_show_senses_or_clip_until_requested(fake_ui):
    from kanamemory.materials.model import ReaderLine, ReaderPage

    source = "明日、駅で。"
    line = ReaderLine(0, len(source), source, source, ("明日", "駅"))
    model = ReaderPage((line,), 0)
    calls = []
    groups = (("明日", (("明日", "あした／あす", "明天"),)), ("駅", (("駅", "えき", "车站"),)))
    actions = pages.ClipActions(None, lambda src, word: calls.append((src, word)) or True,
                                None, lambda: calls.append("undo"))
    widgets = pages.build_reader_page(
        model, active=lambda: True, on_mark=None, on_back=None, on_speak=calls.append, clips=actions,
        on_lookup=None, listen_first=True, on_support=lambda _: None,
        on_word_hints=lambda text: calls.append(text) or groups)
    root = View(*widgets)
    assert not calls and "看读音" not in text_of(root)
    _click_in(widgets, "看原文")
    assert not calls
    _click_in(widgets, "查本地例句讲解")
    assert calls == [source] and "词典候选" in text_of(root)
    assert all(s not in text_of(root) for s in ("えき", "车站", "本次查词", "整句译文"))
    _click_in(widgets, "駅 · 看读音")
    assert "えき" in text_of(root) and "车站" not in text_of(root) and "摘录这个词" not in text_of(root)
    _click_in(widgets, "听读音")
    _click_in(widgets, "看词义")
    assert "车站" in text_of(root)
    old = [n for n in descendants(root) if getattr(n, "text", "") in ("听读音", "摘录这个词")]
    _click_in(widgets, "摘录这个词")
    _click_in(widgets, "撤销加入")
    _click_in(widgets, "明日 · 看读音")
    assert "听读音" not in text_of(root) and "车站" not in text_of(root)
    assert "本次查词 2 次" in text_of(root)
    for node in old:
        node.on_press(node)
    assert calls == [source, "えき", (line, groups[1][1][0]), "undo"]
    _click_in(widgets, "隐藏原文")
    assert not any(s in text_of(root) for s in ("明日", "駅", "あした", "词典候选"))


def test_fragment_hints_reveal_only_the_selected_occurrence_and_hide_on_return(fake_ui):
    from kanamemory.materials.model import ReaderFragment, ReaderLine, ReaderPage, ReaderSupport

    text = "雨でも雪でも行く。"
    aid = ReaderSupport((("でも…でも", ("列举两种情况",)), ("行く", ("去",))), "", "下雨下雪都去。", "",
                        locations=(ReaderFragment("でも…でも", "雨【でも】雪【でも】行く。"),
                                   ReaderFragment("行く", "雨でも雪でも【行く】。")))
    model = ReaderPage((ReaderLine(0, len(text), text, text, ()),), 0)
    widgets = pages.build_reader_page(
        model, active=lambda: True, on_mark=None, on_back=None, on_speak=lambda _: None, on_lookup=None,
        on_support=lambda _: aid)
    root = View(*widgets)
    _click_in(widgets, "查本地例句讲解")
    assert "列举两种情况" not in text_of(root) and "【" not in text_of(root)
    _click_in(widgets, "片段 1 · でも…でも")
    assert aid.locations[0].marked in text_of(root) and "列举两种情况" in text_of(root)
    assert "【行く】" not in text_of(root) and "去" not in text_of(root)
    _click_in(widgets, "收起片段 1 · でも…でも")
    _click_in(widgets, "片段 2 · 行く")
    assert "【行く】" in text_of(root) and "列举两种情况" not in text_of(root)
    assert aid.translation not in text_of(root)
    _click_in(widgets, "隐藏原文")
    assert not any(part in text_of(root) for part in ("片段", "行く", "【", "去"))


def test_reader_can_restore_discontinuous_fragments_without_showing_the_rest_of_the_hints(fake_ui):
    from kanamemory.materials.model import ReaderLine, ReaderPage, ReaderSupport
    from kanamemory.materials.service import _reader_fragment

    text = "雨でも雪でも行く。"
    ranges = [dict(start=i, end=i+2, quote="でも") for i in (1, 4)]
    fragment = _reader_fragment(text, ranges)
    assert fragment.masked == "雨＿＿雪＿＿行く。"
    assert _reader_fragment(text, ranges[1:]).masked == "雨でも雪＿＿行く。"
    assert not _reader_fragment(text, [dict(start=0, end=len(text), quote=text)]).masked
    assert not _reader_fragment(text + "【注】", ranges).masked
    aid = ReaderSupport((("でも…でも", ("列举两种情况",)),), "", "下雨下雪都去。", "", locations=(fragment,))
    model = ReaderPage((ReaderLine(0, len(text), text, text, ()),), 0)
    calls = []
    widgets = pages.build_reader_page(
        model, active=lambda: True, on_mark=None, on_back=None, on_speak=calls.append, on_lookup=None,
        on_support=lambda _: aid)
    root = View(*widgets)
    for caption in ("查本地例句讲解", "整句译文", "片段 1 · でも…でも", "遮住这处再想"):
        _click_in(widgets, caption)
    assert fragment.masked in text_of(root)
    assert not any(value in text_of(root) for value in ("でも", "列举", "下雨", "摘录"))
    _click_in(widgets, "听完整句")
    assert calls == [text]
    _click_in(widgets, "核对原句")
    assert fragment.marked in text_of(root) and "列举两种情况" in text_of(root)
    _click_in(widgets, "再遮一次")
    assert "でも" not in text_of(root)
    _click_in(widgets, "回到例句讲解")
    assert "片段 1 · でも…でも" in text_of(root) and "列举" not in text_of(root) and "下雨" not in text_of(root)


def test_recall_each_reading_separately_in_a_reviewed_reader_sentence(fake_ui):
    from kanamemory.materials.model import ReaderFragment, ReaderLine, ReaderPage, ReaderSupport

    text = "駅へ行く。"
    aid = ReaderSupport((), "えきへいく。", "去车站。", "", (("駅", "えき"), ("行", "い")),
                        reading_locations=(ReaderFragment("駅", "【駅】へ行く。"), ReaderFragment("行", "駅へ【行】く。")))
    model = ReaderPage((ReaderLine(0, len(text), text, text, ()),), 0)
    calls = []
    widgets = pages.build_reader_page(
        model, active=lambda: True, on_mark=None, on_back=None, on_speak=calls.append,
        on_stop=lambda: calls.append("stop"), on_lookup=None, on_support=lambda s: aid)
    root = View(*widgets)
    for caption in ("查本地例句讲解", "整句译文", "句中读音", "逐处回想读音"):
        _click_in(widgets, caption)
    assert "【駅】へ行く。" in text_of(root)
    assert all(part not in text_of(root) for part in ("えき", "去车站", "听读音"))
    _click_in(widgets, "核对这一处")
    old = next(n for n in descendants(root) if getattr(n, "text", "") == "听读音")
    _click_in(widgets, "听读音")
    _click_in(widgets, "下一处")
    old.on_press(old)
    assert "駅へ【行】く。" in text_of(root) and "えき" not in text_of(root)
    assert calls == ["えき", "stop"]
    for caption in ("核对这一处", "再遮一次", "上一处", "回到本句讲解"):
        _click_in(widgets, caption)
    assert "逐处回想读音" in text_of(root) and "去车站" not in text_of(root)
    assert "えき" not in text_of(root) and "本次查词" not in text_of(root)
    _click_in(widgets, "隐藏原文")
    assert "逐处回想读音" not in text_of(root) and "駅" not in text_of(root)


def test_unlisted_dialogue_keeps_course_matches_optional_and_can_hide_the_form(fake_ui):
    from kanamemory.materials.model import ReaderFragment, ReaderLine, ReaderPage

    example = "また忘れてしまう。"
    location = ReaderFragment("てしまう", "また忘れ【てしまう】。", "また忘れ＿＿。")
    candidates = ("てしまう：完成", "てしまう：意外与遗憾")
    model = ReaderPage((ReaderLine(0, len(example), example, example, ()),), 0)
    searches = []
    widgets = pages.build_reader_page(
        model, active=lambda: True, on_back=None, on_mark=None, on_speak=lambda _: None,
        on_lookup=None, on_support=lambda _: None, listen_first=True,
        on_grammar_hints=lambda text: searches.append(text) or ((location, candidates),))
    root = View(*widgets)
    assert not searches and "てしまう" not in text_of(root)
    _click_in(widgets, "看原文")
    assert not searches
    _click_in(widgets, "查本地例句讲解")
    assert searches == [example] and "具体用法请结合原句判断" in text_of(root)
    assert "完成" not in text_of(root) and "遗憾" not in text_of(root)
    _click_in(widgets, "片段 1 · てしまう")
    assert all(c in text_of(root) for c in candidates) and location.marked in text_of(root)
    _click_in(widgets, "遮住这处再想")
    assert location.masked in text_of(root) and "てしまう" not in text_of(root)
    _click_in(widgets, "核对原句")
    assert location.marked in text_of(root)
    _click_in(widgets, "回到例句讲解")
    assert example in text_of(root) and "遗憾" not in text_of(root)


def test_exact_sentence_aids_never_show_whole_translation_before_request(fake_ui):
    from kanamemory.materials.model import ReaderLine, ReaderPage, ReaderSupport

    aid = ReaderSupport((("駅", ("读音 えき",)),), "えきです。", "这是车站。", "车站 是。", (("駅", "えき"),))
    lookups = []
    model = ReaderPage((ReaderLine(0, 4, "駅です。", "駅です。", ()),
                        ReaderLine(4, 8, "猫です。", "猫です。", ())), 0)
    widgets = pages.build_reader_page(
        model, active=lambda: True, on_mark=None, on_back=None, on_speak=lambda _: None, on_lookup=None,
        on_support=lambda s: lookups.append(s) or (aid if s == "駅です。" else None),
        on_word_hints=lambda _: pytest.fail("No dictionary fallback for reviewed sentences or empty terms"))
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


def test_narrow_excerpt_schedule_keeps_full_width_actions_and_rejects_stale_press(fake_ui, monkeypatch):
    from kanamemory.materials.model import ClipCard, ReaderPage
    from kanamemory.materials.clips import Clip

    clip = Clip("a" * 64, 0, "駅", "えき", "车站", "2026-01-02")
    calls = []
    actions = pages.ClipActions(lambda: (ClipCard(clip, True, "えき", None),),
                                None, lambda item, action: calls.append((item, action)), None)
    monkeypatch.setattr(pages.u, "narrow_controls", lambda: True)
    col = pages.u.col

    def column(*children, **kwargs):
        result = col(*children, **kwargs)
        result.column = True
        return result

    monkeypatch.setattr(pages.u, "col", column)
    widgets = pages.build_reader_page(ReaderPage((), 0), active=lambda: True, on_mark=None,
                                      on_speak=lambda _: None, on_lookup=None, on_back=None,
                                      clips=actions, review=True)
    _click_in(widgets, "看摘录")
    narrow_pair = next(box for box in widgets[0].children
                       if [child.text for child in box.children] == ["3 天后再练", "一周后再练"])
    assert narrow_pair.column
    first, second = narrow_pair.children
    first.on_press(first)
    second.on_press(second)
    assert calls == [(clip, "three_days")]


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


@pytest.mark.parametrize("audio", [True, False])
def test_clip_context_hides_all_word_occurrences_and_never_advances_the_schedule(fake_ui, audio):
    from kanamemory.materials.clips import Clip, original_context
    from kanamemory.materials.model import ClipCard, ReaderLine, ReaderPage

    item = Clip("a" * 64, 0, "駅", "えき", "车站", "2026-01-02")
    model = ReaderPage((ReaderLine(0, 7, "駅から駅まで。", "えきからえきまで", ()),), 0)
    cards = [ClipCard(item, True, "えき", 0)]
    calls = []
    actions = pages.ClipActions(lambda: tuple(cards), None, None, None,
                                original=lambda card: original_context(card, model.lines))
    widgets = pages.build_reader_page(model, active=lambda: True, on_mark=None, on_back=None,
                                      on_lookup=None, on_speak=calls.append if audio else None,
                                      clips=actions, review=True)
    root = View(*widgets)
    _click_in(widgets, "遮住词，读原句")
    assert "＿＿から＿＿まで。" in text_of(root)
    assert not any(x in text_of(root) for x in ("駅", "えき", "车站", "明天再练", "移出摘录"))
    if audio:
        _click_in(widgets, "听原句")
    _click_in(widgets, "核对原句和摘录")
    assert all(x in text_of(root) for x in ("駅から駅まで。", "えき", "车站", "明天再练"))
    _click_in(widgets, "遮住词，读原句")
    cards.clear()
    _click_in(widgets, "核对原句和摘录")
    assert "已变化" in text_of(root) and "车站" not in text_of(root)
    assert calls == (["えきからえきまで"] if audio else [])


def test_listen_to_clips_filters_skips_repeats_marks_and_returns_to_same_card(fake_ui):
    from kanamemory.materials.clips import Clip, listening_sources
    from kanamemory.materials.model import ClipCard, ReaderPage

    def card(text, due=True):
        return ClipCard(Clip("a" * 64, 0, text, "", "", "2026-12-14"), due, text, None)

    cards = [card("春です。"), card("夏です。"), card("秋です。"), card("冬です。", False)]
    calls = []
    actions = pages.ClipActions(lambda: tuple(cards), None, None, None,
                                sentences=lambda rows: listening_sources(rows, ()))
    widgets = pages.build_reader_page(ReaderPage((), 0), active=lambda: True, on_mark=None, on_back=None,
                                      on_lookup=None, on_speak=calls.append, on_stop=lambda: calls.append("stop"),
                                      clips=actions, review=True)
    root = View(*widgets)
    _click_in(widgets, "跳过这条")
    _click_in(widgets, "看摘录")
    _click_in(widgets, "逐句复听摘录")
    assert "摘录复听 1 / 2" in text_of(root) and "夏です" not in text_of(root)
    stale = next(n for n in descendants(root) if getattr(n, "text", "") == "听这一句")
    _click_in(widgets, "听这一句")
    _click_in(widgets, "核对原句")
    assert calls == ["夏です。", "stop"] and "夏です。" in text_of(root)
    _click_in(widgets, "标记再听")
    _click_in(widgets, "下一句")
    stale.on_press(stale)
    assert "秋です。" not in text_of(root)
    _click_in(widgets, "听这一句")
    _click_in(widgets, "只听标记的 1 句")
    assert "摘录复听 1 / 1" in text_of(root) and "夏です" not in text_of(root)
    _click_in(widgets, "听这一句")
    cards.insert(0, card("今日です。"))
    _click_in(widgets, "返回摘录复习")
    assert "夏です。" in text_of(root) and "今日です。" not in text_of(root)
    assert calls == ["夏です。", "stop", "秋です。", "stop", "夏です。", "stop"]
    _click_in(widgets, "查看全部摘录")
    _click_in(widgets, "逐句复听摘录")
    assert "摘录复听 1 / 5" in text_of(root)
    cards.pop(0)
    _click_in(widgets, "核对原句")
    assert "已变化" in text_of(root) and "今日です。" not in text_of(root)
    _click_in(widgets, "返回摘录复习")
    assert "这条摘录已变化" in text_of(root)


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

"""C4 page-contract tests for kanamemory.examples.ui.pages (design 13, S7.2 A3/A4).

Constructs ONLY hand-written display models — no app, no store, no service.
Verifies the shared page-module contract (assert_page_module_holds_no_app_store_or_service)
and pure-import guards.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from kanamemory import ui_components as u
from kanamemory.examples.model import (
    BackgroundHintModel,
    ExampleSourceEntry,
    ExampleSourcesModel,
    HintRowModel,
    LexicalAssociationAudit,
    LexicalProvenanceModel,
    LexicalSourceCredit,
    LexicalSourcesModel,
    LexicalTranslationAudit,
    SentenceSourceItem,
    TargetPickerItem,
    TargetPickerPageModel,
)
from kanamemory.examples.ui import pages
from support.fake_ui import View, descendants, text_of
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory"


@pytest.fixture
def fake_ui(monkeypatch):
    def box(kind):
        def make(*children, **style):
            return View(*children, style=(kind, style))
        return make

    monkeypatch.setattr(u, "label", lambda text, **style: View(text=text, style=("label", style)))
    monkeypatch.setattr(u, "button", lambda text, handler, **style: View(text=text, on_press=handler, style=("button", style)))
    monkeypatch.setattr(u, "row", box("row"))
    monkeypatch.setattr(u, "col", box("col"))
    monkeypatch.setattr(pages.typography, "configure_study_ranges", lambda widget, ranges: setattr(widget, "_ranges", ranges))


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


def test_examples_ui_modules_are_c4_pure():
    assert_page_module_holds_no_app_store_or_service(APP_ROOT / "examples" / "ui" / "pages.py")
    forbidden = {
        "app",
        "domain",
        "learning_store",
        "sqlite3",
        "service",
        "example_runtime",
        "example_store",
    }
    for rel in ("examples/ui/__init__.py", "examples/ui/pages.py"):
        imports = _imported_names(APP_ROOT / rel)
        for name in imports:
            assert not (set(name.split(".")) & forbidden), f"{rel} must not import {name}"


def test_hint_background_and_target_picker_widgets(fake_ui):
    hint_w = pages.build_hint_widgets([HintRowModel("词义：老师", {"kind": "example_hint"})])
    assert hint_w[0].text == "词义：老师" and hint_w[0]._feedback_fragment == {"kind": "example_hint"}

    bg_w = pages.build_background_hint_widgets([BackgroundHintModel("学生 · がくせい", 2, {"kind": "example_background_hint"})])
    assert bg_w[0].text == "学生 · がくせい" and bg_w[0]._ranges == [(0, 2)]

    events = []
    picker_w = pages.build_target_picker_page(
        TargetPickerPageModel(
            query="sen",
            items=(TargetPickerItem("w1", "先生"),),
            offset=12,
            has_prev=True,
            has_next=True,
        ),
        query_input=View(text="sen"),
        on_search=lambda w=None: events.append("search"),
        on_pick_target=lambda tid: events.append(("pick", tid)),
        on_prev=lambda w=None: events.append("prev"),
        on_next=lambda w=None: events.append("next"),
    )
    _click_in(picker_w, "搜索")
    _click_in(picker_w, "先生")
    _click_in(picker_w, "上一页")
    _click_in(picker_w, "下一页")
    assert events == ["search", ("pick", "w1"), "prev", "next"]


def test_sources_and_lexical_provenance_pages(fake_ui):
    opened = []
    ex_w = pages.build_example_sources_page(
        ExampleSourcesModel(
            sentence_items=(SentenceSourceItem("pending", "先生 · 调号待核", "待核理由"),),
            entries=(
                ExampleSourceEntry("lexical_button", "词库例句 · 审校与来源", key="lex-1"),
                ExampleSourceEntry("source", "教材来源", url="https://example.org/s"),
            ),
            provenance_snapshots=(),
            shown_review_pair=("a", "b"),
            is_local_only=False,
        ),
        review_rows=[],
        provenance_builder=lambda snap, pair: [],
        on_open_lexical_sources=lambda eid: opened.append(("lex", eid)),
    )
    _click_in(ex_w, "词库例句 · 审校与来源")
    assert opened == [("lex", "lex-1")]
    assert "教材来源" in text_of(View(*ex_w))

    urls = []
    lex_w = pages.build_lexical_sources_page(
        LexicalSourcesModel(
            review_fragment={"kind": "lexical_review"},
            notes="备注",
            jp_status_heading="原始日语 · 已修正",
            original_jp="先生だ。",
            jp_reason="改礼貌体",
            current_jp="先生です。",
            reviewed_zh_text="是老师。",
            reviewed_zh_source_jp="先生です。",
            order_translation_explicit=None,
            zh_reason=None,
            translations=(
                LexicalTranslationAudit(
                    "原译文 · 未发现问题",
                    "Teacher.",
                    None,
                    None,
                    LexicalSourceCredit("Tatoeba", (("原资料", "https://example.org/t", "Teacher."),)),
                ),
            ),
            associations=(LexicalAssociationAudit("关联 · 已确认 · 匹配", True),),
            source_credit=LexicalSourceCredit("CC-BY", ()),
            ai_generated_note=True,
            verify_urls=("https://example.org/v",),
        ),
        sentence_source_widgets=[],
        natural_label=u.label("随包审校中文：是老师。"),
        natural_review_rows=[],
        order_rows=[],
        on_open_url=lambda u_, c_, s_: urls.append((u_, c_)),
    )
    _click_in(lex_w, "原资料")
    _click_in(lex_w, "核对资料")
    assert urls == [("https://example.org/t", "原资料"), ("https://example.org/v", "核对资料")]
    assert "具体读法未定，暂不接入课程例句。" in text_of(View(*lex_w))

    prov_w = pages.build_lexical_provenance_widgets(
        LexicalProvenanceModel(
            review_id="rev-9",
            fragment={"kind": "lexical_provenance"},
            original_jp="先生だ。",
            original_credit=LexicalSourceCredit("Src", ()),
            reviewed_jp="先生です。",
            translations=(("原译文 · en", "Teacher.", LexicalSourceCredit()),),
            chinese_translation="是老师。",
            show_review_rows=True,
            notes="说明",
            verify_urls=("https://example.org/p",),
        ),
        natural_label=u.label("审校后中文：是老师。"),
        natural_review_rows=[u.label("待核说明")],
        order_rows=[],
        on_open_url=lambda u_, c_, s_: urls.append((u_, c_)),
    )
    assert "词库例句来源 · rev-9" in text_of(View(*prov_w)) and "待核说明" in text_of(View(*prov_w))

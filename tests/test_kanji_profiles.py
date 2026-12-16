"""Unit, C4 UI, and Web browse tests for kanji_profiles, kanji catalog/detail, and word dual-script supplements."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from kanamemory import content_caches, content_pack, kanji_profiles as kp, ui_components as u
from kanamemory.app_views import display as views_display
from kanamemory.app_views.ui import browse_pages, kanji_pages
from kanamemory.learning.model import LearningDetailPageModel, LearningLibraryPageModel
from kanamemory.learning.ui import detail_pages, library_pages
from kanamemory.web.handlers_browse import register_browse_handlers
from support.fake_ui import View, text_of


def _walk(node):
    yield node
    for child in getattr(node, "children", ()):
        yield from _walk(child)


SAMPLE_NAMESPACE = {
    "schema_version": 1,
    "revision": "kanji-profiles-test-v1",
    "source_ids": ["edrdg-kanjidic2", "D-UNIHAN", "opencc-apache2"],
    "characters": {
        "駅": {
            "character": "駅",
            "codepoint": "U+99C5",
            "in_course_pack": True,
            "in_lexicon": True,
            "joyo": True,
            "jinmeiyo": False,
            "grade": 3,
            "jlpt": 4,
            "strokes": 14,
            "ja_simplification_status": "shinjitai",
            "ja_pre_simplified": ["驛"],
            "zh_cn_simplified": ["驿"],
            "zh_traditional": ["驛"],
            "comparison_category": "ja_zh_divergent",
            "orthography_note_zh": "日语新字体简化（简化前旧字体为「驛」）；对应中国大陆规范简体为「驿」。",
            "false_friend_warning_zh": None,
            "on_readings": ["エキ"],
            "kun_readings": [],
            "mandarin_pinyin": ["yì"],
            "meanings_zh": ["车站"],
            "meanings_en": ["station"],
            "course_words": [
                {"id": "word:jmdict:1175140:えき:sense:1", "form": "駅", "reading": "えき", "meaning": "车站"}
            ],
            "lexicon_words": [
                {"id": "jmdict:1175140", "form": "駅", "reading": "えき", "gloss": "车站"}
            ],
            "lexicon_word_count": 12,
        },
        "語": {
            "character": "語",
            "codepoint": "U+8A9E",
            "in_course_pack": True,
            "in_lexicon": True,
            "joyo": True,
            "jinmeiyo": False,
            "grade": 2,
            "jlpt": 4,
            "strokes": 14,
            "ja_simplification_status": "unsimplified",
            "ja_pre_simplified": [],
            "zh_cn_simplified": ["语"],
            "zh_traditional": ["語"],
            "comparison_category": "ja_unsimplified_zh_simplified",
            "orthography_note_zh": "日语未作简化（沿用传统字形）；对应中国大陆规范简体为「语」。",
            "false_friend_warning_zh": None,
            "on_readings": ["ゴ"],
            "kun_readings": ["かた.る"],
            "mandarin_pinyin": ["yǔ"],
            "meanings_zh": ["语言", "词语"],
            "meanings_en": ["word", "language"],
            "course_words": [],
            "lexicon_words": [],
            "lexicon_word_count": 3,
        },
        "芸": {
            "character": "芸",
            "codepoint": "U+82B8",
            "in_course_pack": False,
            "in_lexicon": True,
            "joyo": True,
            "jinmeiyo": False,
            "grade": 4,
            "jlpt": 2,
            "strokes": 7,
            "ja_simplification_status": "shinjitai",
            "ja_pre_simplified": ["藝"],
            "zh_cn_simplified": ["艺"],
            "zh_traditional": ["藝"],
            "comparison_category": "ja_zh_divergent",
            "orthography_note_zh": "日语新字体将「藝」简为「芸」，与大陆简体「艺」不同。",
            "false_friend_warning_zh": "注意：日语「芸」来自「藝」（艺），并非汉语「芸芸众生」的「芸」。",
            "on_readings": ["ゲイ"],
            "kun_readings": [],
            "mandarin_pinyin": ["yì"],
            "meanings_zh": ["艺术", "才艺"],
            "meanings_en": ["art"],
            "course_words": [],
            "lexicon_words": [],
            "lexicon_word_count": 2,
        },
        "働": {
            "character": "働",
            "codepoint": "U+50CD",
            "in_course_pack": True,
            "in_lexicon": True,
            "joyo": True,
            "jinmeiyo": False,
            "grade": 4,
            "jlpt": 3,
            "strokes": 13,
            "ja_simplification_status": "kokuji",
            "ja_pre_simplified": [],
            "zh_cn_simplified": [],
            "zh_traditional": [],
            "comparison_category": "kokuji",
            "orthography_note_zh": "日本和制汉字（国字），用于表示“工作、劳动”。",
            "false_friend_warning_zh": None,
            "on_readings": ["ドウ"],
            "kun_readings": ["はたら.く"],
            "mandarin_pinyin": [],
            "meanings_zh": ["工作", "劳动"],
            "meanings_en": ["work"],
            "course_words": [],
            "lexicon_words": [],
            "lexicon_word_count": 1,
        },
        "時": {
            "character": "時",
            "codepoint": "U+6642",
            "in_course_pack": True,
            "in_lexicon": True,
            "joyo": True,
            "jinmeiyo": False,
            "grade": 2,
            "jlpt": 4,
            "strokes": 10,
            "ja_simplification_status": "unsimplified",
            "ja_pre_simplified": [],
            "zh_cn_simplified": ["时"],
            "zh_traditional": ["時"],
            "comparison_category": "ja_unsimplified_zh_simplified",
            "orthography_note_zh": None,
            "false_friend_warning_zh": None,
            "on_readings": ["ジ"],
            "kun_readings": ["とき"],
            "mandarin_pinyin": ["shí"],
            "meanings_zh": ["时间", "时候"],
            "meanings_en": ["time"],
            "course_words": [],
            "lexicon_words": [],
            "lexicon_word_count": 5,
        },
        "店": {
            "character": "店",
            "codepoint": "U+5E97",
            "in_course_pack": True,
            "in_lexicon": True,
            "joyo": True,
            "jinmeiyo": False,
            "grade": 2,
            "jlpt": 4,
            "strokes": 8,
            "ja_simplification_status": "unsimplified",
            "ja_pre_simplified": [],
            "zh_cn_simplified": ["店"],
            "zh_traditional": ["店"],
            "comparison_category": "same_all",
            "orthography_note_zh": None,
            "false_friend_warning_zh": None,
            "on_readings": ["テン"],
            "kun_readings": ["みせ"],
            "mandarin_pinyin": ["diàn"],
            "meanings_zh": ["商店", "店铺"],
            "meanings_en": ["shop"],
            "course_words": [],
            "lexicon_words": [],
            "lexicon_word_count": 2,
        },
    },
    "word_forms": {
        "図書館": {
            "form": "図書館",
            "kanji_list": ["図", "書", "館"],
            "zh_cn_simplified_form": "图书馆",
            "zh_traditional_form": "圖書館",
            "iteration_expanded_simplified": None,
            "iteration_expanded_traditional": None,
            "has_kokuji": False,
            "note_zh": None,
        },
        "時々": {
            "form": "時々",
            "kanji_list": ["時"],
            "zh_cn_simplified_form": "时々",
            "zh_traditional_form": "時々",
            "iteration_expanded_simplified": "时时",
            "iteration_expanded_traditional": "時時",
            "has_kokuji": False,
            "note_zh": None,
        },
        "予定": {
            "form": "予定",
            "kanji_list": ["予", "定"],
            "zh_cn_simplified_form": "预定",
            "zh_traditional_form": "豫定",
            "iteration_expanded_simplified": None,
            "iteration_expanded_traditional": None,
            "has_kokuji": False,
            "note_zh": "日语「予」在「予定」中对应旧字「豫」。",
        },
    },
}


@pytest.fixture
def fake_kanji_namespace(monkeypatch):
    orig_load = content_pack.load_namespace

    def patched(name, default=None):
        if name == kp.NAMESPACE:
            return SAMPLE_NAMESPACE
        return orig_load(name, default)

    monkeypatch.setattr(content_pack, "load_namespace", patched)
    content_caches.clear_all()
    yield SAMPLE_NAMESPACE
    content_caches.clear_all()


@pytest.fixture
def empty_kanji_namespace(monkeypatch):
    orig_load = content_pack.load_namespace

    def patched(name, default=None):
        if name == kp.NAMESPACE:
            return {}
        return orig_load(name, default)

    monkeypatch.setattr(content_pack, "load_namespace", patched)
    content_caches.clear_all()
    yield
    content_caches.clear_all()


def _patch_fake_ui(monkeypatch):
    monkeypatch.setattr(u, "label", lambda text, **kw: View(text=text, **kw))
    monkeypatch.setattr(u, "button", lambda text, handler, **kw: View(text=text, on_press=handler, **kw))
    monkeypatch.setattr(u, "col", lambda *children, **kw: View(*children, **kw))
    monkeypatch.setattr(u, "row", lambda *children, **kw: View(*children, **kw))
    monkeypatch.setattr(u, "selection", lambda **kw: View(**kw))
    monkeypatch.setattr(u.toga, "TextInput", lambda **kw: View(**kw))


def test_kanji_profiles_search_filter_and_metadata(fake_kanji_namespace):
    assert kp.has_kanji_profiles() is True
    meta = kp.kanji_profiles_metadata()
    assert meta["course_characters"] == 5
    assert meta["total_characters"] == 6

    course_list, counts = kp.list_kanji_profiles(scope=kp.SCOPE_COURSE)
    assert [p["character"] for p in course_list] == ["店", "時", "語", "駅", "働"]
    assert counts[kp.CATEGORY_ALL] == 5
    assert counts["ja_zh_divergent"] == 1
    assert counts["ja_unsimplified_zh_simplified"] == 2
    assert counts["same_all"] == 1
    assert counts["kokuji"] == 1

    # Search works across Japanese kanji, kyujitai, mainland simplified, kana, romaji, pinyin & meaning.
    for q in ("駅", "驛", "驿", "えき", "エキ", "eki", "yi", "yì", "车站", "station"):
        hits, _ = kp.list_kanji_profiles(scope=kp.SCOPE_ALL, query=q)
        assert hits and hits[0]["character"] == "駅", f"query={q!r} -> {hits}"

    # Category filter restricts results while keeping category counts accurate.
    div_hits, div_counts = kp.list_kanji_profiles(scope=kp.SCOPE_ALL, category="ja_zh_divergent")
    assert {p["character"] for p in div_hits} == {"駅", "芸"}
    assert div_counts["ja_zh_divergent"] == 2

    # Historical scope merges profiles and synthesizes stubs for historical-only characters.
    hist_hits, _ = kp.list_kanji_profiles(scope=kp.SCOPE_HISTORICAL, historical_chars=("安", "駅"))
    assert [p["character"] for p in hist_hits] == ["駅", "安"] or {p["character"] for p in hist_hits} == {"駅", "安"}


def test_kanji_search_folds_notes_reuses_pages_and_reloads_same_revision(fake_kanji_namespace, monkeypatch):
    query = "规范简体"
    collapsed = kp.search_kanji_catalog(scope=kp.SCOPE_ALL, query=query)
    assert collapsed.identities == () and collapsed.note_matches == 2
    full = kp.search_kanji_catalog(scope=kp.SCOPE_ALL, query=query, include_notes=True)
    assert full.identities == ("語", "駅")
    assert full.counts["ja_zh_divergent"] == 1
    assert [row["character"] for row in full.entries(1, 1)] == ["駅"]

    real_match_rank = kp._match_rank
    called = []

    def count_rank(*args):
        called.append(args[1])
        return real_match_rank(*args)

    monkeypatch.setattr(kp, "_match_rank", count_rank)
    page_one = views_display.build_kanji_catalog_model(scope=kp.SCOPE_ALL, query=query, include_notes=True, page_size=1)
    page_two = views_display.build_kanji_catalog_model(scope=kp.SCOPE_ALL, query=query, include_notes=True,
                                                       page_size=1, offset=1)
    assert page_one.entries[0].character == "語" and page_two.entries[0].character == "駅"
    assert not called

    previous_loader = content_pack.load_namespace
    previous = previous_loader(kp.NAMESPACE, {})
    replacement = {**previous, "characters": {"花": {"character": "花", "meanings_zh": [query]}}}
    monkeypatch.setattr(content_pack, "load_namespace",
                        lambda name, *args: replacement if name == kp.NAMESPACE else previous_loader(name, *args))
    content_caches.clear_all()
    switched = kp.search_kanji_catalog(scope=kp.SCOPE_ALL, query=query, include_notes=True)
    assert switched.identities == ("花",) and switched.note_matches == 0
    assert called == [query]
    assert full.identities == ("語", "駅") and full.entries(0, 1)[0]["character"] == "語"


def test_historical_character_scope_observes_external_commit_and_repository_switch(tmp_path):
    import sqlite3
    from kanamemory.content import ContentRepository
    from tools.build_demo_content import build_demo

    build_demo(tmp_path / "first")
    build_demo(tmp_path / "second")
    first = tmp_path / "first/content.sqlite3"
    second = tmp_path / "second/content.sqlite3"
    for path, character in ((first, "安"), (second, "花")):
        with sqlite3.connect(path) as db:
            db.execute("INSERT INTO historical VALUES (?, ?, '{}')", ("example", character))
    with ContentRepository(first) as repo:
        old = repo.historical_character_ids()
        assert old == ("安",) and repo.historical_character_ids() is old
        with sqlite3.connect(first) as db:
            db.execute("UPDATE historical SET hanzi=?", ("春",))
        assert repo.historical_character_ids() == ("春",)
    with ContentRepository(second) as repo:
        assert repo.historical_character_ids() == ("花",)


def test_word_form_variants_precomputed_fallback_and_pure_kana(fake_kanji_namespace):
    # Precomputed entries (including disambiguation and 々 expansion)
    lib = kp.word_form_variants("図書館")
    assert lib is not None
    assert lib.zh_cn_simplified_form == "图书馆"
    assert lib.zh_traditional_form == "圖書館"
    assert lib.simplified_same_as_ja is False
    assert lib.traditional_same_as_ja is False
    assert lib.kanji_list == ("図", "書", "館")

    iter_word = kp.word_form_variants("時々")
    assert iter_word is not None
    assert iter_word.zh_cn_simplified_form == "时々"
    assert iter_word.iteration_expanded_simplified == "时时"
    assert iter_word.iteration_expanded_traditional == "時時"
    assert iter_word.traditional_same_as_ja is True

    yotei = kp.word_form_variants("予定")
    assert yotei is not None
    assert yotei.zh_cn_simplified_form == "预定"
    assert yotei.zh_traditional_form == "豫定"
    assert "豫" in (yotei.note_zh or "")

    # Runtime character-by-character fallback keeps okurigana intact and flags kokuji / 々.
    fb = kp.word_form_variants("駅で働く")
    assert fb is not None
    assert fb.zh_cn_simplified_form == "驿で働" + "く"
    assert fb.zh_traditional_form == "驛で働く"
    assert fb.has_kokuji is True
    assert fb.kanji_list == ("駅", "働")
    assert fb.note_zh and "国字" in fb.note_zh

    same = kp.word_form_variants("店")
    assert same is not None
    assert same.simplified_same_as_ja is True
    assert same.traditional_same_as_ja is True

    # Pure kana words never get a kanji supplement.
    assert kp.word_form_variants("ありがとう") is None
    assert kp.word_form_variants("テーブル") is None
    assert kp.word_form_variants("") is None


def test_word_form_variants_returns_none_when_namespace_absent(empty_kanji_namespace):
    assert kp.has_kanji_profiles() is False
    assert kp.word_form_variants("図書館") is None


def test_kanji_pages_render_catalog_detail_and_word_supplement(fake_kanji_namespace, monkeypatch):
    _patch_fake_ui(monkeypatch)

    # 1) Word dual-script supplement card + per-kanji buttons
    sup_model = views_display.build_word_script_supplement_model("時々")
    assert sup_model is not None
    opened_kanji: list[str] = []
    sup_widgets = kanji_pages.build_word_script_supplement_card(sup_model, on_open_kanji=opened_kanji.append)
    sup_text = text_of(View(*sup_widgets))
    assert "汉字字形对照补充" in sup_text
    assert "中国大陆简体替换" in sup_text
    assert "时々" in sup_text
    assert "叠字展开：时时" in sup_text
    assert "時々（与日语原形相同）" in sup_text
    assert "不代表现代汉语词形或词义等同" in sup_text
    btn = next(n for n in _walk(View(*sup_widgets)) if getattr(n, "text", "") == "汉字详解 · 時")
    btn.on_press(btn)
    assert opened_kanji == ["時"]

    # 2) Kanji catalog page renders scopes, category picker, and triggers open_kanji
    cat_model = views_display.build_kanji_catalog_model(scope=kp.SCOPE_COURSE, historical_chars=("安",))
    opened_from_cat: list[str] = []
    handles = kanji_pages.build_kanji_catalog_page(
        cat_model,
        on_select_scope=lambda _s: None,
        on_filter=lambda _q, _c: None,
        on_open_kanji=opened_from_cat.append,
        on_page_move=lambda _o: None,
    )
    cat_root = View(*handles.children)
    cat_text = text_of(cat_root)
    assert "学习包汉字 (5)" in cat_text
    assert "全部词典 (6)" in cat_text
    assert "駅 · 简化前：驛 · 大陆简体：驿" in cat_text
    eki_btn = next(n for n in _walk(cat_root) if "駅 · 简化前：驛" in getattr(n, "text", ""))
    eki_btn.on_press(eki_btn)
    assert opened_from_cat == ["駅"]

    # 3) Kanji detail sections render orthography card, false-friend warning, course/lexicon words & prev/next
    gei_model = views_display.build_kanji_detail_model(
        "芸", position_line="第 2 / 6 字 · 可左右滑动切换", previous_character="駅", next_character="働"
    )
    moved: list[str] = []
    top, bottom = kanji_pages.build_kanji_detail_sections(
        gei_model,
        on_open_course_word=lambda _cid: None,
        on_open_lexicon_word=lambda _wid: None,
        on_move_character=moved.append,
    )
    detail_text = text_of(View(*top, *bottom))
    assert "有简化前字形（旧字体）：藝" in detail_text
    assert "字形易混提醒" in detail_text
    assert "芸芸众生" in detail_text
    next_btn = next(n for n in _walk(View(*bottom)) if getattr(n, "text", "") == "下一字")
    next_btn.on_press(next_btn)
    assert moved == ["働"]

    eki_model = views_display.build_kanji_detail_model("駅")
    course_jumps: list[str] = []
    lex_jumps: list[str] = []
    eki_top, _ = kanji_pages.build_kanji_detail_sections(
        eki_model,
        on_open_course_word=course_jumps.append,
        on_open_lexicon_word=lex_jumps.append,
    )
    course_btn = next(n for n in _walk(View(*eki_top)) if "駅（えき） · 车站" in getattr(n, "text", ""))
    course_btn.on_press(course_btn)
    assert course_jumps == ["word:jmdict:1175140:えき:sense:1"]


def test_library_words_and_learning_detail_wire_kanji_entries_and_supplement(fake_kanji_namespace, monkeypatch):
    _patch_fake_ui(monkeypatch)

    lib_model = LearningLibraryPageModel(
        family="word",
        query="",
        category="全部主题",
        categories=("全部主题",),
        library="全部内容库",
        library_names=("全部内容库",),
        multiple_libraries=False,
        show_all_words_button=True,
        count_line="共 1 项",
        other_tab_counts=(),
        next_item=None,
        entries=(),
        matched_ids=(),
        has_previous=False,
        has_next=False,
        previous_offset=0,
        next_offset=20,
        unavailable_heading=None,
        unavailable_rows=(),
        exposed_summary_items=(),
        page_feedback_fragment={},
    )
    called = []
    lib_handles = library_pages.build_learning_library_page(
        lib_model,
        on_open_kana=lambda _w: None,
        on_select_tab=lambda _t: None,
        on_filter=lambda _q, _c, _l: None,
        on_open_words=lambda _w: None,
        on_open_examples=lambda _w: None,
        on_open_ai=lambda _w: None,
        on_open_other_tab=lambda _t: None,
        on_enroll_next=lambda _i: None,
        on_open_detail=lambda _i: None,
        on_page_move=lambda _o: None,
        on_open_kanji_catalog=lambda _w=None: called.append("kanji"),
    )
    tools = next(n for n in _walk(View(*lib_handles.children)) if getattr(n, "text", "") == "工具")
    tools.on_press(tools)
    btn = next(n for n in _walk(View(*lib_handles.children)) if getattr(n, "text", "") == "汉字详解")
    btn.on_press(btn)
    assert called == ["kanji"]

    words = browse_pages.build_words_page(
        views_display.build_words_browse_model(),
        on_open_word_drill=lambda _w=None: None,
        on_search=lambda _w=None: None,
        on_toggle_help=lambda _w=None: None,
        on_prev=lambda _w=None: None,
        on_next=lambda _w=None: None,
        on_open_kanji_catalog=lambda _w=None: called.append("words_kanji"),
    )
    wbtn = next(n for n in _walk(View(*words.children)) if getattr(n, "text", "") == "汉字详解目录")
    wbtn.on_press(wbtn)
    assert called == ["kanji", "words_kanji"]

    sup_model = views_display.build_word_script_supplement_model("図書館")
    assert sup_model is not None
    sup_widgets = kanji_pages.build_word_script_supplement_card(sup_model, on_open_kanji=lambda _c: None)
    detail_model = LearningDetailPageModel(
        item={"id": "word:test:lib", "family": "word", "title": "図書館"},
        page_title="学习详情",
        title_role="study",
        verified_teaching=True,
        enrolled=False,
        unverified_notice=None,
        has_dependencies=False,
        action_label="加入学习",
    )
    children = detail_pages.build_detail_page(
        detail_model,
        feedback_nodes=(),
        reading_widgets=(),
        origin_widgets=(),
        teaching_widget=View(text="teaching"),
        example_widget=View(text="examples"),
        pitch_widget=None,
        audio_widget=None,
        original_notes_widget=View(text="notes"),
        personal_note_widgets=(),
        on_generate_examples=lambda _w: None,
        on_open_dependencies=lambda _w: None,
        on_enroll=lambda _w: None,
        on_open_diagnostic=lambda _w: None,
        on_open_references=lambda _w: None,
        kanji_supplement_widgets=sup_widgets,
    )
    detail_txt = text_of(View(*children))
    assert "汉字字形对照补充" in detail_txt
    assert "图书馆" in detail_txt and "圖書館" in detail_txt


def test_web_browse_handlers_expose_kanji_catalog_detail_and_word_supplement(fake_kanji_namespace):
    actions = {}
    navigated = []

    class FakeShell:
        def register_rebuilder(self, name, fn):
            pass

        def register_action(self, name, fn):
            actions[name] = fn

        def navigate(self, runtime, page, title, data, **kwargs):
            navigated.append((page, title, data, kwargs))

        def toast(self, msg):
            navigated.append(("toast", msg, {}, {}))

        def bump_content_generation(self):
            pass

        def open_dialog(self, **kwargs):
            pass

    shell = FakeShell()
    register_browse_handlers(shell)

    fake_repo = SimpleNamespace(
        historical_character_ids=lambda: ("駅", "安"),
        dialects_for_hanzi=lambda ch: [],
        historical_for_hanzi=lambda ch: [],
        variants_for_hanzi=lambda ch: [],
        get_word=lambda wid: (
            {"id": wid, "form": "図書館", "reading": "としょかん", "payload_json": "{}", "examples": []}
            if wid == "w1"
            else {"id": wid, "form": "ありがとう", "reading": "ありがとう", "payload_json": "{}", "examples": []}
        ),
    )
    fake_store = SimpleNamespace(get_setting=lambda *_a, **_k: None)
    fake_lstore = SimpleNamespace(
        get_item=lambda cid: (
            {"id": cid, "family": "word", "title": "図書館"}
            if cid == "word:lib"
            else {"id": cid, "family": "grammar", "title": "得る／得ない"}
        ),
        prerequisite_status=lambda cid: None,
    )
    runtime = SimpleNamespace(
        repo=fake_repo,
        store=fake_store,
        learning_store=fake_lstore,
        source_map={},
        platform=SimpleNamespace(capabilities=SimpleNamespace(viewport_width=400, font_scale=1.0), tts_ready=True),
    )

    actions["browse.character_catalog"](runtime, {"scope": "course", "query": "驿"})
    page, title, data, _ = navigated[-1]
    assert page == "character_catalog"
    assert title == "汉字详解目录"
    assert [it["character"] for it in data["items"]] == ["駅"]

    actions["browse.character_catalog"](runtime, {"scope": "course", "query": "规范简体"})
    assert navigated[-1][2]["items"] == [] and navigated[-1][2]["note_matches"] == 2
    actions["browse.character_catalog"](runtime, {"scope": "course", "query": "规范简体", "include_notes": True})
    assert [it["character"] for it in navigated[-1][2]["items"]] == ["語", "駅"]

    actions["browse.character_readings"](runtime, {"character": "駅"})
    page, title, data, _ = navigated[-1]
    assert page == "character_readings"
    assert data["profile"]["ja_pre_simplified"] == ["驛"]
    assert data["profile"]["zh_cn_simplified"] == ["驿"]

    actions["browse.word_detail"](runtime, {"id": "w1"})
    assert navigated[-1][2]["kanji_supplement"]["zh_cn_simplified_form"] == "图书馆"
    assert navigated[-1][2]["kanji_supplement"]["zh_traditional_form"] == "圖書館"

    actions["browse.word_detail"](runtime, {"id": "w_kana"})
    assert navigated[-1][2]["kanji_supplement"] is None

    actions["browse.learning_detail"](runtime, {"id": "word:lib"})
    assert navigated[-1][2]["kanji_supplement"]["zh_cn_simplified_form"] == "图书馆"

    actions["browse.learning_detail"](runtime, {"id": "grammar:eru"})
    assert navigated[-1][2]["kanji_supplement"] is None


def test_app_show_character_catalog_uses_kanji_catalog_when_loaded(fake_kanji_namespace, monkeypatch):
    from kanamemory.app import KanaMemory

    _patch_fake_ui(monkeypatch)
    app = SimpleNamespace(
        repo=SimpleNamespace(historical_characters=lambda: ["駅"]),
        screen=MagicMock(),
        show_character_catalog=MagicMock(),
        show_character_readings=MagicMock(),
        open_character_readings=MagicMock(),
        note=lambda text: View(text=text),
    )
    KanaMemory.show_character_catalog.__wrapped__(app)
    args = app.screen.call_args.args
    assert args[0] == "character_catalog"
    assert args[1] == "汉字详解目录"
    body = text_of(View(*args[2:]))
    assert "駅 · 简化前：驛 · 大陆简体：驿" in body

"""Tests for tools/preview_question_card.py (lightweight mobile screen simulator for agents)."""
from __future__ import annotations

import json
from pathlib import Path

import preview_question_card as preview


def _compact_reorder_entry():
    return {
        "key": "demo.reorder.001",
        "target_id": "grammar:particle_o:object",
        "kind": "grammar_reorder",
        "blocks": ["店員が", "コーヒーを", "テーブルに", "置きました。"],
        "hint": "店员把咖啡放在了桌子上。",
        "feedback": "店員がコーヒーをテーブルに置きました。\n店员把咖啡放在了桌子上。",
        "scenario": "cafe",
        "overlay": {"fold": True},
    }


def _compact_choice_entry():
    return {
        "key": "demo.choice.001",
        "target_id": "grammar:copula:past",
        "kind": "grammar_meaning",
        "prompt": "昨日は雨でした。",
        "task": "选出这句话的意思。",
        "choices": ["昨天是雨天。", "明天是雨天。", "昨天不是雨天。"],
        "answer": "昨天是雨天。",
        "feedback": "でした 表示过去肯定。",
        "option_notes": {
            "昨天是雨天。": "でした 对应过去的肯定判断。",
            "明天是雨天。": "昨日是昨天，不是明天。",
            "昨天不是雨天。": "否定需要用 じゃありませんでした。",
        },
        "glosses": [{"surface": "雨", "reading": "あめ", "meaning": "雨", "start": 3}],
        "scenario": "weather",
    }


def _compact_correction_entry():
    return {
        "key": "demo.corr.001",
        "target_id": "grammar:particle_o:object",
        "kind": "targeted_correction",
        "prompt": "私は日本語が勉強します。",
        "span": "日本語が",
        "task": "只修正标出部分，写完整句子。",
        "answer": "私は日本語を勉強します。",
        "accepted": ["わたしはにほんごをべんきょうします。"],
        "strict": True,
        "feedback": "勉強します的宾语用を。",
        "scenario": "study",
        "overlay": {
            "known_wrong": [
                {"answer": "にほんごを", "feedback": "只改了局部；本题需要输入完整句子。"}
            ]
        },
    }


def test_compact_reorder_normalizes_and_compares_folded_vs_expanded():
    q, extras = preview.normalize_card_input(_compact_reorder_entry())
    assert q["input_mode"] == "reorder"
    assert q["prompt"] == "店員が ＿＿ ＿＿ ＿＿"
    assert q["hint"] == "店员把咖啡放在了桌子上。"

    frames = preview.simulate_card_suite(
        q, extras, surface="both", answers=("@correct", "@wrong"), compare_expanded=True, known_mode="all"
    )
    # Course: collapsed question + expanded question + 2 results; Deck: collapsed + expanded + 2 results.
    course_qs = [f for f in frames if f.surface == "course" and f.screen_kind == "question"]
    assert len(course_qs) == 2
    collapsed, opened = course_qs
    assert any(n.kind == "hint_toggle" and n.expanded is False for n in collapsed.nodes)
    assert not any(n.kind == "hint_text" for n in collapsed.nodes)
    assert any(n.kind == "hint_toggle" and n.expanded is True for n in opened.nodes)
    assert any(n.kind == "hint_text" and "店员把咖啡放在了桌子上" in n.text for n in opened.nodes)
    assert opened.metrics["content_height_dp"] > collapsed.metrics["content_height_dp"]
    # Cue block omitted from clickable blocks on both course and deck (Audit B2 & B4).
    block_texts = [n.text for n in collapsed.nodes if n.kind == "block_button"]
    assert "店員が" not in block_texts
    assert "コーヒーを" in block_texts
    deck_qs = [f for f in frames if f.surface == "deck" and f.screen_kind == "question"]
    assert len(deck_qs) == 2
    assert deck_qs[0].input_mode == "reorder"


def test_choice_option_notes_hoists_chosen_wrong_and_renders_gloss():
    q, extras = preview.normalize_card_input(_compact_choice_entry())
    frames = preview.simulate_card_suite(
        q, extras, surface="both", answers=("@correct", "明天是雨天。"), known_mode="none"
    )
    q_frame = next(f for f in frames if f.surface == "course" and f.screen_kind == "question")
    assert any(n.kind == "gloss_line" and "雨：雨" in n.text for n in q_frame.nodes)

    wrong_course = next(f for f in frames if f.surface == "course" and f.screen_kind == "result" and "明天" in f.scenario)
    opt_node = next(n for n in wrong_course.nodes if n.kind == "option_notes")
    first_line = opt_node.text.splitlines()[0]
    assert "明天是雨天。" in first_line and "所选" in first_line

    wrong_deck = next(f for f in frames if f.surface == "deck" and f.screen_kind == "result" and "明天" in f.scenario)
    deck_exp = next(n for n in wrong_deck.nodes if n.kind in {"explanation", "option_notes"})
    assert "明天是雨天。" in deck_exp.text and "所选" in deck_exp.text


def test_targeted_correction_prominent_cue_overlay_known_wrong_and_keypad_toggle():
    q, extras = preview.normalize_card_input(_compact_correction_entry())
    frames = preview.simulate_card_suite(
        q,
        extras,
        surface="course",
        answers=("日本語を", "にほんごを", "watashihanihongowobenkyoushimasu", "@reveal", "@empty"),
        compare_expanded=True,
        known_mode="all",
    )
    q_collapsed, q_expanded = [f for f in frames if f.screen_kind == "question"]
    instr = next(n for n in q_collapsed.nodes if n.kind == "instruction")
    assert instr.text == "改错 · 修正高亮处或写完整句子"
    assert instr.bold is True and instr.font_size == 15.0
    inp = next(n for n in q_collapsed.nodes if n.kind == "text_input")
    assert "高亮部分或完整句子" in inp.extra["placeholder"]
    assert q_expanded.metrics["content_height_dp"] > q_collapsed.metrics["content_height_dp"] + 30
    kana_frames = preview.simulate_card_suite(
        q, extras, surface="course", answers=(), compare_expanded=True, known_mode="all", draft_text="わたし"
    )
    assert kana_frames[1].metrics["content_height_dp"] > kana_frames[0].metrics["content_height_dp"] + 200

    local_ok_res = next(f for f in frames if f.screen_kind == "result" and f.scenario == "日本語を")
    assert local_ok_res.grading["correct"] is True

    partial_res = next(f for f in frames if f.screen_kind == "result" and f.scenario == "にほんごを")
    assert partial_res.grading["correct"] is False
    assert any(n.kind == "known_wrong" and "完整句子" in n.text for n in partial_res.nodes)

    romaji_res = next(f for f in frames if f.screen_kind == "result" and "watashiha" in f.scenario)
    assert romaji_res.grading["correct"] is True

    empty_res = next(f for f in frames if f.screen_kind == "result" and "refused" in f.scenario)
    assert empty_res.grading["outcome"] == "refused"


def test_resolve_known_ids_before_mode_uses_built_main_route(monkeypatch):
    from kanamemory import learning_content, study_path_catalog

    items = learning_content.learning_items()
    route_ids = [
        e["content_id"] if isinstance(e, dict) else e
        for sec in study_path_catalog.flatten_sections(study_path_catalog.build_study_path([], items))
        for e in sec.get("entries", sec.get("items", ()))
        if isinstance(e["content_id"] if isinstance(e, dict) else e, str)
        and not (e["content_id"] if isinstance(e, dict) else e).startswith("kana:")
    ]
    assert len(route_ids) >= 1
    if len(route_ids) >= 3:
        target = route_ids[2]
        known = preview.resolve_known_ids(target, mode="before")
        assert route_ids[0] in known and route_ids[1] in known
        assert target not in known

    # Deterministic multi-lesson check that works identically on single-lesson demo packs.
    synthetic_path = {
        "stages": [
            {
                "id": "stage:s0",
                "units": [
                    {
                        "id": "unit:u0",
                        "sections": [
                            {
                                "id": "sec:0",
                                "entries": [
                                    {"content_id": "kana:a:hiragana"},
                                    {"content_id": "word:first"},
                                    {"content_id": "word:second"},
                                    {"content_id": "grammar:third"},
                                    {"content_id": "word:fourth"},
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    }
    monkeypatch.setattr(preview, "_ROUTE_ORDER_CACHE", None)
    monkeypatch.setattr(study_path_catalog, "build_study_path", lambda _kana, _items: synthetic_path)
    known = preview.resolve_known_ids("grammar:third", mode="before")
    assert {"kana:a:hiragana", "word:first", "word:second"} <= known
    assert "grammar:third" not in known and "word:fourth" not in known


def test_deck_self_check_expand_and_viewport_font_scale_sensitivity():
    q, extras = preview.normalize_card_input(_compact_correction_entry())
    frames = preview.simulate_card_suite(
        q, extras, surface="deck", answers=("@self_right", "@self_wrong"), compare_expanded=True, known_mode="all"
    )
    d_closed, d_open = [f for f in frames if f.screen_kind == "question"]
    assert d_closed.input_mode == "self_check"
    assert any(n.text == "显示答案" and n.expanded is False for n in d_closed.nodes)
    assert any(n.text == "答对了" for n in d_open.nodes)
    assert any(n.text == "还不会" for n in d_open.nodes)

    normal = preview.simulate_course_question(q, extras, width_dp=360, height_dp=780, font_scale=1.0, known_ids=frozenset())
    enlarged = preview.simulate_course_question(q, extras, width_dp=320, height_dp=640, font_scale=1.3, known_ids=frozenset())
    assert enlarged.metrics["content_height_dp"] > normal.metrics["content_height_dp"]


def test_compiled_variants_and_fields_json_cli_text_json_and_png(tmp_path: Path, capsys):
    variant_file = tmp_path / "sample.variants.json"
    fields_file = tmp_path / "sample.fields.json"
    png_dir = tmp_path / "pngs"

    q_tpl = preview._compile_compact_entry(_compact_choice_entry())
    variant_file.write_text(
        json.dumps(
            {
                "format": "kanamemory-template-variants",
                "version": 1,
                "variants": [
                    {
                        "key": "sample.k1",
                        "target_id": "grammar:copula:past",
                        "kind": "grammar_meaning",
                        "template": q_tpl,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    fields_file.write_text(
        json.dumps(
            {
                "sample.k1": {
                    "opens_after_reviews": 0,
                    "scenario_id": "weather",
                    "glosses": [{"surface": "昨日", "reading": "きのう", "meaning": "昨天", "start": 0}],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    rc = preview.main(
        [
            "--input",
            str(variant_file),
            "--fields",
            str(fields_file),
            "--answers",
            "@correct,@wrong",
            "--known-mode",
            "none",
            "--format",
            "json",
            "--png-dir",
            str(png_dir),
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["frames"]) == 3
    assert len(payload["pngs"]) == 3
    for png_str in payload["pngs"]:
        p = Path(png_str)
        assert p.is_file() and p.stat().st_size > 1000
        assert p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_installed_item_lookup_and_probe_reduced_word_result():
    from kanamemory import learning_content, learning_questions

    # Works identically on both full content packs (words + grammar) and public demo (grammar only).
    items = learning_content.learning_items()
    installed_item = next(
        (
            it for it in items
            if it.get("family") == "word"
            and (learning_questions.practice_templates(it) or learning_questions.question_kinds(it))
        ),
        None,
    ) or next(
        it for it in items
        if learning_questions.practice_templates(it) or learning_questions.question_kinds(it)
    )
    tpls = learning_questions.practice_templates(installed_item)
    kind = next(iter(tpls)) if tpls else learning_questions.question_kinds(installed_item)[0]
    q, extras = preview.load_installed_question(installed_item["id"], kind, variant=0)
    frames = preview.simulate_card_suite(
        q, extras, surface="course", answers=("@correct",), probe=True, include_detail=True, known_mode="before"
    )
    assert len(frames) == 3  # question, result, detail
    q_frame, _r_frame, d_frame = frames
    assert any("还不会" in n.text for n in q_frame.nodes if n.kind == "action_row")
    assert d_frame.screen_kind == "detail"
    rendered = preview.render_text_frame(q_frame)
    assert "┌" in rendered and "指标:" in rendered

    # Probe-reduced word result page (0.36.34 rule): deterministic even when demo has 0 word lessons.
    word_q = {
        "id": "preview-word-probe",
        "target_id": "word:synthetic:probe",
        "family": "word",
        "ability": "comprehension",
        "kind": "vocab_meaning",
        "input_mode": "choice",
        "prompt": "テスト",
        "choices": ["测试", "学习"],
        "answer": "测试",
        "feedback": "テスト：测试。",
    }
    w_frames = preview.simulate_card_suite(
        word_q,
        {"family": "word", "title": "テスト"},
        surface="course",
        answers=("@correct",),
        probe=True,
        include_detail=True,
        known_mode="none",
    )
    assert len(w_frames) == 3
    wq_frame, wr_frame, wd_frame = w_frames
    assert any("还不会" in n.text for n in wq_frame.nodes if n.kind == "action_row")
    assert any("暂不展开讲解" in n.text for n in wr_frame.nodes)
    assert wd_frame.screen_kind == "detail"


def test_authored_needs_merges_into_requirements_reader_and_toga_free_placeholder():
    from kanamemory import learning_content

    other_grammar = next(
        it["id"]
        for it in learning_content.learning_items()
        if it.get("family") == "grammar" and it["id"] != "grammar:particle_o:object"
    )
    entry = {
        **_compact_correction_entry(),
        "prompt": "A：誰が買いましたか。\nB：彼は買いました。",
        "span": "彼は",
        "answer": "彼が買いました",
        "accepted": ["かれがかいました"],
        "needs": [other_grammar],
    }
    q, extras = preview.normalize_card_input(entry)
    reqs = preview._requirements_reader(q, extras)()
    assert other_grammar in reqs
    frames = preview.simulate_card_suite(
        q, extras, surface="course", answers=("@correct",), compare_expanded=True, include_detail=True, known_mode="none"
    )
    d_frame = next(f for f in frames if f.screen_kind == "detail")
    assert any(n.kind == "section_heading" and "本题涉及的其他知识点" in n.text for n in d_frame.nodes)
    assert preview._safe_input_placeholder(q, native=True, romaji=True, group="罗马音") == "输入修正后的高亮部分或完整句子（罗马音）"

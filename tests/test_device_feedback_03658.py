"""Regression tests for 2026-12-05 device feedback Batch 1 fixes (synthetic / demo-safe).

Covers:
1. grammar_audio_meaning never spawns twins from Chinese scenario prompts (#2, #5),
   and produces leak-free context-preserving heard task lines (#9).
2. Completed historical practice guides (stage='done') and completed replacement chains
   remain valid across content-pack template updates during backup validation.
3. Performance invariants:
   - learning_questions._table_key ignores mutable runtime progress keys so _TABLES hits cleanly.
   - first_teaching_kana.direction_service reuses cached kana history across course-only writes.
4. multi_cloze normalizes ASCII numbered anchors （1）/（2） to （①）/（②） matching slot buttons,
   and furigana_ui uses tighter width for paired fullwidth brackets （）［］ (#3).
5. Reduced probe result page offers speaker + autoplay when safe (kana-only prompt or reading
   already tested/absent), while staying silent when a kanji prompt could spoil a pending
   reading probe (#7).
6. Reorder word-block chips pack multiple buttons per horizontal row while preserving order (#4 UI).
"""
from __future__ import annotations

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

from kanamemory import (
    cloze_presentation,
    course_answer_runtime,
    furigana_ui,
    learning_practice_policy as policy,
    learning_questions as lq,
    question_support,
    word_blocks,
)
from kanamemory.course_line import answer_display as display
from kanamemory.course_line.answer_display import AnswerButton, FeedbackModel
from kanamemory.course_line.answer_model import AnswerAction, AnswerActionKind
from kanamemory.course_line.ui import answer_pages
from kanamemory.learning_questions import PREFERENCE_VERSION, SOUND_PREFERENCE_VERSION
from kanamemory.question_kinds import grammar_audio_meaning as gam
from support import course_support as _cs
from support.app_fixtures import question_app as question_app, setup_app as setup_app  # noqa: F401
from support.fake_ui import View, descendants, text_of
from support.learning_fixtures import NOW, learning_app as learning_app  # noqa: F401


# ------------------------------------------------------------------ 1. grammar_audio_meaning (#2, #5, #9)

def test_chinese_scenario_prompts_never_spawn_grammar_audio_meaning_twins():
    item = {
        "id": "grammar:expression:synthetic_chigai",
        "family": "grammar",
        "domain": "expression",
        "title": "違います",
        "revision": "r1",
        "abilities": ["understanding"],
        "instruction": {"rule": "礼貌否定。", "example": "違います。"},
        "question_templates": {
            "grammar_meaning": [
                {
                    "prompt": "失物处人员拿出一把雨伞问是不是你丢的，你一看不是自己的，礼貌回答「違います」。",
                    "task": "这种说法对不对？",
                    "choices": ["对，礼貌纠正对方认错东西", "不对，这句话太粗鲁"],
                    "answer": "对，礼貌纠正对方认错东西",
                    "feedback": "说明。",
                    "input_mode": "choice",
                    "safe": True,
                },
                {
                    "prompt": "いいえ、違います。リンです。",
                    "task": "这句话里的本课表达是什么意思？",
                    "choices": ["不对，不是（礼貌地否定）", "晚安"],
                    "answer": "不对，不是（礼貌地否定）",
                    "feedback": "说明。",
                    "input_mode": "choice",
                    "safe": True,
                },
                {
                    "prompt": "A：この傘ですか。\nB：いいえ、違います。白い傘です。",
                    "task": "在失物处，工作人员拿出一把伞。B 的「違います」是什么意思？",
                    "choices": ["不对，不是这把", "这把伞就是我的"],
                    "answer": "不对，不是这把",
                    "feedback": "说明。",
                    "input_mode": "choice",
                    "safe": True,
                },
                {
                    "prompt": "こちらこそ、よろしくお願いします。",
                    "task": "句中「こちらこそ」对应本课的什么作用？",
                    "choices": ["把对方的关照还回去", "告别"],
                    "answer": "把对方的关照还回去",
                    "feedback": "说明。",
                    "input_mode": "choice",
                    "safe": True,
                },
            ]
        },
    }
    templates = lq.practice_templates(item)
    twins = templates["grammar_audio_meaning"]
    # Variant 0: Chinese scenario must NOT produce spoken audio_text (retired).
    assert twins[0]["audio_text"] == ""
    assert ("grammar_audio_meaning", 0) in lq.retired_practice_variants(item, templates)
    # Variant 1 (#9): clear expression-meaning task instead of vague whole-sentence wording.
    assert twins[1]["audio_text"] == "いいえ、違います。リンです。"
    assert twins[1]["task"] == gam.HEARD_TASK
    # Variant 2: scene context preserved while redacting the quoted Japanese expression.
    assert twins[2]["task"].startswith("在失物处，工作人员拿出一把伞。")
    assert "違います" not in twins[2]["task"]
    assert not gam.quotes_sentence(twins[2]["prompt"], twins[2]["task"])
    # Variant 3: role question uses HEARD_ROLE_TASK without quoting Japanese.
    assert twins[3]["task"] == gam.HEARD_ROLE_TASK
    assert "こちらこそ" not in twins[3]["task"]


# ------------------------------------------------------------------ 2. Historical done guide validation

def test_archived_done_guide_survives_template_evolution_while_active_guide_is_checked():
    item = {
        "id": "word:synthetic:archived_guide",
        "family": "word",
        "title": "母",
        "reading": "はは",
        "meaning": "母亲",
        "revision": "r1",
        "abilities": ["understanding", "use"],
        "instruction": {"rule": "名词。", "example": "母です。"},
        "question_templates": {
            "vocab_orthography": [
                {
                    "prompt": "ははです。",
                    "task": "选出写法。",
                    "choices": ["母", "父", "兄", "姉"],
                    "answer": "母",
                    "feedback": "母亲。",
                    "input_mode": "choice",
                    "practice": {
                        "schema_version": 1,
                        "task_family": "orthography",
                        "context_id": "ctx:new",
                        "scaffold": "recognition",
                        "target_spans": [{"start": 0, "end": 2, "quote": "はは"}],
                        "background_ids": [],
                        "reviewed": True,
                    },
                }
            ]
        },
    }
    old_guide = {
        "id": "guide:old:1",
        "target_id": item["id"],
        "revision": "r1",
        "family": "word",
        "kind": "vocab_orthography",
        "ability": "use",
        "variant": 0,
        "guided": True,
        "evidence_mode": "exposure_only",
        "input_mode": "choice",
        "prompt": "ははは病院で働きます。",
        "task": "选出标记词的写法。",
        "choices": ["エレベーター", "母", "カーテン", "経験"],
        "answer": "母",
        "feedback": "母亲。",
        "practice": {
            "schema_version": 1,
            "task_family": "orthography",
            "context_id": "ctx:old",
            "scaffold": "recognition",
            "target_spans": [{"start": 0, "end": 2, "quote": "はは"}],
            "background_ids": [],
            "reviewed": True,
        },
    }
    checkpoint = {"guide_question": old_guide, "guide_answer": "母", "guide_correct": True}
    # Active (not done) guide still enforces live template match.
    try:
        policy.validate_practice_guide(item["id"], "r1", checkpoint, item=item, validate_result=False)
        raised = False
    except ValueError:
        raised = True
    assert raised is True
    # Completed (stage='done') historical guide allows evolved templates while still checking structure.
    policy.validate_practice_guide(
        item["id"], "r1", checkpoint, item=item, validate_result=False, allow_archived_template=True
    )
    # Structural corruption is still rejected even when allow_archived_template=True.
    bad = deepcopy(checkpoint)
    bad["guide_question"]["answer"] = "不在选项里"
    try:
        policy.validate_practice_guide(
            item["id"], "r1", bad, item=item, validate_result=False, allow_archived_template=True
        )
        corrupt_rejected = False
    except ValueError:
        corrupt_rejected = True
    assert corrupt_rejected is True


# ------------------------------------------------------------------ 3. Template table cache key stability

def test_table_key_ignores_mutable_runtime_progress_fields():
    base = {
        "id": "word:synthetic:cache_key",
        "family": "word",
        "title": "店",
        "reading": "みせ",
        "meaning": "店",
        "revision": "r1",
        "abilities": ["understanding", "reading"],
    }
    with_runtime_a = {**base, "stage": "intro", "checkpoint": {"feedback_exposed_at_utc": "2026-12-05T00:00:00+00:00"}, "units": []}
    with_runtime_b = {**base, "stage": "done", "checkpoint": {"feedback_exposed_at_utc": "2026-12-05T01:00:00+00:00"}, "units": [{"unit_id": "u1"}]}
    assert lq._table_key(base) == lq._table_key(with_runtime_a) == lq._table_key(with_runtime_b)


# ------------------------------------------------------------------ 4. multi_cloze anchor & bracket width (#3)

def test_multi_cloze_normalizes_ascii_anchors_and_keeps_fullwidth_blank_cell_width():
    q = {
        "id": "q:mc:1",
        "target_id": "word:synthetic:mada",
        "family": "word",
        "kind": "vocab_context_choice",
        "input_mode": "multi_cloze",
        "strict": True,
        "prompt": "（1）は（2）宿題が終わっていません。",
        "task": "文脈で選ぶ",
        "choices": [],
        "answer": 'cloze1:["今","まだ"]',
        "accepted_answers": ['cloze1:["今","まだ"]'],
        "multi_cloze": {
            "version": 1,
            "slots": [
                {"id": "slot1", "start": 0, "end": 3, "quote": "（1）", "choices": ["今", "昨日"],
                 "target_id": "word:synthetic:ima", "ability": "understanding", "role": "background"},
                {"id": "slot2", "start": 4, "end": 7, "quote": "（2）", "choices": ["まだ", "もう"],
                 "target_id": "word:synthetic:mada", "ability": "understanding", "role": "primary"},
            ],
            "accepted_combinations": [["今", "まだ"]],
        },
    }
    base = question_support.prompt_support(q)
    plan = cloze_presentation.draft_prompt_plan(q, {}, base)
    assert plan["prompt"] == "（①）は（②）宿題が終わっていません。"
    # Fullwidth blank markers （　） and （①） must keep full 3-cell CJK width so Android's
    # serif study font never wraps opening/closing brackets across two lines.
    assert furigana_ui._text_width("（　）", 20, 1.0) == furigana_ui._text_width("あああ", 20, 1.0)
    assert furigana_ui._text_width("（①）", 20, 1.0) == furigana_ui._text_width("あああ", 20, 1.0)
    assert furigana_ui._text_width("①", 11, 1.0) == furigana_ui._text_width("あ", 11, 1.0)


# ------------------------------------------------------------------ 5. Reduced probe result safe audio (#7)

def test_reduced_probe_result_speaks_for_kana_prompt_but_not_for_kanji_with_pending_reading_probe(learning_app):
    app = learning_app
    app.platform.tts_ready = True
    kinds = ["vocab_meaning", "vocab_reading_choice", "vocab_reading", "vocab_usage"]
    app.store.set_setting("learning_preferences_v1", {"enabled": kinds, SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION})

    kana_prompt_word = {
        "id": "word:synthetic:ie_kana",
        "content_id": "word:synthetic:ie_kana",
        "family": "word",
        "title": "家",
        "reading": "いえ",
        "meaning": "房屋；家",
        "revision": "1",
        "abilities": ["understanding", "reading", "use"],
        "source_ids": ["test"],
        "instruction": {"summary": "房屋；家", "rule": "名词。", "steps": [], "example": "家です。", "translation": "是家。", "prerequisite": "", "contrast": ""},
        "question_templates": {
            "vocab_meaning": [{"prompt": "いえ", "answer": "房屋；家", "choices": ["房屋；家", "别的"], "feedback": "家。", "input_mode": "choice", "safe": True}],
            "vocab_reading": [{"prompt": "家", "answer": "いえ", "input_mode": "text", "feedback": "家。", "strict": True}],
            "vocab_usage": [{"prompt": "（家）＿＿です。", "answer": "いえ", "task": "填空", "input_mode": "text", "feedback": "家。", "strict": True}],
        },
    }
    kanji_prompt_word = {
        "id": "word:synthetic:mise_kanji",
        "content_id": "word:synthetic:mise_kanji",
        "family": "word",
        "title": "店",
        "reading": "みせ",
        "meaning": "商店",
        "revision": "1",
        "abilities": ["understanding", "reading", "use"],
        "source_ids": ["test"],
        "instruction": {"summary": "商店", "rule": "名词。", "steps": [], "example": "店です。", "translation": "是店。", "prerequisite": "", "contrast": ""},
        "question_templates": {
            "vocab_meaning": [{"prompt": "店", "answer": "商店", "choices": ["商店", "别的"], "feedback": "店。", "input_mode": "choice", "safe": True}],
            "vocab_reading": [{"prompt": "店", "answer": "みせ", "input_mode": "text", "feedback": "店。", "strict": True}],
            "vocab_usage": [{"prompt": "（店）＿＿です。", "answer": "みせ", "task": "填空", "input_mode": "text", "feedback": "店。", "strict": True}],
        },
    }
    app.learning_store.enroll([kana_prompt_word, kanji_prompt_word])

    # Kana-prompt understanding probe -> reduced result page CAN safely show speaker + autoplay!
    q_kana = {"id": "q-k", "target_id": kana_prompt_word["id"], "family": "word", "kind": "vocab_meaning", "prompt": "いえ", "answer": "房屋；家"}
    assert course_answer_runtime._reduced_audio_safe(app, q_kana) is True

    # Kanji-prompt understanding probe with pending reading probe -> MUST stay silent (no spoiler).
    q_kanji = {"id": "q-j", "target_id": kanji_prompt_word["id"], "family": "word", "kind": "vocab_meaning", "prompt": "店", "answer": "商店"}
    assert course_answer_runtime._reduced_audio_safe(app, q_kanji) is False

    # Reading probe itself -> safe to speak on reduced result page before use probe.
    q_read = {"id": "q-r", "target_id": kanji_prompt_word["id"], "family": "word", "kind": "vocab_reading", "prompt": "店", "answer": "みせ"}
    assert course_answer_runtime._reduced_audio_safe(app, q_read) is True


# ------------------------------------------------------------------ 6. Reorder chip row packing (#4 UI)

def test_reorder_pack_block_rows_places_multiple_chips_per_row_in_order():
    captions = ["駅", "から", "友達と", "歩きました。"]
    rows = word_blocks.pack_block_rows(captions, available_width=328.0, font_scale=1.0)
    # All indices appear once in original order.
    flat = [idx for row in rows for idx, _ in row]
    assert flat == [0, 1, 2, 3]
    # Multiple short chips pack onto the same row (fewer rows than 1-per-line!).
    assert len(rows) < len(captions)
    assert len(rows[0]) >= 2

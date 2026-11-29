"""Result-page option_notes for derived kinds (grammar_audio_meaning) and dynamic SOUND_KINDS."""
from __future__ import annotations

import pytest

from kanamemory import learning_content, learning_questions as lq, word_sound_questions as ws
from kanamemory.material_review import item_fingerprint
from kanamemory.result_explanations import option_notes_text, shown_option_notes


@pytest.mark.parametrize(
    ("target", "option", "expected"),
    [
        ("きっぷ", "ぎっぷ", "清浊音混淆（应为「き」而非「ぎ」）"),
        ("きっぷ", "きっふ", "半浊音混淆（应为「ぷ」而非「ふ」）"),
        ("きっぷ", "きぷ", "漏了促音「っ」"),
        ("てがみ", "てっがみ", "多了促音「っ」"),
        ("じょうぶ", "じょぶ", "漏了长音「う」"),
        ("かいいん", "かいん", "漏了长音「い」"),
        ("てがみ", "てがあみ", "多了长音「あ」"),
        ("じょうぶ", "じようぶ", "拗音大小写混淆（应为「ょ」而非「よ」）"),
        ("コーヒー", "コヒー", "漏了长音符「ー」"),
        ("コヒー", "コーヒー", "多了长音符「ー」"),
        ("みず", "みち", None),
    ],
)
def test_near_miss_reason_classifies_single_step_kana_confusions(target, option, expected):
    assert ws.near_miss_reason(target, option) == expected


def test_grammar_audio_meaning_inherits_option_notes_from_source_context(monkeypatch):
    item = {
        "id": "grammar:expression:t_opt",
        "family": "grammar",
        "domain": "expression",
        "title": "おやすみ",
        "revision": "r1",
        "abilities": ["understanding"],
        "question_templates": {},
    }
    raw = {
        "prompt": "A：もう遅いね。\nB：うん、おやすみ。",
        "task": "选择句子中「おやすみ」的意思。",
        "answer": "晚安",
        "choices": ["晚安", "早上好", "再见", "谢谢"],
        "input_mode": "choice",
        "feedback": "おやすみ 表示晚安。",
        "safe": True,
        "strict": True,
        "practice": {
            "schema_version": 1,
            "task_family": "grammar_in_context",
            "context_id": "ctx:expr:1",
            "scaffold": "recognition",
            "target_spans": [{"start": 14, "end": 18, "quote": "おやすみ"}],
            "background_ids": [],
            "reviewed": True,
        },
    }
    sha = lq.template_fingerprint(raw)
    fp = item_fingerprint(item)
    pack = {
        "schema_version": 1,
        "items": {
            item["id"]: {
                "item_fingerprint": fp,
                "item_revision": item["revision"],
                "templates": {"grammar_meaning": [raw]},
                "contexts": {
                    sha: {
                        "background_glosses": [],
                        "option_notes": {
                            "晚安": "临睡前互道的晚安。",
                            "早上好": "早晨问候是「おはよう」。",
                            "再见": "普通分别不说「おやすみ」。",
                            "谢谢": "道谢应说「ありがとう」。",
                        },
                    }
                },
                # Historical record with same item_revision but no option_notes must not shadow current record.
                "history": {
                    "old_fp": {
                        "item_fingerprint": "old_fp",
                        "item_revision": item["revision"],
                        "templates": {"grammar_meaning": [raw]},
                        "contexts": {sha: {"background_glosses": []}},
                    }
                },
            }
        },
    }
    monkeypatch.setattr(lq, "_PRACTICE", pack)
    q = lq.build_learning_question(item["id"], "grammar_audio_meaning", item=item, apply_review=False)
    assert "option_notes" not in q
    assert "practice_source" not in q
    assert lq.reviewed_practice_context(q) is None  # stays hidden before answer
    notes = lq.reviewed_option_notes(q)
    assert notes["晚安"] == "临睡前互道的晚安。"
    assert notes["早上好"] == "早晨问候是「おはよう」。"
    lines = option_notes_text(q, answered_text="早上好").splitlines()
    assert lines[0] == "「早上好」（所选）：早晨问候是「おはよう」。"
    assert "「晚安」（正解）：临睡前互道的晚安。" in lines


def test_sound_kinds_generate_dynamic_option_notes(monkeypatch):
    catalog = [
        {"id": "word:t:kippu", "family": "word", "title": "切符", "reading": "きっぷ", "meaning": "票；车票",
         "revision": "r1", "abilities": ["reading", "understanding"]},
        {"id": "word:t:kirai", "family": "word", "title": "嫌い", "reading": "きらい", "meaning": "讨厌",
         "revision": "r1", "abilities": ["reading", "understanding"]},
        {"id": "word:t:michi", "family": "word", "title": "道", "reading": "みち", "meaning": "路；道路",
         "revision": "r1", "abilities": ["reading", "understanding"]},
        {"id": "word:t:kaze", "family": "word", "title": "風", "reading": "かぜ", "meaning": "风",
         "revision": "r1", "abilities": ["reading", "understanding"]},
        {"id": "word:t:fuu", "family": "word", "title": "風", "reading": "ふう", "meaning": "风格；方式",
         "revision": "r1", "abilities": ["reading", "understanding"]},
    ]
    by_id = {it["id"]: it for it in catalog}
    monkeypatch.setattr(lq, "get_learning_item", lambda cid: by_id.get(cid))
    monkeypatch.setattr(learning_content, "learning_item_views", lambda family=None: catalog if family in (None, "word") else [])
    monkeypatch.setattr(learning_content, "learning_item_view", lambda cid: by_id.get(cid))
    monkeypatch.setattr(lq, "_word_pool", lambda: ws.word_pool(catalog))
    lq._word_option_index.cache_clear()
    try:
        # 1. vocab_audio_word: single-meaning distractor + homograph distractor with two readings.
        q_audio = {
            "kind": ws.AUDIO_WORD,
            "input_mode": "choice",
            "target_id": "word:t:kippu",
            "content_id": "word:t:kippu",
            "answer": "切符",
            "choices": ["切符", "嫌い", "道", "風"],
            "options": ["切符", "嫌い", "道", "風"],
            "variant": 0,
        }
        plain_audio = option_notes_text(q_audio, answered_text="嫌い")
        audio_lines = plain_audio.splitlines()
        assert audio_lines[0] == "「嫌い」（所选）：讨厌。"
        assert "「切符」（正解）：票；车票。" in audio_lines
        assert "「道」：路；道路。" in audio_lines
        assert "「風」：读作 かぜ：风；读作 ふう：风格；方式。" in audio_lines
        rendered_audio = shown_option_notes(q_audio, answered_text="嫌い")
        assert "嫌（きら）い" in rendered_audio and "切符（きっぷ）" in rendered_audio

        # 2. vocab_reading_choice: phonetic near-misses + catalog word reading distractor.
        q_read = {
            "kind": ws.READING_CHOICE,
            "input_mode": "choice",
            "target_id": "word:t:kippu",
            "content_id": "word:t:kippu",
            "answer": "きっぷ",
            "choices": ["きっぷ", "きぷ", "ぎっぷ", "みち"],
            "options": ["きっぷ", "きぷ", "ぎっぷ", "みち"],
            "variant": 0,
        }
        plain_read = option_notes_text(q_read, answered_text="きぷ")
        read_lines = plain_read.splitlines()
        assert read_lines[0] == "「きぷ」（所选）：漏了促音「っ」，非本题读音。"
        assert "「きっぷ」（正解）：本题正确读音（票；车票）。" in read_lines
        assert "「ぎっぷ」：清浊音混淆（应为「き」而非「ぎ」），非本题读音。" in read_lines
        assert "「みち」：这是「道」（路；道路）的读音，非本题读音。" in read_lines
    finally:
        lq._word_option_index.cache_clear()

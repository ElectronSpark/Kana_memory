"""Visual hierarchy for two-line Chinese vocab_recall prompts (<meaning>\\n<example context>)."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from kanamemory.question_support import build_prompt_block, vocab_recall_meaning_context
from kanamemory.ui_theme import MUTED


def _recall(prompt, **extra):
    return {
        "id": "q-recall",
        "target_id": "word:jmdict:1587040:いう:jmdict:1587040:sense:1",
        "kind": "vocab_recall",
        "prompt": prompt,
        "task": "写出本课所学的单词基本形，可用本课汉字写法或假名。",
        "answer": "言う",
        "accepted_answers": ["言う", "いう"],
        "input_mode": "text",
        **extra,
    }


@pytest.mark.parametrize("prompt, expected", [
    ("说\n早上我对家人说“早上好”。", ("说", "早上我对家人说“早上好”。")),
    ("问候；打招呼\n每天早上对家人说“早上好”。", ("问候；打招呼", "每天早上对家人说“早上好”。")),
    ("七（也读 しち）\n我写了“七”。", ("七（也读 しち）", "我写了“七”。")),
    ("测验；考试\n在教室参加考试。", ("测验；考试", "在教室参加考试。")),
])
def test_two_line_chinese_vocab_recall_splits_meaning_and_example_context(prompt, expected):
    q = _recall(prompt)
    assert vocab_recall_meaning_context(q) == expected


@pytest.mark.parametrize("q", [
    _recall("酒店"),
    _recall("（　）を見せてください。", practice={"schema_version": 1, "task_family": "word_form_recall",
                                              "context_id": "c1", "scaffold": "retrieval"}),
    _recall("A：田中さんはもう帰りましたか。\nB：まだ（　）。",
            practice={"schema_version": 1, "task_family": "expression_recall",
                      "context_id": "c2", "scaffold": "retrieval"}),
    {**_recall("说\n早上我对家人说“早上好”。"), "kind": "vocab_usage"},
])
def test_non_matching_prompts_keep_single_block(q):
    assert vocab_recall_meaning_context(q) is None


def test_build_prompt_block_promotes_meaning_and_demotes_example_context():
    q = _recall("说\n早上我对家人说“早上好”。")
    before = deepcopy(q)
    block = build_prompt_block(SimpleNamespace(), q, size=20)
    assert q == before
    assert len(block.children) == 2
    primary, secondary = block.children
    assert str(primary.text) == "说"
    assert primary.style.font_size == 20
    assert primary.style.font_weight == "bold"
    from travertino.colors import Color
    assert str(secondary.text) == "例句语境：早上我对家人说“早上好”。"
    assert secondary.style.font_size == 14
    assert secondary.style.color == Color.parse(MUTED)

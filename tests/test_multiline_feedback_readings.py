"""Only a checked, unchanged feedback line can use its full-field offsets."""
import pytest

from kanamemory import learning_content, learning_questions, question_readings, result_readings
from kanamemory.result_explanations import shown_course_explanation
from kanamemory.result_readings import annotate_explanation


@pytest.fixture
def bind(monkeypatch):
    item = {"id": "lesson", "revision": "v1"}
    monkeypatch.setattr(learning_content, "get_learning_item", lambda cid: item)
    monkeypatch.setattr(learning_content, "learning_item_view", lambda cid: item)
    monkeypatch.setattr(result_readings, "_course_word", lambda *args: None)

    def make(text, *positions, options=None):
        kind = "vocab_usage"
        raw = dict(prompt="ドアが開く。", task="選ぶ", answer="ドア", feedback=text, choices=["ドア", "開く"])
        key = learning_questions.template_fingerprint(raw)
        source = dict(schema_version=1, template_sha256=key, item_fingerprint="a" * 64)
        monkeypatch.setattr(learning_questions, "question_template", lambda *args: (item, raw))
        monkeypatch.setattr(learning_questions, "_practice_source", lambda *args: source)
        row = {"fields": {"prompt": [[3, 4, "あ", -1]], "feedback": [
            [a, b, "ひら", -1] for a, b in positions]}, "options": options or {}}
        monkeypatch.setattr(question_readings, "_READINGS", {
            "schema_version": 1, "items": {"lesson": {kind: {key: row}}}})
        return dict(raw, content_id="lesson", target_id="lesson", revision="v1", kind=kind,
                    variant=0, ability="use", practice_source=source.copy())
    return make


def test_positions_survive_kana_echo_removal_on_another_line(bind):
    text = "コンサート（コンサート）：音乐会\n\n「コンサートを開く」\nドアが開く。"
    start = text.index("開")
    q = bind(text, (start, start + 1))
    assert shown_course_explanation(q) == "コンサート：音乐会\n\n「コンサートを開（ひら）く」\nドアが開（あ）く。"
    assert q["feedback"] == text
    for other in (text.splitlines()[2], text.replace("音乐会", "演出"), "「コンサートを開く」\nドアが開く。"):
        assert "ひら" not in annotate_explanation(q, other)


def test_positions_are_line_local_and_never_borrowed_by_duplicates(bind):
    text = "開く。\n開く。\n「会を開く」\n開くよ"
    first, last = text.index("開く」"), text.rindex("開")
    q = bind(text, (0, 1), (first, first + 1), (last, last + 1))
    assert annotate_explanation(q, text) == "開（あ）く。\n開（あ）く。\n「会を開（ひら）く」\n開（ひら）くよ"


@pytest.mark.parametrize("span", [(0, 2), (1, 3), (0, 3)])
def test_span_touching_the_line_break_is_not_projected(bind, span):
    text = "開\n開く。"
    assert "ひら" not in annotate_explanation(bind(text, span), text)


def test_stale_or_edited_snapshot_cannot_borrow_a_feedback_line(bind):
    text = "会を開く。\nドアが開く。"
    q = bind(text, (2, 3))
    assert "ひら" in annotate_explanation(q, text)
    for changes in (dict(revision="old"), dict(content_revision="old"), dict(prompt="別の問題"),
                    dict(task="別"), dict(answer="鍵"), dict(choices=["鍵", "開く"]), dict(feedback="別\n会を開く。"),
                    dict(practice_source=dict(q["practice_source"], item_fingerprint="b" * 64)),
                    dict(local_edit={"fields": ["feedback"]})):
        assert "ひら" not in annotate_explanation(dict(q, **changes), text)


def test_options_prompt_and_written_readings_keep_priority(bind):
    text = "「開く」\nドアが開く。\n開（あ）く。\n開く（あく）。"
    q = bind(text, *((i, i + 1) for i, c in enumerate(text) if c == "開"),
             options={"開く": [[0, 1, "あ", -1]]})
    assert annotate_explanation(q, text) == "「開（あ）く」\nドアが開（あ）く。\n開（あ）く。\n開く（あく）。"
    assert annotate_explanation(bind("開く。", (0, 1)), "開く。") == "開（ひら）く。"

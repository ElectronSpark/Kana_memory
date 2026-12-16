"""Native targeted exercises, with synthetic rows and no external assistant."""
import asyncio
from copy import deepcopy
import sqlite3
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory import answer_autoplay, tutor_runtime as rt
from kanamemory.tutor.model import TUTOR_BUSY_STATUS
from kanamemory.tutor_store import _draft
from support.app_fixtures import question_app, setup_app
from support.fake_ui import descendants
from support.learning_fixtures import click, learning_app


def row(key="one", **fields):
    q = dict(id=key, target_id="grammar:synthetic", family="grammar", input_mode="text", kind="grammar_cloze",
             prompt="これは（　）です。", task="用假名补全句子。", choices=[], answer="カメラ")
    q.update(fields)
    return dict(id=key, question=q, draft={"presented": True}, result=None)


@pytest.fixture
def app(learning_app, monkeypatch):
    a = learning_app
    monkeypatch.setattr(answer_autoplay, "autoplay_prompt", Mock(return_value=False))
    a.rows = {}
    a.locked = set()

    def save(key, state):
        if key in a.locked:
            raise sqlite3.OperationalError("database is locked")
        current = a.rows[key]
        current["draft"].update(_draft(state, current["question"]))
        return deepcopy(current["draft"])

    a.db_tutor = Mock()
    a.db_tutor.save_draft.side_effect = save
    a.tutor_store = lambda: a.db_tutor
    a.open_tutor_question = Mock()
    a._tutor_context = lambda: {"scope": {}}
    a._tutor_row = a.rows.get
    a.show_tutor_feedback = Mock()
    return a


def show(app, current):
    app.rows[current["id"]] = current
    app.show_tutor_question(deepcopy(current))


def enter(app, text):
    field = rt.answer_input(app)
    field.value = text
    field.on_change(field)


def buttons(app):
    return {w.text: w for w in descendants(app.body) if w.on_press}


def texts(app):
    return [w.text for w in descendants(app.body) if w.text]


def test_tutor_focus_request_only_valid_for_mounted_input(app, monkeypatch):
    from kanamemory import ui_components as u
    focus = Mock()
    monkeypatch.setattr(u, "focus_answer", focus)
    show(app, row())
    field, active = focus.call_args.args
    assert field is rt.answer_input(app) and active()
    show(app, row())
    assert not active() and focus.call_args.args[1]()
    show(app, row("pick", input_mode="choice", choices=["甲", "乙"]))
    assert focus.call_count == 2


def test_tutor_reentry_keeps_raw_script_and_two_pending_inputs_until_unlock(app):
    app.loop.call_later = Mock()
    one, two = row(), row("two")
    show(app, one)
    old = buttons(app)
    enter(app, "kamera")
    click(app, "あいう")
    app.locked.add("one")
    assert app.flush_tutor_answer_draft() is False
    show(app, two)
    enter(app, "neko")
    assert app.flush_tutor_answer_draft() is False
    assert rt.peek_answer_draft(app).pending_count == 2
    one["draft"]["hint_used"] = True
    show(app, one)
    assert rt.answer_input(app).value == "kamera" and "カメラ" in texts(app)
    assert rt.answer_state(app)["hint_used"]
    for name in ("提交", "显示答案", "问 AI", "あいう"):
        old[name].on_press(old[name])
    app.open_tutor_question.assert_not_called()
    app.db_tutor.submit.assert_not_called()
    assert rt.answer_input(app).kana_script == "katakana"
    click(app, "提交")
    assert rt.status(app).text == TUTOR_BUSY_STATUS
    app.db_tutor.submit.assert_not_called()
    app.locked.clear()
    click(app, "提交")
    assert one["draft"]["answer"] == "kamera" and one["draft"]["kana_script"] == "katakana"
    assert two["draft"]["answer"] == "neko" and "kana_script" not in two["draft"]
    assert not rt.peek_answer_draft(app).pending_count
    assert app.db_tutor.submit.call_args.args[:2] == ("one", "カメラ")


def test_tutor_never_uses_a_stored_gloss_to_give_away_a_public_gap(app):
    current = row(gloss="相机（カメラ）")
    show(app, current)
    assert all("相机" not in line and "カメラ" not in line for line in texts(app))
    assert current["question"]["gloss"] == "相机（カメラ）"
    assert "提交" in buttons(app)


def test_tutor_keeps_choices_hidden_until_replay_after_focus_denial(app):
    from kanamemory.platform_android import AudioFocusDenied

    current = row(kind="vocab_audio_word", input_mode="choice", prompt="非公开", audio_text="ほん",
                  choices=["本", "日"], answer="本")
    show(app, current)
    app.platform.play.side_effect = [AudioFocusDenied("denied"), None]
    click(app, "🔊")
    assert "点喇叭重试" in rt.status(app).text and "本" not in buttons(app)
    assert not current["draft"].get("audio_ok")
    click(app, "🔊")
    assert current["draft"]["audio_ok"] and not rt.status(app).text and "本" in buttons(app)
    app.db_tutor.submit.assert_not_called()


def test_tutor_uses_only_successfully_saved_audio_and_skips_hidden_transcript(app):
    current = row(kind="vocab_audio_word", input_mode="choice", prompt="非公开", audio_text="ほん",
                  gloss="隐藏解释", choices=["本", "日"], answer="本")
    show(app, current)
    stale = buttons(app)
    show(app, current)
    stale["🔊"].on_press(stale["🔊"])
    app.platform.play.assert_not_awaited()
    assert not {"本", "日", "非公开", "隐藏解释"} & set(texts(app))
    reveal = buttons(app)["显示答案"]
    assert not reveal.enabled
    reveal.on_press(reveal)
    app.db_tutor.submit.assert_not_called()
    app.locked.add("one")
    click(app, "🔊")
    assert "未保存" in rt.status(app).text and "本" not in buttons(app)
    app.locked.clear()
    click(app, "🔊")
    assert not rt.status(app).text and "本" in buttons(app) and reveal.enabled
    assert current["draft"]["audio_ok"]
    old = buttons(app)["本"]
    show(app, current)
    old.on_press(old)
    app.db_tutor.submit.assert_not_called()
    click(app, "本")
    assert app.db_tutor.submit.call_args.args[:2] == ("one", "本")


@pytest.mark.parametrize("flag", [{"prompt_visible": False}, {"has_hidden_transcript": True}, {"audio_only": True}])
def test_tutor_preserves_hidden_stimulus_without_reconstructing_audio(app, flag):
    current = row(kind="listening_comprehension", input_mode="choice", prompt="本を買った。",
                  task="听句子回答：谁说了「本を買った」？", gloss="隐藏解释", choices=["小明", "小王"], **flag)
    show(app, current)
    assert "这道题缺少录音，本题不计分。" in texts(app)
    assert not any("本を" in line or "隐藏解释" in line for line in texts(app))
    assert "🔊" not in buttons(app)
    app.play_tutor_prompt(row_id="one")
    app.platform.play.assert_not_awaited()
    app.submit_tutor_answer("小明", row_id="one")
    app.db_tutor.submit.assert_not_called()
    assert not {"小明", "小王", "显示答案"} & set(buttons(app))
    app.continue_tutor = Mock()
    stale = buttons(app)["跳过听力"]
    show(app, current)
    stale.on_press(stale)
    app.db_tutor.skip_unavailable_input.assert_not_called()
    app.db_tutor.skip_unavailable_input.side_effect = [sqlite3.OperationalError("database is locked"), None]
    click(app, "跳过听力")
    assert "暂未跳过" in rt.status(app).text
    app.continue_tutor.assert_not_called()
    click(app, "跳过听力")
    app.db_tutor.skip_unavailable_input.assert_called_with("one")
    app.continue_tutor.assert_called_once_with()


def test_tutor_interrupted_playback_never_unlocks_new_page(app):
    current = row(kind="vocab_audio_word", input_mode="choice", audio_text="ほん", choices=["本", "日"], answer="本")
    show(app, current)

    async def interrupted(_text):
        show(app, current)
        await asyncio.sleep(0)

    app.platform.play = AsyncMock(side_effect=interrupted)
    click(app, "🔊")
    assert "本" not in buttons(app) and not current["draft"].get("audio_ok")
    app.db_tutor.save_draft.assert_not_called()


@pytest.mark.parametrize("legacy", [False, True])
def test_tutor_reorder_hides_one_fixed_position_recovers_from_lock_and_guards_old_undo(app, legacy):
    current = row(kind="grammar_reorder", input_mode="reorder", prompt="はい、 ＿＿ ＿＿",
                  choices=["はい、", "はい、", "どうぞ。"], answer="はい、はい、どうぞ。")
    if legacy:
        current["draft"]["parts"] = [0]
    show(app, current)
    assert texts(app).count("はい、") == 1
    assert not buttons(app)["提交（还差 2 块）"].enabled
    old = buttons(app)["撤回末项"]
    assert not old.enabled
    app.locked.add("one")
    click(app, "はい、")
    assert "尚未保存" in rt.status(app).text and buttons(app)["はい、"].enabled
    app.locked.clear()
    click(app, "はい、")
    assert current["draft"]["parts"] == ([0, 1] if legacy else [1])
    old.on_press(old)
    assert not buttons(app)["はい、"].enabled
    click(app, "どうぞ。")
    click(app, "撤回末项")
    assert not buttons(app)["提交（还差 1 块）"].enabled
    click(app, "どうぞ。")
    click(app, "提交")
    assert app.db_tutor.submit.call_args.args[1] == ("はい、はい、どうぞ。" if legacy else "はい、どうぞ。")


def test_tutor_swapped_prefix_only_changes_after_successful_undo(app):
    current = row(kind="grammar_reorder", input_mode="reorder", prompt="はい、 ＿＿ ＿＿",
                  choices=["はい、", "はい、", "どうぞ。"], answer="はい、はい、どうぞ。")
    current["draft"]["parts"] = [1, 0]
    show(app, current)
    app.locked.add("one")
    click(app, "撤回末项")
    assert current["draft"]["parts"] == [1, 0]
    app.locked.clear()
    click(app, "撤回末项")
    assert current["draft"]["parts"] == [0]
    assert not buttons(app)["撤回末项"].enabled
    assert buttons(app)["はい、"].enabled
    assert not buttons(app)["提交（还差 2 块）"].enabled


@pytest.mark.parametrize("bad", ["あ" * 4001, "な\u200bに", "かな\x00"])
def test_unstorable_tutor_input_keeps_last_valid_draft_and_can_be_corrected(app, bad):
    app.loop.call_later = Mock()
    current = row()
    show(app, current)
    enter(app, "kame")
    enter(app, bad)
    click(app, "提交")
    assert "尚未保存" in rt.status(app).text
    assert rt.answer_input(app).value == bad
    assert current["draft"]["answer"] == "kame"
    app.db_tutor.submit.assert_not_called()
    enter(app, "kamera")
    assert not rt.status(app).text
    click(app, "提交")
    assert app.db_tutor.submit.call_args.args[1] == "かめら"
    assert current["draft"]["answer"] == "kamera"


def test_tutor_without_timer_retries_failed_write_before_grading(app):
    current = row()
    show(app, current)
    app.locked.add("one")
    enter(app, "kamera")
    click(app, "提交")
    app.db_tutor.submit.assert_not_called()
    assert rt.status(app).text == TUTOR_BUSY_STATUS
    app.locked.clear()
    click(app, "提交")
    assert current["draft"]["answer"] == "kamera"
    app.db_tutor.submit.assert_called_once()


def test_tutor_script_is_valid_only_on_typed_questions():
    with pytest.raises(ValueError):
        _draft({"kana_script": "unknown"})
    with pytest.raises(ValueError):
        _draft({"kana_script": "hiragana"}, {"input_mode": "choice"})


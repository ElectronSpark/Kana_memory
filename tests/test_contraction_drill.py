"""Check actual cue boundaries, all keyboard paths, session safety and Android dispatch."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory import ui_components as u
from kanamemory.backup.validation import validate_setting
from kanamemory.contraction_drill import bank
from kanamemory.spelling_input import SpellingDeck, beats
from kanamemory.verb_drill import paired, runtime, session
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, descendants
from support.learning_fixtures import learning_app  # noqa: F401


@pytest.fixture(scope="module")
def index():
    cards = bank.catalogue()
    by_key = {c.key: c for c in cards}
    assert len(cards) == len(by_key)
    return by_key


def text_card(cue, direction="expand"):
    return next(c for c in bank.catalogue() if c.source == direction and c.prompt == cue)


@pytest.mark.parametrize("cue,answers,reject", [
    ("読んでます", "読んでいます よんでいます", "読んでいる"),
    ("来てた", "来ていた きていた", "着ていた"),
    ("してます", "しています シテイマス", "した"),
    ("待っといた", "待っておいた 待って置いた", "待っていた"),
    ("読んどこう", "読んでおこう", "読んでこう"),
    ("読んじゃった", "よんでしまった 読んでしまった 読んで仕舞った", "呼んでしまった"),
    ("食べちゃった", "食べてしまった たべてしまった", "食べては"),
    ("食べちゃいけません", "食べてはいけません", "食べてしまいけません"),
    ("泳いじゃだめ", "泳いではだめ 泳いでは駄目", "泳いでしまう"),
    ("先生なんです", "先生なのです", "先生のです"),
    ("学生じゃなかったんです", "学生ではなかったのです", "学生じゃなかったのです"),
    ("行かなきゃ", "行かなければいけない 行かなければならない 行かなければだめだ", "行かなければ"),
    ("行かなくちゃ", "行かなくてはいけない 行かなくてはならない", "行かなければならない"),
    ("行かなきゃならない", "行かなければならない", "行かなければいけない"),
    ("読んどかなきゃ", "読んでおかなければいけない 読んでおかなければならない", "読んどかなければいけない"),
    ("読んじゃってるんだ", "読んでしまっているのだ", "読んでしまってるのだ"),
    ("知らねえ", "知らない", "知らなかった"),
    ("読んじまった", "読んでしまった 読んで仕舞った", "読んでは"),
    ("食べちまう", "食べてしまう", "食べちゃう"),
    ("泳いじまう", "泳いでしまう", "泳いでいた"),
    ("きれいじゃない", "きれいではない 綺麗ではない", "綺麗です"),
    ("すげえ", "すごい 凄い", "すごく"),
    ("うめえ", "うまい 美味い 上手い", "うまく"),
])
def test_expand(cue, answers, reject):
    c = text_card(cue)
    for expected in answers.split():
        assert c.grade(expected) == "correct"
    assert c.grade(reject) == "wrong"


def test_shortening_and_register():
    c = text_card("行かなければならない", "shorten")
    assert "可省" in c.label
    assert c.grade("いかなきゃならない") == c.grade("行かなきゃ") == "correct"
    assert c.grade("行かなきゃいけない") == "wrong"
    c = text_card("読んでしまっているのだ", "shorten")
    assert [f.written for f in c.steps(c.match("読んじゃってるんだ"))] == [
        "読んでしまっているのだ", "読んじゃっているのだ", "読んじゃってるのだ", "読んじゃってるんだ"]
    assert c.grade("読んじゃってるのだ") == "wrong"
    assert text_card("読んでいます", "shorten").grade("よんでる") == "wrong"
    assert all(c.source == "expand" for c in bank.catalogue() if c.target == "rough")


def test_audio_peers_survive_install_filters(index):
    c = index["expand|audio||よんじゃった"]
    assert not c.prompt
    assert c.grade("読んでしまった") == c.grade("呼んでしまった") == "correct"
    assert c.grade("読んでは") == "wrong"
    assert c in bank.Bank([c.item]).cards(bank.Options(topic="finish", medium="audio"))
    assert index["expand|audio||きてた"].grade("着ていた") == "correct"
    assert index["expand|audio||きてた"].grade("来ていた") == "correct"


def test_catalogue_roundtrip_and_spelling(index):
    checked = set()
    for c in index.values():
        assert 0 < len(c.key) <= 128
        assert c.slots and c.given.kana not in c.slots
        for p in c.solutions:
            f = c.steps(p)[-1]
            assert f.kana in c.slots and c.grade(f.written) == "correct"
            if p.topic != "rough":
                reverse = "expand" if c.source == "shorten" else "shorten"
                written = f.written if c.script == "ruby" else ""
                other = index["|".join((reverse, c.script, written, f.kana))]
                assert other.grade(c.steps(p)[0].written) == "correct"
        if c.slots not in checked:
            checked.add(c.slots)
            deck = SpellingDeck(c.slots, seed=c.key)
            for answer in c.slots:
                prefix = ""
                for beat in beats(answer):
                    assert beat in deck.panel(prefix) or beat in deck.panel(prefix, more=True)
                    prefix += beat


def test_audio_backup_and_retry(index):
    c = index["expand|audio||よんじゃった"]
    state = session.start(bank.empty(), [c], "tap", bank.Options(medium="audio"))
    with pytest.raises(ValueError):
        session.submit(state, index, c.answer)
    state["round"]["text"] = True
    validate_setting(bank.KEY, json.loads(json.dumps(state)))
    completed = session.submit(state, index, "呼んでしまった")
    validate_setting(bank.KEY, completed)
    with pytest.raises(ValueError):
        validate_setting(bank.KEY, dict(completed, round={**completed["round"], "entered": "誤"}))
    validate_setting(runtime.LAST, "contraction")
    for patch in (dict(version=1), dict(keys=["other"]), dict(hint=True), dict(options={"medium": "text"})):
        with pytest.raises(ValueError):
            validate_setting(bank.KEY, dict(state, round={**state["round"], **patch}))
    state = session.advance(session.submit(state, index, "", reveal=True))
    assert not any(n for correct, n in paired.totals(state["counts"], bank.Options).values())
    retry = session.retry(state, index)
    assert retry["round"]["keys"] == [c.key]
    validate_setting(bank.KEY, retry)
    with pytest.raises(ValueError):
        validate_setting(bank.KEY, dict(state, counts={"bad|entry": 1}))


@pytest.fixture()
def android(learning_app, monkeypatch):
    app = learning_app
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(bank, "installed_bank", bank.Bank)
    for name in ("focus_answer", "dismiss_keyboard", "keep_above_keyboard", "bind_enter_submit"):
        monkeypatch.setattr(u, name, Mock())

    def click(label):
        b = next(w for w in descendants(app.body) if w.text == label)
        b.on_press(b)

    runtime.open_drill(app, "auxiliary")
    click("切换专项")
    click("口语缩约")
    return app, click


def test_native_listen_and_retry(android, monkeypatch, index):
    app, click = android
    tasks = []
    monkeypatch.setattr(runtime, "schedule_manual_audio", lambda app, task: tasks.append(task))
    monkeypatch.setattr(app, "_audio_serial", 0, raising=False)
    play = AsyncMock(side_effect=RuntimeError())
    monkeypatch.setattr(app, "platform", SimpleNamespace(play=play), raising=False)
    monkeypatch.setattr(app, "alert", Mock())
    click("声音")
    click("还原")
    drill = app._verb_drill
    drill.begin([index["expand|audio||よんじゃった"]], False)
    asyncio.run(tasks.pop())
    assert not drill.state["counts"] and not drill.state["round"]["heard"]
    assert not any(hasattr(w, "kana_question") for w in descendants(app.body))
    play.side_effect = None
    click("播放词形")
    asyncio.run(tasks.pop())
    play.assert_awaited_with("よんじゃった")
    assert not any("よんじゃった" in (w.text or "") for w in descendants(app.body))
    field = next(w for w in descendants(app.body) if hasattr(w, "kana_question"))
    field.value = "呼んでしまった"
    field.on_change(field)
    click("提交")
    assert drill.state["round"]["results"] == ["correct"]
    assert any("呼んじゃった → 呼んでしまった" in (w.text or "") for w in descendants(app.body))


@pytest.mark.parametrize("value,outcome", [("行かなければならない", "correct"), ("行く", "wrong"), ("", "unknown")])
def test_native_editor_result_resume(android, value, outcome):
    app, click = android
    click("随意音变")
    assert app._verb_drill.options.direction == "expand"
    click("义务省略")
    app._verb_drill.begin([text_card("行かなきゃ")], False)
    field = next(w for w in descendants(app.body) if hasattr(w, "kana_question"))
    field.value = value
    field.on_change(field)
    runtime.open_drill(app)
    click("继续分课练习")
    assert app._verb_drill.state["round"]["draft"] == value
    click("提交" if value else "不知道")
    assert app.page == "verb_result"
    assert app.store.get_setting(bank.KEY)["round"]["results"] == [outcome]
    assert app.store.get_setting(session.KEY, None) is None
    if value and outcome == "correct":
        assert any("→ " + value in (w.text or "") for w in descendants(app.body))
    click("查看结果")
    click("练习设置")
    click("缩约示例与记录")
    assert any("还原 " + ("1/1" if outcome == "correct" else "0/1") in (w.text or "")
               for w in descendants(app.body))

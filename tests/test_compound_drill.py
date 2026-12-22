"""Only the learner-visible evidence may constrain a compound answer."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory import ui_components as u
from kanamemory.backup.validation import validate_setting
from kanamemory.compound_drill import bank, forms
from kanamemory.spelling_input import SpellingDeck, beats
from kanamemory.verb_drill import paired, runtime, session
from kanamemory.verb_drill.forms import ruby
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, descendants
from support.learning_fixtures import learning_app  # noqa: F401


def find(source, cue, script="ruby", side=""):
    matches = [c for c in bank.catalogue() if c.source == source and c.script == script and c.side == side
               and (c.given.kana if source != "read" else c.prompt) == cue]
    assert len(matches) == 1
    return matches[0]


@pytest.mark.parametrize("surface,correct,wrong", [
    ("学校", "がっこう ガッコウ ｶﾞｯｺｳ", "がくこう"),
    ("学生", "がくせい", "がっせい"),
    ("手紙", "てがみ", "てかみ"),
    ("雨傘", "あまがさ", "あまかさ"),
    ("折り紙", "おりがみ", "おりかみ"),
    ("時々", "ときどき", "ときとき"),
    ("鼻血", "はなぢ", "はなじ"),
    ("三日月", "みかづき", "みかずき"),
    ("心配", "しんぱい", "しんばい"),
    ("出発", "しゅっぱつ", "しゅっはつ"),
    ("発表", "はっぴょう", "はつひょう"),
    ("引っ張る", "ひっぱる", "ひっはる"),
    ("使い方", "つかいかた", "つかいがた"),
    ("年々", "ねんねん としどし", "としとし"),
    ("格好", "かっこ かっこう", "かくこう"),
    ("台所", "だいどこ だいどころ", "だいところ"),
    ("日本", "にほん にっぽん", "にちほん"),
    ("日本語", "にほんご にっぽんご", "にっほんご"),
    ("日本人", "にほんじん にっぽんじん", "にほんにん"),
    ("毎月", "まいつき まいげつ", "まいづき"),
    ("毎年", "まいとし まいねん", "まいどし"),
    ("夕飯", "ゆうはん ゆうめし", "ゆうばん"),
])
def test_spelling_is_not_the_answer(surface, correct, wrong):
    c = find("read", surface)
    assert not c.given.kana and not c.audio_prompt
    assert all(c.match(k) for k in correct.split())
    assert not c.match(surface) and not c.match(wrong)


def test_boundaries_change_the_question():
    for script in ("ruby", "audio"):
        c = find("join", "とし＋とし", script)
        assert c.slots == ("としどし",)
        assert not c.match("ねんねん")
        assert find("join", "ねん＋ねん", script).slots == ("ねんねん",)
        assert find("join", "だい＋ところ", script).slots == ("だいどころ", "だいどこ")
        assert find("restore", "しゅっぱつ", script, "left").slots == ("しゅつ",)
        assert find("restore", "しゅっぱつ", script, "right").slots == ("はつ",)
        assert find("restore", "がっこう", script, "left").slots == ("がく",)
        assert find("restore", "はなび", script, "right").slots == ("ひ",)
    assert find("restore", "かっこ", side="left").slots == ("かく",)
    assert not any(c.script == "audio" and (c.source == "read" or (
        c.source == "restore" and c.given.kana in bank._TEXT_RESTORE)) for c in bank.catalogue())


def test_audio_grouping_before_word_and_topic_filters():
    # Same sound, different restored answers. Artificial topic split to test filters.
    rows = (forms.Reading("画期", "stop", ("画", "期"), ("かく", "き"), ("かっ", "き")),
            forms.Reading("活気", "variants", ("活", "気"), ("かつ", "き"), ("かっ", "き")))

    class Sample(bank.Bank):
        catalogue = staticmethod(lambda: tuple(bank.build_cards(rows)))

    for item, topic in (("画期", "stop"), ("活気", "variants")):
        sample = Sample([item])
        audio, = sample.cards(bank.Options(topic, "restore", "audio"))
        assert not audio.prompt and audio.shared
        assert audio.slots == ("かく", "かつ")
        assert audio.match("かつ").item == "活気"
        text, = sample.cards(bank.Options(topic, "restore", "text"))
        assert text.prompt == item and len(text.slots) == 1


def test_installed_anchors_do_not_create_guessed_readings():
    def entry(word, kana):
        return {"title": word, "reading": kana, "instruction_status": "ready"}

    words = [entry("年々", "としどし"), entry("学校", "がくこう"), entry("無関係", "むかんけい")]
    lessons = [{"id": "pronunciation:rendaku", "question_templates": {"pronunciation_rule": [
        {"prompt": "手紙", "answer": "てがみ"}, {"prompt": "花火", "answer": "はなひ", "choices": ["はなび"]}]}}]
    bound = set(forms.bind(words, lessons))
    assert bound == {"年々", "手紙"}
    cards = list(bank.Bank(bound).cards(bank.Options(direction="read")))
    assert find("read", "年々") in cards and len(find("read", "年々").slots) == 2
    assert not list(bank.Bank([]).cards(bank.Options()))
    assert not any(c.item == "日本" and c.source != "read" for c in bank.catalogue())


def test_closed_catalogue_all_cues_and_kana_decks():
    rows = tuple(forms.readings())
    assert len(rows) == len(set(rows))
    assert {r.topic for r in rows} == set(forms.TOPICS)
    assert all(len(r.parts) == len(r.before) == len(r.after) == 2 for r in rows if r.parts)
    cards = bank.catalogue()
    assert len(cards) == len({c.key for c in cards})
    seen = set()
    for c in cards:
        assert len(c.key) <= 128 and c.slots
        cue = (c.script, c.prompt, c.given.kana, c.label)
        assert cue not in seen
        seen.add(cue)
        if c.source == "join":
            assert "＋" not in c.audio_prompt and "、" in c.audio_prompt
        if c.script == "ruby" and c.source != "read":
            segments = ruby(c.prompt, c.given.kana)
            assert "".join(s.get("reading", s["surface"]) for s in segments) == c.given.kana
        deck = SpellingDeck(c.slots, seed=c.key)
        for answer in c.slots:
            assert c.grade(answer) == "correct"
            prefix = ""
            for beat in beats(answer):
                assert beat in deck.panel(prefix) or beat in deck.panel(prefix, more=True)
                prefix += beat


def test_backup_and_failed_audio():
    c = find("join", "がく＋こう", "audio")
    index = {c.key: c}
    state = session.start(bank.empty(), [c], "tap", bank.Options(medium="audio"))
    validate_setting(runtime.LAST, "compound")
    with pytest.raises(ValueError):
        session.submit(state, index, c.answer)
    state["round"]["text"] = True
    state["round"]["draft"] = "がっ"
    validate_setting(bank.KEY, json.loads(json.dumps(state)))
    for patch in (dict(version=1), dict(keys=["missing"]), dict(hint=True), dict(options={"direction": "read"})):
        with pytest.raises(ValueError):
            validate_setting(bank.KEY, dict(state, round={**state["round"], **patch}))
    state = session.advance(session.submit(state, index, "", reveal=True))
    assert not any(n for correct, n in paired.totals(state["counts"], bank.Options).values())
    retry = session.retry(state, index)
    assert retry["round"]["keys"] == [c.key]
    validate_setting(bank.KEY, retry)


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

    runtime.open_drill(app, "honorific")
    click("切换专项")
    click("复合词音变")
    return app, click


@pytest.mark.parametrize("value,expected", [("としどし", "correct"), ("としとし", "wrong"), ("", "unknown")])
def test_editor_and_recovery(android, value, expected):
    app, click = android
    click("看词读音")
    assert not any(w.text == "声音" for w in descendants(app.body))
    app._verb_drill.begin([find("read", "年々")], False)
    field = next(w for w in descendants(app.body) if hasattr(w, "kana_question"))
    field.value = value
    field.on_change(field)
    runtime.open_drill(app)
    click("继续分课练习")
    assert app._verb_drill.state["round"]["draft"] == value
    click("提交" if value else "不知道")
    assert app.page == "verb_result"
    assert app.store.get_setting(bank.KEY)["round"]["results"] == [expected]
    assert app.store.get_setting(session.KEY, None) is None
    assert not any(w.text == "听原题" for w in descendants(app.body))
    if expected == "correct":
        assert any("→ としどし" in (w.text or "") for w in descendants(app.body))
        assert any("也可用　ねんねん" in (w.text or "") for w in descendants(app.body))
    click("查看结果")
    click("练习设置")
    click("音变示例与记录")
    assert any("看词读音 " + ("1/1" if expected == "correct" else "0/1") in (w.text or "")
               for w in descendants(app.body))


def test_audio_plays_components_and_no_answer_on_failure(android, monkeypatch):
    app, click = android
    tasks = []
    monkeypatch.setattr(runtime, "schedule_manual_audio", lambda app, task: tasks.append(task))
    monkeypatch.setattr(app, "_audio_serial", 0, raising=False)
    play = AsyncMock(side_effect=RuntimeError())
    monkeypatch.setattr(app, "platform", SimpleNamespace(play=play), raising=False)
    monkeypatch.setattr(app, "alert", Mock())
    click("合读")
    click("声音")
    drill = app._verb_drill
    drill.begin([find("join", "がく＋こう", "audio")], False)
    asyncio.run(tasks.pop())
    assert not drill.state["counts"] and not drill.state["round"]["heard"]
    play.side_effect = None
    click("播放读音")
    asyncio.run(tasks.pop())
    play.assert_awaited_with("がく、こう")
    field = next(w for w in descendants(app.body) if hasattr(w, "kana_question"))
    field.value = "がっこう"
    field.on_change(field)
    click("提交")
    assert drill.state["round"]["results"] == ["correct"]

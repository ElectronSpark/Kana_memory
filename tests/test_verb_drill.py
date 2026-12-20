"""Independent, offline verb-form and round contracts. No installed pack required."""
from dataclasses import asdict, replace
import json
from random import Random

import pytest

from kanamemory.answer_input import JapaneseBlank, mixed_script_input, reading_input_conversion
from kanamemory.backup.validation import validate_setting
from kanamemory.spelling_input import SpellingDeck, beats
from kanamemory.verb_drill import session
from kanamemory.verb_drill.bank import Bank, Options
from kanamemory.verb_drill.forms import LABELS, inflect, ruby
from kanamemory.verb_drill.lexicon import bind, paradigms
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.learning_fixtures import learning_app  # noqa: F401

VERBS = {v.word: v for v in paradigms()}
BANK = Bank(VERBS.values())


@pytest.mark.parametrize("verb,forms", [
    ("読む", "よみます よまない よんで よんだ よもう"),
    ("書く", "かきます かかない かいて かいた かこう"),
    ("話す", "はなします はなさない はなして はなした はなそう"),
    ("泳ぐ", "およぎます およがない およいで およいだ およごう"),
    ("行く", "いきます いかない いって いった いこう"),
    ("買う", "かいます かわない かって かった かおう"),
    ("飛ぶ", "とびます とばない とんで とんだ とぼう"),
    ("待つ", "まちます またない まって まった まとう"),
    ("切る", "きります きらない きって きった きろう"),
    ("死ぬ", "しにます しなない しんで しんだ しのう"),
    ("着る", "きます きない きて きた きよう"),
    ("食べる", "たべます たべない たべて たべた たべよう"),
    ("する", "します しない して した しよう"),
    ("勉強する", "べんきょうします べんきょうしない べんきょうして べんきょうした べんきょうしよう"),
    ("来る", "きます こない きて きた こよう"),
    ("ある", "あります ない あって あった あろう"),
])
def test_forward(verb, forms):
    assert [inflect(VERBS[verb], f).kana for f in ("masu", "nai", "te", "ta", "vol")] == forms.split()
    assert inflect(VERBS[verb], "base").written == verb


def cards(name, source="base", target="masu", **options):
    return list(Bank([VERBS[name]]).cards(Options(sources=(source,), targets=(target,), **options)))


@pytest.mark.parametrize("medium,script", [("audio", "plain"), ("text", "kana")])
def test_ambiguity_survives_filtering(medium, script):
    cfg = dict(medium=medium, script=script, hints=True, blank="whole")
    assert not cards("着る", "masu", "nai", **cfg)
    assert not cards("来る", "masu", "nai", groups=("special",), **cfg)
    assert not cards("切る", "base", "te", **cfg)
    assert not cards("行く", "te", "base", **cfg)
    assert not cards("読む", "te", "base", **cfg)  # 呼んで
    c, = cards("来る", "masu", "te", **cfg)
    assert c.shared and c.answer == "きて"
    assert all(c.grade(x) == "correct" for x in ("来て", "着て", "きて"))
    assert c.prompt == ("" if medium == "audio" else "きます")
    assert cards("来る", "masu", "nai", blank="whole")[0].result.written == "来ない"


def test_no_free_answers():
    assert not cards("食べる", blank="change")
    assert not cards("食べる", blank="tail")
    assert not cards("来る", cue="head")
    assert not cards("する", cue="head")
    assert not cards("泳ぐ", "te", "base", blank="change")
    assert not cards("ある", target="nai", blank="tail")
    assert not cards("帰る", blank="whole")
    assert cards("帰る", hints=True)[0].hint == "五段"
    assert cards("読む", cue="head")[0].prompt == "読"
    assert cards("来る", target="nai", blank="change")[0].answer == "こ"
    assert ruby("来なかった", "こなかった")[0]["reading"] == "こ"
    with pytest.raises(ValueError):
        Options(cue="head", medium="audio")


def test_editor_and_grading():
    c = cards("読む", target="te", blank="change")[0]
    assert (c.left, c.answer, c.right) == ("読", "ん", "で")
    assert c.grade("ん") == c.grade("読んで") == c.grade("ヨンデ") == "correct"
    assert c.grade("んて") == c.grade("読んて") == "wrong"
    c = cards("読む", target="te", blank="tail")[0]
    assert c.answer == "んで" and c.right == ""
    q = JapaneseBlank("1", "読む", ([c.answer], []))
    assert mixed_script_input(q)
    assert reading_input_conversion(q, "nde")["text"] == "んで"
    assert not reading_input_conversion(q, "nd")["complete"]
    assert cards("行く", target="te", blank="whole")[0].grade("いきて") == "wrong"


@pytest.mark.parametrize("blank", ["whole", "change", "tail"])
def test_all_legal_questions(blank):
    labels = tuple(LABELS)
    for medium, script, cue in (("mixed", "ruby", "form"), ("text", "kana", "form"),
                                ("text", "plain", "head")):
        seen = set()
        opts = Options(medium, script, cue, blank, labels, labels, hints=True)
        for card in BANK.cards(opts):
            assert card.answer and card.source != card.target and card.key not in seen
            assert card.grade(card.answer) == card.grade(card.result.written) == "correct"
            assert card.answer != card.label.removesuffix("形")
            if card.verb.kind == "aru" and card.target == "nai":
                assert card.label == "普通否定" and card.answer == "ない"
            assert "を" not in card.prompt and " " not in card.prompt
            seen.add(card.key)
        assert seen
    for card in BANK.cards(Options(blank=blank)):
        deck = SpellingDeck([card.answer], seed=card.key)
        prefix = ""
        for sound in beats(card.answer):
            assert sound in deck.panel(prefix)
            prefix += sound


def test_vocabulary_join_excludes_unreviewed_or_unrelated_words():
    item = dict(title="読む", reading="よむ", instruction_status="ready")
    rows = [item, dict(item, title="読む", reading="どく"), dict(item, title="勉強", reading="べんきょう"),
            dict(item, title="愛する", reading="あいする"), dict(item, title="料理", reading="りょうり", dictionary_only=True)]
    assert {v.word for v in bind(rows)} == {"読む", "勉強する"}


def test_round_resume_reveal_skip_repair_and_validation():
    opts = replace(Options(), count=12, targets=("te",), groups=("godan",))
    pool = list(BANK.cards(opts))
    index = {c.key: c for c in pool}
    group = session.choices(pool, 12, Random(22))
    assert len(group) == 12 and len({c.key for c in group}) == 12
    assert all(c.verb != d.verb for c, d in zip(group, group[1:]))
    state = session.start(dict(session.empty(), options=asdict(opts)), group, "tap")
    state["round"]["draft"] = "む"
    before = json.loads(json.dumps(state))
    validate_setting(session.KEY, before)
    assert session.resolve(before["round"], index) == group
    with pytest.raises(ValueError):
        session.resolve(before["round"], {})
    invalid = dict(before, round=dict(before["round"], pos=10000))
    with pytest.raises(ValueError):
        validate_setting(session.KEY, invalid)
    for i in range(12):
        c = index[state["round"]["keys"][i]]
        if i == 0:
            state = session.submit(state, index, "", skip=True)
            assert state["counts"] == {}
            continue
        state = session.submit(state, index, "ぬぬ" if i == 1 else c.answer, reveal=i == 2)
        assert session.submit(state, index, c.answer) is state
        state = session.advance(state)
        assert session.advance(state) is state
        validate_setting(session.KEY, json.loads(json.dumps(state)))
    assert state["round"]["results"] == ["skip", "wrong", "unknown"] + ["correct"] * 9
    assert sum(state["counts"].values()) == 11
    assert len(session.retry(state, index)["round"]["keys"]) == 2


def test_unheard_cannot_grade():
    opts = Options(medium="audio")
    c = next(BANK.cards(opts))
    state = session.start(session.empty(), [c], "keyboard", opts)
    with pytest.raises(ValueError):
        session.submit(state, {c.key: c}, c.answer)
    assert not session.submit(state, {c.key: c}, "", skip=True)["counts"]


def test_real_editor_and_learning_store(learning_app, monkeypatch):
    from unittest.mock import Mock
    from kanamemory import ui_components as ui
    from kanamemory.verb_drill import runtime
    from kanamemory.verb_drill import ui as page
    from support.fake_ui import View, descendants

    app = learning_app
    monkeypatch.setattr(ui, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(page, "installed_bank", lambda: Bank([VERBS["読む"]]))
    for name in ("focus_answer", "dismiss_keyboard", "keep_above_keyboard", "bind_enter_submit"):
        monkeypatch.setattr(ui, name, Mock())
    db = app.store._db
    before = list(db.iterdump())
    runtime.open_drill(app)
    drill = app._verb_drill
    pool = list(drill.bank.cards(drill.options))
    drill.begin(pool, False)

    def click(text):
        b = next(w for w in descendants(app.body) if w.text == text)
        b.on_press(b)

    def editor():
        return next(w for w in descendants(app.body) if hasattr(w, "kana_question"))

    assert app.page == "verb_question"
    # A second child after a full-width native ruby flow is invisible on a phone.
    prompt = app.body.children[0]._native_answer["ruby"]
    assert prompt[-1]["surface"].endswith(drill.index[drill.state["round"]["keys"][0]].label)
    field = editor()
    field.value = "み"
    field.on_change(field)
    assert app.store.get_setting(session.KEY)["round"]["draft"] == "み"
    runtime.open_drill(app)
    app._verb_drill.resume()
    assert editor().value == "み"
    click("不知道")
    assert app.page == "verb_result"
    click("下一题")
    assert editor().value == ""
    r = app._verb_drill.state["round"]
    app._verb_drill.update(mode="tap")
    app._verb_drill.show()
    assert editor().spelling_mode == "tap"
    field = editor()
    field.value = app._verb_drill.index[r["keys"][1]].answer
    field.on_change(field)
    click("提交")
    assert app.store.get_setting(session.KEY)["round"]["results"] == ["unknown", "correct"]
    assert [line for line in db.iterdump() if session.KEY not in line] == before


def test_audio_failure_stale_callback_and_replay(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    import asyncio
    from kanamemory.verb_drill import runtime

    c = cards("読む", medium="audio", blank="tail")[0]
    r = session.start(session.empty(), [c], "tap")["round"]
    app = SimpleNamespace(page="verb_question", _audio_serial=0, platform=SimpleNamespace(
        play=AsyncMock(side_effect=RuntimeError())), alert=Mock())
    drill = SimpleNamespace(app=app, view=object(), state={"round": r}, index={c.key: c},
                            update=Mock(return_value=True), show=Mock())
    app._verb_drill = drill
    queue = []
    monkeypatch.setattr(runtime, "schedule_manual_audio", lambda app, task: queue.append(task))
    runtime.listen(drill)
    asyncio.run(queue.pop())
    drill.update.assert_not_called()
    app.alert.assert_called_once()
    app.platform.play.side_effect = None
    runtime.listen(drill)
    drill.view = object()
    asyncio.run(queue.pop())
    drill.update.assert_not_called()
    runtime.listen(drill)
    asyncio.run(queue.pop())
    app.platform.play.assert_awaited_with("よむ")
    drill.update.assert_called_once_with(heard=True, replays=1)
    drill.show.assert_called_once()

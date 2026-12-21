"""Counter contrasts, round continuity, audio safety and Android bindings."""
import asyncio
from dataclasses import asdict
import json
from random import Random
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory import ui_components as u
from kanamemory.backup.validation import validate_setting
from kanamemory.native_answer_ui import answer_page
from kanamemory.number_drill import bank
from kanamemory.number_drill.readings import GROUPS, UNITS
from kanamemory.spelling_input import SpellingDeck, beats
from kanamemory.verb_drill import runtime, session
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, descendants
from support.learning_fixtures import learning_app  # noqa: F401

BANK = bank.Bank()
INDEX = {c.key: c for c in BANK.cards(bank.Options())}


@pytest.mark.parametrize("unit,n,accept,reject", [
    ("number", 300, "さんびゃく", "さんひゃく"),
    ("number", 600, "ろっぴゃく", "ろくひゃく"),
    ("number", 8000, "はっせん", "はちせん"),
    ("month", 4, "しがつ", "よんがつ"),
    ("date", 1, "ついたち", "いちにち"),
    ("days", 1, "いちにち", "ついたち"),
    ("date", 7, "なのか なぬか", "なな"),
    ("date", 14, "じゅうよっか", "じゅうよんにち"),
    ("date", 17, "じゅうしちにち じゅうななにち", "じゅうなな"),
    ("date", 27, "にじゅうしちにち にじゅうななにち", "にじゅうなのか"),
    ("date", 20, "はつか", "にじゅうにち"),
    ("date", 24, "にじゅうよっか", "にじゅうよんにち"),
    ("date", 29, "にじゅうくにち", "にじゅうにち"),
    ("hour", 4, "よじ", "よんじ"),
    ("hours", 9, "くじかん", "くじ"),
    ("months", 8, "はっかげつ はちかげつ", "はちがつ"),
    ("weeks", 1, "いっしゅうかん", "いちしゅうかん"),
    ("years", 4, "よねん", "よんねん"),
    ("native", 10, "とお", "じゅっつ"),
    ("minute", 8, "はちふん はっぷん ハップン", "はちぷん"),
    ("minute", 30, "さんじゅっぷん さんじっぷん", "はん"),
    ("time", 730, "しちじはん しちじさんじゅっぷん ななじさんじっぷん", "しちじ"),
    ("people", 1, "ひとり", "いちにん"),
    ("people", 14, "じゅうよにん", "じゅうよんにん"),
    ("age", 20, "はたち にじゅっさい にじっさい", "にじゅうさい"),
    ("age", 21, "にじゅういっさい", "はたちいっさい"),
    ("animal", 3, "さんびき", "さんひき"),
    ("long", 6, "ろっぽん", "ろくほん"),
    ("floor", 3, "さんがい さんかい", "さんかいめ"),
    ("times", 3, "さんかい", "さんがい"),
])
def test_contrasts(unit, n, accept, reject):
    c = INDEX[f"{unit}|{n}|plain|0"]
    assert all(c.grade(s) == "correct" for s in accept.split())
    assert all(c.grade(s) == "wrong" for s in (reject, "", c.prompt))


def test_visible_cue_is_sufficient_and_every_reading_can_be_tapped_or_heard():
    cues = {}
    assert len(INDEX) == len(list(BANK.cards(bank.Options())))
    assert {c.rule for c in INDEX.values()} == set(UNITS)
    for c in INDEX.values():
        if c.script == "audio":
            assert not c.prompt
            cue = (c.label, c.given.kana)
            assert c.grade(str(c.item.value)) == "correct"
            assert c.grade(c.given.kana) == "wrong"
        else:
            cue = (c.label, c.prompt)
            deck = SpellingDeck(c.slots, seed=c.key)
            for i, sound in enumerate(c.slots):
                assert INDEX[f"{c.rule}|{c.item.value}|audio|{i}"].given.kana == sound
                prefix = ""
                for part in beats(sound):
                    assert part in deck.panel(prefix) or part in deck.panel(prefix, more=True)
                    prefix += part
                assert c.grade(prefix) == "correct"
        assert cues.setdefault(cue, c.item) == c.item
    clock = INDEX["time|405|audio|0"]
    assert clock.grade("０４０５") == "correct"
    assert all(clock.can_submit_digits(digits) for digits in ("405", "0405", "1230", "700", "120"))
    assert not any(clock.can_submit_digits(digits) for digits in ("", "7", "42", "760", "1325", "0000"))
    assert INDEX["native|10|plain|0"].prompt == "10"
    assert INDEX["native|10|plain|0"].label != INDEX["number|10|plain|0"].label


@pytest.mark.parametrize("direction", bank.DIRECTIONS)
def test_all_sections_resume_repair_and_retry(direction):
    for group in GROUPS:
        o = bank.Options((group,), direction, 30)
        pool = list(BANK.cards(o))
        chosen = session.choices(pool, o.count, Random(129))
        assert len(chosen) == min(o.count, len({c.item for c in pool}))
        if direction == "mixed":
            assert {c.script for c in chosen} == {"audio", "plain"}
        state = session.start(dict(bank.empty(), options=asdict(o)), chosen, "tap")
        index = BANK.resume_index(state["round"])
        for i in range(len(chosen)):
            r = state["round"]
            c = index[r["keys"][i]]
            if c.script == "audio":
                with pytest.raises(ValueError):
                    session.submit(state, index, c.answer)
                r["heard"] = True
            state = session.submit(state, index, c.answer if i else "", reveal=i == 0)
            assert state["round"]["results"][-1] == ("correct" if i else "unknown")
            state = session.advance(state)
        validate_setting(bank.KEY, json.loads(json.dumps(state)))
        assert bank.totals(state["counts"])[group] == [len(chosen)-1, len(chosen)]
        retry = session.retry(state, index)
        assert retry["round"]["keys"] == [chosen[0].key]
        validate_setting(bank.KEY, retry)


def test_invalid_backup_and_text_fallback():
    c = INDEX["people|2|audio|0"]
    state = session.start(bank.empty(), [c], "tap")
    state["round"]["text"] = True
    state = session.submit(state, INDEX, "2")
    validate_setting(bank.KEY, state)
    assert bank.totals(state["counts"])["people"] == [0, 0]
    for patch in (dict(keys=["bogus"]), dict(version=1), dict(draft="1a"), dict(options={**state["options"],
                  "direction": "read"}), dict(keys=[c.key, c.key])):
        with pytest.raises(ValueError):
            validate_setting(bank.KEY, dict(state, round={**state["round"], **patch}))
    with pytest.raises(ValueError):
        validate_setting(bank.KEY, dict(state, counts={"unknown": 1}))


def test_android_keypad_and_independent_recovery(learning_app, monkeypatch):
    app = learning_app
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)

    class Button(View):
        pass

    class Label(View):
        pass

    class Box(View):
        pass

    monkeypatch.setattr(u, "label", lambda text, **kw: Label(text=text, **{"style": SimpleNamespace(), **kw}))
    monkeypatch.setattr(u, "button", lambda text, fn, **kw:
                        Button(text=text, on_press=fn, **{"style": SimpleNamespace(), **kw}))
    monkeypatch.setattr(u, "row", Box)
    monkeypatch.setattr(u, "col", Box)
    queue = []
    monkeypatch.setattr(runtime, "schedule_manual_audio", lambda app, task: queue.append(task))
    monkeypatch.setattr(app, "_audio_serial", 0, raising=False)
    monkeypatch.setattr(app, "platform", SimpleNamespace(play=AsyncMock(side_effect=RuntimeError())), raising=False)
    monkeypatch.setattr(app, "alert", Mock())

    def click(text):
        b = next(w for w in descendants(app.body) if w.text == text)
        b.on_press(b)

    runtime.open_drill(app, "number")
    click("✓ 时刻与分钟")
    click("听音填数")
    drill = app._verb_drill
    drill.begin([INDEX["time|730|audio|0"]], False)
    asyncio.run(queue.pop())
    assert app.page == "verb_question" and not drill.state["counts"]
    assert not drill.state["round"]["heard"]
    app.platform.play.side_effect = None
    click("播放数字")
    asyncio.run(queue.pop())
    assert app.platform.play.await_args.args == (INDEX["time|730|audio|0"].given.kana,)
    assert answer_page(app, app.page, app.body.children)().actions
    assert not any("7時30分" in (w.text or "") for w in descendants(app.body))
    click("7")
    click("2")
    click("退格")
    runtime.open_drill(app)
    click("继续上次练习 · 1/1")
    assert app._verb_drill.state["round"]["draft"] == "7"
    click("3")
    click("0")
    click("提交")
    assert app.page == "verb_result"
    assert answer_page(app, app.page, app.body.children)().actions
    assert app.store.get_setting(bank.KEY)["round"]["results"] == ["correct"]
    assert app.store.get_setting(session.KEY, None) is None
    click("查看结果")
    click("新一组")
    click("分项记录与读音要点")
    assert any("时刻与分钟　1 / 1" == w.text for w in descendants(app.body))


def test_kana_editor_draft_alternative_and_result(learning_app, monkeypatch):
    app = learning_app
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    for name in ("focus_answer", "dismiss_keyboard", "keep_above_keyboard", "bind_enter_submit"):
        monkeypatch.setattr(u, name, Mock())

    def click(text):
        b = next(w for w in descendants(app.body) if w.text == text)
        b.on_press(b)

    def field():
        return next(w for w in descendants(app.body) if hasattr(w, "kana_question"))

    runtime.open_drill(app, "number")
    click("看数写假名")
    app._verb_drill.begin([INDEX["minute|8|plain|0"]], False)
    field().value = "はち"
    field().on_change(field())
    runtime.open_drill(app)
    app._verb_drill.resume()
    assert field().value == "はち"
    field().value = "はちふん"
    field().on_change(field())
    click("提交")
    assert app.page == "verb_result"
    assert app._verb_drill.state["round"]["results"] == ["correct"]

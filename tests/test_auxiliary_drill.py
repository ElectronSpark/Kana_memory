"""Surface-sensitive answer sets, session safety and Android bindings for F3."""
import asyncio
from dataclasses import asdict
import json
from random import Random
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory import ui_components as u
from kanamemory.auxiliary_drill import bank, progress
from kanamemory.auxiliary_drill.forms import TOPICS, steps
from kanamemory.backup.validation import validate_setting
from kanamemory.native_answer_ui import answer_page
from kanamemory.spelling_input import SpellingDeck, beats
from kanamemory.verb_drill import runtime, session
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, descendants
from support.learning_fixtures import learning_app  # noqa: F401


@pytest.fixture(scope="module")
def index():
    cards = bank.catalogue()
    by_key = {c.key: c for c in cards}
    assert len(cards) == len(by_key)
    return by_key


@pytest.mark.parametrize("word,tags,accepted,rejected", [
    ("食べる", "cause.passive.neg.past", "食べさせられなかった たべさせられなかった", "食べさされなかった"),
    ("読む", "cause.passive.neg.past", "読ませられなかった 読まされなかった", "読まなかった"),
    ("待つ", "cause.passive.past.polite", "待たせられました 待たされました", "待たされましたです"),
    ("話す", "cause.passive.past", "話させられた", "話さされた"),
    ("書く", "cause.neg", "書かせない 書かさない", "書かすない"),
    ("飲む", "cause.want.past", "飲ませたかった 飲ましたかった", "飲みたかった"),
    ("見る", "passive.neg.polite", "見られません 見られないです", "見れません"),
    ("見る", "can.neg.polite", "見られません 見れないです", "見えません"),
    ("来る", "can.past", "こられた 来れた コレタ", "きられた"),
    ("来る", "cause.passive.neg", "来させられない こさせられない", "きさせられない"),
    ("する", "can.past", "できた 出来た", "しられた"),
    ("勉強する", "cause.passive.past", "勉強させられた", "勉強しさせられた"),
    ("予約する", "can.neg.past.polite", "予約できませんでした 予約出来なかったです", "予約しませんでした"),
    ("行く", "past.guess.polite", "行ったでしょう いったでしょう", "行きましたでしょう"),
    ("読む", "want.neg.past.polite", "読みたくなかったです 読みたくありませんでした", "読みたいじゃなかった"),
    ("食べる", "neg.past.polite", "食べませんでした 食べなかったです", "食べないでした"),
    ("いい", "neg.past.guess", "よくなかっただろう 良くなかっただろう", "いくなかっただろう"),
    ("きれい", "neg.past.polite", "綺麗じゃなかったです きれいではありませんでした", "きれいくなかったです"),
    ("静か", "guess", "静かだろう", "静かだだろう"),
    ("学生", "guess.polite", "学生でしょう", "学生だでしょう"),
    ("先生", "neg.past.guess.polite", "先生じゃなかったでしょう 先生ではなかったでしょう", "先生じゃないでしたでしょう"),
])
def test_forward(index, word, tags, accepted, rejected):
    card = index[f"build|ruby|{word}|{tags}"]
    for value in accepted.split():
        assert card.grade(value) == "correct"
    assert all(card.grade(value) == "wrong" for value in ("", word, rejected))


def test_surface_restricts_reverse_readings(index):
    c = index["split|ruby|食べさせられなかった|たべさせられなかった"]
    for value in ("食べる|cause.passive.neg.past", "食べる|past.neg.cause.can", "食べる|cause.respect.neg.past"):
        assert c.grade(value) == "correct"
    assert c.grade("食べる|passive.neg.past") == "wrong"
    assert c.grade("食べる|cause.passive.neg.past.past") == "wrong"
    s = c.match("食べる|cause.passive.neg.past")
    assert steps(s.item, s.tags, s.form) == "食べる → 食べさせる → 食べさせられる → 食べさせられない → 食べさせられなかった"
    short = index["split|ruby|読まされた|よまされた"]
    assert short.grade("読む|cause.passive.past") == "correct"
    assert short.grade("読む|cause.can.past") == short.grade("読む|passive.past") == "wrong"
    for tag in ("can", "passive", "respect"):
        assert index["split|ruby|食べられる|たべられる"].grade("食べる|" + tag) == "correct"
    colloquial = index["split|ruby|食べれる|たべれる"]
    assert colloquial.grade("食べる|can") == "correct"
    assert colloquial.grade("食べる|passive") == "wrong"


def test_audio_collision_and_hidden_filters(index):
    c = index["split|audio|きた"]
    assert {"来る", "着る"} <= set(c.roots())
    assert c.grade("来る|past") == c.grade("着る|past") == "correct"
    assert index["split|ruby|来た|きた"].grade("着る|past") == "wrong"
    assert "build|audio|きる|past" not in index
    assert index["build|audio|とる|past"].grade("撮った") == "correct"
    assert index["build|audio|とる|past"].grade("取った") == "correct"
    b = bank.Bank([c.item])
    selected = b.resume_index({"options": asdict(bank.Options(medium="audio"))})
    assert selected[c.key].solutions == c.solutions
    assert all(not q.prompt for q in selected.values())


@pytest.mark.parametrize("topic", ["all", "basic", "voice"])
def test_lexical_dekiru_and_suru_potential_share_the_cue(topic):
    options = bank.Options(topic, "split", "mixed")
    index = bank.Bank().resume_index({"options": asdict(options)})
    for key in ("split|audio|できた", "split|ruby|出来た|できた", "split|ruby|できた|できた"):
        c = index[key]
        assert {"できる", "する"} <= set(c.roots())
        assert c.grade("する|can.past") == c.grade("できる|past") == "correct"
        assert c.grade("できる|can.past") == "wrong"
        assert c.grade("する|past") == "wrong"


def test_every_generated_answer_has_a_reverse_and_every_slot_is_enterable(index):
    checked = set()
    for c in index.values():
        if c.source == "split":
            assert all(s.item.word in c.roots() and c.grade(s.code) == "correct" for s in c.solutions)
            continue
        for s in c.solutions:
            f = s.form
            assert c.grade(f.kana) == c.grade(f.written) == "correct"
            assert index[f"split|ruby|{f.written}|{f.kana}"].grade(s.code) == "correct"
            assert index[f"split|audio|{f.kana}"].grade(s.code) == "correct"
        if c.slots in checked:
            continue
        checked.add(c.slots)
        deck = SpellingDeck(c.slots, seed=c.key)
        for answer in c.slots:
            prefix = ""
            for beat in beats(answer):
                assert beat in deck.panel(prefix) or beat in deck.panel(prefix, more=True)
                prefix += beat


@pytest.mark.parametrize("topic", ["all", *TOPICS])
def test_backup_draft_repair_and_retry(topic):
    b = bank.Bank()
    opts = bank.Options(topic=topic, medium="mixed", count=20)
    pool = list(b.cards(opts))
    chosen = session.choices(pool, 20, Random(5))
    assert len(chosen) == 20
    assert {(c.source, c.script) for c in chosen} == {(d, m) for d in ("build", "split") for m in ("audio", "ruby")}
    state = session.start(dict(progress.empty(), options=asdict(opts)), chosen, "tap")
    index = b.resume_index(state["round"])
    for i in range(len(chosen)):
        r = state["round"]
        c = index[r["keys"][i]]
        if c.script == "audio":
            with pytest.raises(ValueError):
                session.submit(state, index, c.answer)
            r["heard"] = True
        state = session.advance(session.submit(state, index, c.answer, reveal=i == 0))
    validate_setting(progress.KEY, json.loads(json.dumps(state)))
    assert sum(t[1] for t in progress.totals(state["counts"]).values()) == 20
    retry = session.retry(state, index)
    validate_setting(progress.KEY, retry)
    assert retry["round"]["keys"] == [chosen[0].key]


def test_word_expansion_preserves_previous_split_options_and_wrong_answers(index):
    card = index["split|ruby|読みます|よみます"]
    state = session.start(progress.empty(), [card], "tap", bank.Options(direction="split"))
    key = bank.encode("切る", card.solutions[0].tags)
    state["round"]["draft"] = key
    for saved in (state, session.submit(state, index, key)):
        restored = json.loads(json.dumps(saved))
        validate_setting(progress.KEY, restored)
        r = restored["round"]
        current, = session.resolve(r, bank.Bank().resume_index(r))
        assert current.roots() == ("飲む", "切る", "読む")
        assert current.grade(key) == "wrong"
    state["round"]["draft"] = bank.encode("目立つ", card.solutions[0].tags)
    with pytest.raises(ValueError):
        progress.validate(state)


def test_backup_rejects_bad_keys_and_ignores_assisted_scores(index):
    c = index["split|audio|きた"]
    state = session.start(progress.empty(), [c], "tap", bank.Options(medium="audio"))
    state["round"]["draft"] = "来る|past"
    state["round"]["text"] = True
    validate_setting(progress.KEY, state)
    for patch in (dict(version=1), dict(keys=["missing"]), dict(draft="X|past"), dict(draft="来る|past.abc")):
        with pytest.raises(ValueError):
            validate_setting(progress.KEY, dict(state, round={**state["round"], **patch}))
    state = session.submit(state, index, "着る|past")
    assert state["round"]["results"] == ["correct"]
    assert not any(total for correct, total in progress.totals(state["counts"]).values())


def test_android_split_and_audio_recovery(learning_app, monkeypatch, index):
    app = learning_app
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)

    class Label(View):
        pass

    class Button(View):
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
    monkeypatch.setattr(bank, "installed_bank", bank.Bank)

    def click(label):
        b = next(w for w in descendants(app.body) if w.text == label)
        b.on_press(b)

    runtime.open_drill(app, "auxiliary")
    assert answer_page(app, app.page, app.body.children)().body
    click("拆解")
    click("声音")
    drill = app._verb_drill
    drill.begin([index["split|audio|きた"]], False)
    asyncio.run(queue.pop())
    assert not drill.state["counts"] and not drill.state["round"]["heard"]
    assert not any(w.text == "着る" for w in descendants(app.body))
    app.platform.play.side_effect = None
    click("播放词形")
    asyncio.run(queue.pop())
    assert answer_page(app, app.page, app.body.children)().actions
    click("来る")
    click("重置")
    click("着る")
    click("过去")
    runtime.open_drill(app)
    click("继续上次练习 · 1/1")
    assert app._verb_drill.state["round"]["draft"] == "着る|past"
    click("提交")
    assert app.page == "verb_result"
    assert answer_page(app, app.page, app.body.children)().actions
    assert app.store.get_setting(progress.KEY)["round"]["results"] == ["correct"]
    assert app.store.get_setting(session.KEY, None) is None
    click("查看结果")
    click("新一组")
    click("拆解示例与记录")
    assert any("拆解 1/1" in (w.text or "") for w in descendants(app.body))


def test_forward_real_editor_and_unknown(learning_app, monkeypatch, index):
    app = learning_app
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(bank, "installed_bank", bank.Bank)
    for name in ("focus_answer", "dismiss_keyboard", "keep_above_keyboard", "bind_enter_submit"):
        monkeypatch.setattr(u, name, Mock())

    def click(label):
        b = next(w for w in descendants(app.body) if w.text == label)
        b.on_press(b)

    def editor():
        return next(w for w in descendants(app.body) if hasattr(w, "kana_question"))

    runtime.open_drill(app, "auxiliary")
    click("构形")
    drill = app._verb_drill
    drill.begin([index["build|ruby|読む|want.neg.past.polite"]], False)
    field = editor()
    field.value = "よみたく"
    field.on_change(field)
    runtime.open_drill(app)
    app._verb_drill.resume()
    assert editor().value == "よみたく"
    field = editor()
    field.value = "よみたくありませんでした"
    field.on_change(field)
    click("提交")
    assert app._verb_drill.state["round"]["results"] == ["correct"]

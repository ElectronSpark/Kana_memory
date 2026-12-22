"""Speech acts are labelled, never guessed. Test both sides of each reviewed mapping."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory import ui_components as u
from kanamemory.backup.validation import validate_setting
from kanamemory.honorific_drill import bank
from kanamemory.spelling_input import SpellingDeck, beats
from kanamemory.verb_drill import paired, runtime, session
from kanamemory.verb_drill.forms import ruby
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, descendants
from support.learning_fixtures import learning_app  # noqa: F401


def cue(topic, surface, direction="convert", script="ruby"):
    return next(c for c in bank.catalogue() if c.source == direction and c.target == topic and c.script == script
                and (c.prompt if script == "ruby" else c.given.kana) == surface)


@pytest.mark.parametrize("topic,plain,answers,wrong", [
    ("respect", "言った", "おっしゃいました オッシャイマシタ", "おっしゃりました"),
    ("respect", "行く", "いらっしゃいます おいでになります", "参ります"),
    ("respect", "来なかった", "いらっしゃいませんでした お越しになりませんでした", "いらっしゃらなかった"),
    ("respect", "する", "なさいます", "なさります"),
    ("respect", "見る", "ご覧になります 御覧になります", "ご覧になられます"),
    ("respect", "くれた", "くださいました 下さいました", "くださりました"),
    ("respect", "飲む", "召し上がります めしあがります", "お飲みします"),
    ("respect", "知らない", "ご存じではありません ご存知じゃないです 御存じではないです", "存じません"),
    ("respect", "知っていた", "ご存じでした", "ご存じです"),
    ("humble", "行く", "伺います うかがいます お伺いします お伺いいたします お伺い申し上げます", "参ります"),
    ("suru", "聞く", "お聞きします お聞きいたします", "お聞きになります"),
    ("humble", "言う", "申し上げます", "申します"),
    ("humble", "見る", "拝見します", "ご覧になります"),
    ("humble", "会った", "お目にかかりました お目に掛かりました", "お会いになりました"),
    ("humble", "もらった", "いただきました 頂きました 戴きました", "くださいました"),
    ("formal", "行く", "参ります", "伺います"),
    ("formal", "言う", "申します", "おっしゃいます"),
    ("formal", "いる", "おります", "います"),
    ("formal", "する", "いたします 致します", "なさいます"),
    ("formal", "知らなかった", "存じておりませんでした 存じませんでした", "ご存じではありませんでした"),
    ("polite", "ある", "あります ございます", "ござります"),
    ("polite", "読んだ", "読みました", "お読みになりました"),
    ("naru", "読む", "お読みになります およみになります", "読まれます"),
    ("naru", "利用した", "ご利用になりました", "お利用になりました"),
    ("suru", "説明する", "ご説明します ご説明いたします 御説明致します", "お説明します"),
    ("suru", "届けた", "お届けしました お届けいたしました", "お届けになりました"),
    ("reru", "来た", "来られました こられました", "来れました"),
    ("reru", "読まなかった", "読まれませんでした", "お読みになりませんでした"),
    ("reru", "参加する", "参加されます", "参加しられます"),
    ("benefit", "読んでくれた", "読んでくださいました 読んで下さいました", "読んでいただきました"),
    ("benefit", "教えてもらう", "教えていただきます 教えて頂きます", "教えてくださいます"),
])
def test_registers_and_tense(topic, plain, answers, wrong):
    c = cue(topic, plain)
    for s in answers.split():
        assert c.grade(s) == "correct", s
    assert c.grade(wrong) == "wrong"


@pytest.mark.parametrize("topic,surface,answers,wrong", [
    ("respect", "いらっしゃいました", "行った 来た いた 居た", "いる"),
    ("respect", "召し上がりません", "食べない 飲まない", "食べる"),
    ("humble", "伺います", "訪ねる 尋ねる 行く 来る 聞く", "見る"),
    ("humble", "いただきました", "もらった 飲んだ 食べた", "くれた"),
    ("formal", "参りませんでした", "行かなかった 来なかった", "いた"),
    ("benefit", "教えていただきました", "教えてもらった 教えて貰った", "教えてくれた"),
])
def test_reverse_alternatives(topic, surface, answers, wrong):
    c = cue(topic, surface, "restore")
    # Even a subset of installed words must not narrow the legitimate answers.
    assert c in bank.Bank([c.item]).cards(bank.Options(topic=topic))
    assert all(c.match(answer) for answer in answers.split())
    assert not c.match(wrong)


def test_audible_and_written_cues_are_not_interchangeable():
    c = cue("respect", "いった", script="audio")
    assert not c.prompt
    assert c.match("おっしゃいました") and c.match("いらっしゃいました")
    assert not any(c.source == "convert" and c.target == "polite" and c.script == "audio"
                   and c.given.kana == "いった" for c in bank.catalogue())
    assert not cue("respect", "言った").match("いらっしゃいました")
    assert not cue("respect", "行った").match("おっしゃいました")
    assert not any(c.script == "audio" and c.source == "convert" and c.given.kana == "かえる"
                   for c in bank.catalogue())
    assert not any(c.target == "naru" and c.item.word in {"見る", "する", "来る"} for c in bank.catalogue())


def test_catalogue_reversible_annotated_and_spellable():
    cards = bank.catalogue()
    index = {c.key: c for c in cards}
    assert len(index) == len(cards)
    seen = set()
    for c in cards:
        assert 0 < len(c.key) <= 128
        assert c.slots and not c.match(c.given.kana)
        for p in c.solutions:
            f = c.steps(p)[-1]
            reverse = "restore" if c.source == "convert" else "convert"
            other = index["|".join((reverse, "ruby", f.written, f.kana, c.target))]
            assert other.match(c.steps(p)[0].written)
            assert c.match(f.written) and c.match(f.kana)
            segments = ruby(f.written, f.kana)
            assert "".join(s["surface"] for s in segments) == f.written
            assert "".join(s.get("reading", s["surface"]) for s in segments) == f.kana
        if c.slots not in seen:
            seen.add(c.slots)
            deck = SpellingDeck(c.slots, seed=c.key)
            for answer in c.slots:
                prefix = ""
                for beat in beats(answer):
                    assert beat in deck.panel(prefix) or beat in deck.panel(prefix, more=True)
                    prefix += beat


def test_ruby_avoids_affixes_and_unresolved_boundaries():
    assert ruby("お読みになります", "およみになります") == [
        {"surface": "お"}, {"surface": "読", "reading": "よ"}, {"surface": "みになります"}]
    assert ruby("召し上がります", "めしあがります") == [
        {"surface": "召", "reading": "め"}, {"surface": "し"}, {"surface": "上", "reading": "あ"},
        {"surface": "がります"}]
    assert ruby("甲し乙", "あししう") == [{"surface": "甲し乙"}]


def test_hidden_cue_backup_and_retry():
    c = cue("humble", "うかがいます", "restore", "audio")
    index = {c.key: c}
    state = session.start(bank.empty(), [c], "tap", bank.Options(medium="audio"))
    with pytest.raises(ValueError):
        session.submit(state, index, c.answer)
    validate_setting(runtime.LAST, "honorific")
    state["round"]["text"] = True
    state["round"]["draft"] = "たず"
    validate_setting(bank.KEY, json.loads(json.dumps(state)))
    for patch in (dict(version=1), dict(keys=["missing"]), dict(hint=True), dict(options={"medium": "text"})):
        with pytest.raises(ValueError):
            validate_setting(bank.KEY, dict(state, round={**state["round"], **patch}))
    state = session.advance(session.submit(state, index, "", reveal=True))
    assert not any(n for correct, n in paired.totals(state["counts"], bank.Options).values())
    retry = session.retry(state, index)
    assert retry["round"]["keys"] == [c.key]
    validate_setting(bank.KEY, retry)


@pytest.mark.parametrize("value,expected", [("飲んだ", "correct"), ("飲む", "wrong"), ("", "unknown")])
def test_native_audio_resume_and_grading(learning_app, monkeypatch, value, expected):
    app = learning_app
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(bank, "installed_bank", bank.Bank)
    for name in ("focus_answer", "dismiss_keyboard", "keep_above_keyboard", "bind_enter_submit"):
        monkeypatch.setattr(u, name, Mock())
    tasks = []
    monkeypatch.setattr(runtime, "schedule_manual_audio", lambda app, task: tasks.append(task))
    monkeypatch.setattr(app, "_audio_serial", 0, raising=False)
    play = AsyncMock(side_effect=RuntimeError())
    monkeypatch.setattr(app, "platform", SimpleNamespace(play=play), raising=False)
    monkeypatch.setattr(app, "alert", Mock())

    def click(label):
        b = next(w for w in descendants(app.body) if w.text == label)
        b.on_press(b)

    runtime.open_drill(app, "contraction")
    click("切换专项")
    click("敬语")
    click("尊敬专用词")
    click("还原")
    click("声音")
    drill = app._verb_drill
    drill.begin([cue("respect", "めしあがりました", "restore", "audio")], False)
    asyncio.run(tasks.pop())
    assert not drill.state["counts"] and not drill.state["round"]["heard"]
    play.side_effect = None
    click("播放词形")
    asyncio.run(tasks.pop())
    play.assert_awaited_with("めしあがりました")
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
    if expected == "correct":
        assert any("→ 飲んだ" in (w.text or "") for w in descendants(app.body))
    click("查看结果")
    click("练习设置")
    click("敬语示例与记录")
    assert any("还原 " + ("1/1" if expected == "correct" else "0/1") in (w.text or "") for w in descendants(app.body))

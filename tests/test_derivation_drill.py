"""Word senses, homophones, many-to-many forms and the shared Android editor."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory import ui_components as u
from kanamemory.backup.validation import validate_setting
from kanamemory.derivation_drill import bank, forms, senses
from kanamemory.spelling_input import SpellingDeck, beats
from kanamemory.verb_drill import paired, runtime, session
from kanamemory.verb_drill.forms import ruby
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, descendants
from support.learning_fixtures import learning_app  # noqa: F401


def cue(topic, value, direction="derive", script="ruby"):
    return next(c for c in bank.catalogue() if c.target == topic and c.source == direction
                and c.script == script and (c.given.kana if script == "audio" else c.prompt) == value)


@pytest.mark.parametrize("topic,word,expected,rejected", [
    ("sa", "いい", "よさ 良さ ヨサ", "いさ"),
    ("sa", "きれい", "きれいさ 綺麗さ", "きれさ"),
    ("sa", "静か", "静かさ しずかさ", "静かださ"),
    ("sa", "強い", "強さ つよさ", "強み"),
    ("mi", "強い", "強み つよみ", "強さ"),
    ("mi", "辛い", "辛み 辛味 からみ", "つらみ"),
    ("mi", "甘い", "甘み 甘味 あまみ", "かんみ"),
    ("noun", "休む", "休み やすみ", "休むこと"),
    ("noun", "考える", "考え", "考える"),
    ("kata", "読む", "読み方 読みかた よみかた", "読む方"),
    ("kata", "する", "仕方 し方 しかた", "する方"),
    ("kata", "勉強する", "勉強の仕方 勉強のし方 勉強のしかた べんきょうのしかた", "勉強し方"),
    ("maru", "深い", "深まる", "深める"),
    ("meru", "深い", "深める", "深まる"),
    ("garu", "欲しい", "欲しがる", "欲しいがる"),
    ("garu", "嫌", "嫌がる", "嫌いがる"),
    ("rashii", "子供", "子供らしい 子どもらしい", "子供っぽい"),
    ("ppoi", "子供", "子供っぽい 子どもっぽい", "子供ぽい"),
    ("ppoi", "忘れる", "忘れっぽい", "忘れるっぽい"),
    ("ppoi", "赤い", "赤っぽい", "赤いっぽい"),
    ("teki", "社会", "社会的 しゃかいてき", "社会的な"),
    ("sei", "必要", "必要性 ひつようせい", "必要的"),
    ("easy", "着る", "着やすい きやすい", "切りやすい"),
    ("easy", "切る", "切りやすい きりやすい", "着やすい"),
    ("easy", "する", "しやすい し易い", "すりやすい"),
    ("hard", "来る", "来にくい きにくい", "くにくい"),
    ("hard", "止める", "止めにくい", "止めづらい"),
    ("zurai", "言う", "言いづらい 言い辛い いいづらい", "いいずらい"),
    ("ease", "読む", "読みやすさ 読み易さ よみやすさ", "読みやすい"),
    ("difficulty", "見る", "見にくさ みにくさ", "見えにくさ"),
])
def test_form_and_spelling(topic, word, expected, rejected):
    c = cue(topic, word)
    for answer in expected.split():
        assert c.match(answer), answer
    assert not c.match(rejected)


def test_collisions_follow_the_prompt_not_selected_items():
    c = cue("easy", "きる", script="audio")
    assert c.shared and set(c.slots) == {"きやすい", "きりやすい"}
    b = bank.Bank([(c.item, "easy")])
    assert c in b.cards(bank.Options("easy", "derive", "audio"))
    assert c.match("着やすい") and c.match("切りやすい")
    c = cue("easy", "きやすい", "restore", "audio")
    assert set(c.slots) == {"きる", "くる"}
    assert c.match("着る") and c.match("来る") and not c.match("切る")
    assert not cue("easy", "着やすい", "restore").match("来る")
    c = cue("hard", "おきにくい", "restore", "audio")
    assert c.match("置く") and c.match("起きる")
    c = cue("sa", "あつい", script="audio")
    assert all(c.match(answer) for answer in ("暑さ", "厚さ", "熱さ"))
    assert not cue("sa", "厚い").match("暑さ")
    c = cue("sa", "良さ", "restore")
    assert set(c.slots) == {"いい", "よい"} and c.match("良い")
    c = cue("kata", "いきかた", "restore", "audio")
    assert c.match("生きる") and c.match("行く")
    assert not cue("kata", "行き方", "restore").match("生きる")
    assert not any(c.target == "kata" and c.script == "audio" and c.given.kana in ("きく", "ききかた")
                   for c in bank.catalogue())


def test_repeated_kana_anchor():
    assert ruby("聞き方", "ききかた") == [
        {"surface": "聞", "reading": "き"}, {"surface": "き"}, {"surface": "方", "reading": "かた"}]
    assert ruby("言い方", "いいかた")[0] == {"surface": "言", "reading": "い"}
    assert ruby("甲し乙", "あししう") == [{"surface": "甲し乙"}]


def test_exact_senses_and_nonproductive_suffixes():
    lessons = [dict(title="高い", reading="たかい", sense_id="jmdict:1283190:sense:2",
                    instruction_status="ready", dictionary_only=False)]
    rows = tuple(forms.pairs())
    only_price = set(senses.bind(rows, lessons))
    high = cue("mi", "高い").item
    assert (high, "sa") in only_price and (high, "mi") not in only_price
    height = dict(lessons[0], sense_id="jmdict:1283190:sense:1")
    assert (high, "mi") in set(senses.bind(rows, [height]))
    for patch in (dict(reading="たか"), dict(sense_id="other"), dict(instruction_status="draft"),
                  dict(dictionary_only=True)):
        assert not list(senses.bind(rows, [{**height, **patch}]))
    assert not list(bank.Bank(only_price).cards(bank.Options(topic="mi")))
    assert not any(p.topic == "mi" and p.item.word in {"静か", "大きい", "便利", "新しい"} for p in rows)
    assert not any(p.topic == "maru" and p.item.word == "長い" for p in rows)
    assert not any(p.topic == "kata" and p.item.word == "来る" for p in rows)
    assert {p.item.kana for p in rows if p.item.word == "辛い"} == {"からい"}
    assert {c.given.kana for c in bank.catalogue() if c.target == "easy" and c.prompt == "止める"} == {
        "とめる", "やめる"}


def test_all_keys_reverse_ruby_and_spelling():
    cards = bank.catalogue()
    index = {c.key: c for c in cards}
    assert len(index) == len(cards)
    assert {c.target for c in cards} == set(forms.TOPICS)
    checked = set()
    for c in cards:
        assert 0 < len(c.key) <= 128 and not c.match(c.given.kana)
        for p in c.solutions:
            path = c.steps(p)
            f = path[-1]
            assert c.match(f.kana) and c.match(f.written)
            opposite = "restore" if c.source == "derive" else "derive"
            other = index["|".join((opposite, "ruby", f.written, f.kana, c.target))]
            assert other.match(path[0].written)
            for form in path:
                parts = ruby(form.written, form.kana)
                assert "".join(s.get("reading", s["surface"]) for s in parts) == form.kana
        if c.slots not in checked:
            checked.add(c.slots)
            deck = SpellingDeck(c.slots, seed=c.key)
            for answer in c.slots:
                prefix = ""
                for beat in beats(answer):
                    assert beat in deck.panel(prefix) or beat in deck.panel(prefix, more=True)
                    prefix += beat


def test_backup_and_helped_audio():
    c = cue("easy", "きる", script="audio")
    index = {c.key: c}
    state = session.start(bank.empty(), [c], "tap", bank.Options(medium="audio"))
    validate_setting(runtime.LAST, "derivation")
    with pytest.raises(ValueError):
        session.submit(state, index, c.answer)
    state["round"].update(text=True, draft="きり")
    validate_setting(bank.KEY, state)
    for patch in (dict(version=1), dict(keys=["unknown"]), dict(hint=True), dict(options={"topic": "sa"})):
        with pytest.raises(ValueError):
            validate_setting(bank.KEY, dict(state, round={**state["round"], **patch}))
    state = session.advance(session.submit(state, index, "", reveal=True))
    assert not any(n for _, n in paired.totals(state["counts"], bank.Options).values())
    retry = session.retry(state, index)
    assert retry["round"]["keys"] == [c.key]
    validate_setting(bank.KEY, retry)


@pytest.mark.parametrize("value,outcome", [("着やすい", "correct"), ("きやすさ", "wrong"), ("", "unknown")])
def test_android_editor_and_resume(learning_app, monkeypatch, value, outcome):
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

    runtime.open_drill(app, "compound")
    click("切换专项")
    click("派生构词")
    click("练习重点 · 综合 ▸")
    click("容易 · やすい")
    click("构词")
    click("声音")
    drill = app._verb_drill
    assert drill.options.topic == "easy"
    drill.begin([cue("easy", "きる", script="audio")], False)
    asyncio.run(tasks.pop())
    assert not drill.state["counts"] and not drill.state["round"]["heard"]
    play.side_effect = None
    click("播放词形")
    asyncio.run(tasks.pop())
    play.assert_awaited_with("きる")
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
    if outcome == "correct":
        assert any("着る → 着やすい" in (w.text or "") for w in descendants(app.body))
        assert any("也可用　切りやすい" in (w.text or "") for w in descendants(app.body))
    click("查看结果")
    click("练习设置")
    click("构词示例与记录")
    assert any("构词 " + ("1/1" if outcome == "correct" else "0/1") in (w.text or "")
               for w in descendants(app.body))

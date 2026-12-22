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
from kanamemory.verb_drill.forms import LABELS, ORIGINAL, inflect, ruby, variants
from kanamemory.verb_drill.lexicon import bind, paradigms
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.learning_fixtures import learning_app  # noqa: F401

VERBS = {v.word: v for v in paradigms()}
BANK = Bank(paradigms())
NEW = ("ba", "potential", "imperative", "prohibition", "passive", "causative", "causative_passive")


@pytest.mark.parametrize("verb,expected", [
    ("読む", "読めば 読める 読め 読むな 読まれる 読ませる 読ませられる"),
    ("話す", "話せば 話せる 話せ 話すな 話される 話させる 話させられる"),
    ("書く", "書けば 書ける 書け 書くな 書かれる 書かせる 書かせられる"),
    ("行く", "行けば 行ける 行け 行くな 行かれる 行かせる 行かせられる"),
    ("泳ぐ", "泳げば 泳げる 泳げ 泳ぐな 泳がれる 泳がせる 泳がせられる"),
    ("買う", "買えば 買える 買え 買うな 買われる 買わせる 買わせられる"),
    ("待つ", "待てば 待てる 待て 待つな 待たれる 待たせる 待たせられる"),
    ("遊ぶ", "遊べば 遊べる 遊べ 遊ぶな 遊ばれる 遊ばせる 遊ばせられる"),
    ("取る", "取れば 取れる 取れ 取るな 取られる 取らせる 取らせられる"),
    ("食べる", "食べれば 食べられる 食べろ 食べるな 食べられる 食べさせる 食べさせられる"),
    ("する", "すれば できる しろ するな される させる させられる"),
    ("勉強する", "勉強すれば 勉強できる 勉強しろ 勉強するな 勉強される 勉強させる 勉強させられる"),
    ("来る", "来れば 来られる 来い 来るな 来られる 来させる 来させられる"),
])
def test_seven_new_forms(verb, expected):
    assert set(LABELS) == ORIGINAL.union(NEW)
    assert [inflect(VERBS[verb], k).written for k in NEW] == expected.split()
    if verb == "来る":
        assert [inflect(VERBS[verb], k).kana for k in NEW] == (
            "くれば こられる こい くるな こられる こさせる こさせられる".split())
    assert inflect(VERBS["死ぬ"], "ba").kana == "しねば"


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


def test_ruby_disambiguates_both_prompt_and_deduplication():
    for source, target, words in (("masu", "base", ("降る", "降りる")),
                                  ("causative", "base", ("出す", "出る")),
                                  ("base", "masu", ("入れる",))):
        bank = Bank([VERBS[name] for name in words])
        opts = Options(sources=(source,), targets=(target,), hints=True, blank="whole")
        assert {c.verb.word for c in bank.cards(opts)} == set(words)
        assert not list(bank.cards(replace(opts, script="plain")))


def test_extra_readings_keep_separate_keys_and_restore_both():
    rows = [dict(title="止める", reading=r, instruction_status="ready") for r in ("とめる", "やめる")]
    bank = Bank(bind(rows))
    opts = Options(targets=("te",), blank="whole", hints=True)
    assert not list(bank.cards(replace(opts, script="plain")))
    pair = list(bank.cards(opts))
    assert {c.answer for c in pair} == {"やめて", "とめて"}
    assert len({c.key for c in pair}) == 2
    assert all(c.grade(d.answer) != "correct" for c in pair for d in pair if c != d)
    saved = session.start(session.empty(), pair, "tap", opts)["round"]
    assert session.resolve(saved, bank.resume_index(saved)) == pair
    for row in rows:
        only = Bank(bind([row]))
        assert not list(only.cards(replace(opts, script="plain")))
        assert next(only.cards(opts)).key in saved["keys"]


def test_new_voices_spelling_and_heard_forms():
    opts = dict(blank="whole", hints=True)
    assert not cards("要る", target="te", medium="audio", groups=("godan",), **opts)
    assert not cards("開く", target="ta", script="plain", **opts)
    assert not cards("似る", target="imperative", **opts)
    c, = cards("煮る", target="te", medium="audio", **opts)
    assert all(c.grade(x) == "correct" for x in ("煮て", "似て", "にて"))
    c, = cards("煮る", target="te", **opts)
    assert c.grade("似て") != "correct"
    for word, target, forms in (
        ("片づける", "potential", ("片付けられる", "片づけれる", "かたづけられる")),
        ("行う", "ta", ("行った", "行なった", "おこなった")),
        ("誘う", "causative_passive", ("誘わせられる", "誘わされる")),
        ("予約する", "imperative", ("予約しろ", "予約せよ")),
        ("洗濯する", "potential", ("洗濯できる", "洗濯出来る")),
    ):
        c, = cards(word, target=target, **opts)
        assert all(c.grade(x) == "correct" for x in forms)
        assert c.grade(forms[0] + "た") != "correct"
    assert not cards("行う", source="ta", target="base", script="plain", **opts)


def test_shared_spelling_and_old_written_draft():
    opts = Options(sources=("ta",), targets=("base",), blank="whole", medium="audio")
    bank = Bank([VERBS["書く"]])
    # かいた also admits 描く (かく), with the same dictionary reading.
    current, = bank.cards(opts)
    assert current.shared and current.grade("描く") == "correct"
    assert current.grade("えがく") != "correct"
    opts = replace(opts, medium="text", script="plain")
    bank = Bank([VERBS["行く"]])
    assert not list(bank.cards(opts))
    old, = Bank(bank.verbs, expanded=False).cards(opts)
    saved = session.start(session.empty(), [old], "tap", opts)["round"]
    assert session.resolve(saved, bank.resume_index(saved))[0].grade(old.answer) == "correct"


@pytest.mark.parametrize("word,other", [("住む", "済む"), ("聞く", "効く"), ("いる", "要る")])
def test_restricted_source_does_not_narrow_restored_audio_grading(word, other):
    opts = Options(sources=("potential",), targets=("base",), medium="audio", blank="whole")
    bank = Bank([VERBS[word]])
    assert not list(bank.cards(opts))
    old, = Bank(bank.verbs, expanded=False).cards(opts)
    saved = session.start(session.empty(), [old], "tap", opts)["round"]
    restored, = session.resolve(saved, bank.resume_index(saved))
    assert restored.grade(word) == restored.grade(other) == "correct"


@pytest.mark.parametrize("word", ["焼く", "休む", "立つ", "切る", "取る", "着く"])
def test_lexical_verb_blocks_reverse_potential_but_preserves_saved_round(word):
    opts = Options(sources=("potential",), targets=("base",), blank="whole")
    bank = Bank([VERBS[word]])
    assert not list(bank.cards(opts))
    card, = Bank(bank.verbs, legacy=True).cards(opts)
    saved = session.start(session.empty(), [card], "tap", opts)["round"]
    saved["draft"] = "よ"
    assert session.resolve(saved, bank.resume_index(saved)) == [card]
    assert saved["draft"] == "よ"


def test_spoken_competitors_are_not_added_to_written_practice():
    assert not cards("送る", "potential", "base", medium="audio", blank="whole")
    assert cards("送る", "potential", "base", blank="whole")
    assert not cards("死ぬ", target="imperative")
    assert not cards("知る", target="imperative", hints=True)
    assert not cards("寝る", "base", "ta", script="kana", hints=True)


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


@pytest.mark.parametrize("verb,target,yes,no", [
    ("する", "imperative", "しろ せよ", "すれ しよ"),
    ("くれる", "imperative", "くれ", "くれろ くれよ"),
    ("来る", "imperative", "来い こい", "きろ くれ"),
    ("勉強する", "potential", "勉強できる 勉強出来る べんきょうできる", "勉強せる 勉強される"),
    ("する", "passive", "される", "しられる できる"),
    ("見る", "imperative", "見ろ 見よ みろ みよ", "みれ"),
    ("書く", "causative", "書かせる 書かす", "書かさせる"),
    ("読む", "causative_passive", "読ませられる 読まされる ヨマサレル", "読まさせられる 読まれる"),
    ("話す", "causative_passive", "話させられる", "話さされる"),
    ("する", "causative_passive", "させられる", "さされる"),
    ("来る", "potential", "来られる 来れる これる", "きれる"),
    ("食べる", "passive", "食べられる", "食べれる"),
    ("食べる", "potential", "食べられる 食べれる", "食べさせる"),
])
def test_variants_are_target_specific(verb, target, yes, no):
    card, = cards(verb, target=target, blank="whole", hints=True)
    for text in yes.split():
        assert card.grade(text) == "correct"
        assert card.submitted_form(text) in variants(card.verb, target)
    for text in no.split():
        assert card.grade(text) != "correct"


def test_blank_boundaries_and_homophones():
    assert not cards("ある", target="potential")
    assert not cards("見える", target="potential", hints=True)
    assert not cards("できる", target="causative", hints=True)
    assert not cards("食べる", "passive", "potential", blank="whole")
    assert not cards("来る", "potential", "passive", blank="whole")
    assert not cards("書く", "potential", "base", medium="audio", groups=("godan",))
    assert cards("書く", "potential", "base")[0].answer == "く"
    assert not cards("する", "potential", "base", blank="whole")
    assert not cards("読む", "base", "prohibition", blank="change")
    assert cards("読む", "masu", "prohibition", blank="change")[0].answer == "む"
    assert cards("する", target="imperative")[0].slots == ("しろ", "せよ")
    short = cards("読む", target="causative_passive")[0]
    assert short.slots == ("ませられる", "まされる")
    assert short.submitted_form("まされる").written == "読まされる"
    fixed = cards("読む", target="causative_passive", blank="change")[0]
    assert (fixed.left, fixed.slots, fixed.right) == ("読", ("ま",), "せられる")
    assert fixed.grade("まされる") == "wrong"
    assert fixed.grade("読まされる") == "correct"
    assert cards("食べる", target="potential", blank="change", hints=True)[0].slots == ("られ", "れ")


def test_old_ambiguous_round_survives_retry():
    opts = Options(sources=("base",), targets=("masu",), hints=True, blank="whole")
    old = Bank([VERBS["できる"]], original=True)
    card, = old.cards(opts)
    assert not list(Bank([VERBS["できる"]]).cards(opts))
    state = session.start(session.empty(), [card], "tap", opts)
    state["round"].update(version=1, draft="でき")
    restored = json.loads(json.dumps(state))
    validate_setting(session.KEY, restored)
    index = {c.key: c for c in old.cards(Options(**restored["round"]["options"]))}
    assert session.resolve(restored["round"], index) == [card]
    assert restored["round"]["draft"] == "でき"
    result = session.submit(restored, index, "", reveal=True)
    assert session.retry(result, index)["round"]["version"] == 1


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
            assert card.slots[0] == card.answer and all(card.slots)
            for slot in card.slots:
                assert card.grade(slot) == "correct"
                assert card.submitted_form(slot).slot(card.blank, card.right) == slot
            for form in card.alternatives:
                assert card.grade(form.written) == card.grade(form.kana) == "correct"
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
    # The target chip precedes a separate full-width Japanese cue.
    card = drill.index[drill.state["round"]["keys"][0]]
    assert app.body.children[1].text.startswith(card.label)
    prompt = app.body.children[3]._native_answer["ruby"]
    assert "".join(p["surface"] for p in prompt) == card.prompt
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
    assert [line for line in db.iterdump() if session.KEY not in line and "forms_evidence_v1" not in line] == before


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

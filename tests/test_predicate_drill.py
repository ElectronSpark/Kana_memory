"""Round trips, ambiguity and role boundaries for the word-only practice module."""
from dataclasses import replace
import json
from random import Random
from unittest.mock import Mock

import pytest

from kanamemory import ui_components as u
from kanamemory.backup.validation import validate_setting
from kanamemory.predicate_drill import progress, ui
from kanamemory.predicate_drill.bank import Bank, Options, ZERO
from kanamemory.predicate_drill.forms import GROUPS, RULES, TERMS, Term, bind, variants
from kanamemory.spelling_input import KEYBOARD, TABLE, TAP
from kanamemory.verb_drill import runtime, session, track
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, descendants
from support.learning_fixtures import learning_app  # noqa: F401

BANK = Bank(TERMS)
WORDS = {t.word: t for t in TERMS}


def card(word, target, **kw):
    opts = Options(groups=tuple(GROUPS), targets=(target,), **kw)
    return next(c for c in BANK.cards(opts) if c.verb.word == word)


def test_extra_words_require_ready_exact_reading_and_support_script_variants():
    rows = [dict(title="ホテル", reading="ホテル", instruction_status="ready"),
            dict(title="辛い", reading="つらい", instruction_status="ready"),
            dict(title="上手", reading="じょうず", instruction_status="ready", dictionary_only=True),
            dict(title="大丈夫", reading="だいじょうぶ", instruction_status="draft")]
    assert bind(rows) == (WORDS["ホテル"],)
    c = card("ホテル", "pol_neg")
    assert all(c.grade(s) == "correct" for s in ("ホテルではありません", "ほてるじゃないです", "ﾎﾃﾙじゃありません"))
    assert c.grade("ホテルくないです") == "wrong"
    assert card("うれしい", "past").grade("嬉しかった") == "correct"
    assert card("迷惑", "before").hint == "な形容词"
    assert not variants(WORDS["多い"], "before")
    assert not variants(WORDS["テレビ"], "naru")
    assert card("教師", "naru").grade("教師になる") == "correct"


def test_written_and_spoken_adjective_alternatives_are_cue_dependent():
    assert not list(Bank([WORDS["辛い"]]).cards(Options(script="plain", targets=("past",))))
    spicy = card("辛い", "past")
    assert spicy.grade("からかった") == "correct" and spicy.grade("つらかった") == "wrong"
    for word, other in (("固い", "硬かった"), ("優しい", "易しかった"), ("暖かい", "温かかった")):
        heard = card(word, "past", medium="audio")
        assert heard.shared and heard.grade(other) == "correct"
        assert card(word, "past").grade(other) == "wrong"


def test_full_chapter_credit_capacity_matches_reviewed_terms():
    data = {"current": "18", "lessons": {}}
    item = progress.entry(data, "18", "adjective")
    opts = Options(targets=progress.lessons("adjective")["18"])
    item["credits"] = {progress.credit_key(c): 1 for c in BANK.cards(opts)}
    assert len(item["credits"]) > 512
    data["lessons"]["18"] = item
    progress.validate(progress.key_for("adjective", "track"), data)


def test_good_and_role_dependent_readings():
    for target, correct, wrong in (("past", "良かった", "いかった"), ("look", "よさそうだ", "いいそうだ"),
                                   ("report", "よいそうだ", "よさそうだ")):
        c = card("いい", target)
        assert c.grade(correct) == "correct" and c.grade(wrong) == "wrong"
    assert card("学生", "before").grade("学生な") == "wrong"
    assert card("きれい", "before").grade("きれいな") == "correct"
    assert not card("嫌い", "you").hint
    assert card("得意", "before").hint == "な形容词"
    assert card("嫌い", "you").grade("嫌いなようだ") == "correct"
    assert not variants(WORDS["学生"], "look")
    assert not variants(WORDS["かわいい"], "look")
    assert not list(Bank([WORDS["いい"]]).cards(Options(targets=("past",), blank="tail")))


@pytest.mark.parametrize("blank", ("whole", "tail", "change"))
def test_variants_agree_with_frame(blank):
    c = card("静か", "neg", blank=blank)
    for prefix in ("じゃ", "では"):
        for base in ("静か", "しずか"):
            assert c.grade(base + prefix + "ない") == "correct"
        assert c.grade(prefix + ("ない" if blank != "change" else "")) == (
            "wrong" if blank == "whole" else "correct")
    polite = card("静か", "pol_past_neg")
    for t in ("じゃなかったです", "ではなかったです", "ではありませんでした", "じゃありませんでした"):
        assert polite.grade("静か" + t) == "correct"
        assert polite.submitted_form("しずか" + t).written == "静か" + t
    assert polite.grade("静かじゃないでした") == "wrong"


def test_zero_is_an_explicit_choice_without_a_hint_from_the_options():
    a, b = (card(w, "nara", blank="change") for w in ("静か", "高い"))
    assert a.connector_choices == b.connector_choices
    assert a.grade(ZERO) == b.grade("い") == "correct"
    assert a.grade("") == b.grade(ZERO) == "wrong"
    assert not list(BANK.cards(Options(targets=("sugiru", "look"), blank="change")))


def test_filter_cannot_hide_conflicting_sounds():
    reading = card("暑い", "past", medium="audio")
    assert reading.shared and not reading.prompt
    for text in ("あつかった", "アツカッタ", "暑かった", "熱かった", "厚かった"):
        assert reading.grade(text) == "correct"
    assert card("暑い", "past").grade("厚かった") == "wrong"
    bank = Bank((WORDS["高い"], Term("宝", "たかい", "n")))
    o = Options(groups=("i",), sources=("base",), targets=("past",), medium="audio")
    assert not list(bank.cards(o))
    assert next(bank.cards(replace(o, hints=True))).hint


def test_kanji_aliases_keep_the_actual_ending():
    for word, target, right, wrong in (("きれい", "before", "綺麗な", "綺麗の"),
                                        ("おいしい", "neg", "美味しくない", "美味くない"),
                                        ("かわいい", "past", "可愛かった", "可愛いかった")):
        c = card(word, target)
        assert c.grade(right) == "correct" and c.grade(wrong) == "wrong"
        assert c.submitted_form(right).written == right
    assert card("いい", "adv").grade("良く") == "correct"


def test_unselected_homophone_is_only_valid_for_shared_prompts():
    for opts in (dict(script="kana"), dict(medium="audio")):
        c = card("医師", "past", **opts)
        assert c.shared and c.grade("石だった") == c.grade("医師だった") == "correct"
    assert card("医師", "past").grade("石だった") == "wrong"
    o = Options(groups=("n",), medium="audio", targets=("naru",))
    assert not any(c.verb.word == "医師" for c in BANK.cards(o))
    old = "医師|plain|naru|audio|whole"
    r = dict(progress.empty(o), keys=[old], version=session.REVISION)
    assert session.resolve(r, BANK.resume_index(r))[0].grade("いしになる") == "correct"


def test_negative_conditionals_keep_both_connectors():
    for key in ("ba_neg", "nara_neg", "to_neg"):
        c = card("学生", key, blank="change")
        assert c.slots == ("じゃ", "では")
        assert c.grade("だ") == "wrong" and c.grade("では") == "correct"


@pytest.mark.parametrize("section,size", (("adjective", 19), ("noun", 17)))
def test_all_units_are_passable_and_survive_restore(section, size):
    lessons = progress.lessons(section)
    assert len(lessons) == size
    data = {"current": "01", "lessons": {}}
    rng = Random(1)
    for key, required in lessons.items():
        item = progress.entry(data, key, section)
        for _ in range(4):
            state = item["practice"]
            opts = Options(**state["options"])
            pool = list(BANK.cards(opts))
            cards = progress.select(pool, 5, rng, item["credits"])
            assert len(cards) == 5
            state = session.start(state, cards, KEYBOARD)
            item = progress.record(item, state, {})
            index = BANK.resume_index(state["round"])
            assert session.resolve(state["round"], index) == cards
            for c in cards:
                result = session.submit(state, index, c.answer)
                assert session.submit(result, index, "x") is result
                item = progress.record(item, result, index)
                state = session.advance(result)
                item = progress.record(item, state, index)
            if progress.summary(item, required)[1]:
                break
        assert progress.summary(item, required)[1], key
        data = track.put(data, key, item)
    setting = progress.key_for(section, "track")
    validate_setting(setting, json.loads(json.dumps(data)))
    item["credits"]["na|fake|formal"] = 1
    with pytest.raises(ValueError):
        validate_setting(setting, data)


def test_every_slot_can_be_entered_and_every_direction_exists():
    found = set()
    for blank in ("whole", "tail", "change"):
        opts = Options(groups=tuple(GROUPS), targets=tuple(RULES), blank=blank)
        for c in BANK.cards(opts):
            found.add(c.target)
            assert c.given.kana != c.result.kana
            for slot in c.slots:
                assert c.grade(slot) == "correct"
                if c.connector_choices:
                    assert slot in c.connector_choices
                text = c.left + ("" if slot == ZERO else slot) + c.right
                assert c.grade(text) == "correct"
    assert found == RULES.keys()


@pytest.mark.parametrize("chapter,word,target,role", (
    ("07", "得意", "before", "な形容词"), ("17", "親切", "you", "な形容词"), ("07", "嫌い", "before", ""),
))
def test_whole_word_credit_on_resume_respects_assigned_role(chapter, word, target, role):
    data = {"current": chapter, "lessons": {}}
    item = progress.entry(data, chapter, "adjective")
    c = card(word, target)
    assert c.hint == role
    item["practice"] = session.start(item["practice"], [c], KEYBOARD)
    data = json.loads(json.dumps(track.put(data, chapter, item)))
    validate_setting(progress.key_for("adjective", "track"), data)
    item = data["lessons"][chapter]
    state = item["practice"]
    index = BANK.resume_index(state["round"])
    assert index[c.key].hint == role
    saved = session.submit(state, index, c.answer)
    done = progress.record(item, saved, index)
    key = progress.credit_key(c)
    assert done["credits"] == {key: progress.PRACTISED | progress.TYPED}
    assert progress.record(done, session.submit(saved, index, c.answer), index) == done
    # Reopening an old result must not upgrade a pre-existing practice-only credit.
    legacy = dict(done, credits={key: progress.PRACTISED})
    assert progress.record(legacy, session.advance(saved), index)["credits"] == legacy["credits"]


@pytest.mark.parametrize("mode,flags,expected", (
    (KEYBOARD, {"heard": True}, progress.PRACTISED | progress.TYPED | progress.HEARD),
    (TAP, {"heard": True}, progress.PRACTISED | progress.HEARD),
    (TABLE, {"heard": True}, progress.PRACTISED | progress.HEARD),
    (KEYBOARD, {"heard": True, "hint": True}, 0),
    (KEYBOARD, {"text": True}, 0),
))
def test_required_role_does_not_override_assistance_or_audio(mode, flags, expected):
    c = card("得意", "you", medium="audio")
    state = session.start(progress.empty(Options(targets=("you",), medium="audio")), [c], mode)
    state["round"].update(flags)
    index = {c.key: c}
    item = dict(practice=state, credits={})
    result = progress.record(item, session.submit(state, index, c.answer), index)
    assert result["credits"] == ({progress.credit_key(c): expected} if expected else {})


def test_only_mandatory_role_on_an_unaided_whole_word_can_count_as_typed():
    c = card("得意", "before")
    state = session.start(progress.empty(Options(targets=("before",))), [c], KEYBOARD)
    for candidate, options in (
        (c, {"hints": True}), (c, {"hints": 0}), (c, {"blank": "tail"}),
        (replace(c, hint="名词"), {}), (replace(card("静か", "before"), hint=c.hint), {}),
        (card("得意", "before", blank="tail"), {"blank": "tail"}),
    ):
        current = session.start(state, [candidate], KEYBOARD)
        current["round"]["options"] = {**current["round"]["options"], **options}
        index = {candidate.key: candidate}
        result = session.submit(current, index, candidate.answer)
        saved = progress.record(dict(practice=current, credits={}), result, index)
        assert saved["credits"] == {progress.credit_key(candidate): progress.PRACTISED}
    index = {c.key: c}
    for action in ({}, {"reveal": True}, {"skip": True}):
        result = session.submit(state, index, "とくいの", **action)
        assert not progress.record(dict(practice=state, credits={}), result, index)["credits"]


def test_audio_fallback_does_not_grant_credit():
    data = {"current": "01", "lessons": {}}
    item = progress.entry(data, "01", "noun")
    o = Options(groups=("n",), targets=("plain",), medium="audio", count=5)
    c = next(BANK.cards(o))
    state = session.start(progress.empty(o), [c], KEYBOARD)
    with pytest.raises(ValueError):
        session.submit(state, {c.key: c}, c.answer)
    state["round"]["text"] = True
    result = session.submit(state, {c.key: c}, c.answer)
    assert not progress.record(dict(item, practice=state), result, {c.key: c})["credits"]
    validate_setting("noun_predicate_drill_v1", result)
    result["round"]["keys"][0] = "X|" + c.key.split("|", 1)[1]
    with pytest.raises(ValueError):
        validate_setting("noun_predicate_drill_v1", result)


def test_switch_and_submit_with_optional_tutorial_missing(learning_app, monkeypatch):
    app = learning_app
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(ui, "installed_bank", lambda: BANK)
    monkeypatch.setattr(ui.content_pack, "load_core_namespace", lambda k: None)

    def click(label):
        b = next(w for w in descendants(app.body) if w.text == label)
        b.on_press(b)

    runtime.open_drill(app, "adjective")
    click("切换专项")
    click("名词谓语")
    owner = app._verb_drill
    owner.choose("targets", ("nara",))
    owner.choose("blank", "change")
    owner.begin(list(BANK.cards(owner.options)), False)
    click(ZERO)
    click("提交")
    assert owner.state["round"]["results"] == ["correct"]
    runtime.open_drill(app, "noun")
    click("名词谓语支线 · 分课学习与进度")
    app._verb_drill.enter("07")
    assert app.page == "verb_chapter"
    assert app.store.get_setting("noun_predicate_track_v1")["current"] == "07"
    assert app.store.get_setting("noun_predicate_drill_v1")["round"]["results"] == ["correct"]
    assert app.store.get_setting(session.KEY, None) is None

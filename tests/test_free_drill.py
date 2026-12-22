"""Tests use a catalogue, never the device's progress database."""
import json
from dataclasses import asdict

from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.learning_fixtures import learning_app  # noqa: F401
from support.native_answer_screen import native_course_screen  # noqa: F401
from random import Random

import pytest

from kanamemory.free_drill import bank, extensions as ext
from kanamemory.verb_drill import session


def focus(name):
    return list(ext.cards("mixed", name, complete=True))


def find(name, cue):
    return next(c for c in focus(name) if c.prompt == cue)


@pytest.mark.parametrize("key,answer", list(zip(ext.DIRECT, ("読み", "読みましょう", "読まなければ", "読んだら",
                                                        "読んだり", "読まないで", "読まなくて"))))
def test_direct(key, answer):
    c = find(key, "読む")
    assert c.grade(answer) == c.grade(c.answer) == "correct"
    assert c.grade("読んで") == "wrong"


def test_contrasts():
    assert find("naide", "する").grade("しなくて") == "wrong"
    assert find("nakute", "来る").grade("こなくて") == "correct"
    assert find("tara", "行く").grade("行ったら") == "correct"
    assert not any(c.script == "audio" and c.given.kana == "かえる" for c in focus("stem"))
    assert find("stem", "帰る").answer == "かえり"
    assert find("stem", "変える").answer == "かえ"


def test_specials():
    for word in ("いらっしゃる", "なさる", "おっしゃる", "くださる"):
        for k, tail in zip(ext.SPECIAL, ("います", "らない", "った", "って")):
            assert find("exception_" + k, word).answer == word[:-1] + tail
    c = find("exception_polite", "信じます")
    assert c.grade("信ずる") == c.grade("しんじる") == "correct"
    assert find("exception_join", "問う").grade("とうて") == "correct"
    assert find("exception_negative", "愛する").grade("愛さない") == "correct"
    c = find("noun_past_negative", "学生")
    assert c.grade("学生でなかった") == c.grade("がくせいではなかった") == "correct"
    assert c.grade("学生だった") == "wrong"


def test_aspect():
    for k, (tail, _) in ext.ASPECT.items():
        cue = "読む" if k in ("iru", "shimau", "oku", "miru") else "書く" if k == "aru" else "歩く"
        expected = {"読む": "読んで", "書く": "書いて", "歩く": "歩いて"}[cue] + tail
        assert find(k, cue).grade(expected) == "correct"
        assert find(k, expected).grade(cue) == "correct"
    assert not any(c.prompt == "泳ぐ" for c in focus("aru"))


def test_round_trip_and_sections():
    o = bank.Options(tuple(bank.SECTIONS), count=100)
    rng = Random(32)
    pool = [bank.Ticket(s, c) for s in o.topics for c in bank.topic_cards(s, "mixed", complete=True)]
    assert all(t.grade(t.answer) == "correct" for t in pool)
    assert len(set(t.key for t in pool)) == len(pool)
    cards = bank.balanced(pool, o.count, rng)
    assert len(set(map(session.signature, cards))) == len(cards) == o.count
    assert {t.section for t in cards} == set(o.topics)
    by_key = {t.key: t for t in cards}
    state = session.start(bank.empty(), cards, "keyboard", o)
    bank.validate(json.loads(json.dumps(state)))
    for c in cards:
        if c.script == "audio":
            state["round"].update(heard=True, replays=1)
        state = session.submit(state, by_key, c.answer)
        assert state["round"]["results"][-1] == "correct"
        state = session.advance(state)
    assert sum(state["counts"].values()) == 100
    state["round"]["keys"][0] = "noun:invalid"
    with pytest.raises(ValueError):
        bank.validate(state)


def test_no_source_selection_leak():
    with pytest.raises(ValueError):
        bank.Options(("noun", "noun"))
    assert asdict(bank.Options())["count"] == 30
    verbs = list(bank.topic_cards("verb", "text", complete=True))
    for c in verbs:
        if c.left:
            assert c.answer != c.label.removesuffix("形")
            assert c.grade(c.result.written) == c.grade(c.result.kana) == "correct"
    assert any(c.left for c in verbs)
    assert any(c.prompt == "頑張る" for c in verbs)

@pytest.fixture
def app(learning_app):
    return learning_app


def test_mixed_native(learning_app, native_course_screen):
    from kanamemory.free_drill.ui import FreeDrill

    port = native_course_screen
    d = FreeDrill(learning_app, "tap")
    learning_app._verb_drill = d
    d.setup()
    assert port.press("全选")
    assert len(d.options.topics) == 9
    assert port.press("更多选项") and port.press("规则讲解") and port.press("ワ行活用")
    assert port.press("＋ 展开看规律与例外")
    assert port.press("下一页")
    assert port.press("回到练习")
    assert port.press("指定一种变形  ›")
    assert port.press(ext.LABELS["stem"])
    assert d.options.focus == "stem"
    assert port.press("返回多选")
    sample = {}
    for s in bank.SECTIONS:
        for c in bank.topic_cards(s, "mixed", complete=True):
            sample.setdefault((s, c.source, c.script), bank.Ticket(s, c))
    cards = list(sample.values())
    d.index = {t.key: t for t in cards}
    d.state = session.start(bank.empty(), cards, d.mode, bank.Options(tuple(bank.SECTIONS), count=100))
    for c in cards:
        if c.script == "audio":
            d.state["round"].update(heard=True, replays=1)
        d.show(autoplay=False)
        assert port.screen["route"] == "verb_question"
        assert port.press("不知道")
        assert port.screen["route"] == "verb_result"
        d.state = session.advance(d.state)
    d.show()
    assert port.screen["route"] == "verb_done"

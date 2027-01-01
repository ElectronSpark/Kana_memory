"""Exercise the same storage, restore and queue boundaries used on Android."""
from dataclasses import asdict, replace
import json
from random import Random
import sqlite3

import pytest

from kanamemory import progress_backup
from kanamemory.free_drill import bank as mixed
from kanamemory.verb_drill import coverage, mastery, route, runtime, session, track
from kanamemory.verb_drill.bank import Bank, Options
from kanamemory.verb_drill.lexicon import paradigms
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.learning_fixtures import learning_app  # noqa: F401

BANK = Bank(paradigms())
POOL = list(BANK.cards(session.defaults()))


def get(word, target="te"):
    return next(c for c in POOL if c.verb.word == word and c.target == target)


@pytest.mark.parametrize("a,b", [("base", "masu"), ("te", "ta"), ("nai", "nakatta"), ("masu", "masen")])
def test_regular_inverse_is_one_pick_but_two_skills(a, b):
    opts = Options(sources=(a, b), targets=(a, b), blank="whole", hints=True)
    pool = [c for c in BANK.cards(opts) if c.verb.word in ("読む", "食べる")]
    assert len(pool) == 4
    chosen = session.choices(pool, 4, Random(3))
    assert len(chosen) == 2 and {c.verb.word for c in chosen} == {"読む", "食べる"}
    assert len({mastery.skill(c) for c in pool}) == 4
    assert len(session.choices([c for c in pool if c.source == b], 4, Random(3))) == 2


def test_keep_special_and_ambiguous_inverses_and_restore_old_mixed_pair():
    opts = Options(sources=("base", "masu", "te"), targets=("base", "masu", "te"), blank="whole")
    pool = list(BANK.cards(opts))
    for word, target in (("する", "masu"), ("読む", "te")):
        cards = [c for c in pool if c.verb.word == word and {c.source, c.target} == {"base", target}]
        assert len(cards) == len(session.choices(cards, 2, Random(2))) == 2
    options = mixed.Options(("verb",), "text", 10)
    pair = [mixed.Ticket("verb", c) for c in mixed.stream("verb", options, True)
            if c.item.word == "読む" and c.blank == "whole" and {c.source, c.target} == {"base", "masu"}]
    assert len(pair) == 2 and len(mixed.balanced(pair, 2, Random(1))) == 1
    saved = session.start(mixed.empty(), pair, "tap", options)
    mixed.validate(saved)
    assert session.resolve(saved["round"], mixed.Bank().resume_index(saved["round"], True)) == pair


def evidence(plan, c, result="correct", **flags):
    r = session.start(session.empty(), [c], "keyboard")["round"]
    return plan.record(c, dict(r, results=[result], **flags))


def test_restoring_pending_and_corrupt_records(learning_app):
    db = learning_app.store._db
    opts = mixed.Options(("verb",), "text", 10, "naide")
    first = next(mixed.stream("verb", opts, True))
    state = session.start(mixed.empty(), [mixed.Ticket("verb", first)], "keyboard", opts)
    state["round"]["draft"] = "か"

    def restore(value):
        row = {"key": mixed.KEY, "value_json": json.dumps(value)}
        progress_backup._validate_settings(db, {"app_setting": [row]})

    restore(state)
    assert session.resolve(state["round"], mixed.Bank().resume_index(state["round"], True))[0].card == first
    for bad in ({}, dict(state, round=dict(state["round"], keys=["verb:removed"])),
                dict(state, round=dict(state["round"], results=["correct"], entered="ばつ"))):
        with pytest.raises(ValueError):
            restore(bad)
    assert state["round"]["draft"] == "か"


def test_legacy_and_auto():
    old = Options()
    assert not any(c.verb.group == "ichidan" for c in BANK.cards(old))
    assert get("食べる").blank == "whole" and get("読む").blank == "tail"
    assert all(c.hint or not c.verb.needs_class for c in POOL)
    for seed in range(25):
        cards = session.choices(POOL, 12, Random(seed))
        assert {c.verb.group for c in cards} >= {"godan", "ichidan"}
        assert len(set(map(session.signature, cards))) == 12
    state = session.start(dict(session.empty(), options=asdict(old)), list(BANK.cards(old))[:4], "tap")
    session.validate(state)
    assert len(session.resolve(state["round"], BANK.resume_index(state["round"]))) == 4


def test_shared_evidence_and_no_automatic_transfer():
    a, b = get("読む"), get("遊ぶ")
    assert mastery.skill(a) == mastery.skill(mixed.Ticket("verb", b))
    assert mastery.skill(get("読む", "masu")) != mastery.skill(get("遊ぶ", "masu"))
    assert mastery.skill(get("行く")) != mastery.skill(get("書く"))
    plan = mastery.Plan(mastery.empty(), "verb", 10)
    for flags in (dict(mode="tap"), dict(mode="table"), dict(hint=True), dict(text=True), dict(replays=2)):
        data = evidence(plan, a, **flags)
        assert not mastery.Plan(data, "verb", 10).evidence(a).independent
    data = evidence(plan, a)
    day = mastery.Plan(data, "verb", 11)
    assert day.evidence(b).due(11)
    assert not day.evidence(replace(a, script="audio"))
    assert not day.evidence(replace(a, source="masu"))
    assert not mastery.Plan(evidence(day, a), "verb", 11).evidence(a).transfers
    update = evidence(day, b)
    mastery.validate(update)
    fresh = mastery.Plan(update, "verb", 11)
    assert fresh.evidence(a).transfers == 1
    assert evidence(fresh, a, "skip") == update
    weak = mastery.Plan(evidence(fresh, a, "stem"), "verb", 12)
    assert weak.evidence(b).errors and not weak.evidence(b).proof_day
    assert weak.priority(b, 0) < weak.priority(get("書く"), 0)
    assert weak.cooldown(a) > weak.cooldown(get("呼ぶ"))
    with pytest.raises(ValueError):
        mastery.validate(dict(data, rules={"bad": {}}))


def test_repair_respects_sections_and_current_position():
    v = lambda w: mixed.Ticket("verb", get(w))
    fillers = list(mixed.topic_cards("number", "text", complete=True))[:8]
    cards = [v("読む"), *(mixed.Ticket("number", c) for c in fillers), v("書く"), v("話す")]
    index = mixed.with_reserves(cards, [v("遊ぶ")])
    state = session.start(mixed.empty(), cards, "keyboard")
    before = list(state["round"]["keys"])
    result = session.submit(state, index, "", reveal=True)
    keys = result["round"]["keys"]
    assert keys[:9] == before[:9] and keys[9] == v("遊ぶ").key and keys[10:] == before[10:]
    assert state["round"]["keys"] == before


def test_optional_check_and_route(learning_app):
    store = learning_app.store
    group = list(BANK.cards(track.options("te", Options())))
    plan = mastery.Plan(mastery.empty(), "verb", 1)
    total, done, transferred, weak, missing = coverage.checks(group, plan)
    assert total > 5 and (done, transferred, weak) == (0, 0, 0)
    assert len(coverage.supplement(missing, plan, Random(2))) == 3
    data = evidence(plan, get("読む"), "unknown")
    next_day = mastery.Plan(data, "verb", 2)
    assert route.catalogue(store, next_day)[1] == route.Step("verb", "te")
    assert route.catalogue(store, mastery.Plan(data, "verb", 2, True))[1].chapter == "masu"
    item = track.entry(track.empty(), "te")
    item["words"] = ["読む", "歌う", "話す", "聞く", "する"]
    item["practice"], _ = track.start(item, "te", Options(), BANK, Random(3), "keyboard")
    saved = track.put(track.empty(), "te", item)
    store.set_setting(track.KEY, saved)
    track.validate(saved)
    pending, _, totals, _ = route.catalogue(store, next_day)
    assert totals["verb"] == (1, 17) and pending == [route.Step("verb", "te", resume=True)]
    assert store.get_setting(track.KEY) == json.loads(json.dumps(saved))


def test_atomic_evidence_failure(learning_app):
    store = learning_app.store
    store._db.execute("CREATE TRIGGER reject_rule BEFORE INSERT ON app_setting "
                      "WHEN NEW.key='forms_evidence_v1' BEGIN SELECT RAISE(ABORT,'disk'); END")
    with pytest.raises(sqlite3.IntegrityError):
        store.set_setting(session.KEY, session.empty(), related={mastery.KEY: mastery.empty()})
    assert store.get_setting(session.KEY) is None
    with pytest.raises(ValueError):
        store.set_setting(session.KEY, session.empty(), related={"scheduler": {}})
    assert store.get_setting(session.KEY) is None


def test_nukedasu_correction_preserves_only_previously_scored_results():
    from kanamemory.free_drill import extensions
    assert all(v.kind != "ichidan" or v.kana.endswith("る") for v in extensions.verb_bank(True).verbs)
    opts = mixed.Options(("verb",), "audio", 10, "naide")
    card = next(c for c in mixed.stream("verb", opts, True) if c.item.word == "抜け出す")
    assert card.grade("ぬけださないで") == card.grade("抜け出さないで") == "correct"
    assert card.grade("ぬけだないで") != "correct"
    ticket = mixed.Ticket("verb", card)
    assert mastery.family(ticket) == "す"
    state = session.start(mixed.empty(), [ticket], "keyboard", opts)
    state["round"].update(heard=True, replays=1, results=["correct"], entered="ぬけだないで")
    mixed.validate(state)
    state["round"]["entered"] = "ばつ"
    with pytest.raises(ValueError):
        mixed.validate(state)

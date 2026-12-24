"""Per-ending lessons, shared answer flow, independent recovery and review scope."""
import asyncio
import json
from random import Random

import pytest

from kanamemory.backup.validation import validate_setting
from kanamemory.free_drill import (bank, clue_cards, clue_rules, clue_ui, course, course_ui,
                                   curriculum, guide, rule_bank, rule_pages)
from kanamemory.swipe_navigation import SwipeNavigator
from kanamemory.swipe_runtime import handle_swipe
from kanamemory.verb_drill import mastery, runtime, session
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.learning_fixtures import learning_app  # noqa: F401
from support.native_answer_screen import native_course_screen  # noqa: F401


@pytest.fixture
def app(learning_app):
    return learning_app


@pytest.fixture
def full_pool(monkeypatch):
    complete = rule_bank.catalogue
    monkeypatch.setattr(rule_bank, "catalogue", lambda section, full=False: complete(section, True))


def test_each_rule_has_a_trial_and_transfer(full_pool):
    plan = mastery.Plan(mastery.empty(), "free", 1)
    rng = Random(19)
    assert sum(map(len, curriculum.UNITS.values())) == len(curriculum.GROUPS)
    for group in curriculum.GROUPS.values():
        samples, trials, extra = rule_bank.lesson(group, rng, plan)
        assert len(samples) == len(trials) == (len(group.endings) or 1)
        assert len(extra) >= 2, group
        for i, trial in enumerate(trials):
            clue = clue_rules.lesson(group, (samples[i] or trial).item)
            assert clue and clue.rows and clue.why, group
            for row in clue.rows:
                assert all(piece.count("|") % 2 == 0 for piece in row.split("/")), row
            assert curriculum.classify(group.section, trial.card) == (
                group.key, group.endings[i] if group.endings else "")
            if samples[i]:
                assert rule_bank.identity(samples[i]) != rule_bank.identity(trial)
            if group.section == "verb" and group.target in bank.verbs.LABELS:
                assert rule_pages.focus(group, trial)
        words = [rule_bank.identity(c) for c in samples + trials + extra if c]
        if group.variant not in ("いい", "iku"):
            assert len(set(words)) == len(words), group
        for ticket in trials + extra:
            assert not ticket.shared
            assert ticket.grade(ticket.answer) == "correct"
        if group.key == "verb.masu.godan":
            assert len({c.answer for c in trials + extra}) == len(trials + extra)
            assert len({c.item.family for c in extra}) == len(extra)
        if group.target == "te":
            assert {c.card.target for c in trials + extra} == {"te", "ta"}
    keys = list(curriculum.GROUPS)
    all_cards = rule_bank.review(keys, rng, plan)
    assert len({t.key for t in all_cards}) == len(keys)
    assert {curriculum.classify(t.section, t.card)[0] for t in all_cards} == set(keys)


def test_clue_diagrams_and_guide_pages(learning_app, native_course_screen):
    from kanamemory.free_drill.ui import FreeDrill

    port = native_course_screen
    d = FreeDrill(learning_app, "tap")
    learning_app._verb_drill = d
    for title in guide.ORDER:
        count = 3 if title in ("て・た形", "五段换段") else len(guide.LESSONS[title])
        for page in range(count):
            guide.panel(d, title, page, expanded=True)
            assert any(n.get("text") == "收起补充" for n in port.controls())
    for clue in (clue_cards.WA, clue_cards.WA_USE, clue_cards.TA, clue_cards.SA, clue_cards.row_shift("ぐ")):
        for row in clue.rows:
            jp, latin = clue_ui.lines(row, True)
            assert "|" not in jp.text and "|" not in latin.text
            marks = latin._forms_spec["marks"]
            assert marks and all(b == a + 1 and latin.text[a] in "aiueo" for a, b, _ in marks)
            assert len(list(clue_ui.lines(row, False))) == 1
    guide.panel(d, "问候语音变")
    assert port.press("＋ おはよう里对应哪一段？")
    assert port.press("＋ 再看来历")
    assert any("ありがたう" in n.get("text", "") for n in port.controls())
    assert port.press("下一页") and all("ありがたう" not in n.get("text", "") for n in port.controls())
    assert len(list(clue_ui.lines("買|ひ|ます → 買|い|ます", True))) == 1
    guide.panel(d, "ワ行活用", 1, expanded=True)
    assert sum(n.get("text") == "かう → かいます" for n in port.controls()) == 1
    rows = list(clue_ui.diagram(clue_cards.WA, True, reserved=("かいます",)))
    assert len(rows) == len(list(clue_ui.diagram(clue_cards.WA, True))) - 1
    for level, example in ((1, "つかう → つかわない"), (2, "使ふ → 使う")):
        rows = list(clue_ui.disclosure(clue_cards.WA, True, level, None, reserved=("かう",)))
        texts = [getattr(n, "text", "") for n in rows]
        assert not any("買う" in t for t in texts if t)
        assert any(getattr(child, "text", "") == example for row in rows for child in getattr(row, "children", ()))


def test_te_ta_clues_match_the_ending():
    for group in curriculum.GROUPS.values():
        title = course_ui.example_title(group)
        if group.key in {"verb.te." + family for family in curriculum.SOUNDS}:
            assert title == group.title.split(" → ")[0] and len(title) <= 10
        else:
            assert title == group.title
    for family, end, change in (("むぶぬ", "ぶ", "あそんで"), ("うつる", "る", "かえって"),
                                ("く", "く", "かいて"), ("ぐ", "ぐ", "およいで")):
        clue = clue_rules.verb("te", family, end)
        assert change in "".join(clue.rows).replace("|", "")
        assert clue_rules.verb("ta", family, end) == clue
    assert clue_rules.verb("te", "iku", "く") != clue_rules.verb("te", "く", "く")
    assert clue_rules.verb("masu", "godan", "う") is clue_cards.WA
    assert clue_rules.verb("masu", "godan", "ぐ").rows[0].startswith("が ぎ |ぐ| げ ご/")
    assert clue_rules.verb("te", "うつる", "う") is not clue_cards.WA


def test_guided_round_backup_and_fixed_order(full_pool):
    plan = mastery.Plan(mastery.empty(), "free", 1)
    key = "verb.masu.godan"
    bundle, index = course.prepare([key], True, "tap", Random(1), plan)
    state = bundle["practice"]
    order = list(state["round"]["keys"])
    assert len(order) == 12
    for i in range(len(order)):
        state = session.submit(state, index, "", reveal=True)
        assert state["round"]["keys"] == order
        state = session.advance(state)
    data = course.advance(dict(course.empty(), learn=bundle), "learn", state)
    assert data["done"] == [key] and not data["learn"]
    data["review"], _ = course.prepare([key], False, "tap", Random(2), plan)
    validate_setting(course.KEY, json.loads(json.dumps(data)))
    with pytest.raises(ValueError):
        validate_setting(course.KEY, dict(data, done=[]))
    with pytest.raises(ValueError):
        validate_setting(course.KEY, dict(data, done=[key, key]))


def test_guided_navigation_and_isolation(learning_app, native_course_screen, full_pool, monkeypatch):
    app, port = learning_app, native_course_screen
    monkeypatch.setattr(course_ui, "create_task_awake", lambda loop, task: asyncio.run(task))
    app.loop = None
    app._swipe_navigator = SwipeNavigator(cooldown_seconds=0)
    runtime.open_drill(app)
    assert port.press("学习下一个规则")
    def texts():
        return [n.get("text", "") for n in port.controls()]

    assert "う → います" not in texts() and "下一页" not in texts()
    assert not handle_swipe(app, 1)
    assert port.press("看第一个例子")
    assert "う → います" in texts() and "く → きます" not in texts()
    saved = app.store.get_setting(course.KEY)
    assert "＋ 再看来历" not in texts()
    assert port.press("＋ 为什么这样变？")
    assert any("kaw-" in text for text in texts())
    assert port.press("＋ 再看来历") and any("ハ行転呼" in text for text in texts())
    assert "收起补充" not in texts() and not any("kaw-" in text for text in texts())
    assert port.press("收起来历") and any("kaw-" in text for text in texts())
    assert port.press("＋ 再看来历")
    assert port.press("罗马音") and "收起来历" in texts()
    assert not any("kaw" in text for text in texts())
    assert port.press("罗马音") and port.press("看规律") and port.press("返回")
    assert "收起来历" in texts()
    app.go_back()
    assert "＋ 再看来历" in texts() and "收起来历" not in texts()
    assert port.press("收起补充") and "＋ 为什么这样变？" in texts()
    assert app.store.get_setting(course.KEY) == saved
    assert not handle_swipe(app, 1)
    assert port.press("看规律") and port.press("返回")
    app.go_back()
    assert port.press("继续本组规则") and "例子 1 / 9" in texts()
    assert port.press("＋ 为什么这样变？")
    assert port.press("换个词试试")
    assert port.screen["route"] == "verb_question"
    drill = app._verb_drill
    card = drill.index[drill.state["round"]["keys"][0]].card
    from kanamemory.verb_drill.question_ui import prompt
    parts = prompt(drill, card, False)
    assert parts[-2]._forms_spec["role"] == "plain"
    assert parts[-1]._forms_spec["role"] == "chip" and parts[-1].text.startswith(card.label)
    assert drill.index[drill.state["round"]["keys"][0]].item.kana.endswith("う")
    assert not handle_swipe(app, 1)
    assert app._verb_drill.update(draft="あ")
    app.go_back()
    assert port.press("继续本组规则")
    assert app._verb_drill.state["round"]["draft"] == "あ"
    for i in range(12):
        if 0 < i < 9:
            assert f"例子 {i+1} / 9" in texts()
            assert "＋ 为什么这样变？" in texts() and "收起补充" not in texts()
            assert port.press("换个词试试" if "换个词试试" in texts() else "试一试")
        if i == 9:
            assert "本组试做结束" in texts() and "试做 9 题 · 答对 0 题" in texts()
            app.go_back()
            assert port.press("继续本组规则")
            assert port.press("再看规律") and port.press("返回")
            assert port.press("开始合练 · 3 题")
            app.go_back()
            assert port.press("继续本组规则")
        assert (f"{i+1} / 9" if i < 9 else f"{i-8} / 3") in texts()
        assert port.press("不知道")
        label = "下一个例子" if i < 8 else "完成本组试做" if i == 8 else "下一题"
        assert port.press("查看结果" if i == 11 else label)
    assert app.page == "verb_done" and "合练答对 0 / 3 题" in texts()
    assert port.press("学习下一个规则") and port.press("看例子") and port.press("换个词试试")
    assert app._verb_drill.update(draft="み")
    app.go_back()
    assert port.press("练习上一组")
    assert all(c.item.kind == "godan" and c.card.target == "masu" for c in app._verb_drill.index.values())
    app.go_back()
    assert port.press("继续本组规则")
    assert app._verb_drill.state["round"]["draft"] == "み"
    data = app.store.get_setting(course.KEY)
    validate_setting(course.KEY, data)
    assert data["last"] and data["learn"]
    app.go_back()
    assert port.press("练习所有学过的规则")
    assert app._verb_drill.slot == "review"
    validate_setting(course.KEY, app.store.get_setting(course.KEY))
    assert app.store.get_setting(bank.KEY) is None
    runtime.reset_progress(app._verb_drill)
    assert app.store.get_setting(course.KEY) == course.empty()



@pytest.mark.parametrize("key,tools", [
    ("verb.mashita.godan", ["换一组", "清空", "退格"]),
    ("adjective.past.i", ["换一组", "清空", "退格"]),
])
def test_shared_tap_toolbar_and_undo_clear(learning_app, native_course_screen, full_pool, monkeypatch, key, tools):
    from kanamemory.spelling_input import SETTING, TAP

    app, port = learning_app, native_course_screen
    monkeypatch.setattr(course_ui, "create_task_awake", lambda loop, task: asyncio.run(task))
    app.store.set_setting(SETTING, TAP)
    runtime.open_drill(app)
    course_ui.open_group(app._verb_drill, [key])
    drill = app._verb_drill
    drill.enter("question")

    def toolbar():
        return [n["text"] for n in port.controls() if n["kind"] == "button" and n["text"] in tools]

    def tap():
        key = next(n for n in port.controls() if "spelling.key.0." in n.get("id", ""))
        assert port.press(key["text"])
        return key["text"]

    assert toolbar() == tools
    assert [n["text"] for n in port.screen["dock"][-1]["children"]] == ["更多", "不知道", "提交"]
    assert sum("spelling.key." in n.get("id", "") for n in port.controls()) == 6
    first = tap()
    tap()
    assert port.press("退格") and drill.state["round"]["draft"] == first
    assert port.press("清空") and not drill.state["round"]["draft"]
    assert port.press("撤销清空") and drill.state["round"]["draft"] == first
    assert port.press("清空") and not drill.state["round"]["draft"]
    assert port.press("点选拼写 ▾") and port.press("键盘输入")
    assert "撤销清空" not in [n.get("text") for n in port.controls()]
    assert "换一组" not in toolbar() and "退格" not in toolbar()
    assert port.press("键盘输入 ▾") and port.press("点选拼写")
    assert toolbar() == tools


def test_legacy_order_and_pending_answer(full_pool):
    plan = mastery.Plan(mastery.empty(), "free", 1)
    group = curriculum.GROUPS["verb.masu.godan"]
    bundle, index = course.prepare([group.key], True, "tap", Random(9), plan)
    r = bundle["practice"]["round"]
    r["keys"][0], r["keys"][1] = r["keys"][1], r["keys"][0]
    assert course.trial_keys(group, r, index)[1] == r["keys"][0]
    assert course.stage(bundle) == "overview"
    r["draft"] = "か"
    assert course.stage(bundle) == "question"
    state = session.submit(bundle["practice"], index, "", reveal=True)
    assert course.stage(dict(bundle, practice=state)) == "question"
    data = course.advance(dict(course.empty(), learn=bundle), "learn", session.advance(state))
    assert course.stage(data["learn"]) == "example"
    with pytest.raises(ValueError):
        validate_setting(course.KEY, dict(data, learn=dict(bundle, view="bad")))


def test_old_evidence_requires_the_whole_group():
    from types import SimpleNamespace
    plan = SimpleNamespace(rules={})
    for i, ending in enumerate("うくぐすつぬぶむる", 1):
        plan.rules[f"verb|base|masu|{ending}|text"] = mastery.Evidence(day=i, attempts=1)
        assert course.previous(plan)["done"] == (["verb.masu.godan"] if i == 9 else [])
    plan.rules["verb|base|nai|shared|text"] = mastery.Evidence(day=2, attempts=1)
    plan.rules["verb|base|masu|ichidan|audio"] = mastery.Evidence(day=1, attempts=1)
    assert course.previous(plan)["done"] == ["verb.masu.ichidan", "verb.masu.godan"]


def test_regular_inverse_is_optional_and_old_round_wins(full_pool):
    data = dict(course.empty(), done=["verb.masu.godan", "verb.masu.ichidan", "verb.masu.irregular"])
    assert course.next_key(data) == "verb.base.irregular"
    assert set(curriculum.GROUPS) - set(curriculum.ROUTE) == {"verb.base.godan", "verb.base.ichidan"}
    assert course.next_key(dict(data, done=list(curriculum.ROUTE))) is None
    plan = mastery.Plan(mastery.empty(), "free", 1)
    for key in curriculum.OPTIONAL:
        bundle, index = course.prepare([key], True, "tap", Random(12), plan)
        r = bundle["practice"]["round"]
        r["draft"] = "よ"
        saved = dict(data, learn=bundle)
        validate_setting(course.KEY, json.loads(json.dumps(saved)))
        assert course.next_key(saved) == key
        assert course.stage(bundle) == "question"
        with pytest.raises(ValueError):
            course.jump_to_mix(bundle, index)
        assert r["draft"] == "よ"
        assert rule_bank.review([key], Random(1), plan)[0].card.target == "base"


def test_jump_uses_real_mix_and_no_evidence(full_pool):
    plan = mastery.Plan(mastery.empty(), "free", 1)
    rng = Random(44)
    for group in curriculum.GROUPS.values():
        if group.section != "verb" and group.variant != "いい":
            continue
        bundle, index = course.prepare([group.key], True, "tap", rng, plan)
        eligible = group.variant in {"godan", "うつる", "むぶぬ"}
        assert course.can_jump(bundle) == eligible
        if not eligible:
            continue
        n = len(group.endings)
        state = course.jump_to_mix(bundle, index)
        r = state["round"]
        assert bundle["practice"]["round"]["pos"] == 0
        assert r["pos"] == n and r["results"] == ["skip"] * n
        assert state["counts"] == {} and not course.missed_keys(r)
        assert rule_bank.adapt(group, r, n, bundle["examples"], index, rng, plan) is r
        if group.target == "te":
            assert {index[k].card.target for k in r["keys"][n:]} == {"te", "ta"}
        saved = dict(bundle, practice=state, view="question")
        assert not course.can_jump(saved)
        assert course.progress(saved) == ("合练", 0, len(r["keys"]) - n)
        validate_setting(course.KEY, dict(course.empty(), learn=saved))


@pytest.mark.parametrize("midway", (False, True))
def test_jump_from_overview_and_example(learning_app, native_course_screen, full_pool, monkeypatch, midway):
    app, port = learning_app, native_course_screen
    monkeypatch.setattr(course_ui, "create_task_awake", lambda loop, task: asyncio.run(task))
    app.loop = None
    runtime.open_drill(app)
    assert port.press("学习下一个规则")
    if midway:
        assert port.press("看第一个例子") and port.press("换个词试试")
        assert port.press("不知道") and port.press("下一个例子")
    profile = app.store.get_setting(mastery.KEY)
    assert port.press("直接合练")
    assert app.page == "verb_question"
    saved = app.store.get_setting(course.KEY)
    assert not saved["done"]
    r = saved["learn"]["practice"]["round"]
    assert r["results"] == (["unknown"] + ["skip"] * 8 if midway else ["skip"] * 9)
    assert r["pos"] == 9 and course.stage(saved["learn"]) == "question"
    assert app.store.get_setting(mastery.KEY) == profile
    if midway:
        assert saved["marks"]["verb.masu.godan"] == {"う": "weak"}
        assert any(app._verb_drill.index[k].item.kana.endswith("う") for k in r["keys"][9:])
    else:
        assert "marks" not in saved
    validate_setting(course.KEY, saved)
    app.go_back()
    assert port.press("继续本组规则") and app.page == "verb_question"
    assert app._verb_drill.state["round"] == r
    for i in range(3):
        assert port.press("不知道") and port.press("查看结果" if i == 2 else "下一题")
    assert app.store.get_setting(course.KEY)["done"] == ["verb.masu.godan"]
    texts = [n.get("text", "") for n in port.controls()]
    assert "合练答对 0 / 3 题" in texts
    assert [t for t in texts if t.startswith("试做答对")] == (["试做答对 0 / 1 题 · 跳过 8 题"] if midway else [])
    app.go_back()
    assert port.press("规则单元目录  〉") and port.press("动词 · 辞书形　0/1 · 选练 0/2")
    assert port.press("五段 · 辞书形　·　选练")
    assert app._verb_drill.group.key == "verb.base.godan"


def test_guided_mix_reacts_once_and_roundtrips(full_pool):
    plan = mastery.Plan(mastery.empty(), "free", 1)
    rng = Random(23)
    for key, ending in (("verb.masu.godan", "ぐ"), ("verb.masu.irregular", "kuru")):
        group = curriculum.GROUPS[key]
        bundle, index = course.prepare([key], True, "tap", rng, plan)
        state = bundle["practice"]
        old = state["round"]["keys"][:]
        n = len(group.endings)
        for i, family in enumerate(group.endings):
            state = session.advance(session.submit(state, index, index[old[i]].answer, reveal=family == ending))
        r = rule_bank.adapt(group, state["round"], n, bundle["examples"], index, rng, plan)
        assert r["keys"][:n] == old[:n]
        extra = [index[k] for k in r["keys"][n:]]
        if ending == "kuru":
            assert r["keys"][-1] == old[1]
            twice = dict(r, results=r["results"] + ["correct", "correct", "unknown"])
            assert course.missed_keys(twice) == [old[1]]
            assert twice["results"].count("unknown") == 2
        else:
            assert any(t.item.kana.endswith(ending) for t in extra)
            assert len({t.item.kana[-1] for t in extra}) == 3
        state = dict(state, round=r)
        saved = dict(course.empty(), learn=dict(bundle, practice=state))
        validate_setting(course.KEY, json.loads(json.dumps(saved)))
        assert set(course.restore(saved["learn"], True)) >= set(r["keys"])
        r["keys"][-1] = old[0]
        with pytest.raises(ValueError):
            course.validate(saved)


def test_rotation_and_preview(full_pool):
    from kanamemory.free_drill import teaching
    plan = mastery.Plan(mastery.empty(), "free", 1)
    group = curriculum.GROUPS["verb.masu.godan"]
    endings = set()
    for seed in range(30):
        _, _, fresh = rule_bank.lesson(group, Random(seed), plan)
        endings.update(c.item.kana[-1] for c in fresh)
    assert endings == set(group.endings) - {"ぬ"}
    for group in curriculum.GROUPS.values():
        if teaching.recall(group):
            samples, trials, mix = rule_bank.lesson(group, Random(4), plan)
            assert samples == [None]
            if group.variant == "native":
                assert trials[0].item.value != 10
            for card in trials + mix:
                assert card.answer in teaching.memory_line(card)
    chains = [rule_pages.overview(g) for g in curriculum.GROUPS.values() if g.section == "auxiliary"]
    assert len(set(chains)) == len(chains) == 71


def test_mark_only_independent_and_keep_old_records(full_pool):
    plan = mastery.Plan(mastery.empty(), "free", 1)
    key = "verb.masu.irregular"
    bundle, index = course.prepare([key], True, "tap", Random(5), plan)
    r = bundle["practice"]["round"]
    data = dict(course.empty(), done=[key])
    course.validate(data)
    assert course.label(data, key) == "已学过"
    card = index[r["keys"][1]]
    data = course.record(data, card, dict(r, results=["unknown"]))
    assert course.label(data, key) == "待巩固"
    assert rule_bank.review([key], Random(1), plan, data["marks"])[0].item.kind == "kuru"
    correct = dict(r, results=["correct"], mode=mastery.KEYBOARD)
    for assisted in (dict(correct, hint=True), dict(correct, mode="tap")):
        assert course.record(data, card, assisted) == data
    data = course.record(data, card, correct)
    assert course.label(data, key) == "有独立答对"
    validate_setting(course.KEY, data)
    with pytest.raises(ValueError):
        course.validate(dict(data, marks={key: {"kuru": "bad"}}))

"""Exercise the same page and persistence boundary across all nine forms sections."""
from importlib import import_module
import json

import pytest

from kanamemory.backup.validation import validate_setting
from kanamemory.verb_drill import runtime
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.learning_fixtures import learning_app  # noqa: F401
from support.native_answer_screen import native_course_screen  # noqa: F401


@pytest.fixture
def app(learning_app):
    return learning_app


def use_builtin_bank(section, monkeypatch):
    if section == "verb":
        from kanamemory.verb_drill import ui
        from kanamemory.verb_drill.bank import Bank
        from kanamemory.verb_drill.lexicon import paradigms
        monkeypatch.setattr(ui, "installed_bank", lambda: Bank(paradigms()))
    elif section in {"adjective", "noun"}:
        from kanamemory.predicate_drill import ui
        from kanamemory.predicate_drill.bank import Bank
        from kanamemory.predicate_drill.forms import TERMS
        monkeypatch.setattr(ui, "installed_bank", lambda: Bank(TERMS))
    elif section != "number":
        bank = import_module(f"kanamemory.{section}_drill.bank")
        monkeypatch.setattr(bank, "installed_bank", bank.Bank)


@pytest.mark.parametrize("section", runtime.SECTIONS)
def test_native_drill_reopen_draft_reveal_and_next(app, native_course_screen, section, monkeypatch):
    port = native_course_screen
    use_builtin_bank(section, monkeypatch)
    monkeypatch.setattr(runtime, "schedule_manual_audio", lambda _, task: task.close())
    runtime.open_drill(app, section)

    def press_prefix(prefix):
        name = next(n["text"] for n in port.controls() if n.get("enabled") and n.get("text", "").startswith(prefix))
        assert port.press(name)

    def persisted():
        drill = app._verb_drill
        data = app.store.get_setting(drill.settings_key)
        assert data == json.loads(json.dumps(drill.state))
        validate_setting(drill.settings_key, data)
        return data["round"]

    app._verb_drill.rng.seed(41)
    press_prefix("开始练习")
    assert port.screen["route"] == "verb_question"
    if any(n.get("text") == "改看文字" for n in port.controls()):
        assert port.press("改看文字")
    fields = [n for n in port.controls() if n["kind"] == "field"]
    if fields:
        assert port.bridge.dispatch(port.screen["token"], fields[0]["id"], "edit",
                                    json.dumps({"text": "あ", "composing_start": -1}))
        assert persisted()["draft"] == "あ"
    first = persisted()
    assert not first["results"] and len(first["keys"]) > 1
    token = port.screen["token"]
    assert port.bridge.dispatch(token, "@feedback", "click", "")
    app.return_from_feedback()
    assert not port.bridge.dispatch(token, "@feedback", "click", "")
    assert persisted() == first
    runtime.open_drill(app)
    press_prefix("继续学习")
    assert persisted() == first
    if fields:
        assert any(n["kind"] == "field" and n["text"] == "あ" for n in port.controls())
    token = port.screen["token"]
    reveal = next(n for n in port.controls() if n.get("text") == "不知道")
    assert port.press("不知道")
    assert port.screen["route"] == "verb_result"
    assert not port.bridge.dispatch(token, reveal["id"], "click", "")
    answered = persisted()
    assert answered["results"] == ["unknown"] and answered["keys"][:3] == first["keys"][:3]
    runtime.open_drill(app)
    press_prefix("继续学习")
    assert port.screen["route"] == "verb_result"
    assert persisted() == answered
    assert port.press("下一题")
    second = persisted()
    assert second["pos"] == 1 and second["keys"] == answered["keys"] and second["results"] == ["unknown"]
    assert second["draft"] == ""
    assert app.store._db.execute("SELECT count(*) FROM learning_event").fetchone()[0] == 0


def test_nine_page_route_and_summary(app, native_course_screen, monkeypatch):
    from kanamemory.verb_drill import track
    use_builtin_bank("verb", monkeypatch)
    port = native_course_screen
    def roles():
        return [n["forms"]["role"] for n in port.controls() if n.get("forms")]
    runtime.open_drill(app)
    assert roles().count("nav") == 3 and "hero" in roles()
    assert app.store.get_setting(track.KEY, None) is None
    assert port.press("学习路线") and roles().count("lesson") == 17
    assert port.press("辞书形") and port.screen["route"] == "verb_chapter"
    runtime.open_drill(app)
    assert port.press("看规则  〉")
    assert any("换回う段" in n.get("text", "") for n in port.controls())
    assert port.press("展开 · 五段换段")
    assert port.press("遊ぶ") and port.press("罗马音")
    assert port.press("为什么叫「五段」？      展开")
    assert port.press("返回原课")
    assert port.press("直接练习 · 辞书形")
    for pos in range(5):
        assert port.screen["route"] == "verb_question" and "progress" in roles()
        assert port.press("不知道")
        assert port.screen["route"] == "verb_result"
        if pos == 0:
            before = app.store.get_setting(track.KEY)
            assert port.press("查看规则 · 辞书形")
            assert port.press("返回作答结果")
            assert port.screen["route"] == "verb_result"
            assert app.store.get_setting(track.KEY) == before
        assert port.press("罗马音")
        assert port.press("查看结果" if pos == 4 else "下一题")
    assert "ring" in roles()
    completed = app.store.get_setting(track.KEY)
    assert port.press("学习记录  〉") and "bar" in roles()
    assert port.press("预览明天")
    runtime.open_drill(app)
    assert port.press("自由练习") and roles().count("tile") == 9
    assert port.press("数字") and port.press("100")
    assert app.store.get_setting(track.KEY) == completed
    assert app._verb_drill.options.count == 100


def test_difference_marks_do_not_change_answer():
    from kanamemory.verb_drill.contrast import differences, reason
    assert differences("読んて", "読んで", True) == ([[2, 3, "bad"]], [[2, 3, "target"]])
    assert "浊点" in reason("んて", "んで", "")
    assert differences("きた", "きった", True) == ([], [[1, 2, "target"]])


def test_shared_final_s_is_not_a_shared_stem():
    from kanamemory.verb_drill.contrast import row_marks, reading_ranges
    from kanamemory.verb_drill.forms import Verb, inflect
    forms = [inflect(Verb("流す", "ながす", "godan"), target) for target in ("masu", "base")]
    assert row_marks(forms) == [[[1, 2, "source"]], [[1, 2, "target"]]]
    assert row_marks(forms, True) == [[[6, 7, "source"]], [[5, 6, "target"]]]
    assert reading_ranges("流します", "ながします") == [[0, 1, "流", "なが"]]


def test_audio_rule_retry_stays_in_chapter(app, native_course_screen, monkeypatch):
    from kanamemory.verb_drill import mastery, review_ui, route, session, track
    from kanamemory.verb_drill.bank import Options
    port = native_course_screen
    use_builtin_bank("verb", monkeypatch)
    monkeypatch.setattr(runtime, "schedule_manual_audio", lambda _, task: task.close())
    owner = runtime.open_drill(app, "verb")
    branch = owner.open_track()
    branch.enter("base", render=False)
    opts = track.options("base", Options(medium="audio"))
    pool = list(branch.bank.cards(opts))
    cards = [next(c for c in pool if mastery.family(c) == family)
             for family in ("す", "く", "shared")]
    branch.supplement(opts, cards, pool)
    for i, c in enumerate(cards):
        assert branch.update(heard=True, replays=1, mode="keyboard")
        assert branch.save(session.submit(branch.state, branch.index, c.answer if i else "わ"))
        assert branch.save(session.advance(branch.state))
        if i == 0:
            branch.round_proof.clear()  # lost volatile details of an incorrect answer
    branch.done()
    assert any("共答 1" in n.get("text", "") for n in port.controls())
    assert port.press("学习记录  〉")
    assert any("可独答验证 2" in n.get("text", "") for n in port.controls())
    assert port.press("针对练习")
    child = app._verb_drill
    after = app.store.get_setting(track.KEY)
    track.validate(after)
    assert child.item["words"] == branch.item["words"]
    assert all(mastery.skill(child.index[k]) == mastery.skill(cards[0])
               for k in child.state["round"]["keys"])
    review_ui.records(child, route.Step("verb", "base"))
    assert not any(n.get("text") == "针对练习" for n in port.controls())
    assert after == app.store.get_setting(track.KEY)

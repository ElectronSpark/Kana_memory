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
    press_prefix("继续上次练习")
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
    press_prefix("继续上次练习")
    assert port.screen["route"] == "verb_result"
    assert persisted() == answered
    assert port.press("下一题")
    second = persisted()
    assert second["pos"] == 1 and second["keys"] == answered["keys"] and second["results"] == ["unknown"]
    assert second["draft"] == ""
    assert app.store._db.execute("SELECT count(*) FROM learning_event").fetchone()[0] == 0

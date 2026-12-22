"""Track persistence, shared Android editor, and inert optional teaching content."""
import importlib.util
import json
from pathlib import Path
from random import Random
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory import content_pack, ui_components as u
from kanamemory.app import KanaMemory
from kanamemory.backup.validation import validate_setting
from kanamemory.domain import StudyStore
from kanamemory.native_answer_ui import answer_page
from kanamemory.verb_drill import runtime, session, track, tutorial, ui
from kanamemory.verb_drill.bank import Bank, Options
from kanamemory.verb_drill.forms import LABELS, inflect
from kanamemory.verb_drill.lexicon import paradigms
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, descendants, text_of
from support.learning_fixtures import learning_app  # noqa: F401

BANK = Bank(tuple(paradigms()))


def sample():
    lessons = {}
    for key, label in LABELS.items():
        sections = []
        for v in BANK.verbs[:3]:
            src, dst = inflect(v, "masu" if key == "base" else "base"), inflect(v, key)
            example = dict(source=src.written, source_kana=src.kana, target=dst.written,
                           target_kana=dst.kana, note="")
            sections.append(dict(heading=v.word, body="测试", examples=[example]))
        lessons[key] = dict(title=label, sections=sections)
    return dict(version=1, lessons=lessons)


@pytest.mark.parametrize("layout", ["sharded", "legacy"])
def test_optional_namespace_on_disk(tmp_path, monkeypatch, layout):
    path = Path(__file__).resolve().parents[1] / "tools/build_teaching_content.py"
    spec = importlib.util.spec_from_file_location("build_teaching_content", path)
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    source = tmp_path / "source"
    source.mkdir()
    pack = tmp_path / "pack.sqlite3"
    monkeypatch.setenv("KANAMEMORY_TEACHING_PACK", str(pack))
    monkeypatch.setattr(builder, "_CACHE_DIR", tmp_path / "cache")

    def write(name, value):
        doc = content_pack.namespace_document(name, value)
        (source / (name+".json")).write_text(json.dumps(doc), encoding="utf8")
        builder.build(source, pack, profile="demo", layout=layout)

    write("other", {})
    assert tutorial.installed() == {}
    data = sample()
    write(tutorial.NAMESPACE, data)
    assert tutorial.installed() == data["lessons"]
    good = pack.read_bytes()
    data["lessons"]["te"]["sections"][0]["examples"][0]["target_kana"] = "たべた"
    with pytest.raises(content_pack.ContentPackError):
        write(tutorial.NAMESPACE, data)
    assert pack.read_bytes() == good
    del data["lessons"]["te"]
    with pytest.raises(ValueError):
        tutorial.validate(data)


def test_revising_a_lesson_only_reopens_its_reading():
    lessons = sample()["lessons"]
    progress = track.empty()
    for key in ("masu", "te"):
        item = track.reading(track.entry(progress, key), lessons[key])
        progress = track.put(progress, key, dict(item, read=True, words=["読む"]))
    lessons["te"]["sections"][1]["body"] = "修订"
    assert track.status(progress, lessons) == (1, 0)
    item = track.reading(track.entry(progress, "te"), lessons["te"])
    assert not item["read"] and item["section"] == 0 and item["words"] == ["読む"]
    assert track.entry(progress, "masu")["read"]


@pytest.mark.parametrize("medium", ["text", "mixed", "audio"])
def test_each_lesson_can_be_completed_and_resumed(medium):
    progress = track.empty()
    for key in LABELS:
        item = track.entry(progress, key)
        new, index = track.start(item, key, Options(medium=medium), BANK, Random(2), "tap")
        item = track.record(item, new, index)
        assert len(new["round"]["keys"]) == track.GOAL
        for identity in new["round"]["keys"]:
            card = index[identity]
            assert card.target == key and card.source == ("masu" if key == "base" else "base")
            if card.script == "audio":
                new["round"]["heard"] = True
            result = session.submit(new, index, card.slots[-1])
            item = track.record(item, result, index)
            assert track.record(item, result, index) == item
            new = session.advance(result)
            item = track.record(item, new, index)
        assert len(item["words"]) == track.GOAL
        progress = track.put(progress, key, item)
    validate_setting(track.KEY, json.loads(json.dumps(progress)))
    assert track.status(progress, {}) == (0, len(LABELS))


def test_noncredit_and_deduplication():
    item = track.entry(track.empty(), "te")
    for mode in ("hint", "text", "skip", "unknown", "wrong", "correct"):
        state, index = track.start(item, "te", Options(medium="audio"), BANK, Random(3), "tap")
        r = state["round"]
        r.update(heard=True, text=mode == "text", hint=mode == "hint")
        item = track.record(item, state, index)
        answer = index[r["keys"][0]].answer
        result = session.submit(state, index, "わ" if mode == "wrong" else answer,
                                reveal=mode == "unknown", skip=mode == "skip")
        item = track.record(item, result, index)
        assert len(item["words"]) == int(mode == "correct")
    # Force the very same verb, since normal sampling now seeks different verbs.
    first = index[r["keys"][0]]
    again = session.start(item["practice"], [first], "tap")
    again["round"]["heard"] = True
    item = track.record(item, again, index)
    item = track.record(item, session.submit(again, index, first.answer), index)
    assert item["words"] == [first.verb.word]
    fresh, _ = track.start(item, "te", Options(medium="audio"), BANK, Random(3), "tap")
    assert first.key not in fresh["round"]["keys"]
    progress = track.put(track.empty(), "te", item)
    validate_setting(track.KEY, progress)
    for change in (dict(words=["読む", "読む"]), dict(section=-1), dict(read=True), dict(edition=1)):
        with pytest.raises(ValueError):
            validate_setting(track.KEY, track.put(progress, "te", dict(item, **change)))
    with pytest.raises(ValueError):
        validate_setting(track.KEY, track.put(progress, "ta", item))


def test_reader_round_and_free_draft_use_separate_backup_entries(learning_app, tmp_path, monkeypatch):
    app = learning_app
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(ui, "installed_bank", lambda: BANK)
    monkeypatch.setattr(tutorial, "installed", lambda: sample()["lessons"])
    for name in ("focus_answer", "dismiss_keyboard", "keep_above_keyboard", "bind_enter_submit"):
        monkeypatch.setattr(u, name, Mock())
    def click(label):
        b = next(w for w in descendants(app.body) if w.text == label)
        b.on_press(b)

    def field():
        return next(w for w in descendants(app.body) if hasattr(w, "kana_question"))

    def edit(text):
        widget = field()
        widget.value = text
        widget.on_change(widget)

    def back():
        assert KanaMemory._go_back_navigate(app)

    def check_native():
        frame = answer_page(app, app.page, app.body.children)()
        assert frame and frame.body and frame.actions

    runtime.open_drill(app)
    owner = app._verb_drill
    owner.begin(list(BANK.cards(owner.options)), False)
    edit("み")
    back()
    free = app.store.get_setting(session.KEY)
    before = list(app.store._db.iterdump())
    # The native exporter identifies Toga controls by class. The general fixture
    # otherwise gives every control, including buttons, the same View class.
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
    click("活用支线 · 分课学习与进度")
    assert app.page == "verb_track"
    check_native()
    click("辞书形")
    check_native()
    click("阅读教程 · 辞书形")
    check_native()
    click("下一页")
    back()
    runtime.open_drill(app)
    app._verb_drill.open_track()
    click("辞书形")
    click("继续阅读 · 辞书形")
    assert "飲む" in text_of(app.body)
    click("下一页")
    click("读完本课")
    click("开始练习 · 5 题")
    edit("よ")
    back()
    back()
    branch = app._verb_drill
    assert any("已读" in getattr(w, "_forms_spec", {}).get("status", "") for w in descendants(app.body))
    branch.enter("te")
    branch.practice()
    edit("て")
    back()
    back()
    branch.enter("base")
    click("继续练习 · 1/5")
    assert field().value == "よ"
    edit(branch.index[branch.state["round"]["keys"][0]].answer)
    click("提交")
    assert len(branch.item["words"]) == 1
    progress = runtime.load_track(app)
    assert track.entry(progress, "te")["practice"]["round"]["draft"] == "て"
    assert track.entry(progress, "base")["read"]
    assert app.store.get_setting(session.KEY) == free
    assert [line for line in app.store._db.iterdump() if track.KEY not in line and "forms_evidence_v1" not in line] == before
    with StudyStore(tmp_path / "restored") as store:
        store.import_backup(app.store.export_backup())
        assert store.get_setting(session.KEY) == free
        assert store.get_setting(track.KEY) == progress
    back()
    back()
    back()
    assert app.page == "verb_setup"
    click(next(w.text for w in descendants(app.body) if (w.text or "").startswith("继续分课练习 · 动词")))
    assert field().value == "み"


def test_old_pack_quick_reference_and_save_failure(learning_app, monkeypatch):
    app = learning_app
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(ui, "installed_bank", lambda: BANK)
    monkeypatch.setattr(tutorial, "installed", lambda: {})
    runtime.open_drill(app)
    app._verb_drill.open_track()
    branch = app._verb_drill
    branch.enter("te")
    assert "词形速查" in text_of(app.body) and "阅读教程" not in text_of(app.body)
    assert not branch.item["read"]
    saved = runtime.load_track(app)
    monkeypatch.setattr(runtime, "persist", Mock(side_effect=OSError()))
    branch.enter("ta")
    app.alert.assert_called_once()
    assert runtime.load_track(app) == saved == json.loads(json.dumps(branch.progress))
    assert branch.key == "te"

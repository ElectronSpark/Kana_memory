"""讲解与引导 (the course line's teaching step): what a teaching head becomes, opening a new scope and stop pages.

When the course line reaches a lesson that still has to be taught, app.show_learning_instruction(item) decides
which step the lesson becomes and takes it:
  - its frozen guide question waits for a check of updated material (page 引导题待核);
  - its material is not ready (page 学习材料尚不完整 / 材料待核验);
  - a later ability of a lesson introduced by the batch cards (the batch opens that ability);
  - a lesson the open batch owns (the batch page);
  - an untouched lesson (probe first: open_new_learning_scope decides probe / teach / wait / continue);
  - the guide is paused: no practice kind is left, or the kind of the guide question is switched off (page
    引导已保留);
  - no guide question can be built (page 引导例题暂不可用);
  - the guide page (跟着做);
  - the introduction page (初次学习 / 快速回顾, including J6 R1 read-only lessons).
On the way it writes four kinds of progress at fixed moments: the shared introduction it skips (shown, then
done), the guided sequence it freezes, the practice question it freezes, and the exposure of an introduction.
This file pins those outcomes, the order of those writes relative to the checks that follow them, that drawing
a guide or introduction page again selects nothing new and writes nothing again, opening a new scope
(probe / teach / existing / wait / continue / error), every control of the stop pages, read-only completion,
and what a problem report captures of the teaching state.

The teaching state is read only through tests/support/course_support.py. Expected values are what the code
does, including what looks odd (each such test says so). Public: synthetic lessons only (ids
"word:synthetic-teach:*"), and lesson dicts built in the test where a state cannot be reached with them.
"""
import pytest

from kanamemory import feedback_context
from kanamemory import intro_batch
from kanamemory import structured_lesson_ui as card_ui
from kanamemory import ui_components as u
from kanamemory.learning_questions import PREFERENCE_VERSION, SOUND_PREFERENCE_VERSION
from support import course_support as course_line
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.learning_fixtures import learning_app  # noqa: F401

PREFS = "learning_preferences_v1"
KINDS = ["vocab_orthography", "vocab_reading"]
HOME = "回到今日"
WRITES = ("open_new_scope", "mark_instruction_exposed", "advance_instruction")


# --- states -----------------------------------------------------------------------------------------------

@pytest.fixture
def app(learning_app):
    return learning_app


def template(prompt, answer, context, mode, choices):
    return {"prompt": prompt, "task": "写出目标词读音。" if mode == "text" else "选出目标词写法。",
            "answer": answer, "accepted_answers": [answer], "input_mode": mode, "choices": choices,
            "strict": True, "feedback": "合成测试说明。",
            "practice": {"schema_version": 1,
                         "task_family": "contextual_reading" if mode == "text" else "contextual_orthography",
                         "context_id": context, "scaffold": "retrieval" if mode == "text" else "recognition",
                         "target_spans": [{"start": 0, "end": 1, "quote": prompt[:1]}],
                         "background_ids": [], "reviewed": True}}


def lesson(suffix="cat", *, contexts=1):
    """A synthetic word lesson with two abilities (use, reading); ``contexts`` 2 gives its "use" ability two
    examples in different sentences, so that its guide is a sequence of two."""
    spelling = [template("ねこがいます。", "猫", "syn-a", "choice", ["猫", "犬"]),
                template("ねこが好きです。", "猫", "syn-c", "choice", ["猫", "犬"])][:contexts]
    return {"id": "word:synthetic-teach:" + suffix, "revision": "synthetic-teach-v1", "family": "word", "title": "猫",
            "reading": "ねこ", "meaning": "猫", "abilities": ["use", "reading"], "depends_on": [],
            "instruction": {"rule": "合成词汇说明。", "example": "猫がいます。"},
            "question_templates": {"vocab_orthography": spelling,
                                   "vocab_reading": [template("猫が寝ています。", "ねこ", "syn-b", "text", [])]}}


def enrol(app, suffix="cat", *, contexts=1, kinds=KINDS):
    """Enrol the synthetic lesson (untouched, stage intro) with ``kinds`` switched on; returns its id."""
    app.store.set_setting(PREFS, {"enabled": list(kinds), SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION})
    content = lesson(suffix, contexts=contexts)
    app.learning_store.enroll(content, now=app._test_clock[0])
    return content["id"]


def untouched(app, cid):
    return app.learning_store.get_item(cid)


def opened(app, cid, level="new"):
    """The lesson after its "use" ability has an initial profile: still at its introduction."""
    learning = app.learning_store
    item = learning.prepare_initial_familiarity(cid, expected_introduction_id=untouched(app, cid)["introduction_id"],
                                                ability="use")
    return learning.set_initial_familiarity(cid, {"use": level}, expected_introduction_id=item["introduction_id"],
                                            instruction_scope=item.get("instruction_scope"))


def guiding(app, cid):
    """The lesson after its introduction: at its guide, nothing frozen yet."""
    item = opened(app, cid)
    app.learning_store.advance_instruction(cid, "intro_done", instruction_scope=item.get("instruction_scope"))
    return app.learning_store.instruction_item(cid, item.get("instruction_scope"))


def made(app, *kinds):
    return [entry for entry in course_line.page_made_with(app) if not kinds or entry[0] in kinds]


def own(log, *names):
    """(name, args, kwargs) of the course line's own calls in a log (only ``names`` when given)."""
    return course_line.calls(log, *names)


def order(log):
    """The names of the calls in a log in order, leaving out the learner store's calls to itself; a drawn page
    appears as ("screen", page name)."""
    return [("screen", call.args[0]) if call.name == "screen" else call.name
            for call in course_line.own_calls(log)]


def writes(log):
    return [call for call in own(log) if call[0] in WRITES]


def watched(app, monkeypatch, *names, answers=None):
    """One ordered log of the teaching step's learner-store calls, the pages drawn and ``names`` (recorded
    only: they do not run)."""
    log = course_line.record_teaching_calls(app, monkeypatch, answers=answers)
    course_line.record_screens(app, monkeypatch, log=log)
    if names:
        course_line.record_entries(app, monkeypatch, real=False, log=log, names=names)
    return log


# --- a. the teaching outcomes -------------------------------------------------------------------------------

def test_a_legacy_guide_bridges_directly_without_drawing_guide_even_when_frozen_or_blocked(app, monkeypatch):
    """A legacy lesson saved in stage=guide (even with a frozen guide question that would have been blocked)
    auto-bridges directly to stage=bridge and hands back via continue_added_learning()."""
    cid = enrol(app)
    item = dict(guiding(app, cid), checkpoint={"guide_question": {"id": "syn-frozen"}})
    asked = []
    course_line.patch_guide_blocked(monkeypatch, lambda store, current, guide: asked.append((current, guide)) or True)
    log = watched(app, monkeypatch, "continue_added_learning")
    app.show_learning_instruction(item)
    assert asked == []
    assert untouched(app, cid)["stage"] == "bridge"
    assert ("screen", "learning_guide") not in order(log)
    assert own(log, "continue_added_learning") == [("continue_added_learning", (), {})]


@pytest.mark.parametrize("status,title,caption", [
    ("instruction_missing", "学习材料尚不完整", "查看材料"),
    ("unverified", "材料待核验", "预览草稿"),
])
def test_material_that_is_not_ready_shows_its_page_and_keeps_the_taught_lesson(app, monkeypatch, status, title,
                                                                                caption):
    """Teaching that may not be shown: page learning_wait with the title for missing or unchecked material,
    its line, 查看材料 / 预览草稿 -> show_learning_detail(item), 回到今日 -> leave_learning(widget). Nothing
    is asked of the learner store; the lesson the teaching pages are about is not changed."""
    cid = enrol(app)
    item = dict(untouched(app, cid), instruction_status=status)
    course_line.replace_teaching_allowed(monkeypatch, lambda current: False)
    course_line.record_controls(monkeypatch)
    pressed = course_line.record_presses(app, "show_learning_detail", "leave_learning")
    log = watched(app, monkeypatch)
    app.show_learning_instruction(item)
    assert course_line.page(app) == ("learning_wait", title)
    assert made(app) == [("label", "原有进度与题目已保存，暂不开始正式教学。", {}), ("button", caption, {}),
                         ("button", HOME, {})]
    assert order(log) == [("screen", "learning_wait")]
    assert course_line.taught_item(app) is None
    course_line.press(app, caption)
    home = course_line.press(app, HOME)
    assert course_line.calls(pressed) == [("show_learning_detail", (item,), {}), ("leave_learning", (home,), {})]


def test_a_later_ability_of_a_batch_lesson_opens_that_ability(app, monkeypatch):
    """An enrolled lesson with an ability scope, at its introduction, without a familiarity choice, that the
    batch cards introduced: open_batch_ability(item) only, after asking is_batch_route(id); the lesson is now
    the one the teaching pages are about."""
    cid = enrol(app)
    item = dict(untouched(app, cid), instruction_scope="syn-scope")
    log = watched(app, monkeypatch, "open_batch_ability", "open_new_learning_scope",
                  answers={"is_batch_route": lambda content_id: True})
    app.show_learning_instruction(item)
    assert own(log) == [("is_batch_route", (cid,), {}), ("open_batch_ability", (item,), {})]
    assert course_line.taught_item(app) is item


def test_a_scoped_lesson_the_batch_cards_did_not_introduce_opens_new_scope(app, monkeypatch):
    cid = enrol(app)
    item = dict(untouched(app, cid), instruction_scope="syn-scope")
    log = watched(app, monkeypatch, "open_batch_ability", "open_new_learning_scope",
                  answers={"is_batch_route": lambda content_id: False})
    app.show_learning_instruction(item)
    assert own(log) == [("is_batch_route", (cid,), {}), ("open_new_learning_scope", (item,), {})]


@pytest.mark.parametrize("stage,extra", [("intro", {}), ("guide", {intro_batch.ITEM_KEY: {}})])
def test_a_lesson_the_open_batch_owns_shows_the_batch(app, monkeypatch, stage, extra):
    """A lesson of the batch route (no scope) at its introduction without a familiarity choice, or at its guide
    with a batch entry in its checkpoint, that the open batch lists: show_intro_batch() only, after reading
    the open batch once."""
    cid = enrol(app)
    item = dict(untouched(app, cid), stage=stage,
                checkpoint={intro_batch.ROUTE_KEY: intro_batch.ROUTE, **extra})
    batch = {"entries": [{"content_id": "word:synthetic-teach:other"}, {"content_id": cid}]}
    log = watched(app, monkeypatch, "show_intro_batch", "open_new_learning_scope",
                  answers={"intro_batch": lambda: batch})
    app.show_learning_instruction(item)
    assert own(log) == [("intro_batch", (), {}), ("show_intro_batch", (), {})]
    assert course_line.taught_item(app) is item


def test_a_batch_route_lesson_the_open_batch_does_not_list_opens_new_scope(app, monkeypatch):
    cid = enrol(app)
    item = dict(untouched(app, cid), checkpoint={intro_batch.ROUTE_KEY: intro_batch.ROUTE})
    log = watched(app, monkeypatch, "show_intro_batch", "open_new_learning_scope",
                  answers={"intro_batch": lambda: {"entries": [{"content_id": "word:synthetic-teach:other"}]}})
    app.show_learning_instruction(item)
    assert own(log) == [("intro_batch", (), {}), ("open_new_learning_scope", (item,), {})]


def test_an_untouched_lesson_opens_new_scope(app, monkeypatch):
    """An enrolled lesson at its introduction without a profile: open_new_learning_scope(item) only (no batch
    question for a lesson without a scope or batch route)."""
    cid = enrol(app)
    item = untouched(app, cid)
    log = course_line.record_teaching_calls(app, monkeypatch, "is_batch_route", "intro_batch")
    entries = course_line.record_entries(app, monkeypatch, real=False, names=("open_new_learning_scope",))
    app.show_learning_instruction(item)
    assert own(entries) == [("open_new_learning_scope", (item,), {})]
    assert own(log) == []
    assert course_line.taught_item(app) is item


def test_legacy_guide_bridges_directly_when_kinds_are_off_or_guide_cannot_be_built(app, monkeypatch):
    """A legacy lesson in stage=guide bridges directly to stage=bridge even when practice kinds are off or
    no guide question could be built; it never opens 引导已保留, 引导例题暂不可用, or 跟着做."""
    cid = enrol(app, contexts=2)
    item = guiding(app, cid)
    app.store.set_setting(PREFS, {"enabled": []})
    log = watched(app, monkeypatch, "continue_added_learning",
                  answers={"guided_question": lambda current, kind, **kwargs: None})
    app.show_learning_instruction(item)
    assert writes(log) == [("advance_instruction", (cid, "bridge"),
                            {"fair_new": False, "instruction_scope": None, "skip_guide": True,
                             "expected_introduction_id": item["introduction_id"]})]
    assert untouched(app, cid)["stage"] == "bridge"
    assert ("screen", "learning_guide") not in order(log)
    assert ("screen", "learning_wait") not in order(log)
    assert own(log, "continue_added_learning") == [("continue_added_learning", (), {})]


def test_a_shared_introduction_skips_directly_to_bridge_without_guide(app, monkeypatch):
    """A lesson at its introduction whose material another ability already showed and whose prerequisites are
    not blocked records mark_instruction_exposed then advances directly to bridge (skip_guide=True)."""
    cid = enrol(app)
    item = opened(app, cid)
    log = watched(app, monkeypatch, "continue_added_learning",
                  answers={"has_other_instruction_exposure": lambda *args, **kwargs: True})
    app.show_learning_instruction(item)
    assert order(log)[:4] == ["has_other_instruction_exposure", "prerequisite_status", "mark_instruction_exposed",
                              "advance_instruction"]
    assert own(log, "has_other_instruction_exposure", "prerequisite_status")[:2] == [
        ("has_other_instruction_exposure", (cid,), {"instruction_scope": None, "personal_revision": None}),
        ("prerequisite_status", (cid, None), {})]
    assert writes(log) == [
        ("mark_instruction_exposed", (cid,), {"expected_introduction_id": item["introduction_id"],
                                              "instruction_scope": None}),
        ("advance_instruction", (cid, "bridge"), {"fair_new": False, "instruction_scope": None, "skip_guide": True,
                                                 "expected_introduction_id": item["introduction_id"]})]
    assert course_line.taught_item(app)["stage"] == "bridge"
    assert ("screen", "learning_guide") not in order(log)
    assert own(log, "continue_added_learning") == [("continue_added_learning", (), {})]


def test_a_shared_introduction_with_blocked_prerequisites_is_shown(app, monkeypatch):
    cid = enrol(app)
    item = opened(app, cid)
    log = watched(app, monkeypatch, answers={"has_other_instruction_exposure": lambda *args, **kwargs: True,
                                             "prerequisite_status": lambda *args, **kwargs: {"blocked": True}})
    app.show_learning_instruction(item)
    assert course_line.page(app) == ("learning_intro", "初次学习")
    assert [call[1][1] for call in writes(log) if call[0] == "advance_instruction"] == []


def test_the_introduction_records_its_exposure_before_it_is_drawn(app, monkeypatch):
    """An enrolled lesson at its introduction: mark_instruction_exposed(id, expected_introduction_id=…,
    instruction_scope=…), then instruction_item(id, scope) — the taught lesson — and only then the page 初次学习;
    the page's main button is 跟着练习 for a lesson with practice examples."""
    cid = enrol(app)
    item = opened(app, cid)
    log = watched(app, monkeypatch)
    app.show_learning_instruction(item)
    assert order(log) == ["has_other_instruction_exposure", "mark_instruction_exposed", "instruction_item",
                          "intro_batch", ("screen", "learning_intro")]
    assert writes(log) == [("mark_instruction_exposed", (cid,), {"expected_introduction_id": item["introduction_id"],
                                                                 "instruction_scope": None})]
    assert own(log, "instruction_item") == [("instruction_item", (cid, None), {})]
    assert course_line.taught_item(app)["checkpoint"]["instruction_exposed_at_utc"]
    assert course_line.page(app) == ("learning_intro", "初次学习")
    assert "开始练习" in course_line.captions(app)


def test_a_compact_familiarity_choice_shows_the_quick_review(app, monkeypatch):
    cid = enrol(app)
    item = opened(app, cid, level="some")
    app.show_learning_instruction(item)
    assert course_line.page(app) == ("learning_intro", "快速回顾")


def test_a_long_authored_rule_stays_complete_and_accessible_after_the_short_example(app, monkeypatch):
    from support.fake_ui import descendants

    rule = "学校に行きます。目的地を表す助詞は「に」です。" * 5
    focus = "「に」表示目的地。"
    sentence = "駅に行きます。"
    lesson = {"id": "grammar:synthetic:destination", "family": "grammar", "revision": "test",
              "instruction": {"rule": rule, "example": sentence}}
    monkeypatch.setattr(card_ui, "lesson_view", lambda _: {"authored": True, "focus": focus, "blocks": [
        {"kind": "pattern", "label": "接续", "text": "場所＋に"}]})
    page = card_ui.grammar_introduction(u, lesson, example_rows=lambda ex: [u.label(ex["example"])])

    def labels():
        return [w.text for w in descendants(page)]

    def tap(label):
        button = next(w for w in descendants(page) if w.text == label and w.on_press)
        button.on_press(button)

    first = labels()
    assert first.index(focus) < first.index(sentence) and rule not in first
    tap("分项查看")
    tap("1 · 规则详解")
    assert labels().count(rule) == 1
    tap("下一项")
    assert rule not in labels()
    tap("完整讲解")
    assert labels().count(rule) == 1
    tap("收起讲解")
    assert labels() == first and lesson["instruction"]["rule"] == rule


def test_grammar_diagram_and_block_words_belong_only_to_the_selected_topic(app, monkeypatch):
    from kanamemory import card_quote_readings, learning_content, lesson_diagram_ui, question_readings
    from support.fake_ui import descendants

    lesson = {"id": "grammar:synthetic:place", "family": "grammar", "revision": "test",
              "instruction": {"rule": "动作地点。", "example": "ここで待ちます。"}}
    view = {"authored": True, "focus": "地点", "diagram": {"nodes": [dict(text="駅", text_role="study")]},
            "blocks": [dict(kind="pattern", label="地点", text="「駅」＋で")]}
    monkeypatch.setattr(card_ui, "lesson_view", lambda _: view)
    monkeypatch.setattr(lesson_diagram_ui, "diagram_widget", lambda *a, **kw: u.label("图"))
    monkeypatch.setattr(u, "speaker_button", lambda callback, label: u.button(label, callback))
    monkeypatch.setattr(card_quote_readings, "quotes_for", lambda _, key: (
        {"駅": [[0, 1, "えき", "course", ["駅", "えき"]]]} if key == "blocks.0.text" else None))
    monkeypatch.setattr(question_readings, "course_words", lambda: {("駅", "えき"): {"word:station"}})
    monkeypatch.setattr(learning_content, "get_learning_item", lambda key: dict(
        id=key, family="word", title="駅", reading="えき", meaning="车站"))
    before = tuple(app.store._db.iterdump())
    calls, spoken = [], []
    page = card_ui.grammar_introduction(u, lesson, known_ids={"word:station"}, furigana=False,
        example_rows=lambda ex: [u.label(ex["example"])], speak=spoken.append,
        word_answers=lambda ids: calls.append(ids) or {"word:station": {"understanding"}})

    def labels():
        return [w.text for w in descendants(page)]

    def press(name):
        button = next(w for w in descendants(page) if w.text == name and w.on_press)
        button.on_press(button)
        return button

    assert "车站" not in labels() and not calls
    press("分项查看")
    press("1 · 图解")
    press("看图中词义和读音")
    assert "駅（えき）" in labels() and "车站" in labels()
    old = press("播放「駅」的读音")
    press("下一项")
    assert "车站" not in labels() and "看这段的词义和读音" in labels()
    old.on_press(old)
    assert spoken == ["えき"]
    press("看这段的词义和读音")
    press("只看词，试着读")
    assert "车站" not in labels() and "播放「駅」的读音" not in labels()
    press("核对词义和读音")
    assert "车站" in labels() and calls == [{"word:station"}]
    assert tuple(app.store._db.iterdump()) == before


def test_grammar_card_offers_word_help_after_introduction_without_a_reading_score(app, monkeypatch):
    from kanamemory import example_dependencies, learning_content
    from kanamemory.example_catalogue import example_identity
    from support.fake_ui import descendants

    texts = ("駅で待ちます。", "駅で会います。")
    lesson = {"id": "grammar:synthetic:place", "family": "grammar", "revision": "test",
              "instruction": {"rule": "动作发生的地点。", "example": texts[0]},
              "examples": [{"text": texts[1]}]}
    cid = "word:station"
    deps = {example_identity(t): {"words": [cid]} for t in texts}
    monkeypatch.setattr(example_dependencies, "example_requirements", deps.get)
    monkeypatch.setattr(learning_content, "get_learning_item", lambda k: dict(
        id=k, family="word", title="駅", reading="えき", meaning="车站"))
    monkeypatch.setattr(card_ui, "lesson_view", lambda _: {"authored": True, "focus": "地点", "blocks": []})
    calls = []

    def render(directions):
        return card_ui.grammar_introduction(
            u, lesson, known_ids={cid}, word_answers=lambda ids: calls.append(ids) or {cid: directions},
            example_rows=lambda example: [u.label(example["example"])])

    before = tuple(app.store._db.iterdump())
    page = render({"understanding"})
    first, second = [w for w in descendants(page) if w.text == "看例句词义和读音"]
    assert not any(w.text == "駅（えき）" for w in descendants(page))
    first.on_press(first)
    assert any(w.text == "駅（えき）" for w in descendants(page))
    assert second.text == "看例句词义和读音"
    assert calls == [{cid}]
    page = render({"understanding", "reading"})
    assert not any(w.text == "看例句词义和读音" for w in descendants(page))
    assert calls == [{cid}, {cid}]
    assert tuple(app.store._db.iterdump()) == before


def test_android_first_grammar_examples_keep_translation_and_audio_source_with_each_sentence(app, monkeypatch):
    from kanamemory import example_dependencies
    from kanamemory.example_catalogue import example_identity
    monkeypatch.setattr(u, "current_platform", "android")
    audio = []
    def annotated(text, **style):
        if style.get("audio"):
            audio.append(text)
        return u.label(text)
    monkeypatch.setattr(app, "annotated_sentence", annotated)
    monkeypatch.setattr(app, "natural_translation_label", lambda _text, translation, **style: u.label(translation))
    monkeypatch.setattr(app, "order_translation_rows", lambda *args, **kwargs: ())
    cid = "grammar:synthetic:examples"
    examples = [{"text": "契約を変更します。", "translation": "变更合同。"},
                {"text": "水を飲みます。", "translation": "喝水。"},
                {"text": "本を読みます。", "translation": "读书。"}]
    lesson = {"id": cid, "family": "grammar", "title": "ます", "revision": "synthetic-v1",
              "abilities": ["understanding"], "instruction": {"rule": "礼貌地表达动作。",
                  "example": examples[0]["text"], "translation": examples[0]["translation"], "examples": examples},
              "question_templates": {}}
    defs = {example_identity(x["text"]): {"grammar": [cid]} for x in examples}
    del defs[example_identity(examples[0]["text"])]
    defs["example:reviewed"] = {"words": ["word:later"]}
    defs[example_identity(examples[2]["text"])] = {"words": ["word:book"]}
    from types import SimpleNamespace
    links = []
    def references(identity, text):
        links.append((identity, text))
        return [cid]
    def reviewed(text, target):
        assert text == examples[0]["text"] and target == cid
        return "example:reviewed"
    monkeypatch.setattr(app, "example_store", lambda: SimpleNamespace(
        teaching_reference_targets=references, reviewed_teaching_identity=reviewed))
    monkeypatch.setattr(example_dependencies, "example_requirements", defs.get)
    from kanamemory import learning_content
    get_item = learning_content.get_learning_item
    monkeypatch.setattr(learning_content, "get_learning_item", lambda key: (
        {"id": key, "family": "word", "title": "契約", "reading": "けいやく", "meaning": "合同"}
        if key == "word:later" else
        {"id": key, "family": "word", "title": "本", "reading": "ほん", "meaning": "书"}
        if key == "word:book" else get_item(key)))
    sounds = []
    monkeypatch.setattr(app, "speak_text", sounds.append)
    monkeypatch.setattr(u, "speaker_button", lambda callback, label: u.button(label, callback))
    monkeypatch.setattr(card_ui, "lesson_view", lambda _item: {"authored": True, "focus": "礼貌体", "blocks": []})
    app.learning_store.enroll(lesson, now=app._test_clock[0])
    app.show_learning_instruction(app.learning_store.instruction_item(cid))
    before = tuple(app.store._db.iterdump())
    shown = course_line.texts(app)
    assert audio == [examples[1]["text"], examples[0]["text"]]
    assert (example_identity(examples[1]["text"]), examples[1]["text"]) in links
    assert shown.index("水を飲みます。") < shown.index("喝水。") < shown.index("这句含未学内容，可以对照译文读。")
    assert shown.index("这句含未学内容，可以对照译文读。") < shown.index("契約を変更します。") < shown.index("变更合同。")
    assert examples[2]["text"] not in shown and examples[2]["translation"] not in shown
    assert "契約（けいやく）" not in shown
    course_line.press(app, "看例句词义和读音")
    assert {"契約（けいやく）", "合同"} <= set(course_line.texts(app))
    speaker = course_line.press(app, "播放「契約」的读音")
    assert sounds == ["けいやく"]
    hide = course_line.press(app, "只看词，试着读")
    speaker.on_press(speaker)
    assert "契約" in course_line.texts(app)
    assert not {"合同", "契約（けいやく）", "播放「契約」的读音"} & set(course_line.texts(app))
    course_line.press(app, "核对词义和读音")
    hide.on_press(hide)
    assert {"合同", "契約（けいやく）"} <= set(course_line.texts(app))
    course_line.press(app, "收起例句词义和读音")
    speaker.on_press(speaker)
    assert sounds == ["けいやく"] and course_line.texts(app) == shown
    course_line.press(app, "完整讲解")
    expanded = course_line.texts(app)
    for x in examples:
        assert expanded.count(x["text"]) == expanded.count(x["translation"]) == 1
    from support.fake_ui import descendants
    primary, additional = [w for w in descendants(app.body) if w.text == "看例句词义和读音"]
    additional.on_press(additional)
    assert primary.text == "看例句词义和读音"
    assert "本（ほん）" in course_line.texts(app) and "契約（けいやく）" not in course_line.texts(app)
    reading = course_line.press(app, "播放「本」的读音")
    assert sounds == ["けいやく", "ほん"]
    course_line.press(app, "收起讲解")
    reading.on_press(reading)
    additional.on_press(additional)
    assert sounds == ["けいやく", "ほん"]
    assert course_line.texts(app) == shown
    course_line.press(app, "看例句词义和读音")
    current = course_line.press(app, "播放「契約」的读音")
    speaker.on_press(speaker)
    monkeypatch.setattr(app, "page", "learning_question")
    current.on_press(current)
    assert sounds == ["けいやく", "ほん", "けいやく"]
    assert tuple(app.store._db.iterdump()) == before


def test_android_grammar_first_contact_exposes_complete_teaching_before_practice(app, monkeypatch, tmp_path):
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(app, "annotated_sentence", lambda text, **style: u.label(text))
    monkeypatch.setattr(app, "natural_translation_label", lambda _text, translation, **style: u.label(translation))
    monkeypatch.setattr(app, "order_translation_rows", lambda *args, **kwargs: ())
    monkeypatch.setattr(app, "example_cards", lambda *args, **kwargs: pytest.fail("used an unrelated example source"))
    cid = "grammar:synthetic:conditional"
    lesson = {"id": cid, "family": "grammar", "title": "条件表达", "revision": "synthetic-v1",
              "abilities": ["understanding"], "instruction": {
                  "summary": "表达前项成立时的安排。", "rule": "用た形加ら。", "example": "着いたら、電話します。",
                  "translation": "到了就打电话。", "prerequisite": {"form": "先认出过去形。"},
                  "contrast": "这里的构形不表示过去发生。",
                  "examples": [{"text": "着いたら、電話します。", "translation": "到了就打电话。"},
                               {"text": "終わったら、帰ります。", "translation": "结束后就回家。"},
                               {"text": "雨が降ったら、休みます。", "translation": "下雨就休息。"}],
              }, "question_templates": {}}
    monkeypatch.setattr(card_ui, "lesson_view", lambda _item: {
        "authored": True, "focus": "表达前项成立时的安排。", "blocks": [
            {"kind": "compare", "label": "两种分支", "rows": [
                ("假设", "还没发生时使用。"), ("先后", "前项发生后再做。")]}]})
    app.learning_store.enroll(lesson, now=app._test_clock[0])
    app.show_learning_instruction(app.learning_store.instruction_item(cid))
    assert course_line.page(app) == ("learning_intro", "初次学习")
    before = tuple(app.store._db.iterdump())
    assert "用た形加ら。" in course_line.texts(app)
    assert "着いたら、電話します。" in course_line.texts(app)
    assert "两种分支" not in course_line.texts(app)
    assert "开始练习" in course_line.captions(app)

    visible = course_line.texts(app)
    course_line.press(app, "分项查看")
    course_line.press(app, "逐句试读 · 2 句")
    assert "終わったら、帰ります。" in course_line.texts(app)
    assert "结束后就回家。" not in course_line.texts(app)
    assert "雨が降ったら、休みます。" not in course_line.texts(app)
    reveal = course_line.press(app, "核对句意")
    assert "结束后就回家。" in course_line.texts(app)
    course_line.press(app, "下一句")
    reveal.on_press(reveal)
    assert "雨が降ったら、休みます。" in course_line.texts(app)
    assert not {"下雨就休息。", "结束后就回家。", "終わったら、帰ります。"}.intersection(course_line.texts(app))
    course_line.press(app, "核对句意")
    assert "下雨就休息。" in course_line.texts(app)
    course_line.press(app, "再读一次")
    assert "下雨就休息。" not in course_line.texts(app)
    course_line.press(app, "上一句")
    assert "结束后就回家。" not in course_line.texts(app)
    course_line.press(app, "改看其他项")
    stale = course_line.control(app, "1 · 两种分支")
    course_line.press(app, "2 · 先掌握")
    stale.on_press(stale)
    assert "先认出过去形。" in course_line.texts(app)
    assert not {"两种分支", "这里的构形不表示过去发生。", "終わったら、帰ります。"}.intersection(course_line.texts(app))
    course_line.press(app, "下一项")
    assert "这里的构形不表示过去发生。" in course_line.texts(app)
    assert "先认出过去形。" not in course_line.texts(app)
    course_line.press(app, "改看其他项")
    course_line.press(app, "4 · 更多例句")
    assert "終わったら、帰ります。" in course_line.texts(app)
    course_line.press(app, "收起分项")
    assert course_line.texts(app) == visible
    course_line.press(app, "分项查看")
    course_line.press(app, "1 · 两种分支")
    assert "两种分支" in course_line.texts(app) and "先认出过去形。" not in course_line.texts(app)
    toggle = course_line.press(app, "完整讲解")
    complete = course_line.texts(app)
    assert complete.count("两种分支") == 1 and "分项查看" in complete
    assert toggle.text == "收起讲解"
    assert {"两种分支", "先认出过去形。", "这里的构形不表示过去发生。",
            "終わったら、帰ります。"} <= set(complete)
    assert complete.count("着いたら、電話します。") == 1
    course_line.press(app, "收起讲解")
    assert "两种分支" not in course_line.texts(app) and "着いたら、電話します。" in course_line.texts(app)
    assert tuple(app.store._db.iterdump()) == before

    # A restored lecture of the same lesson still allows the learner to read all of it without grading.
    app.show_learning_instruction(app.learning_store.instruction_item(cid))
    course_line.press(app, "完整讲解")
    assert "两种分支" in course_line.texts(app)
    assert tuple(app.store._db.iterdump()) == before
    assert app.learning_store.get_unit(cid, "understanding")["review_count"] == 0

    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore

    backup = app.store.export_backup()
    with StudyStore(tmp_path / "grammar-restore", time_zone="UTC") as restored:
        learner = LearningStore(restored)
        restored.import_backup(backup)
        original_store, original_learning = app.store, app.learning_store
        try:
            app.store, app.learning_store = restored, learner
            saved = tuple(restored._db.iterdump())
            app.show_learning_instruction(learner.instruction_item(cid))
            course_line.press(app, "完整讲解")
            assert "两种分支" in course_line.texts(app)
            assert tuple(restored._db.iterdump()) == saved
            handed_back = course_line.record_presses(app, "continue_added_learning")
            course_line.press(app, "开始练习")
            assert own(handed_back) == [("continue_added_learning", (), {})]
            assert learner.instruction_item(cid)["stage"] == "bridge"
            assert learner.get_unit(cid, "understanding")["review_count"] == 0
            from kanamemory.course_line.sentence_history import exposed_utterances
            from kanamemory.example_catalogue import example_identity
            extra = "終わったら、帰ります。"
            assert set(learner.instruction_item(cid)["checkpoint"]["shown_example_ids"]) == {
                example_identity(extra), example_identity("雨が降ったら、休みます。")}
            assert "終わったら帰ります" in exposed_utterances(restored.queries.course_sentence_sources())
            with StudyStore(tmp_path / "post-lesson", time_zone="UTC") as later:
                later.import_backup(restored.export_backup())
                assert "終わったら帰ります" in exposed_utterances(later.queries.course_sentence_sources())
            with StudyStore(tmp_path / "partial", time_zone="UTC") as partial:
                partial.import_backup(backup)
                app.store, app.learning_store = partial, LearningStore(partial)
                app.show_learning_instruction(app.learning_store.instruction_item(cid))
                course_line.press(app, "分项查看")
                course_line.press(app, "逐句试读 · 2 句")
                course_line.press(app, "开始练习")
                assert app.learning_store.instruction_item(cid)["checkpoint"]["shown_example_ids"] == [
                    example_identity(extra)]
        finally:
            app.store, app.learning_store = original_store, original_learning
    # This drawing did not expand the details. A different drawing's list must not leak into it.
    app.show_learning_instruction(app.learning_store.instruction_item(cid))
    course_line.record_presses(app, "continue_added_learning")
    course_line.press(app, "开始练习")
    assert "終わったら帰ります" not in exposed_utterances(app.store.queries.course_sentence_sources())


def test_android_old_grammar_without_an_example_shows_existing_explanation(app, monkeypatch):
    monkeypatch.setattr(u, "current_platform", "android")
    lesson = {"id": "grammar:synthetic:old", "family": "grammar", "title": "旧课",
              "instruction": {"summary": "旧课的规则简述。", "steps": ["旧课留存的步骤。"]}}
    app.show_learning_instruction(lesson)
    assert "旧课的规则简述。" in course_line.texts(app)
    assert "旧课留存的步骤。" not in course_line.texts(app)
    course_line.press(app, "完整讲解")
    assert "• 旧课留存的步骤。" in course_line.texts(app)
    assert app.learning_store.get_item(lesson["id"]) is None


def test_cold_android_grammar_waits_for_its_examples_before_enabling_practice(app, monkeypatch):
    from kanamemory import example_runtime

    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(example_runtime, "request_prewarm", lambda owner: owner is app)
    monkeypatch.setattr(app, "annotated_sentence", lambda text, **style: u.label(text))
    monkeypatch.setattr(app, "natural_translation_label", lambda _text, translation, **style: u.label(translation))
    lesson = {"id": "grammar:synthetic:cold", "family": "grammar", "title": "新课",
              "instruction": {"summary": "新课的规则简述。", "example": "本を読みます。", "translation": "读书。"}}
    app.show_learning_instruction(lesson)
    advance = course_line.control(app, "开始练习")
    assert app.page == "learning_intro" and not advance.enabled
    assert "讲解与例句准备中…" in course_line.texts(app)
    assert "本を読みます。" not in course_line.texts(app)

    example_runtime.runtime(app).cache_key = ("ready",)
    app._fill_example_placeholders()

    assert advance.enabled
    assert {"本を読みます。", "读书。"} <= set(course_line.texts(app))


@pytest.mark.parametrize("domain", ["expression", "pronunciation"])
def test_android_expression_and_pronunciation_keep_their_existing_first_cards(app, monkeypatch, domain):
    monkeypatch.setattr(u, "current_platform", "android")
    examples = []

    def example_cards(item, **kwargs):
        examples.append((item["id"], kwargs["authored_only"]))
        return u.label("原有例句卡")

    monkeypatch.setattr(app, "example_cards", example_cards)
    lesson = {"id": "grammar:synthetic:" + domain, "family": "grammar", "domain": domain, "title": "现有课程",
              "instruction": {"summary": "现有首屏用途。", "steps": ["原有讲解步骤。"]}}
    app.show_learning_instruction(lesson)
    assert examples == [(lesson["id"], True)]
    assert {"• 原有讲解步骤。", "原有例句卡"} <= set(course_line.texts(app))
    assert "完整讲解" not in course_line.captions(app)


def test_a_lesson_that_is_not_enrolled_is_introduced_without_an_exposure(app, monkeypatch):
    """A lesson dict not enrolled (no introduction id, no units) goes straight to its introduction page:
    nothing is asked of or written to the learner store, and the dict itself is the taught lesson."""
    item = lesson("loose")
    app.store.set_setting(PREFS, {"enabled": list(KINDS)})
    log = watched(app, monkeypatch)
    app.show_learning_instruction(item)
    assert order(log) == ["intro_batch", ("screen", "learning_intro")]
    assert course_line.taught_item(app) is item


def test_the_exposure_stays_recorded_when_drawing_the_introduction_fails(app, monkeypatch):
    cid = enrol(app)
    item = opened(app, cid)

    def broken(*args, **kwargs):
        raise RuntimeError("合成绘制失败")
    monkeypatch.setattr(app, "example_cards", broken)
    with pytest.raises(RuntimeError):
        app.show_learning_instruction(item)
    assert untouched(app, cid)["checkpoint"]["instruction_exposed_at_utc"]


def test_drawing_the_introduction_again_marks_it_again_but_changes_nothing(app, monkeypatch):
    """Drawing the introduction again repeats mark_instruction_exposed and instruction_item and nothing else;
    the stored lesson is unchanged (the first exposure time is kept)."""
    cid = enrol(app)
    app.show_learning_instruction(opened(app, cid))
    stored = untouched(app, cid)
    log = watched(app, monkeypatch)
    app.show_learning_instruction(course_line.taught_item(app))
    assert [call[0] for call in writes(log)] == ["mark_instruction_exposed"]
    assert untouched(app, cid) == stored


def test_read_only_lesson_shows_got_it_and_completes_once(app, monkeypatch):
    """J6 R1: an enrolled read-only lesson shows the read-only note and 知道了 (no guide button); pressing
    知道了 completes it and hands back to continue_added_learning()."""
    from kanamemory import read_only_lessons
    cid = enrol(app)
    item = dict(opened(app, cid), read_only=True)
    completed = []

    class FakeReadOnly:
        def complete(self, value, *, fair_new=False):
            completed.append((value["id"], fair_new))
            return True

    monkeypatch.setattr(read_only_lessons, "for_app", lambda _app: FakeReadOnly())
    entries = course_line.record_entries(app, monkeypatch, real=False, names=("continue_added_learning",))
    app.show_learning_instruction(item)
    assert course_line.page(app) == ("learning_intro", "初次学习")
    assert "这一项只需了解，不出题。" in course_line.texts(app)
    assert "知道了" in course_line.captions(app)
    assert "开始练习" not in course_line.captions(app)
    assert "跟着练习" not in course_line.captions(app) and "跟着做一题" not in course_line.captions(app)
    course_line.press(app, "知道了")
    assert completed == [(cid, False)]
    assert own(entries) == [("continue_added_learning", (), {})]


# --- c. opening a new scope (probe first) -------------------------------------------------------------------

def test_open_new_scope_probe_sets_course_head_and_shows_question(app, monkeypatch):
    cid = enrol(app)
    item = untouched(app, cid)
    head = {"kind": "question", "question": {"id": "syn-probe-1", "target_id": cid}}
    log = watched(app, monkeypatch, "show_learning_question", "continue_added_learning", answers={
        "open_new_scope": lambda *args, **kwargs: {"route": "probe", "question_id": "syn-probe-1"},
        "probe_head": lambda qid: head if qid == "syn-probe-1" else None,
    })
    app.open_new_learning_scope(item)
    assert own(log) == [
        ("open_new_scope", (cid,), {"instruction_scope": None, "expected_introduction_id": item["introduction_id"],
                                    "enabled_kinds": ["vocab_reading", "vocab_orthography"], "fair_new": False}),
        ("probe_head", ("syn-probe-1",), {}),
        ("show_learning_question", (head,), {}),
    ]
    assert course_line.course_head(app) is head


def test_open_new_scope_probe_without_head_falls_back_to_continue_added_learning(app, monkeypatch):
    cid = enrol(app)
    item = untouched(app, cid)
    log = watched(app, monkeypatch, "show_learning_question", "continue_added_learning", answers={
        "open_new_scope": lambda *args, **kwargs: {"route": "probe", "question_id": "syn-gone"},
        "probe_head": lambda qid: None,
    })
    app.open_new_learning_scope(item)
    assert [call[0] for call in own(log)] == ["open_new_scope", "probe_head", "continue_added_learning"]


@pytest.mark.parametrize("route", ["teach", "existing"])
def test_open_new_scope_teach_and_existing_reloads_and_shows_instruction(app, monkeypatch, route):
    cid = enrol(app)
    item = dict(untouched(app, cid), instruction_scope="use")
    reloaded = dict(item, stage="intro", checkpoint={"initial_familiarity": {"route": "full"}})
    log = watched(app, monkeypatch, "show_learning_instruction", "continue_added_learning", answers={
        "open_new_scope": lambda *args, **kwargs: {"route": route},
        "instruction_item": lambda content_id, scope=None: reloaded,
    })
    app.open_new_learning_scope(item)
    assert own(log) == [
        ("open_new_scope", (cid,), {"instruction_scope": "use", "expected_introduction_id": item["introduction_id"],
                                    "enabled_kinds": ["vocab_reading", "vocab_orthography"], "fair_new": False}),
        ("instruction_item", (cid, "use"), {}),
        ("show_learning_instruction", (reloaded,), {}),
    ]


def test_open_new_scope_wait_skips_content_and_scope_and_continues(app, monkeypatch):
    cid = enrol(app)
    item = dict(untouched(app, cid), instruction_scope="reading")
    kept = {("word:synthetic-teach:other", None)}
    course_line.set_skipped_teaching(app, kept)
    log = watched(app, monkeypatch, "continue_added_learning", answers={
        "open_new_scope": lambda *args, **kwargs: {"route": "wait"},
    })
    app.open_new_learning_scope(item)
    assert [call[0] for call in own(log)] == ["open_new_scope", "continue_added_learning"]
    assert course_line.skipped_teaching(app) is kept and (cid, "reading") in kept


def test_open_new_scope_check_route_continues_added_learning(app, monkeypatch):
    cid = enrol(app)
    item = untouched(app, cid)
    log = watched(app, monkeypatch, "continue_added_learning", answers={
        "open_new_scope": lambda *args, **kwargs: {"route": "check"},
    })
    app.open_new_learning_scope(item)
    assert [call[0] for call in own(log)] == ["open_new_scope", "continue_added_learning"]


def test_open_new_scope_error_alerts_and_does_not_continue(app, monkeypatch):
    cid = enrol(app)
    item = untouched(app, cid)
    alerts = []
    monkeypatch.setattr(app, "alert", lambda message: alerts.append(message))

    def refuse(*args, **kwargs):
        raise ValueError("合成拒绝")
    log = watched(app, monkeypatch, "continue_added_learning", answers={"open_new_scope": refuse})
    app.open_new_learning_scope(item)
    assert alerts == ["暂时不能开始这一项，原有进度已保存：合成拒绝"]
    assert [call[0] for call in own(log)] == ["open_new_scope"]


# --- l. what a problem report captures --------------------------------------------------------------------------

def test_a_report_on_the_familiarity_page_captures_the_lesson_and_the_choices(app):
    cid = enrol(app)
    item = untouched(app, cid)
    state = {"content_id": cid, "introduction_id": item["introduction_id"], "instruction_scope": None,
             "ability": "use", "levels": {"use": "some"}, "busy": False}
    app.page = "learning_familiarity"
    course_line.set_taught_item(app, item)
    course_line.set_familiarity_state(app, state)
    content = feedback_context.capture_feedback_context(app)["content"]
    assert content["learning_item"] == course_line.taught_item(app)
    assert content["familiarity_selections"] == course_line.familiarity_state(app)


def test_a_report_on_the_introduction_captures_the_taught_lesson(app):
    cid = enrol(app)
    app.show_learning_instruction(opened(app, cid))
    content = feedback_context.capture_feedback_context(app)["content"]
    assert content["learning_item"] == course_line.taught_item(app)
    assert "familiarity_selections" not in content


def test_a_report_on_the_guide_page_captures_the_lesson_and_the_guide_question(app):
    """If a guide question is held on learning_guide, capture_feedback_context strips answer-bearing fields into
    maintainer_only and records guide_scope."""
    cid = enrol(app)
    item = guiding(app, cid)
    guide = app.learning_store.guided_question(item, "vocab_orthography", variant=1)
    app.page = "learning_guide"
    course_line.set_taught_item(app, item)
    course_line.set_guide_question(app, guide)
    report = feedback_context.capture_feedback_context(app)
    assert report["content"]["learning_item"] == course_line.taught_item(app)
    question = report["practice"]["question"]
    assert question["id"] == guide["id"] and "answer" not in question and "feedback" not in question
    hidden = report["practice"]["maintainer_only"]["hidden_solution_and_metadata"]
    assert hidden["answer"] == guide["answer"] and hidden["guide"] == guide["guide"]
    assert report["practice"]["guide_scope"]["content_id"] == cid

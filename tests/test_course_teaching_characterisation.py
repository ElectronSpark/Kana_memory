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
                            {"fair_new": False, "instruction_scope": None, "skip_guide": True})]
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
        ("advance_instruction", (cid, "bridge"), {"fair_new": False, "instruction_scope": None, "skip_guide": True})]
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

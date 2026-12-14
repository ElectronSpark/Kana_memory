"""作答结果 (a course question's submit, its result page, its detail page and its rating), pinned as they are.

What a submit refuses and in which order, what it records, what the result page shows (every control with
the arguments it is made with), what 问 AI, 详细, the speaker and the rating buttons do, what the detail page
shows and keeps, how a locked database is met on submit and on rating, and how the answer is played once.
The answering code is about to move; these tests reach its state and its seams only through
tests/support/course_support.py, so the move changes that accessor and not these tests. Expected values are
what the code does, including what looks odd (each such test says so).

Public: synthetic course items (support.learning_store_fixtures, ids "<family>:s5-synthetic:*") and the
synthetic pitch item of support.learning_pitch_controls_support.
"""
import sqlite3
from datetime import timedelta

import pytest

from kanamemory import result_readings
from kanamemory.course_planning import known_ids
from kanamemory.learning_store import LearningStore
from kanamemory.question_support import clean_prompt_preferences
from support import course_support as course_line
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View
from support.learning_fixtures import NOW, learning_app, use_real_detail_back  # noqa: F401
from support.learning_pitch_controls_support import prepare as prepare_pitch
from support.learning_store_fixtures import item, question

PREFS = "learning_preferences_v1"
PROMPT_PREFS = "prompt_display_v1"
RIGHT, WRONG = "正在读书", "已经结束"
PROMPT = "今、本を読んでいます。"
EXPLANATION = "合成结果说明"
MUTED = "#58716A"
PLAIN = {"prompt_furigana_visible": False, "prompt_accent_visible": False, "audio_used": False}
BUSY_SUBMIT = "数据库正忙，答案尚未提交，请稍后再点提交。"
BUSY_RATING = "数据库正忙，评级尚未保存。请稍后再点一次。"
RATINGS = (("再学一次", "again", 1), ("有些困难", "hard", 2), ("记住了", "good", 3), ("很轻松", "easy", 4))

# The controls every result page shows after the answer and the explanation: 问 AI and 详细 at the right.
HELP_ROW = [("row", "", {}), ("col", "", {"flex": 1}),
            ("button", "问 AI", {"compact": True, "width": 72, "font_size": 12}),
            ("button", "详细", {"compact": True, "width": 72, "font_size": 12})]
RATING_ROWS = [("row", "", {}), ("button", "再学一次", {"flex": 1, "multiline": True}),
               ("button", "有些困难", {"flex": 1, "multiline": True}),
               ("row", "", {}), ("button", "记住了", {"flex": 1, "multiline": True}),
               ("button", "很轻松", {"flex": 1, "multiline": True})]
SAVE = [("button", "保存并继续", {"primary": True})]
SPEAKER = ("button", "🔊", {"compact": True, "width": 52, "height": 52, "font_size": 16, "margin_left": 6,
                           "margin_bottom": 0})
ANSWER_ROW = [("row", "", {}), ("label", RIGHT, {"size": 20, "text_role": "ui", "bold": False, "flex": 1}), SPEAKER]
ENTERED_WRONG = [("row", "", {}), ("label", "我的回答：", {"size": 12, "color": MUTED, "width": 84.0}),
                 ("label", WRONG, {"size": 12, "color": MUTED, "flex": 1, "text_role": "ui"})]


# --- states -----------------------------------------------------------------------------------------------

def enrolled(app, cid, *, kind, family="grammar", **item_fields):
    """A synthetic course item taught two minutes ago, with ``kind`` the only enabled question kind."""
    app.store.set_setting(PREFS, {"enabled": [kind]})
    learning = app.learning_store
    abilities = item_fields.pop("abilities", ["understanding"])
    learning.enroll(item(cid, family=family, title="合成结果", abilities=abilities, **item_fields),
                    now=NOW - timedelta(minutes=2))
    learning.advance_instruction(cid, "intro_done", now=NOW - timedelta(minutes=2))
    learning.advance_instruction(cid, "guide_correct", now=NOW - timedelta(minutes=2))


def asked(app, suffix="one", *, kind="grammar_meaning", family="grammar", item_fields=None, **fields):
    """Enrol a synthetic item, queue its question and draw the question page as the line draws it.
    Default: a meaning question answered by choosing 正在读书 (right) or 已经结束 (not accepted)."""
    cid = f"{family}:s5-synthetic:{suffix}"
    enrolled(app, cid, kind=kind, family=family, **(item_fields or {}))
    snapshot = question(cid, "s5-result:" + suffix, kind=kind, family=family,
                        **{"feedback": EXPLANATION, "choices": [RIGHT, WRONG], **fields})
    app.learning_store.append_questions(snapshot)
    stored = app.learning_store.get_question(snapshot["id"])
    app.show_learning_question({"question": stored, "draft": {}})
    assert app.page == "learning_question"
    return stored


def heard(app, suffix="heard", **fields):
    """A heard-word meaning question (its audio must play before it can be answered)."""
    return asked(app, suffix, kind="vocab_audio_meaning", family="word", audio_text="ほんをよむ",
                 item_fields={"reading": "ほん"}, **fields)


def reading(app, suffix="reading", **fields):
    """A reading question answered in kana (手紙 -> てがみ), wrong answers judged wrong."""
    return asked(app, suffix, kind="vocab_reading", family="word", input_mode="text", prompt="手紙",
                 answer="てがみ", choices=[], strict=True, item_fields={"reading": "てがみ"}, **fields)


def answered(app, monkeypatch, caption=RIGHT, **fields):
    """A meaning question answered with ``caption``; the controls' arguments are recorded."""
    course_line.record_controls(monkeypatch)
    q = asked(app, **fields)
    course_line.press(app, caption)
    assert app.page == "learning_feedback"
    return q


def locked():
    return sqlite3.OperationalError("database is locked")


def failing_once(real, error):
    """A store method that raises ``error`` on its first call and then works."""
    state = {"failed": False}

    def call(*args, **kwargs):
        if not state["failed"]:
            state["failed"] = True
            raise error
        return real(*args, **kwargs)
    return call


def page_controls(app):
    """(kind, text, keyword arguments) of every recorded control of the page shown, in drawing order."""
    return course_line.page_made_with(app)


def writes(log):
    """The submits, ratings and draft saves of a store-call log."""
    return course_line.calls(log, "submit", "finalize", "save_draft")


# --- a. the refusals of a submit -------------------------------------------------------------------------

def test_a_field_refusal_comes_first_then_the_audio_then_the_empty_answer_and_nothing_is_written(
        learning_app, monkeypatch):
    """On a heard question typed in kana: an unfinished romaji answer is refused by the field itself
    (请补全罗马音…) before the audio check; an empty answer is refused by 请先成功播放题目。 until the audio
    has played, then by 请先作答。. No refusal writes anything or stops speech."""
    app = learning_app
    q = reading(app, audio_text="てがみ")
    log = course_line.record_store_calls(app, monkeypatch, "submit", "finalize", "save_draft")
    stops = course_line.record_speech_stops(app, monkeypatch)
    app.submit_learning_answer("tegam", question_id=q["id"])
    assert "请补全罗马音，或切换假名按键修改。" in course_line.texts(app)
    app.submit_learning_answer("", question_id=q["id"])
    assert "请先成功播放题目。" in course_line.texts(app)
    app.submit_learning_answer("てがみ", question_id=q["id"])
    assert "请先成功播放题目。" in course_line.texts(app)
    course_line.set_audio_heard(app, True)
    app.submit_learning_answer("", question_id=q["id"])
    assert "请先作答。" in course_line.texts(app)
    assert app.page == "learning_question" and writes(log) == [] and stops == []
    stored = app.learning_store.get_question(q["id"])
    assert stored["status"] == "pending" and not stored.get("result") and app.learning_store.history() == []


def test_a_an_empty_block_answer_is_refused_with_its_text(learning_app, monkeypatch):
    """提交 on a block question with no block chosen: 请先作答。 on the status line, nothing written."""
    app = learning_app
    q = asked(app, "blocks", kind="grammar_reorder", input_mode="reorder", choices=["本を", "読んでいます"],
              answer="本を読んでいます")
    log = course_line.record_store_calls(app, monkeypatch, "submit", "finalize", "save_draft")
    course_line.press(app, "提交")
    assert app.page == "learning_question" and "请先作答。" in course_line.texts(app)
    assert writes(log) == [] and app.learning_store.get_question(q["id"])["status"] == "pending"


def test_a_an_unfinished_pitch_answer_is_refused_with_the_grading_message_without_stopping_speech(
        learning_app, monkeypatch):
    """A pitch answer that is not empty but not complete: the grader's own message on the status line
    (after grading, before speech is stopped), nothing written."""
    app = learning_app
    _, q = prepare_pitch(app)
    course_line.press(app, "▔")
    log = course_line.record_store_calls(app, monkeypatch, "submit", "finalize")
    stops = course_line.record_speech_stops(app, monkeypatch)
    app.submit_learning_answer(course_line.answer_draft(app)["answer"])
    assert app.page == "learning_question"
    assert "请完成这道题再检查。" in course_line.texts(app)
    app.submit_learning_answer("not a pitch answer")
    assert app.page == "learning_question"
    assert "这份音高作答无法读取，请重新作答。" in course_line.texts(app)
    assert writes(log) == [] and stops == []


def test_a_a_submit_for_another_question_or_off_the_question_page_does_nothing(learning_app, monkeypatch):
    """A submit naming another question id, or made when the question page is no longer shown, writes
    nothing and draws nothing."""
    app = learning_app
    q = asked(app)
    log = course_line.watch(app, monkeypatch, names=())
    stores = course_line.record_store_calls(app, monkeypatch, "submit")
    app.submit_learning_answer(RIGHT, question_id="s5-result:other")
    app.page = "learning_prerequisite"
    app.submit_learning_answer(RIGHT, question_id=q["id"])
    assert log == [] and stores == []


# --- b. what a submit records ------------------------------------------------------------------------------

def _submit_calls(log):
    cleaned = []
    for name, args, kwargs in course_line.calls(log):
        if name == "submit":
            assert isinstance(kwargs.get("duration_ms"), int) and kwargs["duration_ms"] >= 0
            kwargs = {k: v for k, v in kwargs.items() if k != "duration_ms"}
        cleaned.append((name, args, kwargs))
    return cleaned


def test_b_a_right_choice_records_correct_with_the_plain_presentation(learning_app, monkeypatch):
    """submit(id, the raw choice, True, assisted=False, outcome="correct", presentation=all False), no
    early permit; the stored result says the same."""
    app = learning_app
    q = asked(app)
    log = course_line.record_store_calls(app, monkeypatch, "submit")
    course_line.press(app, RIGHT)
    assert _submit_calls(log) == [("submit", (q["id"], RIGHT, True),
                                   {"assisted": False, "outcome": "correct", "presentation": PLAIN})]
    result = app.learning_store.get_question(q["id"])["result"]
    assert (result["correct"], result["outcome"], result["presentation"]) == (True, "correct", PLAIN)


@pytest.mark.parametrize("strict, correct, outcome", [(True, False, "incorrect"), (False, None, "unresolved")])
def test_b_a_wrong_choice_records_its_status(learning_app, monkeypatch, strict, correct, outcome):
    """A choice that is not accepted: judged wrong (False, "incorrect") when the question is strict, else
    left unresolved (None, "unresolved")."""
    app = learning_app
    q = asked(app, strict=strict)
    log = course_line.record_store_calls(app, monkeypatch, "submit")
    course_line.press(app, WRONG)
    assert _submit_calls(log) == [("submit", (q["id"], WRONG, correct),
                                   {"assisted": False, "outcome": outcome, "presentation": PLAIN})]


def test_b_an_assisted_draft_is_recorded_assisted(learning_app, monkeypatch):
    """A draft marked assisted (a hint was opened) records assisted=True with the right answer."""
    app = learning_app
    q = asked(app)
    course_line.answer_draft(app)["assisted"] = True
    log = course_line.record_store_calls(app, monkeypatch, "submit")
    course_line.press(app, RIGHT)
    assert _submit_calls(log) == [("submit", (q["id"], RIGHT, True),
                                   {"assisted": True, "outcome": "correct", "presentation": PLAIN})]


def test_b_showing_the_answer_records_revealed_and_assisted(learning_app, monkeypatch):
    """显示答案: the draft is saved assisted, then submit(id, "", False, assisted=True, outcome="revealed")."""
    app = learning_app
    q = asked(app)
    log = course_line.record_store_calls(app, monkeypatch, "submit", "save_draft")
    course_line.press(app, "显示答案")
    assert _submit_calls(log) == [
        ("save_draft", (q["id"], {"presented": True, "assisted": True}), {}),
        ("submit", (q["id"], "", False), {"assisted": True, "outcome": "revealed", "presentation": PLAIN})]


def test_b_a_heard_question_shown_without_its_audio_records_a_device_failure(learning_app, monkeypatch):
    """显示答案 on a heard question whose audio never played: outcome "device_failure", correct None,
    audio_used False."""
    app = learning_app
    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard(app)
    log = course_line.record_store_calls(app, monkeypatch, "submit")
    course_line.press(app, "显示答案")
    assert _submit_calls(log) == [("submit", (q["id"], "", None),
                                   {"assisted": True, "outcome": "device_failure", "presentation": PLAIN})]


def test_b_a_heard_question_after_its_audio_records_audio_used(learning_app, monkeypatch):
    """After the audio played, the right choice records audio_used True and its own status."""
    app = learning_app
    q = heard(app)
    course_line.set_audio_heard(app, True)
    log = course_line.record_store_calls(app, monkeypatch, "submit")
    course_line.press(app, RIGHT)
    assert _submit_calls(log) == [("submit", (q["id"], RIGHT, True), {
        "assisted": False, "outcome": "correct",
        "presentation": {**PLAIN, "audio_used": True, "options_before_audio": False}})]


@pytest.mark.parametrize("furigana, accent", [(True, False), (False, True)])
def test_b_the_presentation_is_the_plan_of_the_prompt_the_page_drew(learning_app, monkeypatch, furigana, accent):
    """The plan is asked once on submit, with this question, the cleaned prompt preferences and the known
    ids the page drew the prompt with; its furigana and accent flags are recorded as they are."""
    app = learning_app
    app.store.set_setting(PROMPT_PREFS, {"furigana": True})
    q = asked(app)
    plans = course_line.record_prompt_plans(monkeypatch, plan={"furigana_visible": furigana,
                                                               "accent_visible": accent})
    log = course_line.record_store_calls(app, monkeypatch, "submit")
    course_line.press(app, RIGHT)
    assert len(plans) == 1
    shown, preferences, known = plans[0].args
    assert shown is course_line.course_question(app) and shown["id"] == q["id"]
    assert preferences == clean_prompt_preferences({"furigana": True})
    assert known == known_ids(app.store.queries)
    assert course_line.calls(log)[0][2]["presentation"] == {
        "prompt_furigana_visible": furigana, "prompt_accent_visible": accent, "audio_used": False}


def test_b_the_plain_plan_when_the_drawn_prompt_belongs_to_another_question(learning_app, monkeypatch):
    """When the question being submitted is not the very question whose prompt the page drew (here an
    equal copy), the plan is asked without known ids (the plain plan)."""
    app = learning_app
    asked(app)
    course_line.set_course_question(app, dict(course_line.course_question(app)))
    plans = course_line.record_prompt_plans(monkeypatch)
    course_line.press(app, RIGHT)
    assert not plans and app.page == "learning_question"  # the old button belongs to the previous drawing
    app.submit_learning_answer(RIGHT)
    assert [call.args[2] for call in plans] == [None]


def test_b_the_plain_plan_when_the_page_drew_no_prompt(learning_app, monkeypatch):
    """A heard question draws no prompt (only its speaker): the plan is asked without known ids."""
    app = learning_app
    heard(app)
    course_line.set_audio_heard(app, True)
    plans = course_line.record_prompt_plans(monkeypatch)
    course_line.press(app, RIGHT)
    assert [call.args[2] for call in plans] == [None]


def test_b_a_submit_reads_the_prompt_preferences_once(learning_app, monkeypatch):
    """Between the press and the result page, prompt preferences are read once for the submit's prompt plan
    and once by answer_furigana_block for the result answer's pitch display (both before screen())."""
    app = learning_app
    asked(app)
    reads = course_line.record_setting_reads(app, monkeypatch, PROMPT_PREFS)
    course_line.press(app, RIGHT)
    assert [call.page for call in reads] == ["learning_question", "learning_question"]


def test_b_a_question_handed_out_early_is_submitted_with_the_early_permit(learning_app, monkeypatch):
    """A question extra practice handed out early: submit(..., early=True); another question: no permit."""
    app = learning_app
    q = asked(app)
    course_line.permit_early_answers(monkeypatch, q["id"])
    log = course_line.record_store_calls(app, monkeypatch, "submit", answers={"submit": lambda *a, **k: None})
    app.show_learning_feedback = lambda result: None
    course_line.press(app, RIGHT)
    assert _submit_calls(log) == [("submit", (q["id"], RIGHT, True), {
        "assisted": False, "outcome": "correct", "presentation": PLAIN, "early": True})]


# --- c. the order around stopping speech, a locked database -------------------------------------------------

def test_c_speech_is_stopped_after_grading_and_before_the_plan_and_the_record(learning_app, monkeypatch):
    """Order of one submit: stop speech, ask the plan, record, draw the result page, play the answer."""
    app = learning_app
    q = asked(app)
    log = course_line.record_speech_stops(app, monkeypatch)
    course_line.record_prompt_plans(monkeypatch, log=log)
    course_line.record_store_calls(app, monkeypatch, "submit", log=log)
    course_line.record_screens(app, monkeypatch, log=log)
    course_line.record_answer_autoplay(monkeypatch, log=log)
    course_line.press(app, RIGHT)
    assert [call.name for call in log] == ["stop", "prompt_plan", "submit", "screen", "autoplay"]
    assert log[3].args == ("learning_feedback", "作答结果")
    assert log[4].args == (PROMPT, ("learning", q["id"]))


def test_c_a_locked_database_on_submit_writes_nothing_and_the_same_press_works_afterwards(
        learning_app, monkeypatch):
    """The record raises "database is locked": noted as ("learning_submit", "save"), the status line says
    数据库正忙…, the question stays pending on its page (speech was already stopped); pressing the same
    choice again records it and draws the result page."""
    app = learning_app
    q = asked(app)
    errors = course_line.record_errors(monkeypatch)
    error = locked()
    real = app.learning_store.submit
    log = course_line.record_store_calls(app, monkeypatch, "submit",
                                         answers={"submit": failing_once(real, error)})
    stops = course_line.record_speech_stops(app, monkeypatch)
    widget = course_line.control(app, RIGHT)
    widget.on_press(widget)
    assert app.page == "learning_question" and BUSY_SUBMIT in course_line.texts(app)
    assert errors == [("learning_submit", "save", error)] and len(stops) == 1
    assert app.learning_store.get_question(q["id"])["status"] == "pending"
    assert not app.learning_store.get_question(q["id"]).get("result")
    widget.on_press(widget)
    assert app.page == "learning_feedback" and len(course_line.calls(log, "submit")) == 2
    assert app.learning_store.get_question(q["id"])["result"]["correct"] is True


def test_c_another_error_on_submit_is_raised(learning_app, monkeypatch):
    """An error that is not a locked database leaves the submit as it is: it is raised, nothing is noted."""
    app = learning_app
    asked(app)
    errors = course_line.record_errors(monkeypatch)

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")
    course_line.record_store_calls(app, monkeypatch, "submit", answers={"submit": broken})
    with pytest.raises(sqlite3.OperationalError):
        course_line.press(app, RIGHT)
    assert errors == []


def test_c_a_locked_database_on_rating_alerts_and_the_same_press_works_afterwards(learning_app, monkeypatch):
    """The rating raises "database is locked": noted as ("learning_submit", "commit"), the alert
    数据库正忙，评级尚未保存。…, no queueing, no hand-back, the result page stays; the same press then rates."""
    app = learning_app
    q = answered(app, monkeypatch)
    errors = course_line.record_errors(monkeypatch)
    error = locked()
    real = app.learning_store.finalize
    from kanamemory import practice_round
    from kanamemory.course_operation_group import Review
    practice_round.enable(app.store)
    practice_round.begin(app.store)
    sample = practice_round.operation_sample(app.store, create=True)
    sample.show(Review("earlier", "other", "reorder", "grammar", 0), False)
    sample.complete("earlier")
    sample.show(Review(q["id"], q["target_id"], "choice", "grammar", 0), False)
    log = course_line.record_store_calls(app, monkeypatch, "finalize",
                                         answers={"finalize": failing_once(real, error)})
    entries = course_line.record_entries(app, monkeypatch, real=False,
                                         names=("_queue_learning_questions",) + course_line.HAND_BACKS[1:2])
    widget = course_line.control(app, "记住了")
    widget.on_press(widget)
    assert app.alert.call_args_list == [((BUSY_RATING,), {})]
    assert errors == [("learning_submit", "commit", error)] and entries == []
    assert app.page == "learning_feedback" and app.learning_store.history() == []
    assert sample.counts == {False: (1, 0, 0)} and not sample.responses
    widget.on_press(widget)
    assert sample.counts == {False: (2, 1, 1)}
    assert sample.responses == {(False, True): (1, 0, 0, 0)}
    assert course_line.calls(log) == [("finalize", (q["id"], 3), {"fair_new": False})] * 2
    assert [call.name for call in entries] == ["_queue_learning_questions", "continue_learning"]
    assert len(app.learning_store.history()) == 1


def test_c_another_error_on_rating_is_raised(learning_app, monkeypatch):
    """An error on rating that is not a locked database is raised; no alert."""
    app = learning_app
    answered(app, monkeypatch)

    def broken(*args, **kwargs):
        raise ValueError("broken")
    course_line.record_store_calls(app, monkeypatch, "finalize", answers={"finalize": broken})
    with pytest.raises(ValueError):
        course_line.press(app, "记住了")
    assert app.alert.call_args_list == []


# --- d. the ratings -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("caption, rating, value", RATINGS)
def test_d_each_rating_button_calls_the_rating_with_its_name(learning_app, monkeypatch, caption, rating, value):
    """Each of the four buttons of a right, unassisted answer asks for its rating with the question id."""
    app = learning_app
    course_line.record_controls(monkeypatch)
    presses = course_line.record_presses(app, "finish_learning_question")
    q = asked(app)
    course_line.press(app, RIGHT)
    course_line.press(app, caption)
    assert [(call.name, call.args, call.kwargs) for call in presses] == [
        ("finish_learning_question", (rating,), {"question_id": q["id"]})]


@pytest.mark.parametrize("caption, rating, value", RATINGS)
def test_d_each_rating_is_saved_as_its_number_then_queued_then_handed_back(
        learning_app, monkeypatch, caption, rating, value):
    """finalize(id, 1..4, fair_new=False) (no study path), then the item's next questions are queued (the
    item as the store has it now, no early ability), then continue_learning()."""
    app = learning_app
    q = answered(app, monkeypatch)
    log = course_line.record_store_calls(app, monkeypatch, "finalize")
    course_line.record_entries(app, monkeypatch, real=False, log=log,
                               names=("_queue_learning_questions", "continue_learning"))
    course_line.press(app, caption)
    assert [call.name for call in log] == ["finalize", "_queue_learning_questions", "continue_learning"]
    assert log[0].args == (q["id"], value) and log[0].kwargs == {"fair_new": False}
    assert log[1].args == (app.learning_store.get_item(q["target_id"]),) and log[1].kwargs == {}
    assert log[2].args == () and log[2].kwargs == {}
    assert app.learning_store.history()[-1]["rating"] == value


def test_d_with_the_study_path_the_rating_is_fair_new_and_hands_back_to_the_continue_action(
        learning_app, monkeypatch):
    """With the study path present: finalize(..., fair_new=True), then continue_study_path(
    _checkpoint_saved=True) and not continue_learning."""
    app = learning_app
    hand_backs = course_line.record_presses(app, "continue_study_path")
    q = answered(app, monkeypatch)
    log = course_line.record_store_calls(app, monkeypatch, "finalize")
    lines = course_line.record_entries(app, monkeypatch, real=False, names=("continue_learning",))
    course_line.press(app, "很轻松")
    assert course_line.calls(log) == [("finalize", (q["id"], 4), {"fair_new": True})]
    assert [(call.name, call.args, call.kwargs) for call in hand_backs] == [
        ("continue_study_path", (), {"_checkpoint_saved": True})]
    assert lines == []


def test_d_an_early_question_queues_its_next_question_as_early(learning_app, monkeypatch):
    """A question extra practice handed out early: the queueing after its rating names its ability."""
    app = learning_app
    q = answered(app, monkeypatch)
    course_line.permit_early_answers(monkeypatch, q["id"])
    log = course_line.record_entries(app, monkeypatch, real=False,
                                     names=("_queue_learning_questions", "continue_learning"))
    course_line.press(app, "记住了")
    assert log[0].kwargs == {"early_ability": "understanding"}


@pytest.mark.parametrize("first,second,save", [("去", "来", "保存并继续"), ("来", "去", "记住了")])
def test_d_meaning_recheck_never_changes_the_original_result_or_rates_twice(
        learning_app, monkeypatch, first, second, save):
    from unittest.mock import Mock
    app = learning_app
    app.platform.tts_ready = True
    app.speak_reviewed_parts = Mock()
    meta = dict(schema_version=1, reviewed=True, task_family="kana_form_meaning", context_id="come",
                scaffold="recognition", background_ids=[], target_spans=[dict(start=0, end=2, quote="くる")])
    q = answered(app, monkeypatch, first, kind="vocab_meaning", family="word", item_fields={"reading": "くる"},
                 prompt="くる", task="「くる」在本课中的意思是？", answer="来", strict=True, practice=meta,
                 choices=["来", "去", "跑", "回家"])
    learning = app.learning_store
    original = learning.get_question(q["id"])
    assert original["result"]["correct"] is (first == "来")
    log = course_line.record_store_calls(app, monkeypatch, "submit", "finalize")
    course_line.record_entries(app, monkeypatch, real=False, names=("_queue_learning_questions", "continue_learning"))
    app.speak_reviewed_parts.assert_not_called()
    listen = course_line.press(app, "听音回想")
    assert not {"くる", *q["choices"], save, "问 AI"}.intersection(course_line.texts(app))
    call = app.speak_reviewed_parts.call_args
    assert call.args == (("くる",), ()) and call.kwargs["current"]()
    replay = course_line.press(app, "重听")
    course_line.press(app, "看题面")
    assert not call.kwargs["current"]()
    assert "くる" in course_line.texts(app)
    replay.on_press(replay)
    course_line.press(app, "返回结果")
    listen.on_press(listen)
    assert app.speak_reviewed_parts.call_count == 2
    course_line.press(app, "再想词义")
    assert not set(q["choices"]).intersection(course_line.texts(app))
    course_line.press(app, "看选项")
    assert ("回家" in course_line.texts(app)) is (first == "来")
    course_line.press(app, second)
    if second == "去":
        course_line.press(app, "遮住词义再想一次")
        assert not {*q["choices"], save, "问 AI", "くる · 来"}.intersection(course_line.texts(app))
        course_line.press(app, "核对词义")
        assert "くる · 来" in course_line.texts(app)
    course_line.press(app, "返回结果")
    assert learning.get_question(q["id"]) == original and not learning.history() and not log
    course_line.press(app, save)
    assert [call.name for call in log] == ["finalize"] and len(learning.history()) == 1
    assert learning.get_question(q["id"])["result"]["correct"] is (first == "来")


def test_reviewed_katakana_distractor_can_be_heard_only_after_an_independent_miss(monkeypatch):
    from kanamemory import question_readings
    from kanamemory.question_support import selected_spelling_utterance, spelling_contrast_note

    meta = dict(schema_version=1, reviewed=True, task_family="contextual_orthography", context_id="desk",
                scaffold="recognition", background_ids=[], target_spans=[dict(start=0, end=3, quote="つくえ")])
    q = dict(kind="vocab_orthography", family="word", ability="use", input_mode="choice", strict=True,
             prompt="つくえの上です。", task="选出标记词的写法。", answer="机", practice=meta)
    entry = {"fields": {}, "ids": (), "options": {"机": ((0, 1, "つくえ", -1),)}}
    monkeypatch.setattr(question_readings, "question_entry", lambda _q: entry)

    def pair(choice, note=None):
        options = {"机": "机（つくえ）", "本": "本（ほん）", "木": "木（き）", choice: note or f"{choice} 表示其他事物。"}
        return dict(q, choices=list(options), option_notes=options), dict(
            correct=False, outcome="incorrect", answered_text=choice)

    task, result = pair("テーブル")
    assert selected_spelling_utterance(task, result, "つくえ") == "テーブル"
    assert spelling_contrast_note(task, result, "つくえ") == "标记处读「つくえ」。再和「テーブル」对照一下。"
    for change in (dict(assisted=True), dict(revealed=True), dict(presentation={"translation_opened": True})):
        assert not selected_spelling_utterance(task, dict(result, **change), "つくえ")
    for option in ("机上", "テーぶる", "テーー", "ュウ", "ッカ", "ツクエ", "テーブル。", "テーブル A"):
        assert not selected_spelling_utterance(*pair(option), "つくえ")
    assert not selected_spelling_utterance(*pair("テーブル", "未说明该项"), "つくえ")
    assert not selected_spelling_utterance(dict(task, prompt_visible=False), result, "つくえ")
    entry["options"].clear()
    assert not selected_spelling_utterance(task, result, "つくえ")


@pytest.mark.parametrize("second, pair_available", [("書く", True), ("聞く", True), ("聞く", False)])
def test_spelling_recall_hides_the_reviewed_options_and_saves_only_the_original_choice(
        learning_app, monkeypatch, second, pair_available):
    from unittest.mock import Mock
    from kanamemory import question_readings
    from kanamemory.question_support import marked_recall_audio, selected_spelling_utterance
    from kanamemory.course_line.gap_feedback import spelling_recheck

    app = learning_app
    app.platform.tts_ready = True
    app.speak_reviewed_parts = Mock()
    meta = dict(schema_version=1, reviewed=True, task_family="contextual_orthography", context_id="write",
                scaffold="recognition", background_ids=[], target_spans=[dict(start=2, end=4, quote="かく")])
    notes = {"書く": "書く（かく）", "聞く": "聞く（きく）", "読む": "読む（よむ）", "見る": "見る（みる）"}
    spans = {"書く": ((0, 1, "か", -1),), "聞く": ((0, 1, "き", -1),)}
    if not pair_available:
        spans.pop("聞く")
    monkeypatch.setattr(question_readings, "question_entry", lambda _q: {"fields": {}, "ids": (), "options": spans})
    q = answered(app, monkeypatch, "聞く", kind="vocab_orthography", family="word",
                 ability="use", item_fields={"reading": "かく", "abilities": ["use"]},
                 prompt="字をかく。", task="选出标记词的写法。", answer="書く", strict=True, practice=meta,
                 choices=list(notes), option_notes=notes)
    learning = app.learning_store
    original = learning.get_question(q["id"])
    log = course_line.record_store_calls(app, monkeypatch, "submit", "finalize")
    course_line.record_entries(app, monkeypatch, real=False, names=("_queue_learning_questions", "continue_learning"))
    save = course_line.control(app, "保存并继续")
    app.speak_reviewed_parts.assert_not_called()
    if pair_available:
        compare = course_line.press(app, "连听所选和标准")
        pair = app.speak_reviewed_parts.call_args
        assert pair.args == (("きく", "かく"), (420,)) and pair.kwargs["current"]()
        app.speak_reviewed_parts.reset_mock()
    else:
        assert "连听所选和标准" not in course_line.texts(app)
    course_line.press(app, "听音回想")
    if pair_available:
        assert not pair.kwargs["current"]()
        compare.on_press(compare)
        app.speak_reviewed_parts.assert_called_once()
    call = app.speak_reviewed_parts.call_args
    assert call.args == (("かく",), ()) and call.kwargs["current"]()
    assert "听这个词，想想原句里的写法（不计分）" in course_line.texts(app)
    assert "字を【かく】。" not in course_line.texts(app)
    replay = course_line.control(app, "重听")
    course_line.press(app, "看题面")
    assert not call.kwargs["current"]()
    replay.on_press(replay)
    app.speak_reviewed_parts.assert_called_once()
    course_line.press(app, "返回结果")
    course_line.press(app, "再想写法")
    save.on_press(save)
    assert "字を【かく】。" in course_line.texts(app)
    assert not any(option in text for option in notes for text in course_line.texts(app))
    course_line.press(app, "看选项")
    assert set(notes).intersection(course_line.texts(app)) == {"書く", "聞く"}
    assert not any("きく" in text for text in course_line.texts(app))
    previous = course_line.press(app, second)
    assert "かく · 書く" in course_line.texts(app)
    assert ("「聞く」读作「きく」。" in course_line.texts(app)) == (pair_available and second == "聞く")
    if second == "聞く":
        course_line.press(app, "遮住写法再想一次")
        previous.on_press(previous)
        assert not any(option in text for option in notes for text in course_line.texts(app))
        assert not any("きく" in text for text in course_line.texts(app))
        course_line.press(app, "核对写法")
        assert "かく · 書く" in course_line.texts(app)
    course_line.press(app, "返回结果")
    assert learning.get_question(q["id"]) == original and not learning.history() and not log
    course_line.press(app, "保存并继续")
    assert [call.name for call in log] == ["finalize"] and len(learning.history()) == 1
    assert learning.get_question(q["id"])["result"]["correct"] is False

    wrong = dict(correct=False, outcome="incorrect", answered_text="聞く")
    assert not spelling_recheck(q, dict(wrong, presentation={"translation_opened": True}))
    spans["聞く"] = ((0, 1, "か", -1),)
    assert not selected_spelling_utterance(q, wrong, "かく")
    assert spelling_recheck(q, wrong).contrast_note == "两项都读「かく」，要看句意来选。"
    spans["聞く"] = ((0, 1, "き", -1),)
    assert selected_spelling_utterance(q, wrong, "かく") == "きく"
    assert not selected_spelling_utterance(q, dict(wrong, presentation={"translation_opened": True}), "かく")
    assert not selected_spelling_utterance(q, wrong, "かいた")
    for change in (dict(correct=True), dict(assisted=True), dict(revealed=True), dict(answered_text="その他")):
        assert not selected_spelling_utterance(q, dict(wrong, **change), "かく")
    spans["書く"] = ((0, 1, "しょ", -1),)
    assert not selected_spelling_utterance(q, wrong, "かく")
    assert not spelling_recheck(q, wrong).contrast_note
    other = dict(q, prompt="字をかく。読む。")
    assert spelling_recheck(other, wrong).sentence == "字を【かく】。読む。"
    assert not spelling_recheck(other, dict(wrong, answered_text="読む"))
    assert marked_recall_audio(q, "かく") == "かく"
    assert not marked_recall_audio(q, "かいた")
    for change in (dict(prompt_visible=False), dict(practice=None), dict(kind="vocab_usage"),
                   dict(practice=dict(meta, target_spans=[dict(start=0, end=2, quote="かく")])),
                   dict(practice=dict(meta, reviewed=False)), dict(prompt="書く"), dict(requires_audio=True)):
        assert not marked_recall_audio(dict(q, **change), "かく")
    for change in (dict(practice=dict(meta, reviewed=False)), dict(practice=dict(meta, target_spans=[])),
                   dict(practice=dict(meta, scaffold="cued")), dict(prompt="字を書く。"), dict(prompt_visible=False),
                   dict(prompt="字をかく。書く"), dict(strict=False), dict(guided=True), dict(option_notes={}),
                   dict(option_notes=dict(notes, 聞く="没有说明")), dict(task="另选一种写法"), dict(requires_audio=True)):
        assert spelling_recheck(dict(q, **change), wrong) is None
    for change in (dict(correct=True), dict(assisted=True), dict(revealed=True), dict(initial_diagnostic=True),
                   dict(answered_text="書く"), dict(answered_text="其他"), dict(outcome="unresolved")):
        assert spelling_recheck(q, dict(wrong, **change)) is None


def test_pair_recheck_preserves_both_sentences_before_revealing_the_two_confused_options(learning_app, monkeypatch):
    from kanamemory.course_line.gap_feedback import nuance_recheck
    app = learning_app
    prompt = "「来てね。」と「来てよ。」"
    start = prompt.index("よ")
    span = dict(start=start, end=start + 1, quote="よ")
    meta = dict(schema_version=1, reviewed=True, task_family="nuance_contrast", context_id="comparison",
                scaffold="recognition", background_ids=[], target_spans=[span])
    a, b, c = "后句更像在催促", "后句表示拒绝", "前句是过去时"
    q = answered(app, monkeypatch, b, prompt=prompt, task="这两句在语气或用法上有什么区别？",
                 choices=[a, b, c], answer=a, strict=True, practice=meta)
    wrong = dict(correct=False, outcome="incorrect", answered_text=b)
    assert nuance_recheck(dict(q, task="这句话中，本课的表达起什么作用？"), wrong)
    for change in (dict(assisted=True), dict(presentation=dict(translation_opened=True)), dict(answered_text=a),
                   dict(revealed=True), dict(answered_text="不在选项里"), dict(outcome="unresolved")):
        assert not nuance_recheck(q, dict(wrong, **change))
    for change in (dict(prompt=prompt + "请比较。"), dict(choices=[a, b, b]), dict(prompt_visible=False),
                   dict(guided=True), dict(task="请判断第二句的时态。"), dict(practice=dict(meta, reviewed=False))):
        assert not nuance_recheck(dict(q, **change), wrong)
    log = course_line.record_store_calls(app, monkeypatch, "submit", "finalize")
    course_line.record_entries(app, monkeypatch, real=False, names=("_queue_learning_questions", "continue_learning"))
    save = course_line.control(app, "保存并继续")
    course_line.press(app, "再想差异")
    save.on_press(save)
    texts = course_line.texts(app)
    assert "「来てね。」\n「来てよ。」" in texts and "先想两句的区别（不计分）" in texts
    assert not any(option in line for line in texts for option in q["choices"])
    course_line.press(app, "看选项")
    assert {a, b, c}.intersection(course_line.texts(app)) == {a, b}
    course_line.press(app, b)
    course_line.press(app, "遮住差异再想一次")
    assert "不看选项，回想两句的区别（不计分）" in course_line.texts(app)
    course_line.press(app, "核对差异")
    assert "两句对照 · " + a in course_line.texts(app)
    course_line.press(app, "返回结果")
    assert not log
    course_line.press(app, "保存并继续")
    assert [call.name for call in log] == ["finalize"]
    assert app.learning_store.get_question(q["id"])["result"]["correct"] is False


@pytest.mark.parametrize("same", [True, False])
def test_usage_recheck_separates_reason_from_verdict_and_never_grades_the_second_try(learning_app, monkeypatch, same):
    from kanamemory.course_line.gap_feedback import judgment_recheck
    app = learning_app
    meta = dict(schema_version=1, reviewed=True, task_family="usage_judgment", context_id="friend",
                scaffold="recognition", background_ids=[], target_spans=[dict(start=3, end=8, quote="ありがとう")])
    answer = "得体，朋友之间可以这样致谢"
    entered = "得体，用了尊敬语" if same else "不妥，朋友之间不能这么说"
    q = answered(app, monkeypatch, entered, prompt="友達にありがとうと言った。", task="这个场景下这样表达恰当吗？",
                 strict=True, choices=[entered, answer, "不妥，主语错误"], answer=answer, practice=meta)
    learning = app.learning_store
    original = learning.get_question(q["id"])
    log = course_line.record_store_calls(app, monkeypatch, "submit", "finalize")
    course_line.record_entries(app, monkeypatch, real=False, names=("_queue_learning_questions", "continue_learning"))
    save = course_line.control(app, "保存并继续")
    focus = "理由" if same else "用法"
    assert ("判断相同，理由不同。对照原句再选一次理由。" if same else
            "判断不同。先看说话的场景，再核对理由。") in course_line.texts(app)
    course_line.press(app, "再想" + focus)
    save.on_press(save)
    texts = course_line.texts(app)
    assert q["prompt"] in texts and not any(option in line for line in texts for option in q["choices"])
    assert ("先想「得体」的理由（不计分）" if same else "先想判断和理由（不计分）") in texts
    course_line.press(app, "看选项")
    a, b = (answer.split("，")[1], entered.split("，")[1]) if same else (answer, entered)
    assert {a, b}.issubset(course_line.texts(app)) and "不妥，主语错误" not in course_line.texts(app)
    course_line.press(app, b)
    course_line.press(app, f"遮住{focus}再想一次")
    assert not any(a in line for line in course_line.texts(app))
    if same:
        assert "不看选项，回想「得体」的理由（不计分）" in course_line.texts(app)
    course_line.press(app, "核对" + focus)
    assert any(answer in line for line in course_line.texts(app))
    course_line.press(app, "返回结果")
    assert learning.get_question(q["id"]) == original and not log
    course_line.press(app, "保存并继续")
    assert [call.name for call in log] == ["finalize"] and len(learning.history()) == 1
    assert learning.get_question(q["id"])["result"]["correct"] is False
    wrong = dict(correct=False, outcome="incorrect", answered_text=entered)
    assert judgment_recheck(dict(q, task="这种说法对不对？"), wrong).focus == focus
    for change in (dict(assisted=True), dict(correct=True), dict(answered_text=answer), dict(revealed=True),
                   dict(initial_diagnostic=True), dict(presentation=dict(translation_opened=True))):
        assert not judgment_recheck(q, dict(wrong, **change))
    for change in (dict(strict=False), dict(prompt=q["prompt"] + a), dict(guided=True), dict(requires_audio=True)):
        assert not judgment_recheck(dict(q, **change), wrong)


@pytest.mark.parametrize("second", ["说明理由", "表示起点"])
def test_grammar_function_contrast_keeps_the_marked_occurrence_and_original_grade(learning_app, monkeypatch, second):
    from kanamemory.course_line.gap_feedback import grammar_recheck

    app = learning_app
    meta = dict(schema_version=1, reviewed=True, task_family="grammar_in_context", context_id="cause",
                scaffold="recognition", background_ids=[], target_spans=[dict(start=3, end=5, quote="から")])
    q = answered(app, monkeypatch, "表示起点", prompt="雨ですから、休みます。", task="句中「から」对应本课的什么作用？",
                 strict=True, choices=["说明理由", "表示起点", "限定时间"], answer="说明理由", practice=meta)
    learning = app.learning_store
    original = learning.get_question(q["id"])
    log = course_line.record_store_calls(app, monkeypatch, "submit", "finalize")
    course_line.record_entries(app, monkeypatch, real=False, names=("_queue_learning_questions", "continue_learning"))
    save = course_line.control(app, "保存并继续")
    course_line.press(app, "再想作用")
    save.on_press(save)
    assert "雨です【から】、休みます。" in course_line.texts(app)
    assert "先想标记处的作用（不计分）" in course_line.texts(app)
    assert not any(choice in text for choice in q["choices"] for text in course_line.texts(app))
    assert not {"再想词义", "听音回想", "保存并继续"}.intersection(course_line.texts(app))
    course_line.press(app, "看选项")
    assert set(q["choices"]).intersection(course_line.texts(app)) == {"表示起点", "说明理由"}
    course_line.press(app, second)
    if second == "表示起点":
        course_line.press(app, "遮住作用再想一次")
        assert "から · 说明理由" not in course_line.texts(app)
        course_line.press(app, "核对作用")
    assert "から · 说明理由" in course_line.texts(app)
    course_line.press(app, "返回结果")
    assert learning.get_question(q["id"]) == original and not learning.history() and not log
    course_line.press(app, "保存并继续")
    assert [call.name for call in log] == ["finalize"] and len(learning.history()) == 1
    assert learning.get_question(q["id"])["result"]["correct"] is False

    wrong = dict(correct=False, outcome="incorrect", answered_text="表示起点")
    for task in ("句中「から」在这句话里表达什么？", "这句话里的本课表达是什么意思？"):
        contrast = grammar_recheck(dict(q, task=task), wrong)
        assert contrast.focus == "含义" and contrast.title == "选标记处的含义"
    for change in (dict(task="这句话的意思是？"), dict(task="句中「まで」对应本课的什么作用？"),
                   dict(practice=dict(meta, reviewed=False)), dict(practice=dict(meta, target_spans=[])),
                   dict(practice=dict(meta, task_family="reading_recognition")), dict(prompt_visible=False),
                   dict(choices=["说明理由", "表示起点", "说明理由"]), dict(requires_audio=True), dict(guided=True),
                   dict(strict=False), dict(prompt="雨ですまで、休みます。"), dict(prompt=q["prompt"] + "说明理由")):
        assert not grammar_recheck(dict(q, **change), wrong)
    for change in (dict(correct=True), dict(assisted=True), dict(revealed=True), dict(initial_diagnostic=True),
                   dict(answered_text="说明理由"), dict(answered_text="其他"), dict(outcome="unresolved"),
                   dict(presentation=dict(translation_opened=True))):
        assert not grammar_recheck(q, dict(wrong, **change))


def test_d_a_second_press_after_the_line_went_on_does_nothing(learning_app, monkeypatch):
    """After a rating the line moves on; pressing the same rating button again rates nothing more."""
    app = learning_app
    answered(app, monkeypatch)
    log = course_line.record_store_calls(app, monkeypatch, "finalize")
    widget = course_line.press(app, "记住了")
    assert app.page != "learning_feedback"
    widget.on_press(widget)
    assert len(course_line.calls(log, "finalize")) == 1 and len(app.learning_store.history()) == 1


def test_d_a_rating_of_an_earlier_result_page_does_nothing(learning_app, monkeypatch):
    """A rating button of the result page of an earlier question, pressed on the next question's result
    page, rates nothing; a rating for another id, or off the result page, does nothing either."""
    app = learning_app
    answered(app, monkeypatch)
    old = course_line.control(app, "记住了")
    second = asked(app, "two")
    course_line.press(app, RIGHT)
    log = course_line.record_store_calls(app, monkeypatch, "finalize")
    old.on_press(old)
    app.finish_learning_question("good", question_id="s5-result:other")
    app.page = "learning_question"
    app.finish_learning_question("good", question_id=second["id"])
    assert log == []


# --- e. the result page -----------------------------------------------------------------------------------------

def test_e_a_right_answer_shows_the_answer_the_explanation_and_four_ratings(learning_app, monkeypatch):
    """Page learning_feedback 作答结果: the green ✓ verdict, the answer (size 20) with its speaker, the
    explanation, 问 AI / 详细, then two rows of ratings."""
    app = learning_app
    answered(app, monkeypatch)
    assert course_line.page(app) == ("learning_feedback", "作答结果")
    assert page_controls(app) == [
        ("row", "", {"align_items": "center", "background_color": "#E1F3E6", "padding": 4, "margin_bottom": 4}),
        ("label", "✓", {"size": 30, "color": "#176B3A", "bold": True, "text_align": "center", "margin_bottom": 0,
                        "flex": 1}),
        *ANSWER_ROW, ("label", EXPLANATION, {}), *HELP_ROW, *RATING_ROWS]


def test_e_a_wrong_answer_shows_the_entered_answer_and_only_save_and_continue(learning_app, monkeypatch):
    """A strict question answered wrong: the red × verdict, the answer, 我的回答：<entered> (MUTED, 12), the
    explanation, 问 AI / 详细, 保存并继续 (primary)."""
    app = learning_app
    answered(app, monkeypatch, WRONG, strict=True)
    assert page_controls(app) == [
        ("row", "", {"align_items": "center", "background_color": "#FCE6E4", "padding": 4, "margin_bottom": 4}),
        ("label", "×", {"size": 30, "color": "#B3261E", "bold": True, "text_align": "center", "margin_bottom": 0,
                        "flex": 1}),
        *ANSWER_ROW, *ENTERED_WRONG, ("label", EXPLANATION, {}), *HELP_ROW, *SAVE]


def test_e_an_unresolved_answer_shows_its_message_and_save_and_continue(learning_app, monkeypatch):
    """An answer neither accepted nor judged wrong: 未评分, the entered answer, the explanation, 问 AI / 详细,
    the reason it is not counted (MUTED, 13), 保存并继续."""
    app = learning_app
    answered(app, monkeypatch, WRONG)
    assert page_controls(app) == [
        ("row", "", {"align_items": "center", "background_color": "#E8EDF0", "padding": 4, "margin_bottom": 4}),
        ("label", "…", {"size": 30, "color": "#52616B", "bold": True, "text_align": "center", "margin_bottom": 0,
                        "width": 52.0}),
        ("label", "未评分", {"size": 13, "color": "#52616B", "flex": 1, "margin_bottom": 0}),
        *ANSWER_ROW, *ENTERED_WRONG, ("label", EXPLANATION, {}), *HELP_ROW,
        ("label", "你的表达可能有其它合理写法。本题暂不计入复习，请与示例核对。", {"size": 13, "color": MUTED}),
        *SAVE]


def test_e_an_assisted_right_answer_offers_only_save_and_continue(learning_app, monkeypatch):
    """A right answer after a hint: no rating buttons, 保存并继续 (it rates "again")."""
    app = learning_app
    course_line.record_controls(monkeypatch)
    presses = course_line.record_presses(app, "finish_learning_question")
    q = asked(app)
    course_line.answer_draft(app)["assisted"] = True
    course_line.press(app, RIGHT)
    controls = page_controls(app)
    assert controls[-len(HELP_ROW) - 1:] == HELP_ROW + SAVE
    assert not {"再学一次", "有些困难", "记住了", "很轻松"} & set(course_line.texts(app))
    course_line.press(app, "保存并继续")
    assert [(call.args, call.kwargs) for call in presses] == [(("again",), {"question_id": q["id"]})]


def test_e_a_revealed_answer_shows_that_the_answer_was_revealed_and_save_and_continue(learning_app, monkeypatch):
    """显示答案: the verdict 已显示答案, the answer with its speaker, the explanation, 问 AI / 详细, 保存并继续
    (no entered answer: none was given)."""
    app = learning_app
    answered(app, monkeypatch, "显示答案")
    assert page_controls(app) == [
        ("row", "", {"align_items": "center", "background_color": "#FFF1CF", "padding": 4, "margin_bottom": 4}),
        ("label", "↪", {"size": 30, "color": "#865800", "bold": True, "text_align": "center", "margin_bottom": 0,
                        "width": 52.0}),
        ("label", "已显示答案", {"size": 13, "color": "#865800", "flex": 1, "margin_bottom": 0}),
        *ANSWER_ROW, ("label", EXPLANATION, {}), *HELP_ROW, *SAVE]


def test_e_a_device_failure_shows_that_it_is_not_counted(learning_app, monkeypatch):
    """A heard question shown without its audio: 未评分, the answer, the explanation, 问 AI / 详细,
    这题暂不计入复习。 (MUTED, 13), 保存并继续."""
    app = learning_app
    course_line.disable_prompt_autoplay(monkeypatch)
    course_line.record_controls(monkeypatch)
    heard(app)
    course_line.press(app, "显示答案")
    assert page_controls(app) == [
        ("row", "", {"align_items": "center", "background_color": "#E8EDF0", "padding": 4, "margin_bottom": 4}),
        ("label", "…", {"size": 30, "color": "#52616B", "bold": True, "text_align": "center", "margin_bottom": 0,
                        "width": 52.0}),
        ("label", "未评分", {"size": 13, "color": "#52616B", "flex": 1, "margin_bottom": 0}),
        *ANSWER_ROW, ("label", EXPLANATION, {}), *HELP_ROW,
        ("label", "这题暂不计入复习。", {"size": 13, "color": MUTED}), *SAVE]


def test_e_a_result_needing_teaching_says_so_below_the_answer(learning_app, monkeypatch):
    """A right result that needs teaching first: 先补学这项内容，再安排独立练习。 (MUTED, 14) after the answer,
    the ratings stay."""
    app = learning_app
    q = answered(app, monkeypatch)
    saved = app.learning_store.get_question(q["id"])["result"]
    app.show_learning_feedback({**saved, "diagnostic_needs_teaching": True})
    assert page_controls(app)[2:] == [
        *ANSWER_ROW, ("label", "先补学这项内容，再安排独立练习。", {"size": 14, "color": MUTED}),
        ("label", EXPLANATION, {}), *HELP_ROW, *RATING_ROWS]


def test_e_an_old_result_outside_formal_review_is_viewed_as_unresolved(learning_app, monkeypatch):
    """When the settlement (looked up at call time) says the result is not formal review, the page views
    it as unresolved (未评分, its reason, 保存并继续) and remembers that view; the stored first answer stays."""
    app = learning_app
    course_line.record_controls(monkeypatch)
    q = asked(app)
    log = course_line.replace_settlement(
        monkeypatch, lambda real, *args, **kwargs: {**real(*args, **kwargs), "settlement_channel": "preview",
                                                     "reason": None})
    course_line.press(app, RIGHT)
    stored = app.learning_store.get_question(q["id"])["result"]
    assert len(log) == 1
    target, shown, submitted = log[0].args
    assert target == app.learning_store.get_item(q["target_id"]) and shown is course_line.course_question(app)
    assert submitted == stored["assessment"] and log[0].kwargs == {"store": app.store}
    texts = course_line.texts(app)
    assert texts[:2] == ["…", "未评分"] and texts[-2:] == ["这题暂不计入复习。", "保存并继续"]
    identity, viewed = course_line.result_view(app)
    assert identity == q["id"] and viewed["correct"] is None and viewed["outcome"] == "unresolved"
    assert viewed["assessment"]["settlement_channel"] == "preview"
    assert stored["correct"] is True and stored["outcome"] == "correct"


def test_e_the_result_view_is_a_copy_of_the_result_drawn(learning_app, monkeypatch):
    """The remembered view is (question id, a copy of the result the page drew)."""
    app = learning_app
    q = answered(app, monkeypatch)
    identity, viewed = course_line.result_view(app)
    stored = app.learning_store.get_question(q["id"])["result"]
    assert identity == q["id"] and viewed == stored
    viewed["correct"] = "changed"
    app.show_learning_feedback(stored)
    assert course_line.result_view(app)[1]["correct"] is True


def test_e_the_result_view_does_not_follow_later_changes_of_the_result(learning_app, monkeypatch):
    """The view is copied when the page is drawn: changing the result handed in afterwards leaves it."""
    app = learning_app
    q = answered(app, monkeypatch)
    result = dict(app.learning_store.get_question(q["id"])["result"])
    app.show_learning_feedback(result)
    result["correct"] = "changed"
    assert course_line.result_view(app)[1]["correct"] is True


def test_e_an_answer_without_japanese_to_read_has_no_speaker_and_does_not_stretch(learning_app, monkeypatch):
    """A meaning question whose prompt has a gap gives nothing to read aloud: the answer label alone (size 20, no flex), no
    speaker, nothing played."""
    app = learning_app
    plays = course_line.record_answer_autoplay(monkeypatch)
    answered(app, monkeypatch, prompt="本を（　）います。")
    controls = page_controls(app)
    assert ("label", RIGHT, {"size": 20, "text_role": "ui", "bold": False, "flex": 0}) in controls
    assert SPEAKER not in controls and app.platform.play.await_count == 0
    assert [call.args[0] for call in plays] == [""]


def test_e_a_wrong_reading_shows_the_spelling_comparison_instead_of_the_entered_answer(
        learning_app, monkeypatch):
    """A reading answered wrong: 读音不符, the answer shown kana by kana against the entered one (the wrong
    kana in red), the speaker beside it, the near-miss hint line (no 我的回答 row), then the explanation,
    问 AI / 详细, 保存并继续."""
    app = learning_app
    course_line.record_controls(monkeypatch)
    q = reading(app)
    app.submit_learning_answer("てかみ", question_id=q["id"])
    width = 28.666666666666664

    def kana(shown, entered, color):
        return [("col", "", {"width": width}),
                ("label", shown, {"size": 20.0, "color": color, "width": width, "text_align": "center",
                                  "wrap": False, "margin_bottom": 0, "text_role": "study"}),
                ("label", entered, {"size": 13.333333333333334, "color": MUTED, "width": width,
                                    "text_align": "center", "wrap": False, "margin_bottom": 0,
                                    "text_role": "study"})]
    assert page_controls(app) == [
        ("row", "", {"align_items": "center", "background_color": "#FCE6E4", "padding": 4, "margin_bottom": 4}),
        ("label", "×", {"size": 30, "color": "#B3261E", "bold": True, "text_align": "center", "margin_bottom": 0,
                        "width": 52.0}),
        ("label", "读音不符", {"size": 13, "color": "#B3261E", "flex": 1, "margin_bottom": 0}),
        ("row", "", {}), ("col", "", {"margin_bottom": 8}), ("row", "", {"margin_bottom": 4, "align_items": "start"}),
        *kana("て", "て", "#1E3430"), *kana("が", "か", "#B3261E"), *kana("み", "み", "#1E3430"),
        SPEAKER,
        ("col", "", {"margin_bottom": 8}),
        ("label", "浊音·半浊音：「か」应为「が」", {"size": 13, "color": MUTED, "margin_bottom": 0}),
        ("label", EXPLANATION, {}), *HELP_ROW, *SAVE]


def test_e_a_supported_voice_can_compare_the_entered_kana_and_the_standard_reading(learning_app):
    from unittest.mock import Mock
    app = learning_app
    app.speak_reviewed_parts = Mock()
    app.platform.tts_ready = True
    q = reading(app)
    app.submit_learning_answer("てかみ", question_id=q["id"])
    course_line.press(app, "听我的读音")
    compare = course_line.control(app, "连听输入和标准")
    app.speak_reviewed_parts.assert_not_called()
    compare.on_press(compare)
    call = app.speak_reviewed_parts.call_args
    assert call.args == (("てかみ", "てがみ"), (420,))
    current = call.kwargs["current"]
    assert current()
    app.platform.tts_ready = False
    assert not current()
    compare.on_press(compare)
    app.platform.tts_ready = True
    course_line.press(app, "🔊")
    app.page = "home"
    assert not current()
    compare.on_press(compare)
    app.speak_reviewed_parts.assert_called_once()
    assert [call.args for call in app.speak_text.call_args_list] == [("てかみ",), ("てがみ",)]
    assert app.learning_store.get_question(q["id"])["status"] == "pending"
    assert app.learning_store.history() == []


def test_e_a_revealed_pitch_answer_shows_the_answer_diagram_without_a_speaker(learning_app, monkeypatch):
    """A pitch question shown: the verdict, then the answer's pitch diagram in place of a label (no speaker:
    a pitch answer is not read aloud), no asked text, then the explanation and 保存并继续."""
    app = learning_app
    course_line.record_controls(monkeypatch)
    plays = course_line.record_answer_autoplay(monkeypatch)
    # Independent of the content installed: the course's word table holds this one word.
    words = {("一つ", "ひとつ"): frozenset({"word:synthetic-result:one"})}
    monkeypatch.setattr(result_readings, "course_words", lambda: words)
    prepare_pitch(app)
    course_line.press(app, "显示答案")
    children = app.body.children
    assert [course_line.made_with(child)[0][:2] for child in children] == [
        ("row", ""), ("col", ""), ("label", "一（ひと）つの詞と助詞。"), ("row", ""), ("button", "保存并继续")]
    assert getattr(children[1], "_pitch_diagram", False)
    assert "🔊" not in course_line.texts(app)
    assert [call.args[0] for call in plays] == [""] and app.platform.play.await_count == 0


@pytest.mark.parametrize("ready", [True, False])
def test_dialogue_replay_uses_the_current_result_without_rating_or_restarting(learning_app, monkeypatch, ready):
    app = learning_app
    app.platform.tts_ready = ready
    plays = course_line.record_answer_autoplay(monkeypatch)
    q = answered(app, monkeypatch, prompt="A：学生ですか。\nB：はい、そうです。")
    assert len(plays) == 1
    app.speak_text.assert_not_called()
    if not ready:
        assert "听第 1 段" not in course_line.texts(app)
        return
    second = course_line.press(app, "听第 2 段")
    course_line.press(app, "听第 1 段")
    assert [call.args for call in app.speak_text.call_args_list] == [("はい、そうです。",), ("学生ですか？",)]
    assert app.learning_store.get_question(q["id"])["status"] == "pending" and app.learning_store.history() == []
    app.platform.tts_ready = False
    second.on_press(second)
    app.platform.tts_ready = True
    app.page = "learning_question"
    second.on_press(second)
    assert app.speak_text.call_count == 2 and len(plays) == 1


def test_reviewed_chunks_are_opt_in_and_bound_to_the_current_result(learning_app, monkeypatch):
    from unittest.mock import Mock
    from kanamemory import reviewed_audio

    app = learning_app
    app.platform.tts_ready = True
    app.speak_reviewed_parts = Mock()
    plays = course_line.record_answer_autoplay(monkeypatch)
    row = {"target": "切手を買って。", "reading": "きってをかって",
           "parts": ["きってを", "かって"], "pause_ms": [160]}
    monkeypatch.setattr(reviewed_audio, "find_row", lambda q, audio: row)
    q = answered(app, monkeypatch, prompt=row["target"])
    assert "分拍听读" in course_line.texts(app) and "听第 1 组" not in course_line.texts(app)
    course_line.press(app, "分拍听读")
    assert "き・っ・て・を" in course_line.texts(app)
    first = course_line.press(app, "听第 1 组")
    app.speak_text.assert_called_once_with("きってを")
    all_parts = course_line.press(app, "分组连听")
    assert app.speak_reviewed_parts.call_args.args == (("きってを", "かって"), (160,))
    check = app.speak_reviewed_parts.call_args.kwargs["current"]
    assert check()
    course_line.press(app, "收起分拍")
    assert "听第 1 组" not in course_line.texts(app)
    app.page = "learning_question"
    assert not check()
    first.on_press(first)
    all_parts.on_press(all_parts)
    assert app.speak_reviewed_parts.call_count == app.speak_text.call_count == len(plays) == 1
    assert app.learning_store.get_question(q["id"])["status"] == "pending"


def test_meaning_dialogue_keeps_standard_word_audio_and_both_turns_optional(learning_app, monkeypatch):
    from support.learning_practice_policy_support import raw

    app = learning_app
    app.platform.tts_ready = True
    plays = course_line.record_answer_autoplay(monkeypatch)
    prompt = "A：ありがとうございます！\nB：どういたしまして。"
    practice = raw("expression", family="word_in_context")["practice"]
    start = prompt.index("どう")
    practice["target_spans"] = [{"start": start, "end": start + 8, "quote": "どういたしまして"}]
    answered(app, monkeypatch, kind="vocab_meaning", family="word", prompt=prompt, practice=practice,
             item_fields={"reading": "どういたしまして"})
    assert [call.args[0] for call in plays] == ["どういたしまして"]
    course_line.press(app, "听第 1 段")
    course_line.press(app, "听第 2 段")
    course_line.press(app, "🔊")
    assert [call.args[0] for call in app.speak_text.call_args_list] == [
        "ありがとうございます！", "どういたしまして。", "どういたしまして"]
    assert len(plays) == 1 and app.learning_store.history() == []


def test_e_the_speaker_reads_the_answer_only_on_its_own_result_page(learning_app, monkeypatch):
    """🔊 on the result page speaks the answer's Japanese; the same control pressed after the page was left
    says nothing."""
    app = learning_app
    answered(app, monkeypatch)
    speaker = course_line.press(app, "🔊")
    assert app.speak_text.call_args_list == [((PROMPT,), {})]
    app.page = "learning_question"
    speaker.on_press(speaker)
    assert len(app.speak_text.call_args_list) == 1


def test_e_ask_ai_and_detail_call_their_targets(learning_app, monkeypatch):
    """问 AI -> open_tutor_question(source="learning", question_id=<id>, after_answer=True);
    详细 -> learning_feedback_detail()."""
    app = learning_app
    presses = course_line.record_presses(app, "open_tutor_question", "learning_feedback_detail")
    q = answered(app, monkeypatch)
    course_line.press(app, "问 AI")
    course_line.press(app, "详细")
    assert [(call.name, call.args, call.kwargs) for call in presses] == [
        ("open_tutor_question", (), {"source": "learning", "question_id": q["id"], "after_answer": True}),
        ("learning_feedback_detail", (), {})]


# --- f. the detail page --------------------------------------------------------------------------------------

def test_f_the_detail_page_shows_the_item_and_its_teaching_in_order(learning_app, monkeypatch):
    """Page learning_feedback_detail 详细: the item's title (size 22, the interface role for grammar), its
    error details, the teaching block, the example, the natural translation, 返回结果 (primary)."""
    app = learning_app
    details = course_line.replace_error_details(monkeypatch, lambda q, result: [View(text="〈错误详情〉")])
    answered(app, monkeypatch)
    course_line.press(app, "详细")
    assert course_line.page(app) == ("learning_feedback_detail", "详细")
    assert len(details) == 1
    assert page_controls(app) == [
        ("label", "合成结果", {"size": 22, "text_role": "ui"}),
        ("col", "", {}), ("label", "合成结果", {"wrap": False, "size": 18, "margin_bottom": 12}),
        ("col", "", {"padding": 12, "margin_bottom": 10, "background_color": "#E8F0EC"}),
        ("label", "用法", {"size": 12, "bold": True, "color": MUTED, "margin_bottom": 5}),
        ("label", "• て形＋います", {"wrap": False, "size": 16, "margin_bottom": 5}),
        ("col", "", {}),
        ("label", "", {"size": 20, "text_role": "study", "wrap": False}),
        ("label", "", {"wrap": False, "text_role": "ui"}),
        ("button", "返回结果", {"primary": True})]
    assert course_line.texts(app)[:2] == ["合成结果", "〈错误详情〉"]


def test_sentence_history_is_opt_in_and_bound_to_the_current_listening_detail(learning_app, monkeypatch):
    from kanamemory.course_line import sentence_history

    app = use_real_detail_back(learning_app)
    q = answered(app, monkeypatch, kind="grammar_audio_meaning", audio_text="本を読んでいます。",
                 prompt="本を読んでいます。")
    original = sentence_history.compare
    requests = []

    def lookup(queries, candidates, *, exclude_id, personal_quotes):
        requests.append(exclude_id)
        if len(requests) == 1:
            raise sqlite3.OperationalError("database is locked")
        return original(queries, candidates, exclude_id=exclude_id, personal_quotes=personal_quotes)

    monkeypatch.setattr(sentence_history, "compare", lookup)
    course_line.press(app, "详细")
    first = course_line.control(app, "查同句记录")
    assert not requests
    course_line.press(app, "返回结果")
    first.on_press(first)
    assert not requests
    course_line.press(app, "详细")
    course_line.press(app, "查同句记录")
    assert "暂时无法核对，请稍后再试。" in course_line.texts(app)
    course_line.press(app, "查同句记录")
    assert "保留的课程记录中未找到相同原句。" in course_line.texts(app)
    assert "查同句记录" not in course_line.texts(app)
    assert requests == [q["id"], q["id"]]
    course_line.press(app, "返回结果")
    from kanamemory.materials.clips import SETTING
    app.store.set_setting(SETTING, {"version": 1, "items": [
        dict(text="本を読んでいます！", gloss="", reading="", due="2026-12-01", anchor="1" * 64, offset=0)]})
    course_line.press(app, "详细")
    course_line.press(app, "查同句记录")
    assert "相同原句 · 个人摘录" in course_line.texts(app)
    course_line.press(app, "返回结果")
    assert app.learning_store.history() == [] and app.page == "learning_feedback"


def test_f_error_details_are_built_from_the_result_just_viewed(learning_app, monkeypatch):
    """The error details are asked with the question and the remembered view of its result page."""
    app = learning_app
    details = course_line.replace_error_details(monkeypatch, lambda q, result: [])
    q = answered(app, monkeypatch)
    course_line.press(app, "详细")
    shown, result = details[0].args
    assert shown is course_line.course_question(app) and result == course_line.result_view(app)[1]
    assert shown["id"] == q["id"]


def test_only_the_current_result_can_open_details_or_rate_even_when_the_question_is_unchanged(learning_app, monkeypatch):
    app = use_real_detail_back(learning_app)
    q = answered(app, monkeypatch, WRONG)
    old = course_line.control(app, "详细")
    save = course_line.control(app, "保存并继续")
    app.show_learning_feedback(course_line.result_view(app)[1])
    old.on_press(old)
    save.on_press(save)
    assert app.page == "learning_feedback" and not app.learning_store.history()
    assert app.learning_store.get_question(q["id"])["status"] == "pending"
    fresh = course_line.control(app, "详细")
    app._leave_confirmation_active = True
    fresh.on_press(fresh)
    assert app.page == "learning_feedback"
    app._leave_confirmation_active = False
    fresh.on_press(fresh)
    assert app.page == "learning_feedback_detail"
    old_back = course_line.press(app, "返回结果")
    fresh.on_press(fresh)
    assert app.page == "learning_feedback_detail"
    old_back.on_press(old_back)
    assert app.page == "learning_feedback_detail"
    course_line.press(app, "返回结果")
    assert app.page == "learning_feedback" and not app.learning_store.history()


def test_f_no_error_details_for_a_result_viewed_for_another_question(learning_app, monkeypatch):
    """When the remembered view belongs to another question id, the detail page builds no error details."""
    app = learning_app
    details = course_line.replace_error_details(monkeypatch, lambda q, result: [View(text="〈错误详情〉")])
    answered(app, monkeypatch)
    course_line.set_course_question(app, {**course_line.course_question(app), "id": "s5-result:other"})
    course_line.press(app, "详细")
    assert details == [] and "〈错误详情〉" not in course_line.texts(app)


def test_f_back_from_the_detail_page_restores_the_result_and_asks_for_no_other_question(
        learning_app, monkeypatch):
    """返回结果 goes back to the very result page (same controls, same texts) without asking the line for
    another question, without a store write and without playing the answer again."""
    app = use_real_detail_back(learning_app)
    q = answered(app, monkeypatch)
    before, body = course_line.texts(app), app.content_slot.children[0]
    view = course_line.result_view(app)
    log = course_line.watch(app, monkeypatch, names=course_line.HAND_BACKS[1:] + ("show_learning_question",))
    stores = course_line.record_store_calls(app, monkeypatch, "submit", "finalize", "save_draft", "current")
    plays = course_line.record_answer_autoplay(monkeypatch)
    course_line.press(app, "详细")
    assert app.page == "learning_feedback_detail"
    course_line.press(app, "返回结果")
    # The page name is restored; the fake screen of this fixture does not restore the title.
    assert app.page == "learning_feedback"
    assert app.content_slot.children[0] is body and course_line.texts(app) == before
    assert [call.name for call in log] == ["screen"] and stores == [] and plays == []
    assert course_line.result_view(app) == view and course_line.course_question(app)["id"] == q["id"]
    assert app.platform.play.await_count == 1


@pytest.mark.parametrize("title,standard,given", [
    ("続ける", "つづける", "つずける"), ("短い", "みじかい", "みぢかい"), ("続く", "つづく", "つずく")])
def test_same_sound_miss_offers_writing_only_and_preserves_the_original_result(learning_app, title, standard, given):
    from kanamemory.course_line.reading_recheck import spelling_segment
    from unittest.mock import Mock
    app, learning = learning_app, learning_app.learning_store
    app.platform.tts_ready = True
    app.speak_reviewed_parts = Mock()
    cid = "word:synthetic:spelling"
    start = NOW - timedelta(minutes=3)
    learning.enroll(item(cid, family="word", abilities=["use"], title=title, reading=standard,
                         instruction={"rule": "读音", "example": title}), now=start)
    learning.advance_instruction(cid, "intro_done", now=start)
    learning.advance_instruction(cid, "guide_correct", now=start)
    meta = dict(schema_version=1, reviewed=True, task_family="kana_reading_recall", context_id="written",
                scaffold="retrieval", background_ids=[], target_spans=[dict(start=0, end=len(title), quote=title)])
    q = question(cid, "check-written", family="word", ability="use", kind="vocab_recall", strict=True,
                 input_mode="text", choices=[], prompt=title, answer=standard, accepted_answers=[standard],
                 practice=meta, task="用平假名写出本课读音。")
    learning.append_questions(q, now=start)
    app.show_learning_question({"question": learning.get_question(q["id"]), "draft": {}})
    app.submit_learning_answer(given, question_id=q["id"])
    saved = learning.get_question(q["id"])
    result = saved["result"]
    assert result["error_category"] == "spelling" and result["reading_correct"]
    for change in (dict(assisted=True), dict(revealed=True), dict(initial_diagnostic=True),
                   dict(presentation={"translation_opened": True}), dict(answered_text="みず")):
        assert not spelling_segment(q, dict(result, **change), standard)
    assert not spelling_segment(q, result, "べつ")
    assert not spelling_segment(dict(q, guided=True), result, standard)
    assert not spelling_segment(dict(q, answer="いなずま", accepted_answers=["いなずま"]),
                                dict(result, answered_text="いなづま"), "いなずま")
    assert "练本课读音" not in course_line.texts(app) and "连听输入和本课读音" not in course_line.texts(app)
    course_line.press(app, "练假名写法")
    assert standard[:1] + "（　）" + standard[2:] in course_line.texts(app)
    assert standard not in course_line.texts(app) and given not in course_line.texts(app)
    course_line.press(app, given[1])
    assert standard in course_line.texts(app) and "本课读作" not in course_line.texts(app)
    course_line.press(app, "返回结果")
    course_line.press(app, "练假名写法")
    course_line.press(app, standard[1])
    assert "选对了" in course_line.texts(app)
    course_line.press(app, "返回结果")
    assert learning.get_question(q["id"]) == saved and not learning.history()
    app.speak_reviewed_parts.assert_not_called()


def test_saved_reading_recall_uses_the_real_word_voice_without_changing_ability(learning_app):
    from unittest.mock import Mock
    app = learning_app
    app.platform.tts_ready = True
    app.speak_reviewed_parts = Mock()
    learning = app.learning_store
    cid = "word:s5-synthetic:recall-compare"
    start = NOW - timedelta(minutes=3)
    learning.enroll(item(cid, family="word", abilities=["use"], title="妹", reading="いもうと",
                         meaning="妹妹", instruction={"rule": "读音", "example": "妹"}), now=start)
    learning.advance_instruction(cid, "intro_done", now=start)
    learning.advance_instruction(cid, "guide_correct", now=start)
    meta = dict(schema_version=1, reviewed=True, task_family="kana_reading_recall", context_id="sister",
                scaffold="retrieval", background_ids=[], target_spans=[dict(start=0, end=2, quote="妹妹")])
    q = question(cid, "recall-compare", family="word", ability="use", kind="vocab_recall", strict=True,
                 input_mode="text", choices=[], prompt="妹妹", answer="いもうと", accepted_answers=["いもうと"],
                 practice=meta, task="用平假名写出本课读音。")
    learning.append_questions(q, now=start)
    app.show_learning_question({"question": learning.get_question(q["id"]), "draft": {}})
    assert "听我的读音" not in course_line.texts(app)
    app.submit_learning_answer("いもと", question_id=q["id"])
    saved = learning.get_question(q["id"])
    assert saved["result"]["outcome"] == "incorrect"
    assert "连听输入和标准" not in course_line.texts(app)
    compare = course_line.press(app, "连听输入和本课读音")
    assert app.speak_reviewed_parts.call_args.args == (("いもと", "いもうと"), (420,))
    current = app.speak_reviewed_parts.call_args.kwargs["current"]
    assert current()
    standard = course_line.control(app, "🔊")
    listen = course_line.control(app, "听我的读音")
    save = course_line.control(app, "保存并继续")
    serial = getattr(app, "_audio_serial", 0)
    app.speak_text.reset_mock()
    course_line.press(app, "练本课读音")
    assert not current() and app._audio_serial > serial
    assert "い（　）と" in course_line.texts(app)
    assert not {"保存并继续", "いもと", "いもうと"}.intersection(course_line.texts(app))
    for old in (standard, listen, compare, save):
        old.on_press(old)
    app.speak_text.assert_not_called()
    app.speak_reviewed_parts.assert_called_once()
    course_line.press(app, "もう")
    assert "选对了" in course_line.texts(app) and "いもうと" in course_line.texts(app)
    course_line.press(app, "返回结果")
    assert not current()
    course_line.press(app, "练本课读音")
    course_line.press(app, "も")
    assert "本课读作" in course_line.texts(app) and "いもうと" in course_line.texts(app)
    course_line.press(app, "返回结果")
    course_line.press(app, "连听输入和本课读音")
    assert app.speak_reviewed_parts.call_count == 2 and app.speak_reviewed_parts.call_args.kwargs["current"]()
    assert saved["ability"] == "use" and learning.get_question(q["id"]) == saved and not learning.history()


def test_wrong_reading_option_is_playable_only_on_the_current_saved_result(learning_app, monkeypatch):
    from unittest.mock import Mock
    app = use_real_detail_back(learning_app)
    app.speak_reviewed_parts = Mock()
    app.platform.tts_ready = True
    course_line.record_controls(monkeypatch)
    learning = app.learning_store
    cid = "word:s5-synthetic:choice-compare"
    start = NOW - timedelta(minutes=3)
    learning.enroll(item(cid, family="word", abilities=["reading"], title="手紙", reading="てがみ",
                         meaning="信", instruction={"rule": "读音", "example": "手紙"}), now=start)
    learning.advance_instruction(cid, "intro_done", now=start)
    learning.advance_instruction(cid, "guide_correct", now=start)
    q = question(cid, "choice-compare", family="word", ability="reading", kind="vocab_reading_choice", strict=True,
                 input_mode="choice", choices=["てかみ", "てがみ", "てがき"], prompt="手紙", answer="てがみ")
    learning.append_questions(q, now=start)
    app.show_learning_question({"question": learning.get_question(q["id"]), "draft": {}})
    app.submit_learning_answer("てかみ", question_id=q["id"])
    before = learning.get_question(q["id"])
    assert before["result"]["outcome"] == "incorrect" and before["result"]["correct"] is False
    assert "听我的读音" not in course_line.texts(app)
    app.speak_reviewed_parts.assert_not_called()
    single = course_line.press(app, "听所选读音")
    assert app.speak_text.call_args.args == ("てかみ",)
    compare = course_line.press(app, "连听所选和标准")
    call = app.speak_reviewed_parts.call_args
    assert call.args == (("てかみ", "てがみ"), (420,)) and call.kwargs["current"]()
    app.page = "home"
    assert not call.kwargs["current"]()
    single.on_press(single)
    compare.on_press(compare)
    app.speak_reviewed_parts.assert_called_once()
    app.speak_text.assert_called_once_with("てかみ")
    assert learning.get_question(q["id"]) == before and not learning.history()


@pytest.mark.parametrize("writing", [False, True])
def test_confirming_a_correct_choice_offers_confidence_not_mistake_labels(learning_app, monkeypatch, writing):
    from types import MethodType
    from kanamemory.learning_ui import LearningUIMixin

    app = use_real_detail_back(learning_app)
    app.show_learning_reading_recheck = MethodType(LearningUIMixin.show_learning_reading_recheck, app)
    course_line.record_controls(monkeypatch)
    learning = app.learning_store
    cid = "word:s5-synthetic:guessed"
    app.learning_preferences = lambda: {"enabled": ["vocab_reading_choice"] + (["vocab_reading"] if writing else [])}
    start = NOW - timedelta(minutes=3)
    learning.enroll(item(cid, family="word", abilities=["reading"], title="手紙", reading="てがみ",
                         meaning="信", instruction={"rule": "读音", "example": "手紙"}), now=start)
    learning.advance_instruction(cid, "intro_done", now=start)
    learning.advance_instruction(cid, "guide_correct", now=start)
    q = question(cid, "guessed-reading", family="word", ability="reading", kind="vocab_reading_choice",
                 input_mode="choice", choices=["てかみ", "てがみ"], prompt="手紙", answer="てがみ")
    learning.append_questions(q, now=start)
    app.show_learning_question({"question": learning.get_question(q["id"]), "draft": {}})
    app.submit_learning_answer("てがみ", question_id=q["id"])
    course_line.press(app, "再试读音")
    assert ("核对读音" in course_line.texts(app)) is writing
    assert ("选出这个词的读音。" in course_line.texts(app)) is not writing
    assert "猜对了" not in course_line.texts(app)
    course_line.press(app, "补充原题自评（可选）")
    assert "完全忘了" not in course_line.texts(app)
    course_line.press(app, "猜对了")
    assert "原题自评 · 猜对了（修改）" in course_line.texts(app)
    course_line.press(app, "返回答题结果")
    assert "再试读音" in course_line.texts(app) and "查看读音短练" not in course_line.texts(app)
    assert learning.get_question(q["id"])["result"]["correct"] and not learning.history()


@pytest.mark.parametrize("writing,report", [(True, None), (False, None), (True, "只是打错了"),
                                             (False, "完全忘了"), (True, "记混了")])
def test_f_reading_short_check_returns_to_the_same_native_result(learning_app, monkeypatch, writing, report):
    from types import MethodType
    from kanamemory.learning_ui import LearningUIMixin
    from support.fake_ui import descendants

    app = use_real_detail_back(learning_app)
    app.show_learning_reading_recheck = MethodType(LearningUIMixin.show_learning_reading_recheck, app)
    app.platform.tts_ready = report == "记混了"
    course_line.record_controls(monkeypatch)
    learning = app.learning_store
    cid = "word:s5-synthetic:reading-check"
    start = NOW - timedelta(minutes=3)
    learning.enroll(item(cid, family="word", abilities=["reading"], title="手紙", reading="てがみ",
                         meaning="信", instruction={"rule": "读音", "example": "手紙"}), now=start)
    learning.advance_instruction(cid, "intro_done", now=start)
    learning.advance_instruction(cid, "guide_correct", now=start)
    q = question(cid, "short-reading", family="word", ability="reading", kind="vocab_reading",
                 input_mode="text", prompt="手紙", answer="てがみ", strict=True)
    learning.append_questions(q, now=start)
    q = learning.get_question(q["id"])
    app.show_learning_question({"question": q, "draft": {}})
    app.submit_learning_answer("てかみ", question_id=q["id"])
    result = course_line.result_view(app)
    result_body = app.content_slot.children[0]
    assert app.page == "learning_feedback"
    course_line.press(app, "短练读音")
    assert app.page == "learning_feedback_detail"
    assert "手紙" in course_line.texts(app) and "本题读音" not in course_line.texts(app)
    assert "てがみ" not in course_line.texts(app) and "核对读音" in course_line.texts(app)
    old_submit = course_line.control(app, "核对读音")
    old_field = next(node for node in descendants(app.body) if getattr(node, "kana_question", None))
    course_line.type_into(old_field, "tegami")
    if report:
        course_line.press(app, "补充原题自评（可选）")
        old_report = course_line.press(app, "完全忘了")
        assert old_field.value and "核对读音" in course_line.texts(app)
        course_line.press(app, "原题自评 · 完全忘了（修改）")
        course_line.press(app, "跳过自评")
        old_report.on_press(old_report)
        assert "补充原题自评（可选）" in course_line.texts(app)
    course_line.press(app, "返回答题结果")
    assert app.content_slot.children[0] is result_body and course_line.result_view(app) == result
    assert learning.get_question(q["id"])["status"] == "pending" and learning.history() == []

    course_line.press(app, "短练读音")
    old_submit.on_press(old_submit)
    assert "本题读音" not in course_line.texts(app)
    field = next(node for node in descendants(app.body) if getattr(node, "kana_question", None))
    if report:
        course_line.press(app, "补充原题自评（可选）")
        course_line.press(app, "记混了")
        course_line.press(app, "原题自评 · 记混了（修改）")
        course_line.press(app, report)
    if report == "完全忘了":
        assert "核对读音" not in course_line.texts(app)
        assert "先辨认读音，下次再试着写。" in course_line.texts(app)
        course_line.press(app, "てがみ")
        assert "原题自评 · 完全忘了" in course_line.texts(app)
        course_line.press(app, "返回答题结果")
        assert course_line.result_view(app) == result and learning.history() == []
        course_line.press(app, "查看读音短练")
        assert "原题自评 · 完全忘了" in course_line.texts(app)
        assert "补充原题自评（可选）" not in course_line.texts(app)
        return
    course_line.type_into(field, "teg")
    course_line.press(app, "核对读音")
    assert "本题读音" not in course_line.texts(app)
    course_line.type_into(field, "teqxx")
    course_line.press(app, "核对读音")
    assert "请补全假名读音再核对。" in course_line.texts(app)
    assert "本题读音" not in course_line.texts(app)
    assert "听标准读音" not in course_line.texts(app)
    assert "连听输入和标准" not in course_line.texts(app)
    if report == "记混了":
        from unittest.mock import Mock
        app.speak_reviewed_parts = Mock()
        course_line.type_into(field, "tekami")
        course_line.press(app, "核对读音")
        app.speak_text.assert_not_called()
        previous = course_line.control(app, "听标准读音")
        compare = course_line.control(app, "连听输入和标准")
        compare.on_press(compare)
        call = app.speak_reviewed_parts.call_args
        assert call.args == (("てかみ", "てがみ"), (420,))
        assert call.kwargs["current"]()
        course_line.press(app, "听输入读音")
        course_line.press(app, "听标准读音")
        assert [call.args for call in app.speak_text.call_args_list] == [("てかみ",), ("てがみ",)]
        app.platform.stop = Mock()
        hide = course_line.press(app, "只练这一拍")
        hide.on_press(hide)
        app.platform.stop.assert_called_once_with()
        assert not call.kwargs["current"]()
        compare.on_press(compare)
        app.speak_reviewed_parts.assert_called_once()
        previous.on_press(previous)
        assert "听标准读音" not in course_line.texts(app)
        course_line.press(app, "が")
        previous.on_press(previous)
        assert app.speak_text.call_count == 2
        recent = course_line.control(app, "听输入读音")
        course_line.press(app, "听标准读音")
        app.platform.tts_ready = False
        recent.on_press(recent)
        app.platform.tts_ready = True
        course_line.press(app, "返回答题结果")
        recent.on_press(recent)
        assert app.speak_text.call_count == 3
        assert course_line.result_view(app) == result and learning.history() == []
        return
    if writing:
        course_line.type_into(field, "tegami")
        course_line.press(app, "核对读音")
        assert "这次写对了。" in course_line.texts(app)
    else:
        abandoned = course_line.control(app, "核对读音")
        course_line.press(app, "改练辨认")
        abandoned.on_press(abandoned)
        assert "本题读音" not in course_line.texts(app) and "核对读音" not in course_line.texts(app)
        course_line.press(app, "てがみ")
        assert "这次辨认正确。" in course_line.texts(app)
    assert "听标准读音" not in course_line.texts(app)
    assert "本题读音" in course_line.texts(app)
    course_line.press(app, "返回答题结果")
    assert app.content_slot.children[0] is result_body and course_line.result_view(app) == result
    assert learning.get_question(q["id"])["status"] == "pending" and learning.history() == []
    course_line.press(app, "查看读音短练")
    assert "本题读音" in course_line.texts(app)
    assert "核对读音" not in course_line.texts(app) and "改练辨认" not in course_line.texts(app)
    if report:
        assert f"原题自评 · {report}" in course_line.texts(app)


@pytest.mark.parametrize("typo", [False, True])
def test_kana_recall_can_revisit_just_the_original_mora_after_recognition(learning_app, monkeypatch, typo):
    from types import MethodType
    from kanamemory import learning_evidence
    from kanamemory.learning_ui import LearningUIMixin

    app = use_real_detail_back(learning_app)
    app.show_learning_reading_recheck = MethodType(LearningUIMixin.show_learning_reading_recheck, app)
    course_line.record_controls(monkeypatch)
    monkeypatch.setattr(learning_evidence, "reviewed_question", lambda _: True)
    learning = app.learning_store
    cid = "word:synthetic:letter"
    start = NOW - timedelta(minutes=3)
    learning.enroll(item(cid, family="word", abilities=["reading", "use"], title="手紙", reading="てがみ",
                         meaning="信", instruction={"rule": "读音", "example": "手紙"}), now=start)
    learning.advance_instruction(cid, "intro_done", now=start)
    learning.advance_instruction(cid, "guide_correct", now=start)
    meta = dict(schema_version=1, task_family="kana_reading_recall", context_id="letter", reviewed=True,
                scaffold="retrieval", target_spans=[dict(start=0, end=1, quote="信")], background_ids=[])
    q = question(cid, "letter-recall", family="word", ability="use", kind="vocab_recall", input_mode="text",
                 task="写出该词的平假名读音（只写平假名）。", prompt="信", answer="てがみ", strict=True,
                 choices=[], accepted_answers=["てがみ"], practice=meta)
    learning.append_questions(q, now=start)
    app.show_learning_question({"question": learning.get_question(q["id"]), "draft": {}})
    app.submit_learning_answer("てかみ", question_id=q["id"])
    saved = learning.get_question(q["id"])
    assert "练本课读音" in course_line.texts(app)
    if typo:
        from kanamemory.answer_input import COURSE_NON_TYPING
        app.store.set_setting(COURSE_NON_TYPING, True)
        old_check = course_line.control(app, "练本课读音")
    course_line.press(app, "短练读音")
    assert "再练原题的这一拍" not in course_line.texts(app)
    if typo:
        assert "核对读音" not in course_line.texts(app)
        course_line.press(app, "补充原题自评（可选）")
        course_line.press(app, "只是打错了")
        assert "选出原本想写的读音。" in course_line.texts(app)
        course_line.press(app, "てがみ")
        assert "再练原题的这一拍" not in course_line.texts(app)
        course_line.press(app, "返回答题结果")
        old_check.on_press(old_check)
        assert "练本课读音" not in course_line.texts(app) and "短练读音" not in course_line.texts(app)
        course_line.press(app, "查看读音短练")
        assert "原题自评 · 只是打错了" in course_line.texts(app)
        assert learning.get_question(q["id"]) == saved and not learning.history()
        return
    course_line.press(app, "改练辨认")
    course_line.press(app, "てがみ")
    course_line.press(app, "再练原题的这一拍")
    assert "て（　）み" in course_line.texts(app) and "てがみ" not in course_line.texts(app)
    old = course_line.control(app, "か")
    course_line.press(app, "が")
    old.on_press(old)
    assert "这一拍选对了。" in course_line.texts(app)
    course_line.press(app, "返回答题结果")
    course_line.press(app, "查看读音短练")
    assert "再练原题的这一拍" in course_line.texts(app)
    assert learning.get_question(q["id"]) == saved and not learning.history()


def test_f_material_not_verified_shows_its_page_instead_of_the_details(learning_app, monkeypatch):
    """When the item's teaching is not checked: page learning_feedback_detail 材料待核验 with
    材料尚待核验，仅可预览草稿。 (15), 预览草稿 -> show_learning_detail(item), 返回结果 (primary) -> go_back."""
    app = learning_app
    presses = course_line.record_presses(app, "show_learning_detail")
    q = answered(app, monkeypatch)
    course_line.replace_teaching_allowed(monkeypatch, lambda item: False)
    course_line.press(app, "详细")
    assert course_line.page(app) == ("learning_feedback_detail", "材料待核验")
    assert page_controls(app) == [("label", "材料尚待核验，仅可预览草稿。", {"size": 15}),
                                  ("button", "预览草稿", {}), ("button", "返回结果", {"primary": True})]
    course_line.press(app, "预览草稿")
    widget = course_line.press(app, "返回结果")
    assert [(call.name, call.args) for call in presses] == [
        ("show_learning_detail", (app.learning_store.get_item(q["target_id"]),))]
    assert app.go_back.call_args_list == [((widget,), {})]


# --- g. the answer played once ------------------------------------------------------------------------------

def test_g_the_answer_is_played_once_per_question_in_a_process(learning_app, monkeypatch):
    """Each result page asks to play the answer with the key ("learning", <id>); it is played the first
    time only: drawing the result again, or reopening it after the store was reopened, plays nothing; the
    next question's answer plays."""
    app = learning_app
    plays = course_line.record_answer_autoplay(monkeypatch)
    q = answered(app, monkeypatch)
    stored = app.learning_store.get_question(q["id"])
    app.show_learning_feedback(stored["result"])
    app.learning_store = LearningStore(app.store)
    app.show_learning_question({"question": stored, "draft": stored["draft"], "result": stored["result"]})
    assert app.page == "learning_feedback"
    assert [call.args for call in plays] == [(PROMPT, ("learning", q["id"]))] * 3
    assert [call.result for call in plays] == [True, False, False]
    assert app.platform.play.await_args_list == [((PROMPT,), {})]
    second = asked(app, "two")
    course_line.press(app, RIGHT)
    assert plays[-1].args == (PROMPT, ("learning", second["id"])) and app.platform.play.await_count == 2


# --- h. main-specific result page blocks (probe-first reduced page, option notes, known-wrong, near-miss) ---

def test_h_a_right_answer_with_reduced_probe_result_shows_verdict_answer_note_and_ratings_without_audio(
        learning_app, monkeypatch):
    """Probe first (word): when a reading probe is still pending on a kanji prompt, a right unassisted result
    page shows the ✓ verdict, plain answer, waiting note and ratings — no explanation, option notes, help row
    or audio; when no reading probe can be spoiled, it keeps the speaker and plays audio once."""
    app = learning_app
    plays = course_line.record_answer_autoplay(monkeypatch)
    monkeypatch.setattr(app.learning_store, "probe_result_reduced", lambda qid, enabled_kinds=None: True)
    orig_get_unit = app.learning_store.get_unit
    monkeypatch.setattr(
        app.learning_store, "get_unit",
        lambda cid, ability: {"suspended": 0, "review_count": 0} if ability == "reading" else orig_get_unit(cid, ability),
    )
    answered(app, monkeypatch, option_notes={RIGHT: "不会显示", WRONG: "也不会显示"})
    assert page_controls(app) == [
        ("row", "", {"align_items": "center", "background_color": "#E1F3E6", "padding": 4, "margin_bottom": 4}),
        ("label", "✓", {"size": 30, "color": "#176B3A", "bold": True, "text_align": "center", "margin_bottom": 0,
                        "flex": 1}),
        ("label", RIGHT, {"size": 22, "bold": True, "text_role": "ui"}),
        ("label", "还有待测项，暂不展开讲解。", {"size": 13, "color": MUTED}),
        *RATING_ROWS]
    assert plays == [] and app.platform.play.await_count == 0


def test_h_option_notes_appear_after_explanation_and_before_help_row(learning_app, monkeypatch):
    """Choice option_notes (Item 5) render in MUTED 14 right after the explanation and before 问 AI / 详细."""
    app = learning_app
    answered(app, monkeypatch, WRONG, strict=True, option_notes={WRONG: "「已经结束」对应完成态。"})
    controls = page_controls(app)
    exp_at = controls.index(("label", EXPLANATION, {}))
    assert controls[exp_at + 1] == ("label", "「已经结束」（所选）：「已经结束」对应完成态。", {"size": 14, "color": MUTED})
    assert controls[exp_at + 2:exp_at + 2 + len(HELP_ROW)] == HELP_ROW


def test_h_known_wrong_note_appears_before_explanation(learning_app, monkeypatch):
    """An answer-overlay known-wrong note renders right before the template explanation on a wrong answer."""
    from kanamemory.answer_policy import source
    app = learning_app
    monkeypatch.setattr(source, "known_wrong_feedback", lambda q, entered: "这是常见的误选。")
    answered(app, monkeypatch, WRONG, strict=True)
    controls = page_controls(app)
    exp_at = controls.index(("label", EXPLANATION, {}))
    assert controls[exp_at - 1] == ("label", "这是常见的误选。", {})


def test_h_a_wrong_typed_near_miss_replaces_entered_answer_with_the_near_miss_block(learning_app, monkeypatch):
    """On a non-reading typed question, a 1-kana near miss replaces 我的回答：<plain> with near_miss_block
    (spelling comparison + difference line) right before the explanation."""
    app = learning_app
    course_line.record_controls(monkeypatch)
    q = asked(app, "near", kind="grammar_cloze", family="grammar", input_mode="text",
              prompt="（　）を書きます。", answer="てがみ", choices=[], strict=True)
    app.submit_learning_answer("てかみ", question_id=q["id"])
    texts = course_line.texts(app)
    assert "浊音·半浊音：「か」应为「が」" in texts
    assert texts.index("浊音·半浊音：「か」应为「が」") < texts.index(EXPLANATION)
    # Near miss replaces the plain entered-answer row (the block itself draws 我的回答： beside its comparison).
    assert texts.count("我的回答：") == 1

"""Regression tests for the 2026-11-30 study-flow & retention fixes (0.36.46).

Synthetic/demo-safe tests covering all five fixes:
1. Sealed-round timely re-entry for due intraday short learning steps (+1m/+5.5m/+10m)
   and newly failed-probe teaching items, without admitting unrelated late additions.
2. Initial probe answered right + rated 1 (Again / 再学一次) jumps directly to the full
   explanation page ("知识点讲解"), marks instruction_exposed_at_utc, passes backup
   validation, and pressing "继续练习" moves smoothly onward without immediately bouncing
   back into learning_intro for this ability or any sibling ability.
3. Study path "completed" (初学完成) requires all active non-retired units to have
   graduated out of FSRS initial learning (state != 1), while read-only lessons remain
   completed once read and mature lapsed units (state == 3) stay completed.
4. New-content same-day repetition runs exclusively through normal rated FSRS
   learning_steps (default 1m / 10m / 30m / 2h, configurable in settings), with
   unrated day0_practice dispatch retired (no "当日加强" / "继续"-only loops, Easy
   graduates immediately, and Hard on mature review cards never triggers day-0 loops).
5. Probe questions render only the single unified "还不会" action button (no duplicate
   "显示答案"), while ordinary non-probe questions retain their full help row.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest

from kanamemory import domain, practice_round, progress_backup
from kanamemory.day0_practice import day0_ready_at
from kanamemory.learning import display as learning_display
from kanamemory.learning_runtime import learning_steps_picker
from kanamemory.learning_evidence import validate_backup_rows as validate_evidence_rows
from kanamemory.learning_questions import build_learning_question
from kanamemory.learning_store import validate_backup_rows
from kanamemory.learning_ui import LEARNING_PREFS
from support import course_support as _cs
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import descendants, text_of
from support.learning_fixtures import learning_app, taught_not_probed  # noqa: F401
from support.study_home_support import stub_can_continue
from support.study_path_runtime_support import path_app  # noqa: F401

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
WORD_KINDS = ["vocab_meaning", "vocab_reading", "vocab_usage"]


def _word(cid: str, title: str, reading: str, meaning: str, *, abilities=("understanding", "reading")):
    return {
        "id": cid,
        "content_id": cid,
        "family": "word",
        "title": title,
        "reading": reading,
        "meaning": meaning,
        "revision": "1",
        "abilities": list(abilities),
        "source_ids": ["test-03646"],
        "instruction": {
            "summary": meaning,
            "rule": f"{title}（{reading}）的核心讲解。",
            "steps": [],
            "example": f"{title}を使う。",
            "translation": f"使用{meaning}。",
            "prerequisite": "",
            "contrast": "",
        },
        "question_templates": {
            "vocab_meaning": [
                {
                    "prompt": title,
                    "answer": meaning,
                    "choices": [meaning, "其他意思A", "其他意思B"],
                    "feedback": f"{title} = {meaning}（变体0）",
                    "input_mode": "choice",
                    "safe": True,
                },
                {
                    "prompt": f"{title}（例）",
                    "answer": meaning,
                    "choices": [meaning, "其他意思C", "其他意思D"],
                    "feedback": f"{title} = {meaning}（变体1）",
                    "input_mode": "choice",
                    "safe": True,
                },
                {
                    "prompt": f"{title}の意味",
                    "answer": meaning,
                    "choices": [meaning, "其他意思E", "其他意思F"],
                    "feedback": f"{title} = {meaning}（变体2）",
                    "input_mode": "choice",
                    "safe": True,
                },
            ],
            "vocab_reading": [
                {
                    "prompt": title,
                    "answer": reading,
                    "choices": [reading, "よみいち", "よみに"],
                    "feedback": f"{title} 读作 {reading}",
                    "input_mode": "choice",
                    "safe": True,
                },
            ],
            "vocab_usage": [
                {
                    "prompt": f"写出“{meaning}”对应的日语读音",
                    "answer": reading,
                    "accepted_answers": [reading],
                    "strict": True,
                    "feedback": f"用 {reading}",
                    "input_mode": "text",
                    "safe": True,
                },
            ],
        },
    }


def _buttons(node):
    return [w for w in descendants(node) if callable(getattr(w, "on_press", None))]


def _press(app, caption: str):
    btn = next(w for w in _buttons(app.body) if str(getattr(w, "text", "")) == caption)
    btn.on_press(btn)
    return btn


def _captions(app):
    return [str(getattr(w, "text", "")) for w in _buttons(app.body)]


def _setup_path_app(path_app, monkeypatch):
    app = path_app
    monkeypatch.setattr(domain, "utc_now", lambda: app._test_clock[0])
    app._test_clock[0] = NOW
    practice_round.enable(app.store)
    stub_can_continue(app, False)
    app.store.set_setting(LEARNING_PREFS, {"enabled": list(WORD_KINDS)})
    return app


def _enroll_words(app, count: int, *, prefix: str, abilities=("understanding",)):
    items = [
        _word(f"word:fix:{prefix}:{i}", f"語{i}", f"ご{i}", f"词义{i}", abilities=abilities)
        for i in range(count)
    ]
    app.learning_store.enroll(items, now=app._test_clock[0])
    for item in items:
        for ability in item["abilities"]:
            kind = "vocab_meaning" if ability == "understanding" else "vocab_reading" if ability == "reading" else "vocab_usage"
            q = build_learning_question(item, kind, variant=0)
            q["id"] = f"{item['id']}:{ability}:init"
            app.learning_store.append_questions(q, now=app._test_clock[0])
    return items


def _teach_through_intro(app):
    """Advance from a new lesson's introduction page into bridge -> first formal question."""
    assert app.page == "learning_intro"
    _press(app, "开始练习")


def _early_words(app, count, *, first_at, prefix, graduation=3, reserve_reading=False):
    started = first_at - timedelta(minutes=20)
    words = []
    for i in range(count):
        item = _word(f"word:fix:{prefix}:{i}", f"复習語{i}", "ふくしゅうご", f"复习词{i}",
                     abilities=("understanding", "reading") if reserve_reading else ("understanding",))
        cid = item["id"]
        app.learning_store.enroll(item, now=started,
                                  selected_abilities={cid: ["understanding"]} if reserve_reading else None)
        app.learning_store.advance_instruction(cid, "intro_done", now=started)
        app.learning_store.advance_instruction(cid, "guide_correct", now=started, skip_guide=True)
        snapshot = build_learning_question(item, "vocab_meaning", variant=0)
        snapshot["id"] = f"{cid}:first"
        app.learning_store.append_questions(snapshot, now=started)
        app.learning_store.submit(snapshot["id"], snapshot["answer"], True, now=first_at)
        result = app.learning_store.finalize(snapshot["id"], graduation, now=first_at)
        assert result["scheduled"]
        words.append(item)
    return words


@pytest.mark.parametrize("mode, paused, manual, next_wait", [
    ("short", False, False, True),
    ("normal", False, False, False),
    ("off", False, False, False),
    ("short", True, False, False),
    ("short", False, True, False),
])
def test_continue_learning_small_intake_yields_only_to_eligible_nearby_work(
        path_app, monkeypatch, mode, paused, manual, next_wait):
    from kanamemory.adaptive_word_intake import SETTING
    from kanamemory.explicit_learning_start import active

    app = _setup_path_app(path_app, monkeypatch)
    words = _early_words(app, 2, first_at=NOW - timedelta(minutes=9), prefix="small-intake")
    cids = {word["id"] for word in words}
    assert all(app.store.queries.first_pending_question_id(
        app.learning_store.get_unit(cid, "understanding")["unit_id"]) is None for cid in cids)
    assert set(app.store.teaching_queries.active_intake_words(
        NOW - timedelta(days=1), NOW, WORD_KINDS, enabled_abilities=("understanding",),
    )) == cids
    fresh = _enroll_words(app, 1, prefix="unopened")[0]
    app.store.set_setting(SETTING, mode)
    if paused:
        app.study_arrangement().review_filter.set_members_paused([words[0]["id"]], True)
    if manual:
        from kanamemory.explicit_learning_start import arm, candidates
        service = app.study_path_service()
        entries = [service.learning_entries[fresh["id"]]]
        with app.store._db:
            app.store._transaction()
            arm(app.store._db, candidates(service, entries), now=NOW, service=service)
        assert active(app.store) is not None
    app.continue_study_path()
    if next_wait:
        assert app.page == "learning_wait"
        assert not app.learning_store.get_item(fresh["id"])["checkpoint"].get("instruction_exposed_at_utc")
        app._test_clock[0] += timedelta(minutes=1, seconds=1)
        app.continue_study_path()
        assert app.page == "learning_question"
        assert _cs.course_question(app)["target_id"] in cids
    else:
        assert app.page == "learning_intro" and fresh["title"] in text_of(app.body)
    assert app.store._db.execute("SELECT COUNT(*) FROM learning_event WHERE role='primary'").fetchone()[0] == 2


@pytest.mark.parametrize("mode", ["off", "normal", "short"])
def test_breadth_round_opens_with_new_lesson_even_with_active_words(path_app, monkeypatch, mode):
    from kanamemory.adaptive_word_intake import SETTING
    from kanamemory.arrangement.model import Orientation, Usage
    from kanamemory.teaching_queries import TeachingQueries

    app = _setup_path_app(path_app, monkeypatch)
    old = _early_words(app, 2, first_at=NOW - timedelta(days=40), prefix="old-review", graduation=4)
    recent = _early_words(app, 1, first_at=NOW - timedelta(minutes=2), prefix="recent")
    fresh = _enroll_words(app, 1, prefix="first-open")[0]
    arrangement = app.study_arrangement()
    arrangement.choose_orientation(Orientation.BREADTH)
    # The candidate choice is a real breadth dispatch. Give both lanes an empty
    # usage window to make the usual new-content tie breaker deterministic.
    monkeypatch.setattr(arrangement.dispatcher, "usage", lambda _now: Usage())
    app.store.set_setting(SETTING, mode)
    if mode == "off":
        def must_not_query(*_args, **_kwargs):
            pytest.fail("disabled trial queried active word intake")
        monkeypatch.setattr(TeachingQueries, "active_intake_words", must_not_query)

    app.continue_study_path()
    assert app.page == "learning_intro" and fresh["title"] in text_of(app.body)
    for word in old + recent:
        assert app.learning_store.get_unit(word["id"], "understanding")["review_count"] == 1
    assert practice_round.sealed(app.store)


@pytest.mark.parametrize("trial", ["off", "shadow", "limited"])
@pytest.mark.parametrize("breadth", [False, True])
@pytest.mark.parametrize("standalone", [False, True])
@pytest.mark.parametrize("age", [timedelta(minutes=25), timedelta(days=3), timedelta(days=60)])
def test_round_opening_uses_orientation_before_review_pressure(
        path_app, monkeypatch, breadth, standalone, age, trial):
    from kanamemory.arrangement.model import Orientation

    app = _setup_path_app(path_app, monkeypatch)
    app.store.set_setting("listen_read_order_v1", trial)
    old = _early_words(app, 1, first_at=NOW - age, prefix="opening-review")[0]
    fresh = _enroll_words(app, 1, prefix="opening-new")[0]
    app.study_arrangement().choose_orientation(Orientation.BREADTH if breadth else Orientation.THOROUGH)
    before = app.learning_store.get_unit(old["id"], "understanding")["due_at_utc"]
    assert datetime.fromisoformat(before) <= NOW
    if standalone:
        app.continue_learning()
    else:
        app.continue_study_path()
    if breadth:
        assert app.page == "learning_intro" and fresh["title"] in text_of(app.body)
    else:
        assert app.page == "learning_question"
        assert _cs.course_question(app)["target_id"] == old["id"]
    assert app.learning_store.get_unit(old["id"], "understanding")["due_at_utc"] == before


@pytest.mark.parametrize("breadth,restore", [(True, False), (True, True), (False, False)])
def test_unclaimed_add_and_start_does_not_block_new_round_behind_short_steps(
        path_app, monkeypatch, breadth, restore):
    from kanamemory.arrangement.model import Orientation
    from kanamemory.explicit_learning_start import active, arm, candidates

    app = _setup_path_app(path_app, monkeypatch)
    app.study_arrangement().choose_orientation(Orientation.BREADTH if breadth else Orientation.THOROUGH)
    reviews = _early_words(app, 2, first_at=NOW - timedelta(hours=1), prefix="due-step", graduation=1)
    fresh = _enroll_words(app, 2, prefix="new-block")
    target = fresh[1]
    service = app.study_path_service()
    with app.store._db:
        app.store._transaction()
        assert arm(app.store._db, candidates(service, [service.learning_entries[target["id"]]]),
                   now=NOW, service=service)
    assert active(app.store)["selected_entry_id"] is None
    app._queue_missing_learning_questions()
    head = app.learning_store.current(WORD_KINDS, now=NOW, fair_new=True)
    assert head["dispatch_priority"][0] == 2
    q = head["question"]
    if restore:
        app.learning_store.submit(q["id"], q["answer"], True, now=NOW)
    app.show_home()
    _press(app, "继续学习")
    if restore:
        assert app.page == "learning_feedback" and _cs.course_question(app)["id"] == q["id"]
        _press(app, "记住了")
    if breadth:
        assert app.page == "learning_intro" and target["title"] in text_of(app.body)
    else:
        assert app.page == "learning_question" and _cs.course_question(app)["id"] == q["id"]
    assert not practice_round.opening_due(app.store)
    assert app.learning_store.get_unit(reviews[1]["id"], "understanding")["review_count"] == 1


@pytest.mark.parametrize("refresh", [True, False])
@pytest.mark.parametrize("restore", ["cold", "warm", None])
@pytest.mark.parametrize("breadth", [True, False])
def test_home_first_free_choice_after_frozen_review(path_app, monkeypatch, refresh, restore, breadth):
    import asyncio
    from kanamemory import continue_runtime
    from kanamemory.arrangement.model import Orientation

    app = _setup_path_app(path_app, monkeypatch)
    old = _early_words(app, 4, first_at=NOW - timedelta(days=40), prefix="old")
    fresh = _enroll_words(app, 2, prefix="fresh")
    app.study_arrangement().choose_orientation(Orientation.BREADTH if breadth else Orientation.THOROUGH)
    if restore:
        app._queue_missing_learning_questions()
        q = app.learning_store.current(WORD_KINDS, now=NOW)["question"]
        app.learning_store.submit(q["id"], q["answer"], True, now=NOW)
    if restore == "cold":
        # A new process has the same database but no frozen IDs in memory.
        practice_round.reset(app.store)
        continue_runtime.begin_course_session(app)
        continue_runtime.begin_course_session(app)
    app.show_home()
    assert "可开始初学 2 项" in text_of(app.body)
    if refresh:
        async def start():
            app.loop = asyncio.get_running_loop()
            app.continue_study_path(_refresh_queue=True)
            await continue_runtime.continue_state(app).course_task
        loop = app.loop
        asyncio.run(start())
        app.loop = loop
    else:
        _press(app, "继续学习")
    if restore:
        assert app.page == "learning_feedback" and _cs.course_question(app)["id"] == q["id"]
        _press(app, "记住了")
        assert app.learning_store.get_unit(old[0]["id"], "understanding")["review_count"] == 2
    if breadth:
        assert app.page == "learning_intro" and fresh[0]["title"] in text_of(app.body)
    else:
        assert app.page == "learning_question" and _cs.course_question(app)["target_id"] in {w["id"] for w in old}
    assert not practice_round.opening_due(app.store)
    practice_round.restart(app.store, same_round=True)
    assert not practice_round.opening_due(app.store)


def _native_path(path_app, monkeypatch, *, breadth=True):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from kanamemory.arrangement.model import Orientation
    app = _setup_path_app(path_app, monkeypatch)
    app.study_arrangement().choose_orientation(Orientation.BREADTH if breadth else Orientation.THOROUGH)
    app._native_ui = SimpleNamespace(request_refresh=Mock(), host=None)
    app.open_home_word_drill = Mock()
    return app


def test_native_home_with_only_untaught_words_starts_without_refresh_or_a_grade(path_app, monkeypatch):
    from kanamemory.native_study_pages import home_page

    app = _native_path(path_app, monkeypatch)
    words = [_word(f"word:test:fresh:{i}", f"単語{i}", "たんご", f"词{i}") for i in range(24)]
    app.learning_store.enroll(words, now=NOW)
    app.show_home()
    page = home_page(app, app._study_home)
    assert [(n["id"], n["text"]) for n in page.dock] == [("home.primary", "继续学习")]
    assert "home.refresh" not in page.actions
    assert app._study_home.native_model.instruction_count == 24
    page.actions["home.primary"]()
    assert app.page == "learning_intro" and "开始练习" in text_of(app.body)
    assert any(w["title"] in text_of(app.body) for w in words)
    assert not practice_round.opening_due(app.store)
    for table in ("learning_event", "review_event"):
        assert app.store._db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def _capture_pages(app, monkeypatch):
    from unittest.mock import Mock
    screen = Mock(wraps=app.screen)
    monkeypatch.setattr(app, "screen", screen)
    return lambda: [call.args[0] for call in screen.call_args_list]


def _native_start(app):
    from kanamemory.native_study_pages import home_page
    app.show_home()
    home_page(app, app._study_home).actions["home.primary"]()


@pytest.mark.parametrize("breadth", [True, False])
def test_native_recent_reviews_leave_room_for_lesson_and_first_check(path_app, monkeypatch, breadth):
    app = _native_path(path_app, monkeypatch, breadth=breadth)
    old = _early_words(app, 22, first_at=NOW - timedelta(days=3), prefix="recent")
    new = _enroll_words(app, 4, prefix="fresh")
    first, checks = [], []
    seen = []
    draw = app._draw_learning_intro

    def show(step, *args, **kwargs):
        seen.append(step.item["id"])
        return draw(step, *args, **kwargs)

    monkeypatch.setattr(app, "_draw_learning_intro", show)
    _native_start(app)
    for count in range(17 if breadth else 6):
        if app.page == "learning_intro":
            assert breadth and len(checks) == len(first)
            first.append(count)
            _teach_through_intro(app)
        assert app.page == "learning_question"
        q = _cs.course_question(app)
        if q["target_id"] in {word["id"] for word in new}:
            assert q["target_id"] == seen[len(checks)]
            assert count - first[len(checks)] == 3
            checks.append(count)
        app._test_clock[0] += timedelta(seconds=10)
        app.submit_learning_answer(q["answer"], question_id=q["id"])
        _press(app, "记住了")
        if len(checks) == 3:
            break
    if breadth:
        assert len(set(seen)) >= 3 and first[0] == 0 and first[2] <= 13 and len(checks) == 3
    else:
        assert not seen and not checks
    assert app.store._db.execute("SELECT COUNT(*) FROM learning_event").fetchone()[0] == len(old) + count + 1


@pytest.mark.parametrize("mode", ["resume", "later", "fresh_first", "skip", "review_only", "depth"])
def test_interrupted_intro_gets_a_lesson_turn_among_recent_reviews(path_app, monkeypatch, mode):
    from kanamemory.arrangement.model import Focus, Tilt

    app = _native_path(path_app, monkeypatch, breadth=mode != "depth")
    if mode == "review_only":
        app.study_arrangement().focus.change(Focus(Tilt.ONLY_REVIEW))
    old = _early_words(app, 28, first_at=NOW - timedelta(days=3), prefix="reviews")
    interrupted = _enroll_words(app, 2, prefix="opened")
    for word in interrupted[:1] if mode == "later" else interrupted:
        app.learning_store.mark_instruction_exposed(word["id"], now=NOW)
    if mode == "later":
        _native_start(app)
        assert app.page == "learning_intro"
        _press(app, "稍后再学")
        assert app.page == "home"
    app._test_clock[0] += timedelta(hours=1)
    assert not app.store.queries.untaught_course_ids()
    fresh = _enroll_words(app, 1, prefix="unseen") if mode == "fresh_first" else []
    targets = {w["id"] for w in interrupted + fresh}
    opened, checked = [], []
    draw = app._draw_learning_intro

    def show(step, *args, **kwargs):
        opened.append(step.item["id"])
        return draw(step, *args, **kwargs)

    monkeypatch.setattr(app, "_draw_learning_intro", show)
    _native_start(app)
    if mode == "skip":
        app._guide_skipped_ids = targets
    if fresh:
        assert opened == [fresh[0]["id"]]
    elif mode != "later":
        assert not opened  # A resumed lesson is not a brand-new opening.
    expected = targets if mode in ("resume", "later", "fresh_first") else set()
    for count in range(20 if expected else 7):
        if app.page == "learning_intro":
            assert len(opened) == len(checked) + 1
            _teach_through_intro(app)
        assert app.page == "learning_question"
        q = _cs.course_question(app)
        if q["target_id"] in targets:
            assert q["target_id"] == opened[len(checked)]
            checked.append(q["target_id"])
        app._test_clock[0] += timedelta(seconds=10)
        app.submit_learning_answer(q["answer"], question_id=q["id"])
        _press(app, "记住了")
        if expected and set(checked) == expected:
            break
    assert set(opened) == expected and checked == opened and len(checked) == len(expected)
    assert app.store._db.execute("SELECT COUNT(*) FROM learning_event").fetchone()[0] == len(old) + count + 1


def test_waiting_lesson_uses_completed_tasks_and_respects_tilt():
    from kanamemory.arrangement.model import ClockEvent, Tilt, Unit
    from kanamemory.arrangement.rules.shares import lesson_due

    for tilt, gap in ((Tilt.ONLY_NEW, 1), (Tilt.NEW, 3), (Tilt.EVEN, 4), (Tilt.REVIEW, 6)):
        tasks = [ClockEvent(NOW, "", Unit.NEW)]
        for i in range(gap):
            assert not lesson_due(tasks, tilt)
            tasks.append(ClockEvent(NOW + timedelta(hours=i+1), "", Unit.COURSE if i % 2 else Unit.KANA))
        assert lesson_due(tasks, tilt)
        assert not lesson_due(tasks, Tilt.ONLY_REVIEW)
        assert not lesson_due(tasks + [ClockEvent(NOW + timedelta(days=1), "", Unit.NEW)], tilt)


@pytest.mark.parametrize("breadth", [True, False])
def test_native_reenabled_retired_question_outside_frozen_round(path_app, monkeypatch, breadth):
    from kanamemory import content_caches, learning_questions, learning_replacement, learning_runtime
    from kanamemory.learning_ui import KIND_GROUPS
    from kanamemory.material_review import item_fingerprint
    from support.learning_store_fixtures import ready

    app = _native_path(path_app, monkeypatch, breadth=breadth)
    learning = app.learning_store
    prefs = learning_runtime.service(app)
    word = _word("word:test:old", "名前", "なまえ", "名字", abilities=("use",))
    variants = word["question_templates"]["vocab_usage"]
    variants.append(dict(variants[0], prompt="お（　）は？"))
    when = NOW - timedelta(days=1)
    learning.enroll(word, now=when)
    ready(learning, word["id"], when=when)
    old = build_learning_question(word, "vocab_usage", variant=0)
    learning.append_questions(old, now=when)
    monkeypatch.setattr(learning_questions, "_PRACTICE", {
        "schema_version": 1, "items": {}, "template_retirements": {
            word["id"]: {item_fingerprint(word): {"vocab_usage": [learning_questions.template_fingerprint(variants[0])]}},
        },
    })
    content_caches.clear_all()
    prefs.set_learning_kinds(sorted(KIND_GROUPS["理解与辨析"]))
    _native_start(app)
    assert app.page == "learning_wait" and learning.retired_pending_ids() == [old["id"]]
    app.leave_learning()
    station = _word("word:test:next", "駅", "えき", "车站", abilities=("understanding",))
    learning.enroll(station, now=NOW)
    _native_start(app)
    assert app.page == "learning_intro" and "駅" in text_of(app.body)
    assert old["id"] not in practice_round.frozen_course_ids(app.store)
    app.leave_learning()
    prefs.set_learning_kinds(["vocab_usage"])
    _native_start(app)
    assert app.page == "learning_question"
    replacement = learning_replacement.question_receipt(app.store, old["id"])["question"]
    assert replacement["variant"] == 1 and _cs.course_question(app)["id"] == replacement["id"]
    for _ in range(2):
        app.leave_learning()
        prefs.set_learning_kinds(sorted(KIND_GROUPS["理解与辨析"]))
        _native_start(app)
        assert app.page == "learning_intro" and "駅" in text_of(app.body)
        app.leave_learning()
        prefs.set_learning_kinds(["vocab_usage"])
        _native_start(app)
        assert app.page == "learning_question" and _cs.course_question(app)["id"] == replacement["id"]
        assert learning_replacement.question_receipt(app.store, old["id"])["question"] == replacement
    assert learning.get_unit(station["id"], "understanding")["review_count"] == 0
    assert not app.store._db.execute("SELECT 1 FROM learning_event").fetchone()


@pytest.mark.parametrize("breadth,review", [(True, False), (False, False), (True, True), (False, True)])
def test_native_last_rating_auto_refills_without_done(path_app, monkeypatch, breadth, review):
    from kanamemory import study_goal
    app = _native_path(path_app, monkeypatch, breadth=breadth)
    old = _early_words(app, 1, first_at=NOW - timedelta(days=40), prefix="old")
    _native_start(app)
    q = _cs.course_question(app)
    assert q["target_id"] == old[0]["id"]
    app.submit_learning_answer(q["answer"], question_id=q["id"])
    goal = study_goal.current(app.store)
    due = _early_words(app, 1, first_at=NOW - timedelta(days=40), prefix="owed") if review else []
    lesson = _word("word:test:late", "公園", "こうえん", "公园")
    app.learning_store.enroll(lesson, now=NOW)
    pages = _capture_pages(app, monkeypatch)
    rate = _press(app, "记住了")
    assert goal.done and goal.totals() == (1, 1, 1)
    assert "learning_done" not in pages()
    if breadth or not review:
        assert app.page == "learning_intro" and "公園" in text_of(app.body)
        from kanamemory.home_runtime import course_progress_subtitle
        app._background_assembly = True
        assert course_progress_subtitle(app) == "本轮已完成 1 项"
    else:
        assert app.page == "learning_question" and _cs.course_question(app)["target_id"] == due[0]["id"]
    identity = practice_round.round_id(app.store)
    assert identity and not practice_round.opening_due(app.store)
    rate.on_press(rate)
    study_goal.close(app, goal)
    assert practice_round.round_id(app.store) == identity and "learning_done" not in pages()
    assert app.learning_store.get_unit(old[0]["id"], "understanding")["review_count"] == 2
    assert app.store._db.execute("SELECT count(*) FROM learning_event").fetchone()[0] == 2 + int(review)


@pytest.mark.parametrize("left", ["review", "cooling", "suspended", "empty", "skipped", "blocked", "disabled"])
def test_native_end_without_eligible_new_keeps_stop(path_app, monkeypatch, left):
    from kanamemory import study_goal
    app = _native_path(path_app, monkeypatch)
    if left in ("review", "cooling"):
        _early_words(app, 1, first_at=NOW - timedelta(days=40 if left == "review" else 0), prefix=left)
    if left in ("blocked", "disabled"):
        lesson = _word("word:test:excluded", "公園", "こうえん", "公园", abilities=("understanding",))
        if left == "blocked":
            lesson["depends_on"] = ["word:test:not-selected"]
        else:
            app.store.set_setting(LEARNING_PREFS, {"enabled": ["vocab_reading"]})
        app.learning_store.enroll(lesson, now=NOW)
    if left in ("skipped", "suspended"):
        word = _enroll_words(app, 1, prefix=left)[0]
        if left == "suspended":
            app.learning_store.set_suspended(word["id"], "understanding", True)
        else:
            app._guide_skipped_ids = {word["id"]}
    practice_round.begin(app.store)
    practice_round.seal(app.store)
    goal = app.store._study_goal = study_goal.Goal(frozenset({("first", "understanding")}))
    goal.complete(dict(id="1", target_id="first", ability="understanding"))
    goal.complete(dict(id="2", target_id="first", ability="understanding"))
    pages = _capture_pages(app, monkeypatch)
    study_goal.close(app, goal)
    study_goal.close(app, goal)
    assert pages() == ["learning_done"]
    assert "已完成 1 / 1 项 · 共答 2 题" in text_of(app.body)
    assert "回到今日" in _captions(app)
    assert ("再练一轮" in _captions(app)) == (left == "review")
    assert ("另外有 1 题可答" in text_of(app.body)) == (left == "review")
    assert practice_round.finished(app.store)
    if left == "blocked":
        assert not app.learning_store.get_item("word:test:not-selected")


@pytest.mark.parametrize("cold", [True, False])
def test_native_queue_end_during_new_direction_does_not_flash_done(path_app, monkeypatch, cold):
    from kanamemory import continue_runtime, study_goal
    from kanamemory.next_step.model import RoundEnd
    app = _native_path(path_app, monkeypatch)
    word = _early_words(app, 1, first_at=NOW, prefix="known", reserve_reading=True)[0]
    study_goal.arm(app)
    practice_round.begin(app.store)
    practice_round.seal(app.store)
    app.learning_store.enroll([word], now=NOW, selected_abilities={word["id"]: ["reading"]})
    assert app.learning_store.get_unit(word["id"], "reading")["review_count"] == 0
    pages = _capture_pages(app, monkeypatch)
    if cold:
        practice_round.reset(app.store)
        study_goal.disarm(app)
        continue_runtime.begin_course_session(app)
        _native_start(app)
    else:
        practice_round.mark_finished(app.store)
        assert study_goal._remainder(app)[1]
        continue_runtime.perform(app, RoundEnd())
    assert "learning_done" not in pages()
    assert app.page in ("learning_intro", "learning_question")
    assert app.store._db.execute("SELECT count(*) FROM learning_event").fetchone()[0] == 1


@pytest.mark.parametrize("next_step", ["finish", "first_check", "restart", "wait"])
def test_native_consecutive_intros_carry_only_same_sitting_progress(path_app, monkeypatch, next_step):
    from kanamemory import continue_runtime, course_runtime, study_goal
    from kanamemory.course_line.model import Done, Wait
    from kanamemory.next_step.model import RoundEnd

    app = _native_path(path_app, monkeypatch)
    _early_words(app, 1, first_at=NOW - timedelta(days=40), prefix="last")
    _native_start(app)
    study_goal.current(app.store).carried = (36, 39)
    q = _cs.course_question(app)
    app.submit_learning_answer(q["answer"], question_id=q["id"])
    first = _enroll_words(app, 1, prefix="first-intro")[0]
    pages = _capture_pages(app, monkeypatch)
    _press(app, "记住了")
    assert first["title"] in text_of(app.body)
    app.learning_store.set_suspended(first["id"], "understanding", True)
    second = _word("word:test:park", "公園", "こうえん", "公园", abilities=("understanding",))
    app.learning_store.enroll(second, now=NOW)
    if next_step == "wait":
        course_runtime.perform_course(app, Wait((NOW + timedelta(seconds=20)).isoformat()))
    else:
        course_runtime.perform_course(app, Done())
    assert pages() == ["learning_intro", "learning_intro"]
    assert app.screen.call_args.kwargs["subtitle"] == "本轮已完成 37 项"
    assert "公園" in text_of(app.body)
    assert study_goal.opening_totals(app.store) == (37, 40)
    assert app.store._db.execute("SELECT count(*) FROM learning_event").fetchone()[0] == 2
    if next_step == "first_check":
        _press(app, "开始练习")
        assert app.page == "learning_wait" and study_goal.opening_totals(app.store) == (37, 40)
        due = datetime.fromisoformat(app._learning_wait_due)
        assert due > NOW
        app._test_clock[0] = due + timedelta(seconds=1)
        app.check_learning_wait()
        assert app.page == "learning_question"
        assert study_goal.current(app.store).totals() == (37, 38, 40)
        assert "learning_done" not in pages()
    elif next_step == "restart":
        study_goal.disarm(app)
        study_goal.arm(app)
        assert study_goal.opening_totals(app.store) == (0, 0)
    else:
        app._guide_skipped_ids = {second["id"]}
        practice_round.mark_finished(app.store)
        continue_runtime.perform(app, RoundEnd())
        assert pages().count("learning_done") == 1
        assert "已完成 37 / 37 项 · 共答 40 题" in text_of(app.body)
        assert study_goal.opening_totals(app.store) == (0, 0)


def test_native_deferred_opening_counts_only_rated_questions_once(path_app, monkeypatch):
    from types import SimpleNamespace
    from kanamemory import course_candidates, study_goal
    app = _native_path(path_app, monkeypatch)
    study_goal.arm(app, carry=(37, 40))
    app.store._goal_refilling = False
    batch = SimpleNamespace(lessons={"a": SimpleNamespace(done=lambda: False)})
    tentative = dict(id="q1", target_id="a", ability="reading")
    rated = dict(tentative, id="q2", target_id="b")
    with monkeypatch.context() as context:
        context.setattr(course_candidates, "pending", lambda store: batch)
        study_goal.open_card(app, tentative)
        study_goal.open_card(app, rated)
        assert study_goal.opening_totals(app.store) == (37, 40)
        for _ in range(2):
            assert not study_goal.rated(app, rated)
        assert study_goal.opening_totals(app.store) == (38, 41)
    study_goal.open_card(app, dict(tentative, id="q3", target_id="c"))
    assert study_goal.current(app.store).totals() == (38, 39, 41)
    assert ("a", "reading") not in study_goal.current(app.store).targets


def test_native_refill_twice_carries_progress_until_last_first_check(path_app, monkeypatch):
    from kanamemory import study_goal
    app = _native_path(path_app, monkeypatch)
    _early_words(app, 1, first_at=NOW - timedelta(days=40), prefix="old")
    _native_start(app)
    pages = _capture_pages(app, monkeypatch)
    for pos in range(3):
        q = _cs.course_question(app)
        assert study_goal.current(app.store).totals() == (pos, pos + 1, pos)
        app.submit_learning_answer(q["answer"], question_id=q["id"])
        if pos < 2:
            # No teaching remains. Only a first independent check, once
            # queued and once still waiting for a question to be built.
            lesson = _word(f"word:test:extra{pos}", f"猫{pos}", "ねこ", "猫", abilities=("understanding",))
            then = NOW - timedelta(days=1)
            app.learning_store.enroll(lesson, now=then)
            cid = lesson["id"]
            app.learning_store.advance_instruction(cid, "intro_done", now=then)
            app.learning_store.advance_instruction(cid, "guide_correct", now=then, skip_guide=True)
            if pos == 0:
                app.learning_store.append_questions(build_learning_question(lesson, "vocab_meaning"), now=then)
        _press(app, "记住了")
        if pos < 2:
            assert "learning_done" not in pages()
            assert app.page == "learning_question" and _cs.course_question(app)["target_id"] == cid
    assert pages().count("learning_done") == 1
    assert "已完成 3 / 3 项 · 共答 3 题" in text_of(app.body)
    assert app.store._db.execute("SELECT count(*) FROM learning_event").fetchone()[0] == 4


def test_native_failed_refill_without_a_card_cannot_recurse(path_app, monkeypatch):
    from unittest.mock import Mock
    from kanamemory import study_goal
    app = _native_path(path_app, monkeypatch)
    study_goal.arm(app)
    _enroll_words(app, 1, prefix="new")
    again = Mock(side_effect=lambda **kwargs: study_goal.drained(app))
    monkeypatch.setattr(app, "continue_study_path", again)
    assert study_goal.drained(app)
    assert again.call_count == 1 and not study_goal.drained(app)


@pytest.mark.parametrize("branch", ["done", "wait", "round"])
def test_native_drained_plan_without_a_final_rating_reopens_selected_work(path_app, monkeypatch, branch):
    from kanamemory import continue_runtime, course_runtime, study_goal
    from kanamemory.course_line.model import Done, Wait
    from kanamemory.next_step.model import RoundEnd

    app = _native_path(path_app, monkeypatch)
    practice_round.begin(app.store)
    practice_round.seal(app.store)
    goal = app.store._study_goal = study_goal.Goal(frozenset({("old", "reading"), ("paused", "reading")}))
    goal.complete(dict(id="q1", target_id="old", ability="reading"))
    item = _enroll_words(app, 1, prefix="just-arrived")[0]
    pages = _capture_pages(app, monkeypatch)
    if branch == "round":
        practice_round.mark_finished(app.store)
        continue_runtime.perform(app, RoundEnd())
    else:
        step = Done() if branch == "done" else Wait((NOW + timedelta(seconds=35)).isoformat())
        course_runtime.perform_course(app, step)
    assert pages() == ["learning_intro"] and item["title"] in text_of(app.body)
    assert app.store._db.execute("SELECT count(*) FROM learning_event").fetchone()[0] == 0


@pytest.mark.parametrize("restriction", ["outside", "excluded", "extra", "leave"])
def test_native_refill_respects_user_scope_and_exit(path_app, monkeypatch, restriction):
    from kanamemory import study_goal
    from kanamemory.arrangement.rules.review_filter import ServeFilter

    app = _native_path(path_app, monkeypatch)
    study_goal.arm(app)
    cid = _enroll_words(app, 1, prefix="restricted")[0]["id"]
    scopes = {"outside": ServeFilter(only=frozenset({"elsewhere"})),
              "excluded": ServeFilter(excluded=frozenset({cid})),
              "extra": ServeFilter(learned=frozenset({cid})), "leave": None}
    if restriction == "leave":
        app.show_home()
    pages = _capture_pages(app, monkeypatch)
    with app.study_arrangement().serving(scopes[restriction]):
        assert not study_goal.drained(app)
    assert not pages()


def test_completed_tasks_merge_guide_rating_and_keep_elapsed_out_of_shares(path_app, monkeypatch):
    from kanamemory.arrangement.model import Unit

    app = _setup_path_app(path_app, monkeypatch)
    source = app.study_arrangement().events
    _early_words(app, 1, first_at=NOW, prefix="completed")
    for offset in (0, 120, 901, 1801):
        tasks = source.task_events(NOW + timedelta(seconds=offset))
        assert [t.unit for t in tasks] == [Unit.NEW]
    assert len(source.clock_events(NOW)) == 2


def test_current_word_with_new_direction_cannot_take_opening_or_another_new_credit(path_app, monkeypatch):
    from kanamemory.arrangement.model import Orientation, Unit
    app = _setup_path_app(path_app, monkeypatch)
    arrangement = app.study_arrangement()
    arrangement.choose_orientation(Orientation.BREADTH)
    word = _early_words(app, 1, first_at=NOW - timedelta(days=2), prefix="known", reserve_reading=True)[0]
    app.learning_store.enroll([word], now=NOW, selected_abilities={word["id"]: ["reading"]})
    assert app.learning_store.get_unit(word["id"], "reading")["review_count"] == 0
    fresh = _enroll_words(app, 1, prefix="fresh")[0]
    app.continue_study_path()
    assert app.page == "learning_intro" and fresh["title"] in text_of(app.body)
    assert [t.unit for t in arrangement.events.task_events(NOW)] == [Unit.NEW]


def test_two_short_days_lower_automatic_intake_on_main_route(path_app, monkeypatch):
    from kanamemory.adaptive_word_intake import recent_limit

    app = _setup_path_app(path_app, monkeypatch)
    for days in (2, 1):
        past = _early_words(app, 1, first_at=NOW - timedelta(days=days), prefix=f"pace-{days}")[0]
        app.learning_store.set_suspended(past["id"], "understanding", True)
    assert recent_limit(app.store, NOW) == 1
    _early_words(app, 1, first_at=NOW - timedelta(minutes=5), prefix="in-progress")
    fresh = _enroll_words(app, 1, prefix="pace-intro")[0]
    app.continue_study_path()
    assert app.page == "learning_wait"
    assert not app.learning_store.get_item(fresh["id"])["checkpoint"].get("instruction_exposed_at_utc")
    _press(app, "先学一个新词")
    assert app.page == "learning_intro" and fresh["title"] in text_of(app.body)


@pytest.mark.parametrize("days", [3, 5])
def test_first_and_spaced_word_checks_alternate_with_due_work(path_app, monkeypatch, days):
    from kanamemory.adaptive_word_intake import first_checks

    app = _setup_path_app(path_app, monkeypatch)
    learning = app.learning_store
    earlier = NOW - timedelta(days=days)
    rated = _early_words(app, 1, first_at=earlier, prefix="spaced", graduation=4)[0]
    next_q = build_learning_question(rated, "vocab_meaning", variant=0)
    next_q["id"] = rated["id"] + ":second"
    learning.append_questions(next_q, now=earlier)
    app._test_clock[0] = earlier
    new = _enroll_words(app, 1, prefix="first", abilities=("reading",))[0]
    learning.advance_instruction(new["id"], "intro_done", now=earlier)
    learning.advance_instruction(new["id"], "guide_correct", now=earlier, skip_guide=True)
    app._test_clock[0] = NOW
    first = learning.get_unit(new["id"], "reading")["unit_id"]
    spaced = learning.get_unit(rated["id"], "understanding")["unit_id"]
    assert not first_checks(app.store, NOW)
    _early_words(app, 1, first_at=NOW, prefix="one")
    assert first_checks(app.store, NOW) == (first,)
    assert not first_checks(app.store, NOW, skipped=(new["id"],))
    assert not first_checks(app.store, NOW, scope={rated["id"]})
    _early_words(app, 2, first_at=NOW, prefix="rest")
    assert first_checks(app.store, NOW) == (first,)
    assert not first_checks(app.store, NOW, skipped=(new["id"],))
    _early_words(app, 1, first_at=NOW, prefix="last")
    units = first_checks(app.store, NOW)
    assert units == ((spaced, first) if days == 3 else (first, spaced))
    before = learning.get_unit(rated["id"], "understanding")["due_at_utc"]
    head = learning.current(WORD_KINDS, now=NOW, first_checks=units)
    assert head["question"]["target_id"] == (rated if days == 3 else new)["id"]
    assert learning.get_unit(rated["id"], "understanding")["due_at_utc"] == before
    learning.set_suspended(rated["id"], "understanding", True)
    assert first_checks(app.store, NOW) == (first,)


def test_unseen_use_can_borrow_a_free_check_after_a_week(path_app, monkeypatch):
    from kanamemory.adaptive_word_intake import first_checks

    app = _setup_path_app(path_app, monkeypatch)
    learning = app.learning_store
    at = NOW - timedelta(days=8)
    app._test_clock[0] = at
    word = _enroll_words(app, 1, prefix="older", abilities=("understanding", "use"))[0]
    cid = word["id"]
    learning.advance_instruction(cid, "intro_done", now=at)
    learning.advance_instruction(cid, "guide_correct", now=at, skip_guide=True)
    qid = f"{cid}:understanding:init"
    when = at + timedelta(minutes=20)
    learning.submit(qid, learning.get_question(qid)["answer"], True, now=when)
    learning.finalize(qid, 4, now=when)
    assert not first_checks(app.store, when)
    app._test_clock[0] = NOW
    _early_words(app, 1, first_at=NOW, prefix="current")
    unit = learning.get_unit(cid, "use")
    assert first_checks(app.store, NOW) == (unit["unit_id"],)
    assert not first_checks(app.store, NOW, skipped=(cid,))
    assert not list(app.store.teaching_queries.waiting_word_checks(NOW))
    _early_words(app, 1, first_at=NOW, prefix="second")
    assert first_checks(app.store, NOW) == (unit["unit_id"],)
    _early_words(app, 1, first_at=NOW, prefix="third")
    assert first_checks(app.store, NOW) == (unit["unit_id"],)
    assert not first_checks(app.store, NOW, focus="support")
    _early_words(app, 2, first_at=NOW, prefix="last-two")
    assert first_checks(app.store, NOW) == (unit["unit_id"],)
    assert not first_checks(app.store, NOW, focus="persistent")
    learning.set_suspended(cid, "use", True)
    assert not first_checks(app.store, NOW)


def test_intake_falls_back_to_fresh_lesson_if_formal_steps_wait_too_long(path_app, monkeypatch):
    from kanamemory.adaptive_word_intake import SETTING

    app = _setup_path_app(path_app, monkeypatch)
    _early_words(app, 3, first_at=NOW - timedelta(minutes=1), prefix="wait-too-long")
    fresh = _enroll_words(app, 1, prefix="fallback-unopened")[0]
    app.store.set_setting(SETTING, "short")
    app.continue_study_path()
    assert app.page == "learning_intro" and fresh["title"] in text_of(app.body)


@pytest.mark.parametrize("new_review_due", [False, True])
def test_intake_wait_button_rechecks_work_and_only_bypasses_one_introduction(path_app, monkeypatch, new_review_due):
    from kanamemory.adaptive_word_intake import SETTING

    app = _setup_path_app(path_app, monkeypatch)
    early = _early_words(app, 2, first_at=NOW - timedelta(minutes=9), prefix="wait-button")
    fresh = _enroll_words(app, 2, prefix="after-wait")
    app.store.set_setting(SETTING, "short")
    app.continue_study_path()
    assert app.page == "learning_wait" and "已有内容快可以练了" == app.title
    assert "先学一个新词" in _captions(app)
    assert "新词穿插 · 时间紧" in text_of(app.body) and "2 个新词正在初学" in text_of(app.body)
    assert "只对这次生效" in text_of(app.body)
    if new_review_due:
        app._test_clock[0] += timedelta(minutes=1, seconds=1)
    button = _press(app, "先学一个新词")
    if new_review_due:
        assert app.page == "learning_question"
        assert _cs.course_question(app)["target_id"] in {word["id"] for word in early}
    else:
        assert app.page == "learning_intro" and fresh[0]["title"] in text_of(app.body)
        button.on_press(button)     # the old page's callback cannot dispatch another lesson
        assert app.page == "learning_intro" and fresh[0]["title"] in text_of(app.body)
        assert not app.learning_store.get_item(fresh[1]["id"])["checkpoint"].get("instruction_exposed_at_utc")
    assert app.store.get_setting(SETTING) == "short"


@pytest.mark.parametrize("kana_seconds", [0, 17, 100])
def test_intake_wait_respects_ready_and_earlier_kana(path_app, monkeypatch, kana_seconds):
    from kanamemory.adaptive_word_intake import SETTING
    from support.study_path_runtime_support import source_question

    app = _setup_path_app(path_app, monkeypatch)
    _early_words(app, 2, first_at=NOW - timedelta(minutes=9), prefix="wait-mixed")
    fresh = _enroll_words(app, 1, prefix="mixed-fresh")[0]
    app.store.set_setting(SETTING, "short")
    question = source_question(app, "あ", "kana_choice")
    if kana_seconds:
        question.metadata["not_before_utc"] = (NOW + timedelta(seconds=kana_seconds)).isoformat()
    sid = app.store.start_session([question], now=NOW)
    app.store.save_session_progress(sid, 0, state={})
    app.continue_study_path()
    if kana_seconds:
        assert app.page == "learning_wait" and "到点自动继续" in text_of(app.body)
        due = NOW + timedelta(seconds=min(kana_seconds, 60))
        assert datetime.fromisoformat(app._learning_wait_due) == due
        app._test_clock[0] = due + timedelta(seconds=1)
        app.check_learning_wait()
    if kana_seconds < 60:
        assert app.page in {"question", "kana_intro"}
    else:
        assert app.page == "learning_question"
    assert not app.learning_store.get_item(fresh["id"])["checkpoint"].get("instruction_exposed_at_utc")


@pytest.mark.parametrize("due", [False, True])
def test_intake_wait_can_choose_learned_only_without_changing_intake(path_app, monkeypatch, due):
    from kanamemory.adaptive_word_intake import SETTING, setting
    from kanamemory.app import KanaMemory
    from kanamemory.arrangement.display import EXTRA_ENTRY
    from kanamemory.extra_practice_runtime import end_extra_practice
    from kanamemory.study_path_runtime import StudyPathRuntimeMixin

    app = _setup_path_app(path_app, monkeypatch)
    early = _early_words(app, 2, first_at=NOW - timedelta(minutes=9), prefix="extra-wait")
    app.show_practice_deck = KanaMemory.show_practice_deck.__get__(app)
    fresh = _enroll_words(app, 1, prefix="extra-unopened")[0]
    app.store.set_setting(SETTING, "short")
    app.continue_study_path()
    assert app.page == "learning_wait" and EXTRA_ENTRY in _captions(app)
    monkeypatch.setattr(app.study_path_service(), "next_reference_entry", lambda: {"id": "ref:extra-ignored"})
    if due:
        app._test_clock[0] += timedelta(minutes=2)
    wait = _press(app, EXTRA_ENTRY)
    assert app.page == "extra_intro" and "这轮不学新内容" in text_of(app.body)
    assert ("照常评分" in text_of(app.body)) is due
    assert "24 小时" in text_of(app.body)
    arrangement = StudyPathRuntimeMixin.study_arrangement(app)
    old = list(_buttons(app.body))
    start = next(w for w in old if w.text.startswith("全部"))
    token = app._page_token
    app._leave_confirmation_active = True
    for btn in [*old, wait]:
        btn.on_press(btn)
    assert app._page_token == token and not arrangement.extra.active
    app._leave_confirmation_active = False
    start.on_press(start)
    assert arrangement.extra.active
    serve = arrangement.review_filter.current(app._test_clock[0])
    assert serve.learned_only and serve.allows(early[0]["id"]) and not serve.allows(fresh["id"])
    assert not app.learning_store.get_item(fresh["id"])["checkpoint"].get("instruction_exposed_at_utc")
    assert app.page == ("learning_question" if due else "practice_deck")
    token = app._page_token
    for btn in [*old, wait]:
        btn.on_press(btn)
    assert app._page_token == token and arrangement.extra.active
    end_extra_practice(app)
    assert not arrangement.review_filter.in_extra and setting(app.store) == "short"


def test_ungraded_pass_keeps_the_pending_question_and_does_not_start_extra_mode(path_app, monkeypatch):
    from kanamemory.app import KanaMemory
    from kanamemory.arrangement.display import EXTRA_ENTRY
    from kanamemory.study_path_runtime import StudyPathRuntimeMixin

    app = _setup_path_app(path_app, monkeypatch)
    words = _early_words(app, 2, first_at=NOW - timedelta(minutes=9), prefix="only-practice")
    _enroll_words(app, 1, prefix="fresh")
    from kanamemory.adaptive_word_intake import SETTING
    app.store.set_setting(SETTING, "short")
    app.continue_study_path()
    _press(app, EXTRA_ENTRY)
    arrangement = StudyPathRuntimeMixin.study_arrangement(app)
    caption = "只练未到期的题 · 最多 4 题，不评分"
    original = KanaMemory.show_practice_deck.__get__(app)
    shown = []

    def show(deck, **options):
        shown.append(deck)
        return original(deck, **options)

    def formal_state():
        return [list(map(tuple, app.store._db.execute("SELECT * FROM " + table + " ORDER BY rowid")))
                for table in ("learning_event", "learning_unit", "learning_question")]

    app.show_practice_deck = show
    before = formal_state()
    old = _press(app, caption)
    assert app.page == "practice_deck" and "答错也不改变复习日期" in text_of(app.body)
    old.on_press(old)
    assert len(shown) == 1
    assert not arrangement.extra.active and not arrangement.review_filter.in_extra
    _press(app, "返回加练")
    assert app.page == "extra_intro" and formal_state() == before
    old.on_press(old)
    assert len(shown) == 1
    _press(app, caption)
    deck = shown[-1]
    target = deck.current.item.ref.content_id
    assert target in {word["id"] for word in words}
    reveal = _press(app, "不会，看答案")
    assert "这次没答对" in text_of(app.body)
    reveal.on_press(reveal)
    with pytest.raises(ValueError):
        deck.answer("", NOW, revealed=True)
    assert formal_state() == before
    records = app.store._db.execute(
        "SELECT target_id, role, eligible, assisted FROM learning_evidence WHERE event_id LIKE 'practice:%'").fetchall()
    assert list(map(tuple, records)) == [(target, "exposure", 0, 1)]
    assert app.learning_store.get_unit(target, "understanding")["review_count"] == 1
    _press(app, "下一题")
    assert deck.current.item.ref.content_id != target
    _press(app, deck.current.question["answer"])
    _press(app, "查看小结")
    assert "练习 2 题 · 答对 1 题" in text_of(app.body)
    _press(app, "完成")
    assert app.page == "extra_intro" and not arrangement.extra.active
    assert formal_state() == before
    assert app.store._db.execute(
        "SELECT COUNT(*) FROM learning_evidence WHERE event_id LIKE 'practice:ungraded:%' AND eligible=0"
    ).fetchone()[0] == 2


def test_ungraded_pass_rechecks_expired_choice_without_starting_formal_work(path_app, monkeypatch):
    from kanamemory.extra_practice_runtime import ExtraPracticeFlow
    app = _setup_path_app(path_app, monkeypatch)
    _early_words(app, 1, first_at=NOW - timedelta(minutes=9), prefix="only-expired")
    alerts = []
    monkeypatch.setattr(app, "alert", alerts.append)
    flow = ExtraPracticeFlow(app)
    flow.enter()
    app._test_clock[0] += timedelta(minutes=2)
    caption = "只练未到期的题 · 最多 4 题，不评分"
    _press(app, caption)
    assert app.page == "extra_intro" and caption not in _captions(app)
    assert not flow.session.active and "没有可补练" in alerts[-1]


def test_missing_focus_cannot_expand_extra_to_everything(path_app, monkeypatch):
    from kanamemory.extra_practice_runtime import ExtraPracticeFlow, Part
    from kanamemory.study_path_runtime import StudyPathRuntimeMixin

    app = _setup_path_app(path_app, monkeypatch)
    _early_words(app, 1, first_at=NOW - timedelta(days=1), prefix="stale-focus")
    arrangement = StudyPathRuntimeMixin.study_arrangement(app)
    assert arrangement.extra_parts.members(Part.SCOPE, NOW) is None
    alerts = []
    monkeypatch.setattr(app, "alert", alerts.append)
    ExtraPracticeFlow(app).start(Part.SCOPE)
    assert app.page == "extra_intro" and "范围" in alerts[-1]
    assert not arrangement.extra.active and not arrangement.review_filter.in_extra


def test_native_focus_tilts_are_preferences_and_keep_persisted_weights(path_app, monkeypatch):
    from kanamemory.arrangement.model import Orientation, Tilt, Unit, Usage
    from kanamemory.arrangement.rules.shares import choose_unit, weights_for
    from kanamemory.arrangement.ui.focus_part import FocusPart
    from kanamemory.study_path_runtime import StudyPathRuntimeMixin

    app = _setup_path_app(path_app, monkeypatch)
    arrangement = StudyPathRuntimeMixin.study_arrangement(app)
    part = FocusPart(arrangement.presenter.focus_model(), Orientation.BREADTH)
    box = part.box()
    assert "加练已学内容" in text_of(box)
    for label, tilt, first, other in (("复习优先 0:100", Tilt.ONLY_REVIEW, Unit.COURSE, Unit.NEW),
                                      ("新内容优先 100:0", Tilt.ONLY_NEW, Unit.NEW, Unit.COURSE)):
        part.tilt.value = label
        arrangement.focus.change(part.picked())
        stored = arrangement.presenter.focus_model()
        assert stored.focus.tilt is tilt
        assert FocusPart(stored, Orientation.BREADTH).tilt.value == label
        weights = weights_for(stored.focus)
        assert choose_unit(Usage(), weights, [first, other]) is first
        assert choose_unit(Usage(), weights, [other]) is other
    part.follow(Orientation.THOROUGH)
    assert "加练已学内容" not in text_of(box)
    assert part.picked().tilt is Tilt.ONLY_NEW


def test_intake_and_extra_page_controls_survive_only_the_original_body_and_store():
    from types import SimpleNamespace
    from kanamemory.extra_practice_runtime import practice_page_guard

    body = object()
    slot = SimpleNamespace(children=[SimpleNamespace(content=body)])
    app = SimpleNamespace(store=object(), page="extra_intro", _page_token=1, content_slot=slot)
    current = practice_page_guard(app, app.page, body)
    app._page_token += 1
    assert current()
    slot.children.clear()
    assert not current()
    slot.children.append(body)
    assert current()
    app.store = object()
    assert not current()


def test_intake_wait_ignores_callbacks_during_exit_and_after_replacement(path_app, monkeypatch):
    from kanamemory.adaptive_word_intake import SETTING

    app = _setup_path_app(path_app, monkeypatch)
    _early_words(app, 2, first_at=NOW - timedelta(minutes=9), prefix="stale-wait")
    _enroll_words(app, 1, prefix="stale-next")
    app.store.set_setting(SETTING, "short")
    app.continue_study_path()
    assert "先学一个新词" in _captions(app)
    buttons = list(_buttons(app.body))
    token = app._page_token
    app._leave_confirmation_active = True
    for button in buttons:
        button.on_press(button)
    assert app._page_token == token
    app._leave_confirmation_active = False
    _press(app, "检查并继续")
    assert app.page == "learning_wait" and app._page_token != token
    token = app._page_token
    for button in buttons:
        button.on_press(button)
    assert app._page_token == token


def test_non_typing_preference_is_independent_reversible_and_ignores_replaced_controls(learning_app, tmp_path):
    from kanamemory import answer_input
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore

    app = learning_app
    app.store.set_setting(answer_input.SETTING, {"system_japanese": True})
    prefs = app._saved_learning_kinds()
    def switch():
        app.show_learning_settings()
        return next(w for w in descendants(app.body) if w.text == "课程练习免键入（试用）")
    old = switch()
    assert not old.value and not app.learning_store.non_typing_only()
    old.value = True
    old.on_change(old)
    current = switch()
    assert current.value and app.learning_store.non_typing_only()
    old.value = False
    old.on_change(old)
    assert app.learning_store.non_typing_only() and answer_input.system_japanese_enabled(app.store)
    assert app._saved_learning_kinds() == prefs
    payload = progress_backup.export_backup(app.store)
    with StudyStore(tmp_path / "course-mode", time_zone="UTC") as restored:
        learning = LearningStore(restored)
        progress_backup.import_backup(restored, payload)
        assert learning.non_typing_only() and answer_input.system_japanese_enabled(restored)
    current.value = False
    current.on_change(current)
    assert not app.learning_store.non_typing_only()
    assert app._saved_learning_kinds() == prefs


def test_changing_one_kind_group_preserves_other_partial_groups_and_ignores_old_pages(learning_app):
    from kanamemory import learning_runtime
    from kanamemory.learning_ui import KIND_GROUPS, KIND_LABELS

    app = learning_app
    all_kinds = [k for group in KIND_GROUPS.values() for k in group]
    assert len(all_kinds) == len(set(all_kinds)) and set(all_kinds) == set(KIND_LABELS)
    initial = {"grammar_meaning", "vocab_reading_choice", "grammar_audio_meaning"}
    learning_runtime.service(app).set_learning_kinds(sorted(initial))
    app.show_learning_settings()
    switches = learning_runtime.group_switches(app)
    assert switches["点选读音与写法"].value and not switches["输入读音与单词"].value
    assert not switches["语法填空（部分需键入）"].value and not switches["语法改写与造句"].value
    order = switches["句子重组"]
    order.value = True
    order.on_change(order)
    assert set(app._saved_learning_kinds()) == initial | {"grammar_reorder"}
    app.show_learning_settings()
    order.value = False
    order.on_change(order)
    assert set(app._saved_learning_kinds()) == initial | {"grammar_reorder"}
    current = learning_runtime.group_switches(app)["句子重组"]
    current.value = False
    current.on_change(current)
    assert set(app._saved_learning_kinds()) == initial
    app.show_settings_hub()
    current.value = True
    current.on_change(current)
    assert set(app._saved_learning_kinds()) == initial


def test_word_listening_is_optional_without_sentence_listening(learning_app):
    from kanamemory import learning_runtime
    from kanamemory.learning_questions import OPT_IN_LISTENING_KINDS, audio_ready_kinds

    app = learning_app
    service = learning_runtime.service(app)
    initial = {"vocab_meaning", "vocab_audio_word"}
    service.set_learning_kinds(sorted(initial))
    app.show_learning_settings()
    first = learning_runtime.group_switches(app)
    assert first["听词选词"].value
    assert not any(first[name].value for name in ("听词辨义", "听句辨义", "短句听力"))
    word = first["听词辨义"]
    word.value = True
    word.on_change(word)
    app.show_learning_settings()
    enabled = set(app._saved_learning_kinds())
    assert enabled == initial | {"vocab_audio_meaning"}
    assert set(audio_ready_kinds(enabled, False)) == {"vocab_meaning"}
    assert set(app._saved_learning_kinds()) == enabled
    again = learning_runtime.group_switches(app)
    assert again["听词辨义"].value and not again["听句辨义"].value
    word.value = False
    word.on_change(word)
    assert set(app._saved_learning_kinds()) == enabled
    service.set_learning_kinds(sorted(initial | set(OPT_IN_LISTENING_KINDS)))
    app.show_learning_settings()
    old_group = learning_runtime.group_switches(app)
    assert all(old_group[name].value for name in ("听词辨义", "听句辨义", "短句听力"))
    short = old_group["短句听力"]
    short.value = False
    short.on_change(short)
    assert set(app._saved_learning_kinds()) == enabled | {"grammar_audio_meaning"}


def test_grammar_recommendation_switch_roundtrips_without_changing_review_settings(learning_app, tmp_path):
    from kanamemory.arrangement.model import Focus, LineTilt, Tilt
    from kanamemory.arrangement.services.preferences import ArrangementPreferences
    from kanamemory.arrangement.settings import GRAMMAR_FIRST_KEY
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore

    app = learning_app
    prefs = ArrangementPreferences(app.store)
    focus = Focus(Tilt.REVIEW, lines=LineTilt.WORDS)
    prefs.set_focus(focus)
    app.show_learning_settings()
    switch = next(w for w in descendants(app.body) if w.text == "新学优先推荐语法（试用）")
    assert switch.value is False and app.store.get_setting(GRAMMAR_FIRST_KEY) is None
    switch.value = True
    switch.on_change(switch)
    assert prefs.grammar_first() and prefs.focus() == focus
    payload = progress_backup.export_backup(app.store)
    with StudyStore(tmp_path / "grammar-first", time_zone="UTC") as target:
        LearningStore(target)
        progress_backup.import_backup(target, payload)
        restored = ArrangementPreferences(target)
        assert restored.grammar_first() and restored.focus() == focus
    switch.value = False
    switch.on_change(switch)
    assert not prefs.grammar_first() and prefs.focus() == focus


def test_temporary_short_intake_does_not_change_defaults_or_follow_a_new_round(learning_app):
    from kanamemory.adaptive_word_intake import SETTING, setting

    app = learning_app
    practice_round.enable(app.store)
    app.store.set_setting(SETTING, "normal")
    app.show_learning_settings()
    start, cancel = "仅本轮用「时间紧」", "本轮恢复上方设置"
    assert start not in _captions(app)
    first = practice_round.begin(app.store)
    app.show_learning_settings()
    before = app.store.read_revision()
    stale = _press(app, start)
    assert cancel in _captions(app) and first.short_intake
    assert setting(app.store) == "normal" and "下一轮恢复" in text_of(app.body)
    _press(app, cancel)
    stale.on_press(stale)
    assert not first.short_intake and start in _captions(app)
    _press(app, start)
    app.show_learning_settings()
    assert cancel in _captions(app) and app.store.read_revision() == before
    old = next(w for w in _buttons(app.body) if w.text == cancel)
    practice_round.mark_finished(app.store)
    assert practice_round.current_intake_override(app.store) is None
    second = practice_round.begin(app.store, restart_finished=True)
    assert not second.short_intake and second.run_id != first.run_id
    assert practice_round.set_short_intake(app.store, (second.run_id, False), True)
    old.on_press(old)
    assert second.short_intake and setting(app.store) == "normal"
    assert not practice_round.set_short_intake(app.store, (second.run_id, False), False)


@pytest.mark.parametrize("restore", [True, False])
def test_round_intake_override_drives_the_real_dispatch_only_while_enabled(path_app, monkeypatch, restore):
    from kanamemory.adaptive_word_intake import SETTING

    app = _setup_path_app(path_app, monkeypatch)
    _early_words(app, 2, first_at=NOW - timedelta(minutes=9), prefix="local-budget")
    fresh = _enroll_words(app, 1, prefix="one-more")[0]
    app.store.set_setting(SETTING, "off")
    practice_round.begin(app.store)
    local = practice_round.current_intake_override(app.store)
    assert practice_round.set_short_intake(app.store, local, True)
    if restore:
        assert practice_round.set_short_intake(app.store, (local[0], True), False)
    app.continue_study_path()
    if restore:
        assert app.page == "learning_intro" and fresh["title"] in text_of(app.body)
    else:
        assert app.page == "learning_wait" and "新词穿插 · 时间紧" in text_of(app.body)
        assert not app.learning_store.get_item(fresh["id"])["checkpoint"].get("instruction_exposed_at_utc")
    assert app.store.get_setting(SETTING) == "off"


def test_word_intake_picker_is_explicit_and_recognizes_a_short_study_budget(learning_app, tmp_path):
    from kanamemory.adaptive_word_intake import SETTING, setting
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore

    app = learning_app
    labels = learning_display.WORD_INTAKE_CHOICES
    app.show_learning_settings()
    selector = next(w for w in descendants(app.body) if w.items == list(labels.values()))
    assert selector.value == labels["normal"]
    selector.value = labels["short"]
    selector.on_change(selector)
    assert setting(app.store) == "short"
    payload = progress_backup.export_backup(app.store)
    with StudyStore(tmp_path / "intake-settings-backup", time_zone="UTC") as target:
        LearningStore(target)
        progress_backup.import_backup(target, payload)
        assert setting(target) == "short"
    selector.value = labels["off"]
    selector.on_change(selector)
    assert app.store.get_setting(SETTING) == "off"


def test_intake_slot_counts_existing_learning_without_holding_graduated_words(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    learning = _early_words(app, 1, first_at=NOW - timedelta(minutes=5), prefix="in-learning")[0]
    _early_words(app, 1, first_at=NOW - timedelta(minutes=5), prefix="already-graduated", graduation=4)
    _early_words(app, 1, first_at=NOW - timedelta(days=2), prefix="old-in-learning")
    reader = app.store.teaching_queries.active_intake_words
    since = NOW - timedelta(days=1)
    assert list(reader(since, NOW, ["vocab_meaning"], enabled_abilities=("understanding",))) == [learning["id"]]
    assert list(reader(since, NOW, ["vocab_reading"], enabled_abilities=("reading",))) == []


@pytest.mark.parametrize("only_in_scope", [False, True])
def test_native_intake_does_not_charge_words_outside_focus(path_app, monkeypatch, only_in_scope):
    from kanamemory.adaptive_word_intake import SETTING
    from kanamemory.arrangement.model import Focus, FocusScope

    app = _setup_path_app(path_app, monkeypatch)
    outside = _early_words(app, 3, first_at=NOW - timedelta(minutes=9), prefix="outside")
    fresh = _enroll_words(app, 1, prefix="inside")[0]
    route_id = app.study_path_service().create_personal_route("重点范围", [fresh["id"]])
    arrangement = app.study_arrangement()
    arrangement.preferences.set_focus(Focus(scope=FocusScope("route", route_id)))
    arrangement.review_filter.set_only(only_in_scope)
    assert fresh["id"] in arrangement.scope_contents()
    assert not {word["id"] for word in outside} & arrangement.scope_contents()
    app.store.set_setting(SETTING, "short")
    app.continue_study_path()
    assert app.page == "learning_intro" and fresh["title"] in text_of(app.body)


def test_a_recent_hard_word_can_hold_a_short_intake_until_review_or_manual_override(path_app, monkeypatch):
    from kanamemory.adaptive_word_intake import SETTING

    app = _setup_path_app(path_app, monkeypatch)
    hard = _early_words(app, 1, first_at=NOW - timedelta(minutes=5), prefix="active-hard", graduation=2)[0]
    fresh = _enroll_words(app, 1, prefix="new-after-hard")[0]
    app.store.set_setting(SETTING, "short")
    unit = app.learning_store.get_unit(hard["id"], "understanding")
    app.continue_study_path()
    assert app.page == "learning_wait"
    assert "1 个新词正在初学" in text_of(app.body) and "有些困难" in text_of(app.body)
    assert not app.learning_store.get_item(fresh["id"])["checkpoint"].get("instruction_exposed_at_utc")
    _press(app, "先学一个新词")
    assert app.page == "learning_intro" and fresh["title"] in text_of(app.body)
    assert app.learning_store.get_unit(hard["id"], "understanding") == unit
    assert app.store.get_setting(SETTING) == "short"


def test_intake_pressure_uses_latest_finalized_rating_of_active_ability_only(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    first = NOW - timedelta(minutes=20)
    word = _early_words(app, 1, first_at=first, prefix="intake-hard", graduation=2)[0]
    cid = word["id"]
    read = app.store.teaching_queries.difficult_intake_words
    since = NOW - timedelta(days=1)

    def difficult(*, enabled=("understanding",), members=(cid,), start=since, end=NOW):
        return list(read(members, start, end, enabled_abilities=enabled))

    assert difficult() == [cid]
    assert not difficult(enabled=("reading",)) and not difficult(members=())
    assert not difficult(start=NOW - timedelta(minutes=5)) and not difficult(end=first - timedelta(minutes=1))
    learning = app.learning_store
    learning.set_suspended(cid, "understanding", True)
    assert not difficult()
    learning.set_suspended(cid, "understanding", False)
    assert difficult() == [cid]
    second = build_learning_question(word, "vocab_meaning", variant=0)
    second["id"] = cid + ":later"
    learning.append_questions(second, now=NOW)
    learning.submit(second["id"], second["answer"], True, now=NOW)
    assert difficult() == [cid]
    learning.finalize(second["id"], 3, now=NOW)
    assert not difficult()
    assert difficult(end=NOW - timedelta(minutes=1)) == [cid]
    from kanamemory.learning_evidence import LearningEvidenceStore
    evidence = LearningEvidenceStore(app.store)
    for qid, expected in ((second["id"], [cid]), (cid + ":first", [])):
        event_id = app.store._db.execute("SELECT event_id FROM learning_event WHERE question_id=?",
                                         (qid,)).fetchone()[0]
        assert evidence.retract("course:" + event_id, "withdrawn test evidence", now=NOW)
        assert difficult() == expected


def test_intake_does_not_charge_an_unavailable_difficult_direction(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    word, = _early_words(app, 1, first_at=NOW - timedelta(minutes=20), prefix="blocked-hard", graduation=2)
    cid = word["id"]
    def pressure(kind):
        return list(app.store.teaching_queries.difficult_intake_words(
            (cid,), NOW - timedelta(days=1), NOW, enabled_abilities=("understanding",), enabled_kinds=(kind,)))
    assert pressure("vocab_meaning") == [cid]
    pending = build_learning_question(word, "vocab_meaning", variant=0)
    pending["id"] = cid + ":pending"
    app.learning_store.append_questions(pending, now=NOW)
    assert not pressure("reading_comprehension")
    assert pressure("vocab_meaning") == [cid]
    unit = app.learning_store.get_unit(cid, "understanding")
    app.store.set_setting("retention_reservation_v1:" + unit["unit_id"], {"synthetic": True}, _allow_reserved=True)
    assert not pressure("vocab_meaning")


@pytest.mark.parametrize("mode", ["text", "typing", "free_text", "legacy", "choice", None, "awaiting"])
def test_intake_ignores_only_pending_controls_paused_by_non_typing(path_app, monkeypatch, mode):
    from kanamemory.adaptive_word_intake import SETTING
    from kanamemory.answer_input import COURSE_NON_TYPING
    from kanamemory.continue_runtime import _intake_preference

    app = _setup_path_app(path_app, monkeypatch)
    app.store.set_setting(SETTING, "short")
    practice_round.begin(app.store)
    learning = app.learning_store
    cid = "word:intake-assessment"
    word = _word(cid, "試験", "しけん", "考试", abilities=("use", "understanding"))
    first_at = NOW - timedelta(minutes=30)
    start = first_at - timedelta(minutes=20)
    learning.enroll(word, now=start)
    learning.advance_instruction(cid, "intro_done", now=start)
    learning.advance_instruction(cid, "guide_correct", now=start, skip_guide=True)
    first = build_learning_question(word, "vocab_usage", variant=0)
    learning.append_questions(first, now=start)
    learning.submit(first["id"], first["answer"], True, now=first_at)
    learning.finalize(first["id"], 2, now=first_at)
    pending = dict(first, id="pending-intake", question_id="pending-intake")
    learning.append_questions(pending, now=NOW)
    if mode == "awaiting":
        learning.submit(pending["id"], pending["answer"], True, now=NOW)
    else:
        learning.save_draft(pending["id"], {"answer": "し"})
        # Old snapshots can have only response. New ones prefer input_mode.
        if mode == "legacy":
            pending.pop("input_mode")
            pending["response"] = "typing"
        else:
            pending.update(input_mode=mode, response="text" if mode in ("choice", None) else "choice")
        app.store._db.execute("UPDATE learning_question SET snapshot_json=? WHERE question_id=?",
                              (json.dumps(pending), pending["id"]))
    before = learning.get_question(pending["id"]), learning.history()

    def pressure(enabled):
        app.store.set_setting(COURSE_NON_TYPING, enabled)
        available = {row["question_id"] for row in learning.dispatch_pending()}
        assert (pending["id"] in available) == (not enabled or mode in ("choice", None, "awaiting"))
        intake = _intake_preference(app, NOW, None, serve=None, scope=None, skipped=set(),
                                    current=None, normal_kana=None, availability=None)
        return set(intake.active), set(intake.difficult_words((cid,)))

    both = ({cid}, {cid})
    assert pressure(False) == both
    assert pressure(True) == (both if mode in ("choice", None, "awaiting") else (set(), set()))
    assert pressure(False) == both
    assert (learning.get_question(pending["id"]), learning.history()) == before
    if mode == "text":
        # A second active direction can keep the word, without an extra hard slot for the paused one.
        meaning = build_learning_question(word, "vocab_meaning", variant=0)
        learning.append_questions(meaning, now=NOW)
        learning.submit(meaning["id"], meaning["answer"], True, now=NOW)
        learning.finalize(meaning["id"], 3, now=NOW)
        assert pressure(True) == ({cid}, set())


def test_intake_rechecks_each_rated_direction_after_catalogue_replacement(path_app, monkeypatch):
    from kanamemory import learning_content
    from kanamemory.adaptive_word_intake import SETTING
    from kanamemory.continue_runtime import _intake_preference

    app = _setup_path_app(path_app, monkeypatch)
    app.store.set_setting(SETTING, "short")
    practice_round.begin(app.store)
    learning = app.learning_store
    cid = "word:replaced-intake"
    word = _word(cid, "試験", "しけん", "考试", abilities=("use", "understanding"))
    start = NOW - timedelta(minutes=30)
    learning.enroll(word, now=start)
    learning.advance_instruction(cid, "intro_done", now=start)
    learning.advance_instruction(cid, "guide_correct", now=start, skip_guide=True)
    first_at = NOW - timedelta(minutes=5)
    for kind, rating, at in (("vocab_usage", 2, first_at), ("vocab_meaning", 3, NOW)):
        question = build_learning_question(word, kind, variant=0)
        learning.append_questions(question, now=at)
        learning.submit(question["id"], question["answer"], True, now=at)
        learning.finalize(question["id"], rating, now=at)
    history = learning.history()
    original = learning_content.catalogue_abilities

    def counts(abilities):
        monkeypatch.setattr(learning_content, "catalogue_abilities",
                            lambda key: abilities if key == cid else original(key))
        intake = _intake_preference(app, NOW, None, serve=None, scope=None, skipped=set(),
                                    current=None, normal_kana=None, availability=None)
        return tuple(intake.active), tuple(intake.difficult_words((cid,)))

    assert counts(None) == ((cid,), (cid,))
    assert counts(("meaning",)) == ((cid,), ())
    assert counts(()) == ((), ())
    assert counts(("usage",)) == ((cid,), (cid,))
    assert counts(("use", "understanding")) == ((cid,), (cid,))
    assert learning.history() == history


def test_intake_counts_difficult_words_once_within_scope_and_honors_explicit_starts():
    from kanamemory.adaptive_word_intake import Intake, IntakeHistory, NORMAL

    calls = []
    manual = set()
    active = ["a", "b", "outside"]
    scope = frozenset({"a", "b", "fresh"})
    head = {"type": "instruction", "content": {"id": "fresh", "family": "word", "stage": "intro"}}

    def intake(hard):
        def read(words):
            calls.append(set(words))
            return hard
        return Intake(NORMAL, NOW, scope, lambda: active, lambda: manual, IntakeHistory(), (), 0,
                      difficult_words=read)

    assert not intake(["a", "a", "outside"]).prefers_existing(head)
    assert calls == [{"a", "b"}]
    both = intake(["a", "b"])
    assert both.prefers_existing(head) and both.difficult_count == 2
    assert both.active_count == 2 and not both.due_first
    assert both.prefers_existing(head) and len(calls) == 2
    manual.add("fresh")
    assert not both.prefers_existing({"type": "waiting"})
    assert not both.active_count and not both.difficult_count and not both.due_first
    assert not intake(["a", "b"]).prefers_existing(head)
    manual.clear()
    active.remove("b")
    assert not intake(["a"]).prefers_existing(head)
    assert len(calls) == 2


def test_intake_protects_due_reviews_for_one_turn_without_starving_new_words():
    from kanamemory.adaptive_word_intake import Intake, IntakeHistory, NORMAL, SHORT

    active = ["active"]                       # scoped active work is counted by word
    head = {"type": "instruction", "content": {"id": "word", "family": "word", "stage": "intro"}}
    history = IntakeHistory()
    pressure = (("old", (3, (NOW - timedelta(days=2)).timestamp())),)
    intake = Intake(NORMAL, NOW, None, lambda: active, frozenset, history, pressure, 0)
    assert intake.hold_protected_word(head)
    assert intake.due_first and intake.active_count == 1
    assert intake.hold_protected_word(head)    # repeat reads of the same turn agree
    next_turn = Intake(NORMAL, NOW, None, lambda: active, frozenset, history, pressure, 0)
    assert not next_turn.hold_protected_word(head)
    recent = (("old", (3, NOW.timestamp())),)
    assert not Intake(NORMAL, NOW, None, lambda: active, frozenset, IntakeHistory(), recent, 0).prefers_existing(head)
    isolated = Intake(SHORT, NOW, frozenset({"word"}), lambda: [*active, "old"], frozenset,
                      IntakeHistory(), recent, 0)
    assert not isolated.prefers_existing(head)
    history.answered("other")
    history.taught(head["content"])
    assert history.last_word == "word"
    mixed = {"type": "instruction", "content": {"id": "different", "family": "word", "stage": "intro"}}
    assert Intake(NORMAL, NOW, None, frozenset, frozenset, history, recent, 0).prefers_existing(mixed)
    history.answered("old")
    assert not Intake(NORMAL, NOW, None, frozenset, frozenset, history, recent, 0).prefers_existing(mixed)


# --- Item 1: Sealed-round timely re-entry ------------------------------------------------------------

def test_early_word_switch_only_borrows_an_equivalent_due_step():
    from kanamemory.adaptive_word_intake import Intake, IntakeHistory, NORMAL

    def head(cid):
        return dict(type="question", dispatch_priority=(2, NOW.timestamp()-20),
                    content=dict(id=cid, family="word", stage="done",
                                 units=[dict(ability="reading", scheduler_state=dict(state=1))]),
                    question=dict(id=cid+"-read", target_id=cid, ability="reading"))
    current, peer = head("a"), head("b")
    history = IntakeHistory(last_rated_word="a")
    trial = Intake(NORMAL, NOW, frozenset("abc"), lambda: "abcd", lambda: "c", history, (), 0)

    def read(ids):
        assert ids == {"b"}
        return peer
    assert trial.alternate_step(current, read) is peer
    for first in (dict(current, draft={"text": "あ"}), dict(current, result={}), head("b"),
                  dict(current, dispatch_priority=(3, 0)), dict(current, dispatch_priority=())):
        assert trial.alternate_step(first, lambda _: pytest.fail("kept head")) is None
    manual = Intake(NORMAL, NOW, None, lambda: "ab", lambda: "a", history, (), 0)
    assert manual.alternate_step(current, lambda _: pytest.fail("manual")) is None
    for other in [None, head("a"), head("c"), head("d"), dict(peer, recent_unit=True),
                  dict(peer, dispatch_priority=(2, NOW.timestamp()-200)), dict(peer, input_recovery=True),
                  dict(peer, protected_unassessed_ability=True), dict(peer, result={}), dict(peer, draft={"text": "あ"}),
                  *(dict(peer, dispatch_priority=(i, 0)) for i in (0, 1, 3, 4))]:
        assert trial.alternate_step(current, lambda _: other) is None
    for state in (2, 3):
        stale = head("b")
        stale["content"]["units"][0]["scheduler_state"]["state"] = state
        assert trial.alternate_step(current, lambda _: stale) is None
    history.interrupt()
    assert trial.alternate_step(current, lambda _: pytest.fail("interrupted")) is None


@pytest.mark.parametrize("mode", ["off", "normal", "short"])
def test_nearby_first_day_steps_alternate_only_in_active_intake_trial(path_app, monkeypatch, mode):
    from kanamemory.adaptive_word_intake import SETTING
    app = _setup_path_app(path_app, monkeypatch)
    app.store.set_setting(SETTING, mode)
    start = NOW - timedelta(minutes=30)
    lessons = [_word("word:fix:switch:0", "駅", "えき", "车站"),
               _word("word:fix:switch:1", "雨", "あめ", "雨水")]
    for offset, item in enumerate(lessons):
        cid = item["id"]
        app.learning_store.enroll(item, now=start)
        app.learning_store.advance_instruction(cid, "intro_done", now=start)
        app.learning_store.advance_instruction(cid, "guide_correct", now=start, skip_guide=True)
        for n, kind in enumerate(("vocab_meaning", "vocab_reading")):
            at = NOW - timedelta(minutes=14) + timedelta(seconds=offset*90+n*65)
            q = build_learning_question(item, kind, variant=0)
            q["id"] = f"{cid}:{kind}:first"
            app.learning_store.append_questions(q, now=at)
            app.learning_store.submit(q["id"], q["answer"], True, now=at)
            app.learning_store.finalize(q["id"], 3, now=at)
    # Simulate a pause after each rating. Inside the 60 s protection
    # window the other direction of this word is already ineligible.
    resume = app.continue_study_path
    def after_pause(*args, **kwargs):
        app._test_clock[0] += timedelta(seconds=65)
        return resume(*args, **kwargs)
    resume()
    monkeypatch.setattr(app, "continue_study_path", after_pause)
    seen = []
    for turn in range(4):
        assert app.page == "learning_question"
        q = _cs.course_question(app)
        seen.append((q["target_id"], q["ability"]))
        if not turn:
            frozen = practice_round.frozen_course_ids(app.store)
        assert q["id"] in frozen
        app.submit_learning_answer(q["answer"], question_id=q["id"])
        _press(app, "记住了")
    order = (0, 0, 1, 1) if mode == "off" else (0, 1, 0, 1)
    assert [cid for cid, _ in seen] == [lessons[i]["id"] for i in order]
    assert len(set(seen)) == 4
    assert all(app.learning_store.get_unit(*key)["review_count"] == 2 for key in seen)
    validate_backup_rows(app.learning_store._db)


def test_sealed_round_admits_due_short_learning_step_ahead_of_untouched_lessons(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    first_item = _enroll_words(app, 1, prefix="short0", abilities=("understanding",))[0]
    # Teach item #0 through its intro page so its first normal consolidation question is ready.
    app.continue_study_path()
    _teach_through_intro(app)
    app._test_clock[0] += timedelta(minutes=10, seconds=5)
    later_items = _enroll_words(app, 5, prefix="short", abilities=("understanding",))
    items = [first_item, *later_items]
    practice_round.reset(app.store)
    practice_round.enable(app.store)
    app.continue_study_path()
    assert practice_round.sealed(app.store)
    first_q = _cs.course_question(app)
    first_cid = first_q["target_id"]
    assert first_cid == items[0]["id"]

    # Pass the formal question with "记住了" (Good -> state=1, step=1, due=+10 min).
    app.submit_learning_answer(first_q["answer"], question_id=first_q["id"])
    assert app.page == "learning_feedback"
    _press(app, "记住了")
    unit = app.learning_store.get_unit(first_cid, "understanding")
    assert json.loads(unit["scheduler_state_json"])["state"] == 1
    # Follow-up question was queued and admitted into the sealed round, waiting for +10 min.
    followup_id = app.store.queries.first_pending_question_id(unit["unit_id"])
    assert followup_id is not None and followup_id != first_q["id"]
    assert followup_id in practice_round.frozen_course_ids(app.store)
    # Before +10 min, the round serves untouched word #2's intro cleanly (not premature).
    assert app.page == "learning_intro" and items[1]["title"] in text_of(app.body)

    # After +10 min inside the SAME sealed round, word #1's due short step jumps ahead of words #2..#5!
    app._test_clock[0] += timedelta(minutes=10, seconds=5)
    app.continue_study_path()
    assert app.page == "learning_question"
    assert _cs.course_question(app)["target_id"] == first_cid
    assert _cs.course_question(app)["id"] == followup_id


def test_new_lesson_enters_intro_directly_and_consolidates_without_probe(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    items = _enroll_words(app, 2, prefix="direct_intro", abilities=("understanding", "reading"))
    cid = items[0]["id"]
    app.continue_study_path()
    assert app.page == "learning_intro"
    assert items[0]["title"] in text_of(app.body)
    assert "核心讲解" in text_of(app.body)
    assert "开始练习" in _captions(app)
    assert "还不会" not in _captions(app)
    _press(app, "开始练习")
    assert app.learning_store.instruction_item(cid)["stage"] == "bridge"
    app._test_clock[0] += timedelta(minutes=10, seconds=5)
    app.continue_study_path()
    assert app.page == "learning_question"
    q = _cs.course_question(app)
    assert q["target_id"] == cid
    assert "还不会" not in _captions(app)
    assert {"再看讲解", "问 AI", "显示答案"} <= set(_captions(app))
    app.submit_learning_answer(q["answer"], question_id=q["id"])
    assert app.page == "learning_feedback"
    assert "还有待测项，暂不展开讲解。" not in text_of(app.body)
    validate_backup_rows(app.learning_store._db)


# --- Item 3: Tightened study_path "completed" status -------------------------------------------------

def test_study_path_completed_requires_fsrs_graduation_not_single_learning_step(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    cid = "word:fix:grad:0"
    item = _word(cid, "卒業", "そつぎょう", "毕业", abilities=("understanding", "reading"))
    app.learning_store.enroll(item, now=NOW - timedelta(hours=4))
    taught_not_probed(app.learning_store, cid)
    app.learning_store.advance_instruction(cid, "bridge", now=NOW - timedelta(hours=4), skip_guide=True)

    service = app.study_path_service()
    entry = {"id": f"learning:{cid}", "kind": "learning", "content_id": cid}

    def status():
        return service._entry_status(service._state_context(), entry)

    def answer_one(ability, qid, at, rating):
        kind = "vocab_meaning" if ability == "understanding" else "vocab_reading"
        q = build_learning_question(item, kind, variant=0)
        q["id"] = qid
        app.learning_store.append_questions(q, now=at)
        app.learning_store.submit(qid, q["answer"] if rating > 1 else "错", rating > 1, now=at)
        app.learning_store.finalize(qid, rating, now=at)

    # 1. Both abilities get only 1st Good (state=1 Learning, stage="done") -> MUST be "started", NOT "completed"!
    t1 = NOW - timedelta(hours=3)
    answer_one("understanding", "g:u:1", t1, 3)
    answer_one("reading", "g:r:1", t1 + timedelta(seconds=61), 3)
    assert app.learning_store.get_item(cid)["stage"] == "done"
    assert status() == "started"

    # 2. Understanding progresses through native Day-0 steps (+10m, +30m, +2h) until graduating (state=2),
    # while reading is still in state=1 -> STILL "started"!
    t2 = t1 + timedelta(minutes=12)
    answer_one("understanding", "g:u:2", t2, 3)
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 1
    assert status() == "started"

    t2b = t2 + timedelta(minutes=31)
    answer_one("understanding", "g:u:2b", t2b, 3)
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 1
    assert status() == "started"

    t2c = t2b + timedelta(hours=2, minutes=1)
    answer_one("understanding", "g:u:2c", t2c, 3)
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 2
    assert json.loads(app.learning_store.get_unit(cid, "reading")["scheduler_state_json"])["state"] == 1
    assert status() == "started"

    # 3. Reading graduates immediately with Easy (4) -> NOW "completed"!
    answer_one("reading", "g:r:2", t2c + timedelta(seconds=61), 4)
    assert json.loads(app.learning_store.get_unit(cid, "reading")["scheduler_state_json"])["state"] == 2
    assert status() == "completed"

    # 4. If a mature graduated unit later lapses into Relearning (state=3), initial learning stays "completed"!
    t3 = t2c + timedelta(days=3)
    answer_one("understanding", "g:u:3", t3, 1)
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 3
    assert status() == "completed"


# --- Item 4: Normal rated FSRS same-day learning steps (unrated day0_practice retired) ---------------

def test_new_content_uses_only_normal_rated_fsrs_day0_steps_never_unrated_day0_practice(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    items = _enroll_words(app, 1, prefix="day0_fsrs", abilities=("understanding",))
    cid = items[0]["id"]
    service = app.study_path_service()
    entry = {"id": f"learning:{cid}", "kind": "learning", "content_id": cid}

    def status():
        return service._entry_status(service._state_context(), entry)

    assert app.store.scheduler.learning_steps == domain.DEFAULT_LEARNING_STEPS

    # New item opens at its introduction page first, then enters normal bridge -> formal FSRS steps.
    app.continue_study_path()
    _teach_through_intro(app)

    # All 4 native Day-0 steps (bridge +10m -> +10m -> +30m -> +2h -> State.Review) use ordinary formal rated questions.
    step_waits = (timedelta(minutes=10, seconds=5), timedelta(minutes=10, seconds=5),
                  timedelta(minutes=30, seconds=5), timedelta(hours=2, seconds=5))
    seen_ids = set()
    for step_idx, wait in enumerate(step_waits):
        app._test_clock[0] += wait
        app.continue_study_path()
        assert app.page == "learning_question"
        assert "当日加强" not in app.title
        q = _cs.course_question(app)
        assert not q.get("day0_practice") and not q["id"].startswith("practice:day0:")
        assert q["id"] not in seen_ids
        seen_ids.add(q["id"])

        app.submit_learning_answer(q["answer"], question_id=q["id"])
        assert app.page == "learning_feedback"
        captions = _captions(app)
        assert {"再学一次", "有些困难", "记住了", "很轻松"} <= set(captions)
        assert "继续" not in captions
        _press(app, "记住了")

        state = json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"]
        if step_idx < 3:
            assert state == 1
            assert status() == "started"
        else:
            assert state == 2
            assert status() == "completed"

    # After graduating via normal rated steps, advancing the clock NEVER dispatches unrated day0_practice cards.
    for delta in (timedelta(minutes=15), timedelta(minutes=30), timedelta(hours=2)):
        app._test_clock[0] += delta
        app.continue_study_path()
        assert "当日加强" not in app.title
        assert not (_cs.course_question(app) or {}).get("day0_practice")

    assert app.store._db.execute("SELECT COUNT(*) FROM learning_evidence WHERE event_id GLOB 'practice:day0:*'").fetchone()[0] == 0
    validate_backup_rows(app.learning_store._db)
    validate_evidence_rows(app.store._db)


def test_day0_ready_at_pure_edge_cases():
    t0 = NOW
    assert day0_ready_at(t0, t0 + timedelta(minutes=20), t0 + timedelta(days=2),
                         in_step=True, passes=0, attempts=0, last_attempt_at=None,
                         last_attempt_passed=False, lesson_exposed_at=None, now=t0 + timedelta(hours=1)) is None
    assert day0_ready_at(t0, t0 + timedelta(minutes=20), t0 + timedelta(days=2),
                         in_step=False, passes=2, attempts=2, last_attempt_at=t0 + timedelta(hours=1),
                         last_attempt_passed=True, lesson_exposed_at=None, now=t0 + timedelta(hours=2)) is None
    assert day0_ready_at(t0, t0 + timedelta(minutes=20), t0 + timedelta(days=2),
                         in_step=False, passes=0, attempts=0, last_attempt_at=None,
                         last_attempt_passed=False, lesson_exposed_at=None,
                         now=t0 + timedelta(minutes=35)) == t0 + timedelta(minutes=35)


def test_easy_rating_graduates_new_item_immediately_without_day0_repetition(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    items = _enroll_words(app, 1, prefix="easy_grad", abilities=("understanding",))
    cid = items[0]["id"]
    service = app.study_path_service()
    entry = {"id": f"learning:{cid}", "kind": "learning", "content_id": cid}

    app.continue_study_path()
    _teach_through_intro(app)
    app._test_clock[0] += timedelta(minutes=10, seconds=5)
    app.continue_study_path()
    q = _cs.course_question(app)
    app.submit_learning_answer(q["answer"], question_id=q["id"])
    _press(app, "很轻松")

    unit = app.learning_store.get_unit(cid, "understanding")
    assert json.loads(unit["scheduler_state_json"])["state"] == 2
    assert service._entry_status(service._state_context(), entry) == "completed"

    for delta in (timedelta(minutes=15), timedelta(minutes=30), timedelta(hours=2)):
        app._test_clock[0] += delta
        app.continue_study_path()
        assert app.page != "learning_question" or not (_cs.course_question(app) or {}).get("day0_practice")


def test_hard_rating_on_graduated_review_card_never_spawns_unrated_day0_loop(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    cid = "word:fix:hard_review:0"
    item = _word(cid, "復習", "ふくしゅう", "复习", abilities=("understanding",))
    t0 = NOW - timedelta(days=5)
    app.learning_store.enroll(item, now=t0)
    taught_not_probed(app.learning_store, cid)
    app.learning_store.advance_instruction(cid, "bridge", now=t0, skip_guide=True)

    # Graduate 5 days ago via Easy.
    q = build_learning_question(item, "vocab_meaning", variant=0)
    q["id"] = "hr:grad:0"
    app.learning_store.append_questions(q, now=t0 + timedelta(minutes=5))
    app.learning_store.submit(q["id"], q["answer"], True, now=t0 + timedelta(minutes=5))
    app.learning_store.finalize(q["id"], 4, now=t0 + timedelta(minutes=5))

    # Review today at NOW and rate Hard (2) -> FSRS pushes due out without spawning any unrated day0 loop.
    q_rev = build_learning_question(item, "vocab_meaning", variant=0)
    q_rev["id"] = "hr:today:hard"
    app.learning_store.append_questions(q_rev, now=NOW)
    app.learning_store.submit(q_rev["id"], q_rev["answer"], True, now=NOW)
    app.learning_store.finalize(q_rev["id"], 2, now=NOW)
    unit_after_hard = app.learning_store.get_unit(cid, "understanding")
    assert json.loads(unit_after_hard["scheduler_state_json"])["state"] == 2
    assert datetime.fromisoformat(unit_after_hard["due_at_utc"]) > NOW + timedelta(days=1)

    for delta in (timedelta(minutes=15), timedelta(minutes=30), timedelta(hours=2)):
        app._test_clock[0] = NOW + delta
        app.continue_study_path()
        assert "当日加强" not in app.title
        assert not (_cs.course_question(app) or {}).get("day0_practice")


def test_learning_steps_preset_settings_upgrade_and_backup_validation(learning_app, monkeypatch, tmp_path):
    app = learning_app
    monkeypatch.setattr(domain, "utc_now", lambda: NOW)
    assert app.store.learning_steps_preset() == "deep"

    # Settings page exposes the picker and updates StudyStore.scheduler live.
    choices = dict(learning_display.LEARNING_STEPS_CHOICES)
    app.show_learning_settings()
    picker = learning_steps_picker(app)
    assert picker is not None
    assert picker.value == choices["deep"]

    def step_seconds(store):
        return tuple(int(s.total_seconds()) for s in store.scheduler.learning_steps)

    picker.value = choices["reinforced"]
    picker.on_change(picker)
    assert app.store.learning_steps_preset() == "reinforced"
    assert step_seconds(app.store) == domain.LEARNING_STEPS_BY_PRESET["reinforced"]

    picker.value = choices["standard"]
    picker.on_change(picker)
    assert app.store.learning_steps_preset() == "standard"
    assert step_seconds(app.store) == domain.LEARNING_STEPS_BY_PRESET["standard"]
    # Explicit user choice of "standard" is never overwritten by startup upgrade.
    assert app.store.upgrade_default_learning_steps() is False
    assert step_seconds(app.store) == domain.LEARNING_STEPS_BY_PRESET["standard"]

    # Export / restore preserves explicit learning_steps_preset_v1 and validates cleanly.
    exported = progress_backup.export_backup(app.store)
    restored = domain.StudyStore(tmp_path / "restored")
    try:
        progress_backup.import_backup(restored, exported)
        assert restored.learning_steps_preset() == "standard"
        assert step_seconds(restored) == domain.LEARNING_STEPS_BY_PRESET["standard"]
        assert restored.upgrade_default_learning_steps() is False
    finally:
        restored.close()

    # Untouched legacy DB with (1m, 10m) and no preset key upgrades once to "deep".
    legacy = domain.StudyStore(tmp_path / "legacy")
    try:
        legacy_steps = tuple(timedelta(seconds=s) for s in domain.LEARNING_STEPS_BY_PRESET["standard"])
        legacy_sched = domain.Scheduler(learning_steps=legacy_steps, enable_fuzzing=False)
        legacy.set_setting("scheduler", legacy_sched.to_dict(), _allow_reserved=True)
        legacy.scheduler = legacy_sched
        assert legacy.get_setting(domain.LEARNING_STEPS_PRESET_SETTING) is None
        assert legacy.upgrade_default_learning_steps() is True
        assert legacy.learning_steps_preset() == "deep"
        assert legacy.scheduler.learning_steps == domain.DEFAULT_LEARNING_STEPS
        assert legacy.upgrade_default_learning_steps() is False
    finally:
        legacy.close()

    # Invalid preset string in backup is rejected by backup validation.
    bad_store = domain.StudyStore(tmp_path / "bad_source")
    try:
        bad_store.set_setting(domain.LEARNING_STEPS_PRESET_SETTING, "bogus_preset")
        bad_zip = progress_backup.export_backup(bad_store)
    finally:
        bad_store.close()
    probe = domain.StudyStore(tmp_path / "bad_preset")
    try:
        with pytest.raises(ValueError):
            progress_backup.import_backup(probe, bad_zip)
    finally:
        probe.close()


@pytest.mark.parametrize("absent", [False, True])
def test_month_intake_replay(tmp_path, absent):
    """Controlled workload. Reuse real ratings and course queries, not an estimate of learning gains."""
    from kanamemory.adaptive_word_intake import ACTIVE_WINDOW, Intake, IntakeHistory, NORMAL, OFF, SHORT
    from kanamemory.learning_store import LearningStore

    abilities = ("understanding", "reading")
    lessons = [_word(f"word:month:{i}", title, reading, meaning) for i, (title, reading, meaning) in enumerate([
        ("駅", "えき", "车站"), ("雨", "あめ", "雨水"), ("犬", "いぬ", "狗"),
        ("猫", "ねこ", "猫"), ("川", "かわ", "河"), ("山", "やま", "山")])]
    probe = {"type": "instruction", "content": dict(lessons[-1], stage="intro")}
    ids = [item["id"] for item in lessons]
    next_due = {}
    counts = {}
    report = {}
    for day in range(1, 31):
        if absent and 8 <= day <= 18:
            continue
        now = NOW + timedelta(days=day-1)
        with domain.StudyStore(tmp_path / "month", time_zone="UTC") as store:
            learning = LearningStore(store)
            for key, count in counts.items():
                unit = learning.get_unit(*key)
                assert unit["review_count"] == count
                assert datetime.fromisoformat(unit["due_at_utc"]) == next_due[key]
            offers = {OFF: 0, SHORT: 0, NORMAL: 0}
            backlog = sum(at <= now for at in next_due.values())
            if absent and day == 19:
                assert backlog > 0
            for turn in range(12):
                if day == 1 and turn < 10 and turn % 2 == 0:
                    item = lessons[turn // 2]
                    learning.enroll(item, now=now)
                    learning.advance_instruction(item["id"], "intro_done", now=now)
                    learning.advance_instruction(item["id"], "guide_correct", now=now, skip_guide=True)
                    now += timedelta(minutes=2)
                due = sorted((next_due.get((cid, ability), now), cid, ability)
                             for cid in ids[:min(5, turn // 2 + 1) if day == 1 else 5] for ability in abilities
                             if next_due.get((cid, ability), now) <= now)
                if not due:
                    break
                reviews = tuple((cid, (3, at.timestamp())) for at, cid, ability in due
                                if (cid, ability) in counts
                                and learning.get_unit(cid, ability)["scheduler_state"]["state"] == 2)
                queries = store.teaching_queries
                start = now - ACTIVE_WINDOW
                active = tuple(queries.active_intake_words(start, now, WORD_KINDS, enabled_abilities=abilities))
                hard = tuple(queries.difficult_intake_words(active, start, now, enabled_abilities=abilities,
                                                           enabled_kinds=WORD_KINDS))
                decisions = {OFF: False}
                for mode in (SHORT, NORMAL):
                    history = IntakeHistory()
                    intake = Intake(mode, now, None, lambda: active, tuple, history, reviews, 0,
                                    difficult_words=lambda _: hard)
                    decisions[mode] = intake.prefers_existing(probe)
                    if intake.hold_protected_word(probe):
                        following = Intake(mode, now, None, lambda: active, tuple, history, reviews, 0)
                        assert not following.hold_protected_word(probe)
                assert decisions[SHORT] or not decisions[NORMAL]
                for mode, hold in decisions.items():
                    offers[mode] += int(hold)
                _, cid, ability = due[0]
                key = cid, ability
                item = lessons[ids.index(cid)]
                question = build_learning_question(item, WORD_KINDS[abilities.index(ability)], variant=0)
                question["id"] = f"month-{day}-{turn}"
                learning.append_questions(question, now=now)
                miss = (day + turn) % 11 == 0
                learning.submit(question["id"], "誤答" if miss else question["answer"], not miss, now=now)
                learning.finalize(question["id"], 1 if miss else 3, now=now)
                counts[key] = counts.get(key, 0) + 1
                next_due[key] = datetime.fromisoformat(learning.get_unit(*key)["due_at_utc"])
                now += timedelta(seconds=65)
            if day in (1, 7, 14, 19, 30):
                validate_backup_rows(learning._db)
                report[day] = (backlog, sum(counts.values()), offers)
    assert len(counts) == 10 and min(counts.values()) > 1
    assert report[1][2][SHORT] > report[1][2][NORMAL] > 0
    assert report[30][1] > report[19][1] >= report[7][1]
    assert (14 in report) != absent
    print("absence", absent, "day: (backlog, attempts, preferences for existing work)", report)

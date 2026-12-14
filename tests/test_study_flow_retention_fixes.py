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


def _early_words(app, count, *, first_at, prefix, graduation=3):
    started = first_at - timedelta(minutes=20)
    words = []
    for i in range(count):
        item = _word(f"word:fix:{prefix}:{i}", f"复習語{i}", "ふくしゅうご", f"复习词{i}",
                     abilities=("understanding",))
        cid = item["id"]
        app.learning_store.enroll(item, now=started)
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


@pytest.mark.parametrize("mode", ["off", "normal"])
def test_native_intake_interleaves_old_review_before_one_protected_introduction(path_app, monkeypatch, mode):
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
    if mode == "normal":
        assert app.page == "learning_question"
        question = _cs.course_question(app)
        assert question["target_id"] in {item["id"] for item in old}
        app.submit_learning_answer(question["answer"], question_id=question["id"])
        _press(app, "很轻松")
    # The protected introduction may open now even with another old review due.
    assert app.page == "learning_intro" and fresh["title"] in text_of(app.body)
    assert app.learning_store.get_unit(recent[0]["id"], "understanding")["review_count"] == 1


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


def test_word_intake_picker_is_explicit_and_recognizes_a_short_study_budget(learning_app, tmp_path):
    from kanamemory.adaptive_word_intake import SETTING, setting
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore

    app = learning_app
    labels = learning_display.WORD_INTAKE_CHOICES
    app.show_learning_settings()
    selector = next(w for w in descendants(app.body) if w.items == list(labels.values()))
    assert selector.value == labels["off"]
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
    assert "1 个新词" in text_of(app.body) and "有些困难" in text_of(app.body)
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
    assert both.prefers_existing(head) and len(calls) == 2
    manual.add("fresh")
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

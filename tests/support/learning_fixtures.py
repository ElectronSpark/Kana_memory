"""Native-screen controller integration with real persistent learning stores.

Controls use the same lightweight view adapter as existing application UI tests;
Android screenshot/touch validation remains a separate release requirement.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from support.fake_ui import View, descendants
from kanamemory.app import KanaMemory
from kanamemory.domain import StudyStore
from kanamemory.learning_content import get_learning_item
from kanamemory.learning_questions import AUDIO_WORD_KIND, DERIVED_KINDS, PREFERENCE_VERSION, SOUND_PREFERENCE_VERSION, WORD_KINDS, build_learning_question
from kanamemory.learning_store import LearningStore
from kanamemory.learning_ui import LearningUIMixin, LEARNING_PREFS
from kanamemory import learning_store as store_module
from kanamemory.app_clock import SystemClock, install_clock, restore_clock
from support import course_support as _cs
from support import kana_support as _ks

NOW = datetime(2026, 10, 25, 18, tzinfo=timezone.utc)

@pytest.fixture
def learning_app(question_app, tmp_path, monkeypatch, request):
    app = question_app
    members = {name: value for base in reversed(LearningUIMixin.__mro__[:-1]) for name, value in vars(base).items()}
    for name, descriptor in members.items():
        if name.startswith("__"):
            continue
        value = getattr(LearningUIMixin, name)
        if isinstance(descriptor, staticmethod):
            setattr(app, name, value)
        elif callable(value):
            setattr(app, name, MethodType(getattr(value, "__wrapped__", value), app))
    clock = [NOW]
    app._test_clock = clock
    class TestClock(SystemClock):
        def utc_now(self):
            return clock[0]
    previous_clock = install_clock(TestClock())
    request.addfinalizer(lambda: restore_clock(previous_clock))
    # All late imports and UI time checks share this mutable synthetic instant.
    monkeypatch.setattr(store_module, "_utc", lambda value=None: value or clock[0])
    app.store = StudyStore(tmp_path / "native-learning", time_zone="UTC")
    app.learning_store = LearningStore(app.store)
    app.speak_text = Mock()
    app.show_home = Mock()
    app.show_words = Mock()
    app.show_kana = Mock()
    app.show_word_drill_setup = Mock()
    app.show_practice_setup = Mock()
    app._pitch_preferences = Mock(return_value={"line": True, "number": True})
    app.show_notices = Mock()
    for name in ("show_progress", "export_learning_backup", "import_learning_backup", "export_previous_backup", "convert_legacy_learning_records", "delete_learning_data", "show_feedback_manager"):
        setattr(app, name, Mock())
    app.platform.play = AsyncMock()
    app.platform.stop = Mock()
    app.main_window.dialog = AsyncMock(return_value=True)
    app.loop = SimpleNamespace(create_task=lambda coroutine: asyncio.run(coroutine))
    app._practice_context = False
    yield app
    app.store.close()

def click(app, caption):
    widget = next(x for x in descendants(app.body) if x.text == caption and x.on_press)
    widget.on_press(widget)
    return widget

def option_caption(app, question, raw, known=None):
    """The caption a page shows for a raw option: inline kana while the options carry
    an unlearned word (question_readings rule 4: all options or none), else raw.

    known defaults to the learner's course_planning.known_ids, which the question
    pages pass; pages that add ids (intro batch quiz, guide) pass their own set.
    """
    from kanamemory.course_planning import known_ids
    from kanamemory.question_support import option_labels
    known = known_ids(app.store.queries) if known is None else known
    return option_labels(question, known).get(raw, raw)

def click_option(app, question, raw, known=None):
    """Press the button showing raw option raw; the callback must still submit the raw string."""
    return click(app, option_caption(app, question, raw, known))

def use_real_detail_back(app):
    """Route "详细"/"返回结果" through the production page history.

    Since fd986f7 the result detail returns with go_back and keeps the original
    result view, so learning_app's Mock go_back would stay on the detail page.
    Call before ready(): the retained page must be built by the real screen.
    """
    app._navigating = False
    app._view_key = ("continue_learning", None)
    app._page_scroll = None
    app._paint_handle = None
    app._ink_revision = app._audio_serial = 0
    _ks.set_question(app, None)
    app.content_slot, app.title_label, app.subtitle_label = View(), View(), View()
    app.platform.set_back_enabled = Mock()
    app.loop.call_soon = lambda callback, *args: callback(*args)
    app.loop.call_later = Mock()
    for name in ("_capture_page", "_sync_back_handler"):
        setattr(app, name, MethodType(getattr(KanaMemory, name), app))
    app.learning_feedback_detail = MethodType(LearningUIMixin.learning_feedback_detail, app)
    def screen(*args, **kwargs):
        app.body = KanaMemory.screen(app, *args, **kwargs)
        if app._page_scroll is not None:
            app._page_scroll.position = (0, 0)
        return app.body
    app.screen = screen
    real_back = MethodType(KanaMemory.go_back, app)
    def go_back(widget=None, **kwargs):
        result = real_back(widget, **kwargs)
        # The restored view never passes through screen(); keep app.body current.
        app.body = app.content_slot.children[0]
        return result
    app.go_back = go_back
    return app

def finish_guided_learning(app, limit=8):
    """Answer each guided step until independent work or a wait page.

    Reviewed lessons may guide more than one task ("跟着练习"), and each
    ability is scoped separately: a later ability asks familiarity, then
    guides without repeating the shared introduction (0.29.3, 7ce729d).
    Untouched words/grammar open batch cards ("下一项") and a batch quiz.
    """
    for _ in range(limit):
        if app.page == "learning_guide":
            click(app, _cs.guide_question(app)["answer"])
            click(app, "继续")
        elif app.page == "learning_familiarity":
            click(app, "初学")
        elif app.page == "learning_card":
            click(app, "下一项")
        elif app.page == "learning_batch_quiz":
            from support.course_support import batch_quiz_question
            question = batch_quiz_question(app)
            if question is not None:
                click(app, question["answer"])
            click(app, "继续")
        else:
            return app.page
    raise AssertionError("guided learning did not finish")

def legacy_picker(app, content_id):
    """Mark an enrolled, untouched lesson as opened in the pre-四之二 picker.

    An (empty) saved familiarity draft is a started old-route state, so the
    lesson keeps the familiarity picker instead of joining batch cards.
    """
    from kanamemory.learning_questions import KIND_ABILITIES
    saved = app.learning_store.instruction_item(content_id)
    enabled = {KIND_ABILITIES[k] for k in app.learning_preferences()["enabled"] if k in KIND_ABILITIES}
    admitted = [unit["ability"] for unit in saved["units"]]
    # Opening the old picker first separated untouched abilities (as before).
    ability = next((a for a in admitted if a in enabled), admitted[0])
    saved = app.learning_store.prepare_initial_familiarity(content_id,
        expected_introduction_id=saved["introduction_id"], ability=ability)
    app.learning_store.save_familiarity_draft(content_id, {}, expected_introduction_id=saved["introduction_id"],
                                              instruction_scope=saved.get("instruction_scope"))

def legacy_lesson_snapshot(item_id):
    """Isolate a synthetic older lesson from current bundled prerequisites.

    These controller tests isolate answer, navigation and draft behavior.
    Actual old bundled snapshots now receive corrected dependencies before
    independent learning. That repair is covered in the dedicated dependency
    tests; this explicitly distinct fixture isolates answer/navigation behavior.
    """
    item = get_learning_item(item_id)
    item.pop("depends_on", None)
    item["source_ids"] = ["test-legacy-snapshot"]
    return item

def ready(app, kind, *, item_id=None):
    # A heard expression twin exists only for an expression lesson.
    item_id = item_id or ("word:tegami:letter" if kind in WORD_KINDS else "grammar:expression:oyasumi"
                          if kind in DERIVED_KINDS else "grammar:te_iru:progressive")
    item = legacy_lesson_snapshot(item_id)
    # An explicit choice of one kind on a device that can actually present it.
    app.store.set_setting(LEARNING_PREFS, {"enabled": [kind], SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION})
    if kind == AUDIO_WORD_KIND:
        app.platform.tts_ready = True
    app.learning_store.enroll(item, now=NOW - timedelta(minutes=2))
    app.learning_store.advance_instruction(item_id, "intro_done", now=NOW-timedelta(minutes=2))
    app.learning_store.advance_instruction(item_id, "guide_correct", now=NOW-timedelta(minutes=2))
    q = build_learning_question(item, kind)
    app.learning_store.append_questions(q)
    app.continue_learning()
    assert app.page == "learning_question"
    return item, q

def legacy_dump(store):
    return {name: [tuple(row) for row in store._db.execute("SELECT * FROM " + name + " ORDER BY rowid")]
            for name in ("study_card", "study_session", "review_event", "session_checkpoint", "session_answer", "word_spelling_attempt")}


def taught_not_probed(learning, content_id):
    """Make an enrolled, untouched lesson one that is taught rather than probed (probe first, 2026-11-21).

    Its introduction carries no probe permission (supports_initial_familiarity), as a lesson saved
    by an older release: starting it shows the explanation and the guide, as every new lesson did
    before probe first. Tests of the teaching block and its time share use it.
    """
    with learning._db:
        learning._db.execute("UPDATE learning_content SET checkpoint_json='{}' WHERE content_id=?", (content_id,))


def earlier_release_lesson(learning, content_id, *, now=None):
    """Give an enrolled, untouched lesson the self-rated profile an earlier release saved (every ability "new").

    Such a record keeps the earlier spacing after teaching (60 seconds or one formal answer of another
    item); a lesson started under probe first waits for three other answers or ten minutes. Tests whose
    subject is the one-minute bridge wait of a teaching block use it.
    """
    item = learning.instruction_item(content_id)
    abilities = item.get("enrolled_abilities") or [unit["ability"] for unit in item["units"]]
    learning.set_initial_familiarity(content_id, {ability: "new" for ability in abilities},
                                     expected_introduction_id=item["introduction_id"], now=now)


def use_synthetic_batch_examples(app, monkeypatch):
    """Only the synthetic batch is relevant to these UI tests. Keep real example
    resolution, validation and rendering, including other words in the batch.
    Never install this on the shared learning_app or on catalogue tests.
    """
    available = app.example_targets_available

    def targets(**kwargs):
        rows = [row for row in available(**kwargs)
                if row["id"].startswith(("word:synthetic:", "grammar:synthetic:"))]
        enrolled = {row["id"] for row in app.learning_store.list_items()}
        assert enrolled and enrolled <= {row["id"] for row in rows}, (
            "This test needs the full example catalogue or has no enrolled batch")
        return rows

    monkeypatch.setattr(app, "example_targets_available", targets)


def earlier_release_batches(app):
    """Let this app open intro batches the way releases before probe first (2026-11-21) did.

    Probe first no longer opens a card batch for a new lesson; a batch an earlier release
    saved must still finish. The batch tests build such records through the earlier
    opening rule (the same store calls: intro_batch_candidates, start_intro_batch) and
    then drive the unchanged resume, card, quiz and ability pages.
    """
    from kanamemory import intro_batch
    from kanamemory.intro_batch_quiz import intro_quiz_question
    from kanamemory.new_dispatch import enabled as fair_enabled
    real = app.route_intro_batch

    def route(current, enabled):
        store = app.learning_store
        content = (current or {}).get("content") or {}
        if (store.intro_batch() is None and (current or {}).get("type") == "instruction"
                and content.get("instruction_scope") is None and content.get("family") in intro_batch.SIZE_RANGES
                and content.get("stage") == "intro" and not (content.get("checkpoint") or {}).get("initial_familiarity")):
            candidates = store.intro_batch_candidates(enabled, content["id"], fair_new=fair_enabled(app))
            known = app._intro_batch_known_ids(candidates)

            def quizzable(cid):
                item = store.instruction_item(cid)
                admitted = item.get("enrolled_abilities") or [unit["ability"] for unit in item["units"]]
                try:
                    first = intro_batch.first_ability(item["family"], admitted)
                except ValueError:
                    return False
                return intro_quiz_question(item, enabled, ability=first, known_background_ids=known) is not None
            candidates = [cid for cid in candidates if quizzable(cid)]
            if candidates and candidates[0] == content["id"]:
                try:
                    store.start_intro_batch(candidates, family=content["family"])
                except ValueError:
                    return real(current, enabled)
                return True
        return real(current, enabled)
    app.route_intro_batch = route
    return app

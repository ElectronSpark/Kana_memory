"""Tests for debounced horizontal swipe navigation across browse pages (pure, UI, bridge & JVM)."""
from __future__ import annotations

from datetime import timedelta
import os
from pathlib import Path
import shutil
import subprocess
from types import MethodType, SimpleNamespace

import pytest

from kanamemory import learning_content, learning_questions
from kanamemory import learning_runtime as _learning_rt
from kanamemory import swipe_runtime as _swipe_rt
from kanamemory.app import KanaMemory
from kanamemory.browse_bank.service import _active_templates_for_item
from kanamemory.content import ContentRepository
from kanamemory.platform_android import AndroidPlatform
from kanamemory.swipe_navigation import (
    SWIPE_COOLDOWN_SECONDS,
    SWIPE_NEXT,
    SWIPE_PREVIOUS,
    SwipeNavigator,
    adjacent_ids,
)
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import descendants, text_of
from support.learning_fixtures import learning_app, use_real_detail_back  # noqa: F401
from support.paths import ROOT

CONTENT = ROOT / "app/src/kanamemory/resources/content.sqlite3"


def _buttons(node):
    return [w for w in descendants(node) if callable(getattr(w, "on_press", None))]


def _button_by_text(node, needle: str):
    for w in _buttons(node):
        if needle in str(getattr(w, "text", "")):
            return w
    return None


def _attach_swipe_spy(app):
    """Wire real page history, controllable monotonic clock, and swipe-enabled spy onto learning_app."""
    use_real_detail_back(app)
    app._view_key = None
    for name in (
        "show_learning_library",
        "show_learning_detail",
        "show_question_bank",
        "show_question_bank_item",
        "show_question_bank_detail",
        "show_records_browse",
        "show_records_browse_item_detail",
        "show_records_browse_kana_detail",
    ):
        setattr(app, name, MethodType(getattr(KanaMemory, name), app))
    clock = [100.0]
    enabled_log: list[bool] = []
    app._swipe_navigator = SwipeNavigator(
        cooldown_seconds=SWIPE_COOLDOWN_SECONDS,
        clock=lambda: clock[0],
    )
    app.platform.set_swipe_enabled = lambda flag: enabled_log.append(bool(flag))
    _swipe_rt.sync(app)
    return clock, enabled_log


def _synthetic_grammar(n: int) -> dict:
    cid = f"grammar:synthetic:swipe_{n}"
    return {
        "id": cid,
        "content_id": cid,
        "family": "grammar",
        "title": f"语法示例{n}",
        "meaning": f"语法含义{n}",
        "category": "基础",
        "revision": f"swipe-{n}",
        "abilities": ["understanding"],
        "source_ids": ["test"],
        "instruction": {
            "summary": f"语法含义{n}",
            "rule": f"说明{n}。",
            "steps": [],
            "example": "これは本です。",
            "translation": "这是书。",
            "prerequisite": "",
            "contrast": "",
        },
        "question_templates": {
            "grammar_meaning": [
                {
                    "prompt": f"例文{n}A",
                    "answer": f"含义{n}A",
                    "choices": [f"含义{n}A", "其他"],
                    "input_mode": "choice",
                    "feedback": "解析A",
                },
                {
                    "prompt": f"例文{n}B",
                    "answer": f"含义{n}B",
                    "choices": [f"含义{n}B", "其他"],
                    "input_mode": "choice",
                    "feedback": "解析B",
                },
            ]
        },
    }


def _ensure_two_lessons(app, monkeypatch):
    """Guarantee >= 2 grammar lessons even under single-lesson demo content."""
    existing = [it for it in learning_content.learning_items() if it.get("family") == "grammar"]
    if len(existing) >= 2:
        return existing[:2]
    synth = [_synthetic_grammar(1), _synthetic_grammar(2)]
    all_items = [*learning_content.learning_items(), *synth]
    by_id = {it["id"]: it for it in all_items}
    monkeypatch.setattr(learning_content, "learning_items", lambda *a, **kw: list(all_items))
    monkeypatch.setattr(learning_content, "get_learning_item", lambda cid: by_id.get(cid))
    monkeypatch.setattr(
        app,
        "learning_items_available",
        lambda family=None, views=True: [it for it in all_items if family is None or it.get("family") == family],
    )
    return synth


# ------------------------------------------------------------------ Pure rule tests


def test_swipe_runtime_rebinds_native_body_and_disables_covered_body():
    legacy = SimpleNamespace(children=[SimpleNamespace(_swipe_step=lambda direction: True)])
    native = object()
    bound, enabled = [], []
    app = SimpleNamespace(content_slot=legacy,
        platform=SimpleNamespace(set_swipe_target=bound.append, set_swipe_enabled=enabled.append))
    _swipe_rt.sync_target(app)
    bridge = SimpleNamespace(display_token='2', is_current=lambda token: True,
                             host=SimpleNamespace(swipeTarget=lambda: native))
    app._native_ui = bridge
    _swipe_rt.sync_target(app)
    bridge.host.swipeTarget = lambda: None
    _swipe_rt.sync_target(app)
    bridge.is_current = lambda token: False
    _swipe_rt.sync_target(app)
    assert bound == [legacy, native, None, legacy]
    assert enabled == [True, True, False, True]


def test_adjacent_ids_handles_boundaries_missing_and_short_sequences():
    assert adjacent_ids([], "a") == (-1, 0, None, None)
    assert adjacent_ids(["a"], "a") == (-1, 1, None, None)
    assert adjacent_ids(["a", "b"], "z") == (-1, 2, None, None)
    assert adjacent_ids(["a", "b", "c"], "a") == (0, 3, None, "b")
    assert adjacent_ids(["a", "b", "c"], "b") == (1, 3, "a", "c")
    assert adjacent_ids(["a", "b", "c"], "c") == (2, 3, "b", None)


def test_swipe_navigator_cooldown_reentrancy_token_and_boundary_noop():
    now = [10.0]
    nav = SwipeNavigator(cooldown_seconds=0.35, clock=lambda: now[0])
    moves: list[int] = []

    # Invalid direction is rejected.
    assert nav.trigger(0, token=1, current_token=lambda: 1, on_step=lambda d: True) is False
    assert nav.trigger(2, token=1, current_token=lambda: 1, on_step=lambda d: True) is False

    # Boundary no-op (returns False) does NOT arm cooldown.
    assert nav.trigger(SWIPE_PREVIOUS, token=1, current_token=lambda: 1, on_step=lambda d: False) is False

    # Immediate valid swipe succeeds right away.
    def record_step(direction: int) -> bool:
        moves.append(direction)
        # Re-entrant swipe inside on_step must be ignored.
        assert nav.trigger(direction, token=1, current_token=lambda: 1, on_step=lambda _d: True) is False
        return True

    assert nav.trigger(SWIPE_NEXT, token=1, current_token=lambda: 1, on_step=record_step) is True
    assert moves == [SWIPE_NEXT]

    # Within cooldown window: debounced!
    now[0] += 0.20
    assert nav.trigger(SWIPE_NEXT, token=2, current_token=lambda: 2, on_step=record_step) is False
    assert moves == [SWIPE_NEXT]

    # After cooldown expires, stale token is still rejected.
    now[0] += 0.20
    assert nav.trigger(SWIPE_PREVIOUS, token=1, current_token=lambda: 2, on_step=record_step) is False
    assert moves == [SWIPE_NEXT]

    # Matching token after cooldown succeeds.
    assert nav.trigger(SWIPE_PREVIOUS, token=2, current_token=lambda: 2, on_step=record_step) is True
    assert moves == [SWIPE_NEXT, SWIPE_PREVIOUS]


# ------------------------------------------------------------------ End-to-end UI & runtime tests


def test_question_bank_item_and_detail_swipe_with_debounce_and_single_back(learning_app, monkeypatch):
    app = learning_app
    clock, enabled_log = _attach_swipe_spy(app)

    pair = _ensure_two_lessons(app, monkeypatch)
    first_item = pair[0]
    first_active = _active_templates_for_item(first_item)
    assert first_active

    app.show_question_bank()
    assert app.page == "question_bank_lessons"
    assert enabled_log[-1] is False  # List page does not hijack horizontal swipe.

    app.show_question_bank_item(first_item["id"])
    assert app.page == "question_bank_item"
    assert enabled_log[-1] is True
    stack_depth = len(app.back_stack.pages)
    assert _button_by_text(app.content_slot, "下一项") is not None
    assert "可左右滑动切换" in text_of(app.content_slot)

    # Swipe left -> next lesson in-place (does not grow back_stack).
    assert _swipe_rt.handle_swipe(app, SWIPE_NEXT) is True
    assert app.page == "question_bank_item"
    assert len(app.back_stack.pages) == stack_depth
    next_cid = app._question_bank_state.item_id
    assert next_cid != first_item["id"]
    assert app._view_key == ("show_question_bank_item", next_cid)

    # Immediate repeat swipe within cooldown is debounced.
    clock[0] += 0.10
    assert _swipe_rt.handle_swipe(app, SWIPE_NEXT) is False
    assert app._question_bank_state.item_id == next_cid

    # After cooldown, swipe right returns to first_item.
    clock[0] += 0.35
    assert _swipe_rt.handle_swipe(app, SWIPE_PREVIOUS) is True
    assert app._question_bank_state.item_id == first_item["id"]
    assert len(app.back_stack.pages) == stack_depth

    # Open question detail (#0) and exercise boundary no-op + debounced swipe + single Back.
    app.show_question_bank_detail(first_item["id"], 0)
    assert app.page == "question_bank_detail"
    assert enabled_log[-1] is True
    detail_stack = len(app.back_stack.pages)
    assert "第 1 /" in text_of(app.content_slot)

    # At index 0, swiping right (previous) is a boundary no-op and does NOT arm cooldown.
    clock[0] += 0.50
    assert _swipe_rt.handle_swipe(app, SWIPE_PREVIOUS) is False
    assert app._question_bank_state.detail_index == 0

    if len(first_active) >= 2:
        # Immediately swiping left succeeds without waiting for cooldown.
        assert _swipe_rt.handle_swipe(app, SWIPE_NEXT) is True
        assert app._question_bank_state.detail_index == 1
        assert "第 2 /" in text_of(app.content_slot)
        assert len(app.back_stack.pages) == detail_stack

        # Rapid repeat swipe within cooldown is debounced.
        clock[0] += 0.10
        assert _swipe_rt.handle_swipe(app, SWIPE_PREVIOUS) is False
        assert app._question_bank_state.detail_index == 1

        # After cooldown, swipe right returns to question 1.
        clock[0] += 0.35
        assert _swipe_rt.handle_swipe(app, SWIPE_PREVIOUS) is True
        assert app._question_bank_state.detail_index == 0

    # One Back tap leaves detail straight back to question_bank_item (swipe still enabled).
    app.go_back()
    assert app.page == "question_bank_item"
    assert enabled_log[-1] is True

    # Second Back tap returns to question_bank_lessons (swipe disabled).
    app.go_back()
    assert app.page == "question_bank_lessons"
    assert enabled_log[-1] is False


def test_records_browse_course_and_kana_detail_swipe(learning_app, monkeypatch):
    app = learning_app
    clock, enabled_log = _attach_swipe_spy(app)

    items = _ensure_two_lessons(app, monkeypatch)
    assert len(items) == 2
    t0 = app._test_clock[0] - timedelta(hours=1)
    with ContentRepository(CONTENT) as repo:
        app.repo = repo
        for it in items:
            app.learning_store.enroll(it, now=t0)
        kana_pair = repo.kana_list()[:2]
        assert len(kana_pair) == 2
        app.store.record_review(kana_pair[0]["id"], "kana_romaji", "hiragana", 3, now=t0)

        # Course records browse -> course detail swipe.
        app.show_records_browse(active_tab="course")
        assert enabled_log[-1] is False
        course_ids = app._records_browse_state.course_ids
        assert len(course_ids) >= 2

        app.show_records_browse_item_detail(course_ids[0])
        assert app.page == "records_browse_item_detail"
        old_next = next(w for w in descendants(app.content_slot) if w.text == "下一项")
        assert enabled_log[-1] is True
        depth = len(app.back_stack.pages)
        assert "第 1 /" in text_of(app.content_slot)

        assert _swipe_rt.handle_swipe(app, SWIPE_NEXT) is True
        assert app._view_key == ("show_records_browse_item_detail", course_ids[1])
        assert "第 2 /" in text_of(app.content_slot)
        assert len(app.back_stack.pages) == depth

        clock[0] += 0.10
        assert _swipe_rt.handle_swipe(app, SWIPE_PREVIOUS) is False  # debounced

        clock[0] += 0.35
        assert _swipe_rt.handle_swipe(app, SWIPE_PREVIOUS) is True
        assert app._view_key == ("show_records_browse_item_detail", course_ids[0])
        token = app._page_token
        old_next.on_press(old_next)
        assert app._page_token == token

        app.go_back()
        assert app.page == "records_browse"
        assert enabled_log[-1] is False

        # Kana records browse -> kana detail swipe.
        app.show_records_browse(active_tab="kana")
        kana_ids = app._records_browse_state.kana_ids
        assert len(kana_ids) >= 2

        app.show_records_browse_kana_detail(kana_ids[0])
        assert app.page == "records_browse_kana_detail"
        old_next = next(w for w in descendants(app.content_slot) if w.text == "下一项")
        assert enabled_log[-1] is True
        clock[0] += 0.50
        assert _swipe_rt.handle_swipe(app, SWIPE_NEXT) is True
        assert app._view_key == ("show_records_browse_kana_detail", kana_ids[1])

        app.go_back()
        old_next.on_press(old_next)
        assert app.page == "records_browse"
        assert enabled_log[-1] is False


def test_learning_detail_swipe_from_library_feedback_restore_and_answer_context(learning_app, monkeypatch):
    app = learning_app
    clock, enabled_log = _attach_swipe_spy(app)
    _ensure_two_lessons(app, monkeypatch)
    app._feedback_return_stack = []
    app.begin_page_feedback = MethodType(KanaMemory.begin_page_feedback, app)
    app.return_from_feedback = MethodType(KanaMemory.return_from_feedback, app)
    app._restore_feedback_page = MethodType(KanaMemory._restore_feedback_page, app)
    app.render_feedback_editor = lambda ctx, shot: app.screen("report_editor", "问题反馈")

    app.show_learning_library(family="grammar")
    assert app.page == "learning_library"
    assert enabled_log[-1] is False
    browse_ids = _learning_rt.detail_browse_ids(app)
    assert len(browse_ids) >= 2

    app.show_learning_detail(browse_ids[0])
    assert app.page == "learning_detail"
    assert enabled_log[-1] is True
    depth = len(app.back_stack.pages)
    assert "第 1 /" in text_of(app.content_slot)
    assert _button_by_text(app.content_slot, "下一项") is not None

    # Swipe to second learning item in-place.
    assert _swipe_rt.handle_swipe(app, SWIPE_NEXT) is True
    assert _learning_rt.detail_item(app)["id"] == browse_ids[1]
    assert app._view_key == ("show_learning_detail", browse_ids[1])
    assert len(app.back_stack.pages) == depth

    # Debounced rapid repeat swipe.
    clock[0] += 0.10
    assert _swipe_rt.handle_swipe(app, SWIPE_PREVIOUS) is False
    assert _learning_rt.detail_item(app)["id"] == browse_ids[1]

    # Entering feedback disables swipe; returning restores the page & re-enables swipe.
    app.begin_page_feedback()
    assert app.page == "report_editor"
    assert enabled_log[-1] is False

    app.return_from_feedback()
    assert app.page == "learning_detail"
    assert enabled_log[-1] is True

    clock[0] += 0.40
    assert _swipe_rt.handle_swipe(app, SWIPE_PREVIOUS) is True
    assert _learning_rt.detail_item(app)["id"] == browse_ids[0]

    # Single Back tap returns straight to learning_library.
    app.go_back()
    assert app.page == "learning_library"
    assert enabled_log[-1] is False

    # Answer-specific detail view disables browse prev/next & swipe.
    first_item = learning_content.get_learning_item(browse_ids[0])
    q = learning_questions.build_learning_question(first_item, learning_questions.question_kinds(first_item)[0])
    app.show_learning_detail(
        first_item,
        answer_context=(q, {"correct": False, "outcome": "incorrect", "answered_text": "wrong"}),
    )
    assert app.page == "learning_detail"
    assert enabled_log[-1] is False
    assert _button_by_text(app.content_slot, "下一项") is None


# ------------------------------------------------------------------ Android platform bridge tests


def test_android_platform_swipe_handler_lifecycle():
    class FakeNativeSwipe:
        def __init__(self, activity, proxy, target, density):
            self.activity = activity
            self.proxy = proxy
            self.target = target
            self.cards = []
            self.density = density
            self.enabled = False
            self.unregistered = False

        def setAnswerCard(self, entering):
            self.cards.append(entering)

        def setSwipeEnabled(self, value):
            self.enabled = bool(value)

        def setTargetView(self, target):
            self.target = target

        def unregister(self):
            self.unregistered = True

    activity = SimpleNamespace(
        getResources=lambda: SimpleNamespace(
            getDisplayMetrics=lambda: SimpleNamespace(density=3.0)
        )
    )
    service = AndroidPlatform.__new__(AndroidPlatform)
    service._closed = False
    service._back_native = None
    service._back_events = None
    service._swipe_native = None
    service._swipe_events = None
    service._tts = None
    service._player = None
    service._jclass = {
        "org.beeware.android.MainActivity": SimpleNamespace(singletonThis=activity),
        "org.example.kanamemory.KanaSwipeHandler": FakeNativeSwipe,
        "org.example.kanamemory.KanaSwipeHandler$Handler": object,
    }.__getitem__
    service._dynamic_proxy = lambda interface: object

    calls: list[int] = []
    target_widget = SimpleNamespace(_impl=SimpleNamespace(native="native-slot"))
    service.register_swipe_handler(lambda d: (calls.append(d) or True), target=target_widget)
    native = service._swipe_native
    assert native is not None
    assert native.activity is activity
    assert native.target == "native-slot"
    assert native.density == 3.0
    assert native.enabled is False

    page = SimpleNamespace(platform=service, content_slot=target_widget)
    for key in [None, ("learning_question", "1"), ("learning_question", "1"),
                ("learning_question", "2"), None, None, ("ai_question", "2"), None]:
        _swipe_rt.sync(page, answer_card=key)
    assert native.cards == [True, True, False, True, False]
    assert native.target == "native-slot"
    service.set_swipe_target("native-body")
    assert native.target == "native-body"
    service.set_swipe_target(target_widget)
    assert native.target == "native-slot"

    service.set_swipe_enabled(True)
    assert native.enabled is True
    assert native.proxy.onSwipe(SWIPE_NEXT) is True
    assert calls == [SWIPE_NEXT]

    service.remove_swipe_handler()
    assert native.unregistered is True
    assert native.proxy.onSwipe(SWIPE_PREVIOUS) is False
    assert calls == [SWIPE_NEXT]

    # Re-registering and closing makes callbacks inert as well.
    service.register_swipe_handler(lambda d: (calls.append(d) or True), target=target_widget)
    native2 = service._swipe_native
    service._closed = True
    assert native2.proxy.onSwipe(SWIPE_NEXT) is False
    assert calls == [SWIPE_NEXT]


def test_platform_swipe_diagnostic_operation_registered():
    from kanamemory import diagnostic_events

    assert "platform_swipe" in diagnostic_events.OPERATIONS
    assert "callback" in diagnostic_events.STAGES


def test_swipe_runtime_ignores_mock_or_non_sequence_content_slot():
    from unittest.mock import MagicMock, Mock

    from kanamemory import swipe_runtime

    enabled_calls: list[bool] = []
    platform = SimpleNamespace(set_swipe_enabled=lambda value: enabled_calls.append(bool(value)))
    for slot in (Mock(), MagicMock(), SimpleNamespace(children=object())):
        app = SimpleNamespace(content_slot=slot, platform=platform, _page_token=1)
        swipe_runtime.sync(app)
        swipe_runtime.bind(app, lambda _d: True)
        assert swipe_runtime.handle_swipe(app, SWIPE_NEXT) is False
    assert enabled_calls and all(v is False for v in enabled_calls)


# ------------------------------------------------------------------ Real JVM KanaSwipeHandler tests


def _find_jdk():
    candidates = [
        Path(os.environ.get("KANAMEMORY_TEST_JAVA_BIN", "")),
        Path.home() / "km/briefcase/tools/java17/bin",
        Path(os.environ.get("LOCALAPPDATA", "")) / "km/briefcase/tools/java17/bin",
    ]
    for folder in candidates:
        if folder and (folder / "javac.exe").is_file() and (folder / "java.exe").is_file():
            return str(folder / "javac.exe"), str(folder / "java.exe")
        if folder and (folder / "javac").is_file() and (folder / "java").is_file():
            return str(folder / "javac"), str(folder / "java")
    javac = shutil.which("javac")
    java = shutil.which("java")
    if javac and java and not any("javapath" in Path(cmd).parts for cmd in (javac, java)):
        return javac, java
    return None, None


def test_native_kana_swipe_handler_debounce_and_gesture_guards(tmp_path):
    javac, java = _find_jdk()
    if not javac or not java:
        pytest.skip("JDK required for actual Java KanaSwipeHandler state machine")

    sources = {
        "android/os/SystemClock.java": """package android.os;
            public class SystemClock {
                public static long now = 1000L;
                public static long uptimeMillis() { return now; }
            }""",
        "android/util/Log.java": """package android.util;
            public class Log {
                public static int e(String tag, String msg, Throwable tr) { return 0; }
            }""",
        "android/view/ActionMode.java": """package android.view;
            public class ActionMode { public interface Callback {} }""",
        "android/view/KeyEvent.java": """package android.view;
            public class KeyEvent {
                public static final int KEYCODE_ENTER=66, KEYCODE_NUMPAD_ENTER=160, KEYCODE_SPACE=62,
                    KEYCODE_DPAD_CENTER=23, KEYCODE_BACK=4;
                long down; int key;
                public KeyEvent(long down, int key) { this.down=down; this.key=key; }
                public long getDownTime() { return down; }
                public int getKeyCode() { return key; }
            }""",
        "android/view/ViewTreeObserver.java": """package android.view;
            public class ViewTreeObserver {
                public interface OnDrawListener { void onDraw(); }
                public OnDrawListener listener;
                public boolean isAlive() { return true; }
                public void addOnDrawListener(OnDrawListener l) { listener=l; }
                public void removeOnDrawListener(OnDrawListener l) { if (listener==l) listener=null; }
            }""",
        "android/view/KeyboardShortcutGroup.java": "package android.view; public class KeyboardShortcutGroup {}",
        "android/view/Menu.java": "package android.view; public interface Menu {}",
        "android/view/MenuItem.java": "package android.view; public interface MenuItem {}",
        "android/view/SearchEvent.java": "package android.view; public class SearchEvent {}",
        "android/view/WindowManager.java": """package android.view;
            public class WindowManager { public static class LayoutParams {} }""",
        "android/view/accessibility/AccessibilityEvent.java": """package android.view.accessibility;
            public class AccessibilityEvent {}""",
        "android/view/MotionEvent.java": """package android.view;
            public class MotionEvent {
                public static final int ACTION_DOWN=0, ACTION_UP=1, ACTION_MOVE=2, ACTION_CANCEL=3, ACTION_POINTER_DOWN=5;
                public int action; public float rawX, rawY; public long time; public int pointerId;
                public MotionEvent(int a, float x, float y, long t, int pid) {
                    action=a; rawX=x; rawY=y; time=t; pointerId=pid;
                }
                public static MotionEvent obtain(MotionEvent src) {
                    return new MotionEvent(src.action, src.rawX, src.rawY, src.time, src.pointerId);
                }
                public void setAction(int a) { action = a; }
                public void recycle() {}
                public int getActionMasked() { return action; }
                public float getRawX() { return rawX; }
                public float getRawY() { return rawY; }
                public long getEventTime() { return time; }
                public int getPointerId(int i) { return pointerId; }
                public int findPointerIndex(int id) { return id == pointerId ? 0 : -1; }
            }""",
        "android/view/View.java": """package android.view;
            public class View {
                public static final int VISIBLE = 0, GONE = 8;
                public final ViewTreeObserver tree = new ViewTreeObserver();
                public Runnable posted;
                public void invalidate() {}
                public boolean post(Runnable task) { posted=task; return true; }
                public ViewTreeObserver getViewTreeObserver() { return tree; }
                public int visibility = VISIBLE;
                public int left = 0, top = 0, width = 400, height = 800;
                public boolean horizScroll = false;
                public int getVisibility() { return visibility; }
                public boolean isShown() { return visibility == VISIBLE; }
                public int getWidth() { return width; }
                public int getHeight() { return height; }
                public void getLocationOnScreen(int[] loc) { loc[0] = left; loc[1] = top; }
                public boolean canScrollHorizontally(int dir) { return horizScroll; }
            }""",
        "android/view/ViewGroup.java": """package android.view;
            import java.util.*;
            public class ViewGroup extends View {
                public final ArrayList<View> children = new ArrayList<>();
                public int getChildCount() { return children.size(); }
                public View getChildAt(int i) { return children.get(i); }
            }""",
        "android/widget/EditText.java": """package android.widget;
            import android.view.View;
            public class EditText extends View {}""",
        "android/view/Window.java": """package android.view;
            import android.view.accessibility.AccessibilityEvent;
            import java.util.List;
            public class Window {
                public interface Callback {
                    boolean dispatchKeyEvent(KeyEvent event);
                    boolean dispatchKeyShortcutEvent(KeyEvent event);
                    boolean dispatchTouchEvent(MotionEvent event);
                    boolean dispatchTrackballEvent(MotionEvent event);
                    boolean dispatchGenericMotionEvent(MotionEvent event);
                    boolean dispatchPopulateAccessibilityEvent(AccessibilityEvent event);
                    View onCreatePanelView(int featureId);
                    boolean onCreatePanelMenu(int featureId, Menu menu);
                    boolean onPreparePanel(int featureId, View view, Menu menu);
                    boolean onMenuOpened(int featureId, Menu menu);
                    boolean onMenuItemSelected(int featureId, MenuItem item);
                    void onWindowAttributesChanged(WindowManager.LayoutParams attrs);
                    void onContentChanged();
                    void onWindowFocusChanged(boolean hasFocus);
                    void onAttachedToWindow();
                    void onDetachedFromWindow();
                    void onPanelClosed(int featureId, Menu menu);
                    boolean onSearchRequested();
                    boolean onSearchRequested(SearchEvent searchEvent);
                    ActionMode onWindowStartingActionMode(ActionMode.Callback callback);
                    ActionMode onWindowStartingActionMode(ActionMode.Callback callback, int type);
                    void onActionModeStarted(ActionMode mode);
                    void onActionModeFinished(ActionMode mode);
                    void onProvideKeyboardShortcuts(List<KeyboardShortcutGroup> data, Menu menu, int deviceId);
                    void onPointerCaptureChanged(boolean hasCapture);
                }
                private Callback cb;
                public View decor = new View();
                public Callback getCallback() { return cb; }
                public void setCallback(Callback c) { cb = c; }
                public View getDecorView() { return decor; }
            }""",
        "androidx/lifecycle/LifecycleOwner.java": "package androidx.lifecycle; public interface LifecycleOwner {}",
        "androidx/lifecycle/Lifecycle.java": """package androidx.lifecycle;
            import java.util.*;
            public class Lifecycle {
                public enum Event { ON_CREATE, ON_DESTROY }
                public final ArrayList<LifecycleEventObserver> observers = new ArrayList<>();
                public void addObserver(LifecycleEventObserver o) { observers.add(o); }
                public void removeObserver(LifecycleEventObserver o) { observers.remove(o); }
            }""",
        "androidx/lifecycle/LifecycleEventObserver.java": """package androidx.lifecycle;
            public interface LifecycleEventObserver {
                void onStateChanged(LifecycleOwner source, Lifecycle.Event event);
            }""",
        "androidx/appcompat/app/AppCompatActivity.java": """package androidx.appcompat.app;
            import android.view.Window;
            import androidx.lifecycle.Lifecycle;
            public class AppCompatActivity {
                public Window window = new Window();
                public Lifecycle lifecycle = new Lifecycle();
                public Window getWindow() { return window; }
                public Lifecycle getLifecycle() { return lifecycle; }
            }""",
        "SwipeHarness.java": """import android.os.SystemClock;
            import android.view.*;
            import android.view.accessibility.AccessibilityEvent;
            import android.widget.EditText;
            import androidx.appcompat.app.AppCompatActivity;
            import androidx.lifecycle.Lifecycle;
            import java.util.*;
            import org.example.kanamemory.KanaSwipeHandler;

            public class SwipeHarness {
                static class RecordingCallback implements Window.Callback {
                    final ArrayList<Integer> actions = new ArrayList<>();
                    public boolean dispatchTouchEvent(MotionEvent e) { actions.add(e.getActionMasked()); return true; }
                    public boolean dispatchKeyEvent(KeyEvent e) { return false; }
                    public boolean dispatchKeyShortcutEvent(KeyEvent e) { return false; }
                    public boolean dispatchTrackballEvent(MotionEvent e) { return false; }
                    public boolean dispatchGenericMotionEvent(MotionEvent e) { return false; }
                    public boolean dispatchPopulateAccessibilityEvent(AccessibilityEvent e) { return false; }
                    public View onCreatePanelView(int f) { return null; }
                    public boolean onCreatePanelMenu(int f, Menu m) { return false; }
                    public boolean onPreparePanel(int f, View v, Menu m) { return false; }
                    public boolean onMenuOpened(int f, Menu m) { return false; }
                    public boolean onMenuItemSelected(int f, MenuItem i) { return false; }
                    public void onWindowAttributesChanged(WindowManager.LayoutParams a) {}
                    public void onContentChanged() {}
                    public void onWindowFocusChanged(boolean h) {}
                    public void onAttachedToWindow() {}
                    public void onDetachedFromWindow() {}
                    public void onPanelClosed(int f, Menu m) {}
                    public boolean onSearchRequested() { return false; }
                    public boolean onSearchRequested(SearchEvent s) { return false; }
                    public ActionMode onWindowStartingActionMode(ActionMode.Callback c) { return null; }
                    public ActionMode onWindowStartingActionMode(ActionMode.Callback c, int t) { return null; }
                    public void onActionModeStarted(ActionMode m) {}
                    public void onActionModeFinished(ActionMode m) {}
                    public void onProvideKeyboardShortcuts(List<KeyboardShortcutGroup> d, Menu m, int id) {}
                    public void onPointerCaptureChanged(boolean h) {}
                }

                static void check(boolean ok, String msg) {
                    if (!ok) throw new AssertionError(msg);
                }

                static void swipe(KanaSwipeHandler h, float x0, float y0, float x1, float y1, long t0, long dt) {
                    h.dispatchTouchEvent(new MotionEvent(MotionEvent.ACTION_DOWN, x0, y0, t0, 0));
                    h.dispatchTouchEvent(new MotionEvent(MotionEvent.ACTION_MOVE, (x0 + x1) / 2f, (y0 + y1) / 2f, t0 + dt / 2, 0));
                    h.dispatchTouchEvent(new MotionEvent(MotionEvent.ACTION_UP, x1, y1, t0 + dt, 0));
                }

                public static void main(String[] args) {
                    AppCompatActivity activity = new AppCompatActivity();
                    RecordingCallback base = new RecordingCallback();
                    activity.window.setCallback(base);
                    ViewGroup slot = new ViewGroup();
                    slot.left = 0; slot.top = 100; slot.width = 400; slot.height = 700;
                    EditText edit = new EditText();
                    edit.left = 40; edit.top = 150; edit.width = 200; edit.height = 60;
                    slot.children.add(edit);

                    ArrayList<Integer> swipes = new ArrayList<>();
                    boolean[] returnResult = new boolean[] { true };
                    KanaSwipeHandler handler = new KanaSwipeHandler(activity, dir -> {
                        swipes.add(dir);
                        return returnResult[0];
                    }, slot, 1.0f);
                    check(activity.window.getCallback() == handler, "wrapped window callback");

                    // A slow first draw must not consume any of the 100 ms.
                    handler.setAnswerCard(true);
                    SystemClock.now = 1400L;
                    swipe(handler, 150, 180, 155, 190, 1400L, 12L);
                    check(base.actions.isEmpty(), "before first draw, including EditText");
                    slot.tree.listener.onDraw();
                    Runnable stale = slot.posted;
                    handler.setAnswerCard(true);
                    stale.run();
                    check(KanaSwipeHandler.blocksEditorAction(activity.window), "stale callback ignored");
                    slot.tree.listener.onDraw();
                    SystemClock.now = 1500L;
                    slot.posted.run();
                    check(slot.tree.listener == null, "first draw listener released");
                    SystemClock.now = 1599L;
                    check(KanaSwipeHandler.blocksEditorAction(activity.window), "IME held until 100 ms");
                    check(!handler.dispatchKeyEvent(new KeyEvent(1599, KeyEvent.KEYCODE_BACK)), "back passed");
                    check(handler.dispatchKeyEvent(new KeyEvent(1599, KeyEvent.KEYCODE_ENTER)), "enter held");
                    swipe(handler, 300, 40, 210, 41, 1540L, 20L);
                    check(base.actions.size() == 3, "header remains active");
                    base.actions.clear();
                    SystemClock.now = 1600L;
                    check(!KanaSwipeHandler.blocksEditorAction(activity.window), "IME released at 100 ms");
                    check(!handler.dispatchKeyEvent(new KeyEvent(1600, KeyEvent.KEYCODE_ENTER)), "enter released");
                    swipe(handler, 300, 300, 300, 300, 1599L, 80L);
                    check(base.actions.isEmpty(), "late delivery and release after deadline never click");
                    swipe(handler, 300, 300, 300, 300, 1600L, 60L);
                    check(base.actions.size() == 3, "new tap at exactly 100 ms works");
                    handler.setAnswerCard(true);
                    slot.tree.listener.onDraw();
                    handler.setAnswerCard(false);
                    slot.posted.run();
                    check(!KanaSwipeHandler.blocksEditorAction(activity.window), "leaving the question cancels");
                    base.actions.clear();

                    // 1. Disabled by default -> passes through without triggering.
                    SystemClock.now = 2000L;
                    swipe(handler, 300, 300, 150, 305, 2000L, 120L);
                    check(swipes.isEmpty(), "disabled must not trigger");

                    // 2. Enable: left swipe -> NEXT (+1) and base gets synthetic ACTION_CANCEL.
                    handler.setSwipeEnabled(true);
                    base.actions.clear();
                    SystemClock.now = 3000L;
                    swipe(handler, 300, 300, 180, 305, 3000L, 120L);
                    check(swipes.size() == 1 && swipes.get(0) == KanaSwipeHandler.NEXT, "left swipe -> NEXT");
                    check(base.actions.contains(MotionEvent.ACTION_CANCEL), "synthetic cancel sent to base");

                    // 3. Within 380ms cooldown: debounced!
                    SystemClock.now = 3200L;
                    swipe(handler, 300, 300, 180, 305, 3200L, 100L);
                    check(swipes.size() == 1, "debounce within 380ms");

                    // 4. After 380ms cooldown: right swipe -> PREV (-1).
                    SystemClock.now = 3400L;
                    swipe(handler, 120, 300, 260, 305, 3400L, 120L);
                    check(swipes.size() == 2 && swipes.get(1) == KanaSwipeHandler.PREV, "right swipe -> PREV");

                    // 5. Boundary no-op (handler returns false) does NOT arm cooldown.
                    SystemClock.now = 4000L;
                    returnResult[0] = false;
                    swipe(handler, 120, 300, 260, 305, 4000L, 100L);
                    check(swipes.size() == 3, "boundary attempt invoked");
                    returnResult[0] = true;
                    SystemClock.now = 4050L; // only 50ms later!
                    swipe(handler, 300, 300, 160, 305, 4050L, 100L);
                    check(swipes.size() == 4 && swipes.get(3) == KanaSwipeHandler.NEXT, "immediate opposite after noop");

                    // 6. Vertical scroll must NOT trigger swipe.
                    SystemClock.now = 5000L;
                    swipe(handler, 200, 300, 220, 480, 5000L, 120L);
                    check(swipes.size() == 4, "vertical scroll ignored");

                    // 7. Edge swipe (rawX < 20dp) ignored to preserve Android system back gesture.
                    SystemClock.now = 6000L;
                    swipe(handler, 8, 300, 180, 305, 6000L, 120L);
                    check(swipes.size() == 4, "edge swipe ignored");

                    // 8. Touch starting inside EditText ignored.
                    SystemClock.now = 7000L;
                    swipe(handler, 100, 170, 260, 172, 7000L, 120L);
                    check(swipes.size() == 4, "EditText swipe ignored");

                    // 9. Touch starting outside targetView (header y=40 < top=100) ignored.
                    SystemClock.now = 8000L;
                    swipe(handler, 300, 40, 150, 42, 8000L, 120L);
                    check(swipes.size() == 4, "outside target bounds ignored");

                    // 10. Multi-touch cancels swipe.
                    SystemClock.now = 9000L;
                    handler.dispatchTouchEvent(new MotionEvent(MotionEvent.ACTION_DOWN, 300, 300, 9000L, 0));
                    handler.dispatchTouchEvent(new MotionEvent(MotionEvent.ACTION_POINTER_DOWN, 250, 320, 9020L, 1));
                    handler.dispatchTouchEvent(new MotionEvent(MotionEvent.ACTION_UP, 120, 305, 9120L, 0));
                    check(swipes.size() == 4, "multi-touch canceled");

                    ViewGroup recreated = new ViewGroup();
                    recreated.top = 150;
                    EditText nativeField = new EditText();
                    nativeField.left = 116;
                    nativeField.top = 372;
                    nativeField.width = 145;
                    nativeField.height = 80;
                    recreated.children.add(nativeField);
                    handler.setTargetView(recreated);
                    SystemClock.now = 10000L;
                    swipe(handler, 240, 400, 320, 402, 10000L, 100L);
                    check(swipes.size() == 4, "native editor keeps its own horizontal touch");
                    SystemClock.now = 11000L;
                    swipe(handler, 300, 300, 130, 305, 11000L, 120L);
                    check(swipes.size() == 5, "new native browse body retains its horizontal gesture");

                    // 11. Lifecycle ON_DESTROY unregisters and restores original Window.Callback.
                    handler.setAnswerCard(true);
                    handler.onStateChanged(null, Lifecycle.Event.ON_DESTROY);
                    check(recreated.tree.listener == null, "no pending frame after teardown");
                    check(activity.window.getCallback() == base, "original callback restored");
                    check(activity.lifecycle.observers.isEmpty(), "lifecycle observer removed");
                    System.out.println("KanaSwipeHandler native tests passed");
                }
            }""",
    }
    for name, text in sources.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    target = tmp_path / "org/example/kanamemory/KanaSwipeHandler.java"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "app/native/java/org/example/kanamemory/KanaSwipeHandler.java", target)

    compiled = subprocess.run(
        [javac, "-encoding", "UTF-8", "-d", "classes", *sources, "org/example/kanamemory/KanaSwipeHandler.java"],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    checked = subprocess.run(
        [java, "-cp", "classes", "SwipeHarness"],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr

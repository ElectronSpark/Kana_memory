"""Regression tests for keeping input fields and live kana previews above the soft keyboard."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory import ui_components
from kanamemory.answer_input_ui import answer_controls
from kanamemory.romaji_input_ui import RomajiComposer
from support.app_fixtures import setup_app  # noqa: F401
from support.fake_ui import descendants, text_of

ROOT = Path(__file__).resolve().parents[1]


def _synthetic_cloze_question():
    return {
        "kind": "grammar_cloze",
        "family": "grammar",
        "input_mode": "text",
        "prompt": "A：図書館は、あそこです。\nB：（　）。",
        "task": "非常感谢（郑重）",
        "answer": "どうもありがとうございます",
        "accepted_answers": ["どうもありがとうございます"],
        "choices": [],
        "strict": True,
    }


def _synthetic_orthography_question():
    return {
        "kind": "vocab_orthography",
        "family": "word",
        "input_mode": "text",
        "prompt": "てがみ",
        "task": "写出写法。",
        "answer": "手紙",
        "accepted_answers": ["手紙"],
        "choices": [],
        "strict": False,
    }


def test_answer_controls_places_kana_preview_directly_below_input_above_keypad_tabs(setup_app):
    q = _synthetic_cloze_question()
    field, controls = answer_controls(ui_components, q, "", lambda w: None, lambda: True)
    body = ui_components.col(*controls)

    field.value = "doumoarigatougozaimasu"
    field.on_change(field)

    typed_index = next(i for i, node in enumerate(controls) if "どうもありがとうございます" in text_of(node))
    toolbar_index = next(i for i, node in enumerate(controls) if "清音" in text_of(node))
    extra_index = next(i for i, node in enumerate(controls) if "罗马音" in text_of(node))

    assert controls[0] is field
    assert typed_index < toolbar_index < extra_index
    assert [w.text for w in controls[typed_index].children] == ["どうもありがとうございます"]

    field.value = "doumoarigat"
    field.on_change(field)
    assert [w.text for w in controls[typed_index].children] == ["どうもありが", "未完成：t"]

    # Switching to the kana keypad clears the romaji preview so it takes no space.
    press_basic = next(n for n in descendants(body) if n.text == "清音" and n.on_press)
    press_basic.on_press(press_basic)
    assert controls[typed_index].children == []


def test_narrow_answer_controls_keep_input_and_distinct_touch_targets(setup_app, monkeypatch):
    from kanamemory import text_layout

    monkeypatch.setattr(text_layout, "narrow_controls", lambda: True)
    question = _synthetic_cloze_question()
    field, controls = answer_controls(ui_components, question, "pa-th", lambda w: None, lambda: True)
    assert controls[0] is field
    for caption in ("あいう", "清音", "浊音", "小字", "符号", "罗马音", "⌫", "清空"):
        toolbar = next(row for row in controls if any(child.text == caption for child in row.children))
        assert 1 <= len(toolbar.children) <= 2
    body = ui_components.col(*controls)
    for caption, readonly in (("清音", True), ("罗马音", False)):
        key = next(n for n in descendants(body) if n.text == caption and n.on_press)
        key.on_press(key)
        assert field.value == "pa-th" and field.readonly is readonly


def test_narrow_audio_comparison_keeps_the_two_playback_actions(setup_app, monkeypatch):
    monkeypatch.setattr(ui_components, "narrow_controls", lambda: True)
    events = []
    panel = ui_components.reading_comparison(lambda w: events.append("one"), lambda w: events.append("both"))
    assert [b.text for b in panel.children] == ["听我的读音", "连听输入和标准"]
    for button in panel.children:
        button.on_press(button)
    assert events == ["one", "both"]


def test_system_japanese_answer_controls_groups_kana_preview_directly_below_input(setup_app, monkeypatch):
    q = _synthetic_cloze_question()
    live = True
    field, controls = answer_controls(
        ui_components,
        q,
        "",
        lambda w: None,
        lambda: live,
        system_japanese=True,
    )
    assert len(controls) == 2 and controls[0] is field
    typed = controls[1]
    assert typed.children == []

    field.value = "arigatou"
    field.on_change(field)
    preview, script_row = typed.children
    assert preview.text == "ありがとう"
    switch, = script_row.children
    assert switch.text == "あいう"
    switch.on_press(switch)
    assert preview.text == "アリガトウ" and switch.text == "アイウ"
    assert field.value == "arigatou" and list(typed.children) == [preview, script_row]

    field.value = ""
    field.on_change(field)
    assert typed.children == []
    live = False
    from kanamemory import answer_input_ui
    stale = Mock(side_effect=AssertionError("old view must not inspect the input"))
    monkeypatch.setattr(answer_input_ui, "has_latin", stale)
    switch.on_press(switch)
    stale.assert_not_called()


def test_romaji_copy_never_uses_a_previous_conversion(setup_app):
    import asyncio
    from unittest.mock import AsyncMock
    from kanamemory.romaji_input_ui import show_romaji_tool

    app = setup_app
    app.store = Mock()
    app.store.mark_pending_word_conversion.return_value = []
    app.platform.copy_text = AsyncMock(return_value=True)
    show_romaji_tool(app, ui_components)
    tool = app._romaji_tool_context
    copy = next(w for w in descendants(app.body) if w.text == "复制假名")
    assert not copy.enabled
    for control, value in [(tool.source_input, "neko"), (tool.source_input, "inu"),
                           (tool.script_picker, "片假名"), (tool.convention_picker, "本 App 罗马音")]:
        control.value = value
        control.on_change(control)
        assert not copy.enabled
        copy.on_press(copy)
        app.loop.create_task.assert_not_called()
        tool.commit_value()
        assert copy.enabled
    copy.on_press(copy)
    pending = app.loop.create_task.call_args.args[0]
    tool.source_input.value = "sj"
    tool.change()
    asyncio.run(pending)
    app.platform.copy_text.assert_not_called()
    assert not copy.enabled
    tool.source_input.value = "inu"
    tool.change()
    tool.commit_value()
    copy.on_press(copy)
    asyncio.run(app.loop.create_task.call_args.args[0])
    app.platform.copy_text.assert_awaited_once_with("イヌ")


def test_romaji_composer_places_kana_preview_directly_below_source_input(setup_app):
    composer = RomajiComposer(
        ui_components,
        lambda: True,
        lambda *args: True,
        lambda text: None,
    )
    assert composer.nodes[0] is composer.source_input
    assert composer.nodes[1] is composer.preview_box
    assert list(composer.preview_box.children) == [composer.preview, composer.status]
    picker_index = next(i for i, node in enumerate(composer.nodes) if composer.convention_picker in descendants(node))
    assert 1 < picker_index < composer.nodes.index(composer.commit)


def test_android_keyboard_companion_binding_and_reveal_calls_native_bridge(setup_app, monkeypatch):
    bridge = SimpleNamespace(registerCompanion=Mock(), ensureVisible=Mock())
    jclass = Mock(return_value=bridge)
    monkeypatch.setitem(sys.modules, "java", SimpleNamespace(jclass=jclass))
    monkeypatch.setattr(ui_components, "current_platform", "android")

    def attach_native(factory):
        def wrapped(*args, **kwargs):
            widget = factory(*args, **kwargs)
            widget._impl = SimpleNamespace(native=SimpleNamespace(setContentDescription=Mock()))
            return widget
        return wrapped

    from support.fake_ui import View as FakeView

    monkeypatch.setattr(ui_components.toga, "TextInput", attach_native(ui_components.toga.TextInput))
    monkeypatch.setattr(ui_components.toga, "ScrollContainer", attach_native(ui_components.toga.ScrollContainer))
    monkeypatch.setattr(ui_components, "col", attach_native(ui_components.col))
    monkeypatch.setattr(ui_components, "row", attach_native(ui_components.row))
    monkeypatch.setattr(ui_components, "label", attach_native(ui_components.label))
    monkeypatch.setattr(ui_components, "selection", attach_native(ui_components.selection))
    monkeypatch.setattr(ui_components, "configure_text", lambda widget, **kw: widget)
    monkeypatch.setattr(ui_components, "configure_selection", lambda widget: widget)
    monkeypatch.setattr(ui_components, "configure_text_role", lambda widget, *a, **kw: widget)
    monkeypatch.setattr(
        ui_components,
        "button",
        lambda text, handler, **kw: attach_native(FakeView)(text=text, on_press=handler),
    )

    # 1. Romaji-enabled answer_controls registers preview companions and reveals on edit.
    field, controls = answer_controls(ui_components, _synthetic_cloze_question(), "", lambda w: None, lambda: True)
    typed = controls[2]
    registered_pairs = [(call.args[0], call.args[1]) for call in bridge.registerCompanion.call_args_list]
    assert (field._impl.native, typed._impl.native) in registered_pairs
    assert len(registered_pairs) == 3  # typed, preview, pending
    bridge.ensureVisible.assert_not_called()

    keys = {v.text: v for node in controls for v in descendants(node) if callable(getattr(v, "on_press", None))}
    switch = keys["あいう"]
    label = switch._impl.native.setContentDescription
    label.assert_called_once_with("当前是平假名，切换到片假名")
    switch.on_press(switch)
    label.assert_called_with("当前是片假名，切换到平假名")
    keys["⌫"]._impl.native.setContentDescription.assert_called_once_with("删除最后一个字符")

    field.value = "doumo"
    field.on_change(field)
    bridge.ensureVisible.assert_called_once_with(field._impl.native)

    # 2. Non-romaji question does not register a kana preview companion.
    bridge.registerCompanion.reset_mock()
    bridge.ensureVisible.reset_mock()
    ortho_field, _ = answer_controls(ui_components, _synthetic_orthography_question(), "", lambda w: None, lambda: True)
    bridge.registerCompanion.assert_not_called()
    ortho_field.value = "て"
    ortho_field.on_change(ortho_field)
    bridge.ensureVisible.assert_not_called()

    # 3. RomajiComposer registers preview_box/preview/status and reveals on change.
    bridge.registerCompanion.reset_mock()
    bridge.ensureVisible.reset_mock()
    composer = RomajiComposer(ui_components, lambda: True, lambda *args: True, lambda text: None)
    comp_pairs = [(call.args[0], call.args[1]) for call in bridge.registerCompanion.call_args_list]
    assert (composer.source_input._impl.native, composer.preview_box._impl.native) in comp_pairs
    assert (composer.source_input._impl.native, composer.preview._impl.native) in comp_pairs
    assert (composer.source_input._impl.native, composer.status._impl.native) in comp_pairs
    composer.source_input.value = "gakkou"
    composer.change()
    bridge.ensureVisible.assert_called_once_with(composer.source_input._impl.native)

    # 4. Desktop platform is a strict no-op.
    bridge.registerCompanion.reset_mock()
    bridge.ensureVisible.reset_mock()
    monkeypatch.setattr(ui_components, "current_platform", "windows")
    ui_components.bind_keyboard_companion(field, typed)
    ui_components.keep_above_keyboard(field)
    bridge.registerCompanion.assert_not_called()
    bridge.ensureVisible.assert_not_called()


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


def test_native_kana_keyboard_insets_scrolls_input_and_multiline_preview_above_ime(tmp_path):
    javac, java = _find_jdk()
    if not javac or not java:
        pytest.skip("JDK required for actual Java KanaKeyboardInsets verification")

    sources = {
        "android/R.java": """package android;
            public final class R {
                public static final class id {
                    public static final int content = 1001;
                }
            }""",
        "android/os/SystemClock.java": """package android.os;
            public class SystemClock {
                public static long now = 1000L;
                public static long uptimeMillis() { return now; }
            }""",
        "android/util/DisplayMetrics.java": """package android.util;
            public class DisplayMetrics {
                public float density = 3.0f;
            }""",
        "android/content/res/Resources.java": """package android.content.res;
            import android.util.DisplayMetrics;
            public class Resources {
                public final DisplayMetrics metrics = new DisplayMetrics();
                public DisplayMetrics getDisplayMetrics() { return metrics; }
            }""",
        "android/view/ViewParent.java": """package android.view;
            public interface ViewParent {
                ViewParent getParent();
            }""",
        "android/view/ViewTreeObserver.java": """package android.view;
            import java.util.*;
            public class ViewTreeObserver {
                public interface OnGlobalLayoutListener { void onGlobalLayout(); }
                public interface OnGlobalFocusChangeListener { void onGlobalFocusChanged(View oldFocus, View newFocus); }
                public boolean alive = true;
                public final List<OnGlobalLayoutListener> layoutListeners = new ArrayList<>();
                public final List<OnGlobalFocusChangeListener> focusListeners = new ArrayList<>();
                public boolean isAlive() { return alive; }
                public void addOnGlobalLayoutListener(OnGlobalLayoutListener l) { layoutListeners.add(l); }
                public void removeOnGlobalLayoutListener(OnGlobalLayoutListener l) { layoutListeners.remove(l); }
                public void addOnGlobalFocusChangeListener(OnGlobalFocusChangeListener l) { focusListeners.add(l); }
                public void removeOnGlobalFocusChangeListener(OnGlobalFocusChangeListener l) { focusListeners.remove(l); }
                public void dispatchGlobalLayout() {
                    for (OnGlobalLayoutListener l : new ArrayList<>(layoutListeners)) l.onGlobalLayout();
                }
                public void dispatchFocusChange(View oldFocus, View newFocus) {
                    for (OnGlobalFocusChangeListener l : new ArrayList<>(focusListeners)) l.onGlobalFocusChanged(oldFocus, newFocus);
                }
            }""",
        "android/view/View.java": """package android.view;
            import android.content.res.Resources;
            import java.util.*;
            public class View implements ViewParent {
                public static final int VISIBLE = 0, INVISIBLE = 4, GONE = 8;
                public ViewParent parent;
                public int visibility = VISIBLE;
                public boolean attached = true;
                public boolean focused = false;
                public int left, top, width, height;
                public int padLeft, padTop, padRight, padBottom;
                public Resources resources = new Resources();
                public ViewTreeObserver vto = new ViewTreeObserver();
                public final List<Runnable> posted = new ArrayList<>();

                public ViewParent getParent() { return parent; }
                public int getVisibility() { return visibility; }
                public boolean isAttachedToWindow() { return attached; }
                public boolean hasFocus() { return focused; }
                public int getHeight() { return height; }
                public int getPaddingLeft() { return padLeft; }
                public int getPaddingTop() { return padTop; }
                public int getPaddingRight() { return padRight; }
                public int getPaddingBottom() { return padBottom; }
                public void setPadding(int l, int t, int r, int b) {
                    padLeft = l; padTop = t; padRight = r; padBottom = b;
                }
                public void getLocationInWindow(int[] loc) {
                    loc[0] = left;
                    int y = top;
                    ViewParent cur = parent;
                    while (cur instanceof View) {
                        View v = (View) cur;
                        y += v.top;
                        if (v instanceof android.widget.ScrollView) {
                            y -= ((android.widget.ScrollView) v).getScrollY();
                        }
                        cur = v.parent;
                    }
                    loc[1] = y;
                }
                public Resources getResources() { return resources; }
                public ViewTreeObserver getViewTreeObserver() { return vto; }
                public boolean post(Runnable r) { posted.add(r); return true; }
                public boolean postDelayed(Runnable r, long delay) { posted.add(r); return true; }
                public boolean removeCallbacks(Runnable r) { return posted.removeIf(x -> x == r); }
                public void flushPosted() {
                    List<Runnable> copy = new ArrayList<>(posted);
                    posted.clear();
                    for (Runnable r : copy) r.run();
                }
            }""",
        "android/view/ViewGroup.java": """package android.view;
            import java.util.*;
            public class ViewGroup extends View {
                public final List<View> children = new ArrayList<>();
                public void addView(View child) {
                    child.parent = this;
                    children.add(child);
                }
                public int getChildCount() { return children.size(); }
                public View getChildAt(int i) { return children.get(i); }
            }""",
        "android/widget/ScrollView.java": """package android.widget;
            import android.view.ViewGroup;
            public class ScrollView extends ViewGroup {
                public int scrollX = 0;
                public int scrollY = 0;
                public int smoothScrollCalls = 0;
                public int getScrollX() { return scrollX; }
                public int getScrollY() { return scrollY; }
                public void smoothScrollTo(int x, int y) {
                    scrollX = x;
                    scrollY = y;
                    smoothScrollCalls++;
                }
            }""",
        "android/view/WindowManager.java": """package android.view;
            public class WindowManager {
                public static class LayoutParams {
                    public static final int SOFT_INPUT_MASK_STATE = 0x0f;
                    public static final int SOFT_INPUT_ADJUST_RESIZE = 0x10;
                    public int softInputMode = 0;
                }
            }""",
        "android/view/Window.java": """package android.view;
            public class Window {
                public WindowManager.LayoutParams attrs = new WindowManager.LayoutParams();
                public int softInputMode = -1;
                public WindowManager.LayoutParams getAttributes() { return attrs; }
                public void setSoftInputMode(int mode) { softInputMode = mode; attrs.softInputMode = mode; }
            }""",
        "android/app/Activity.java": """package android.app;
            import android.view.View;
            import android.view.Window;
            public class Activity {
                public Window window = new Window();
                public View content;
                public View currentFocus;
                public Window getWindow() { return window; }
                public View findViewById(int id) { return id == android.R.id.content ? content : null; }
                public View getCurrentFocus() { return currentFocus; }
            }""",
        "androidx/core/graphics/Insets.java": """package androidx.core.graphics;
            public final class Insets {
                public final int left, top, right, bottom;
                public Insets(int l, int t, int r, int b) { left = l; top = t; right = r; bottom = b; }
            }""",
        "androidx/core/view/WindowInsetsCompat.java": """package androidx.core.view;
            import androidx.core.graphics.Insets;
            public class WindowInsetsCompat {
                public static final class Type {
                    public static int ime() { return 1; }
                    public static int systemBars() { return 2; }
                    public static int displayCutout() { return 4; }
                }
                public int imeBottom;
                public int barsBottom;
                public WindowInsetsCompat(int imeBottom, int barsBottom) {
                    this.imeBottom = imeBottom;
                    this.barsBottom = barsBottom;
                }
                public Insets getInsets(int mask) {
                    if ((mask & Type.ime()) != 0) return new Insets(0, 0, 0, imeBottom);
                    return new Insets(0, 0, 0, barsBottom);
                }
            }""",
        "androidx/core/view/OnApplyWindowInsetsListener.java": """package androidx.core.view;
            import android.view.View;
            public interface OnApplyWindowInsetsListener {
                WindowInsetsCompat onApplyWindowInsets(View v, WindowInsetsCompat insets);
            }""",
        "androidx/core/view/ViewCompat.java": """package androidx.core.view;
            import android.view.View;
            import java.util.*;
            public class ViewCompat {
                public static final Map<View, OnApplyWindowInsetsListener> listeners = new HashMap<>();
                public static WindowInsetsCompat rootInsets;
                public static int requestApplyCalls = 0;
                public static void setOnApplyWindowInsetsListener(View v, OnApplyWindowInsetsListener l) {
                    listeners.put(v, l);
                }
                public static void requestApplyInsets(View v) {
                    requestApplyCalls++;
                }
                public static WindowInsetsCompat getRootWindowInsets(View v) {
                    return rootInsets;
                }
                public static WindowInsetsCompat dispatch(View v, WindowInsetsCompat insets) {
                    rootInsets = insets;
                    OnApplyWindowInsetsListener l = listeners.get(v);
                    return l != null ? l.onApplyWindowInsets(v, insets) : insets;
                }
            }""",
        "org/example/kanamemory/KeyboardInsetsHarness.java": """package org.example.kanamemory;
            import android.app.Activity;
            import android.os.SystemClock;
            import android.view.*;
            import android.widget.ScrollView;
            import androidx.core.view.ViewCompat;
            import androidx.core.view.WindowInsetsCompat;

            public class KeyboardInsetsHarness {
                private static void check(boolean cond, String msg) {
                    if (!cond) throw new AssertionError("FAILED: " + msg);
                }

                public static void main(String[] args) {
                    // Build hierarchy matching Toga Android:
                    // parent -> content -> rootBox -> ScrollView -> hScroll -> nativeContent -> (input, preview)
                    Activity activity = new Activity();
                    activity.window.attrs.softInputMode = 0x02; // STATE_HIDDEN preserved
                    ViewGroup parent = new ViewGroup();
                    ViewGroup content = new ViewGroup();
                    parent.addView(content);
                    activity.content = content;

                    ScrollView sv = new ScrollView();
                    sv.top = 150;       // below header
                    sv.height = 1800;   // full viewport before IME
                    content.addView(sv);

                    ViewGroup hScroll = new ViewGroup();
                    hScroll.height = 2400;
                    sv.addView(hScroll);

                    ViewGroup nativeContent = new ViewGroup();
                    nativeContent.height = 2400;
                    hScroll.addView(nativeContent);

                    View input = new View();
                    input.top = 1000;   // window y = 1150 -> behind 900px IME viewport [150..1050]
                    input.height = 120;
                    input.focused = true;
                    nativeContent.addView(input);

                    View preview = new View();
                    preview.top = 1120;
                    preview.height = 0; // empty before typing
                    preview.attached = false;
                    nativeContent.addView(preview);

                    activity.currentFocus = input;

                    // 1. Install sets SOFT_INPUT_ADJUST_RESIZE preserving state bits and is idempotent.
                    KanaKeyboardInsets.install(activity);
                    check(activity.window.softInputMode == (0x02 | WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE),
                            "softInputMode should keep state mask and set ADJUST_RESIZE");
                    check(parent.vto.layoutListeners.size() == 1, "one layout listener installed");
                    check(parent.vto.focusListeners.size() == 1, "one focus listener installed");
                    KanaKeyboardInsets.install(activity);
                    check(parent.vto.layoutListeners.size() == 1, "re-install detaches previous layout listener");
                    check(parent.vto.focusListeners.size() == 1, "re-install detaches previous focus listener");

                    KanaKeyboardInsets.registerCompanion(input, preview);

                    // 2. IME opens (keyboard=972, bars=72 -> padding=900); insets returned unconsumed.
                    WindowInsetsCompat openInsets = new WindowInsetsCompat(972, 72);
                    WindowInsetsCompat returned = ViewCompat.dispatch(parent, openInsets);
                    check(returned == openInsets, "insets must not be consumed");
                    check(parent.padBottom == 900, "parent padded by keyboard - bars");

                    // Layout Pass 1: ScrollView still tall (1800) -> no premature scroll.
                    parent.vto.dispatchGlobalLayout();
                    check(sv.scrollY == 0, "no scroll while ScrollView has not shrunk yet");

                    // Layout Pass 2: Toga resizes ScrollView height to 900 -> viewport [150..1050].
                    // Focused [1150..1270] + 52dp reserve (156px) = 1426; bandBottom = 1050 - 36 = 1014.
                    // Expected scrollY = 1426 - 1014 = 412.
                    sv.height = 900;
                    parent.vto.dispatchGlobalLayout();
                    check(sv.scrollY == 412, "scrollY expected 412, got " + sv.scrollY);

                    // Duplicate layout / posted runnable inside dedup window does not re-trigger smoothScrollTo.
                    int callsBefore = sv.smoothScrollCalls;
                    parent.vto.dispatchGlobalLayout();
                    parent.flushPosted();
                    check(sv.smoothScrollCalls == callsBefore, "redundant smoothScrollTo deduplicated");

                    // 3. Long romaji wraps preview to 240px tall -> preview bottom = 1120+240+150-412 = 1098 > 1014.
                    preview.attached = true;
                    preview.height = 240;
                    KanaKeyboardInsets.ensureVisible(input);
                    parent.flushPosted();
                    // groupBottom = 150 + 1120 + 240 - 412 = 1098; delta = 1098 - 1014 = 84 -> targetY = 496.
                    check(sv.scrollY == 496, "multiline preview scrollY expected 496, got " + sv.scrollY);
                    int[] previewLoc = new int[2];
                    preview.getLocationInWindow(previewLoc);
                    check(previewLoc[1] + preview.height <= 1050 - 36, "preview must sit >=12dp above keyboard");

                    // 4. Manual scroll after resize window expires must NOT snap back on stray layout.
                    SystemClock.now += 1000L;
                    sv.scrollY = 100;
                    parent.vto.dispatchGlobalLayout();
                    check(sv.scrollY == 100, "manual user scroll must be preserved after resize window");

                    // 5. Typing again while scrolled away brings input + preview back into view.
                    KanaKeyboardInsets.ensureVisible(input);
                    parent.flushPosted();
                    check(sv.scrollY == 496, "typing after manual scroll restores visibility, got " + sv.scrollY);

                    // 6. Focus change to a second field while IME is already open scrolls to it.
                    View input2 = new View();
                    input2.top = 1500;
                    input2.height = 120;
                    input2.focused = true;
                    input.focused = false;
                    nativeContent.addView(input2);
                    activity.currentFocus = input2;
                    parent.vto.dispatchFocusChange(input, input2);
                    parent.flushPosted();
                    // input2 window bottom = 150 + 1500 + 120 - 496 = 1274; delta = 1274 - 1014 = 260 -> targetY = 756.
                    check(sv.scrollY == 756, "focus switch scrollY expected 756, got " + sv.scrollY);

                    // 7. Short prompt already inside viewport does not jump unnecessarily.
                    View topInput = new View();
                    topInput.top = 200;
                    topInput.height = 120;
                    topInput.focused = true;
                    input2.focused = false;
                    nativeContent.addView(topInput);
                    activity.currentFocus = topInput;
                    sv.scrollY = 0;
                    parent.vto.dispatchFocusChange(input2, topInput);
                    parent.flushPosted();
                    check(sv.scrollY == 0, "short prompt already visible must stay at scrollY 0");

                    // 8. Huge preview taller than viewport keeps input top pinned at bandTop (>= svTop + 12dp).
                    int pinned = KanaKeyboardInsets.computeScrollTargetY(
                            0, 150, 1050, 500, 620, 2000, 156, 36, 36, 2000);
                    check(pinned == 314, "huge preview must not push input above bandTop, got " + pinned);

                    // 9. Input scrolled above bandTop scrolls UP to reveal it.
                    int scrolledUp = KanaKeyboardInsets.computeScrollTargetY(
                            400, 150, 1050, 80, 200, 320, 156, 36, 36, 2000);
                    check(scrolledUp == 294, "input above bandTop must scroll up to 294, got " + scrolledUp);

                    // 10. Closing IME resets padding to 0 without scrolling.
                    sv.scrollY = 200;
                    ViewCompat.dispatch(parent, new WindowInsetsCompat(0, 72));
                    check(parent.padBottom == 0, "closing IME clears parent padding");
                    parent.vto.dispatchGlobalLayout();
                    check(sv.scrollY == 200, "closing IME must not scroll");

                    System.out.println("KanaKeyboardInsets native tests passed");
                }
            }""",
    }

    for name, text in sources.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    target = tmp_path / "org/example/kanamemory/KanaKeyboardInsets.java"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "app/native/java/org/example/kanamemory/KanaKeyboardInsets.java", target)

    compiled = subprocess.run(
        [javac, "-encoding", "UTF-8", "-d", "classes", *sources, "org/example/kanamemory/KanaKeyboardInsets.java"],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    checked = subprocess.run(
        [java, "-cp", "classes", "org.example.kanamemory.KeyboardInsetsHarness"],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert "KanaKeyboardInsets native tests passed" in checked.stdout


def test_answer_focus_waits_for_mount_and_does_not_overwrite_or_steal(monkeypatch):
    import asyncio

    queued = []
    loop = SimpleNamespace(call_soon=lambda fn, n: queued.append((fn, n)),
                           call_later=lambda delay, fn, n: queued.append((fn, n)))
    monkeypatch.setattr(asyncio, "get_running_loop", lambda: loop)
    monkeypatch.setattr(ui_components, "current_platform", "android")
    monkeypatch.setattr(ui_components, "keep_above_keyboard", Mock())
    view = Mock()
    view.isAttachedToWindow.side_effect = [False, True]
    manager = view.getContext.return_value.getSystemService.return_value
    field = SimpleNamespace(enabled=True, readonly=False, value="pa-th", _impl=SimpleNamespace(native=view))

    def tick():
        fn, count = queued.pop()
        fn(count)

    ui_components.focus_answer(field, lambda: True)
    tick()
    view.requestFocus.assert_not_called()
    tick()
    manager.showSoftInput.assert_called_once_with(view, 1)
    assert field.value == "pa-th" and not queued
    ui_components.focus_answer(field, lambda: False)
    tick()
    ui_components.focus_answer(field, lambda: True)
    field.readonly = True
    tick()
    ui_components.focus_answer(field, lambda: True)
    assert not queued
    view.requestFocus.assert_called_once()


def test_answer_focus_respects_touch_exploration_and_latest_explicit_request(setup_app, monkeypatch):
    import asyncio

    from support.fake_ui import View

    queued = []
    loop = SimpleNamespace(call_soon=lambda fn, n: queued.append((fn, n)),
                           call_later=lambda delay, fn, n: queued.append((fn, n)))
    monkeypatch.setattr(asyncio, "get_running_loop", lambda: loop)
    monkeypatch.setattr(ui_components, "current_platform", "android")
    native = Mock()
    ime = Mock()
    manager = SimpleNamespace(isTouchExplorationEnabled=lambda: True)
    native.getContext.return_value.getSystemService.side_effect = {"accessibility": manager, "input_method": ime}.get
    monkeypatch.setattr(View, "_impl", SimpleNamespace(native=native), raising=False)
    monkeypatch.setattr(ui_components, "keep_above_keyboard", Mock())

    def run():
        fn, ticks = queued.pop(0)
        fn(ticks)

    field, controls = answer_controls(ui_components, _synthetic_cloze_question(), "x",
                                      Mock(), lambda: True, system_japanese=True)
    ui_components.focus_answer(field, lambda: True)
    run()
    native.requestFocus.assert_not_called()
    assert field.value == "x" and field in controls

    # The native bridge scrolls on a real focus request. Only the newest requested show may run.
    ui_components.focus_answer(field, lambda: True, user_initiated=True)
    ui_components.focus_answer(field, lambda: True, user_initiated=True)
    run()
    native.requestFocus.assert_not_called()
    run()
    ime.showSoftInput.assert_called_once_with(native, 1)
    assert field.value == "x" and not queued


@pytest.mark.parametrize("narrow", [False, True])
def test_optional_short_reply_keeps_reading_and_action_order(setup_app, monkeypatch, narrow):
    from kanamemory.course_line.listening import ListeningActions, ListeningView
    from kanamemory.course_line.ui.listening_pages import listening_panel
    from support.fake_ui import View

    original = ui_components.col, ui_components.row
    companion = Mock()
    spoken = []

    def box(make, axis):
        def build(*children, **kwargs):
            result = make(*children, **kwargs)
            result.axis = axis
            return result
        return build

    monkeypatch.setattr(ui_components, "col", box(original[0], "vertical"))
    monkeypatch.setattr(ui_components, "row", box(original[1], "horizontal"))
    monkeypatch.setattr(ui_components, "current_platform", "android")
    monkeypatch.setattr(ui_components, "narrow_controls", lambda: narrow)
    monkeypatch.setattr(ui_components, "bind_keyboard_companion", companion)
    monkeypatch.setattr(ui_components, "announce_changes", lambda widget, **kw: spoken.append((widget, kw)))
    monkeypatch.setattr(View, "_impl", SimpleNamespace(native=Mock()), raising=False)
    actions = Mock(spec=list(ListeningActions.__annotations__))
    options = [("えき", "駅"), ("ふね", "船")]
    before = ListeningView.restore({}, heard=False)
    (panel, *_), render = listening_panel(options, text_role="study", cue=lambda: "", skip_label="退出",
                                          actions=actions, initial=before)
    reply = before.playback_saved(reply_prompt="去了哪里？")
    render(reply)
    heading, field_row, note, buttons = panel.children
    field, = field_row.children
    assert heading.text == "去了哪里？" and field.placeholder == "中文或日文均可"
    assert buttons.axis == ("vertical" if narrow else "horizontal")
    assert [button.text for button in buttons.children] == ["记下短答", "直接看选项"]
    companion.assert_called_once_with(field, note, buttons.children[0] if narrow else buttons)
    assert spoken == [(heading, {"heading": True}), (note, {})]
    render(reply)
    assert panel.children == [heading, field_row, note, buttons]


def test_phone_dock_and_atomic_option_order(setup_app, monkeypatch):
    from kanamemory import text_layout
    from kanamemory.course_line.listening import ListeningActions, ListeningView
    from kanamemory.course_line.ui.listening_pages import listening_panel

    monkeypatch.setattr(ui_components, "current_platform", "android")
    monkeypatch.setattr(text_layout, "has_dock_space", lambda: True)
    assert ui_components.answer_dock(ui_components.col())._answer_dock
    monkeypatch.setattr(text_layout, "has_dock_space", lambda: False)
    assert not ui_components.answer_dock(ui_components.col())._answer_dock
    values = ["乙", "甲", "丙", "丁"]
    published = []
    sync = ui_components.sync_children

    def publish(slot, rows):
        sync(slot, rows)
        published.append([w.text for w in slot.children if w.text in values])

    monkeypatch.setattr(ui_components, "sync_children", publish)
    actions = Mock(spec=list(ListeningActions.__annotations__))
    initial = ListeningView.restore({}, heard=False)
    replay = Mock()
    children, render = listening_panel([(v, v) for v in values], text_role="study", cue=lambda: "",
                                       skip_label="跳过", actions=actions, initial=initial, replay=replay)
    skip, play = children[-1].children
    assert [skip.text, play.text] == ["跳过", "🔊"]
    play.on_press(play)
    replay.assert_called_once_with(play)
    actions.skip.assert_not_called()
    preview = initial.preview_saved()
    render(preview)
    lead, *buttons = children[0].children
    assert not any(button.enabled for button in buttons)
    buttons[0].on_press(buttons[0])
    actions.submit.assert_not_called()
    render(preview.playback_saved())
    assert children[0].children == [lead, *buttons]
    assert lead.text == "播放完成，可作答。" and all(button.enabled for button in buttons)
    assert published == [[], values, values]
    for btn in children[0].children:
        if btn.text in values:
            btn.on_press(btn)
    assert [call.args[0] for call in actions.submit.call_args_list] == values
    assert children[-1].children == [skip, play]


@pytest.mark.parametrize("system_japanese", [True, False])
def test_android_annotated_gap_keeps_a_single_focused_editor_and_the_public_ruby(setup_app, monkeypatch, system_japanese):
    from support.fake_ui import View
    from kanamemory import answer_input_ui

    monkeypatch.setattr(ui_components, "current_platform", "android")
    monkeypatch.setattr(answer_input_ui, "keep_above_keyboard", lambda w: None)
    monkeypatch.setattr(answer_input_ui, "_describe_key", lambda *args: None)
    monkeypatch.setattr(ui_components, "focus_answer", lambda *args, **kwargs: None)
    parts = ("友達", "（　）", "名前は、田中です。")
    question = dict(_synthetic_cloze_question(), prompt="".join(parts), task="补全句子。", answer="の",
                    accepted_answers=["の"])
    segments = [{"surface": "友達", "reading": "ともだち", "accent_number": 0},
                {"surface": "（　）"}, {"surface": "名前", "reading": "なまえ"}, {"surface": "は、"},
                {"surface": "田中", "reading": "たなか"}, {"surface": "です。"}]
    prompt = View(text=question["prompt"])
    prompt._feedback_fragment = {"kind": "question_prompt", "plan": {"prompt": question["prompt"], "segments": segments}}
    drafts = []
    submit = View(text="提交")
    field, controls = answer_controls(ui_components, question, "n", lambda w: drafts.append(w.value),
                                      lambda: True, gap=(parts, prompt), system_japanese=system_japanese,
                                      submit_control=submit)
    sentence = controls[0]
    assert sentence.children[1] is field and field.value == "n"
    assert controls.count(submit) == 1 and list(descendants(View(*controls))).count(field) == 1
    assert "ともだち⓪" in text_of(sentence) and "たなか" in text_of(sentence)
    assert "（" not in text_of(sentence) and "の" not in text_of(sentence)
    assert sentence._feedback_fragment["plan"]["prompt"] == question["prompt"]
    before = sentence._gap_width
    for raw in ("arigatougozaimasu", "no"):
        field.value = raw
        field.on_change(field)
        assert sentence.children[1] is field
        assert (sentence._gap_width > before) == (len(raw) > 2)
    assert drafts == ["ありがとうございます", "の"]
    assert field.inline_kana.source == "no"
    assert "固定假名" not in text_of(View(*controls))
    field.value = "のsj"
    field.on_change(field)
    assert "拼写有误" in text_of(View(*controls))
    assert not answer_input_ui.prepare_submission(question, field.value, None, field=field)[0]
    if system_japanese:
        field.value = field.value[:-1]
        field.on_change(field)
    else:
        back = next(w for w in descendants(View(*controls)) if w.text == "⌫")
        back.on_press(back)
    assert field.value == "の" and "拼写有误" not in text_of(View(*controls))
    assert answer_input_ui.prepare_submission(question, field.value, None, field=field) == (True, "の")
    if not system_japanese:
        clear = next(w for w in descendants(View(*controls)) if w.text == "清空")
        clear.on_press(clear)
        assert not field.value and drafts[-1] == ""


@pytest.mark.parametrize(("keys", "expected", "erased"), [
    ("shi", "し", ""), ("ky", "ky", "k"), ("kya", "きゃ", "き"),
    ("gakkou", "がっこう", "がっこ"), ("konnichiha", "こんにちは", "こんにち"),
    ("kan", "かn", "か"), ("kan'i", "かんい", "かん"), ("nn", "ん", ""),
    ("nna", "んな", "ん"), ("nnnya", "んにゃ", "んに"), ("matcha", "まっちゃ", "まっち"),
    ("omoimasj", "おもいまsj", "おもいま"), ("kaqxx", "かqxx", "か"),
    ("watashiは猫", "わたしは猫", "わたしは"), ("ＫＡ", "か", ""),
])
def test_inline_keyboard_deletes_visible_characters_or_one_bad_run(keys, expected, erased):
    from kanamemory.romaji_input import InlineKana

    draft = InlineKana("", "hiragana")
    for key in keys:
        draft.update(draft.text + key, draft.caret + 1, "hiragana")
    assert draft.text == expected
    assert InlineKana(draft.source, "hiragana").text == expected
    draft.update(draft.text[:-1], draft.caret - 1, "hiragana")
    assert draft.text == erased
    assert InlineKana(draft.source, "hiragana").text == erased


def test_inline_keyboard_keeps_valid_suffix_and_edits_around_the_caret():
    from kanamemory.romaji_input import InlineKana
    from kanamemory.inline_gap_ui import _units

    draft = InlineKana("kasjshi", "hiragana")
    assert draft.text == "かsjし" and [m[0] for m in draft.errors()] == ["sj"]
    draft.update("かsし", 2, "hiragana")
    assert draft.text == "かし" and draft.caret == 1
    draft.update("かnし", 2, "hiragana")
    assert draft.text == "かnし" and not list(draft.errors())
    draft.update("かnoし", 3, "hiragana")
    assert draft.text == "かのし" and draft.caret == 2
    draft.update("かkameし", 5, "katakana")
    assert draft.text == "かカメし" and draft.caret == 3
    assert _units("𠮷の") == 3


@pytest.mark.parametrize(("keys", "kana"), [
    ("nn", "ん"), ("n'i", "んい"), ("nka", "んか"), ("nna", "んな"),
    ("kka", "っか"), ("tcha", "っちゃ"), ("shi", "し"),
])
def test_inline_typo_never_swallows_a_following_syllable(keys, kana):
    from kanamemory.romaji_input import InlineKana

    draft = InlineKana("kasj", "hiragana")
    for key in keys:
        draft.update(draft.text + key, draft.caret + 1, "hiragana")
    assert draft.text == "かsj" + kana
    draft.update("かs" + kana, 2, "hiragana")
    assert draft.text == "か" + kana and draft.caret == 1


def test_inline_all_keyboard_spellings_can_be_typed_and_erased_without_stray_letters():
    from kanamemory.romaji_input import InlineKana, _KEYBOARD, katakana

    for script in ("hiragana", "katakana"):
        for keys, kana in _KEYBOARD.items():
            draft = InlineKana("前", script)
            for key in keys:
                draft.update(draft.text + key, draft.caret + 1, script)
                assert not list(draft.errors()), (keys, draft.text)
            expected = "前" + (katakana(kana) if script == "katakana" else kana)
            assert draft.text == expected, keys
            for end in range(len(expected) - 1, 0, -1):
                draft.update(draft.text[:-1], end, script)
                assert draft.text == expected[:end] and draft.source == draft.text, keys

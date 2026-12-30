package org.example.kanamemory;

import android.app.Activity;
import android.os.SystemClock;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewParent;
import android.view.ViewTreeObserver;
import android.view.Window;
import android.view.WindowManager;
import android.widget.ScrollView;

import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsCompat;

import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.WeakHashMap;

/**
 * Keeps the app content, focused input field, and registered kana preview above
 * the soft keyboard.
 *
 * Target SDK 35+ forces edge-to-edge, so adjustResize no longer shrinks the
 * window, and the Briefcase MainActivity only reserves the system bars. Its
 * listener stays on the content view; this one pads that view's parent by the
 * part of the keyboard the system bar margin does not already cover, and
 * scrolls the enclosing ScrollView so both the focused field and any companion
 * preview below it stay visible above the IME.
 */
public final class KanaKeyboardInsets {
    private static final int MARGIN_TOP_DP = 12;
    private static final int MARGIN_BOTTOM_DP = 12;
    private static final int PREVIEW_RESERVE_DP = 52;
    private static final long IME_RESIZE_WINDOW_MS = 600L;
    private static final long REVEAL_WINDOW_MS = 350L;
    private static final long SMOOTH_DEDUP_MS = 350L;
    private static final long DELAYED_CHECK_MS = 80L;

    private static final Object LOCK = new Object();
    private static final WeakHashMap<View, WindowState> STATES = new WeakHashMap<>();
    private static final WeakHashMap<View, List<WeakReference<View>>> COMPANIONS = new WeakHashMap<>();

    private KanaKeyboardInsets() {
    }

    private static final class WindowState {
        final WeakReference<Activity> activityRef;
        final WeakReference<View> parentRef;
        ViewTreeObserver.OnGlobalLayoutListener layoutListener;
        ViewTreeObserver.OnGlobalFocusChangeListener focusListener;
        Runnable immediateScroll;
        Runnable delayedScroll;
        int imePadding;
        long pendingScrollUntilMs;
        WeakReference<ScrollView> lastScrollViewRef = new WeakReference<>(null);
        int lastTargetY;
        long lastScrollMs;

        WindowState(Activity activity, View parent) {
            this.activityRef = new WeakReference<>(activity);
            this.parentRef = new WeakReference<>(parent);
        }
    }

    @SuppressWarnings("deprecation")
    public static void install(Activity activity) {
        if (activity == null) {
            return;
        }
        Window window = activity.getWindow();
        if (window != null) {
            WindowManager.LayoutParams attrs = window.getAttributes();
            int stateMask = attrs != null ? (attrs.softInputMode & WindowManager.LayoutParams.SOFT_INPUT_MASK_STATE) : 0;
            window.setSoftInputMode(stateMask | WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        }
        View content = activity.findViewById(android.R.id.content);
        if (content == null || !(content.getParent() instanceof View)) {
            return;
        }
        View parent = (View) content.getParent();
        WindowState previous;
        WindowState state = new WindowState(activity, parent);
        synchronized (LOCK) {
            previous = STATES.put(parent, state);
        }
        detachListeners(parent, previous);

        ViewCompat.setOnApplyWindowInsetsListener(parent, (view, insets) -> {
            int keyboard = insets.getInsets(WindowInsetsCompat.Type.ime()).bottom;
            int bars = insets.getInsets(WindowInsetsCompat.Type.systemBars()
                    | WindowInsetsCompat.Type.displayCutout()).bottom;
            int padding = Math.max(0, keyboard - bars);
            if (view.getPaddingBottom() != padding) {
                view.setPadding(view.getPaddingLeft(), view.getPaddingTop(), view.getPaddingRight(), padding);
            }
            boolean changed = padding != state.imePadding;
            state.imePadding = padding;
            if (padding > 0) {
                if (changed) {
                    state.lastScrollMs = 0L;
                    armScroll(state, view, null, IME_RESIZE_WINDOW_MS);
                }
            } else {
                state.pendingScrollUntilMs = 0L;
                cancelPosted(view, state);
            }
            // Not consumed: MainActivity's listener still needs these insets.
            return insets;
        });

        state.layoutListener = () -> {
            if (state.imePadding <= 0) {
                return;
            }
            if (SystemClock.uptimeMillis() > state.pendingScrollUntilMs) {
                return;
            }
            View focused = currentFocused(state);
            if (focused != null) {
                scrollFocusedIntoView(state, focused);
            }
        };

        state.focusListener = (oldFocus, newFocus) -> {
            if (newFocus != null && state.imePadding > 0) {
                state.lastScrollMs = 0L;
                armScroll(state, parent, newFocus, REVEAL_WINDOW_MS);
            }
        };

        ViewTreeObserver vto = parent.getViewTreeObserver();
        if (vto != null && vto.isAlive()) {
            vto.addOnGlobalLayoutListener(state.layoutListener);
            vto.addOnGlobalFocusChangeListener(state.focusListener);
        }
        ViewCompat.requestApplyInsets(parent);
    }

    /**
     * Associates a companion view (such as a live kana preview or status label
     * immediately below an input field) so scrolling keeps both visible above
     * the soft keyboard.
     */
    public static void registerCompanion(View input, View companion) {
        if (input == null || companion == null) {
            return;
        }
        synchronized (LOCK) {
            List<WeakReference<View>> list = COMPANIONS.get(input);
            if (list == null) {
                list = new ArrayList<>(3);
                COMPANIONS.put(input, list);
            }
            Iterator<WeakReference<View>> it = list.iterator();
            while (it.hasNext()) {
                View existing = it.next().get();
                if (existing == null) {
                    it.remove();
                } else if (existing == companion) {
                    return;
                }
            }
            list.add(new WeakReference<>(companion));
        }
    }

    /**
     * Requests a scroll check when the input field's companion preview appears
     * or grows (for example, wrapping onto another line) while the soft keyboard
     * is open.
     */
    public static void ensureVisible(View target) {
        if (target == null || !target.isAttachedToWindow() || !target.hasFocus()) {
            return;
        }
        WindowState state = findState(target);
        if (state != null) {
            if (state.imePadding <= 0) {
                int fallbackIme = imePaddingOf(ViewCompat.getRootWindowInsets(target));
                if (fallbackIme <= 0) {
                    return;
                }
                state.imePadding = fallbackIme;
            }
            View parent = state.parentRef.get();
            if (parent != null) {
                state.lastScrollMs = 0L;
                armScroll(state, parent, target, REVEAL_WINDOW_MS);
            }
            return;
        }
        if (imePaddingOf(ViewCompat.getRootWindowInsets(target)) > 0) {
            target.post(() -> scrollFocusedIntoView(null, target));
        }
    }

    /**
     * Pure scroll calculation exposed package-wide for deterministic JVM tests.
     */
    static int computeScrollTargetY(
            int scrollY,
            int svTop,
            int svBottom,
            int focusedTop,
            int focusedBottom,
            int companionBottom,
            int reservePx,
            int marginTop,
            int marginBottom,
            int maxScroll) {
        int visibleHeight = svBottom - svTop;
        if (visibleHeight <= 0 || focusedBottom <= focusedTop) {
            return clampScroll(scrollY, maxScroll);
        }
        int groupBottom = focusedBottom + Math.max(0, reservePx);
        if (companionBottom > groupBottom) {
            groupBottom = companionBottom;
        }
        int bandTop = svTop + Math.max(0, marginTop);
        int bandBottom = svBottom - Math.max(0, marginBottom);
        if (bandBottom <= bandTop) {
            bandTop = svTop;
            bandBottom = svBottom;
        }

        int delta = 0;
        if (focusedTop < bandTop) {
            delta = focusedTop - bandTop;
        } else if (groupBottom > bandBottom) {
            int neededDown = groupBottom - bandBottom;
            int maxDown = Math.max(0, focusedTop - bandTop);
            delta = Math.min(neededDown, maxDown);
        }
        return clampScroll(scrollY + delta, maxScroll);
    }

    private static int clampScroll(int value, int maxScroll) {
        int bound = Math.max(0, maxScroll);
        if (value < 0) {
            return 0;
        }
        return Math.min(value, bound);
    }

    private static void detachListeners(View parent, WindowState previous) {
        if (previous == null) {
            return;
        }
        cancelPosted(parent, previous);
        ViewTreeObserver vto = parent.getViewTreeObserver();
        if (vto != null && vto.isAlive()) {
            if (previous.layoutListener != null) {
                vto.removeOnGlobalLayoutListener(previous.layoutListener);
            }
            if (previous.focusListener != null) {
                vto.removeOnGlobalFocusChangeListener(previous.focusListener);
            }
        }
    }

    private static void cancelPosted(View host, WindowState state) {
        if (state.immediateScroll != null) {
            host.removeCallbacks(state.immediateScroll);
            state.immediateScroll = null;
        }
        if (state.delayedScroll != null) {
            host.removeCallbacks(state.delayedScroll);
            state.delayedScroll = null;
        }
    }

    private static void armScroll(WindowState state, View host, View explicitFocus, long windowMs) {
        long now = SystemClock.uptimeMillis();
        long until = now + windowMs;
        if (until > state.pendingScrollUntilMs) {
            state.pendingScrollUntilMs = until;
        }
        cancelPosted(host, state);
        Runnable run = () -> {
            if (state.imePadding <= 0) {
                return;
            }
            View target = explicitFocus != null && explicitFocus.hasFocus()
                    ? explicitFocus
                    : currentFocused(state);
            if (target != null) {
                scrollFocusedIntoView(state, target);
            }
        };
        state.immediateScroll = run;
        state.delayedScroll = run;
        host.post(run);
        host.postDelayed(run, DELAYED_CHECK_MS);
    }

    private static View currentFocused(WindowState state) {
        Activity activity = state.activityRef.get();
        return activity != null ? activity.getCurrentFocus() : null;
    }

    private static WindowState findState(View view) {
        ViewParent cursor = view.getParent();
        synchronized (LOCK) {
            while (cursor instanceof View) {
                WindowState state = STATES.get(cursor);
                if (state != null) {
                    return state;
                }
                cursor = cursor.getParent();
            }
        }
        return null;
    }

    private static int imePaddingOf(WindowInsetsCompat insets) {
        if (insets == null) {
            return 0;
        }
        int keyboard = insets.getInsets(WindowInsetsCompat.Type.ime()).bottom;
        int bars = insets.getInsets(WindowInsetsCompat.Type.systemBars()
                | WindowInsetsCompat.Type.displayCutout()).bottom;
        return Math.max(0, keyboard - bars);
    }

    private static ScrollView findScrollView(View view) {
        ViewParent cursor = view.getParent();
        while (cursor != null) {
            if (cursor instanceof ScrollView) {
                return (ScrollView) cursor;
            }
            cursor = cursor.getParent();
        }
        return null;
    }

    private static int contentHeightOf(ScrollView sv) {
        if (sv.getChildCount() <= 0) {
            return 0;
        }
        View child = sv.getChildAt(0);
        int height = child.getHeight();
        if (child instanceof ViewGroup) {
            ViewGroup vg = (ViewGroup) child;
            for (int i = 0; i < vg.getChildCount(); i++) {
                height = Math.max(height, vg.getChildAt(i).getHeight());
            }
        }
        return height;
    }

    private static int dp(View view, int dips) {
        float density = 1f;
        if (view.getResources() != null && view.getResources().getDisplayMetrics() != null) {
            density = view.getResources().getDisplayMetrics().density;
        }
        return Math.round(dips * density);
    }

    private static void scrollFocusedIntoView(WindowState state, View focused) {
        if (focused == null || !focused.isAttachedToWindow()) {
            return;
        }
        ScrollView sv = findScrollView(focused);
        if (sv == null || sv.getHeight() <= 0) {
            return;
        }
        int[] svLoc = new int[2];
        int[] focusedLoc = new int[2];
        sv.getLocationInWindow(svLoc);
        focused.getLocationInWindow(focusedLoc);

        int svTop = svLoc[1] + sv.getPaddingTop();
        int svBottom = svLoc[1] + sv.getHeight() - sv.getPaddingBottom();
        int focusedTop = focusedLoc[1];
        int focusedBottom = focusedLoc[1] + focused.getHeight();

        boolean hasCompanions = false;
        int companionBottom = Integer.MIN_VALUE;
        List<View> aliveCompanions = snapshotCompanions(focused);
        if (!aliveCompanions.isEmpty()) {
            hasCompanions = true;
            int[] compLoc = new int[2];
            for (View companion : aliveCompanions) {
                if (companion.isAttachedToWindow()
                        && companion.getVisibility() == View.VISIBLE
                        && companion.getHeight() > 0
                        && findScrollView(companion) == sv) {
                    companion.getLocationInWindow(compLoc);
                    companionBottom = Math.max(companionBottom, compLoc[1] + companion.getHeight());
                }
            }
        }

        int reservePx = hasCompanions ? dp(focused, PREVIEW_RESERVE_DP) : 0;
        int visibleHeight = svBottom - svTop;
        int maxScroll = Math.max(0, contentHeightOf(sv) - visibleHeight);
        int currentY = sv.getScrollY();
        int targetY = computeScrollTargetY(
                currentY,
                svTop,
                svBottom,
                focusedTop,
                focusedBottom,
                companionBottom,
                reservePx,
                dp(focused, MARGIN_TOP_DP),
                dp(focused, MARGIN_BOTTOM_DP),
                maxScroll);

        if (Math.abs(targetY - currentY) <= 2) {
            return;
        }
        long now = SystemClock.uptimeMillis();
        if (state != null
                && state.lastScrollViewRef.get() == sv
                && state.lastTargetY == targetY
                && (now - state.lastScrollMs) < SMOOTH_DEDUP_MS) {
            return;
        }
        if (state != null) {
            state.lastScrollViewRef = new WeakReference<>(sv);
            state.lastTargetY = targetY;
            state.lastScrollMs = now;
        }
        sv.smoothScrollTo(sv.getScrollX(), targetY);
    }

    private static List<View> snapshotCompanions(View input) {
        List<View> result = new ArrayList<>();
        synchronized (LOCK) {
            List<WeakReference<View>> refs = COMPANIONS.get(input);
            if (refs == null) {
                return result;
            }
            Iterator<WeakReference<View>> it = refs.iterator();
            while (it.hasNext()) {
                View view = it.next().get();
                if (view == null) {
                    it.remove();
                } else {
                    result.add(view);
                }
            }
            if (refs.isEmpty()) {
                COMPANIONS.remove(input);
            }
        }
        return result;
    }
}

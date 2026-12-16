package org.example.kanamemory;

import android.os.SystemClock;
import android.util.Log;
import android.view.ActionMode;
import android.view.KeyEvent;
import android.view.KeyboardShortcutGroup;
import android.view.Menu;
import android.view.MenuItem;
import android.view.MotionEvent;
import android.view.SearchEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewTreeObserver;
import android.view.Window;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.widget.EditText;

import androidx.appcompat.app.AppCompatActivity;
import androidx.lifecycle.Lifecycle;
import androidx.lifecycle.LifecycleEventObserver;
import androidx.lifecycle.LifecycleOwner;

import java.util.List;

/**
 * Window-level horizontal swipe detector for browse pages, with edge exclusion,
 * vertical-scroll protection, button-click cancellation, and monotonic cooldown debounce.
 */
public final class KanaSwipeHandler implements Window.Callback, LifecycleEventObserver {
    public interface Handler {
        boolean onSwipe(int direction);
    }

    public static final int PREV = -1;
    public static final int NEXT = 1;

    private static final float EDGE_SLOP_DP = 20f;
    private static final float VERTICAL_CANCEL_DP = 24f;
    private static final float LOCK_SLOP_DP = 28f;
    private static final float MIN_DISTANCE_DP = 64f;
    private static final float FLING_DISTANCE_DP = 40f;
    private static final float MIN_FLING_VELOCITY_DP_PER_SEC = 400f;
    private static final float LOCK_RATIO = 1.6f;
    private static final float TRIGGER_RATIO = 1.5f;
    private static final float VERTICAL_RATIO = 0.8f;
    private static final long MAX_GESTURE_MS = 900L;
    public static final long DEFAULT_COOLDOWN_MS = 380L;
    private static final int NO_POINTER = -1;

    private AppCompatActivity activity;
    private Window window;
    private Window.Callback base;
    private Handler handler;
    private View targetView;
    private final float density;
    private final long cooldownMs;
    private boolean removed;
    private boolean swipeEnabled;

    // Touch timestamps and uptimeMillis share the same clock. Never replay a tap
    // queued during the first frame, even if the main thread was busy until later.
    private static final long ANSWER_GUARD_MS = 100L;
    private AnswerFrame pendingFrame;
    private long answerReadyAt;
    private boolean discardTouch;

    private boolean tracking;
    private boolean horizontalLocked;
    private boolean dispatching;
    private int pointerId = NO_POINTER;
    private float downX;
    private float downY;
    private long downTimeMs;
    private long lastTriggerUptimeMs;

    public KanaSwipeHandler(AppCompatActivity activity, Handler handler, View targetView, float density) {
        this(activity, handler, targetView, density, DEFAULT_COOLDOWN_MS);
    }

    public KanaSwipeHandler(
            AppCompatActivity activity,
            Handler handler,
            View targetView,
            float density,
            long cooldownMs
    ) {
        if (activity == null || handler == null || !(density > 0) || Float.isInfinite(density)) {
            throw new IllegalArgumentException("Valid activity, handler, and density required");
        }
        Window win = activity.getWindow();
        if (win == null || win.getCallback() == null) {
            throw new IllegalStateException("Activity window callback unavailable");
        }
        this.activity = activity;
        this.window = win;
        this.base = win.getCallback();
        this.handler = handler;
        this.targetView = targetView;
        this.density = density;
        this.cooldownMs = Math.max(0L, cooldownMs);
        this.lastTriggerUptimeMs = -this.cooldownMs;
        win.setCallback(this);
        activity.getLifecycle().addObserver(this);
    }

    public void setSwipeEnabled(boolean enabled) {
        swipeEnabled = !removed && enabled;
        if (!swipeEnabled) {
            resetGesture();
        }
    }

    public void setTargetView(View view) {
        targetView = view;
    }

    /** Called on the UI thread after replacing the contents of the answer slot. */
    public void setAnswerCard(boolean entering) {
        if (pendingFrame != null) {
            pendingFrame.detach();
            pendingFrame = null;
        }
        answerReadyAt = 0L;
        if (entering && !removed && targetView != null) {
            pendingFrame = new AnswerFrame(targetView.getViewTreeObserver());
            pendingFrame.observer.addOnDrawListener(pendingFrame);
            targetView.invalidate();
        }
    }

    private final class AnswerFrame implements ViewTreeObserver.OnDrawListener, Runnable {
        final ViewTreeObserver observer;
        boolean posted;

        AnswerFrame(ViewTreeObserver observer) {
            this.observer = observer;
        }

        void detach() {
            if (observer.isAlive()) {
                observer.removeOnDrawListener(this);
            }
        }

        @Override public void onDraw() {
            if (pendingFrame != this || posted) return;
            // Listener removal is forbidden inside onDraw. Run after this traversal.
            posted = targetView.post(this);
        }

        @Override public void run() {
            if (pendingFrame != this) return;
            detach();
            pendingFrame = null;
            answerReadyAt = SystemClock.uptimeMillis() + ANSWER_GUARD_MS;
        }
    }

    private boolean blocksAnswer(long time) {
        return pendingFrame != null || time < answerReadyAt;
    }

    // An IME Done action may bypass dispatchKeyEvent entirely.
    public static boolean blocksEditorAction(Window window) {
        Window.Callback callback = window.getCallback();
        return callback instanceof KanaSwipeHandler
                && ((KanaSwipeHandler) callback).blocksAnswer(SystemClock.uptimeMillis());
    }

    private boolean discardAnswerTouch(MotionEvent event) {
        int action = event.getActionMasked();
        if (action == MotionEvent.ACTION_DOWN) {
            discardTouch = blocksAnswer(event.getEventTime())
                    && isInsideView(targetView, event.getRawX(), event.getRawY());
        }
        if (!discardTouch) return false;
        if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
            discardTouch = false;
        }
        return true;
    }

    private void resetGesture() {
        tracking = false;
        horizontalLocked = false;
        pointerId = NO_POINTER;
    }

    private float dp(float value) {
        return value * density;
    }

    private boolean isInsideView(View view, float rawX, float rawY) {
        if (view == null || view.getVisibility() != View.VISIBLE) {
            return false;
        }
        int width = view.getWidth();
        int height = view.getHeight();
        if (width <= 0 || height <= 0) {
            return false;
        }
        int[] loc = new int[2];
        view.getLocationOnScreen(loc);
        return rawX >= loc[0] && rawX <= loc[0] + width && rawY >= loc[1] && rawY <= loc[1] + height;
    }

    private boolean hasHorizontalConsumer(View root, float rawX, float rawY) {
        if (root == null || root.getVisibility() != View.VISIBLE || !isInsideView(root, rawX, rawY)) {
            return false;
        }
        if (root instanceof EditText) {
            return true;
        }
        if (root.canScrollHorizontally(-1) || root.canScrollHorizontally(1)) {
            return true;
        }
        if (root instanceof ViewGroup) {
            ViewGroup group = (ViewGroup) root;
            for (int i = group.getChildCount() - 1; i >= 0; i--) {
                if (hasHorizontalConsumer(group.getChildAt(i), rawX, rawY)) {
                    return true;
                }
            }
        }
        return false;
    }

    private void sendCancelToBase(MotionEvent source) {
        Window.Callback currentBase = base;
        if (currentBase == null) {
            return;
        }
        MotionEvent cancel = MotionEvent.obtain(source);
        cancel.setAction(MotionEvent.ACTION_CANCEL);
        try {
            currentBase.dispatchTouchEvent(cancel);
        } finally {
            cancel.recycle();
        }
    }

    @Override
    public boolean dispatchTouchEvent(MotionEvent event) {
        Window.Callback currentBase = base;
        if (currentBase == null) {
            return false;
        }
        if (event != null && discardAnswerTouch(event)) {
            resetGesture();
            return true;
        }
        Handler currentHandler = handler;
        if (removed || !swipeEnabled || currentHandler == null || event == null) {
            resetGesture();
            return currentBase.dispatchTouchEvent(event);
        }
        int action = event.getActionMasked();
        if (action == MotionEvent.ACTION_DOWN) {
            resetGesture();
            float rawX = event.getRawX();
            float rawY = event.getRawY();
            View decor = window != null ? window.getDecorView() : null;
            int screenWidth = decor != null ? decor.getWidth() : 0;
            float edgeSlop = dp(EDGE_SLOP_DP);
            boolean nearEdge = screenWidth > 0 && (rawX < edgeSlop || rawX > screenWidth - edgeSlop);
            View bound = targetView;
            boolean inBounds = bound == null || isInsideView(bound, rawX, rawY);
            View scanRoot = bound != null ? bound : decor;
            if (!nearEdge && inBounds && !hasHorizontalConsumer(scanRoot, rawX, rawY)) {
                tracking = true;
                pointerId = event.getPointerId(0);
                downX = rawX;
                downY = rawY;
                downTimeMs = event.getEventTime();
            }
            return currentBase.dispatchTouchEvent(event);
        }
        if (action == MotionEvent.ACTION_POINTER_DOWN) {
            if (horizontalLocked) {
                resetGesture();
                return true;
            }
            resetGesture();
            return currentBase.dispatchTouchEvent(event);
        }
        if (action == MotionEvent.ACTION_CANCEL) {
            boolean wasLocked = horizontalLocked;
            resetGesture();
            return wasLocked || currentBase.dispatchTouchEvent(event);
        }
        if (!tracking) {
            return currentBase.dispatchTouchEvent(event);
        }
        int index = event.findPointerIndex(pointerId);
        if (index < 0) {
            boolean wasLocked = horizontalLocked;
            resetGesture();
            return wasLocked || currentBase.dispatchTouchEvent(event);
        }
        float dx = event.getRawX() - downX;
        float dy = event.getRawY() - downY;
        float absX = Math.abs(dx);
        float absY = Math.abs(dy);

        if (action == MotionEvent.ACTION_MOVE) {
            if (!horizontalLocked) {
                if (absY > dp(VERTICAL_CANCEL_DP) && absY >= absX * VERTICAL_RATIO) {
                    resetGesture();
                    return currentBase.dispatchTouchEvent(event);
                }
                if (absX > dp(LOCK_SLOP_DP) && absX > absY * LOCK_RATIO) {
                    horizontalLocked = true;
                    sendCancelToBase(event);
                    return true;
                }
                return currentBase.dispatchTouchEvent(event);
            }
            return true;
        }
        if (action == MotionEvent.ACTION_UP) {
            boolean wasLocked = horizontalLocked;
            long dt = Math.max(1L, event.getEventTime() - downTimeMs);
            resetGesture();
            float velocity = absX * 1000f / dt;
            boolean strongSwipe = absX >= dp(MIN_DISTANCE_DP)
                    || (absX >= dp(FLING_DISTANCE_DP) && velocity >= dp(MIN_FLING_VELOCITY_DP_PER_SEC));
            boolean horizontalEnough = absX >= absY * TRIGGER_RATIO && dt <= MAX_GESTURE_MS;
            if (strongSwipe && horizontalEnough) {
                long now = SystemClock.uptimeMillis();
                if (!dispatching && now - lastTriggerUptimeMs >= cooldownMs) {
                    if (!wasLocked) {
                        sendCancelToBase(event);
                    }
                    int direction = dx < 0 ? NEXT : PREV;
                    boolean handled = false;
                    dispatching = true;
                    try {
                        handled = currentHandler.onSwipe(direction);
                    } catch (RuntimeException error) {
                        Log.e("KanaMemorySwipe", "Page swipe handler failed", error);
                    } finally {
                        dispatching = false;
                    }
                    if (handled) {
                        lastTriggerUptimeMs = now;
                    }
                    return true;
                }
                return wasLocked || currentBase.dispatchTouchEvent(event);
            }
            return wasLocked || currentBase.dispatchTouchEvent(event);
        }
        return currentBase.dispatchTouchEvent(event);
    }

    @Override
    public void onStateChanged(LifecycleOwner source, Lifecycle.Event event) {
        if (event == Lifecycle.Event.ON_DESTROY) {
            unregister();
        }
    }

    public void unregister() {
        if (removed) {
            return;
        }
        removed = true;
        setAnswerCard(false);
        swipeEnabled = false;
        resetGesture();
        if (window != null && base != null && window.getCallback() == this) {
            window.setCallback(base);
        }
        if (activity != null) {
            activity.getLifecycle().removeObserver(this);
        }
        handler = null;
        targetView = null;
        base = null;
        window = null;
        activity = null;
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        if (event != null && blocksAnswer(event.getDownTime())) {
            int code = event.getKeyCode();
            if (code == KeyEvent.KEYCODE_ENTER || code == KeyEvent.KEYCODE_NUMPAD_ENTER
                    || code == KeyEvent.KEYCODE_DPAD_CENTER || code == KeyEvent.KEYCODE_SPACE) {
                return true;
            }
        }
        return base != null && base.dispatchKeyEvent(event);
    }

    @Override
    public boolean dispatchKeyShortcutEvent(KeyEvent event) {
        return base != null && base.dispatchKeyShortcutEvent(event);
    }

    @Override
    public boolean dispatchTrackballEvent(MotionEvent event) {
        return base != null && base.dispatchTrackballEvent(event);
    }

    @Override
    public boolean dispatchGenericMotionEvent(MotionEvent event) {
        return base != null && base.dispatchGenericMotionEvent(event);
    }

    @Override
    public boolean dispatchPopulateAccessibilityEvent(AccessibilityEvent event) {
        return base != null && base.dispatchPopulateAccessibilityEvent(event);
    }

    @Override
    public View onCreatePanelView(int featureId) {
        return base != null ? base.onCreatePanelView(featureId) : null;
    }

    @Override
    public boolean onCreatePanelMenu(int featureId, Menu menu) {
        return base != null && base.onCreatePanelMenu(featureId, menu);
    }

    @Override
    public boolean onPreparePanel(int featureId, View view, Menu menu) {
        return base != null && base.onPreparePanel(featureId, view, menu);
    }

    @Override
    public boolean onMenuOpened(int featureId, Menu menu) {
        return base != null && base.onMenuOpened(featureId, menu);
    }

    @Override
    public boolean onMenuItemSelected(int featureId, MenuItem item) {
        return base != null && base.onMenuItemSelected(featureId, item);
    }

    @Override
    public void onWindowAttributesChanged(WindowManager.LayoutParams attrs) {
        if (base != null) base.onWindowAttributesChanged(attrs);
    }

    @Override
    public void onContentChanged() {
        if (base != null) base.onContentChanged();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        if (!hasFocus) resetGesture();
        if (base != null) base.onWindowFocusChanged(hasFocus);
    }

    @Override
    public void onAttachedToWindow() {
        if (base != null) base.onAttachedToWindow();
    }

    @Override
    public void onDetachedFromWindow() {
        resetGesture();
        if (base != null) base.onDetachedFromWindow();
    }

    @Override
    public void onPanelClosed(int featureId, Menu menu) {
        if (base != null) base.onPanelClosed(featureId, menu);
    }

    @Override
    public boolean onSearchRequested() {
        return base != null && base.onSearchRequested();
    }

    @Override
    public boolean onSearchRequested(SearchEvent searchEvent) {
        return base != null && base.onSearchRequested(searchEvent);
    }

    @Override
    public ActionMode onWindowStartingActionMode(ActionMode.Callback callback) {
        return base != null ? base.onWindowStartingActionMode(callback) : null;
    }

    @Override
    public ActionMode onWindowStartingActionMode(ActionMode.Callback callback, int type) {
        return base != null ? base.onWindowStartingActionMode(callback, type) : null;
    }

    @Override
    public void onActionModeStarted(ActionMode mode) {
        if (base != null) base.onActionModeStarted(mode);
    }

    @Override
    public void onActionModeFinished(ActionMode mode) {
        if (base != null) base.onActionModeFinished(mode);
    }

    @Override
    public void onProvideKeyboardShortcuts(List<KeyboardShortcutGroup> data, Menu menu, int deviceId) {
        if (base != null) base.onProvideKeyboardShortcuts(data, menu, deviceId);
    }

    @Override
    public void onPointerCaptureChanged(boolean hasCapture) {
        if (base != null) base.onPointerCaptureChanged(hasCapture);
    }
}

package org.example.kanamemory

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.SystemClock
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Space
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowCompat
import androidx.core.view.OneShotPreDrawListener
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import org.json.JSONArray
import org.json.JSONObject

/** A foreground scene inside the Activity already used by Python and its device services. */
class KanaNativeHost(
    private val activity: AppCompatActivity,
    private val legacyContent: ViewGroup,
    events: Events,
) : AutoCloseable {
    interface Events {
        fun onEvent(token: String, control: String, event: String, payload: String): Boolean
        fun onClosed()
        fun onImage(token: String, control: String): Bitmap?
    }

    class Retained internal constructor(
        internal val scene: Scene,
        internal val focused: View?,
        internal val ime: Boolean,
    )

    private val container = activity.findViewById<FrameLayout>(android.R.id.content)
    private var active: Scene? = null
    private var events: Events? = events
    private var legacyState: LegacyState? = null
    private var ownsSecureFlag = false
    private val rootScroll = NativeRootScroll()
    private val lifecycle = LifecycleEventObserver { _, event ->
        if (event == Lifecycle.Event.ON_DESTROY) close()
    }

    init {
        require(legacyContent.parent === container) { "Toga content must belong to the Activity content frame" }
        activity.lifecycle.addObserver(lifecycle)
    }

    private data class LegacyState(
        val visibility: Int,
        val accessibility: Int,
        val focusability: Int,
        val focused: View?,
    )

    private val interaction by lazy { activity.getSharedPreferences("answer_controls", Context.MODE_PRIVATE) }

    fun readInteraction(key: String): Boolean = interaction.getBoolean(key, false)

    fun writeInteraction(key: String, value: Boolean) {
        interaction.edit().putBoolean(key, value).apply()
    }

    fun dismissEditor(): Boolean {
        val scene = active ?: return false
        if (!imeVisible(scene.root)) return false
        scene.flushEditor()
        WindowCompat.getInsetsController(activity.window, scene.root).hide(WindowInsetsCompat.Type.ime())
        return true
    }

    fun verdictTouch(correct: Boolean) {
        // Semantic system effects respect the user's haptic settings. Never schedule a delayed pulse.
        if (android.os.Build.VERSION.SDK_INT >= 30) {
            active?.root?.performHapticFeedback(if (correct) android.view.HapticFeedbackConstants.CONFIRM
                                               else android.view.HapticFeedbackConstants.REJECT)
        }
    }

    fun render(payload: String) {
        show(JSONObject(payload), null, null, "")
    }

    fun renderWithBackdrop(payload: String, retained: Retained?, backdrop: Retained, close: String) {
        show(JSONObject(payload), retained, backdrop.scene.takeUnless { it.secure }, close)
    }

    private fun show(page: JSONObject, retained: Retained?, backdrop: Scene?, close: String) {
        if (events == null) return
        val current = active
        if (retained != null && page.getString("route") == retained.scene.route) {
            mount(retained.scene, page, retained, backdrop, close)
        } else if (current != null && current.token == page.getString("token")) {
            current.update(page)
            current.bindBackdrop(backdrop, close)
            updateSecureFlag(current.secure)
        } else if (current != null && current.route == page.getString("route") &&
            current.card.isNotEmpty() && current.card == page.nativeString("card")) {
            current.token = page.getString("token")
            current.update(page)
            current.bindBackdrop(backdrop, close)
            updateSecureFlag(current.secure)
        } else {
            mount(Scene(page), page, null, backdrop, close)
        }
    }

    fun capture(): Retained? = active?.let { scene ->
        Retained(scene, scene.root.findFocus(), imeVisible(scene.root))
    }

    fun flushEditor() {
        active?.flushEditor()
    }

    fun swipeTarget(): View? = active?.swipeTarget()

    fun restore(payload: String, retained: Retained?) {
        show(JSONObject(payload), retained, null, "")
    }

    private fun mount(scene: Scene, page: JSONObject, retained: Retained?, backdrop: Scene?, close: String) {
        val previous = active
        scene.token = page.getString("token")
        scene.update(page)
        if (legacyState == null) {
            legacyState = LegacyState(legacyContent.visibility, legacyContent.importantForAccessibility,
                legacyContent.descendantFocusability, legacyContent.findFocus())
            legacyContent.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
            legacyContent.descendantFocusability = ViewGroup.FOCUS_BLOCK_DESCENDANTS
            legacyContent.findFocus()?.clearFocus()
            legacyContent.visibility = View.INVISIBLE
        }
        detach()
        active = scene
        scene.bindBackdrop(backdrop, close)
        updateSecureFlag(scene.secure)
        scene.armPressGuard(if (retained == null) page.optInt("guard_ms") else 0)
        container.addView(scene.root, FrameLayout.LayoutParams(MATCH, MATCH))
        if (retained == null && backdrop == null) scene.slideFrom(previous)
        if (retained == null) {
            val position = rootScroll.position(scene.route, page.optBoolean("restore_root_scroll", true))
            if (position != null) scene.restoreRootScroll(position)
        }
        scene.root.requestFocus()
        ViewCompat.requestApplyInsets(scene.root)
        scene.root.post {
            if (active !== scene) return@post
            scene.root.bringToFront()
            val focused = retained?.focused
            if (focused != null && focused.isAttachedToWindow && focused.requestFocus() && retained.ime) {
                val ime = activity.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
                ime.showSoftInput(focused, InputMethodManager.SHOW_IMPLICIT)
            }
        }
    }

    private fun detach() {
        val current = active ?: return
        current.rememberRootScroll()
        active = null
        if (imeVisible(current.root)) {
            WindowCompat.getInsetsController(activity.window, current.root).hide(WindowInsetsCompat.Type.ime())
        }
        current.forgetSensitive()
        current.releaseBackdrop()
        container.removeView(current.root)
    }

    private fun updateSecureFlag(secure: Boolean) {
        val flag = WindowManager.LayoutParams.FLAG_SECURE
        if (secure && activity.window.attributes.flags and flag == 0) {
            activity.window.addFlags(flag)
            ownsSecureFlag = true
        } else if (!secure && ownsSecureFlag) {
            activity.window.clearFlags(flag)
            ownsSecureFlag = false
        }
    }

    fun compat() {
        detach()
        updateSecureFlag(false)
        val state = legacyState ?: return
        legacyState = null
        legacyContent.descendantFocusability = state.focusability
        legacyContent.importantForAccessibility = state.accessibility
        legacyContent.visibility = state.visibility
        state.focused?.takeIf { it.isAttachedToWindow && it.isShown }?.requestFocus()
    }

    override fun close() {
        compat()
        val callback = events
        events = null
        activity.lifecycle.removeObserver(lifecycle)
        callback?.onClosed()
    }

    private fun imeVisible(view: View): Boolean =
        ViewCompat.getRootWindowInsets(view)?.isVisible(WindowInsetsCompat.Type.ime()) == true

    internal inner class Scene(page: JSONObject) {
        private var interactionEpoch = 0
        var token: String = page.getString("token")
            set(value) {
                if (field != value) interactionEpoch++
                field = value
            }
        val route: String = page.getString("route")
        val card: String = page.nativeString("card")
        val root = object : FrameLayout(activity) {
            private var discardTouch = false

            override fun dispatchTouchEvent(event: MotionEvent): Boolean {
                if (event.actionMasked == MotionEvent.ACTION_DOWN) {
                    discardTouch = !allowPress(event.eventTime)
                }
                if (!discardTouch) return super.dispatchTouchEvent(event)
                if (event.actionMasked == MotionEvent.ACTION_UP || event.actionMasked == MotionEvent.ACTION_CANCEL) {
                    discardTouch = false
                }
                return true
            }
        }.apply {
            setBackgroundColor(NativePalette.paper)
            isFocusableInTouchMode = true
            descendantFocusability = ViewGroup.FOCUS_AFTER_DESCENDANTS
        }
        private val chrome = object : LinearLayout(activity) {
            override fun onTouchEvent(event: MotionEvent): Boolean =
                super.onTouchEvent(event) || showingBackdrop
        }.apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(NativePalette.paper)
        }
        private val backdropImage = ImageView(activity).apply {
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            scaleType = ImageView.ScaleType.FIT_XY
        }
        private val backdropShade = View(activity).apply {
            visibility = View.GONE
            setBackgroundColor(0x660B261F)
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }
        private var backdrop: Scene? = null
        private var backdropClose = ""
        private var showingBackdrop = false

        private val header = LinearLayout(activity).apply {
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(NativePalette.paper)
            minimumHeight = activity.dp(61)
            setPadding(activity.dp(14), activity.dp(4), activity.dp(14), activity.dp(4))
        }
        private val body = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(activity.dp(18), activity.dp(14), activity.dp(18), activity.dp(10))
            clipToPadding = false
        }
        private val scroll = ScrollView(activity).apply {
            isFillViewport = true
            clipToPadding = false
            addView(body, ViewGroup.LayoutParams(MATCH, WRAP))
        }
        // A read-only draft can stay between the independently scrolling prompt and keypad.
        private val keypadDraft = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(activity.dp(18), 0, activity.dp(18), 0)
            visibility = View.GONE
        }
        private val dock = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(activity.dp(18), activity.dp(6), activity.dp(18), activity.dp(6))
        }
        private val dockScroll = DockScroll(activity).apply {
            isFillViewport = true
            addView(dock, ViewGroup.LayoutParams(MATCH, WRAP))
        }
        private val buffer = Space(activity)
        private val pinned = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(activity.dp(18), 0, activity.dp(18), activity.dp(6))
        }
        private val tabs = LinearLayout(activity).apply {
            gravity = Gravity.CENTER_VERTICAL
            setPadding(activity.dp(4), 0, activity.dp(4), 0)
            setBackgroundColor(NativePalette.white)
            minimumHeight = activity.dp(72)
        }
        private val shade = FrameLayout(activity).apply {
            visibility = View.GONE
            setBackgroundColor(0x660B261F)
        }
        private val sheetBody = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(activity.dp(18), activity.dp(12), activity.dp(18), activity.dp(18))
        }
        private val sheet = DockScroll(activity).apply {
            setBackgroundColor(NativePalette.paper)
            isClickable = true
            isFocusableInTouchMode = true
            addView(sheetBody, ViewGroup.LayoutParams(MATCH, WRAP))
        }
        private var shadeClose = ""
        private var actions = emptySet<String>()
        private var inputs = emptySet<String>()
        private var layoutName = ""
        private var formsPage = false
        private var bankIndex = -1
        val secure: Boolean get() = layoutName == "secure"
        private val pressGuard = NativePressGuard()
        private val controls = KanaNativeControls(activity, sendClick = { id, repeatable ->
            acceptClick(id, repeatable)
        }, sendEdit = { id, data ->
            if (active === this && id in inputs) events?.onEvent(token, id, "edit", data)
        }, loadImage = { id -> events?.onImage(token, id) },
            pressEpoch = { if (allowPress()) interactionEpoch else -1 },
            editEpoch = { if (active === this) interactionEpoch else -1 })

        init {
            root.addView(backdropImage, FrameLayout.LayoutParams(MATCH, MATCH))
            root.addView(backdropShade, FrameLayout.LayoutParams(MATCH, MATCH))
            root.addView(chrome, FrameLayout.LayoutParams(MATCH, MATCH))
            chrome.addView(header, LinearLayout.LayoutParams(MATCH, WRAP))
            chrome.addView(scroll, LinearLayout.LayoutParams(MATCH, 0, 1f))
            chrome.addView(keypadDraft, LinearLayout.LayoutParams(MATCH, WRAP))
            chrome.addView(dockScroll, LinearLayout.LayoutParams(MATCH, WRAP))
            chrome.addView(pinned, LinearLayout.LayoutParams(MATCH, WRAP))
            chrome.addView(buffer, LinearLayout.LayoutParams(MATCH, 0))
            chrome.addView(tabs, LinearLayout.LayoutParams(MATCH, WRAP))
            root.addView(shade, FrameLayout.LayoutParams(MATCH, MATCH))
            shade.addView(sheet, FrameLayout.LayoutParams(MATCH, WRAP, Gravity.BOTTOM))
            shade.setOnClickListener { acceptClick(shadeClose, false) }
            backdropShade.setOnClickListener { acceptClick(backdropClose, false) }
            shade.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            dock.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
                if (bankIndex >= 0) resizeDock()
            }
            pinned.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
                if (bankIndex >= 0 || keypadDraft.visibility == View.VISIBLE) resizeDock()
            }
            keypadDraft.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
                resizeDock()
            }
            root.addOnLayoutChangeListener { _, left, top, right, bottom, oldLeft, oldTop, oldRight, oldBottom ->
                if (bottom - top != oldBottom - oldTop || right - left != oldRight - oldLeft) resizeDock()
            }
            ViewCompat.setOnApplyWindowInsetsListener(root) { _, insets ->
                // MainActivity applies bar and cutout margins to the shared
                // content frame. The existing window owns keyboard resizing.
                resizeDock(insets.isVisible(WindowInsetsCompat.Type.ime()))
                insets
            }
        }

        fun armPressGuard(milliseconds: Int) {
            interactionEpoch++
            val epoch = pressGuard.start(milliseconds)
            if (milliseconds > 0) {
                OneShotPreDrawListener.add(root) {
                    root.post { if (active === this) pressGuard.drawn(epoch, SystemClock.uptimeMillis()) }
                }
            }
        }

        private fun allowPress(time: Long = SystemClock.uptimeMillis()): Boolean =
            active === this && pressGuard.acceptsDown(time)

        private fun acceptClick(id: String, repeatable: Boolean) {
            if (!allowPress() || id !in actions) return
            val now = SystemClock.uptimeMillis()
            if (!pressGuard.acceptsClick(id, repeatable, now)) return
            val startingEpoch = interactionEpoch
            flushEditor()
            if (active !== this || startingEpoch != interactionEpoch || id !in actions) return
            events?.onEvent(token, id, "click", "")
        }

        fun flushEditor() = controls.publishFocused(root.findFocus())

        fun forgetSensitive() = controls.forgetSensitive(root)

        private val pager = page.optJSONArray("body")?.optJSONObject(0)?.optJSONObject("forms")
            ?.takeIf { forms -> forms.optString("role") == "pager" }

        fun slideFrom(previous: Scene?) {
            val next = pager ?: return
            val old = previous?.pager ?: return
            if (old.optString("book") != next.optString("book")) return
            val delta = next.optInt("page") - old.optInt("page")
            if (kotlin.math.abs(delta) != 1) return
            if (android.os.Build.VERSION.SDK_INT >= 26 &&
                !android.animation.ValueAnimator.areAnimatorsEnabled()) return
            scroll.translationX = delta * container.width * 0.28f
            scroll.alpha = 0.52f
            scroll.animate().translationX(0f).alpha(1f).setDuration(180L)
                .setInterpolator(android.view.animation.DecelerateInterpolator()).start()
        }

        fun swipeTarget(): View? = scroll.takeIf { shade.visibility != View.VISIBLE && backdrop == null }

        fun rememberRootScroll() {
            if (scroll.isLaidOut) rootScroll.remember(route, scroll.scrollY)
        }

        fun restoreRootScroll(position: Int) {
            OneShotPreDrawListener.add(scroll) {
                if (active === this) scroll.scrollTo(0, position)
            }
        }

        fun bindBackdrop(previous: Scene?, close: String) {
            val candidate = previous?.takeIf { !secure && !it.secure && it !== this }
            if (backdrop !== candidate) {
                releaseBackdrop()
                backdrop = candidate
            }
            backdropClose = close
            sizeBackdrop(if (root.height > 0) root.height else container.height)
        }

        fun releaseBackdrop() {
            backdrop = null
            backdropClose = ""
            clearBackdropPreview()
        }

        private fun clearBackdropPreview() {
            backdropImage.setImageDrawable(null)
            showingBackdrop = false
            backdropShade.visibility = View.GONE
            chrome.layoutParams = FrameLayout.LayoutParams(MATCH, MATCH)
        }

        private fun sizeBackdrop(height: Int) {
            val previous = backdrop ?: return
            val view = previous.root
            val width = if (root.width > 0) root.width else container.width
            if (view.width != width) {
                if (showingBackdrop) clearBackdropPreview()
                return
            }
            // Keep an editor already in use while the IME is visible. The same
            // panel expands rather than moving and reconnecting its fields.
            if (!showingBackdrop && (height < activity.dp(620) || activity.resources.configuration.fontScale > 1.35f)) return
            if (!showingBackdrop) {
                if (view.parent != null || view.width <= 0 || view.height <= 0) return
                // Keep the retained scene detached. The preview exposes no
                // controls or focus targets and cannot receive input.
                val image = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
                try {
                    view.draw(Canvas(image))
                } catch (_: IllegalArgumentException) {
                    // Hardware-only images cannot be drawn into a software bitmap.
                    image.recycle()
                    return
                }
                backdropImage.setImageBitmap(image)
            }
            showingBackdrop = true
            backdropShade.visibility = View.VISIBLE
            val measured = (height * 0.58f).toInt().coerceAtLeast(activity.dp(350)).coerceAtMost(height)
            if (chrome.layoutParams.height != measured) {
                chrome.layoutParams = FrameLayout.LayoutParams(MATCH, measured, Gravity.BOTTOM)
            }
        }

        fun update(page: JSONObject) {
            actions = page.getJSONArray("actions").strings()
            inputs = page.getJSONArray("inputs").strings()
            layoutName = page.optString("layout")
            formsPage = page.optString("route").startsWith("verb_")
            controls.actions = actions
            controls.inputs = inputs
            updateHeader(page)
            syncBody(page.getJSONArray("body"))
            val dockNodes = page.getJSONArray("dock")
            bankIndex = -1
            val scrollNodes = JSONArray()
            val pinnedNodes = JSONArray()
            for (index in 0 until dockNodes.length()) {
                val node = dockNodes.getJSONObject(index)
                if (node.optBoolean("choiceBank")) bankIndex = scrollNodes.length()
                if (node.optBoolean("pin")) pinnedNodes.put(node) else scrollNodes.put(node)
            }
            controls.sync(dock, scrollNodes)
            controls.sync(pinned, pinnedNodes)
            dockScroll.visibility = if (scrollNodes.length() > 0) View.VISIBLE else View.GONE
            pinned.visibility = if (pinnedNodes.length() > 0) View.VISIBLE else View.GONE
            updateTabs(page.getJSONArray("tabs"))
            updateOverlay(page.getJSONArray("overlay"), page.nativeString("overlay_close"))
            resizeDock()
        }

        private fun syncBody(nodes: JSONArray) {
            val at = if (layoutName != "answer") null else (0 until nodes.length()).firstOrNull {
                val node = nodes.getJSONObject(it)
                node.optBoolean("aboveKeys") && node.optString("kind") == "field" && node.optBoolean("readonly")
            }
            val draft = keypadDraft.getChildAt(0)
            if (at != null && draft != null) {
                // Ordinary taps must not detach the field or move accessibility focus.
                val rest = JSONArray()
                for (i in 0 until nodes.length()) if (i != at) rest.put(nodes.getJSONObject(i))
                controls.sync(body, rest)
                controls.sync(keypadDraft, JSONArray().put(nodes.getJSONObject(at)))
                return
            }
            // Bind mode switches in the body so the same Field closes/reopens its IME connection.
            if (draft != null) {
                keypadDraft.removeView(draft)
                body.addView(draft)
                keypadDraft.visibility = View.GONE
            }
            controls.sync(body, nodes)
            if (at != null) {
                val field = body.getChildAt(at)
                body.removeViewAt(at)
                keypadDraft.addView(field)
                keypadDraft.visibility = View.VISIBLE
            }
        }

        private fun updateOverlay(nodes: JSONArray, close: String) {
            val opened = nodes.length() > 0
            val wasOpen = shade.visibility == View.VISIBLE
            shadeClose = close
            controls.sync(sheetBody, nodes)
            shade.visibility = if (opened) View.VISIBLE else View.GONE
            chrome.importantForAccessibility = if (opened) View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
                                               else View.IMPORTANT_FOR_ACCESSIBILITY_AUTO
            chrome.descendantFocusability = if (opened) ViewGroup.FOCUS_BLOCK_DESCENDANTS
                                            else ViewGroup.FOCUS_AFTER_DESCENDANTS
            if (opened && !wasOpen) {
                if (imeVisible(root)) WindowCompat.getInsetsController(activity.window, root)
                    .hide(WindowInsetsCompat.Type.ime())
                sheet.requestFocus()
            }
        }

        private fun updateHeader(page: JSONObject) {
            val heading = JSONObject().put("kind", "column").put("weight", 1)
                .put("children", JSONArray().put(textNode(page.getString("title"), "header")))
            val subtitle = page.optString("subtitle")
            if (subtitle.isNotEmpty()) heading.getJSONArray("children").put(textNode(subtitle, "header_caption"))
            val items = JSONArray()
            if (page.optBoolean("back")) {
                items.put(buttonNode("@back", "‹", "header").put("description", "返回"))
            }
            items.put(heading)
            val cancel = page.nativeString("header_cancel")
            if (cancel.isNotEmpty() && cancel in actions) {
                items.put(buttonNode(cancel, "取消", "header"))
            } else if ("forms.help" in actions) {
                items.put(buttonNode("forms.help", "怎么答", "header"))
            } else if ("@feedback" in actions) {
                items.put(buttonNode("@feedback", "反馈", "header").put("description", "反馈当前页面"))
            }
            controls.sync(header, items, horizontal = true)
        }

        private fun updateTabs(items: JSONArray) {
            tabs.visibility = if (items.length() > 0) View.VISIBLE else View.GONE
            val buttons = JSONArray()
            for (i in 0 until items.length()) {
                val item = items.getJSONObject(i)
                buttons.put(buttonNode(item.getString("id"), item.getString("text"), "tab")
                    .put("weight", 1).put("selected", item.optBoolean("selected")))
            }
            controls.sync(tabs, buttons, horizontal = true)
        }

        private fun resizeDock(ime: Boolean = imeVisible(root)) {
            val height = root.height
            if (height <= 0) return
            sizeBackdrop(height)
            sheet.limit((height * 0.58f).toInt().coerceAtLeast(activity.dp(100)))
            val hasDock = dockScroll.visibility == View.VISIBLE || pinned.visibility == View.VISIBLE
            val bank = if (bankIndex >= 0) dock.getChildAt(bankIndex) else null
            val fixedDraft = keypadDraft.visibility == View.VISIBLE
            val draftHeight = if (fixedDraft) keypadDraft.height else 0
            val footer = if (pinned.visibility == View.VISIBLE && (bank != null || fixedDraft)) pinned.height else 0
            val available = (height - maxOf(header.height, header.minimumHeight) - footer - draftHeight - activity.dp(112))
                .coerceAtLeast(activity.dp(54))
            val reserve = when {
                !hasDock || ime -> 0
                bank != null -> {
                    // Keep the centre of the answer bank at about 72% of the usable screen.
                    // A wrapped choice, an open editor or a short viewport takes precedence.
                    val below = dock.height - bank.bottom + bank.height / 2 + footer
                    (height * .28f - below).toInt().coerceIn(0, (available - dock.height).coerceAtLeast(0))
                }
                formsPage -> activity.dp(10)
                tabs.visibility == View.VISIBLE || layoutName == "study" ->
                    ((height - activity.dp(590)) / 8).coerceIn(0, activity.dp(28)) + activity.dp(4)
                else -> ((height - activity.dp(540)) * 0.42f).toInt().coerceIn(0, activity.dp(104))
            }
            val space = if (fixedDraft) available - reserve else available
            dockScroll.limit(minOf(space, (height * 0.52f).toInt()).coerceAtLeast(activity.dp(54)))
            if (buffer.layoutParams.height != reserve) {
                buffer.layoutParams = LinearLayout.LayoutParams(MATCH, reserve)
            }
        }
    }

    private class DockScroll(context: Context) : ScrollView(context) {
        private var cap = Int.MAX_VALUE

        fun limit(pixels: Int) {
            if (cap == pixels) return
            cap = pixels
            requestLayout()
        }

        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            val parentLimit = if (MeasureSpec.getMode(heightMeasureSpec) == MeasureSpec.UNSPECIFIED) {
                cap
            } else {
                minOf(cap, MeasureSpec.getSize(heightMeasureSpec))
            }
            super.onMeasure(widthMeasureSpec, MeasureSpec.makeMeasureSpec(parentLimit, MeasureSpec.AT_MOST))
        }
    }

    private fun textNode(text: String, style: String) =
        JSONObject().put("kind", "text").put("text", text).put("style", style)

    private fun buttonNode(id: String, text: String, style: String) =
        textNode(text, style).put("kind", "button").put("id", id)

    private fun JSONArray.strings() = (0 until length()).map { getString(it) }.toSet()

    private companion object {
        const val MATCH = ViewGroup.LayoutParams.MATCH_PARENT
        const val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT
    }
}

/** Time comes from Android's monotonic event clock. An initial press is judged at down-time. */
internal class NativePressGuard {
    var epoch = 0
        private set
    private var delay = 0
    private var deadline = 0L
    private val lastClick = mutableMapOf<String, Long>()

    fun start(milliseconds: Int): Int {
        epoch++
        delay = milliseconds
        deadline = if (delay > 0) Long.MAX_VALUE else 0L
        lastClick.clear()
        return epoch
    }

    fun drawn(frame: Int, time: Long) {
        if (frame == epoch && deadline == Long.MAX_VALUE) deadline = time + delay
    }

    fun acceptsDown(time: Long): Boolean = time >= deadline

    fun acceptsClick(id: String, repeatable: Boolean, time: Long): Boolean {
        if (!acceptsDown(time) || (!repeatable && time - (lastClick[id] ?: -1000) < 350)) return false
        lastClick[id] = time
        return true
    }
}

/** Root tab positions are independent of the retained views in page history. */
internal class NativeRootScroll {
    private val routes = setOf("home", "practice_hub", "learning_library", "kana", "settings_hub")
    private val positions = mutableMapOf<String, Int>()

    fun remember(route: String, position: Int) {
        if (route in routes) positions[route] = position
    }

    fun position(route: String, restore: Boolean): Int? = if (restore) positions[route] else null
}

package org.example.kanamemory

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ColorFilter
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.os.Build
import android.text.Editable
import android.text.InputType
import android.text.Spannable
import android.text.SpannableString
import android.text.Spanned
import android.text.TextWatcher
import android.text.style.BackgroundColorSpan
import android.text.style.ClickableSpan
import android.text.style.ForegroundColorSpan
import android.text.style.StyleSpan
import android.text.method.ArrowKeyMovementMethod
import android.text.method.LinkMovementMethod
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.ViewGroup
import android.view.inputmethod.BaseInputConnection
import android.view.inputmethod.CompletionInfo
import android.view.inputmethod.CorrectionInfo
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputConnection
import android.view.inputmethod.InputConnectionWrapper
import android.view.inputmethod.InputMethodManager
import android.view.inputmethod.TextAttribute
import android.widget.BaseAdapter
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.ProgressBar
import android.widget.Space
import android.widget.TextView
import androidx.annotation.RequiresApi
import androidx.core.view.ViewCompat
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import java.util.WeakHashMap
import kotlin.math.roundToInt

internal object NativePalette {
    val paper = Color.rgb(246, 248, 245)
    val white = Color.WHITE
    val header = Color.rgb(11, 104, 87)
    val ink = Color.rgb(25, 61, 56)
    val muted = Color.rgb(85, 110, 104)
    val border = Color.rgb(207, 224, 216)
    val pale = Color.rgb(228, 242, 234)
    val disabledSurface = Color.rgb(231, 237, 233)
    val disabledMark = Color.rgb(137, 155, 149)
    val selection = 0x40137D66
    val danger = Color.rgb(146, 53, 46)
    val again = Color.rgb(175, 53, 70)
    val hard = Color.rgb(145, 85, 0)
    val good = Color.rgb(8, 112, 82)
    val easy = Color.rgb(40, 95, 171)
}

internal fun Context.dp(value: Int): Int = (value * resources.displayMetrics.density).roundToInt()

internal fun JSONObject.nativeString(name: String): String = if (isNull(name)) "" else optString(name)

private fun enabledColors(active: Int, disabled: Int) = ColorStateList(
    arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf()),
    intArrayOf(disabled, active),
)

internal class KanaNativeControls(
    private val context: Context,
    private val sendClick: (String, Boolean) -> Unit,
    private val sendEdit: (String, String) -> Unit,
    private val loadImage: (String) -> Bitmap?,
    private val pressEpoch: () -> Int,
    private val editEpoch: () -> Int,
) {
    private val bindings = WeakHashMap<View, BoundAction>()
    private val pendingFields = linkedSetOf<Field>()
    var actions: Set<String> = emptySet()
        set(value) {
            if (field == value) return
            field = value
            bindings.forEach { (view, binding) -> binding.updateAvailability(view) }
        }
    var inputs: Set<String> = emptySet()

    private data class Bound(val key: String, val kind: String, val spec: JSONObject)

    fun sync(parent: ViewGroup, nodes: JSONArray, horizontal: Boolean = false) {
        val specs = (0 until nodes.length()).map { index ->
            val spec = nodes.getJSONObject(index)
            val key = spec.optString("id").ifEmpty { spec.optString("key").ifEmpty { "#$index" } }
            Bound(if (spec.has("forms")) "forms:${spec.getJSONObject("forms").optString("role")}:$key" else key, spec.getString("kind"), spec)
        }
        val expected = specs.associate { it.key to it.kind }
        val previous = (0 until parent.childCount).map { parent.getChildAt(it) }
        val unused = mutableMapOf<String, View>()
        for (view in previous) {
            val bound = view.tag as? Bound
            if (bound != null && expected[bound.key] == bound.kind) unused[bound.key] = view
            else parent.removeView(view)
        }
        for ((index, bound) in specs.withIndex()) {
            val spec = bound.spec
            val current = unused.remove(bound.key)
            val view = update(current, spec)
            view.tag = bound
            val position = parent.indexOfChild(view)
            if (position != index) {
                if (position >= 0) parent.removeViewAt(position)
                if (current != null && current !== view && current.parent === parent) parent.removeView(current)
                parent.addView(view, index, params(parent, spec, horizontal))
            } else {
                applyParams(parent, view, spec, horizontal)
            }
        }
        while (parent.childCount > nodes.length()) parent.removeViewAt(parent.childCount - 1)
    }

    private fun applyParams(parent: ViewGroup, view: View, spec: JSONObject, horizontal: Boolean) {
        val proposed = params(parent, spec, horizontal)
        val existing = view.layoutParams
        val same = proposed.width == existing.width && proposed.height == existing.height &&
            when {
                existing is LinearLayout.LayoutParams && proposed is LinearLayout.LayoutParams ->
                    existing.weight == proposed.weight && existing.topMargin == proposed.topMargin &&
                        existing.marginEnd == proposed.marginEnd
                existing is NativeAnswerLayout.Flow.Params && proposed is NativeAnswerLayout.Flow.Params ->
                    existing.breakBefore == proposed.breakBefore
                else -> true
            }
        if (!same) view.layoutParams = proposed
    }

    private fun params(parent: ViewGroup, spec: JSONObject, horizontal: Boolean): ViewGroup.LayoutParams {
        if (parent is NativeAnswerLayout.Flow) {
            return NativeAnswerLayout.Flow.Params(breakBefore = spec.optBoolean("breakBefore"))
        }
        // Projected controls carry their horizontal weight even in columns.
        // Height in a fillViewport scroll body must come from content.
        val compactHelp = spec.optString("style") == "answer_help"
        val weight = if (horizontal && !compactHelp) spec.optDouble("weight", 0.0).toFloat() else 0f
        val kind = spec.optString("kind")
        val height = when {
            kind == "list" -> context.dp(spec.optInt("height", 240))
            kind == "answer_image" && spec.has("height") -> context.dp(spec.optInt("height").coerceIn(1, 600))
            else -> WRAP
        }
        val width = when {
            weight > 0 -> 0
            kind == "answer_image" && spec.has("width") -> context.dp(spec.optInt("width").coerceIn(1, 600))
            horizontal || compactHelp -> WRAP
            else -> MATCH
        }
        return LinearLayout.LayoutParams(width,
            height, weight).apply {
            if (horizontal) marginEnd = context.dp(spec.optInt("gap", 4))
            else topMargin = context.dp(spec.optInt("gap", 5))
        }
    }

    private fun update(current: View?, spec: JSONObject): View {
        val text = spec.optString("text")
        val style = spec.optString("style")
        val description = spec.optString("description")
        val result = when (val kind = spec.getString("kind")) {
            "text", "ruby" -> text(current as? LinearLayout, spec, text, style)
            "button" -> button(current as? Button, spec, text, style)
            "checkbox" -> (current as? ModelCheckBox ?: ModelCheckBox(context)).apply {
                this.text = text
                render(spec.optBoolean("checked"), spec.optBoolean("mixed"))
                minimumHeight = context.dp(48)
                setTextColor(enabledColors(NativePalette.ink, NativePalette.muted))
                action(this, spec, spec.optString("id"))
            }
            "field" -> field(current as? Field, spec, text)
            "ink" -> (current as? NativeAnswerLayout.Ink ?: NativeAnswerLayout.Ink(context)).apply {
                val id = spec.optString("id")
                this.pressEpoch = this@KanaNativeControls.pressEpoch
                onStroke = if (id in inputs) ({ payload -> sendEdit(id, payload) }) else null
                bind(spec)
            }
            "column", "card", "row", "grid", "study_search" -> group(current as? LinearLayout, spec, kind)
            "flow" -> (current as? NativeAnswerLayout.Flow ?: NativeAnswerLayout.Flow(context)).apply {
                sync(this, spec.optJSONArray("children") ?: JSONArray(), horizontal = true)
            }
            "answer_table" -> (current as? NativeAnswerLayout.Table ?: NativeAnswerLayout.Table(
                context, spec.optInt("height", 240)
            ).also { it.addView(column(), ViewGroup.LayoutParams(MATCH, WRAP)) }).apply {
                sync(getChildAt(0) as LinearLayout, spec.optJSONArray("children") ?: JSONArray())
            }
            "answer_vector" -> (current as? NativeAnswerLayout.Vector ?: NativeAnswerLayout.Vector(context)).apply {
                bind(spec)
            }
            "answer_image" -> (current as? ImageView ?: ImageView(context)).apply {
                val image = loadImage(spec.nativeString("id"))
                scaleType = ImageView.ScaleType.FIT_CENTER
                adjustViewBounds = true
                maxHeight = context.dp(440)
                setImageBitmap(image)
                visibility = if (image == null) View.GONE else View.VISIBLE
            }
            "list" -> list(current as? ListView, spec)
            "progress" -> (current as? ProgressBar ?: ProgressBar(context, null,
                android.R.attr.progressBarStyleHorizontal)).apply {
                max = spec.optInt("max", 100).coerceAtLeast(1)
                progress = spec.optInt("value").coerceIn(0, max)
                progressTintList = ColorStateList.valueOf(NativePalette.header)
            }
            "divider" -> (current ?: View(context)).apply {
                minimumHeight = context.dp(1)
                setBackgroundColor(NativePalette.border)
            }
            "spacer" -> (current ?: Space(context)).apply { minimumHeight = context.dp(spec.optInt("dp", 8)) }
            else -> {
                val bound = current?.tag as? Bound
                if (current != null && bound?.spec?.toString() == spec.toString()) current
                else KanaNativeStudyPage.build(context, spec) { update(null, it) }
                    ?: error("Unknown native UI node type: $kind")
            }
        }
        spec.optJSONObject("forms")?.let { FormsStyle.apply(result, it, spec) }
        if (spec.optString("kind") !in setOf("text", "ruby")) {
            describe(result, spec, description)
        }
        return result
    }

    private fun describe(view: View, spec: JSONObject, description: String = spec.nativeString("description")) {
        view.contentDescription = description.ifEmpty { null }
        view.accessibilityLiveRegion = when (spec.nativeString("live")) {
            "polite" -> View.ACCESSIBILITY_LIVE_REGION_POLITE
            "assertive" -> View.ACCESSIBILITY_LIVE_REGION_ASSERTIVE
            else -> View.ACCESSIBILITY_LIVE_REGION_NONE
        }
        ViewCompat.setAccessibilityHeading(view, spec.optBoolean("heading") || spec.nativeString("style") in setOf("title", "header"))
    }

    private fun text(current: LinearLayout?, spec: JSONObject, text: String, style: String): LinearLayout {
        val container = current ?: NativeAnswerLayout.TextCell(context).apply {
            addView(TextView(context), LinearLayout.LayoutParams(MATCH, WRAP))
            addView(TextView(context).apply { highlightColor = NativePalette.selection },
                LinearLayout.LayoutParams(MATCH, WRAP))
        }
        val reading = spec.optString("reading")
        val top = container.getChildAt(0) as TextView
        val label = container.getChildAt(1) as TextView
        top.visibility = if (reading.isEmpty()) View.GONE else View.VISIBLE
        top.text = reading
        top.textSize = spec.optDouble("readingSize", 13.0).coerceIn(8.0, 40.0).toFloat()
        top.textLocale = Locale.JAPANESE
        val pitchMark = spec.optBoolean("pitchMark")
        top.typeface = if (pitchMark) Typeface.MONOSPACE else Typeface.DEFAULT
        top.setTextColor(if (pitchMark) NativePalette.header else NativePalette.muted)
        top.gravity = Gravity.CENTER
        val links = spec.optJSONArray("links")
        val hasLinks = (links?.length() ?: 0) > 0
        val selectable = spec.optBoolean("selectable")
        val before = (current?.tag as? Bound)?.spec
        val resolvedReadings = spec.optJSONArray("resolvedReadings")
        describe(label, spec)
        if (label.isTextSelectable != selectable) label.setTextIsSelectable(selectable)
        if (before == null || before.optString("text") != text ||
            before.optJSONArray("highlight")?.toString() != spec.optJSONArray("highlight")?.toString() ||
            before.optBoolean("teachingHighlight") != spec.optBoolean("teachingHighlight") ||
            before.optJSONArray("resolvedReadings")?.toString() != resolvedReadings?.toString() ||
            before.optJSONArray("links")?.toString() != links?.toString()) {
            val styled = formatted(text, spec.optJSONArray("highlight"), links, spec.optBoolean("teachingHighlight"))
            label.text = if (resolvedReadings == null) styled else KanaRubySpan.restoreReadings(styled, resolvedReadings)
            if (spec.optBoolean("cueRuby") && resolvedReadings == null) KanaRubySpan.apply(label)
        }
        val movement = when {
            selectable && hasLinks -> (label.movementMethod as? SelectableLinks) ?: SelectableLinks()
            selectable -> ArrowKeyMovementMethod.getInstance()
            hasLinks -> LinkMovementMethod.getInstance()
            else -> null
        }
        if (label.movementMethod !== movement) label.movementMethod = movement
        label.isClickable = selectable || hasLinks
        label.isLongClickable = selectable
        label.isFocusable = selectable || hasLinks
        label.setLinkTextColor(NativePalette.header)
        val spelling = style.startsWith("spelling_")
        label.gravity = if (reading.isEmpty() && style != "slot" && !spelling && !spec.optBoolean("center"))
            Gravity.START else Gravity.CENTER
        val defaultSize = when (style) {
            "prompt" -> 26f
            "title" -> 19f
            "header" -> 23f
            "header_caption", "caption" -> 13f
            else -> 16f
        }
        label.textSize = spec.optDouble("size", defaultSize.toDouble()).coerceIn(11.0, 40.0).toFloat()
        label.textLocale = if (spec.optBoolean("study")) Locale.JAPANESE else context.resources.configuration.locales[0]
        val emphasized = style == "spelling_target" || style == "spelling_error" ||
            spec.optBoolean("bold", style in setOf("title", "header", "prompt", "pitch_mark"))
        label.setTypeface(null, if (emphasized) Typeface.BOLD else Typeface.NORMAL)
        label.setTextColor(when (style) {
            "result_incorrect", "spelling_error" -> Color.rgb(154, 30, 32)
            "result_correct", "spelling_target" -> NativePalette.good
            "result_assisted" -> Color.rgb(122, 77, 0)
            "result_ungraded" -> NativePalette.muted
            "header_caption", "caption", "muted", "spelling_attempt" -> NativePalette.muted
            "pitch_mark" -> NativePalette.header
            else -> NativePalette.ink
        })
        val slot = style == "slot"
        label.minimumHeight = if (slot) context.dp(48) else 0
        label.minimumWidth = if (slot) context.dp(48) else 0
        if (slot != (before?.optString("style") == "slot")) {
            label.background = if (slot) shape(NativePalette.pale, NativePalette.border) else null
        }
        val previousStyle = before?.optString("style").orEmpty()
        if (style != previousStyle && (spelling || previousStyle.startsWith("spelling_") ||
                style.startsWith("result_") || previousStyle.startsWith("result_"))) {
            val fill = when (style) {
                "result_incorrect", "spelling_error" -> Color.rgb(255, 226, 223)
                "result_correct", "spelling_target" -> NativePalette.pale
                "result_assisted" -> Color.rgb(255, 242, 211)
                "result_ungraded" -> NativePalette.disabledSurface
                else -> null
            }
            // Keep both halves of every spelling column the same size, even for omissions.
            val x = context.dp(if (spelling) 3 else if (fill != null) 14 else 0)
            val y = context.dp(if (spelling) 1 else if (fill == null) 0 else if (style == "result_incorrect") 10 else 6)
            container.background = fill?.let { shape(it, it, if (spelling) 5 else 12) }
            container.setPadding(x, y, x, y)
        }
        return container
    }

    private fun formatted(text: String, ranges: JSONArray?, links: JSONArray?, teachingHighlight: Boolean): CharSequence {
        if (ranges == null && links == null) return text
        return SpannableString(text).apply {
            for (index in 0 until (ranges?.length() ?: 0)) {
                val range = ranges?.optJSONArray(index) ?: continue
                val start = range.optInt(0, -1)
                val end = range.optInt(1, -1)
                if (start in 0 until end && end <= length) {
                    if (teachingHighlight) {
                        setSpan(ForegroundColorSpan(0xFF9A3D00.toInt()), start, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                        setSpan(StyleSpan(Typeface.BOLD), start, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                    } else {
                        setSpan(BackgroundColorSpan(NativePalette.pale), start, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                    }
                }
            }
            for (index in 0 until (links?.length() ?: 0)) {
                val link = links?.optJSONObject(index) ?: continue
                val start = link.optInt("start", -1)
                val end = link.optInt("end", -1)
                val id = link.nativeString("id")
                if (start in 0 until end && end <= length && id.isNotEmpty()) {
                    setSpan(object : ClickableSpan() {
                        override fun onClick(widget: View) {
                            if (id in actions) sendClick(id, false)
                        }
                    }, start, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
            }
        }
    }

    private fun group(current: LinearLayout?, spec: JSONObject, kind: String): LinearLayout {
        val result = current ?: column()
        val search = kind == "study_search"
        val horizontal = kind == "row" || search
        result.orientation = if (horizontal) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
        result.gravity = when {
            !horizontal || spec.optString("align") == "top" -> Gravity.TOP
            spec.optString("align") == "end" -> Gravity.END or Gravity.CENTER_VERTICAL
            else -> Gravity.CENTER_VERTICAL
        }
        val isCard = kind == "card"
        val inset = context.dp(spec.optInt("padding", if (isCard) 12 else 0))
        result.setPadding(inset, inset, inset, inset)
        if (isCard && current == null) result.background = shape(NativePalette.white, NativePalette.border)
        val children = spec.optJSONArray("children") ?: JSONArray()
        val rows = if (kind == "grid") gridRows(children, spec) else children
        sync(result, rows, horizontal)
        if (search) KanaNativeStudyPage.styleSearch(result)
        return result
    }

    private fun gridRows(children: JSONArray, spec: JSONObject): JSONArray {
        val rows = JSONArray()
        val choices = spec.optBoolean("choiceBank")
        val count = spec.optInt("columns", 2).coerceIn(1, 8)
        if (choices) {
            val label = when {
                spec.optBoolean("immediate") -> "点选即提交"
                spec.has("immediate") -> "选项预览"
                else -> "本题选项"
            }
            rows.put(JSONObject().put("kind", "text").put("text", label).put("style", "caption").put("gap", 0))
        }
        for (start in 0 until children.length() step count) {
            val row = JSONArray()
            for (column in 0 until count) {
                val child = children.optJSONObject(start + column)
                row.put((child?.let { JSONObject(it.toString()) } ?: JSONObject().put("kind", "spacer"))
                    .put("weight", 1))
            }
            val line = JSONObject().put("kind", "row").put("children", row)
            if (choices) {
                line.put("gap", 8)
                for (index in 0 until row.length()) row.getJSONObject(index).put("gap", if (index == count - 1) 0 else 8)
            }
            rows.put(line)
        }
        return rows
    }

    private class ActionButton(context: Context) : Button(context) {
        var marker = ""
        private val markPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { textAlign = Paint.Align.CENTER }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            if (marker.isEmpty()) return
            markPaint.color = currentTextColor
            markPaint.textSize = context.dp(22).toFloat()
            val baseline = (height - markPaint.ascent() - markPaint.descent()) / 2f
            canvas.drawText(marker, context.dp(15).toFloat(), baseline, markPaint)
        }
    }

    private fun button(current: Button?, spec: JSONObject, text: String, style: String): Button {
        val view = current as? ActionButton ?: ActionButton(context).apply {
            isAllCaps = false
            stateListAnimator = null
        }
        val selected = spec.optBoolean("selected")
        val review = style.startsWith("review")
        view.marker = when (style) {
            "review_correct" -> "✓"
            "review_incorrect" -> "×"
            else -> ""
        }
        val rating = style in setOf("again", "hard", "good", "easy")
        val back = style == "header" && spec.nativeString("id") == "@back"
        val compactHelp = style == "answer_help"
        val transparent = style in setOf("header", "tab", "quiet", "answer_help")
        val foreground = when (style) {
            "primary", "again", "hard", "good", "easy" -> NativePalette.white
            "review_correct" -> NativePalette.good
            "review_incorrect", "danger" -> NativePalette.danger
            "review" -> NativePalette.muted
            "header" -> if (back) NativePalette.ink else NativePalette.header
            "answer_help" -> NativePalette.header
            "tab", "quiet" -> if (selected) NativePalette.header else NativePalette.muted
            else -> if (selected) NativePalette.header else NativePalette.ink
        }
        val background = when (style) {
            "primary" -> NativePalette.header
            "header", "tab", "quiet", "answer_help" -> Color.TRANSPARENT
            "danger" -> Color.rgb(255, 232, 228)
            "again", "hard", "easy", "good" -> NativePalette.ink
            "review_correct" -> Color.rgb(225, 243, 230)
            "review_incorrect" -> Color.rgb(252, 230, 228)
            else -> if (selected) NativePalette.pale else NativePalette.white
        }
        val outline = if (style == "secondary" || style.isEmpty()) {
            if (selected) NativePalette.header else NativePalette.border
        } else background
        val bound = current?.tag as? Bound
        if (bound == null || bound.spec.optBoolean("selected") != selected || bound.spec.optString("style") != style) {
            val radius = when {
                rating || style == "primary" -> 16
                else -> 12
            }
            val surface = shape(background, outline, radius).apply {
                if (!transparent && !review) {
                    setColor(enabledColors(background, NativePalette.disabledSurface))
                    setStroke(context.dp(1), enabledColors(outline, NativePalette.border))
                }
            }
            view.background = RippleDrawable(ColorStateList.valueOf(0x24104F46), surface,
                shape(Color.WHITE, Color.WHITE, radius))
            val icon = if (style == "tab") TabIcon(context, spec.nativeString("id"), selected) else null
            view.setCompoundDrawables(null, icon, null, null)
        }
        view.text = text
        if (spec.optBoolean("choiceRuby")) KanaRubySpan.apply(view)
        val defaultSize = when {
            back -> 28.0
            style == "primary" -> 18.0
            rating -> 17.0
            style == "tab" || style == "header" || compactHelp -> 13.0
            else -> 16.0
        }
        view.textSize = if (rating || style == "primary") defaultSize.toFloat()
                        else spec.optDouble("size", defaultSize).coerceIn(11.0, 40.0).toFloat()
        view.textLocale = if (spec.optBoolean("study")) Locale.JAPANESE else context.resources.configuration.locales[0]
        view.gravity = if (spec.optString("align") == "start") Gravity.CENTER_VERTICAL or Gravity.START else Gravity.CENTER
        val minimumHeight = when {
            rating -> 59
            style == "primary" -> 56
            style == "tab" -> 60
            else -> 48
        }
        view.minimumHeight = context.dp(maxOf(spec.optInt("height"), minimumHeight))
        view.minimumWidth = context.dp(48)
        if (back || compactHelp || spec.optBoolean("compact")) view.minWidth = context.dp(48)
        // Keep short actions readable in a crowded row without shrinking the type or hit area.
        val config = context.resources.configuration
        val inset = context.dp(if (text.length <= 5 && config.screenWidthDp < 360 && config.fontScale > 1.2f) 3 else 8)
        val margin = if (review || spec.optBoolean("choice")) context.dp(29) else inset
        view.setPadding(margin, context.dp(6), margin, context.dp(6))
        view.setTextColor(enabledColors(foreground, if (review) foreground else NativePalette.muted))
        view.isSelected = selected
        view.setTypeface(null, if (back || selected || rating || style == "primary") Typeface.BOLD else Typeface.NORMAL)
        action(view, spec, spec.optString("id"))
        return view
    }

    private fun action(view: View, spec: JSONObject, id: String) {
        bindings.getOrPut(view) { BoundAction(view) }.bind(view, spec, id)
    }

    private inner class BoundAction(view: View) : View.OnAttachStateChangeListener {
        private var id = ""
        private var enabled = false
        private var repeatable = false
        private var requested = false
        private var detached = false
        private var pressed: Int? = null
        private val touchSlop = ViewConfiguration.get(context).scaledTouchSlop

        init {
            view.addOnAttachStateChangeListener(this)
            view.setOnTouchListener { target, event ->
                when (event.actionMasked) {
                    MotionEvent.ACTION_DOWN -> {
                        val epoch = if (enabled) pressEpoch() else -1
                        pressed = epoch
                        epoch < 0
                    }
                    MotionEvent.ACTION_UP -> {
                        val started = pressed
                        val invalid = started == null || started < 0 || started != pressEpoch() || !within(target, event)
                        if (invalid) {
                            pressed = null
                            cancelPress(target)
                        } else if (!target.isPressed) {
                            // A layout can clear Android's visual press during a still-valid gesture.
                            // Let View complete its usual click, including its accessibility event.
                            target.isPressed = true
                        }
                        invalid
                    }
                    MotionEvent.ACTION_MOVE -> {
                        if (pressed != null && !within(target, event)) cancelPress(target)
                        pressed == -1
                    }
                    MotionEvent.ACTION_POINTER_DOWN -> {
                        cancelPress(target)
                        true
                    }
                    MotionEvent.ACTION_CANCEL -> {
                        pressed = null
                        false
                    }
                    else -> pressed == -1
                }
            }
            view.setOnClickListener {
                val started = pressed
                pressed = null
                if (enabled && !detached && (started == null || started >= 0 && started == pressEpoch())) {
                    sendClick(id, repeatable)
                }
            }
        }

        fun bind(view: View, spec: JSONObject, id: String) {
            if (this.id != id) cancelPress(view)
            this.id = id
            requested = spec.optBoolean("enabled", true)
            repeatable = spec.optBoolean("repeatable")
            updateAvailability(view)
        }

        fun updateAvailability(view: View) {
            val available = requested && id in actions
            if (enabled && !available) cancelPress(view)
            enabled = available
            if (view.isEnabled != available) view.isEnabled = available
            if (view.isFocusable != available) view.isFocusable = available
            if (view.isClickable != available) view.isClickable = available
        }

        private fun within(view: View, event: MotionEvent): Boolean =
            event.x >= -touchSlop && event.x < view.width + touchSlop &&
                event.y >= -touchSlop && event.y < view.height + touchSlop

        private fun cancelPress(view: View) {
            if (pressed != null) pressed = -1
            view.cancelPendingInputEvents()
            view.isPressed = false
        }

        override fun onViewDetachedFromWindow(view: View) {
            detached = true
            cancelPress(view)
        }

        override fun onViewAttachedToWindow(view: View) {
            detached = false
            pressed = null
        }
    }

    private fun field(current: Field?, spec: JSONObject, text: String): Field {
        val id = spec.optString("id")
        val view = current ?: Field(context, { if (id in inputs) editEpoch() else -1 }, pendingFields) { sendEdit(id, it) }
        val before = (current?.tag as? Bound)?.spec
        view.bind(spec, before, text, id in inputs)
        val submit = spec.nativeString("submit")
        if (submit.isNotEmpty()) view.setOnEditorActionListener { _, action, event ->
            val enter = !spec.optBoolean("multiline") && event?.keyCode == KeyEvent.KEYCODE_ENTER &&
                event.action == KeyEvent.ACTION_DOWN && !event.isShiftPressed
            if (action == EditorInfo.IME_ACTION_DONE || enter) {
                view.publish()
                sendClick(submit, false)
                true
            } else false
        } else view.setOnEditorActionListener(null)
        return view
    }

    fun publishFocused(view: View?) {
        pendingFields.toList().forEach { it.publish() }
        (view as? Field)?.publish()
    }

    fun forgetSensitive(view: View) {
        when (view) {
            is Field -> view.forgetSensitive()
            is ViewGroup -> for (index in 0 until view.childCount) forgetSensitive(view.getChildAt(index))
        }
    }

    private fun list(current: ListView?, spec: JSONObject): ListView {
        val view = current ?: ListView(context).apply { dividerHeight = context.dp(2) }
        val rows = spec.optJSONArray("children") ?: JSONArray()
        val adapter = view.adapter as? Rows ?: Rows().also { view.adapter = it }
        adapter.update(rows)
        return view
    }

    private inner class Rows : BaseAdapter() {
        private var items = JSONArray()

        fun update(data: JSONArray) {
            if (data.toString() != items.toString()) {
                items = data
                notifyDataSetChanged()
            }
        }

        override fun getCount(): Int = items.length()
        override fun getItem(position: Int): JSONObject = items.getJSONObject(position)
        override fun getItemId(position: Int): Long = position.toLong()
        override fun getView(position: Int, convertView: View?, parent: ViewGroup): View {
            val row = convertView as? LinearLayout ?: column()
            sync(row, JSONArray().put(getItem(position)))
            return row
        }
    }

    private fun shape(fill: Int, stroke: Int, radius: Int = 12): GradientDrawable = GradientDrawable().apply {
        setColor(fill)
        cornerRadius = context.dp(radius).toFloat()
        setStroke(context.dp(1), stroke)
    }

    private fun column(): LinearLayout = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }

    private class SelectableLinks : ArrowKeyMovementMethod() {
        private var down: ClickableSpan? = null
        private var x = 0f
        private var y = 0f

        override fun onTouchEvent(widget: TextView, buffer: Spannable, event: MotionEvent): Boolean {
            val handled = super.onTouchEvent(widget, buffer, event)
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    down = link(widget, buffer, event)
                    x = event.x
                    y = event.y
                }
                MotionEvent.ACTION_MOVE -> {
                    val slop = ViewConfiguration.get(widget.context).scaledTouchSlop
                    if (kotlin.math.abs(event.x - x) > slop || kotlin.math.abs(event.y - y) > slop) down = null
                }
                MotionEvent.ACTION_CANCEL -> down = null
                MotionEvent.ACTION_UP -> {
                    val span = down
                    down = null
                    if (span != null && span === link(widget, buffer, event) &&
                        event.eventTime - event.downTime < ViewConfiguration.getLongPressTimeout()) {
                        span.onClick(widget)
                        return true
                    }
                }
            }
            return handled
        }

        private fun link(widget: TextView, buffer: Spannable, event: MotionEvent): ClickableSpan? {
            val offset = widget.getOffsetForPosition(event.x, event.y)
            if (offset < 0) return null
            return buffer.getSpans(offset, offset, ClickableSpan::class.java).firstOrNull { span ->
                offset < buffer.getSpanEnd(span)
            }
        }
    }

    private class ModelCheckBox(context: Context) : CheckBox(context) {
        private val standardMark = buttonDrawable
        private val standardTint = ColorStateList(
            arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf(android.R.attr.state_checked), intArrayOf()),
            intArrayOf(NativePalette.disabledMark, NativePalette.header, NativePalette.muted),
        )
        private val mixedMark = MixedMark(context, standardMark)

        init {
            buttonTintList = standardTint
            background = RippleDrawable(ColorStateList.valueOf(0x24104F46), null, ColorDrawable(Color.WHITE))
        }

        // The model owns the displayed state, including after a throttled tap.
        override fun toggle() = Unit

        fun render(checked: Boolean, mixed: Boolean) {
            val mark = if (mixed) mixedMark else standardMark
            if (buttonDrawable !== mark) {
                buttonTintList = if (mixed) null else standardTint
                buttonDrawable = mark
            }
            isChecked = checked && !mixed
            ViewCompat.setStateDescription(this, if (mixed) "部分选中" else null)
        }
    }

    private class MixedMark(context: Context, normal: Drawable?) : Drawable() {
        private val width = normal?.intrinsicWidth?.takeIf { it > 0 } ?: context.dp(24)
        private val height = normal?.intrinsicHeight?.takeIf { it > 0 } ?: context.dp(24)
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { strokeCap = Paint.Cap.ROUND }

        override fun getIntrinsicWidth() = width
        override fun getIntrinsicHeight() = height
        override fun isStateful() = true

        override fun onStateChange(stateSet: IntArray): Boolean {
            invalidateSelf()
            return true
        }

        override fun draw(canvas: Canvas) {
            val copy = canvas.save()
            canvas.translate(bounds.left.toFloat(), bounds.top.toFloat())
            canvas.scale(bounds.width() / 24f, bounds.height() / 24f)
            paint.color = if (android.R.attr.state_enabled in state) NativePalette.header else NativePalette.disabledMark
            canvas.drawRoundRect(3f, 3f, 21f, 21f, 3f, 3f, paint)
            paint.color = NativePalette.white
            paint.strokeWidth = 2f
            canvas.drawLine(7f, 12f, 17f, 12f, paint)
            canvas.restoreToCount(copy)
        }

        override fun setAlpha(alpha: Int) { paint.alpha = alpha }
        override fun setColorFilter(colorFilter: ColorFilter?) { paint.colorFilter = colorFilter }
        @Deprecated("Deprecated in Drawable")
        override fun getOpacity() = PixelFormat.TRANSLUCENT
    }

    private class TabIcon(context: Context, private val id: String, private val selected: Boolean) : Drawable() {
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            strokeCap = Paint.Cap.ROUND
            strokeJoin = Paint.Join.ROUND
        }

        init {
            setBounds(0, 0, context.dp(52), context.dp(27))
        }

        override fun draw(canvas: Canvas) {
            val copy = canvas.save()
            canvas.translate(bounds.left.toFloat(), bounds.top.toFloat())
            canvas.scale(bounds.width() / 52f, bounds.height() / 27f)
            if (selected) {
                paint.style = Paint.Style.FILL
                paint.color = NativePalette.pale
                canvas.drawRoundRect(0f, 0f, 52f, 27f, 14f, 14f, paint)
            }
            canvas.translate(16f, 3f)
            paint.style = Paint.Style.STROKE
            paint.strokeWidth = 1.6f
            paint.color = if (selected) NativePalette.header else NativePalette.muted
            val path = Path()
            when (id.substringAfterLast('.')) {
                "home" -> {
                    path.moveTo(2f, 9f)
                    path.lineTo(10f, 2f)
                    path.lineTo(18f, 9f)
                    path.moveTo(4f, 8f)
                    path.lineTo(4f, 18f)
                    path.lineTo(16f, 18f)
                    path.lineTo(16f, 8f)
                    path.moveTo(8f, 18f)
                    path.lineTo(8f, 12f)
                    path.lineTo(12f, 12f)
                    path.lineTo(12f, 18f)
                }
                "practice_hub" -> {
                    canvas.drawCircle(10f, 10f, 8f, paint)
                    path.moveTo(7f, 6f)
                    path.lineTo(14f, 10f)
                    path.lineTo(7f, 14f)
                    path.close()
                }
                "learning_library" -> {
                    path.moveTo(10f, 5f)
                    path.quadTo(6f, 2f, 2f, 4f)
                    path.lineTo(2f, 16f)
                    path.quadTo(6f, 14f, 10f, 17f)
                    path.quadTo(14f, 14f, 18f, 16f)
                    path.lineTo(18f, 4f)
                    path.quadTo(14f, 2f, 10f, 5f)
                    path.lineTo(10f, 17f)
                }
                else -> {
                    for (index in 0..2) {
                        val y = 5f + index * 5f
                        val x = if (index == 1) 13f else 7f
                        canvas.drawLine(3f, y, x - 2f, y, paint)
                        canvas.drawCircle(x, y, 2f, paint)
                        canvas.drawLine(x + 2f, y, 17f, y, paint)
                    }
                }
            }
            canvas.drawPath(path, paint)
            canvas.restoreToCount(copy)
        }

        override fun setAlpha(alpha: Int) { paint.alpha = alpha }
        override fun setColorFilter(colorFilter: ColorFilter?) { paint.colorFilter = colorFilter }
        @Deprecated("Deprecated in Drawable")
        override fun getOpacity() = PixelFormat.TRANSLUCENT
    }

    private class Field(
        context: Context,
        private val scope: () -> Int,
        private val pendingFields: MutableSet<Field>,
        private val onEdit: (String) -> Unit,
    ) : EditText(context) {
        private data class PendingEdit(val scope: Int, val payload: String)

        // The keyboard may replace its whole composing word on every key.
        // Draw the reading without changing its buffer or restarting the IME.
        private class KanaPreview(val kana: String) : android.text.style.ReplacementSpan(), android.text.NoCopySpan {
            override fun getSize(paint: Paint, text: CharSequence, start: Int, end: Int, fm: Paint.FontMetricsInt?): Int {
                if (fm != null) paint.getFontMetricsInt(fm)
                return kotlin.math.ceil(paint.measureText(kana)).toInt()
            }
            override fun draw(canvas: Canvas, text: CharSequence, start: Int, end: Int,
                              x: Float, top: Int, y: Int, bottom: Int, paint: Paint) {
                canvas.drawText(kana, x, y.toFloat(), paint)
            }
        }

        private var preview: KanaPreview? = null

        private fun showReading(buffer: Editable, raw: String, value: String) {
            val first = BaseInputConnection.getComposingSpanStart(buffer)
            val end = BaseInputConnection.getComposingSpanEnd(buffer)
            if (first < 0 || end <= first || raw == value || raw != buffer.toString()) return
            val suffix = raw.substring(end)
            val until = value.length - suffix.length
            val start = minOf(first, raw.commonPrefixWith(value).length)
            if (until <= start || !value.endsWith(suffix)) return
            preview = KanaPreview(value.substring(start, until)).also {
                buffer.setSpan(it, start, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
        }

        private var updating = false
        private var lastEdit: PendingEdit? = null
        private var pendingEdit: PendingEdit? = null
        private var deferredAnswer = false
        private var answerField = false
        private var answerInput = false
        private var sensitive = false
        private var editable = false
        private var connectionGeneration = 0
        private val defaultMinimumWidth = minimumWidth
        private val defaultTextSize = textSize
        private val edited = Runnable { drainEdit() }

        init {
            id = View.generateViewId()
            minimumHeight = context.dp(48)
            setPadding(context.dp(8), context.dp(6), context.dp(8), context.dp(6))
            setTextColor(enabledColors(NativePalette.ink, NativePalette.muted))
            setHintTextColor(NativePalette.muted)
            highlightColor = NativePalette.selection
            backgroundTintList = ColorStateList(
                arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf(android.R.attr.state_focused), intArrayOf()),
                intArrayOf(NativePalette.disabledMark, NativePalette.header, NativePalette.muted),
            )
            if (Build.VERSION.SDK_INT >= 29) {
                textCursorDrawable = textCursorDrawable?.mutate()?.apply { setTint(NativePalette.header) }
                textSelectHandle?.mutate()?.apply { setTint(NativePalette.header) }?.let(::setTextSelectHandle)
                textSelectHandleLeft?.mutate()?.apply { setTint(NativePalette.header) }?.let(::setTextSelectHandleLeft)
                textSelectHandleRight?.mutate()?.apply { setTint(NativePalette.header) }?.let(::setTextSelectHandleRight)
            }
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
                override fun afterTextChanged(s: Editable?) = queueEdit()
            })
        }

        fun bind(spec: JSONObject, before: JSONObject?, value: String, subscribed: Boolean) {
            updating = true
            try {
                val wasEditable = editable
                editable = subscribed && !spec.optBoolean("readonly") && spec.optBoolean("enabled", true)
                val multiline = spec.optBoolean("multiline")
                val inline = spec.optBoolean("inline")
                val answer = spec.optBoolean("answer")
                answerField = answer
                // "answer" also controls layout and edit batching. A short reply
                // embedded in a normal form only opts in to the keyboard policy.
                val wasAnswerInput = answerInput
                answerInput = spec.optBoolean("answerInput", answer)
                val wasSensitive = sensitive
                sensitive = spec.optBoolean("sensitive") || spec.optBoolean("password")
                val variation = when {
                    spec.optBoolean("password") -> InputType.TYPE_TEXT_VARIATION_PASSWORD
                    answerInput || spec.optBoolean("latin") -> InputType.TYPE_TEXT_VARIATION_NORMAL or
                        InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                    else -> InputType.TYPE_TEXT_VARIATION_NORMAL
                }
                var type = InputType.TYPE_CLASS_TEXT or variation
                if (multiline) type = type or InputType.TYPE_TEXT_FLAG_MULTI_LINE
                if (inputType != type) inputType = type
                imeOptions = if (spec.nativeString("submit").isEmpty()) EditorInfo.IME_ACTION_NONE else EditorInfo.IME_ACTION_DONE
                if (sensitive || answerInput) imeOptions = imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
                importantForAutofill = if (sensitive) View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
                                      else if (answerInput) View.IMPORTANT_FOR_AUTOFILL_NO
                                      else View.IMPORTANT_FOR_AUTOFILL_AUTO
                isSaveEnabled = !sensitive
                isEnabled = spec.optBoolean("enabled", true)
                if (!editable && hasFocus()) {
                    val ime = context.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
                    ime.hideSoftInputFromWindow(windowToken, 0)
                    clearFocus()
                }
                isFocusable = editable
                isFocusableInTouchMode = editable
                isCursorVisible = editable
                showSoftInputOnFocus = editable
                hint = spec.optString("hint")
                minimumWidth = if (inline) context.dp(104) else defaultMinimumWidth
                if (inline) textSize = spec.optDouble("size", 22.0).coerceIn(16.0, 40.0).toFloat()
                else setTextSize(android.util.TypedValue.COMPLEX_UNIT_PX, defaultTextSize)
                // The kana pad reuses this field. End the old composition and its
                // duplicate-edit history even when both modes show empty text.
                val reset = before != null && (wasSensitive != sensitive || wasAnswerInput != answerInput ||
                    before.optInt("revision") != spec.optInt("revision")
                    || (answer && wasEditable && !editable))
                val forceText = spec.optBoolean("forceText")
                if (forceText || reset || !editable) discardPendingEdit()
                if (forceText || reset) {
                    lastEdit = null
                    connectionGeneration++
                }
                // A render for the preceding edit can run between a keystroke
                // and its posted snapshot. Never overwrite that newer buffer or
                // move its caret. The next acknowledged bind must still apply
                // even when its converted value equals the skipped frame.
                if (answer && editable && before != null && pendingEdit?.scope == scope()) {
                    deferredAnswer = true
                    return
                }
                val reconcile = deferredAnswer
                deferredAnswer = false
                preview?.let { text?.removeSpan(it) }
                preview = null
                if (forceText || reset || reconcile || before == null || before.nativeString("text") != value ||
                    before.has("romajiSource")) {
                    val activeText = text
                    if (activeText != null) {
                        if (forceText || reset) BaseInputConnection.removeComposingSpans(activeText)
                        if ((forceText || reset || BaseInputConnection.getComposingSpanStart(activeText) < 0) &&
                            activeText.toString() != value) {
                            val index = selectionStart.coerceAtLeast(0)
                            setText(value)
                            lastEdit = null
                            setSelection(if (before == null) length() else index.coerceAtMost(length()))
                        }
                        if ((forceText || reset) && hasFocus()) {
                            val ime = context.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
                            ime.restartInput(this)
                        }
                    }
                }
                if (inline && answer && editable && spec.has("romajiSource")) {
                    text?.let { showReading(it, spec.getString("romajiSource"), value) }
                }
                if (spec.has("selectionStart") && BaseInputConnection.getComposingSpanStart(text) < 0) {
                    val start = spec.optInt("selectionStart").coerceIn(0, length())
                    val end = spec.optInt("selectionEnd", start).coerceIn(0, length())
                    if (selectionStart != start || selectionEnd != end) setSelection(start, end)
                }
                val returningToKeyboard = answer && before != null && !wasEditable && editable
                val enteringEditor = returningToKeyboard || before == null || before.optBoolean("readonly") || before.optString("focus") != "editor"
                if (enteringEditor && editable && spec.optString("focus") == "editor") {
                    val startingScope = scope()
                    post {
                        if (editable && (startingScope < 0 || startingScope == scope()) && isAttachedToWindow &&
                            isFocusableInTouchMode && requestFocus()) {
                            val ime = context.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
                            // Showing the IME alone can reuse the connection invalidated
                            // at blur. Rebind only after focus establishes the new generation.
                            if (returningToKeyboard) ime.restartInput(this)
                            ime.showSoftInput(this, InputMethodManager.SHOW_IMPLICIT)
                        }
                    }
                }
            } finally {
                updating = false
            }
        }

        fun forgetSensitive() {
            if (!sensitive) return
            discardPendingEdit()
            updating = true
            try {
                text?.clear()
                lastEdit = null
            } finally {
                updating = false
            }
        }

        private fun discardPendingEdit() {
            removeCallbacks(edited)
            pendingFields.remove(this)
            pendingEdit = null
        }

        private fun snapshot(currentScope: Int): PendingEdit? {
            if (updating || !editable || !isAttachedToWindow || currentScope < 0) return null
            val text = text ?: return null
            val payload = JSONObject().put("text", text.toString())
                .put("start", selectionStart).put("end", selectionEnd)
                .put("composing_start", BaseInputConnection.getComposingSpanStart(text))
                .put("composing_end", BaseInputConnection.getComposingSpanEnd(text)).toString()
            return PendingEdit(currentScope, payload)
        }

        private fun queueEdit(afterBlur: Boolean = false) {
            if (!hasFocus() && !afterBlur) return
            val snapshot = snapshot(scope()) ?: return
            pendingEdit = snapshot
            pendingFields.add(this)
            removeCallbacks(edited)
            // Keep a burst of Latin keys in the same Editable until typing
            // pauses. A single frame can split a syllable on high-refresh
            // displays. Submit and navigation still flush synchronously.
            if (answerField && !afterBlur) postDelayed(edited, 64L) else post(edited)
        }

        private fun drainEdit() {
            val edit = pendingEdit ?: return
            pendingFields.remove(this)
            pendingEdit = null
            if (isAttachedToWindow && editable && edit.scope == scope() && edit != lastEdit) {
                lastEdit = edit
                onEdit(edit.payload)
            }
        }

        fun publish() {
            val currentScope = scope()
            val queued = pendingEdit
            if (hasFocus() && (queued == null || queued.scope == currentScope)) {
                snapshot(currentScope)?.let { pendingEdit = it }
            }
            removeCallbacks(edited)
            drainEdit()
        }

        override fun onDetachedFromWindow() {
            connectionGeneration++
            discardPendingEdit()
            super.onDetachedFromWindow()
        }

        override fun onSelectionChanged(selStart: Int, selEnd: Int) {
            super.onSelectionChanged(selStart, selEnd)
            queueEdit()
        }

        override fun onFocusChanged(focused: Boolean, direction: Int, previouslyFocusedRect: android.graphics.Rect?) {
            // The old connection may finish composition after blur, but it cannot
            // start editing again if this field later receives focus.
            if (focused) connectionGeneration++
            super.onFocusChanged(focused, direction, previouslyFocusedRect)
        }

        override fun onCreateInputConnection(outAttrs: EditorInfo): InputConnection? {
            val connection = super.onCreateInputConnection(outAttrs) ?: return null
            if (answerInput) {
                // Enforce the request on the actual connection, including after a
                // keyboard switch. Ordinary composition and commitText remain intact.
                val automatic = InputType.TYPE_TEXT_FLAG_AUTO_CORRECT or InputType.TYPE_TEXT_FLAG_AUTO_COMPLETE
                outAttrs.inputType = (outAttrs.inputType and automatic.inv()) or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                outAttrs.imeOptions = outAttrs.imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
            }
            // Android can query a second connection without replacing the one
            // already served to the keyboard. A query does not end the edit session.
            val generation = connectionGeneration
            return if (Build.VERSION.SDK_INT >= 33) ModernEditingConnection(connection, generation)
                   else EditingConnection(connection, generation)
        }

        private open inner class EditingConnection(
            connection: InputConnection,
            private val generation: Int,
        ) : InputConnectionWrapper(connection, false) {
            private var closed = false

            protected fun applyEdit(edit: () -> Boolean): Boolean {
                if (!hasFocus() || !isCurrent()) return false
                return edit().also { if (it) queueEdit() }
            }

            private fun isCurrent() = !closed && editable && isAttachedToWindow &&
                generation == connectionGeneration && scope() >= 0

            override fun commitCompletion(text: CompletionInfo?): Boolean =
                !answerInput && applyEdit { super.commitCompletion(text) }

            override fun commitCorrection(correctionInfo: CorrectionInfo?): Boolean =
                !answerInput && applyEdit { super.commitCorrection(correctionInfo) }

            override fun closeConnection() {
                if (closed) return
                closed = true
                super.closeConnection()
            }

            override fun finishComposingText(): Boolean {
                if (!isCurrent()) return false
                val hadComposition = BaseInputConnection.getComposingSpanStart(text) >= 0
                return super.finishComposingText().also { if (it && hadComposition) queueEdit(afterBlur = true) }
            }

            override fun setComposingText(text: CharSequence?, newCursorPosition: Int): Boolean =
                applyEdit { super.setComposingText(text, newCursorPosition) }

            override fun setComposingRegion(start: Int, end: Int): Boolean = applyEdit { super.setComposingRegion(start, end) }

            override fun commitText(text: CharSequence?, newCursorPosition: Int): Boolean =
                applyEdit { super.commitText(text, newCursorPosition) }

            override fun deleteSurroundingText(beforeLength: Int, afterLength: Int): Boolean =
                applyEdit { super.deleteSurroundingText(beforeLength, afterLength) }

            override fun deleteSurroundingTextInCodePoints(beforeLength: Int, afterLength: Int): Boolean =
                applyEdit { super.deleteSurroundingTextInCodePoints(beforeLength, afterLength) }

            override fun setSelection(start: Int, end: Int): Boolean = applyEdit { super.setSelection(start, end) }

            override fun sendKeyEvent(event: KeyEvent): Boolean = applyEdit { super.sendKeyEvent(event) }

            override fun performEditorAction(actionCode: Int): Boolean = applyEdit { super.performEditorAction(actionCode) }
        }

        @RequiresApi(33)
        private inner class ModernEditingConnection(connection: InputConnection, generation: Int) :
            EditingConnection(connection, generation) {

            override fun setComposingText(text: CharSequence, newCursorPosition: Int, attribute: TextAttribute?): Boolean =
                applyEdit { super.setComposingText(text, newCursorPosition, attribute) }

            override fun setComposingRegion(start: Int, end: Int, attribute: TextAttribute?): Boolean =
                applyEdit { super.setComposingRegion(start, end, attribute) }

            override fun commitText(text: CharSequence, newCursorPosition: Int, attribute: TextAttribute?): Boolean =
                applyEdit { super.commitText(text, newCursorPosition, attribute) }
        }
    }

    private companion object {
        const val MATCH = ViewGroup.LayoutParams.MATCH_PARENT
        const val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT
    }
}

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
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.Editable
import android.text.InputType
import android.text.SpannableString
import android.text.Spanned
import android.text.TextWatcher
import android.text.style.BackgroundColorSpan
import android.text.style.ClickableSpan
import android.text.method.LinkMovementMethod
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.BaseInputConnection
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputConnection
import android.view.inputmethod.InputConnectionWrapper
import android.view.inputmethod.InputMethodManager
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
import androidx.core.view.ViewCompat
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import kotlin.math.roundToInt

internal object NativePalette {
    val paper = Color.rgb(246, 248, 245)
    val white = Color.WHITE
    val header = Color.rgb(11, 104, 87)
    val ink = Color.rgb(25, 61, 56)
    val muted = Color.rgb(85, 110, 104)
    val border = Color.rgb(207, 224, 216)
    val pale = Color.rgb(228, 242, 234)
    val danger = Color.rgb(146, 53, 46)
    val again = Color.rgb(175, 53, 70)
    val hard = Color.rgb(145, 85, 0)
    val good = Color.rgb(8, 112, 82)
    val easy = Color.rgb(40, 95, 171)
}

internal fun Context.dp(value: Int): Int = (value * resources.displayMetrics.density).roundToInt()

internal fun JSONObject.nativeString(name: String): String = if (isNull(name)) "" else optString(name)

internal class KanaNativeControls(
    private val context: Context,
    private val sendClick: (String, Boolean) -> Unit,
    private val sendEdit: (String, String) -> Unit,
    private val loadImage: (String) -> Bitmap?,
    private val pressEpoch: () -> Int,
) {
    var actions: Set<String> = emptySet()
    var inputs: Set<String> = emptySet()

    private data class Bound(val key: String, val kind: String, val spec: JSONObject)

    fun sync(parent: ViewGroup, nodes: JSONArray, horizontal: Boolean = false) {
        val specs = (0 until nodes.length()).map { index ->
            val spec = nodes.getJSONObject(index)
            val key = spec.optString("id").ifEmpty { spec.optString("key").ifEmpty { "#$index" } }
            Bound(key, spec.getString("kind"), spec)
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
        val weight = spec.optDouble("weight", 0.0).toFloat()
        val kind = spec.optString("kind")
        val height = when {
            kind == "list" -> context.dp(spec.optInt("height", 240))
            kind == "answer_image" && spec.has("height") -> context.dp(spec.optInt("height").coerceIn(1, 600))
            else -> WRAP
        }
        val width = when {
            horizontal && weight > 0 -> 0
            kind == "answer_image" && spec.has("width") -> context.dp(spec.optInt("width").coerceIn(1, 600))
            horizontal -> WRAP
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
            "checkbox" -> (current as? CheckBox ?: CheckBox(context)).apply {
                this.text = text
                isChecked = spec.optBoolean("checked")
                minimumHeight = context.dp(48)
                setTextColor(NativePalette.ink)
                if (!action(this, spec, spec.optString("id"))) isClickable = false
            }
            "field" -> field(current as? Field, spec, text)
            "ink" -> (current as? NativeAnswerLayout.Ink ?: NativeAnswerLayout.Ink(context)).apply {
                val id = spec.optString("id")
                this.pressEpoch = this@KanaNativeControls.pressEpoch
                onStroke = if (id in inputs) ({ payload -> sendEdit(id, payload) }) else null
                bind(spec)
            }
            "column", "card", "row", "grid" -> group(current as? LinearLayout, spec, kind)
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
        val container = current ?: column().apply {
            addView(TextView(context), LinearLayout.LayoutParams(MATCH, WRAP))
            addView(TextView(context), LinearLayout.LayoutParams(MATCH, WRAP))
        }
        val reading = spec.optString("reading")
        val top = container.getChildAt(0) as TextView
        val label = container.getChildAt(1) as TextView
        top.visibility = if (reading.isEmpty()) View.GONE else View.VISIBLE
        top.text = reading
        top.textSize = 13f
        top.setTextColor(NativePalette.muted)
        top.gravity = Gravity.CENTER
        val links = spec.optJSONArray("links")
        describe(label, spec)
        if ((current?.tag as? Bound)?.spec?.toString() != spec.toString()) {
            label.text = formatted(text, spec.optJSONArray("highlight"), links)
            label.movementMethod = if ((links?.length() ?: 0) > 0) LinkMovementMethod.getInstance() else null
            label.setLinkTextColor(NativePalette.header)
        }
        label.gravity = if (reading.isEmpty() && style != "slot") Gravity.START else Gravity.CENTER
        val defaultSize = when (style) {
            "prompt" -> 26f
            "title" -> 19f
            "header" -> 23f
            "header_caption", "caption" -> 13f
            else -> 16f
        }
        label.textSize = spec.optDouble("size", defaultSize.toDouble()).coerceIn(11.0, 40.0).toFloat()
        label.textLocale = if (spec.optBoolean("study")) Locale.JAPANESE else context.resources.configuration.locales[0]
        label.setTypeface(null, if (style in setOf("title", "header", "prompt")) Typeface.BOLD else Typeface.NORMAL)
        label.setTextColor(when (style) {
            "header_caption", "caption", "muted" -> NativePalette.muted
            else -> NativePalette.ink
        })
        val slot = style == "slot"
        label.minimumHeight = if (slot) context.dp(48) else 0
        label.minimumWidth = if (slot) context.dp(48) else 0
        if (slot && current == null) label.background = shape(NativePalette.pale, NativePalette.border)
        return container
    }

    private fun formatted(text: String, ranges: JSONArray?, links: JSONArray?): CharSequence {
        if (ranges == null && links == null) return text
        return SpannableString(text).apply {
            for (index in 0 until (ranges?.length() ?: 0)) {
                val range = ranges?.optJSONArray(index) ?: continue
                val start = range.optInt(0, -1)
                val end = range.optInt(1, -1)
                if (start in 0 until end && end <= length) {
                    setSpan(BackgroundColorSpan(NativePalette.pale), start, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
            }
            for (index in 0 until (links?.length() ?: 0)) {
                val link = links?.optJSONObject(index) ?: continue
                val start = link.optInt("start", -1)
                val end = link.optInt("end", -1)
                val id = link.nativeString("id")
                if (start in 0 until end && end <= length && id in actions) {
                    setSpan(object : ClickableSpan() {
                        override fun onClick(widget: View) = sendClick(id, false)
                    }, start, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
            }
        }
    }

    private fun group(current: LinearLayout?, spec: JSONObject, kind: String): LinearLayout {
        val result = current ?: column()
        val horizontal = kind == "row"
        result.orientation = if (horizontal) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
        result.gravity = if (horizontal) Gravity.CENTER_VERTICAL else Gravity.TOP
        val isCard = kind == "card"
        val inset = context.dp(spec.optInt("padding", if (isCard) 12 else 0))
        result.setPadding(inset, inset, inset, inset)
        if (isCard && current == null) result.background = shape(NativePalette.white, NativePalette.border)
        val children = spec.optJSONArray("children") ?: JSONArray()
        sync(result, if (kind == "grid") gridRows(children, spec.optInt("columns", 2)) else children, horizontal)
        return result
    }

    private fun gridRows(children: JSONArray, requested: Int): JSONArray {
        val rows = JSONArray()
        val count = requested.coerceIn(1, 8)
        for (start in 0 until children.length() step count) {
            val row = JSONArray()
            for (column in 0 until count) {
                val child = children.optJSONObject(start + column)
                row.put((child?.let { JSONObject(it.toString()) } ?: JSONObject().put("kind", "spacer"))
                    .put("weight", 1))
            }
            rows.put(JSONObject().put("kind", "row").put("children", row))
        }
        return rows
    }

    private fun button(current: Button?, spec: JSONObject, text: String, style: String): Button {
        val view = current ?: Button(context).apply {
            isAllCaps = false
            stateListAnimator = null
        }
        val selected = spec.optBoolean("selected")
        val rating = style in setOf("again", "hard", "good", "easy")
        val foreground = when (style) {
            "primary", "again", "hard", "good", "easy" -> NativePalette.white
            "danger" -> NativePalette.danger
            "header", "tab", "quiet" -> if (selected) NativePalette.header else NativePalette.muted
            else -> NativePalette.ink
        }
        val background = when (style) {
            "primary" -> NativePalette.header
            "header", "tab", "quiet" -> Color.TRANSPARENT
            "danger" -> Color.rgb(255, 232, 228)
            "again" -> NativePalette.again
            "hard" -> NativePalette.hard
            "easy" -> NativePalette.easy
            "good" -> NativePalette.good
            else -> if (selected) NativePalette.pale else NativePalette.white
        }
        val outline = if (style == "secondary" || style.isEmpty()) NativePalette.border else background
        val bound = current?.tag as? Bound
        if (bound == null || bound.spec.optBoolean("selected") != selected || bound.spec.optString("style") != style) {
            val radius = when {
                rating || style == "primary" -> 16
                else -> 12
            }
            view.background = RippleDrawable(ColorStateList.valueOf(0x24104F46), shape(background, outline, radius),
                shape(Color.WHITE, Color.WHITE, radius))
            val icon = if (style == "tab") TabIcon(context, spec.nativeString("id"), selected) else null
            view.setCompoundDrawables(null, icon, null, null)
        }
        view.text = text
        val defaultSize = when {
            style == "primary" -> 18.0
            rating -> 17.0
            style == "tab" || style == "header" -> 13.0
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
        view.setPadding(context.dp(8), context.dp(6), context.dp(8), context.dp(6))
        view.setTextColor(foreground)
        view.isSelected = selected
        view.setTypeface(null, if (selected || rating || style == "primary") Typeface.BOLD else Typeface.NORMAL)
        val enabled = action(view, spec, spec.optString("id"))
        view.alpha = if (enabled) 1f else 0.55f
        return view
    }

    private fun action(view: View, spec: JSONObject, id: String): Boolean {
        val enabled = spec.optBoolean("enabled", true) && id in actions
        view.isEnabled = enabled
        view.isFocusable = enabled
        val repeatable = spec.optBoolean("repeatable")
        var pressed: Int? = null
        view.setOnTouchListener(if (!enabled) null else View.OnTouchListener { _, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    pressed = pressEpoch()
                    pressed == -1
                }
                MotionEvent.ACTION_UP -> {
                    if (pressed == pressEpoch() && pressed != -1) false else {
                        pressed = null
                        true
                    }
                }
                MotionEvent.ACTION_CANCEL -> {
                    pressed = null
                    false
                }
                else -> pressed == -1
            }
        })
        view.setOnClickListener(if (!enabled) null else View.OnClickListener {
            val started = pressed
            pressed = null
            if (started == null || (started >= 0 && started == pressEpoch())) sendClick(id, repeatable)
        })
        if (!enabled) view.isClickable = false
        return enabled
    }

    private fun field(current: Field?, spec: JSONObject, text: String): Field {
        val id = spec.optString("id")
        val view = current ?: Field(context).apply { onEdit = { sendEdit(id, it) } }
        val before = (current?.tag as? Bound)?.spec
        view.bind(spec, before, text, id in inputs)
        val submit = spec.nativeString("submit")
        if (submit.isNotEmpty()) view.setOnEditorActionListener { _, action, event ->
            val enter = event?.keyCode == KeyEvent.KEYCODE_ENTER && event.action == KeyEvent.ACTION_DOWN && !event.isShiftPressed
            if (action == EditorInfo.IME_ACTION_DONE || enter) {
                view.publish()
                sendClick(submit, false)
                true
            } else false
        } else view.setOnEditorActionListener(null)
        return view
    }

    fun publishFocused(view: View?) {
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

    private class Field(context: Context) : EditText(context) {
        var onEdit: ((String) -> Unit)? = null
        private var updating = false
        private var lastEdit = ""
        private var sensitive = false
        private val edited = Runnable { publish() }

        init {
            id = View.generateViewId()
            minimumHeight = context.dp(48)
            setPadding(context.dp(8), context.dp(6), context.dp(8), context.dp(6))
            setTextColor(NativePalette.ink)
            setHintTextColor(NativePalette.muted)
            backgroundTintList = ColorStateList.valueOf(NativePalette.header)
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
                override fun afterTextChanged(s: Editable?) = queueEdit()
            })
        }

        fun bind(spec: JSONObject, before: JSONObject?, value: String, subscribed: Boolean) {
            updating = true
            try {
                val editable = subscribed && !spec.optBoolean("readonly")
                val multiline = spec.optBoolean("multiline")
                val inline = spec.optBoolean("inline")
                sensitive = spec.optBoolean("sensitive") || spec.optBoolean("password")
                val variation = when {
                    spec.optBoolean("password") -> InputType.TYPE_TEXT_VARIATION_PASSWORD
                    spec.optBoolean("latin") -> InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD or
                        InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                    else -> InputType.TYPE_TEXT_VARIATION_NORMAL
                }
                var type = InputType.TYPE_CLASS_TEXT or variation
                if (multiline) type = type or InputType.TYPE_TEXT_FLAG_MULTI_LINE
                if (inputType != type) inputType = type
                if (spec.optBoolean("latin") && !spec.optBoolean("password")) transformationMethod = null
                imeOptions = if (spec.nativeString("submit").isEmpty()) EditorInfo.IME_ACTION_NONE else EditorInfo.IME_ACTION_DONE
                if (sensitive) {
                    imeOptions = imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
                    importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
                    isSaveEnabled = false
                }
                isEnabled = spec.optBoolean("enabled", true)
                if (!editable && hasFocus()) {
                    val ime = context.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
                    ime.hideSoftInputFromWindow(windowToken, 0)
                }
                isFocusable = editable
                isFocusableInTouchMode = editable
                isCursorVisible = editable
                showSoftInputOnFocus = editable
                hint = spec.optString("hint")
                if (inline) minimumWidth = context.dp(76)
                val reset = before != null && before.optInt("revision") != spec.optInt("revision")
                val forceText = spec.optBoolean("forceText")
                if (forceText || reset || before == null || before.nativeString("text") != value) {
                    val activeText = text
                    if (activeText != null) {
                        if (forceText) BaseInputConnection.removeComposingSpans(activeText)
                        if ((forceText || reset || BaseInputConnection.getComposingSpanStart(activeText) < 0) &&
                            activeText.toString() != value) {
                            val index = selectionStart.coerceAtLeast(0)
                            setText(value)
                            lastEdit = ""
                            setSelection(if (before == null) length() else index.coerceAtMost(length()))
                        }
                        if (forceText && hasFocus()) {
                            val ime = context.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
                            ime.restartInput(this)
                        }
                    }
                }
                if (spec.has("selectionStart") && BaseInputConnection.getComposingSpanStart(text) < 0) {
                    val start = spec.optInt("selectionStart").coerceIn(0, length())
                    val end = spec.optInt("selectionEnd", start).coerceIn(0, length())
                    if (selectionStart != start || selectionEnd != end) setSelection(start, end)
                }
                val enteringEditor = before == null || before.optBoolean("readonly") || before.optString("focus") != "editor"
                if (enteringEditor && editable && spec.optString("focus") == "editor") {
                    post {
                        if (isAttachedToWindow && isFocusableInTouchMode && requestFocus()) {
                            val ime = context.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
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
            removeCallbacks(edited)
            updating = true
            try {
                text?.clear()
                lastEdit = ""
            } finally {
                updating = false
            }
        }

        private fun queueEdit() {
            if (updating || onEdit == null || !hasFocus()) return
            removeCallbacks(edited)
            post(edited)
        }

        fun publish() {
            val callback = onEdit ?: return
            if (updating || !hasFocus()) return
            val text = text ?: return
            val payload = JSONObject().put("text", text.toString())
                .put("start", selectionStart).put("end", selectionEnd)
                .put("composing_start", BaseInputConnection.getComposingSpanStart(text))
                .put("composing_end", BaseInputConnection.getComposingSpanEnd(text)).toString()
            if (payload != lastEdit) {
                lastEdit = payload
                callback(payload)
            }
        }

        override fun onSelectionChanged(selStart: Int, selEnd: Int) {
            super.onSelectionChanged(selStart, selEnd)
            queueEdit()
        }

        override fun onCreateInputConnection(outAttrs: EditorInfo): InputConnection? {
            val connection = super.onCreateInputConnection(outAttrs) ?: return null
            return object : InputConnectionWrapper(connection, false) {
                override fun finishComposingText(): Boolean = super.finishComposingText().also { queueEdit() }
                override fun setComposingText(text: CharSequence?, newCursorPosition: Int): Boolean =
                    super.setComposingText(text, newCursorPosition).also { queueEdit() }
                override fun setComposingRegion(start: Int, end: Int): Boolean =
                    super.setComposingRegion(start, end).also { queueEdit() }
                override fun commitText(text: CharSequence?, newCursorPosition: Int): Boolean =
                    super.commitText(text, newCursorPosition).also { queueEdit() }
            }
        }
    }

    private companion object {
        const val MATCH = ViewGroup.LayoutParams.MATCH_PARENT
        const val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT
    }
}

package org.example.kanamemory

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ColorFilter
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.InsetDrawable
import android.graphics.drawable.RippleDrawable
import android.os.Build
import android.text.SpannableString
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.RelativeSizeSpan
import android.text.style.StyleSpan
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.CheckBox
import android.widget.CheckedTextView
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONObject
import kotlin.math.roundToInt

/** Native layout for the Today, route and library sections. */
object KanaNativeStudyPage {
    fun build(context: Context, spec: JSONObject, render: (JSONObject) -> View): View? {
        return when (spec.optString("kind")) {
            "study_section" -> section(context, spec, render)
            "study_entry" -> entry(context, spec, render)
            "study_metrics" -> metrics(context, spec, render)
            "study_outline" -> outline(context, spec, render)
            "study_choices" -> choices(context, spec, render)
            "study_navigation" -> navigation(context, spec, render)
            "study_library_item" -> libraryItem(context, spec, render)
            "study_compact" -> compact(context, children(spec), render)
            "study_group" -> group(context, spec, render)
            "study_tabs" -> tabs(context, spec, render)
            else -> null
        }
    }

    private fun section(context: Context, spec: JSONObject, render: (JSONObject) -> View): View {
        val hero = spec.optString("tone") == "hero"
        val box = column(context)
        val inset = dp(context, 12)
        box.setPadding(inset, inset, inset, inset)
        box.background = if (hero) Ridge(dp(context, 16).toFloat()) else surface(context)
        val hdr = children(spec, "header")
        if (!hero && hdr.size == 3 && hdr[1].optString("kind") == "text" && !wide(context)) {
            add(box, compact(context, listOf(hdr.first(), hdr.last()), render), 0)
            add(box, render(hdr[1]), 0)
        } else if (hdr.isNotEmpty()) {
            add(box, compact(context, hdr, render, hero), 0)
        }
        val title = spec.optString("title")
        val subtitle = spec.optString("subtitle")
        if (title.isNotBlank()) add(box, heading(context, title, if (hero) 23f else 17f), if (hdr.isEmpty()) 0 else 8)
        if (subtitle.isNotBlank()) add(box, caption(context, subtitle), 4)
        for (child in children(spec)) add(box, render(child), 6)
        if (hero) tintHero(box)
        return box
    }

    private fun tintHero(view: View) {
        when (view) {
            is TextView -> view.setTextColor(Color.WHITE)
            is ViewGroup -> for (index in 0 until view.childCount) tintHero(view.getChildAt(index))
        }
    }

    private fun compact(
        context: Context, values: List<JSONObject>, render: (JSONObject) -> View, hero: Boolean = false,
    ): View {
        val bar = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
        for ((index, spec) in values.withIndex()) {
            val view = render(spec)
            val leading = index == 0 && values.size > 1
            if (view is Button) {
                view.textSize = 13f
                view.minWidth = dp(context, 48)
                view.minimumWidth = dp(context, 48)
                view.setPaddingRelative(dp(context, 8), 0, dp(context, 8), 0)
                view.setTextColor(Color.rgb(16, 90, 78))
                if (hero && leading) view.background = tapBackground(context, 0x245DCEB9, 12)
            }
            // Let each text label wrap before sacrificing a trailing tap target.
            val flexible = !hero && (leading || view is TextView && view !is Button)
            bar.addView(view, LinearLayout.LayoutParams(if (flexible) 0 else -2, -2, if (flexible) 1f else 0f))
            if (hero && leading) bar.addView(View(context), LinearLayout.LayoutParams(0, 1, 1f))
        }
        return bar
    }

    private fun group(context: Context, spec: JSONObject, render: (JSONObject) -> View): View {
        val outer = column(context)
        val title = spec.optString("title")
        if (title.isNotBlank()) {
            val header = children(spec, "header")
            val bar = compact(context, listOf(JSONObject().put("text", title)) + header, { child ->
                if (child.has("kind")) render(child) else heading(context, child.optString("text"), 17f)
            })
            add(outer, bar, 0)
        }
        val panel = column(context).apply {
            background = surface(context)
            clipToOutline = true
        }
        for ((index, child) in children(spec).withIndex()) {
            if (index > 0) {
                panel.addView(View(context).apply { setBackgroundColor(0xFFE2EAE5.toInt()) },
                    LinearLayout.LayoutParams(-1, dp(context, 1)).apply {
                        marginStart = dp(context, 12)
                        marginEnd = dp(context, 12)
                    })
            }
            add(panel, render(child), 0)
        }
        add(outer, panel, if (title.isBlank()) 0 else 4)
        return outer
    }

    internal fun styleSearch(row: LinearLayout) {
        val context = row.context
        (row.getChildAt(0) as? TextView)?.let { field ->
            field.background = null
            field.textSize = 13f
            field.minHeight = dp(context, 48)
            field.setPaddingRelative(dp(context, 12), 0, dp(context, 4), 0)
        }
        (row.getChildAt(1) as? Button)?.let { submit ->
            submit.textSize = 13f
            submit.minWidth = dp(context, 48)
            submit.minimumWidth = dp(context, 48)
            submit.setPaddingRelative(dp(context, 8), 0, dp(context, 8), 0)
            submit.setTextColor(NativePalette.header)
        }
        if (row.background == null) row.background = surface(context)
    }

    private fun tabs(context: Context, spec: JSONObject, render: (JSONObject) -> View): View =
        LinearLayout(context).apply {
            background = surface(context, 0xFFE2EBE6.toInt())
            setPadding(dp(context, 3), 0, dp(context, 3), 0)
            for (child in children(spec)) {
                val tab = render(child)
                if (tab is Button) {
                    val selected = child.optBoolean("selected")
                    tab.background = tapBackground(context, if (selected) Color.WHITE else Color.TRANSPARENT, 10)
                    tab.textSize = 13f
                    tab.setPaddingRelative(dp(context, 2), 0, dp(context, 2), 0)
                    if (selected) tab.typeface = Typeface.DEFAULT_BOLD
                }
                addView(tab, LinearLayout.LayoutParams(0, -1, 1f))
            }
        }

    private fun surface(context: Context, fill: Int = Color.WHITE) = GradientDrawable().apply {
        cornerRadius = dp(context, 16).toFloat()
        setColor(fill)
        setStroke(dp(context, 1), 0xFFE2EAE5.toInt())
    }

    private fun tapBackground(context: Context, fill: Int, radius: Int): Drawable {
        fun shape(color: Int) = GradientDrawable().apply {
            cornerRadius = dp(context, radius).toFloat()
            setColor(color)
        }
        return RippleDrawable(ColorStateList.valueOf(0x24104F46), shape(fill), shape(Color.WHITE))
    }

    private fun outline(context: Context, spec: JSONObject, render: (JSONObject) -> View): View {
        val (checks, items) = children(spec).partition { it.optString("kind") == "checkbox" }
        val content = column(context)
        content.setPaddingRelative(dp(context, 6 * spec.optInt("depth").coerceIn(0, 3)), 0, 0, 0)
        for (child in items) {
            val view = render(child)
            if (view is Button) view.gravity = Gravity.START or Gravity.CENTER_VERTICAL
            add(content, view, 4)
        }
        if (checks.isEmpty()) return content

        val size = dp(context, 48)
        val line = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        for (child in checks) {
            val check = render(child) as CheckBox
            check.contentDescription = child.optString("text")
            check.text = ""
            // CompoundButton places its drawable at the leading edge regardless of text gravity.
            check.buttonDrawable?.let { mark ->
                val inset = ((size - mark.intrinsicWidth) / 2).coerceAtLeast(0)
                check.buttonDrawable = InsetDrawable(mark, inset, 0, inset, 0)
            }
            line.addView(check, LinearLayout.LayoutParams(size, size))
        }
        line.addView(content, LinearLayout.LayoutParams(0, -2, 1f))
        val labels = spec.optJSONArray("columns") ?: return line
        val header = LinearLayout(context)
        for (i in checks.indices) {
            val label = caption(context, labels.optString(i)).apply { gravity = Gravity.CENTER }
            header.addView(label, LinearLayout.LayoutParams(size, -2))
        }
        return column(context).apply {
            add(this, header, 0)
            add(this, line, 0)
        }
    }

    private fun choices(context: Context, spec: JSONObject, render: (JSONObject) -> View): View {
        val values = children(spec)
        return Button(context).apply {
            text = spec.optString("title") + " ▾"
            isAllCaps = false
            minHeight = dp(context, 48)
            isEnabled = values.any { it.optBoolean("enabled", true) }
            if (isEnabled) setTextColor(NativePalette.header)
            setOnClickListener {
                val selected = values.indexOfFirst { it.optBoolean("selected") }
                val adapter = object : ArrayAdapter<String>(
                    context, android.R.layout.select_dialog_singlechoice, values.map { it.optString("text") },
                ) {
                    override fun getView(position: Int, convertView: View?, parent: ViewGroup): View {
                        return super.getView(position, convertView, parent).apply {
                            if (this is CheckedTextView) {
                                checkMarkTintList = ColorStateList.valueOf(NativePalette.header)
                            }
                        }
                    }
                }
                AlertDialog.Builder(context)
                    .setSingleChoiceItems(adapter, selected) { dialog, index ->
                        val action = values[index]
                        dialog.dismiss()
                        if (action.optBoolean("enabled", true)) render(action).performClick()
                    }
                    .setNegativeButton("取消", null)
                    .show()
                    .getButton(AlertDialog.BUTTON_NEGATIVE).setTextColor(NativePalette.header)
            }
        }
    }

    private fun navigation(context: Context, spec: JSONObject, render: (JSONObject) -> View): View {
        val action = spec.getJSONObject("action")
        val view = render(action)
        if (view !is Button) return view
        val title = action.optString("text")
        val subtitle = spec.optString("subtitle")
        val tile = spec.optBoolean("tile")
        val content = if (subtitle.isEmpty()) title else "$title\n$subtitle"
        view.text = SpannableString(content).apply {
            setSpan(StyleSpan(Typeface.BOLD), 0, title.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            if (subtitle.isNotEmpty()) {
                setSpan(RelativeSizeSpan(0.82f), title.length + 1, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                setSpan(ForegroundColorSpan(Color.rgb(72, 92, 81)), title.length + 1, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
        }
        view.gravity = Gravity.START or Gravity.CENTER_VERTICAL
        view.textSize = 14f
        view.setLineSpacing(dp(context, 2).toFloat(), 1f)
        view.setPaddingRelative(dp(context, 12), dp(context, 6), dp(context, 12), dp(context, 6))
        view.compoundDrawablePadding = dp(context, 8)
        val size = dp(context, 28)
        val icon = Glyph(spec.optString("icon"), Color.rgb(230, 240, 234)).apply { setBounds(0, 0, size, size) }
        val arrow = Glyph("›", Color.TRANSPARENT).apply { setBounds(0, 0, dp(context, 20), size) }
        if (tile) {
            view.setCompoundDrawablesRelative(null, icon, null, null)
            view.minimumHeight = dp(context, 72)
            view.background = RippleDrawable(ColorStateList.valueOf(0x24104F46), surface(context), surface(context))
        } else {
            view.setCompoundDrawablesRelative(icon, null, arrow, null)
            view.background = tapBackground(context, Color.TRANSPARENT, 0)
        }
        if (Build.VERSION.SDK_INT >= 28) view.isScreenReaderFocusable = true
        return view
    }

    private fun libraryItem(context: Context, spec: JSONObject, render: (JSONObject) -> View): View {
        val values = children(spec)
        val button = render(values.first())
        if (button !is Button) return button
        val reading = spec.optString("reading")
        val title = values.first().optString("text")
        val meaning = spec.optString("meaning")
        val status = spec.optString("status")
        val lines = listOf("reading" to reading, "title" to title, "meaning" to meaning, "status" to status)
            .filter { it.second.isNotBlank() }
        button.text = SpannableString(lines.joinToString("\n") { it.second }).apply {
            var offset = 0
            for ((role, line) in lines) {
                val end = offset + line.length
                when (role) {
                    "title" -> {
                        setSpan(StyleSpan(Typeface.BOLD), offset, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                        setSpan(RelativeSizeSpan(1.19f), offset, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                    }
                    "reading", "status" -> {
                        setSpan(RelativeSizeSpan(0.82f), offset, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                        setSpan(ForegroundColorSpan(Color.rgb(72, 92, 81)), offset, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                    }
                }
                offset = end + 1
            }
        }
        button.gravity = Gravity.START or Gravity.CENTER_VERTICAL
        button.setPaddingRelative(dp(context, 12), dp(context, 7), dp(context, 12), dp(context, 7))
        button.background = tapBackground(context, Color.TRANSPARENT, 0)
        return LinearLayout(context).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(button, LinearLayout.LayoutParams(0, -2, 1f))
            if (values.size > 1) {
                val audio = render(values[1])
                if (audio is Button) audio.textSize = 13f
                addView(audio, LinearLayout.LayoutParams(-2, -2))
            }
        }
    }

    private fun entry(context: Context, spec: JSONObject, render: (JSONObject) -> View): View {
        val values = children(spec)
        val main = values.firstOrNull() ?: return column(context)
        val row = LinearLayout(context).apply {
            gravity = Gravity.CENTER_VERTICAL
            orientation = if (wide(context)) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
        }
        val mainView = render(main)
        if (row.orientation == LinearLayout.VERTICAL) {
            add(row, mainView, 0)
            for (action in values.drop(1)) add(row, render(action), 4)
        } else {
            row.addView(mainView, LinearLayout.LayoutParams(0, -2, 1f))
            for (action in values.drop(1)) {
                row.addView(render(action), LinearLayout.LayoutParams(-2, -2).apply {
                    marginStart = dp(context, 6)
                })
            }
        }
        return row
    }

    private fun metrics(context: Context, spec: JSONObject, render: (JSONObject) -> View): View {
        val row = LinearLayout(context).apply {
            orientation = if (wide(context)) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
        }
        for (child in children(spec)) {
            if (row.orientation == LinearLayout.VERTICAL) {
                add(row, render(child), 4)
            } else {
                row.addView(render(child), LinearLayout.LayoutParams(0, -2, 1f).apply {
                    marginEnd = dp(context, 8)
                })
            }
        }
        return row
    }

    private fun caption(context: Context, value: String) = TextView(context).apply {
        text = value
        textSize = 13f
        setTextColor(Color.rgb(72, 92, 81))
    }

    private fun heading(context: Context, value: String, size: Float) = TextView(context).apply {
        text = value
        textSize = size
        setTextColor(Color.rgb(33, 59, 48))
        typeface = Typeface.DEFAULT_BOLD
        if (Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true
    }

    private fun children(spec: JSONObject, key: String = "children"): List<JSONObject> {
        val values = spec.optJSONArray(key) ?: return emptyList()
        return (0 until values.length()).mapNotNull(values::optJSONObject)
    }

    private fun column(context: Context) = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
    }

    private fun add(parent: LinearLayout, child: View, top: Int) {
        parent.addView(child, LinearLayout.LayoutParams(-1, -2).apply {
            topMargin = dp(parent.context, top)
        })
    }

    private fun wide(context: Context): Boolean {
        val config = context.resources.configuration
        return config.screenWidthDp >= 360 && config.fontScale <= 1.2f
    }

    private fun dp(context: Context, value: Int) =
        (context.resources.displayMetrics.density * value).roundToInt()

    private class Ridge(private val radius: Float) : Drawable() {
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        private val clip = Path()
        private val profile = Path()

        override fun draw(canvas: Canvas) {
            val box = RectF(bounds)
            clip.reset()
            clip.addRoundRect(box, radius, radius, Path.Direction.CW)
            canvas.save()
            canvas.clipPath(clip)
            canvas.drawColor(Color.rgb(16, 90, 78))
            val size = minOf(box.height(), box.width() * 0.33f)
            val x = box.right - size
            val y = box.bottom - size
            paint.color = Color.rgb(255, 204, 126)
            canvas.drawCircle(x + size * 0.70f, y + size * 0.62f, size * 0.17f, paint)
            paint.color = Color.rgb(212, 234, 225)
            paint.strokeWidth = size * 0.014f
            canvas.drawLine(x + size * 0.08f, y + size * 0.59f, x + size * 0.25f, y + size * 0.59f, paint)
            canvas.drawLine(x + size * 0.86f, y + size * 0.48f, x + size * 0.98f, y + size * 0.48f, paint)
            profile.reset()
            profile.moveTo(x, box.bottom)
            profile.lineTo(x + size * 0.54f, y + size * 0.55f)
            profile.lineTo(x + size * 0.90f, y + size * 0.81f)
            profile.lineTo(box.right, box.bottom)
            profile.close()
            paint.color = Color.rgb(92, 161, 143)
            canvas.drawPath(profile, paint)
            profile.reset()
            profile.moveTo(x + size * 0.38f, y + size * 0.68f)
            profile.lineTo(x + size * 0.54f, y + size * 0.55f)
            profile.lineTo(x + size * 0.68f, y + size * 0.65f)
            profile.lineTo(x + size * 0.57f, y + size * 0.63f)
            profile.lineTo(x + size * 0.52f, y + size * 0.67f)
            profile.lineTo(x + size * 0.47f, y + size * 0.64f)
            profile.close()
            paint.color = Color.rgb(212, 234, 225)
            canvas.drawPath(profile, paint)
            profile.reset()
            profile.moveTo(x, box.bottom)
            profile.cubicTo(x + size * 0.34f, y + size * 0.93f, x + size * 0.65f, y + size * 0.94f,
                box.right, y + size * 0.73f)
            profile.lineTo(box.right, box.bottom)
            profile.close()
            paint.color = Color.rgb(37, 121, 105)
            canvas.drawPath(profile, paint)
            canvas.restore()
        }

        override fun setAlpha(alpha: Int) {}
        override fun setColorFilter(filter: ColorFilter?) {}
        @Deprecated("Required by Drawable")
        override fun getOpacity(): Int = PixelFormat.TRANSLUCENT
    }

    private class Glyph(private val glyph: String, private val fill: Int) : Drawable() {
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            typeface = Typeface.DEFAULT_BOLD
            textAlign = Paint.Align.CENTER
        }

        override fun draw(canvas: Canvas) {
            val x = bounds.exactCenterX()
            val y = bounds.exactCenterY()
            paint.color = fill
            canvas.drawCircle(x, y, bounds.width() / 2f, paint)
            paint.color = Color.rgb(16, 90, 78)
            paint.textSize = bounds.height() * 0.53f
            canvas.drawText(glyph, x, y - (paint.ascent() + paint.descent()) / 2f, paint)
        }

        override fun setAlpha(alpha: Int) {}
        override fun setColorFilter(filter: ColorFilter?) {}
        @Deprecated("Required by Drawable")
        override fun getOpacity(): Int = PixelFormat.TRANSLUCENT
    }
}

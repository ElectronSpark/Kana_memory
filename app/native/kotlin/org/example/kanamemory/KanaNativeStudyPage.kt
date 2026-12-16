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
import android.os.Build
import android.text.SpannableString
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.RelativeSizeSpan
import android.text.style.StyleSpan
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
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
            else -> null
        }
    }

    private fun section(context: Context, spec: JSONObject, render: (JSONObject) -> View): View {
        val hero = spec.optString("tone") == "hero"
        val box = column(context)
        val inset = dp(context, 12)
        box.setPadding(inset, inset, inset, inset)
        box.background = if (hero) Ridge(dp(context, 16).toFloat()) else GradientDrawable().apply {
            cornerRadius = dp(context, 16).toFloat()
            setColor(Color.WHITE)
            setStroke(dp(context, 1), Color.rgb(226, 230, 226))
        }
        val hdr = children(spec, "header")
        if (hdr.isNotEmpty()) {
            val header = LinearLayout(context).apply {
                orientation = if (wide(context)) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
            }
            for (child in hdr) {
                val view = render(child)
                if (header.orientation == LinearLayout.HORIZONTAL) {
                    header.addView(view, LinearLayout.LayoutParams(0, -2, 1f))
                } else {
                    add(header, view, 0)
                }
            }
            add(box, header, 0)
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
            is Button -> {
                view.setTextColor(Color.WHITE)
                view.backgroundTintList = ColorStateList.valueOf(Color.rgb(37, 116, 103))
            }
            is TextView -> view.setTextColor(Color.WHITE)
            is ViewGroup -> for (index in 0 until view.childCount) tintHero(view.getChildAt(index))
        }
    }

    private fun outline(context: Context, spec: JSONObject, render: (JSONObject) -> View): View {
        val box = column(context)
        box.setPaddingRelative(dp(context, 6 * spec.optInt("depth").coerceIn(0, 3)), 0, 0, 0)
        for (child in children(spec)) add(box, render(child), 4)
        return box
    }

    private fun choices(context: Context, spec: JSONObject, render: (JSONObject) -> View): View {
        val values = children(spec)
        return Button(context).apply {
            text = spec.optString("title") + " ▾"
            isAllCaps = false
            minHeight = dp(context, 48)
            isEnabled = values.any { it.optBoolean("enabled", true) }
            setOnClickListener {
                val selected = values.indexOfFirst { it.optBoolean("selected") }
                AlertDialog.Builder(context)
                    .setSingleChoiceItems(values.map { it.optString("text") }.toTypedArray(), selected) { dialog, index ->
                        val action = values[index]
                        dialog.dismiss()
                        if (action.optBoolean("enabled", true)) render(action).performClick()
                    }
                    .setNegativeButton("取消", null)
                    .show()
            }
        }
    }

    private fun navigation(context: Context, spec: JSONObject, render: (JSONObject) -> View): View {
        val action = spec.getJSONObject("action")
        val view = render(action)
        if (view !is Button) return view
        val title = action.optString("text")
        val subtitle = spec.optString("subtitle")
        val content = if (subtitle.isEmpty()) title else "$title\n$subtitle"
        view.text = SpannableString(content).apply {
            setSpan(StyleSpan(Typeface.BOLD), 0, title.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            if (subtitle.isNotEmpty()) {
                setSpan(RelativeSizeSpan(0.82f), title.length + 1, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                setSpan(ForegroundColorSpan(Color.rgb(72, 92, 81)), title.length + 1, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
        }
        view.gravity = Gravity.START or Gravity.CENTER_VERTICAL
        view.setLineSpacing(dp(context, 3).toFloat(), 1f)
        view.setPaddingRelative(dp(context, 10), dp(context, 8), dp(context, 10), dp(context, 8))
        view.compoundDrawablePadding = dp(context, 10)
        val size = dp(context, 32)
        val icon = Glyph(spec.optString("icon"), Color.rgb(230, 240, 234)).apply { setBounds(0, 0, size, size) }
        val arrow = Glyph("›", Color.TRANSPARENT).apply { setBounds(0, 0, dp(context, 20), size) }
        view.setCompoundDrawablesRelative(icon, null, arrow, null)
        view.background = GradientDrawable().apply {
            cornerRadius = dp(context, 10).toFloat()
            setColor(Color.rgb(246, 248, 244))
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
        button.background = GradientDrawable().apply {
            cornerRadius = dp(context, 12).toFloat()
            setColor(Color.WHITE)
            setStroke(dp(context, 1), Color.rgb(226, 230, 226))
        }
        return LinearLayout(context).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(button, LinearLayout.LayoutParams(0, -2, 1f))
            if (values.size > 1) {
                addView(render(values[1]), LinearLayout.LayoutParams(-2, -2).apply {
                    marginStart = dp(context, 6)
                })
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
            val w = box.width()
            val h = box.height()
            profile.reset()
            profile.moveTo(box.left + w * 0.28f, box.bottom)
            profile.lineTo(box.left + w * 0.65f, box.top + h * 0.52f)
            profile.lineTo(box.left + w * 0.76f, box.top + h * 0.71f)
            profile.lineTo(box.left + w * 0.9f, box.top + h * 0.43f)
            profile.lineTo(box.right, box.top + h * 0.59f)
            profile.lineTo(box.right, box.bottom)
            profile.close()
            paint.color = Color.rgb(25, 103, 90)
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

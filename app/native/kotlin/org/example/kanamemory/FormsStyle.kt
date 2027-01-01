package org.example.kanamemory

import android.graphics.Color
import android.graphics.Rect
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.*
import android.view.Gravity
import android.view.View
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.core.view.OneShotPreDrawListener
import org.json.JSONObject

internal object FormsStyle {
    private val green = Color.rgb(5,105,91)
    private val mint = Color.rgb(213,242,232)
    private val warm = Color.rgb(255,239,216)
    private val brown = Color.rgb(149,79,7)
    private val red = Color.rgb(180,38,51)
    private val border = Color.rgb(216,228,223)
    private val art = setOf("hero", "bar", "progress", "wave", "nav", "lesson", "ring", "switch")

    private fun revealMenu(row: View) {
        if (!row.isShown || row.height <= 0) return
        val scroll = generateSequence(row.parent) { it.parent }.filterIsInstance<ScrollView>().firstOrNull() ?: return
        val viewport = Rect()
        if (!scroll.getLocalVisibleRect(viewport) || viewport.isEmpty) return
        val bounds = Rect()
        row.getDrawingRect(bounds)
        scroll.offsetDescendantRectToMyCoords(row, bounds)
        // Both rectangles are in scroll content coordinates. For an oversized
        // menu expose as much as fits, leaving the body free to scroll either way.
        val start = bounds.top - viewport.top
        val end = bounds.bottom - viewport.bottom
        val delta = 0.coerceIn(minOf(start, end), maxOf(start, end))
        if (delta != 0) scroll.scrollBy(0, delta)
    }

    fun apply(view: View, f: JSONObject, spec: JSONObject) {
        val role = f.optString("role")
        if (role == "drillMore") {
            // Only a newly inserted row needs revealing. Refresh and feedback
            // restoration reuse the attached row and preserve the user's scroll.
            if (view.parent == null) OneShotPreDrawListener.add(view) { revealMenu(view) }
            return
        }
        val context = view.context
        fun dp(n: Int) = context.dp(n)
        if (view is NativeAnswerLayout.Flow) {
            view.centered = f.optBoolean("center")
            if (role == "input") {
                for (index in 0 until view.childCount) {
                    val field = view.getChildAt(index) as? android.widget.EditText ?: continue
                    field.gravity = Gravity.CENTER
                    field.minimumWidth = dp(if (view.childCount == 1) 220 else 112)
                    field.textSize = 29f
                    field.minimumHeight = dp(56)
                    field.backgroundTintList = null
                    field.background = GradientDrawable().apply {
                        setColor(Color.rgb(230,244,238))
                        cornerRadius = dp(9).toFloat()
                        setStroke(dp(1), green)
                    }
                    field.setPadding(dp(8), dp(4), dp(8), dp(4))
                }
            }
        }
        val selected = spec.optBoolean("selected")
        val bg = when (role) {
            "menu", "paper", "current" -> Color.WHITE
            "mint", "ear", "chip" -> Color.rgb(228,242,236)
            "expand" -> warm
            "option", "tile" -> if (selected) mint else Color.WHITE
            "source" -> warm
            "target" -> mint
            "neutral" -> Color.rgb(243,247,244)
            else -> null
        }
        if (role in art) {
            view.background = FormsArt(role, f, context.resources.displayMetrics.density,
                                       context.resources.configuration.fontScale)
        } else if (bg != null) {
            view.background = GradientDrawable().apply {
                setColor(bg)
                cornerRadius = dp(if (role in setOf("menu","paper")) 18 else 12).toFloat()
                if (role in setOf("option","tile","paper","menu","current","expand")) {
                    setStroke(dp(if (selected) 2 else 1), when {
                        selected || role == "current" -> green
                        role == "expand" -> Color.rgb(243,183,89)
                        else -> border
                    })
                }
            }
        }
        val pad = when (role) {
            "paper", "mint" -> 12
            "hero" -> 17
            "menu", "current" -> 6
            else -> 0
        }
        if (pad > 0) view.setPadding(dp(pad), dp(pad), dp(pad), dp(pad))
        if (role == "hero") view.minimumHeight = dp(166)
        if (role == "main") return
        val label = when {
            view is TextView -> view
            spec.optString("kind") == "text" -> (view as LinearLayout).getChildAt(1) as TextView
            else -> return
        }
        label.setTextColor(when (role) {
            "badge","white" -> Color.WHITE
            "bar","progress","wave" -> Color.TRANSPARENT
            "muted" -> Color.rgb(71, 98, 94)
            "source","amber","expand" -> brown
            "bad" -> red
            "ink","nav","lesson","neutral" -> NativePalette.ink
            else -> green
        })
        if (role == "bar" || role == "progress") {
            label.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            label.textSize = 1f
            label.minimumHeight = dp(12)
        }
        if (role == "ring") {
            label.minimumHeight = dp(106)
            label.gravity = Gravity.CENTER
        }
        if (role == "chip") {
            val tint = view.background
            val free = context.resources.displayMetrics.widthPixels - dp(36)
            val inset = ((free - label.paint.measureText(label.text.toString())) / 2 - dp(11)).toInt()
                .coerceIn(0, dp(147))
            view.background = android.graphics.drawable.InsetDrawable(tint, inset, 0, inset, 0)
            view.setPadding(0,0,0,0)
            label.setPadding(dp(4),dp(4),dp(4),dp(4))
        }
        if (role == "nav" || role == "lesson") {
            label.gravity = Gravity.CENTER_VERTICAL or Gravity.START
            label.setPadding(dp(if (role == "nav") 53 else 43), dp(5),dp(if (role == "nav") 29 else 96),dp(5))
            label.minimumHeight = dp(if (role == "nav") 56 else 90)
            label.textSize = 17f
        }
        if (role == "wave") label.minimumHeight = dp(78)
        if (role == "expand") {
            label.minimumHeight = dp(54)
            label.textSize = 16f
        }
        if (role == "switch") label.setPadding(0,0,dp(37),0)
        if (role in setOf("tile","option","source","target","neutral","link","switch")) {
            if (view is TextView) {
                label.setPadding(dp(2),dp(4),dp(if (role == "switch") 37 else 2),dp(4))
                label.minimumHeight = dp(if (role == "tile") 78 else 48)
                label.minWidth = 0
            }
        }
        if (role in setOf("nav","link","expand","chip") || selected) {
            label.setTypeface(null, Typeface.BOLD)
        }
        val result = SpannableStringBuilder(label.text)
        fun span(style: Any, start: Int, end: Int) {
            if (start >= 0 && end > start && end <= result.length) {
                result.setSpan(style,start,end,Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
        }
        if (role in setOf("target","source","neutral") && label is android.widget.Button) {
            val a = result.indexOf("\n")
            val end = result.indexOf("\n", a+1).let { if (it < 0) result.length else it }
            span(RelativeSizeSpan(.84f),0,a)
            span(RelativeSizeSpan(1.4f),a+1,end)
            span(StyleSpan(Typeface.BOLD),a+1,end)
        }
        if (role == "tile") {
            val icon = f.optString("symbol")
            result.insert(0,icon + "\n")
            span(RelativeSizeSpan(1.5f),0,icon.length)
            span(StyleSpan(Typeface.BOLD),0,icon.length)
        }
        if (role == "lesson") {
            span(StyleSpan(Typeface.BOLD),0,result.length)
            val start = result.length
            val example = f.optString("example")
            if (example.isNotEmpty()) result.append("\n").append(example)
            span(RelativeSizeSpan(.93f),start,result.length)
            span(ForegroundColorSpan(NativePalette.muted),start,result.length)
        }
        val readings = f.optJSONArray("readings")
        for (i in 0 until (readings?.length() ?: 0)) {
            val range = readings!!.getJSONArray(i)
            val start = range.getInt(0)
            span(KanaRubySpan(range.getString(2), range.getString(3), start),start,range.getInt(1))
        }
        val marks = f.optJSONArray("marks")
        for (i in 0 until (marks?.length() ?: 0)) {
            val item = marks!!.getJSONArray(i)
            val a = item.getInt(0)
            val b = item.getInt(1)
            val kind = item.getString(2)
            val wrong = kind == "bad"
            span(BackgroundColorSpan(if (wrong) Color.rgb(253,227,227) else if (kind == "source") warm else mint),a,b)
            span(ForegroundColorSpan(if (wrong) red else if (kind == "source") brown else green),a,b)
            span(StyleSpan(Typeface.BOLD),a,b)
            if (wrong) span(StrikethroughSpan(),a,b)
        }
        if (role == "expand") {
            val at = result.lastIndexOf("展开")
            if (at > 0) {
                span(BackgroundColorSpan(brown), at, result.length)
                span(ForegroundColorSpan(Color.WHITE), at, result.length)
            }
        }
        if (role == "tile" || role == "lesson" || role == "expand" || marks != null || readings != null) label.text = result
    }
}

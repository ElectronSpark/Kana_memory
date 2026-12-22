package org.example.kanamemory

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Typeface
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.HorizontalScrollView
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.max
import kotlin.math.roundToInt

/** Measured answer layouts. Changing line breaks never reparents an inline editor. */
internal object NativeAnswerLayout {
    class Flow(context: Context) : ViewGroup(context) {
        var centered = false
        class Params(val breakBefore: Boolean = false) :
            LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)

        private data class Cell(val view: View, val gap: Int, val baseline: Int)
        private data class Line(val cells: List<Cell>, val baseline: Int, val height: Int)

        private var lines: List<Line> = emptyList()
        private val touchGap = dp(4)
        private val rowGap = dp(6)

        private fun dp(value: Int) = (value * resources.displayMetrics.density).roundToInt()

        override fun generateDefaultLayoutParams() = Params()

        // Ruby occupies space above the text, never below the baseline.
        // Buttons and inline editors have their own padding and descenders.
        private fun textBaseline(view: View): Int {
            val baseline = when (view) {
                is TextView -> view.baseline
                is TextCell -> view.surfaceBaseline()
                else -> -1
            }
            return if (baseline in 0..view.measuredHeight) baseline else view.measuredHeight
        }

        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            val available = max(0, MeasureSpec.getSize(widthMeasureSpec) - paddingLeft - paddingRight)
            val widthLimit = MeasureSpec.makeMeasureSpec(available, MeasureSpec.AT_MOST)
            val heightLimit = MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED)
            val rows = mutableListOf<Line>()
            val current = mutableListOf<Cell>()
            var rowWidth = 0

            fun finishLine() {
                if (current.isEmpty()) return
                val above = current.maxOf { it.baseline }
                val below = current.maxOf { it.view.measuredHeight - it.baseline }
                rows.add(Line(current.toList(), above, above + below))
                current.clear()
                rowWidth = 0
            }

            for (index in 0 until childCount) {
                val child = getChildAt(index)
                if (child.visibility == GONE) continue
                child.measure(widthLimit, heightLimit)
                val params = child.layoutParams as? Params
                // Reserve space for an adjacent standalone closing mark even when the
                // preceding token's natural width fills the line at a large font size.
                val next = getChildAt(index + 1)
                if (next != null && next.visibility != GONE &&
                    (next.layoutParams as? Params)?.breakBefore != true &&
                    isClosingPunctuation(closingText(next))) {
                    next.measure(widthLimit, heightLimit)
                    val widthWithClosing = available - gap(child, next) - next.measuredWidth
                    if (widthWithClosing > 0 && child.measuredWidth > widthWithClosing) {
                        child.measure(MeasureSpec.makeMeasureSpec(widthWithClosing, MeasureSpec.AT_MOST), heightLimit)
                    }
                }
                if (params?.breakBefore == true) finishLine()
                if (current.isNotEmpty() && rowWidth + gap(current.last().view, child) + child.measuredWidth > available) {
                    val previous = current.last().view
                    if (current.size > 1 && beginsWithClosingPunctuation(child) &&
                        previous.measuredWidth + gap(previous, child) + child.measuredWidth <= available) {
                        val last = current.removeAt(current.lastIndex)
                        finishLine()
                        current.add(last.copy(gap = 0))
                        rowWidth = last.view.measuredWidth
                    } else {
                        finishLine()
                    }
                }
                val leading = current.lastOrNull()?.let { gap(it.view, child) } ?: 0
                current.add(Cell(child, leading, textBaseline(child)))
                rowWidth += leading + child.measuredWidth
            }
            finishLine()
            lines = rows
            val height = rows.sumOf { it.height } + max(0, rows.size - 1) * rowGap + paddingTop + paddingBottom
            setMeasuredDimension(resolveSize(available + paddingLeft + paddingRight, widthMeasureSpec),
                resolveSize(height, heightMeasureSpec))
        }

        private fun gap(previous: View, next: View) =
            if (previous is Button || previous is EditText || next is Button || next is EditText) touchGap else 0

        private fun closingText(view: View): CharSequence {
            if (view is Button || view is EditText) return ""
            val text = (view as? TextView) ?: (view as? ViewGroup)?.let {
                it.getChildAt(it.childCount - 1) as? TextView
            }
            return text?.text ?: ""
        }

        private fun isClosingPunctuation(text: CharSequence) =
            text.isNotEmpty() && text.all { it in "。、，．！？!?」』）】" }

        private fun beginsWithClosingPunctuation(view: View) =
            isClosingPunctuation(closingText(view).take(1))

        override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
            var y = paddingTop
            for (line in lines) {
                var x = paddingLeft
                if (centered) {
                    val used = line.cells.sumOf { it.view.measuredWidth + it.gap }
                    x += max(0, width - paddingLeft - paddingRight - used) / 2
                }
                for ((child, leading, baseline) in line.cells) {
                    x += leading
                    val childTop = y + line.baseline - baseline
                    child.layout(x, childTop, x + child.measuredWidth, childTop + child.measuredHeight)
                    x += child.measuredWidth
                }
                y += line.height + rowGap
            }
        }
    }

    class TextCell(context: Context) : android.widget.LinearLayout(context) {
        init { orientation = VERTICAL }

        fun surfaceBaseline(): Int {
            val reading = getChildAt(0)
            val surface = getChildAt(1) as TextView
            val offset = if (reading.visibility == GONE) 0 else reading.measuredHeight
            return paddingTop + offset + surface.baseline
        }
    }

    class Table(context: Context, heightDp: Int) : ScrollView(context) {
        private val cap = (heightDp * resources.displayMetrics.density).roundToInt()

        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            val height = if (MeasureSpec.getMode(heightMeasureSpec) == MeasureSpec.UNSPECIFIED) cap
                         else minOf(cap, MeasureSpec.getSize(heightMeasureSpec))
            super.onMeasure(widthMeasureSpec, MeasureSpec.makeMeasureSpec(height, MeasureSpec.AT_MOST))
        }
    }

    /** Draws only the public geometry emitted by the existing pitch and teaching presenters. */
    class Vector(context: Context) : HorizontalScrollView(context) {
        private val density = resources.displayMetrics.density
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        private var elements = JSONArray()
        private val drawing = object : View(context) {
            override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
                // HorizontalScrollView can pass UNSPECIFIED with size zero even
                // for a fixed-width child. Use the bound scene's pixel dimensions.
                setMeasuredDimension(
                    resolveSize(layoutParams.width, widthMeasureSpec),
                    resolveSize(layoutParams.height, heightMeasureSpec)
                )
            }

            override fun onDraw(canvas: Canvas) {
                super.onDraw(canvas)
                val save = canvas.save()
                canvas.scale(density, density)
                for (index in 0 until elements.length()) drawElement(canvas, elements.getJSONObject(index))
                canvas.restoreToCount(save)
            }
        }

        init {
            addView(drawing, ViewGroup.LayoutParams(1, 1))
        }

        fun bind(spec: JSONObject) {
            val width = (spec.optDouble("width", 320.0) * density).roundToInt().coerceAtLeast(1)
            val height = (spec.optDouble("height", 1.0) * density).roundToInt().coerceAtLeast(1)
            val size = drawing.layoutParams
            if (size.width != width || size.height != height) {
                size.width = width
                size.height = height
                drawing.layoutParams = size
            }
            val next = spec.optJSONArray("elements") ?: JSONArray()
            if (next.toString() != elements.toString()) {
                elements = next
                drawing.invalidate()
            }
        }

        private fun drawElement(canvas: Canvas, item: JSONObject) {
            fun number(name: String, fallback: Double = 0.0) = item.optDouble(name, fallback).toFloat()
            val x = number("x")
            val y = number("y")
            val kind = item.getString("kind")
            paint.pathEffect = if (item.optBoolean("dashed")) DashPathEffect(floatArrayOf(5f, 4f), 0f) else null
            when (kind) {
                "line" -> {
                    paint.style = Paint.Style.STROKE
                    paint.color = Color.parseColor(item.getString("color"))
                    paint.strokeWidth = number("weight", 1.0)
                    canvas.drawLine(number("x1"), number("y1"), number("x2"), number("y2"), paint)
                }
                "text" -> {
                    paint.style = Paint.Style.FILL
                    paint.color = Color.parseColor(item.getString("color"))
                    paint.textSize = number("size", 16.0)
                    paint.typeface = Typeface.create(item.optString("family", "sans-serif"),
                        if (item.optBoolean("bold")) Typeface.BOLD else Typeface.NORMAL)
                    val baseline = number("baseline_y", (y + paint.textSize).toDouble())
                    canvas.drawText(item.getString("text"), x, baseline, paint)
                }
                "rect", "ellipse", "polygon" -> {
                    val path = if (kind == "polygon") {
                        val points = item.optJSONArray("points") ?: return
                        if (points.length() < 3) return
                        Path().apply {
                            val first = points.getJSONArray(0)
                            moveTo(first.getDouble(0).toFloat(), first.getDouble(1).toFloat())
                            for (index in 1 until points.length()) {
                                val point = points.getJSONArray(index)
                                lineTo(point.getDouble(0).toFloat(), point.getDouble(1).toFloat())
                            }
                            close()
                        }
                    } else null
                    fun shape() {
                        when (kind) {
                            "rect" -> {
                                val radius = number("radius")
                                canvas.drawRoundRect(x, y, x + number("w"), y + number("h"), radius, radius, paint)
                            }
                            "ellipse" -> canvas.drawOval(x - number("rx"), y - number("ry"),
                                x + number("rx"), y + number("ry"), paint)
                            "polygon" -> canvas.drawPath(requireNotNull(path), paint)
                        }
                    }
                    paint.style = Paint.Style.FILL
                    paint.color = Color.parseColor(item.getString("fill"))
                    shape()
                    if (!item.isNull("stroke")) {
                        paint.style = Paint.Style.STROKE
                        paint.strokeWidth = 1.5f
                        paint.color = Color.parseColor(item.getString("stroke"))
                        shape()
                    }
                }
            }
        }
    }

    /** Owns Android pointer history and immediate drawing. The existing engine keeps the draft. */
    class Ink(context: Context) : View(context) {
        var pressEpoch: () -> Int = { -1 }
        var onStroke: ((String) -> Unit)? = null

        private data class Sample(val x: Float, val y: Float, val time: Long)

        private val paint = Paint(Paint.ANTI_ALIAS_FLAG).also {
            it.color = Color.rgb(11, 101, 86)
            it.strokeWidth = 3f * resources.displayMetrics.density
            it.strokeCap = Paint.Cap.ROUND
            it.strokeJoin = Paint.Join.ROUND
        }
        private var sheetWidth = 360f
        private var sheetHeight = 210f
        private var strokesJson = ""
        private var strokes = emptyList<List<Sample>>()
        private var pending = mutableListOf<Sample>()
        private var started = -1
        private var pointer = -1
        private var outside = false
        private val scale: Float get() = minOf(width / sheetWidth, height / sheetHeight)
        private val offsetX: Float get() = (width - sheetWidth * scale) / 2
        private val offsetY: Float get() = (height - sheetHeight * scale) / 2

        fun bind(spec: JSONObject) {
            sheetWidth = spec.optInt("inkWidth", 360).coerceAtLeast(1).toFloat()
            sheetHeight = spec.optInt("inkHeight", 210).coerceAtLeast(1).toFloat()
            isEnabled = spec.optBoolean("enabled")
            val next = spec.getJSONArray("strokes")
            val serialized = next.toString()
            if (serialized != strokesJson) {
                strokesJson = serialized
                strokes = (0 until next.length()).map { index ->
                    val stroke = next.getJSONArray(index)
                    (0 until stroke.length()).map { sample ->
                        val point = stroke.getJSONArray(sample)
                        Sample(point.getDouble(0).toFloat(), point.getDouble(1).toFloat(), point.getLong(2))
                    }
                }
                invalidate()
            }
        }

        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            val preferredHeight = (210 * resources.displayMetrics.density).roundToInt()
            setMeasuredDimension(resolveSize(MeasureSpec.getSize(widthMeasureSpec), widthMeasureSpec),
                resolveSize(preferredHeight, heightMeasureSpec))
        }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            paint.color = Color.WHITE
            paint.style = Paint.Style.FILL
            canvas.drawRoundRect(0f, 0f, width.toFloat(), height.toFloat(), 12f, 12f, paint)
            paint.color = Color.rgb(11, 101, 86)
            for (stroke in strokes) {
                drawStroke(canvas, stroke) { offsetX + it.x * scale to offsetY + it.y * scale }
            }
            drawStroke(canvas, pending) { it.x to it.y }
        }

        private inline fun drawStroke(canvas: Canvas, samples: List<Sample>, map: (Sample) -> Pair<Float, Float>) {
            if (samples.isEmpty()) return
            val (x, y) = map(samples.first())
            if (samples.size == 1) {
                paint.style = Paint.Style.FILL
                canvas.drawCircle(x, y, paint.strokeWidth / 2, paint)
                return
            }
            val path = Path().apply { moveTo(x, y) }
            for (index in 1 until samples.size) {
                val (nextX, nextY) = map(samples[index])
                path.lineTo(nextX, nextY)
            }
            paint.style = Paint.Style.STROKE
            canvas.drawPath(path, paint)
        }

        override fun onTouchEvent(event: MotionEvent): Boolean {
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    started = pressEpoch()
                    if (!isEnabled || started < 0 || !inside(event.x, event.y)) return false
                    pointer = event.getPointerId(0)
                    outside = false
                    pending.clear()
                    parent?.requestDisallowInterceptTouchEvent(true)
                    add(event.x, event.y, event.eventTime)
                }
                MotionEvent.ACTION_MOVE, MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP -> {
                    val index = event.findPointerIndex(pointer)
                    if (index < 0) return false
                    for (history in 0 until event.historySize) {
                        add(event.getHistoricalX(index, history), event.getHistoricalY(index, history),
                            event.getHistoricalEventTime(history))
                    }
                    add(event.getX(index), event.getY(index), event.eventTime)
                    if (event.actionMasked == MotionEvent.ACTION_UP ||
                        (event.actionMasked == MotionEvent.ACTION_POINTER_UP && event.actionIndex == index)) finish()
                }
                MotionEvent.ACTION_CANCEL -> finish()
                else -> Unit
            }
            invalidate()
            return true
        }

        private fun inside(x: Float, y: Float) =
            x in offsetX..(width - offsetX) && y in offsetY..(height - offsetY)

        private fun add(x: Float, y: Float, time: Long) {
            if (!inside(x, y)) outside = true
            if (!outside && pending.size < 10000) pending.add(Sample(x, y, time))
        }

        private fun finish() {
            if (pointer == -1) return
            pointer = -1
            parent?.requestDisallowInterceptTouchEvent(false)
            if (started == pressEpoch() && pending.isNotEmpty()) {
                val points = JSONArray()
                for (sample in pending) points.put(JSONArray().put(sample.x).put(sample.y).put(sample.time))
                onStroke?.invoke(JSONObject().put("width", width).put("height", height).put("points", points).toString())
            }
            pending.clear()
        }
    }
}

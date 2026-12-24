package org.example.kanamemory

import android.graphics.*
import android.graphics.drawable.Drawable
import org.json.JSONObject
import kotlin.math.min

/** Decorative layers only. Text, actions and accessibility stay on native widgets. */
internal class FormsArt(val role: String, val model: JSONObject, val density: Float,
                        private val fontScale: Float = 1f) : Drawable() {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val green = Color.rgb(18, 126, 108)
    private val grey = Color.rgb(225, 235, 231)
    private val amber = Color.rgb(236, 160, 52)
    private val red = Color.rgb(196, 64, 74)
    override fun draw(c: Canvas) {
        val w = bounds.width() / density
        val h = bounds.height() / density
        if (w <= 0 || h <= 0) return
        c.save()
        c.translate(bounds.left.toFloat(), bounds.top.toFloat())
        c.scale(density, density)
        fun fill(color: Int): Paint {
            paint.style = Paint.Style.FILL
            paint.color = color
            return paint
        }
        fun rect(x: Float, y: Float, a: Float, b: Float, r: Float, color: Int) =
            c.drawRoundRect(x, y, a, b, r, r, fill(color))
        fun dot(x: Float, y: Float, r: Float, color: Int) = c.drawCircle(x, y, r, fill(color))
        fun line(x: Float, y: Float, a: Float, b: Float, color: Int, thickness: Float = 1.8f) {
            fill(color).strokeWidth = thickness
            paint.strokeCap = Paint.Cap.ROUND
            c.drawLine(x, y, a, b, paint)
        }
        val mid = h / 2
        val total = model.optInt("total").coerceAtLeast(1)
        val done = model.optInt("done")
        when (role) {
            "hero" -> {
                val path = Path().apply { addRoundRect(0f, 0f, w, h, 22f, 22f, Path.Direction.CW) }
                c.clipPath(path)
                c.drawColor(Color.rgb(12, 95, 83))
                c.scale(w / 350, h / 168)
                fun shape(hex: String, vararg points: Int) {
                    path.reset()
                    path.moveTo(points[0].toFloat(), points[1].toFloat())
                    for (i in 2 until points.size step 2) path.lineTo(points[i].toFloat(), points[i+1].toFloat())
                    path.close()
                    c.drawPath(path, fill(Color.parseColor("#" + hex)))
                }
                dot(296f, 43f, 37f, Color.rgb(247, 193, 111))
                for (i in 0..2) line(218f-i*15, 26f+i*21, 278f-i*16, 26f+i*21, 0x7affffff, 1f)
                shape("6caa9b", 92,168,234,93,260,105,327,67,350,92,350,168)
                shape("3b9284", 115,168,214,125,256,138,350,80,350,168)
                shape("23786a", 186,168,290,124,350,146,350,168)
                shape("11584f", 190,168,350,139,350,168)
                shape("cbeee4", 202,39,284,102,271,68)
                shape("f9fffb", 213,87,231,75,254,77,313,29,285,102,231,86)
                shape("d7f1e5", 313,29,269,85,285,102)
                shape("9bddcc", 231,75,254,77,285,102)
                shape("ffd687", 213,87,230,75,228,82)
                // Keep white lettering legible where a long heading reaches the paper plane.
                if (17f + model.optInt("textWidth") * fontScale > w * .55f) {
                    c.drawColor(Color.argb(195, 7, 73, 64))
                }
            }
            "bar", "progress" -> {
                val states = model.optString("states")
                val step = w / total
                val gap = min(5f, step * .16f)
                for (i in 0 until total) {
                    val color = when (states.getOrNull(i)) {
                        'c' -> green
                        'x' -> red
                        'r' -> amber
                        's', 'u' -> grey
                        'p' -> Color.rgb(113, 184, 166)
                        else -> when {
                            i < done -> green
                            i < done + model.optInt("trying") -> amber
                            else -> grey
                        }
                    }
                    val half = if (states.getOrNull(i) == 's') 1.5f else 3.5f
                    rect(step*i, mid-half, step*(i+1)-gap, mid+half, half, color)
                }
            }
            "ring" -> {
                val r = min(w, h) / 2 - 7
                fill(grey).style = Paint.Style.STROKE
                paint.strokeWidth = 9f
                c.drawCircle(w/2, mid, r, paint)
                paint.color = green
                c.drawArc(w/2-r, mid-r, w/2+r, mid+r, -90f, 360f * done / total, false, paint)
            }
            "wave" -> {
                dot(w/2, mid, 30f, Color.rgb(6,105,91))
                for (side in listOf(-1,1)) {
                    listOf(7,16,10,23,14,18,9,25,15,21,11,5).forEachIndexed { i,v ->
                        val x = w/2 + side*(43 + i*(w/2-53)/11)
                        line(x, mid-v, x, mid+v, green, 4f)
                    }
                }
                val x = w/2
                line(x-12, mid-3,x-7,mid-3,Color.WHITE)
                line(x-12, mid+3,x-7,mid+3,Color.WHITE)
                line(x-12, mid-3,x-12,mid+3,Color.WHITE)
                line(x-7, mid-3,x-2,mid-9,Color.WHITE)
                line(x-7, mid+3,x-2,mid+9,Color.WHITE)
                line(x-2, mid-9,x-2,mid+9,Color.WHITE)
                paint.style = Paint.Style.STROKE
                for (r in listOf(7f,12f)) c.drawArc(x-r,mid-r,x+r,mid+r,-40f,80f,false,paint)
            }
            "nav" -> {
                val i = model.optInt("icon")
                val color = listOf(green, Color.rgb(45,100,166), Color.rgb(163,92,11))[i]
                rect(4f,mid-18,40f,mid+18,12f,(color and 0xffffff) or 0x18000000)
                when (i) {
                    0 -> {
                        line(15f,mid-6,15f,mid+5,color)
                        line(15f,mid+1,28f,mid-5,color)
                        for ((x,y) in listOf(15f to -6,15f to 6,28f to -5,28f to 6)) {
                            dot(x,mid+y,3.2f,color)
                            dot(x,mid+y,1.5f,Color.WHITE)
                        }
                    }
                    1 -> for (x in listOf(14f,23f)) for (y in listOf(mid-8,mid+1)) {
                        rect(x,y,x+7,y+7,1f,color)
                        rect(x+1.5f,y+1.5f,x+5.5f,y+5.5f,0f,Color.WHITE)
                    }
                    2 -> for (j in 0..2) line(16f+6*j,mid+6,16f+6*j,mid-listOf(2,8,5)[j],color)
                }
                line(w-16,mid-5,w-11,mid,green)
                line(w-16,mid+5,w-11,mid,green)
                if (i < 2) line(4f,h-1,w-4,h-1,grey,1f)
            }
            "lesson" -> {
                val active = model.optBoolean("current")
                val passed = model.optBoolean("passed")
                line(18f,0f,18f,h,grey)
                dot(18f,mid,16f,if (active) green else grey)
                fill(if (active) Color.WHITE else green)
                paint.textSize = 14f
                paint.textAlign = Paint.Align.CENTER
                c.drawText(if (passed) "✓" else model.optString("number"),18f,mid+5,paint)
                if (active) paint.color = green
                val status = model.optString("status")
                paint.textAlign = Paint.Align.RIGHT
                paint.textSize = if (status.length > 5) 12f else 14f
                if (active || passed) {
                    rect(w-19-paint.measureText(status),mid-20,w-3,mid+6,8f,
                        if (passed) Color.rgb(221,243,234) else Color.rgb(255,238,212))
                }
                paint.color = if (active && !passed) Color.rgb(144,80,9) else green
                c.drawText(status,w-10,mid-2,paint)
            }
            "switch" -> {
                val on = model.optBoolean("on")
                rect(w-36,mid-10,w-2,mid+10,10f,if (on) green else Color.GRAY)
                dot(if (on) w-12 else w-26,mid,7.5f,Color.WHITE)
            }
        }
        c.restore()
    }
    override fun setAlpha(alpha: Int) {}
    override fun setColorFilter(filter: ColorFilter?) {}
    @Deprecated("Deprecated in Java")
    override fun getOpacity() = PixelFormat.TRANSLUCENT
}

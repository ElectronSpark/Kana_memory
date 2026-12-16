package org.example.kanamemory;

import android.graphics.Canvas;
import android.graphics.Paint;
import android.text.SpannableString;
import android.text.Spanned;
import android.text.style.ReplacementSpan;
import android.widget.TextView;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Render a base and its supplied reading as one wrapping unit, keeping the
 * original characters and offsets for accessibility, selection and links. */
public final class KanaRubySpan extends ReplacementSpan {
    private static final Pattern READING = Pattern.compile(
        "([\\p{IsHan}々〆ヶ]+)([ぁ-ゖァ-ヺー]{0,12})（([ぁ-ゖァ-ヺー]{1,32})([⓪①-⑳]?)）");
    private final String base;
    private final String ruby;
    private final int offset;

    private KanaRubySpan(String base, String ruby, int offset) {
        this.base = base;
        this.ruby = ruby;
        this.offset = offset;
    }

    public static void apply(TextView view) {
        CharSequence source = view.getText();
        Matcher match = READING.matcher(source);
        SpannableString text = null;
        while (match.find()) {
            String stem = match.group(1);
            String suffix = match.group(2);
            String kana = match.group(3);
            // Keep grammar notes like 助词（は） and alternatives such as
            // 行く（いった） unchanged. Never derive missing kana from a dictionary.
            if (stem.endsWith("助词") || stem.endsWith("动词") || stem.endsWith("假名")
                    || stem.endsWith("读音") || stem.endsWith("语法")
                    || !kana.endsWith(suffix) || kana.length() <= suffix.length()) continue;
            if (text == null) text = new SpannableString(source);
            text.setSpan(new KanaRubySpan(stem + suffix, kana + match.group(4), match.start()),
                         match.start(), match.end(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        }
        if (text != null) view.setText(text);
    }

    private Paint small(Paint original) {
        Paint p = new Paint(original);
        p.setTextSize(original.getTextSize() * 0.54f);
        p.setTextLocale(Locale.JAPAN);
        p.setFakeBoldText(false);
        p.setUnderlineText(false);
        return p;
    }

    private float gap(Paint p) { return Math.max(1f, p.getTextSize() * 0.04f); }

    @Override public int getSize(Paint paint, CharSequence text, int start, int end, Paint.FontMetricsInt fm) {
        if (start != offset) return 0;
        Paint top = small(paint);
        if (fm != null) {
            paint.getFontMetricsInt(fm);
            int extra = (int) Math.ceil(top.descent() - top.ascent() + gap(paint));
            fm.ascent -= extra;
            fm.top -= extra;
        }
        return (int) Math.ceil(Math.max(paint.measureText(base), top.measureText(ruby)));
    }

    @Override public void draw(Canvas canvas, CharSequence text, int start, int end,
                               float x, int top, int y, int bottom, Paint paint) {
        if (start != offset) return;
        Paint small = small(paint);
        float a = paint.measureText(base), b = small.measureText(ruby);
        float width = Math.max(a, b);
        canvas.drawText(base, x + (width - a) / 2, y, paint);
        canvas.drawText(ruby, x + (width - b) / 2,
                        y + paint.ascent() - gap(paint) - small.descent(), small);
    }
}

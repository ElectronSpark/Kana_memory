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
import org.json.JSONArray;

/** Render a base and its supplied reading as one wrapping unit, keeping the
 * original characters and offsets for accessibility, selection and links. */
public final class KanaRubySpan extends ReplacementSpan {
    private static final Pattern QUOTE = Pattern.compile("「[^「」]*」|『[^『』]*』");
    private static final Pattern READING = Pattern.compile(
        "([\\p{IsHan}々〆ヶ]+)([ぁ-ゖァ-ヺー]{0,12})([（(])([ぁ-ゖァ-ヺー]{1,32})([⓪①-⑳]?)([）)])");
    private static final Pattern PREFIX = Pattern.compile(
        "(?:日语说|通常说|[「『“／・：]|^)([\\p{IsHan}々〆ヶぁ-ゖァ-ヺー]{1,24})$");
    private static final Pattern KANA_RUN = Pattern.compile("[ぁ-ゖァ-ヺー]+");
    // Only strip a Chinese introduction when it explicitly names a spelling.
    // Other Chinese glosses and grammatical alternatives stay parenthetical.
    private static final Pattern INTRO = Pattern.compile(
        "^.*(?:通常说|日语说|常说|应说|写作|写成)(?=.)");
    private static final Pattern PROSE = Pattern.compile(
        "[词语读变过为这们从说译师妈辈务达谢请议谁个给与写时着张单试对经弃东备齐婴红场长谈转织汉总设进问专钱]"
        + "|意指|特指|表示|构成|过去形|并非|[的把或是]..|^拍$");
    private static final Pattern KATAKANA = Pattern.compile("[ァ-ヺ]");
    private static final Pattern OPTIONAL = Pattern.compile("[はがをにへでとものかやねよだ]|です|ます");
    private final String base;
    private final String ruby;
    private final int offset;

    private KanaRubySpan(String base, String ruby, int offset) {
        this.base = base;
        this.ruby = ruby;
        this.offset = offset;
    }

    // Restrict expansion to a delimited headword. Its written kana must also
    // occur in order in the supplied reading. Leave sentence context outside.
    private static int wordStart(CharSequence source, Matcher match, String kana, String suffix) {
        int start = match.start();
        // An honorific prefix can follow Chinese prose without a quote mark.
        int fallback = start;
        if (start > 0) {
            char last = source.charAt(start - 1);
            if ((last == 'お' || last == 'ご') && kana.charAt(0) == last
                    && kana.length() > suffix.length() + 1) fallback = start - 1;
        }
        if (start == 0 || (match.end() < source.length()
                && "」』”／・：，。".indexOf(source.charAt(match.end())) < 0)) return fallback;
        int left = Math.max(0, start - 25);
        Matcher prefix = PREFIX.matcher(source.subSequence(left, start));
        if (!prefix.find()) return fallback;
        if (PROSE.matcher(prefix.group(1)).find()) return fallback;
        Matcher runs = KANA_RUN.matcher(prefix.group(1));
        int next = 0;
        while (runs.find()) {
            int at = kana.indexOf(runs.group(), next + (runs.start() == 0 ? 0 : 1));
            if (at < 0 || (runs.start() == 0 && at != 0)) return fallback;
            next = at + runs.group().length();
        }
        return next > 0 && next < kana.length() - suffix.length() ? left + prefix.start(1) : fallback;
    }

    public static void apply(TextView view) {
        CharSequence source = view.getText();
        Matcher match = READING.matcher(source);
        Matcher quote = QUOTE.matcher(source);
        boolean haveQuote = quote.find();
        SpannableString text = null;
        while (match.find()) {
            String stem = match.group(1);
            String suffix = match.group(2);
            if (match.group(3).equals("（") != match.group(6).equals("）")) continue;
            String kana = match.group(4);
            // Keep grammar notes like 助词（は） and alternatives such as
            // 行く（いった） unchanged. Never derive missing kana from a dictionary.
            if (stem.endsWith("助词") || stem.endsWith("动词") || stem.endsWith("假名")
                    || stem.endsWith("读音") || stem.endsWith("语法")
                    || !kana.endsWith(suffix) || kana.length() <= suffix.length()) continue;
            int start = wordStart(source, match, kana, suffix);
            // A Japanese quotation can contain many words. Later ones such
            // as 着 and 写真 also contain characters common in Chinese prose.
            while (haveQuote && quote.end() <= start) haveQuote = quote.find();
            boolean quoted = haveQuote && quote.start() < start && match.end() < quote.end();
            if (!quoted) {
                Matcher intro = INTRO.matcher(stem);
                if (stem.startsWith("或") && stem.length() > 1 && start > 0
                        && "）」)".indexOf(source.charAt(start - 1)) >= 0) {
                    start++;
                    stem = stem.substring(1);
                } else if (intro.find()) {
                    start = match.start() + intro.end();
                    stem = stem.substring(intro.end());
                }
                if (PROSE.matcher(stem).find()
                        || (KATAKANA.matcher(kana).find() && !KATAKANA.matcher(suffix).find())) continue;
            }
            // Optional grammar endings stay inline, including in quoted examples.
            // A single kanji can genuinely be 歯（は）, 二（に） or 撮（と）る.
            if (suffix.isEmpty() && match.group(5).isEmpty()
                    && ((stem.equals("末") && kana.equals("に"))
                        || (stem.length() > 1 && OPTIONAL.matcher(kana).matches()))) continue;
            if (stem.length() >= 3 && suffix.isEmpty() && kana.length() == 1) continue;
            if (text == null) text = new SpannableString(source);
            String word = source.subSequence(start, match.start(3)).toString();
            text.setSpan(new KanaRubySpan(word, kana + match.group(5), start),
                         start, match.end(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        }
        if (text != null) view.setText(text);
    }

    /** Carry already-resolved label annotations across the native page projection. */
    public static String exportReadings(TextView view, String expectedText) {
        JSONArray result = new JSONArray();
        CharSequence displayed = view.getText();
        if (!(displayed instanceof Spanned) || !expectedText.contentEquals(displayed)) {
            return result.toString();
        }
        Spanned source = (Spanned) displayed;
        for (KanaRubySpan span : source.getSpans(0, source.length(), KanaRubySpan.class)) {
            JSONArray range = new JSONArray();
            range.put(source.getSpanStart(span));
            range.put(source.getSpanEnd(span));
            range.put(span.base);
            range.put(span.ruby);
            result.put(range);
        }
        return result.toString();
    }

    public static CharSequence restoreReadings(CharSequence source, JSONArray readings) {
        SpannableString text = new SpannableString(source);
        for (int i = 0; i < readings.length(); i++) {
            JSONArray range = readings.optJSONArray(i);
            if (range == null) continue;
            int start = range.optInt(0, -1);
            int end = range.optInt(1, -1);
            String base = range.optString(2);
            String ruby = range.optString(3);
            if (start < 0 || start >= end || end > text.length() || base.isEmpty() || ruby.isEmpty()
                    || base.length() >= end - start
                    || !base.contentEquals(text.subSequence(start, start + base.length()))) continue;
            text.setSpan(new KanaRubySpan(base, ruby, start), start, end, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        }
        return text;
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

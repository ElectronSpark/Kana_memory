"""Kana for what a page shows after an answer (design 11 section 7, rule 9).

Before an answer question_readings decides which words may carry kana: a reading can be the very
thing under test. After the answer nothing is left to give away, and the owner wants the readings
there every time (2026-11-12): every kanji word a result page shows carries its kana inline —
学校（がっこう）へ, 食（た）べます — whatever the 日文假名注音 switch says, learned or not, the
target included.

Pure display rules: no Toga, learner database, platform or app import, and nothing here changes a
snapshot, a draft, a submitted value, a grade or the stored feedback text.

Where a reading comes from, in this order:
1. the question's own entry in the question_readings namespace: its options and its sentence
   fields (prompt, task, hint), each with the reading chosen for that sentence;
2. the lesson under test: its title with its reading;
3. for the heard-word task, the candidate words its options were drawn from;
4. a course word lesson whose title is the whole text, when the course teaches one reading for it.
A kanji word for which none of these has a reading is shown as written; so is everything when no
reading data is installed for the question. Readings are never guessed from single characters: a
word is annotated only as a whole run of kanji (日 is not read inside 日曜日).

Chinese text is never annotated. The explanation under a result mixes Chinese and Japanese, and
the two share characters (学校 is a word of both). There a known word gets its kana only where it
is visibly Japanese: on a line without Chinese punctuation that contains kana, inside Japanese
quotation marks, or directly beside kana (飲む, 切符を).
"""
from __future__ import annotations

from collections.abc import Mapping
import re

from . import word_sound_questions as sound
from .content_caches import register as register_content_cache
from .question_readings import _GAP, _KANJI, course_words, inline_kana, question_entry

_KANJI_RUN = re.compile(r"[㐀-䶿一-鿿豈-﫿々]+")
_KANA = re.compile(r"[ぁ-ゖァ-ヺー]")
_CHINESE_MARKS = re.compile(r"[，；：“”‘’！？]|[A-Za-z]{2}")
_QUOTED = re.compile(r"「[^「」]*」|『[^『』]*』")


def _hiragana(text):
    return "".join(chr(ord(char) - 0x60) if "ァ" <= char <= "ヶ" else char for char in text)


def word_spans(text, reading):
    """[(start, end, kana)] for the kanji runs of one word, from the reading of the whole word.

    食べる / たべる gives 食→た; 取り消す / とりけす gives 取→と, 消→け. A word whose kana does not
    line up with its reading keeps the whole reading on the whole word.
    """
    if not isinstance(text, str) or not isinstance(reading, str) or not reading or not _KANJI.search(text):
        return []
    target = sound.normal_reading(reading)
    parts = re.findall(r"[㐀-䶿一-鿿豈-﫿々]+|[^㐀-䶿一-鿿豈-﫿々]+", text)
    pattern = "".join("(.+?)" if _KANJI.match(part) else re.escape(_hiragana(part)) for part in parts)
    match = re.fullmatch(pattern, target)
    if match is None:
        return [(0, len(text), target)]
    spans, cursor, group = [], 0, 1
    for part in parts:
        if _KANJI.match(part):
            spans.append((cursor, cursor + len(part), match.group(group)))
            group += 1
        cursor += len(part)
    return spans


def _lesson(content_id):
    from .learning_content import learning_item_view
    item = learning_item_view(content_id) if isinstance(content_id, str) else None
    return item if isinstance(item, Mapping) else {}


def _course_reading(title):
    """The one reading the course teaches for a word written so, else None."""
    readings = {reading for (written, reading) in course_words() if written == title}
    return next(iter(readings)) if len(readings) == 1 else None


def _add(pairs, text, spans):
    for start, end, reading in spans:
        pairs.setdefault(text[start:end], reading)


def reading_target(question):
    practice = question.get("practice")
    spans = practice.get("target_spans") if isinstance(practice, Mapping) else None
    if isinstance(spans, (tuple, list)) and len(spans) == 1 and isinstance(spans[0], Mapping):
        span = spans[0]
        a, b = span.get("start"), span.get("end")
        prompt = question.get("prompt") or ""
        if (type(a) is int and type(b) is int and 0 <= a < b <= len(prompt)
                and prompt[a:b] == span.get("quote")):
            return a, b, prompt[a:b]
    return None


def marked_reading(question, item):
    """An explicitly written kana target outranks the dictionary default only here."""
    if item and question.get("kind") == "vocab_meaning" and (mark := reading_target(question)):
        kana = mark[2]
        if re.fullmatch("[ぁ-ゖァ-ヺー]+", kana) and kana in (item.get("accepted_readings") or ()):
            return kana
    return ""


def marked_feedback(question, item, line):
    kana = marked_reading(question, item)
    title = item.get("title") or ""
    if not kana or not re.fullmatch("[一-鿿々]+", title):
        return []
    a, b, _ = reading_target(question)
    prompt = question["prompt"]
    # Dialogue lines in the explanation are sometimes joined with a full-width space.
    text = prompt[:a] + title + prompt[b:]
    if line == text.replace("\n", "　") or line == text:
        return [(a, a + len(title), kana)]
    start = text.rfind("\n", 0, a) + 1
    if line == text[start:].split("\n", 1)[0] and text.splitlines().count(line) == 1:
        return [(a - start, a - start + len(title), kana)]
    return []


def known_pairs(question):
    """{kanji word as written: kana}, from the sources of the module text, first source wins."""
    pairs = {}
    if not isinstance(question, Mapping):
        return pairs
    entry = question_entry(question)
    if entry is not None:
        for name in ("prompt", "task", "hint"):
            located = entry["fields"].get(name)
            if located is not None:
                _add(pairs, located[0], [(start, end, reading) for start, end, reading, _ in located[1]])
        for raw, spans in entry["options"].items():
            _add(pairs, raw, [(start, end, reading) for start, end, reading, _ in spans])
    lesson = _lesson(question.get("target_id"))
    title, reading = lesson.get("title"), lesson.get("reading")
    if isinstance(title, str) and isinstance(reading, str) and lesson.get("family") == "word":
        _add(pairs, title, word_spans(title, reading))
    if question.get("kind") == sound.AUDIO_WORD and lesson:
        from .learning_questions import _word_pool
        shown = {choice for choice in question.get("choices") or () if isinstance(choice, str)}
        try:
            rows = sound._sound_rows(lesson, _word_pool())
        except (KeyError, TypeError, ValueError):
            rows = ()
        seen = set()
        for other, kana, _ in rows:
            if other in shown and other not in seen:
                seen.add(other)
                _add(pairs, other, word_spans(other, kana))
    return pairs


def _tile(text, start, surfaces, depth=0):
    """Known words that cover text from the start of a kanji run up to a point where no kanji follows.

    会社員 is covered by 会社 + 員 when both are known; 日 alone never covers the start of 日曜日.
    None when the run cannot be covered completely.
    """
    if depth > 6:
        return None
    for surface in surfaces:
        if not text.startswith(surface, start):
            continue
        end = start + len(surface)
        if not _KANJI.match(text[end:end + 1]):
            return [(start, end, surface)]
        rest = _tile(text, end, surfaces, depth + 1)
        if rest is not None:
            return [(start, end, surface), *rest]
    return None


def _course_titles():
    """{first character: [(title, reading)]} of the course words with one reading, longest title first."""
    readings = {}
    for title, reading in course_words():
        readings.setdefault(title, set()).add(reading)
    index = {}
    for title, values in readings.items():
        # A single kanji is read too many ways to be taken from a title alone (方, 日, 月).
        if len(values) == 1 and len(title) > 1 and _KANJI.match(title[:1]):
            index.setdefault(title[0], []).append((title, next(iter(values))))
    for rows in index.values():
        rows.sort(key=lambda row: -len(row[0]))
    return index


_TITLES = [None, None]  # (the course word table it was built from, the index)


def _clear_titles():
    _TITLES[:] = [None, None]


register_content_cache(_clear_titles, "result_readings._TITLES")


def _course_word(text, start):
    """(end, spans) of the longest course word written at start with one reading, else None."""
    table = course_words()
    if _TITLES[0] is not table:
        _TITLES[:] = [table, _course_titles()]
    for title, reading in _TITLES[1].get(text[start:start + 1], ()):
        end = start + len(title)
        if text.startswith(title, start) and not _KANJI.match(text[end:end + 1]):
            return end, [(start + first, start + last, kana) for first, last, kana in word_spans(title, reading)]
    return None


_NOTED = re.compile(r"（[ぁ-ゖァ-ヺー]+）")
_ECHO_WS = re.compile(r"[\s\u3000]+")
_NOTED_OKURIGANA = re.compile(r"([ぁ-ゖァ-ヺー]{1,4})（([ぁ-ゖァ-ヺー]+)）")
_NOTED_COMPOUND = re.compile(r"([ぁ-ゖァ-ヺー]{1,3})[㐀-䶿一-鿿々][ぁ-ゖァ-ヺー]{0,3}（([ぁ-ゖァ-ヺー]+)）")
_NOTED_EXPLICIT = re.compile(
    r"([ぁ-ゖァ-ヺー]{0,6})[」』”]?"
    r"(?:(?:可|通常|一般|实际|多|常)?读(?:作|成|为)?|念作?)"
    r"[「『“]?([ぁ-ゖァ-ヺー]+(?:[／/・][ぁ-ゖァ-ヺー]+)*)"
)
_KURU_KI = ("ます", "まし", "ませ", "て", "た", "つつ", "ながら", "そう", "やす", "にく",
            "はじ", "おわ", "つづ", "すぎ", "ちゃ", "ちま")
_KURU_KO = ("ない", "なかっ", "なく", "なけれ", "ないで", "よう", "られ", "させ", "ず", "ぬ")
_KURU_KU = ("る", "れば")
_ERU_E = ("ない", "なかっ", "なく", "なけれ", "ないで", "ます", "まし", "ませ", "て", "た",
          "れば", "よう", "られ", "させ", "ず", "ぬ", "つつ", "そう", "やす", "にく")


def _contextual_stem_reading(text, first, last, kana):
    """Adjust conjugation-dependent stem readings for irregular alternating stems (カ変 来る, 得る/得ない).

    ``known_pairs`` stores one stem reading per kanji surface (e.g. 来→く from 来る, 得→う from 得る),
    which must follow the okurigana when an inflected form appears in an explanation or sentence.
    """
    surface = text[first:last]
    norm = _hiragana(kana)
    after = _hiragana(text[last:])
    if surface == "来" and norm in {"く", "き", "こ"}:
        if after.startswith(_KURU_KI):
            return "き"
        if after.startswith(_KURU_KO) or (
                after.startswith("い")
                and (len(after) == 1 or after[1] in "よなねさかぞぜ" or not _KANA.match(after[1]))):
            return "こ"
        if after.startswith(_KURU_KU):
            return "く"
    elif surface == "得" and norm == "う" and after.startswith(_ERU_E):
        return "え"
    return kana


def _display_stem(text, first, last, kana, *, chinese_prefix=False):
    """Disambiguate a recycled stem on a result page, never in the judge.

    A prompt may teach 出る while another example uses 出す. Only switch
    between known readings of the same stem, outside compounds. In particular
    行った can be 行く or 行う and 入れる can be the potential form of 入る.
    """
    if (last - first != 1 or (first and _KANJI.match(text[first - 1]) and not chinese_prefix)
            or _KANJI.match(text[last:last + 1])):
        return kana
    stem = text[first]
    norm = _hiragana(kana)
    after = _hiragana(text[last:last + 5])
    before = text[first - 1:first]
    if stem == "出" and norm in {"だ", "で"}:
        if after.startswith(("す", "さ", "し", "せ")):
            return "だ"
        if after.startswith(("る", "ま", "て", "た", "な", "よ", "れ", "ら")):
            return "で"
    elif stem == "入" and norm in {"い", "はい"}:
        if after.startswith(("り口", "り＋口", "り+口", "り（いり")):
            return "い"
        if text[:first].endswith(("気に", "立ち", "恐れ")) and after.startswith(("る", "ら", "り", "った", "って")):
            return "い"
        if after.startswith(("る", "ら", "り", "ろ", "った", "って", "っちゃ")):
            return "はい"
        if after.startswith("れ"):
            # Contrastive explanations name the transitive verb explicitly.
            # Do not generalize to potential negatives such as 家に入れない.
            context = text[max(0, first - 36):first].rstrip("「『")
            if (before == "を" or after.startswith(("れてくだ", "れないでく", "れられ"))
                    or context.endswith(("他动词", "一段动词"))
                    or re.search(r"一段动词[^。；\n]{0,24}礼貌形是$", context)):
                return "い"
    elif stem == "行" and norm in {"い", "ゆ", "おこな"}:
        if after.startswith(("う", "わ", "いま", "い、", "え", "おう")):
            return "おこな"
        if after.startswith(("った", "って", "っちゃ")):
            if text[:first].endswith(("会議を", "練習を", "試験を", "調査を", "式を", "授業を", "手続きを")):
                return "おこな"
            if before in {"に", "へ"} and norm == "おこな":
                return "い"
        if norm == "おこな" and after.startswith(("か", "き", "く", "け", "こう")):
            return "い"
    elif stem in {"父", "母"}:
        plain, familiar = ("ちち", "とう") if stem == "父" else ("はは", "かあ")
        if norm in {plain, familiar}:
            if after.startswith(("さん", "さま", "ちゃん")):
                return familiar
            if before != "お" and (not after or after.startswith(("は", "が", "を", "の", "に", "も", "と", "で"))
                                  or not _KANA.match(after)):
                return plain
    return kana


def _located_result_spans(question, entry, text):
    """Keep positional readings when a single gap was filled in the original sentence."""
    prompt = entry["fields"].get("prompt") if entry else None
    answer = question.get("answer") if prompt else None
    if not prompt or not isinstance(answer, str) or not answer or prompt[0] != question.get("prompt"):
        return []
    raw, located = prompt
    gaps = list(_GAP.finditer(raw))
    if len(gaps) != 1:
        return []
    gap = gaps[0]
    if text != raw[:gap.start()] + answer + raw[gap.end():]:
        return []
    shift = len(text) - len(raw)
    result = []
    for start, end, reading, _ in located:
        if end <= gap.start():
            result.append((start, end, reading))
        elif start >= gap.end():
            result.append((start + shift, end + shift, reading))
    if answers_in_japanese(question):
        result.extend((gap.start() + start, gap.start() + end, reading)
                      for start, end, reading, _ in entry["options"].get(answer, ()))
    return result


def _prefer_located(text, fallback, located):
    """Keep an exact span at its own location instead of a reading borrowed from another occurrence."""
    if not located:
        return fallback
    kept = [span for span in fallback if not any(a < span[1] and span[0] < b for a, b, _ in located)]
    for a, b, kana in located:
        word = text[a:b]
        if _KANA.search(word) and _KANJI.search(word):
            kept.extend((a + start, a + end, part) for start, end, part in word_spans(word, kana)
                        if not _already_noted(text, a + end, part))
        elif not _already_noted(text, b, kana):
            kept.append((a, b, kana))
    return sorted(kept)


def _sentence_readings(question, entry, sentence):
    """A verb repeated in a result sentence need not have the same reading at every position."""
    if entry:
        for raw, spans in entry["fields"].values():
            if raw == sentence:
                return [(a, b, kana) for a, b, kana, _ in spans]
    return _located_result_spans(question, entry, sentence)


def _already_noted(text, last, kana=""):
    """True when the kanji span ending at ``last`` already has an inline reading after it
    (directly ``漢字（かな）``, after its okurigana ``待つ（まつ）`` / ``取り消す（とりけす）``,
    or via an explicit Chinese reading gloss ``来る读くる`` / ``得る可读える／うる``)."""
    if _NOTED.match(text, last):
        return True
    norm_kana = _hiragana(kana) if kana else ""
    match = _NOTED_OKURIGANA.match(text, last)
    if match:
        okurigana, noted = _hiragana(match.group(1)), _hiragana(match.group(2))
        if noted.endswith(okurigana) and (not norm_kana or noted.endswith(norm_kana + okurigana)):
            return True
    if norm_kana:
        compound = _NOTED_COMPOUND.match(text, last)
        if compound:
            tail, noted = _hiragana(compound.group(1)), _hiragana(compound.group(2))
            if noted.startswith(norm_kana + tail):
                return True
        explicit = _NOTED_EXPLICIT.match(text, last)
        if explicit:
            okurigana = _hiragana(explicit.group(1))
            alts = re.split(r"[／/・]", _hiragana(explicit.group(2)))
            expected = norm_kana + okurigana
            if any(alt == expected or alt.endswith(expected) for alt in alts):
                return True
    return False


def _merge_affix_spans(text, spans):
    """Merge adjacent kanji spans inside a single kanji run when one side is a 1-kanji affix
    (e.g. 小 + 学校 -> 小学校（しょうがっこう）, 会社 + 員 -> 会社員（かいしゃいん）, 閉館 + 後 -> 閉館後（へいかんご）),
    while keeping adjacent multi-kanji words distinct (田中（たなか）先生（せんせい）)."""
    if len(spans) < 2:
        return spans
    merged = []
    unit_lens = []
    for start, end, kana in spans:
        cur_len = end - start
        if (merged and merged[-1][1] == start
                and (unit_lens[-1] == 1 or cur_len == 1)
                and _KANJI_RUN.fullmatch(text[merged[-1][0]:end])):
            prev_start, _, prev_kana = merged[-1]
            merged[-1] = (prev_start, end, prev_kana + kana)
            unit_lens[-1] = min(unit_lens[-1], cur_len) if cur_len == 1 else cur_len
        else:
            merged.append((start, end, kana))
            unit_lens.append(cur_len)
    return merged


def _tail(text, run, surfaces):
    """A known word that ends a run begun by other characters and is followed by kana, else None.

    In a Chinese sentence a Japanese word follows Chinese characters without a break (动词飲む): the
    run 动词飲 does not start with a known word, but it ends with one, and kana follows it.
    """
    if not _KANA.match(text[run.end():run.end() + 1]):
        return None
    for surface in surfaces:
        start = text.rfind(surface, run.start() + 1, run.end() + len(surface))
        if start > run.start() and start < run.end() <= start + len(surface) \
                and not _KANJI.match(text[start + len(surface):start + len(surface) + 1]):
            return [(start, start + len(surface), surface)]
    return None


def _spans(text, pairs, allowed=None, *, course=True, tails=False, after_answer=False):
    """Readings for the kanji words of text, left to right; never for one already followed by （かな）.

    A word is taken only as a whole run of kanji: first the question's own words (pairs), tiled over the
    run; else, with course, the longest course word written there that the course reads one way. tails
    (mixed Chinese and Japanese text): also a known word that ends a run and has kana after it.
    """
    spans, surfaces, cursor = [], sorted(pairs, key=len, reverse=True), 0
    while True:
        run = _KANJI_RUN.search(text, cursor)
        if run is None:
            return spans
        start = run.start()
        tiles = _tile(text, start, surfaces)
        if not tiles and tails:
            tiles = _tail(text, run, surfaces)
        located = None
        if course:
            candidate = _course_word(text, start)
            if candidate is not None and (
                    tiles is None
                    or candidate[0] > tiles[-1][1]
                    or (len(tiles) > 1 and candidate[0] >= tiles[-1][1])):
                located = candidate
        if located is not None:
            end, found = located
        elif tiles is not None:
            found = [(first, last, pairs[surface]) for first, last, surface in tiles]
            end = tiles[-1][1]
        else:
            cursor = run.end()
            continue
        found = [(first, last, _contextual_stem_reading(text, first, last, kana))
                 for first, last, kana in found]
        if after_answer:
            tail = tiles[0][0] if tiles and located is None and tiles[0][0] > start else None
            found = [(first, last, _display_stem(text, first, last, kana, chinese_prefix=first == tail))
                     for first, last, kana in found]
        spans.extend((first, last, kana) for first, last, kana in found
                     if not _already_noted(text, last, kana) and (allowed is None or allowed(first, last)))
        cursor = max(end, run.end())


def _whole(text, pairs):
    """Spans for a text that is one course word, when nothing of it is in pairs."""
    title = text.strip()
    reading = _course_reading(title) if title else None
    if reading is None:
        return []
    offset = text.index(title)
    return [(offset + start, offset + end, kana) for start, end, kana in word_spans(title, reading)]


def answers_in_japanese(question):
    """Whether the answer and the options of this question are Japanese (else Chinese meanings).

    A meaning must never be marked: 大学 and 学校 are words of both languages, and the answer of an
    understanding question is the Chinese one. Decided by what the question trains, never by the
    characters: understanding answers with a meaning; listening answers with the written word in
    the heard-word task and with a meaning in the heard-meaning tasks; use, application and reading
    answer in Japanese. A question of another ability counts as Japanese when its answer has kana
    or is the word under test as written.
    """
    if not isinstance(question, Mapping):
        return False
    answer, ability = question.get("answer"), question.get("ability")
    if ability == "understanding" or not isinstance(answer, str):
        return False
    if ability == "listening":
        return question.get("kind") == sound.AUDIO_WORD
    if ability in {"use", "application", "reading"}:
        return True
    lesson = _lesson(question.get("target_id"))
    written = {lesson.get("title"), *(lesson.get("spellings") or ())}
    return bool(_KANA.search(answer) or answer in written)


def annotate(question, text):
    """A Japanese string a result page shows (an answer, an option, a sentence), with inline kana.

    The caller decides that the string is Japanese (answers_in_japanese for an answer or an option).
    """
    spans = annotation_spans(question, text)
    return inline_kana(text, spans) if spans else text


def annotation_spans(question, text):
    """[(start, end, kana)] that annotate writes inline: the same readings, for a page that sets them above."""
    return annotation_reader(question, after_answer=True)(text)


def annotation_reader(question, *, after_answer=False):
    """annotation_spans of one question as a function of the text. Its entry and known words are looked up
    once, at the first text that needs them, for a caller that reads many texts of the same question (the
    judge's accepted answers). Contextual display corrections are never grading evidence."""
    looked_up = {}

    def spans(text):
        if not isinstance(text, str) or not _KANJI.search(text):
            return []
        if "entry" not in looked_up:
            looked_up["entry"] = question_entry(question) if isinstance(question, Mapping) else None
        entry = looked_up["entry"]
        if entry is not None and text in entry["options"]:
            return _merge_affix_spans(text, [
                (start, end, reading) for start, end, reading, _ in entry["options"][text]
                if not _already_noted(text, end, reading)])
        if entry is not None:
            for raw, located in entry["fields"].values():
                if raw == text:  # the sentence itself: the readings chosen for it, at their own places
                    return _merge_affix_spans(text, [
                        (start, end, reading) for start, end, reading, _ in located
                        if not _already_noted(text, end, reading)])
        if "pairs" not in looked_up:
            looked_up["pairs"] = known_pairs(question)
        pairs = looked_up["pairs"]
        # A text that is one course word (an option of a generated kind) before any word-by-word reading.
        raw_spans = ([] if any(surface in text for surface in pairs) else _whole(text, pairs)) or _spans(
            text, pairs, after_answer=after_answer)
        if after_answer:
            raw_spans = _prefer_located(text, raw_spans, _located_result_spans(question, entry, text))
        return _merge_affix_spans(text, raw_spans)
    return spans


def sentence_line_spans(line, segments):
    """[(start, end, kana)] of a whole explanation line from an exact sentence record's reading segments
    (start, end, surface, reading; offsets in ``line``), drawn by the same rule as the other readings here:
    each kanji run of a word carries its part of the word's reading (食べ たべ: 食→た)."""
    spans = []
    for segment in segments:
        start, end, reading = segment.get("start"), segment.get("end"), segment.get("reading")
        if (type(start) is not int or type(end) is not int or not isinstance(reading, str) or not reading
                or not 0 <= start < end <= len(line) or line[start:end] != segment.get("surface")
                or reading == line[start:end]):
            continue
        spans.extend((start + a, start + b, kana) for a, b, kana in word_spans(line[start:end], reading)
                     if not _already_noted(line, start + b, kana))  # never a second reading after a given （かな）
    spans.sort()
    return [span for index, span in enumerate(spans) if not index or spans[index - 1][1] <= span[0]]


def listening_words(question):
    """Readings of isolated kanji runs backed by this clip's own vocabulary."""
    from .learning_questions import listening_background
    pairs = {}
    for cid in listening_background(question):
        lesson = _lesson(cid)
        title = lesson.get("title")
        for start, end, kana in word_spans(title, lesson.get("reading")):
            if start == 0 and not _KANJI.search(title[end:]):
                pairs.setdefault(title[:end], set()).add(kana)
    return {word: next(iter(values)) for word, values in pairs.items() if len(values) == 1}


def merge_listening_spans(question, line, pairs, *, exact=None, fallback=None):
    """Exact sentence readings take precedence over the clip context, then fallback readings."""
    context = []
    for match in _KANJI_RUN.finditer(line):
        if match.group() in pairs:
            a, b = match.span()
            kana = _contextual_stem_reading(line, a, b, pairs[match.group()])
            context.append((a, b, _display_stem(line, a, b, kana)))
    words = _prefer_located(line, context, annotation_spans(question, line))
    if exact:
        return _prefer_located(line, words, sentence_line_spans(line, exact))
    if fallback:
        return _prefer_located(line, sentence_line_spans(line, fallback), words)
    return words


# Match the inline form that KanaRubySpan can draw as one word, including long inflections.
_FEEDBACK_READING = re.compile(r"([ぁ-ゖァ-ヺー]{1,12})([（(])([ぁ-ゖァ-ヺー]{1,32})[⓪①-⑳]?([）)])")


def _has_full_reading(line, end, stem):
    """Keep 始めましょう（はじめましょう） intact. A grammar aside or a different form is not a reading."""
    match = _FEEDBACK_READING.match(line, end)
    return bool(match and match[2] + match[4] in ("（）", "()") and match[3] == stem + match[1])


def _original_feedback(question):
    """The answer-page projection needs a stricter match than borrowing an old prompt's reading."""
    from .learning_questions import _practice_source, question_template
    if question.get("local_edit") or question.get("content_id") != question.get("target_id"):
        return False
    try:
        match = question_template(_lesson(question["target_id"]), question)
        if not match:
            return False
        item, raw = match
        return (item["id"] == question["target_id"]
                and item["revision"] == question["revision"] == question.get("content_revision", item["revision"])
                and all(raw.get(key, "") == question.get(key, "") for key in ("prompt", "task", "answer", "feedback"))
                and sorted(raw.get("choices", ())) == sorted(question.get("choices", ()))
                and _practice_source(item, question["kind"], raw) == question.get("practice_source"))
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return False


def _feedback_lines(question, entry, text):
    """Project checked feedback offsets only onto unique, intact lines of that very explanation."""
    field = entry and entry["fields"].get("feedback")
    if not field or "\n" not in text or field[0] != question.get("feedback"):
        return {}
    from . import card_quote_readings
    raw, spans = field
    # The result page may have removed a repeated kana headword on a different line.
    if (text != raw and text != card_quote_readings.drop_kana_echo(raw)) or not _original_feedback(question):
        return {}
    result, seen = {}, set()
    offset = index = 0
    for line, shown in zip(raw.split("\n"), text.split("\n")):
        end = offset + len(line)
        local = []
        while index < len(spans) and spans[index][0] <= end:
            a, b, kana, _ = spans[index]
            if b > end:  # A reading must not straddle a line break.
                return {}
            if not _already_noted(line, b - offset):
                local.append((a - offset, b - offset, kana))
            index += 1
        if line != shown or line in seen:
            result.pop(line, None)
            result.pop(shown, None)
        elif local:
            result[line] = local
        seen.update((line, shown))
        offset = end + 1
    return result


def annotate_explanation(question, text, line_record=None):
    """The explanation under a result: kana only where a known word is visibly Japanese (module text).

    Quoted option text ``「<option>」`` prefers the option's own spans from ``question_entry(question)["options"]``
    over single-kanji fallback entries in ``known_pairs``, so wrong-option quotes (e.g. 「母」/「一つ」/「行く」)
    keep their own contextual readings instead of the prompt/answer's reading.
    line_record: the caller's lookup of a whole line (line -> reading segments with offsets in that line, or
    None). Sentence records fill gaps. Only an exact reviewed reading can correct a borrowed
    reading at the same offsets, never the question's own positional reading or option.
    """
    if not isinstance(text, str) or not _KANJI.search(text):
        return text
    entry = question_entry(question) if isinstance(question, Mapping) else None
    options = entry["options"] if entry is not None else {}
    feedback = _feedback_lines(question, entry, text)
    pairs = known_pairs(question)
    chinese_options = frozenset()
    if isinstance(question, Mapping) and not answers_in_japanese(question):
        raw_opts = [question.get("answer"), *(question.get("choices") or ()), *(question.get("options") or ())]
        chinese_options = frozenset(
            opt.strip() for opt in raw_opts
            if isinstance(opt, str) and opt.strip() and not _KANA.search(opt)
        )
    lines = []
    for line in text.split("\n"):
        if not _KANJI.search(line):
            lines.append(line)
            continue
        # A Japanese sentence: no Chinese punctuation and at least one kana for every two kanji
        # (动词行く的学校在这里。 has kana too, but it is a Chinese sentence about a Japanese verb).
        japanese = (not _CHINESE_MARKS.search(line)
                    and 2 * len(_KANA.findall(line)) >= len(_KANJI.findall(line)) > 0)
        quoted, excluded = [], []
        # Older word feedback uses かな＝表記（Chinese answer）. Match the whole
        # option, including its own parentheses, before borrowing Japanese readings.
        if chinese_options and question.get("kind") == "vocab_meaning":
            gloss = re.fullmatch(r"[ぁ-ゖァ-ヺー]+＝[^（）]+（(.+)）", line)
            if gloss and gloss[1] in chinese_options:
                excluded.append(gloss.span(1))
        for match in _QUOTED.finditer(line):
            target = excluded if line[match.start() + 1:match.end() - 1] in chinese_options else quoted
            target.append(match.span())
        option_spans, option_quoted = [], []
        located = _sentence_readings(question, entry, line)
        if entry:
            for first, last in quoted:
                inner = line[first + 1:last - 1]
                dedicated = options.get(inner)
                if not dedicated:
                    if not located:
                        option_spans.extend((first + 1 + a, first + 1 + b, kana)
                                            for a, b, kana in _sentence_readings(question, entry, inner)
                                            if not _already_noted(line, first + 1 + b, kana))
                    continue
                option_quoted.append((first + 1, last - 1))
                for start, end, reading, _ in dedicated:
                    abs_start, abs_end = first + 1 + start, first + 1 + end
                    if 0 <= start < end <= len(inner) and not _already_noted(line, abs_end, reading):
                        option_spans.append((abs_start, abs_end, reading))

        located = located or feedback.get(line, ())
        reserved = option_quoted + excluded

        def allowed(start, end, line=line, japanese=japanese, quoted=quoted, reserved=reserved):
            if any(opt_start < end and start < opt_end for opt_start, opt_end in reserved):
                return False
            return (japanese or any(first < start and end < last for first, last in quoted)
                    or start > 0 and bool(_KANA.match(line[start - 1]))
                    or end < len(line) and bool(_KANA.match(line[end])))
        spans = _spans(line, pairs, allowed, tails=True, after_answer=True)
        segments = line_record(line) if callable(line_record) else None
        if segments:
            # A dictionary candidate alone must not displace a contextual reading.
            reviewed = [s for s in segments if s.get("review_status") != "pending" and (
                s.get("reading_source_id") == "curated-reading-reference"
                or s.get("reading_derivation") in {"exact_context_reference", "exact_context_correction"})]
            corrections = {(a, b): kana for a, b, kana in sentence_line_spans(line, reviewed)}
            spans = [(a, b, corrections.get((a, b), kana)) for a, b, kana in spans]
        spans = _prefer_located(line, spans, [span for span in located if allowed(*span[:2])])
        spans = _prefer_located(line, spans, option_spans)
        if isinstance(question, Mapping) and question.get("kind") == "vocab_meaning":
            mark = marked_feedback(question, _lesson(question.get("target_id")), line)
            if mark:
                spans = _prefer_located(line, spans, mark)
        if segments:
            spans = sorted([*spans, *(added for added in sentence_line_spans(line, segments)
                                      if not any(start < added[1] and added[0] < end for start, end, _ in spans)
                                      and not any(a < added[1] and added[0] < b for a, b in reserved))])
        spans = _merge_affix_spans(line, spans)
        spans = [(a, b, kana) for a, b, kana in spans if not _has_full_reading(line, b, kana)]
        lines.append(inline_kana(line, spans) if spans else line)
    return "\n".join(lines)


def stimulus(question):
    """The Japanese the question was about, for a result page that would otherwise not show it.

    A Japanese prompt sentence, completed with the answer where it has exactly one gap; for a
    listening comprehension question, the played Japanese sentence (audio_text); for a heard
    expression, the matching dialogue including its original speakers; else, for a
    word question, the word itself. None for targeted_correction (whose prompt is intentionally
    ungrammatical), for a Chinese prompt of a rule question, and when the question has no target lesson.
    Plain text: the page annotates it like everything else.
    """
    if not isinstance(question, Mapping):
        return None
    if question.get("kind") == "targeted_correction":
        return None
    prompt, answer = question.get("prompt"), question.get("answer")
    if question.get("kind") == "grammar_audio_meaning":
        from .learning_questions import heard_expression_prompt
        return heard_expression_prompt(question)
    lesson = _lesson(question.get("target_id"))
    title = lesson.get("title") if lesson.get("family") == "word" else None
    entry = question_entry(question)
    located = entry["fields"].get("prompt") if entry is not None else None
    hidden = question.get("prompt_visible") is False or question.get("audio_only")
    if isinstance(prompt, str) and not hidden and (located is not None and located[0] == prompt or prompt == title):
        gaps = list(_GAP.finditer(prompt))
        if len(gaps) == 1 and isinstance(answer, str) and answer and "\n" not in answer:
            return prompt[:gaps[0].start()] + answer + prompt[gaps[0].end():]
        return prompt if not gaps else None
    audio = question.get("audio_text")
    if question.get("kind") == "listening_comprehension" and isinstance(audio, str) and audio.strip():
        return audio.strip()
    return title if isinstance(title, str) and title else None


def _echo_key(text: str) -> str:
    return _ECHO_WS.sub("", _NOTED.sub("", text))


def text_contains_echo(container, needle) -> bool:
    """Whether ``container`` already echoes ``needle``, ignoring whitespace style (such as ``\\n`` vs
    fullwidth space ``　`` between dialogue turns) and inline kana readings ``（かな）``."""
    if not isinstance(container, str) or not isinstance(needle, str) or not needle:
        return False
    if needle in container:
        return True
    key = _echo_key(needle)
    return bool(key) and key in _echo_key(container)


def _align_prompt_to_shown(prompt: str, shown_text: str):
    """Map character offsets in ``prompt`` onto a leading echoed sentence in ``shown_text``.

    Tolerates inline kana readings ``（かな）`` inserted into ``shown_text`` and whitespace-style
    differences (such as ``\\n`` vs fullwidth space ``　`` between dialogue turns). Returns
    ``(start_map, end_map)`` when ``shown_text`` starts with the entire prompt (ending at EOF or
    a newline), else None.
    """
    n, m = len(prompt), len(shown_text)
    if not n or not m:
        return None
    start_map = [0] * (n + 1)
    end_map = [0] * (n + 1)
    pi = si = 0
    while pi < n:
        if si >= m:
            return None
        if prompt[pi].isspace():
            if not shown_text[si].isspace():
                return None
            p_end = pi
            while p_end < n and prompt[p_end].isspace():
                p_end += 1
            s_end = si
            while s_end < m and shown_text[s_end].isspace():
                s_end += 1
            for k in range(pi, p_end):
                start_map[k] = si
                end_map[k + 1] = s_end
            pi, si = p_end, s_end
            continue
        if prompt[pi] != shown_text[si]:
            return None
        start_map[pi] = si
        pi += 1
        si += 1
        end_map[pi] = si
        noted = _NOTED.match(shown_text, si)
        if noted is not None and not _NOTED.match(prompt, pi):
            si = noted.end()
            end_map[pi] = si
    start_map[n] = si
    while si < m and shown_text[si] in " \t\u3000":
        si += 1
    if si < m and shown_text[si] != "\n":
        return None
    return start_map, end_map


def result_prompt_highlights(prompt, shown_text, target_spans):
    """Map proper sub-span ``target_spans`` of ``prompt`` onto a leading echoed sentence in ``shown_text``.

    Whole-prompt spans and blank markers are omitted so result pages emphasize only a specific
    focused phrase (such as a grammar expression or target word inside a sentence).
    """
    if not isinstance(prompt, str) or not isinstance(shown_text, str) or not prompt or not target_spans:
        return ()
    proper = []
    for span in target_spans:
        if not isinstance(span, Mapping):
            continue
        start, end, quote = span.get("start"), span.get("end"), span.get("quote")
        if (type(start) is not int or type(end) is not int or not isinstance(quote, str)
                or not 0 <= start < end <= len(prompt) or prompt[start:end] != quote):
            continue
        if start == 0 and end == len(prompt):
            continue
        if _GAP.fullmatch(quote):
            continue
        proper.append((start, end))
    if not proper:
        return ()
    mapped = _align_prompt_to_shown(prompt, shown_text)
    if mapped is None:
        return ()
    start_map, end_map = mapped
    highlights = []
    for start, end in proper:
        s, e = start_map[start], end_map[end]
        if 0 <= s < e <= len(shown_text):
            highlights.append({"start": s, "end": e, "quote": shown_text[s:e]})
    return tuple(highlights)

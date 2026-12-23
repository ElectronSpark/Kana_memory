"""Audit installed teaching material against actual answer audio and example ruby, offline."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))

DIGITS = "〇一二三四五六七八九"
NUMBER_WORDS = set(DIGITS + "零十百千万") | {c + "つ" for c in DIGITS} | {"一人", "二人", "一時", "十分", "半日"}


def written(n):
    if n < 10:
        return DIGITS[n]
    for unit, power in (("万", 10000), ("千", 1000), ("百", 100), ("十", 10)):
        a, b = divmod(n, power)
        if a:
            head = DIGITS[a] if a > 1 or power == 10000 else ""
            return head + unit + (written(b) if b else "")


def reading_between(text, segments, start, end):
    """A fragment of a compound cannot be checked against an isolated word."""
    pos = start
    result = ""
    for a, b, kana in segments:
        if a >= end:
            break
        if b <= start:
            continue
        if a < pos or b > end:
            return ""
        result += text[pos:a] + kana
        pos = b
    result += text[pos:end]
    return result if re.fullmatch("[ぁ-ゖー]+", result) else ""


def inspect_examples(items, counts, issues):
    from kanamemory.content_pack import side_file_path
    from kanamemory.example_catalogue import bundled_example_pack
    from kanamemory.number_drill.readings import quantities
    from kanamemory.sentence_annotations import sentence_annotation_plan
    from kanamemory.sentence_annotation_ui import _display_plan
    from kanamemory.reading_alignment import example_speech

    allowed = defaultdict(set)
    for term in quantities():
        if term.unit != "time":
            word = term.written.replace(str(term.value), written(term.value))
            if len(word) > 1:
                allowed[word].update(term.readings)
    # This spelling can also mean "sufficient". The sense needs a contextual review.
    allowed["十分"].add("じゅうぶん")
    numbers = "[" + DIGITS + "零十百千万]"
    regex = re.compile("(?<!" + numbers + ")(?:" + "|".join(
        map(re.escape, sorted(allowed, key=len, reverse=True))) + ")(?!" + numbers + ")")
    bundle = bundled_example_pack(items, copies=False)
    sentences = {}
    targets = {}
    for row in bundle["examples"]:
        text = row["text"]
        targets[row["id"]] = text
        if text in sentences:
            continue
        source = sentence_annotation_plan(text)
        plan = _display_plan(text, source, {"furigana": True})
        segments = [(z["start"], z["end"], z["reading"]) for z in plan["segments"] if z.get("reading")]
        sentences[text] = segments
        counts["examples"] += 1
        for part in source["segments"]:
            if part.get("speak_reading"):
                counts["reviewed_speech"] += 1
                if part["reading"] not in example_speech(text, source):
                    issues.append(("speech", text, part["reading"]))
        for match in regex.finditer(text):
            sound = reading_between(text, segments, *match.span())
            if sound:
                counts["counters"] += 1
                if sound not in allowed[match[0]]:
                    issues.append(("counter", text, match[0], sound))
    for row in bundle["references"]:
        word = items.get(row["target_id"])
        if not word or word["family"] != "word":
            continue
        text = targets[row["example_id"]]
        for span in row["spans"]:
            if span["quote"] != word["title"] or not re.search("[一-鿿]", word["title"]):
                continue
            reading = reading_between(text, sentences[text], span["start"], span["end"])
            if reading and reading != word["reading"]:
                if word["title"] == "足" and reading == "ぞく" and text[:span["start"]].endswith("何"):
                    counts["rendaku"] += 1
                else:
                    issues.append(("review homograph", text, word["title"], reading, word["reading"]))
    cards = json.loads(Path(side_file_path("card_quote_readings.json")).read_bytes())["items"]
    for cid, fields in cards.items():
        for field, quotes in fields.items():
            for text, spans in quotes.items():
                for a, b, kana, *_ in spans:
                    word = text[a:b]
                    if word in allowed and kana not in allowed[word]:
                        issues.append(("card counter", cid, field, word, kana))
                    if field.startswith("blocks.") and text in sentences:
                        reading = reading_between(text, sentences[text], a, b)
                        if reading:
                            counts["card_pairs"] += 1
                            if kana != reading:
                                issues.append(("card", cid, field, text, kana, reading))


def inspect_questions(items, counts, issues):
    from kanamemory import learning_questions as q
    from kanamemory.answer_playback import answer_playback
    from kanamemory.answer_policy.source import policy_for
    from kanamemory.question_support import course_answer_audio_text
    from kanamemory.reading_alignment import gap_reading
    from kanamemory.sentence_annotations import sentence_annotation_plan
    from kanamemory.structured_lessons import lesson_view

    for key, item in items.items():
        if item["family"] != "word":
            continue
        number = item["title"] in NUMBER_WORDS
        kinds = None if number else {"vocab_reading", "vocab_meaning"}
        tasks = q._template_view(item, kinds=kinds, copy_templates=False)
        if not tasks:
            continue
        retired = q.retired_practice_variants(item, tasks)
        for kind, rows in tasks.items():
            for n, raw in enumerate(rows):
                if (kind, n) in retired:
                    continue
                spans = raw.get("practice", {}).get("target_spans") or []
                quote = spans[0]["quote"] if len(spans) == 1 else ""
                explicit = kind == "vocab_meaning" and quote in (item.get("accepted_readings") or ())
                if not number and kind != "vocab_reading" and not explicit:
                    continue
                x = q.build_learning_question(key, kind, variant=n, item=item, templates=tasks)
                counts["tasks"] += 1
                counts["numeric_tasks"] += int(number)
                voice = course_answer_audio_text(x, lookup_item=lambda _, current=item: current)
                playback = answer_playback(x, voice)
                if explicit and quote != playback.keyword:
                    issues.append(("explicit", key, n, quote, playback.keyword))
                if number and kind in ("vocab_usage", "vocab_context_choice"):
                    reading = gap_reading(x, x["answer"])
                    if reading:
                        counts["gap_readings"] += 1
                        # A single character can be the voiced middle of a larger quantity.
                        prompt = x["prompt"]
                        start = prompt.find("（　）")
                        if start >= 0 and prompt.count("（　）") == 1:
                            sentence = prompt.replace("（　）", x["answer"])
                            source = sentence_annotation_plan(sentence)
                            # Dictionary fallback can suggest a compound but cannot establish its boundary.
                            parts = source["segments"] if source["status"] == "precomputed" else ()
                            for part in parts:
                                if (part["start"] <= start and start + len(x["answer"]) <= part["end"]
                                        and part["surface"] != x["answer"] and part.get("reading")
                                        and re.fullmatch("[一二三四五六七八九十百千万]+[人日円]", part["surface"])):
                                    reading = part["reading"]
                                    counts["whole_quantities"] += 1
                        if playback.keyword != reading:
                            issues.append(("gap", key, n, reading, playback.keyword))
                if kind != "vocab_reading":
                    continue
                for form in policy_for(x).accepted:
                    if form == x["answer"] or not re.fullmatch("[ぁ-ゖー]+", form):
                        continue
                    grade = q.grade_learning_answer(x, form)
                    if grade["correct"] is not True:
                        issues.append(("grade", key, n, form))
                        continue
                    speech = answer_playback(x, voice, result={**grade, "answered_text": form})
                    counts["alternatives"] += 1
                    if form != speech.keyword:
                        issues.append(("alternate", key, n, form, speech.keyword))
                    if form not in str(lesson_view(item)):
                        issues.append(("not taught", key, n, form))


def main():
    from kanamemory.learning_content import learning_item_views
    items = {i["id"]: i for i in learning_item_views()}
    if not items:
        raise SystemExit("Set KANAMEMORY_LIBRARY_ROOT and KANAMEMORY_TEACHING_PACK to a full build.")
    counts, issues = Counter(), []
    inspect_questions(items, counts, issues)
    inspect_examples(items, counts, issues)
    print(json.dumps(dict(counts=counts, review=issues), indent=2, ensure_ascii=False))
    return int(bool(issues) or not counts["numeric_tasks"] or not counts["counters"])


if __name__ == "__main__":
    sys.exit(main())

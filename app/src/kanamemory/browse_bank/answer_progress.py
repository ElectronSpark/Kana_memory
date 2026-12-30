"""Derive progress from supplied answer events, without a store or catalogue.

The caller supplies chronological rows, the study-day boundary and a single
cut-off time. Reading receipts are matched by event identity, never proximity.
"""
from __future__ import annotations

from datetime import datetime

import kanamemory.learning_questions as learning_questions
from ..learning_practice_policy import marked_word_form
from ..reading_reflection import REPORTS, valid_report
from .progress import (action_snapshot, record_action, record_kana_followup, record_kana_recovery,
                       record_text_followup, record_transfer, record_word_change, record_word_context, requested_again,
                       word_attempt)


def word_suggestion(row, report, stats, *, item=None):
    direction = row["ability"]
    if item and direction in ("understanding", "listening"):
        snapshot = action_snapshot(row)
        if "variant" in snapshot and not learning_questions.matches_current_word_template(item, snapshot):
            return "先看本课例句，再用当前题目复习。"
    if "after_spelling" in row.keys():
        return "选对了写法，再遮住读音，试着自己写出整个词的假名。"
    if (direction == "reading" or (direction == "use" and row["kind"] == "vocab_recall")) and row["outcome"] == "incorrect":
        if report == "forgot":
            return "先看一遍读音，遮住后再试着读。"
        if report == "confused":
            return "把记混的读音和本课读音各读一遍，找出不同的部分。"
    change = None if stats.get("partial") else stats.get("recent_change")
    if direction == "understanding" and not change:
        from ..question_presentation import context_meaning_prompt, kana_meaning_prompt
        snapshot = action_snapshot(row)
        prompt = kana_meaning_prompt(snapshot) or context_meaning_prompt(snapshot)
        if prompt and not snapshot.get("guided"):
            if prompt[1] == prompt[2]:
                return "先只看假名想本课词义，再用例句核对。"
            return "先读完整句，想好这个词在句中的意思，再对照选项。"
    if direction == "use":
        if row["kind"] == "vocab_recall":
            if row["outcome"] == "incorrect" and change == "same_recall":
                return "对照本课读音，只写不同的部分，再遮住读音回想整个词。"
            if change == "different_misses":
                return "先遮住读音，按拍回想整个词，再逐拍核对。"
            return "看词义回想读音，按拍读一遍，再核对假名。"
        if row["outcome"] == "incorrect" and change == "same_choice":
            return "找出错选项与正确写法不同的地方，遮住选项再想一遍。"
        if change == "different_misses":
            return "先读假名，回想本课例句里的写法，再看选项。"
        return "先看假名，在心里想好写法，再对照选项。"
    if row["outcome"] == "incorrect" and change in ("same_choice", "same_written", "different_misses"):
        if direction == "listening":
            return "先重听，跟读一次，再看选项。"
        if direction == "understanding":
            if change == "same_choice":
                return "把上次选的意思和本课词义放进例句，对照这两个意思。"
            return "先看本课例句，想想这个词在句子里的意思。"
        if change == "same_written":
            return "对照本课读音，先只写不同的部分，再写整个词。"
        return "把这个词分拍读一遍，再核对不同的部分。"
    if direction == "listening" and row["previewed"]:
        return "先听完整个词，试着跟读一遍再看选项。"
    return {
        "reading": "下次看到这个词，先在心里读一遍，再核对读音。",
        "understanding": "下次先想这个词的意思，再对照选项。",
        "listening": "下次先听完整个词，自己想一遍再看选项。",
    }[direction]


def reading_reports(receipts, now):
    """Tie optional self-reports to their source answer, never a nearby review of the same word."""
    found = {}
    for row in receipts:
        if "event_id" not in row.keys() or datetime.fromisoformat(row["occurred_at_utc"]) > now:
            continue
        snapshot = action_snapshot(row)
        report = snapshot.get("reading_self_report")
        if (snapshot.get("selection_reason") == "post_answer_reading_recheck"
                and valid_report(report)):
            found[row["event_id"]] = report
    return found


def formal_answer_progress(rows, study_day, now, *, rechecks=(), item=None):
    """Count per ability. A later same-day retry cannot stand in for a next-day first try."""
    today = study_day(now).toordinal()
    reports = reading_reports(rechecks, now)
    previous = {}
    kana_anchors = {}
    word_anchors = {}
    text_anchors = {}
    progress = {}
    for row in rows:
        instant = datetime.fromisoformat(row["occurred_at_utc"])
        if instant > now:
            continue
        day = study_day(instant).toordinal()
        stats = progress.setdefault(row["unit_id"], {
            "total": 0, "independent": 0, "correct": 0, "reveals": 0, "hints": 0,
            "first_correct": None, "next_day": None, "next_result": None, "after_reveal": None,
        })
        stats["total"] += 1
        revealed = row["outcome"] == "revealed"
        question = action_snapshot(row)
        guided = bool(question.get("guided"))
        result = action_snapshot(row, "result_json")
        presentation = result.get("presentation")
        translated = isinstance(presentation, dict) and presentation.get("translation_opened") is True
        independent = not revealed and not row["assisted"] and not guided and not translated
        correct = independent and row["outcome"] == "correct"
        again = correct and requested_again(row)
        raw_report = report = None
        if reports and "question_id" in row.keys() and row["question_id"]:
            from ..learning_evidence import recheck_event_id
            raw_report = reports.get(recheck_event_id(row["question_id"]))
            if (correct and question.get("kind") == "vocab_reading_choice"
                    and raw_report in ("guessed", "unsure")):
                report = REPORTS[raw_report]
                stats["uncertain"] = stats.get("uncertain", 0) + 1
        current = word_attempt(row, question, result, raw_report, independent)
        if (current and item and "variant" in question and question.get("practice")
                and (question.get("kind") in ("vocab_reading", "vocab_orthography")
                     or (question.get("kind") == "vocab_meaning" and marked_word_form(question)))
                and not learning_questions.matches_current_word_template(item, question)):
            # Keep the historical grade, but break comparisons at a retired marked form.
            current = None
        record_word_context(word_anchors, stats, question, row, current, item, day)
        record_kana_recovery(stats, question, row, current, result, item)
        record_kana_followup(kana_anchors, stats, question, row, current, day)
        record_word_change(previous.setdefault(row["unit_id"], {}), stats, question, current)
        record_action(stats, question, correct, day, independent=independent, row=row, item=item)
        record_transfer(stats, question, row, result, item)
        record_text_followup(text_anchors, stats, question, row, item, day, independent=independent)
        if stats["next_day"] == day and stats["next_result"] is None:
            if again:
                stats["next_again"] = True
            if report:
                stats["next_report"] = report
            stats["next_result"] = ("guided" if guided and not revealed else "correct" if correct
                                    else "incorrect" if independent else "assisted")
        if revealed:
            stats.pop("after_reveal_report", None)
            stats.pop("after_reveal_again", None)
            stats["reveals"] += 1
            stats["after_reveal"] = "pending"
        elif guided:
            stats["guided"] = stats.get("guided", 0) + 1
        elif translated and not row["assisted"]:
            stats["translations"] = stats.get("translations", 0) + 1
            stats["translated_correct"] = stats.get("translated_correct", 0) + int(row["outcome"] == "correct")
        elif not independent:
            stats["hints"] += 1
        else:
            stats["independent"] += 1
            if stats["after_reveal"] == "pending":
                stats["after_reveal"] = "correct" if correct else "incorrect"
                if again:
                    stats["after_reveal_again"] = True
                if report:
                    stats["after_reveal_report"] = report
            if correct:
                stats["correct"] += 1
                if stats["first_correct"] is None:
                    stats["first_correct"] = stats["total"]
                    if again:
                        stats["first_again"] = True
                    if report:
                        stats["first_report"] = report
                    stats["next_day"] = day + 1
    for unit in text_anchors:
        progress[unit]["text_pending"] = True
    for stats in progress.values():
        stats.pop("_meaning_target", None)
        deadline = stats.pop("next_day")
        if deadline is not None and stats["next_result"] is None:
            stats["next_result"] = "missed" if deadline < today else "pending"
    return progress

"""Read-only descriptions of the actions actually recorded, independent of scheduling."""
from __future__ import annotations

from datetime import datetime
import json
import re
import unicodedata

from ..learning_practice_policy import marked_word_form, practice_metadata_view, question_scaffold
from ..reading_reflection import REPORTS, valid_report
from ..study_lines import GRAMMAR, line_of
from .display import action_counts


def action_snapshot(row, field="snapshot_json"):
    if field not in row.keys():
        return {}
    try:
        question = json.loads(row[field] or "{}")
    except (ValueError, TypeError):
        return {}
    return question if isinstance(question, dict) else {}


def grammar_check_reason(row):
    """A specific last action, never a verdict on knowledge of the whole rule."""
    question = action_snapshot(row)
    result = action_snapshot(row, "result_json")
    if (question.get("target_id") != row["content_id"] or question.get("id") != row["question_id"]
            or question.get("revision") != row["revision"] or question.get("ability") != "understanding"
            or question.get("family") != "grammar" or question.get("kind") != "grammar_meaning"
            or question.get("guided") or question.get("day0_practice")
            or _action(question) != "选含义" or result.get("outcome") != row["outcome"]
            or result.get("initial_diagnostic") or result.get("diagnostic_needs_teaching")):
        return None
    if row["outcome"] == "revealed":
        return "上次语法选义 · 查看了答案"
    if row["outcome"] == "incorrect" and result.get("correct") is False:
        return "上次语法选义 · 未答对"
    if row["outcome"] == "correct" and result.get("correct") is True:
        if row["translated"]:
            return "上次语法选义 · 展开中文后答对"
        if row["assisted"]:
            return "上次语法选义 · 用提示后答对"
        if row["rating"] == 1:
            return "上次语法选义 · 再学一次"
    return None


def _listening_choice(row):
    """Report timing of the options, never assume a response without them."""
    presentation = action_snapshot(row, "result_json").get("presentation")
    if isinstance(presentation, dict) and presentation.get("audio_used") is True:
        before = presentation.get("options_before_audio")
        if before is True:
            return "提前看选项"
        if before is False:
            return "听完再看选项"
    return "听力选择"


def _action(question, row=None):
    kind, mode = question.get("kind"), question.get("input_mode")
    if mode == "choice":
        if kind == "vocab_reading_choice":
            return "选读音"
        if kind == "vocab_orthography":
            return "选写法"
        if kind == "grammar_meaning":
            from ..question_presentation import has_public_prompt
            from ..question_kinds.grammar_audio_meaning import tests_expression_reading
            if question.get("requires_audio") or question.get("audio_only") or question.get("audio_text"):
                return _listening_choice(row) if row is not None else "听力选择"
            if tests_expression_reading(question):
                return "选读音" if has_public_prompt(question) else "选择"
            if not has_public_prompt(question):
                return "选择"
            if question.get("task") in ("", "这句话的意思是？"):
                from ..question_presentation import response_instruction
                if response_instruction(question)[0] == "选句意":
                    return "理解整句"
            meta = question.get("practice")
            if isinstance(meta, dict) and meta.get("reviewed") is True:
                family = meta.get("task_family")
                if family == "nuance_contrast":
                    from ..question_presentation import nuance_instruction
                    scope = nuance_instruction(question)
                    return scope[1] if scope else "辨用法差异"
                if isinstance(family, str):
                    return {
                        "information_extraction": "找信息",
                        "usage_judgment": "判断用法",
                        "tense_polarity_recognition": "辨时态与肯否",
                        "sentence_comprehension": "理解整句",
                    }.get(family, "选含义")
            return "选含义"
        if question.get("audio_text") or kind in ("vocab_audio_word", "vocab_audio_meaning", "grammar_audio_meaning"):
            return _listening_choice(row) if row is not None else "听力选择"
        if kind == "vocab_meaning":
            from ..question_presentation import kana_meaning_cue
            if kana_meaning_cue(question):
                word = question["practice"]["target_spans"][0]["quote"]
                return "假名单词选义" if question["prompt"] == word else "句中假名选义"
        return "选择"
    if mode in ("text", "typing", "free_text"):
        practice = practice_metadata_view(question)
        family = practice["task_family"] if practice else None
        if kind == "vocab_reading" or (kind == "vocab_recall" and family == "kana_reading_recall"):
            return "写读音" if question_scaffold(question) == "retrieval" else "补读音"
        if practice:
            if family in ("partial_segment_completion", "initial_mora_completion"):
                return "局部补全"
            action = "填空" if kind == "grammar_cloze" else "输入"
            return ("独立" if question_scaffold(question) == "retrieval" else "带线索") + action
        return "填空" if kind == "grammar_cloze" else "输入"
    if mode == "reorder":
        return "重排"
    if mode == "multi_cloze":
        return "多空"
    return None


def word_attempt(row, question, result, report, independent):
    """Transient comparison key only. Never put the learner's input in the view model."""
    kind = question.get("kind")
    target, expected = question.get("target_id"), question.get("answer")
    if (question.get("family") != "word" or question.get("guided")
            or not all(isinstance(s, str) and s.strip() for s in (target, expected))
            or kind not in ("vocab_reading", "vocab_reading_choice", "vocab_meaning",
                            "vocab_audio_meaning", "vocab_audio_word", "vocab_orthography", "vocab_recall")):
        return None
    mode = question.get("input_mode")
    if kind == "vocab_recall":
        from ..question_support import is_single_reading_recall
        if not is_single_reading_recall(question):
            return None
    elif kind == "vocab_reading":
        if mode not in ("text", "typing", "free_text") or question_scaffold(question) != "retrieval":
            return None
    elif mode != "choice":
        return None
    outcome = row["outcome"]
    if outcome not in ("correct", "incorrect", "revealed") or result.get("outcome") != outcome:
        return None
    presentation = result.get("presentation")
    if not isinstance(presentation, dict):
        return None
    if kind in ("vocab_audio_meaning", "vocab_audio_word"):
        before = presentation.get("options_before_audio")
        if presentation.get("audio_used") is not True or not isinstance(before, bool):
            return None
        independent = independent and not before
    if kind in ("vocab_reading", "vocab_reading_choice", "vocab_recall") and outcome == "incorrect":
        if report == "typo" or result.get("error_category") == "spelling" or result.get("reading_correct") is True:
            return None
    audio = question.get("audio_text") if kind in ("vocab_audio_meaning", "vocab_audio_word") else None
    key = target, kind, expected, question.get("revision"), audio, question.get("ability")
    if outcome == "revealed":
        return key, "revealed", None
    entered = result.get("answered_text")
    if not isinstance(entered, str) or not entered.strip():
        return None
    if mode == "choice":
        choices = question.get("choices")
        if not isinstance(choices, list) or entered not in choices or expected not in choices:
            return None
    if not independent:
        return key, "supported", None
    if outcome == "incorrect":
        return (key, "miss", entered) if entered != expected else None
    if kind == "vocab_reading_choice" and report in ("guessed", "unsure"):
        return key, "unsure", None
    if "rating" in row.keys() and row["rating"] == 1:
        return None
    return key, "correct", None


def recent_word_change(previous, current):
    if not previous or not current or previous[0] != current[0]:
        return None
    if previous[1] == current[1] == "miss":
        if previous[2] != current[2]:
            return "different_misses"
        if current[0][1] == "vocab_recall":
            return "same_recall"
        return "same_written" if current[0][1] == "vocab_reading" else "same_choice"
    if current[1] == "correct" and previous[1] in ("miss", "supported", "unsure", "revealed"):
        return "after_" + previous[1]
    return None


_WORD_OPERATIONS = {
    "use": {"vocab_recall": "假名回忆", "vocab_orthography": "选写法"},
    "reading": {"vocab_reading": "写读音", "vocab_reading_choice": "选读音"},
    "listening": {"vocab_audio_meaning": "听词选义", "vocab_audio_word": "听词选写法"},
}


def record_word_change(history, stats, question, current):
    """Keep typed recall distinct from selection even when they share a schedule."""
    stats.pop("recent_change", None)
    stats.pop("change_operation", None)
    previous = history.get("last")
    change = recent_word_change(previous, current)
    ability, kind = question.get("ability"), question.get("kind")
    operations = _WORD_OPERATIONS.get(ability) if isinstance(ability, str) else None
    scope = question.get("target_id"), question.get("revision"), ability
    if not current or not operations or not scope[1] or kind not in operations:
        history.clear()
    else:
        if scope != history.get("scope"):
            history.clear()
            history["scope"] = scope
        if previous and previous[0][1] != kind:
            change = recent_word_change(history.get(kind), current)
            if change:
                stats["change_operation"] = operations[kind]
        history[kind] = current
    history["last"] = current
    if change:
        stats["recent_change"] = change


def record_word_context(anchors, stats, question, row, current, item):
    """Compare adjacent retained attempts after success. Never infer that a sentence is new."""
    unit = row["unit_id"]
    previous = anchors.pop(unit, None)
    if (not current or current[1] not in ("correct", "miss")
            or not isinstance(item, dict) or item.get("family") != "word"
            or question.get("target_id") != item.get("id") or not question.get("revision")
            or question["revision"] != item.get("revision") or item.get("personal_reading") or item.get("ai_generated")
            or not question.get("id") or "question_id" not in row.keys() or row["question_id"] != question["id"]
            or "rating" not in row.keys() or type(row["rating"]) is not int or row["rating"] not in (1, 2, 3, 4)):
        return
    kind = question.get("kind")
    if (kind, question.get("ability")) not in (("vocab_reading", "reading"), ("vocab_orthography", "use")):
        return
    form = marked_word_form(question)
    if not form:
        return
    correct = current[1] == "correct"
    if correct:
        anchors[unit] = (form, question["id"])
    if previous and previous[0][0] == form[0] and previous[1] != question["id"]:
        label = "写读音" if kind == "vocab_reading" else "选写法"
        counts = stats.setdefault("word_context", {}).setdefault(label, {})
        _count(counts, "原句" if previous[0][1] == form[1] else "换句", correct)


def record_kana_recovery(stats, question, row, current, result, item):
    """Report the most recent targeted retry, independent of later ordinary reviews."""
    if question.get("selection_reason") != "kana_recovery":
        return
    from ..question_support import is_single_reading_recall
    stats.pop("kana_recovery", None)
    if (not is_single_reading_recall(question)
            or not question.get("id") or "question_id" not in row.keys() or row["question_id"] != question["id"]
            or not isinstance(item, dict) or question.get("target_id") != item.get("id")
            or not question.get("revision") or question["revision"] != item.get("revision")
            or item.get("reading") != question.get("answer") or item.get("personal_reading", {}).get("pending")
            or not isinstance(result.get("presentation"), dict) or row["outcome"] != result.get("outcome")):
        return
    if current:
        value = {"correct": "无提示答对", "miss": "未答对", "revealed": "看了答案", "supported": "用过提示"}
        stats["kana_recovery"] = value.get(current[1])
    elif (row["outcome"] == "incorrect" and result.get("reading_correct") is True
          and result.get("spelling_correct") is False and result.get("error_category") == "spelling"
          and not row["assisted"] and not result["presentation"].get("translation_opened")):
        stats["kana_recovery"] = "读音对应，写法待核对"
    elif row["outcome"] == "correct" and row["rating"] == 1 and not row["assisted"]:
        stats["kana_recovery"] = "答对后选了再学一次"


def record_kana_followup(anchors, stats, question, row, current, day):
    """First later attempt at the same kana target, irrespective of other tasks in use."""
    if question.get("kind") != "vocab_recall" or "kana_revisit" in stats:
        return
    meta = question.get("practice")
    if not isinstance(meta, dict) or meta.get("task_family") != "kana_reading_recall":
        return
    unit = row["unit_id"]
    anchor = anchors.get(unit)
    if not anchor:
        if current and current[1] == "correct":
            anchors[unit] = day, current[0]
        return
    followup = stats.get("kana_followup")
    if "kana_followup" in stats and (not followup or followup[1] == "无提示答对"):
        return
    after = anchor[0] + (followup[0] if followup else 0)
    if day <= after:
        return
    field = "kana_revisit" if followup else "kana_followup"
    if not current or current[0] != anchor[1]:
        # Do not let a retry replace a first attempt we cannot interpret.
        stats[field] = None
        return
    result = {"revealed": "已看答案", "supported": "用过提示", "correct": "无提示答对", "miss": "未答对"}
    stats[field] = day - after, result[current[1]]


def _count(actions, label, correct):
    hits, attempts = actions.get(label, (0, 0))
    actions[label] = hits + int(correct), attempts + 1


def _record_meaning(stats, question, label, day, result, item):
    """The first switch and the first later revisit of that form each count once."""
    anchor = stats.get("meaning_anchor")
    word = question["practice"]["target_spans"][0]["quote"]
    if item and word != item.get("reading") and word != question["prompt"]:
        from ..learning_questions import matches_current_meaning
        if matches_current_meaning(item, question):
            word = item["reading"]
    identity = question.get("target_id"), question.get("revision"), word
    if not anchor:
        if result == "独立答对":
            stats["meaning_anchor"] = day, label
            stats["_meaning_target"] = identity
        return
    if day <= anchor[0] or label == anchor[1]:
        return
    switched = stats.get("meaning_followup")
    if "meaning_followup" not in stats:
        stats["meaning_followup"] = (day - anchor[0], label, result) if identity == stats["_meaning_target"] else None
    elif switched and switched[2] != "独立答对" and "meaning_revisit" not in stats:
        gap = day - anchor[0] - switched[0]
        if gap > 0:
            stats["meaning_revisit"] = (gap, result) if identity == stats["_meaning_target"] else None


def _record_judgment_difference(stats, question, row):
    """Compare only the saved choice labels, without regrading with today's content."""
    from ..question_presentation import usage_judgment_cue
    if not usage_judgment_cue(question) or question.get("strict") is not True or question.get("family") != "grammar":
        return
    result = action_snapshot(row, "result_json")
    entered, expected = result.get("answered_text"), question.get("answer")
    if (result.get("outcome") != "incorrect" or result.get("correct") is not False
            or not isinstance(result.get("presentation"), dict) or result.get("initial_diagnostic")
            or result.get("assisted") or result.get("revealed") or result.get("diagnostic_needs_teaching")
            or entered == expected or entered not in question["choices"] or expected not in question["choices"]):
        return
    before, _, reason = entered.partition("，")
    after, _, standard = expected.partition("，")
    if before == after and reason.strip() == standard.strip():
        return
    field = "same_verdict" if before == after else "other_verdict"
    stats[field] = stats.get(field, 0) + 1


def record_action(stats, question, correct, day, *, independent, row, item=None):
    label = _action(question, row)
    if label in ("假名单词选义", "句中假名选义"):
        result = ("已看答案" if row["outcome"] == "revealed" else "跟练" if question.get("guided")
                  else "用过提示" if not independent else "独立答对" if correct else "未答对")
        _record_meaning(stats, question, label, day, result, item)
    if label in ("选读音", "写读音", "补读音"):
        result = ("已看答案" if row["outcome"] == "revealed" else "跟练" if question.get("guided")
                  else "用过提示" if not independent else "答对" if correct else "未答对")
        stats.setdefault("reading_days", {}).setdefault(day, (label, result))
    if not label or not question.get("kind"):
        stats["unknown_action"] = True
        return
    if independent:
        if label == "判断用法" and row["outcome"] == "incorrect":
            _record_judgment_difference(stats, question, row)
        if label == "听完再看选项":
            from ..listening_replies import KINDS, report
            presentation = action_snapshot(row, "result_json").get("presentation")
            if question["kind"] in KINDS and report(presentation):
                stats["built_in_cues"] = True
                label = "短答后选择"
                _count(stats.setdefault("reply_choices", {}), presentation["reply_before_choices"], correct)
            elif question["kind"] in KINDS and presentation.get("reply_prompt_seen") is True:
                stats["built_in_cues"] = True
                label = "看过短答提问后选择"
        _count(stats.setdefault("actions", {}), label, correct)
        if (question.get("input_mode") in ("text", "typing", "free_text")
                and question_scaffold(question) == "cued"):
            stats["built_in_cues"] = True
    if label != "选含义":
        return
    # Identify prompts by the displayed Japanese, not punctuation, spacing or distractors.
    prompt = question.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        stats["unknown_action"] = True
        return
    key = "".join(c for c in unicodedata.normalize("NFKC", prompt) if c.isalnum())
    if not re.search("[ぁ-ゖァ-ヺ]", key):
        return
    # Even an answer with support consumes this prompt's first observed attempt.
    outcome = ("correct" if correct else "incorrect") if independent else "assisted"
    first = stats.setdefault("first_meaning", {}).setdefault(key, (day, outcome))
    if first[1] != "correct":
        # A retry on the original day cannot establish later recall. Nor can
        # the same sentence used for a different expression or meaning.
        returns = stats.setdefault("meaning_returns", {})
        if key not in returns:
            returns[key] = (_meaning_target(question), None)
        elif day > first[0] and returns[key][1] is None:
            target, _ = returns[key]
            same = target is not None and target == _meaning_target(question)
            returns[key] = (target, outcome if same else "unknown")
    if outcome == "correct":
        stats.setdefault("recognized", set()).add(key)
        stats.setdefault("recognition_days", set()).add(day)


def _meaning_target(question):
    prompt, task, answer = question.get("prompt"), question.get("task"), question.get("answer")
    if not isinstance(task, str) or not isinstance(answer, str) or not answer.strip():
        return None
    meta = question.get("practice")
    if not isinstance(meta, dict) or meta.get("reviewed") is not True:
        return None
    spans = meta.get("target_spans")
    if isinstance(spans, list) and len(spans) == 2:
        from ..question_presentation import grammar_context_focus, question_presentation
        if not grammar_context_focus(question, question_presentation(question)):
            return None
        return tuple((s["quote"], sum(c.isalnum() for c in unicodedata.normalize("NFKC", prompt[:s["start"]])))
                     for s in spans), task, answer
    if not isinstance(spans, list) or len(spans) != 1 or not isinstance(spans[0], dict):
        return None
    span = spans[0]
    start, end = span.get("start"), span.get("end")
    if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(prompt)
            or prompt[start:end] != span.get("quote")):
        return None
    offset = sum(c.isalnum() for c in unicodedata.normalize("NFKC", prompt[:start]))
    return span["quote"], offset, task, answer


def _later_prompts(units, days):
    """A different text in this lesson's formal meaning questions, not an unseen-sentence claim."""
    if not days:
        return ()
    first = {}
    returns = {}
    repeated = set()
    incomplete = False
    for unit in units:
        if not unit:
            continue
        stats = unit.get("answer_progress") or {}
        if stats.get("partial") or stats.get("unknown_action") or (not stats and unit.get("review_count")):
            incomplete = True
        for key, attempt in stats.get("first_meaning", {}).items():
            if key in first:
                repeated.add(key)
            if key not in first or attempt[0] < first[key][0]:
                first[key] = attempt
        returns.update(stats.get("meaning_returns", {}))
    start = min(days)
    later = [outcome for day, outcome in first.values() if day > start]
    if incomplete:
        return ("跨日换句 · 题面记录不全，暂不统计首答",) if later or len(days) > 1 else ()
    if not later:
        return ("跨日换句 · 暂无换句记录",) if len(days) > 1 else ()
    text = f"跨日换句 · 本课选义 {len(later)} 句，无提示首答对 {later.count('correct')} 句"
    if supported := later.count("assisted"):
        text += f"，借助提示或答案 {supported} 句"
    revisits = [outcome for key, (_, outcome) in returns.items()
                if key not in repeated and key in first and first[key][0] > start
                and outcome in ("correct", "incorrect", "assisted")]
    if revisits:
        return text, (f"换句时没能独立答对的句子中，{len(revisits)} 句在另一天复查，"
                      f"{revisits.count('correct')} 句首次复查就无提示答对。")
    return (text,)


def _reading_after_report(item, latest, study_day):
    if latest is None or study_day is None:
        return ()
    instant, report = latest
    then = study_day(instant).toordinal()
    records = []
    for unit in item.get("units") or ():
        if not unit or unit.get("ability") != "reading":
            continue
        stats = unit.get("answer_progress") or {}
        if stats.get("unknown_action") or stats.get("partial") or (not stats and unit.get("review_count")):
            return ("读音复查 · 题面记录不全，暂不统计跨日首答",)
        records.extend((d, label, result) for d, (label, result) in stats.get("reading_days", {}).items()
                       if d > then)
    title = f"最近自评「{REPORTS[report]}」后"
    if not records:
        return (f"{title} · 暂无跨日正式读音题记录",)
    day, label, result = min(records)
    when = "次日" if day == then + 1 else f"{day - then} 天后"
    return (f"{title} · {when}首道正式读音题 · {label} · {result}",)


def _grammar_guide(item):
    """Only a saved verdict belongs here. Finishing or skipping the guide is not an answer."""
    checkpoint = item.get("checkpoint") or {}
    shown = "规则讲解 · 已展示" if checkpoint.get("instruction_exposed_at_utc") else "规则讲解 · 暂无展示记录"
    q = checkpoint.get("guide_question")
    correct, answer = checkpoint.get("guide_correct"), checkpoint.get("guide_answer")
    if (not isinstance(q, dict) or not item.get("id") or q.get("target_id") != item["id"]
            or q.get("family") != "grammar" or _action(q) != "选含义"
            or type(correct) is not bool or not isinstance(answer, str) or not answer.strip()
            or not isinstance(q.get("choices"), (list, tuple)) or answer not in q["choices"]
            or not isinstance(q.get("prompt"), str) or not q["prompt"].strip()):
        return shown
    return shown + (" · 引导选义答对" if correct else " · 引导选义未答对")


def lesson_progress(item, rechecks, now, *, study_day=None):
    if line_of(item.get("family"), item.get("domain")) == GRAMMAR:
        prompts = set()
        days = set()
        for unit in item.get("units") or ():
            if not unit:
                continue
            stats = unit.get("answer_progress") or {}
            prompts.update(stats.get("recognized", ()))
            days.update(stats.get("recognition_days", ()))
        recognition = "辨认含义 · 暂无独立答对记录"
        if prompts:
            recognition = f"辨认含义 · 无提示答对过 {len(prompts)} 种日文题干"
            if len(days) > 1:
                recognition += f"（共 {len(days)} 天）"
        return (
            _grammar_guide(item),
            recognition,
            *_later_prompts(item.get("units") or (), days),
        )
    actions, unknown = {}, 0
    reports = {}
    latest = None
    for row in rechecks:
        instant = datetime.fromisoformat(row["occurred_at_utc"])
        if instant > now:
            continue
        snapshot = action_snapshot(row)
        question = snapshot.get("assessment_question")
        if (snapshot.get("selection_reason") != "post_answer_reading_recheck"
                or not isinstance(question, dict) or question.get("target_id") != item["id"]):
            continue
        label = _action(question)
        if label not in ("选读音", "写读音", "补读音"):
            continue
        report = snapshot.get("reading_self_report")
        if valid_report(report):
            reports[report] = reports.get(report, 0) + 1
            if latest is None or latest[0] < instant:
                latest = (instant, report)
        if row["outcome"] == "unresolved":
            unknown += 1
        else:
            _count(actions, label, row["outcome"] == "correct")
    parts = [part for part in (action_counts(actions), f"未判定 {unknown} 次" if unknown else "") if part]
    lines = ("读音短练（不计评分） · " + " · ".join(parts),) if parts else ()
    if reports:
        lines += ("原题自评 · " + " · ".join(f"{title} {reports[key]} 次"
                                         for key, title in REPORTS.items() if key in reports),)
    return lines + _reading_after_report(item, latest, study_day)

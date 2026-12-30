"""Read-only descriptions of the actions actually recorded, independent of scheduling."""
from __future__ import annotations

from datetime import datetime
import json
import re
import unicodedata

from ..learning_practice_policy import marked_word_form, practice_metadata_view, question_scaffold, reading_view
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


def _consistent_selection(question, result):
    """Keep older outcome-only records, but reject an explicit conflicting choice."""
    if result.get("outcome") == "revealed":
        return result.get("correct") is not True
    if result.get("revealed"):
        return False
    if "answered_text" not in result:
        return True
    selected = result["answered_text"]
    choices = question.get("choices")
    return (isinstance(selected, str) and isinstance(choices, list) and selected in choices
            and result.get("correct") is (selected == question.get("answer")))


def grammar_check_reason(row, *, fact=False):
    """A specific last action, never a verdict on knowledge of the whole rule."""
    question = action_snapshot(row)
    result = action_snapshot(row, "result_json")
    if (not row["content_id"] or not row["question_id"] or not row["revision"]
            or question.get("target_id") != row["content_id"] or question.get("id") != row["question_id"]
            or question.get("revision") != row["revision"] or question.get("ability") != "understanding"
            or question.get("family") != "grammar" or question.get("kind") != "grammar_meaning"
            or question.get("guided") or question.get("day0_practice")
            or _action(question) != ("找信息" if fact else "选含义") or result.get("outcome") != row["outcome"]
            or not _consistent_selection(question, result)
            or result.get("initial_diagnostic") or result.get("diagnostic_needs_teaching")):
        return None
    if fact:
        view = result.get("presentation") or {}
        if (row["outcome"] == "incorrect" and result.get("correct") is False and not row["assisted"]
                and isinstance(view, dict) and not view.get("translation_opened")
                and not question.get("ai_generated") and not question.get("personal_rubric")
                and not row["translated"] and not result.get("assisted") and "answered_text" in result):
            return "上次找原文细节 · 未答对"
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
        if type(row["rating"]) is int and row["rating"] == 1:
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
    if mode in ("pitch_identify", "pitch_fill"):
        return _pitch_action(question)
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
        if kind in ("grammar_cloze", "vocab_usage", "vocab_context_choice"):
            from ..question_presentation import choice_gap_parts
            if choice_gap_parts(question):
                return "选填空"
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
        if kind == "grammar_reorder" and _recorded_blocks(question):
            from ..question_presentation import reorder_scope
            from ..word_blocks import reorder_cue_index
            if scope := reorder_scope(question):
                return scope[1]
            if reorder_cue_index(question) is not None:
                return "重排（已给句首）"
        return "重排"
    if mode == "multi_cloze":
        count = _recorded_gap_count(question)
        return f"选填（{count} 处）" if count else "多空"
    return None


def history_attempt_details(rows, queries, now):
    """Describe submitted controls and confirmed earlier presentations, never infer novelty."""
    from ..records.service import course_history_question

    attempts, owners = [], set()
    for row in rows:
        if row["retracted"]:
            continue
        q = course_history_question(row)
        if (not q or not isinstance(q.get("revision"), str) or not q["revision"]
                or not isinstance(q.get("kind"), str) or not isinstance(q.get("input_mode"), str)):
            continue
        owner = (row["question_id"], row["content_id"], q["revision"])
        if (q.get("family") == "word" and q["kind"] in ("vocab_reading", "vocab_reading_choice", "vocab_recall")
                and row["role"] == "primary" and not row["assisted"] and not row["translated"]
                and row["outcome"] in ("correct", "incorrect")):
            owners.add(owner)
        attempts.append((row, q, owner))
    reports = queries.reading_reports(owners, now) if owners else {}
    repeated = queries.repeated_course_attempts(owner[0] for _, _, owner in attempts)
    details = {}
    for row, q, owner in attempts:
        view = action_snapshot(row, "presentation_json")
        audio = q.get("audio_text") or q.get("requires_audio") or q.get("audio_only")
        if audio and q.get("input_mode") == "choice":
            action = "听后选择" if (view.get("audio_used") is True
                                   and view.get("options_before_audio") is False
                                   and row["choice_preview"] == "false") else "选择"
        else:
            action = _action(q)
        if not action:
            continue
        # 'retrieval' describes a template. A hint, replay or missing provenance
        # on this attempt must never become a claim of independent recall.
        parts = [action.removeprefix("独立")]
        if not audio and view.get("audio_used") is True:
            parts.append("播放过读音")
        if q.get("guided"):
            parts.append("跟练")
        presented = (q.get("audio_text") and view.get("audio_used") is True if audio else
                     q.get("prompt") and q.get("prompt_visible") is not False and not q.get("has_hidden_transcript"))
        if presented:
            if row["question_id"] in repeated:
                parts.append("听过同一段" if audio else "此前做过同一题干")
            elif q.get("selection_reason") in ("later_day_word", "later_day_grammar"):
                parts.append("隔天换句练习")
        report = reports.get(owner)
        if valid_report(report) and (report in ("guessed", "unsure")) == (row["outcome"] == "correct"):
            parts.append("自评“" + REPORTS[report] + "”")
        details[row["question_id"]] = " · ".join(parts)
    return details


def _pitch_action(question):
    """Describe the stored controls without resolving an old exercise in today's registry."""
    from ..question_presentation import has_public_prompt
    spec = question.get("pitch_practice")
    kind = question.get("kind")
    if (kind not in ("pronunciation_rule", "pronunciation_application")
            or question.get("family") != "grammar" or question.get("domain") != "pronunciation"
            or question.get("ability") != ("understanding" if kind == "pronunciation_rule" else "application")
            or not has_public_prompt(question) or question.get("requires_audio") or question.get("optional_audio_text")
            or question.get("choices") or question.get("options")
            or not isinstance(spec, dict) or type(spec.get("version")) is not int):
        return None
    if spec["version"] == 1:
        from ..pitch_practice import validate_snapshot
        try:
            validate_snapshot(question)
        except ValueError:
            return None
        if question["input_mode"] == "pitch_identify":
            return "选拍数和调号"
        return "标高低和词界" if spec["allow_segmentation"] else "逐拍标高低"
    # Whole-utterance grading requires the original installed registry. Only
    # describe a matching public instruction and stimulus, never infer a score.
    prompt, task = question.get("prompt"), question.get("task")
    if (question["input_mode"] != "pitch_fill" or not isinstance(prompt, str)
            or not prompt or not isinstance(task, str)):
        return None
    if spec["version"] == 2 and spec.get("characters") == list(prompt):
        if spec.get("task_mode") == "pitch_segmentation" and task.endswith("\n标出各拍高低，并标记词语边界。"):
            return "标高低和词界"
        if spec.get("task_mode") == "pitch" and task.endswith("\n标出各拍高低。"):
            return "逐拍标高低"
    if (spec["version"] == 3 and spec.get("task_mode") == "source_alignment"
            and spec.get("text") == prompt and "\n参考读法：" in task
            and task.endswith("\n每词填拍，│确认并到下一词。")):
        return "逐词填拍"
    return None


def _recorded_gap_count(question):
    """Only name the visible controls of a complete, consistent stored question."""
    from ..multi_cloze import validate_snapshot
    from ..question_presentation import has_public_prompt
    if not has_public_prompt(question):
        return None
    try:
        validate_snapshot(question)
    except ValueError:
        return None
    return len(question["multi_cloze"]["slots"])


def _recorded_blocks(question):
    choices = question.get("choices")
    return (isinstance(choices, (list, tuple)) and len(choices) >= 2
            and all(isinstance(block, str) and block for block in choices))


def requested_again(row):
    """Only call for unaided correct answers. A miss or help forces a rating of one."""
    return "rating" in row.keys() and type(row["rating"]) is int and row["rating"] == 1


_AGAIN = "答对后选了再学一次"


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
        if (not isinstance(choices, list) or entered not in choices or expected not in choices
                or (entered == expected) != (outcome == "correct")):
            return None
    if "correct" in result and result["correct"] is not (outcome == "correct"):
        return None
    if result.get("assisted") or presentation.get("translation_opened"):
        independent = False
    if not independent:
        return key, "supported", None
    if outcome == "incorrect":
        return (key, "miss", entered) if entered != expected else None
    if kind == "vocab_reading_choice" and report in ("guessed", "unsure"):
        return key, "unsure", None
    if requested_again(row):
        return (key, "again", None) if kind == "vocab_recall" else None
    return key, "correct", None


def _reading_trial(row, report):
    if not row["current_evidence"] or row["assisted"]:
        return None
    q, result = action_snapshot(row), action_snapshot(row, "result_json")
    view = result.get("presentation")
    correct = row["outcome"] == "correct"
    if (q.get("kind") not in ("vocab_reading", "vocab_reading_choice") or q.get("ability") != "reading"
            or q.get("strict") is not True or q.get("day0_practice") or q.get("requires_audio")
            or q.get("id") != row["question_id"] or q.get("target_id") != row["content_id"]
            or not q.get("revision") or q["revision"] != row["revision"]
            or result.get("correct") is not correct or result.get("revealed") or result.get("assisted")
            or result.get("initial_diagnostic") or result.get("diagnostic_needs_teaching")
            or not isinstance(view, dict) or view.get("translation_opened") or view.get("audio_used")
            or row["rating"] not in ((2, 3, 4) if correct else (1,))):
        return None
    attempt = word_attempt(row, q, result, report, True)
    if not attempt or attempt[1] not in ("miss", "correct"):
        return None
    return q["answer"], "写" if q["kind"] == "vocab_reading" else "选", correct


def reading_hint(row, answer):
    """Hints contain only the current standard. Never pass historical input to the page."""
    from ..pitch_accent import morae
    from ..course_line.reading_recheck import ReadingRecheck

    parts = morae(answer)
    if not 2 <= len(parts) <= 12 or "".join(parts) != answer:
        return None
    fallback = f"{parts[0]}（　）" if len(parts) >= 3 else ""
    if row["outcome"] != "incorrect" or row["kind"] not in ("vocab_reading_choice", "vocab_reading"):
        return len(parts), fallback
    trial = _reading_trial(row, None)
    if not trial or trial[0] != answer or trial[2]:
        return len(parts), fallback
    q = action_snapshot(row)
    result = action_snapshot(row, "result_json")
    if q["kind"] == "vocab_reading" and result.get("error_category") != "reading":
        return len(parts), fallback
    check = ReadingRecheck(q["id"], q["id"], "", q, answered=result["answered_text"],
                           correct=False, error_category=result.get("error_category"))
    contrast = check.contrast
    if contrast and contrast.prompt != "（　）" and contrast.prompt.replace("（　）", contrast.answer) == answer:
        return len(parts), contrast.prompt
    return len(parts), fallback


def reading_week(rows, study_day, now):
    return reading_window(rows, study_day, now)[0]


def _recorded_reading(row):
    """Return the recorded formal reading question, including helped and revealed attempts."""
    if "recorded_attempt" not in row.keys() or not row["recorded_attempt"]:
        return
    q, result = action_snapshot(row), action_snapshot(row, "result_json")
    kind = q.get("kind")
    if (kind not in ("vocab_reading", "vocab_reading_choice") or q.get("ability") != "reading"
            or q.get("family") != "word" or q.get("strict") is not True or q.get("guided")
            or q.get("requires_audio") or q.get("day0_practice") or result.get("initial_diagnostic")
            or result.get("diagnostic_needs_teaching") or result.get("outcome") != row["outcome"]
            or row["outcome"] not in ("correct", "incorrect", "revealed")
            or q.get("id") != row["question_id"] or q.get("target_id") != row["content_id"]
            or not q.get("revision") or q["revision"] != row["revision"]
            or not isinstance(q.get("answer"), str) or not q["answer"].strip()):
        return
    return q


def _track_reading_cost(costs, row, trial):
    """Count formal exposures, including help. Only the strict trial can end a run."""
    q = _recorded_reading(row)
    if q is None:
        return
    kind = q["kind"]
    lane = "写读音" if kind == "vocab_reading" else "选读音"
    runs = costs.setdefault(lane, {})
    expected, outcomes = runs.setdefault(row["content_id"], (q["answer"], []))
    if expected != q["answer"]:
        # A changed target within one revision must not give a spurious recovery.
        runs[row["content_id"]] = (None, [])
        return
    if trial:
        outcomes.append("independent" if trial[2] else "miss")
    else:
        outcomes.append("reveal" if row["outcome"] == "revealed" else "other")


def _reading_cost_lines(costs):
    lines = []
    for lane in ("写读音", "选读音"):
        runs = [run for _, run in costs.get(lane, {}).values() if run]
        if not runs:
            continue

        def summary(batch):
            hits = [run.index("independent") + 1 for run in batch if "independent" in run]
            average = f"，答对的词平均用了 {sum(hits) / len(hits):.1f} 题" if hits else ""
            return f"{len(hits)}/{len(batch)} 词独立答对{average}"

        lines.append(f"{lane} · {summary(runs)}，还未独立答对 {sum('independent' not in run for run in runs)} 词。")
        untested = sum(not any(value in ("independent", "miss") for value in run) for run in runs)
        if untested:
            lines.append(f"{lane} · {untested} 词有练习记录，尚无可核对的独立作答。")
        retries = [run[run.index("reveal") + 1:] for run in runs if "reveal" in run]
        if retries:
            lines.append(f"{lane} · 首次看答案后，{summary(retries)}。还没再做 {retries.count([])} 词。")
            first = []
            for run in retries:
                for n, result in enumerate(run, 1):
                    if result in ("independent", "miss"):
                        first.append(n)
                        break
            if first:
                lines.append(f"看答案后有 {len(first)} 词尝试了独立作答，平均在后续第 {sum(first) / len(first):.1f} 题。")
    if lines:
        lines.insert(0, "近 7 个完整学习日 · 从这几天里第一次练习算到首次独立答对，含答对这题。"
                        "只看可核对的正式题，用提示和看答案也计题数。")
    return tuple(lines)


def reading_trend(rows, study_day, now):
    """Independent first reading per word and direction per day, across two complete weeks."""
    today = study_day(now).toordinal()
    days = {}
    seen = set()
    for row, report in rows:
        day = study_day(datetime.fromisoformat(row["occurred_at_utc"])).toordinal()
        if not 1 <= today - day <= 14:
            continue
        question = _recorded_reading(row)
        if question is None:
            continue
        kind = question["kind"]
        key = day, row["content_id"], kind
        if key in seen:
            continue
        seen.add(key)
        total, independent, correct = days.get((day, kind), (0, 0, 0))
        trial = _reading_trial(row, report)
        days[day, kind] = total + 1, independent + int(trial is not None), correct + int(bool(trial and trial[2]))
    if not days:
        return ()

    def ratio(total, independent, right):
        sample = f"{right}/{independent} 独答对" if independent else "无独答样本"
        return f"{sample}（有首题 {total}）" if total else "无记录"

    lines = ["读音趋势 · 前 7 日 → 近 7 日。每词每天按题型只看首题。"
             "提示、揭晓及证据不足的题也计入首题数。"]
    for kind, label in (("vocab_reading", "写读音"), ("vocab_reading_choice", "选读音")):
        previous = [0, 0, 0]
        recent = [0, 0, 0]
        daily = []
        for gap in range(14, 0, -1):
            day = today - gap
            values = days.get((day, kind), (0, 0, 0))
            totals = recent if gap <= 7 else previous
            for index, value in enumerate(values):
                totals[index] += value
            if gap <= 7 and values[0]:
                date = datetime.fromordinal(day)
                daily.append(f"{date.month}/{date.day} {ratio(*values)}")
        if previous[0] or recent[0]:
            lines.append(f"{label} · {ratio(*previous)} → {ratio(*recent)}")
            if daily:
                lines.append("、".join(daily))
    return tuple(lines)


def reading_window(rows, study_day, now):
    """One anchor per word. Exclude today from both sides and keep the very first follow-up."""
    today = study_day(now).toordinal()
    anchors, followed, scores = {}, set(), {}
    misses, costs = {}, {}
    for row, report in rows:
        day = study_day(datetime.fromisoformat(row["occurred_at_utc"])).toordinal()
        if not 1 <= today - day <= 8:
            continue
        trial = _reading_trial(row, report)
        if today - day <= 7:
            _track_reading_cost(costs, row, trial)
        cid = row["content_id"]
        if cid in followed:
            continue
        if cid not in anchors:
            if day < today - 1 and trial and trial[2]:
                anchors[cid] = day, trial
            continue
        start, first = anchors[cid]
        if day != start + 1:
            continue
        followed.add(cid)
        next_trial = trial
        if next_trial and first[0] == next_trial[0]:
            _count(scores, first[1] + " → " + next_trial[1], next_trial[2])
            if not next_trial[2]:
                misses[cid] = row["question_id"]
    if not anchors:
        return ("最近 7 个完整学习日，还没有可对照的前一日独立读音答对记录。",) + _reading_cost_lines(costs), misses
    missing = len(anchors) - len(followed)
    other = len(followed) - sum(total for _, total in scores.values())
    lines = [f"读音独立答对过 {len(anchors)} 词 · 次日有记录 {len(followed)} 词 · 未见次日记录 {missing} 词"]
    for pair, (right, total) in sorted(scores.items()):
        lines.append(f"{pair} · 次日首题独立答对 {right}/{total} 词")
    if other:
        lines.append(f"另有 {other} 词的次日首题用过帮助、读音不同或证据不足，不计入比例。")
    if misses:
        lines.append(f"其中 {len(misses)} 个词前一天读对，次日首题没读对。可以在读音复查里先回想，再听标准音。")
    elif not scores:
        lines.append("还没有可直接比较的次日独答，未复测的词不算错。")
    lines.append("看前天及之前 6 天内每个词首次独立答对后，第二天第一道读音题的表现。没有记录也可能是还没到期。")
    return tuple(lines) + _reading_cost_lines(costs), misses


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
    if current and current[1] == "again":
        current = None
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


def _reading_steps(stats, question, row, item, correct):
    """Count only independent attempts at the same headword, before its first successful retrieval."""
    if (stats.get("written_success") or question.get("ability") != "reading"
            or item.get("personal_revision") or question.get("day0_practice")
            or question.get("strict") is not True or question.get("requires_audio")
            or question.get("answer") != item.get("reading") or not item.get("reading")):
        return
    result = action_snapshot(row, "result_json")
    presentation = result.get("presentation")
    if (result.get("correct") is not correct or result.get("assisted") or result.get("revealed")
            or result.get("initial_diagnostic") or result.get("diagnostic_needs_teaching")
            or not isinstance(presentation, dict) or presentation.get("audio_used")
            or presentation.get("translation_opened") or row["rating"] not in ((2, 3, 4) if correct else (1,))):
        return
    if question.get("kind") == "vocab_reading_choice":
        from ..learning_questions import has_single_choice_answer, matches_current_word_template
        from ..question_presentation import has_public_prompt
        if (correct and question.get("prompt") == item.get("title") and has_public_prompt(question)
                and question.get("task") == "読み方" and has_single_choice_answer(question)
                and item["reading"] not in question["prompt"] and result.get("answered_text") == item["reading"]
                and ("variant" not in question or matches_current_word_template(item, question))):
            stats["chosen_before_writing"] = stats.get("chosen_before_writing", 0) + 1
    elif "variant" in question and reading_view(item, question):
        stats["written_attempts"] = stats.get("written_attempts", 0) + 1
        if correct:
            stats["written_success"] = True


def record_word_context(anchors, stats, question, row, current, item, day):
    """Compare adjacent retained attempts after success. Never infer that a sentence is new."""
    unit = row["unit_id"]
    previous = anchors.pop(unit, None)
    prior_reading = anchors.pop((unit, "reading"), None)
    if (not current or current[1] not in ("correct", "miss")
            or not isinstance(item, dict) or item.get("family") != "word"
            or question.get("target_id") != item.get("id") or not question.get("revision")
            or question["revision"] != item.get("revision") or item.get("personal_reading") or item.get("ai_generated")
            or not question.get("id") or "question_id" not in row.keys() or row["question_id"] != question["id"]
            or "rating" not in row.keys() or type(row["rating"]) is not int or row["rating"] not in (1, 2, 3, 4)):
        return
    kind = question.get("kind")
    if kind in ("vocab_reading", "vocab_reading_choice"):
        _reading_steps(stats, question, row, item, current[1] == "correct")
    labels = {("vocab_reading", "reading"): "写读音", ("vocab_orthography", "use"): "选写法",
              ("vocab_meaning", "understanding"): "句中选义"}
    ability = question.get("ability")
    if not isinstance(ability, str) or (kind, ability) not in labels:
        return
    if (kind == "vocab_reading" and not item.get("personal_revision") and not question.get("day0_practice")
            and "variant" in question and (view := reading_view(item, question))):
        result = action_snapshot(row, "result_json")
        correct = current[1] == "correct"
        if (result.get("correct") is correct and not result.get("assisted") and not result.get("revealed")
                and not result.get("initial_diagnostic") and not result.get("diagnostic_needs_teaching")
                and isinstance(result.get("presentation"), dict) and not result["presentation"].get("audio_used")
                and not result["presentation"].get("translation_opened")
                and row["rating"] in ((2, 3, 4) if correct else (1,))):
            sentence = marked_word_form(question) if view == "context" else None
            if correct:
                anchors[unit, "reading"] = (view, question["id"], question["input_mode"], sentence, day)
            if (prior_reading and prior_reading[0] != view and prior_reading[1] != question["id"]
                    and prior_reading[2] == question["input_mode"]):
                label = "单词 → 句中" if view == "context" else "句中 → 单词"
                _count(stats.setdefault("reading_switches", {}), label, correct)
                if view == "bare" and correct:
                    anchors[unit, "reading"] = (view, question["id"], question["input_mode"], *prior_reading[3:])
                elif sentence and prior_reading[3] and day > prior_reading[4]:
                    previous_form, original = prior_reading[3]
                    if sentence[0] == previous_form and sentence[1] != original:
                        _count(stats.setdefault("reading_return", {}), "换句写对", correct)
    form = marked_word_form(question)
    if not form:
        return
    correct = current[1] == "correct"
    result = action_snapshot(row, "result_json")
    presentation = result.get("presentation")
    if (not isinstance(presentation, dict) or result.get("assisted") or result.get("revealed")
            or result.get("initial_diagnostic") or result.get("diagnostic_needs_teaching")
            or question.get("day0_practice") or presentation.get("translation_opened")
            or (kind != "vocab_meaning" and presentation.get("audio_used"))
            or ("correct" in result and result["correct"] is not correct)
            or (question.get("input_mode") == "choice"
                and (result.get("answered_text") == question.get("answer")) != correct)):
        return
    if correct:
        anchors[unit] = (form, question["id"], day)
    if previous and previous[0][0] == form[0] and previous[1] != question["id"]:
        label = labels[kind, ability]
        counts = stats.setdefault("word_context", {}).setdefault(label, {})
        changed = previous[0][1] != form[1]
        _count(counts, "换句" if changed else "原句", correct)
        if changed and day > previous[2]:
            delayed = stats.setdefault("delayed_word_context", {}).setdefault(label, {})
            _count(delayed, "次日" if day == previous[2] + 1 else "间隔两天以上", correct)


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
        value = {"correct": "无提示答对", "miss": "未答对", "revealed": "看了答案",
                 "supported": "用过提示", "again": _AGAIN}
        stats["kana_recovery"] = value.get(current[1])
    elif (row["outcome"] == "incorrect" and result.get("reading_correct") is True
          and result.get("spelling_correct") is False and result.get("error_category") == "spelling"
          and not row["assisted"] and not result["presentation"].get("translation_opened")):
        stats["kana_recovery"] = "读音对应，写法待核对"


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
    result = {"revealed": "已看答案", "supported": "用过提示", "correct": "无提示答对",
              "miss": "未答对", "again": _AGAIN}
    stats[field] = day - after, result[current[1]]


def _count(actions, label, correct):
    hits, attempts = actions.get(label, (0, 0))
    actions[label] = hits + int(correct), attempts + 1


def _record_meaning(stats, question, label, day, result, item):
    """The first switch and the first later revisit of that form each count once."""
    anchor = stats.get("meaning_anchor")
    word = question["practice"]["target_spans"][0]["quote"]
    identity = question.get("target_id"), question.get("revision"), word, question.get("answer")
    if item and "variant" in question:
        from ..learning_questions import matches_current_meaning
        if not matches_current_meaning(item, question):
            # A stale first switch must not be replaced by a later retry.
            identity = None
        elif word != question["prompt"]:
            identity = question["target_id"], question["revision"], item["reading"], question.get("answer")
    if not anchor:
        if identity and result == "独立答对":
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


def _marked_kanji_expression(item, question):
    """Match a reviewed expression to its enrolled spelling even in a kana-free dialogue."""
    if not item or item.get("family") != "grammar" or item.get("domain") != "expression":
        return False
    title, reading, task = item.get("title"), item.get("reading"), question.get("task")
    if (not isinstance(title, str) or not re.fullmatch("[一-龯々]+", title)
            or not isinstance(reading, str) or not re.fullmatch("[ぁ-ゖァ-ヺー]+", reading)
            or not isinstance(task, str) or not task.endswith(f"「{title}」是什么意思？")
            or question.get("kind") != "grammar_meaning" or question.get("input_mode") != "choice"
            or question.get("requires_audio") or question.get("audio_text")):
        return False
    meta = practice_metadata_view(question)
    if (not meta or meta.get("reviewed") is not True or meta.get("task_family") != "grammar_in_context"
            or meta.get("scaffold") != "recognition"):
        return False
    spans = meta.get("target_spans") or []
    return len(spans) == 1 and spans[0]["quote"] == title


def _text_example(question):
    """Compare one written example, without treating a different example as unseen."""
    from ..question_sentences import question_sentences
    from ..question_presentation import has_public_prompt

    kind = question.get("kind")
    prompt, answer = question.get("prompt"), question.get("answer")
    if (kind not in ("grammar_cloze", "vocab_usage", "vocab_reading") or not has_public_prompt(question)
            or question.get("requires_audio") or not isinstance(prompt, str) or not isinstance(answer, str)
            or not answer.strip() or not re.search("[ぁ-ゖァ-ヶ]", prompt) or "\n" in prompt
            or any(c in prompt for c in "＿_…")):
        return None
    if kind == "vocab_reading":
        if not prompt.endswith(("。", "？", "！")) or any(c in prompt for c in "（）()"):
            return None
    elif (prompt.count("（　）") != 1 or prompt.count("（") != 1 or "(" in prompt
          or not re.fullmatch("[一-鿿々ぁ-ゖァ-ヶー]+", answer)):
        return None
    units = question_sentences(kind, question)
    return next(iter(units)) if len(units) == 1 else None


def record_text_followup(anchors, stats, question, row, item, day, *, independent):
    """Pair a successful cued input with the next free input in the same unit, once."""
    unit = row["unit_id"]
    scope = question.get("target_id"), question.get("revision"), question.get("ability")
    if (not isinstance(item, dict) or not all(scope) or scope[:2] != (item.get("id"), item.get("revision"))
            or question.get("family") != item.get("family") or item.get("family") not in ("word", "grammar")
            or item.get("ai_generated") or item.get("personal_revision")
            or not question.get("id") or "question_id" not in row.keys() or question["id"] != row["question_id"]
            or "rating" not in row.keys() or type(row["rating"]) is not int or row["rating"] not in (1, 2, 3, 4)):
        anchors.pop(unit, None)
        return
    if question.get("input_mode") not in ("text", "typing", "free_text"):
        return
    meta = practice_metadata_view(question)
    if not meta or meta.get("reviewed") is not True:
        anchors.pop(unit, None)
        return
    stage = question_scaffold(question)
    if stage == "retrieval" and independent:
        _record_written_attempt(stats, question, row)
    if stage == "cued":
        if independent and row["outcome"] == "correct" and not requested_again(row):
            anchors.setdefault(unit, (scope, day, question["id"], _text_example(question)))
        return
    anchor = anchors.pop(unit, None)
    if (not anchor or stage != "retrieval" or scope != anchor[0] or day < anchor[1]
            or question["id"] == anchor[2]):
        return
    result = ("看了答案" if row["outcome"] == "revealed" else "跟练" if question.get("guided")
              else "用了提示" if not independent else "未答对" if row["outcome"] != "correct"
              else _AGAIN if requested_again(row) else "无提示答对")
    stats["text_followup"] = day - anchor[1], result
    stats.pop("text_example", None)
    if anchor[3] and (example := _text_example(question)):
        stats["text_example"] = "same" if example == anchor[3] else "changed"


def _record_written_attempt(stats, question, row):
    """Count confirmed independent writing, separately from the scheduler's legacy fallback."""
    from ..question_presentation import has_public_prompt

    result = action_snapshot(row, "result_json")
    view = result.get("presentation")
    correct = row["outcome"] == "correct"
    if (row["outcome"] not in ("correct", "incorrect") or row["outcome"] != result.get("outcome")
            or result.get("correct") is not correct or result.get("assisted") is not False
            or any(result.get(k) for k in ("revealed", "initial_diagnostic", "diagnostic_needs_teaching"))
            or not has_public_prompt(question) or not isinstance(view, dict)
            or view.get("audio_used") or view.get("translation_opened")
            or any(question.get(k) for k in ("ai_generated", "personal_rubric", "requires_audio", "day0_practice",
                                             "choices", "options"))
            or not isinstance(result.get("answered_text"), str) or not result["answered_text"].strip()):
        return
    stats["free_attempts"] = stats.get("free_attempts", 0) + 1
    if correct:
        stats["free_correct"] = stats.get("free_correct", 0) + 1
        if "free_first" not in stats:
            stats["free_first"] = stats["free_attempts"]
            if requested_again(row):
                stats["free_again"] = True


def record_action(stats, question, correct, day, *, independent, row, item=None):
    label = _action(question, row)
    meaning = label in ("假名单词选义", "句中假名选义")
    if meaning or label in ("选读音", "写读音", "补读音"):
        result = ("已看答案" if row["outcome"] == "revealed" else "跟练" if question.get("guided")
                  else "用过提示" if not independent else "未答对" if not correct
                  else _AGAIN if requested_again(row) else "独立答对" if meaning else "答对")
        if meaning:
            _record_meaning(stats, question, label, day, result, item)
        else:
            stats.setdefault("reading_days", {}).setdefault(day, (label, result))
    if not label or not question.get("kind"):
        stats["unknown_action"] = True
        return
    mode = question.get("input_mode")
    if (label == "选填空" or mode in ("pitch_identify", "pitch_fill")
            or (mode == "reorder" and _recorded_blocks(question))
            or (mode == "multi_cloze" and label != "多空")):
        stats["built_in_cues"] = True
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
        if question.get("input_mode") in ("text", "typing", "free_text"):
            meta = practice_metadata_view(question)
            if not meta or meta.get("reviewed") is not True:
                stats["unspecified_text"] = stats.get("unspecified_text", 0) + 1
            elif question_scaffold(question) == "cued":
                stats["built_in_cues"] = True
    if label != "选含义":
        if label == "选择" and question.get("kind") == "grammar_meaning":
            # A missing public prompt must not promote a later answer to the first check.
            stats.setdefault("grammar_return", None)
        return
    # Identify prompts by the displayed Japanese, not punctuation, spacing or distractors.
    prompt = question.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        stats["unknown_action"] = True
        return
    key = "".join(c for c in unicodedata.normalize("NFKC", prompt) if c.isalnum())
    if not re.search("[ぁ-ゖァ-ヺ]", key):
        # A documented choice can be revisited without inferring independent reading.
        if _marked_kanji_expression(item, question):
            _grammar_followup(stats, item, row, question, day, key, independent)
        else:
            stats.setdefault("grammar_return", None)
        return
    if item and item.get("family") == "grammar" and item.get("domain") != "pronunciation":
        _grammar_followup(stats, item, row, question, day, key, independent)
    # Even an answer with support consumes this prompt's first observed attempt.
    outcome = ("correct" if correct else "incorrect") if independent else "assisted"
    if correct and requested_again(row) and _grammar_again(item, question, row):
        outcome = "again"
        stats.setdefault("meaning_again", set()).add(key)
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
    if outcome in ("correct", "again"):
        stats.setdefault("recognized", set()).add(key)
        stats.setdefault("recognition_days", set()).add(day)


def _grammar_again(item, question, row):
    """A learner's explicit rating, not a forced one or an inferred guess."""
    if (not item or item.get("family") != "grammar" or item.get("domain") == "pronunciation"
            or question.get("day0_practice") or question.get("guided")
            or question.get("family") != "grammar" or question.get("ability") != "understanding"
            or not item.get("id") or question.get("target_id") != item["id"]
            or not item.get("revision") or question.get("revision") != item["revision"]
            or "question_id" not in row.keys() or not row["question_id"] or question.get("id") != row["question_id"]):
        return False
    result = action_snapshot(row, "result_json")
    return (result.get("correct") is True and result.get("outcome") == "correct"
            and not result.get("assisted") and not result.get("initial_diagnostic")
            and not result.get("diagnostic_needs_teaching") and not result.get("day0_practice")
            and isinstance(result.get("presentation", {}), dict) and _consistent_selection(question, result))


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


def _valid_grammar_choice(item, row, question, result):
    outcome = row["outcome"]
    choices = question.get("choices")
    if ("question_id" not in row.keys() or not row["question_id"] or question.get("id") != row["question_id"]
            or question.get("family") != "grammar" or question.get("ability") != "understanding"
            or not item.get("revision") or question.get("revision") != item["revision"]
            or not item.get("id") or question.get("target_id") != item["id"]
            or question.get("strict") is not True or "rating" not in row.keys()
            or type(row["rating"]) is not int or row["rating"] not in (1, 2, 3, 4)
            or not isinstance(result.get("presentation", {}), dict)
            or not isinstance(choices, list) or len(choices) < 2 or question.get("answer") not in choices
            or not all(isinstance(choice, str) and choice.strip() for choice in choices)
            or len(set(choices)) != len(choices)
            or not _consistent_selection(question, result)
            or result.get("outcome") != outcome or outcome not in ("correct", "incorrect", "revealed")
            or (outcome != "revealed" and result.get("correct") is not (outcome == "correct"))):
        return False
    return True


def _compare_meaning(stats, row, question, result, day, key, independent, valid):
    """Keep just the first observation per prompt per study day, even when it cannot be scored."""
    seen = stats.setdefault("_meaning_seen", {})
    earlier = seen.get(key)
    if earlier and day <= earlier[0]:
        return
    target = _meaning_target(question) if valid else None
    seen[key] = day, target
    view = result.get("presentation")
    if (not target or len(target) != 4 or (earlier and earlier[1] != target)
            or question.get("kind") != "grammar_meaning" or not independent
            or result.get("assisted") is not False or not isinstance(view, dict)
            or view.get("translation_opened") or view.get("audio_used") or not result.get("answered_text")
            or question.get("requires_audio") or question.get("audio_text")
            or row["outcome"] not in ("correct", "incorrect")):
        return
    quote, _, task, answer = target
    group = day, quote, task, answer, len(question["choices"])
    _count(stats.setdefault("_meaning_comparisons", {}).setdefault(group, {}),
           "repeat" if earlier else "first", row["outcome"] == "correct")


def _meaning_comparison_line(units):
    evidence = [unit.get("answer_progress") or {} for unit in units
                if unit and unit.get("ability") == "understanding" and unit.get("review_count")]
    if len(evidence) != 1 or evidence[0].get("partial") or evidence[0].get("unknown_action"):
        return ()
    pairs = [counts for counts in evidence[0].get("_meaning_comparisons", {}).values() if len(counts) == 2]
    if not pairs:
        return ()

    def ratio(lane):
        right, total = map(sum, zip(*(counts[lane] for counts in pairs)))
        return f"{right}/{total}"

    return (f"同日同用法 · 无提示首答对 · 之前练过的句子 {ratio('repeat')}，"
            f"本课选义首次出现的句子 {ratio('first')}。每句每天只看第一题。",)


def record_transfer(stats, question, row, result, item):
    """Count outcomes for the explicitly selected grammar word-change check."""
    if (question.get("selection_reason") != "grammar_transfer" or not item
            or item.get("family") != "grammar" or question.get("family") != "grammar"
            or question.get("ability") != "application" or "question_id" not in row.keys()
            or question.get("target_id") != item.get("id") or not question.get("revision")
            or question["revision"] != item.get("revision") or question.get("id") != row["question_id"]
            or question.get("guided") or question.get("day0_practice")
            or result.get("outcome") != row["outcome"] or result.get("initial_diagnostic")
            or result.get("diagnostic_needs_teaching")):
        return
    if "transfer_disputed" in row.keys() and row["transfer_disputed"]:
        label = "自报错因不同"
    elif row["outcome"] == "revealed":
        label = "查看答案"
    elif isinstance(view := result.get("presentation"), dict) and (
            row["assisted"] or result.get("assisted") is True or view.get("translation_opened")):
        label = "用过帮助"
    elif isinstance(view, dict) and result.get("assisted") is False and not view.get("audio_used"):
        if row["outcome"] == "correct" and result.get("correct") is True and row["rating"] in (1, 2, 3, 4):
            label = "答对后选择再学" if row["rating"] == 1 else "独立答对"
        elif row["outcome"] == "incorrect" and result.get("correct") is False and row["rating"] == 1:
            label = "独立未答对"
        else:
            return
    else:
        return
    counts = stats.setdefault("grammar_transfer", {})
    counts[label] = counts.get(label, 0) + 1


def _grammar_transfer_line(units):
    stats = next((unit.get("answer_progress") for unit in units
                  if unit and unit.get("ability") == "application"), None)
    if not stats or not stats.get("grammar_transfer"):
        return ()
    counts = stats["grammar_transfer"]
    right = counts.get("独立答对", 0)
    independent = right + counts.get("独立未答对", 0)
    parts = [f"独立答对 {right}/{independent} 题"] if independent else ["暂无可对照的独立作答"]
    parts.extend(f"{label} {counts[label]} 题"
                 for label in ("用过帮助", "查看答案", "答对后选择再学", "自报错因不同") if label in counts)
    return ("换词应用 · 已保留的练习记录 · " + "，".join(parts),)


def _grammar_followup(stats, item, row, question, day, key, independent):
    """First formal meaning check on a later study day, including unsuccessful checks."""
    result = action_snapshot(row, "result_json")
    excluded = (question.get("guided") or question.get("day0_practice")
                or result.get("initial_diagnostic") or result.get("diagnostic_needs_teaching"))
    valid = not excluded and _valid_grammar_choice(item, row, question, result)
    _compare_meaning(stats, row, question, result, day, key, independent, valid)
    anchor = stats.get("_grammar_anchor")
    if "grammar_return" in stats or excluded or (anchor and day <= anchor[0]):
        return
    if not valid:
        stats["grammar_return"] = None
        return
    outcome = row["outcome"]
    if outcome == "revealed":
        label = "查看了答案"
    elif outcome == "incorrect":
        label = "未答对"
    elif result.get("presentation", {}).get("translation_opened") is True:
        label = "展开中文后答对"
    elif not independent or result.get("assisted"):
        label = "借助提示答对"
    elif row["rating"] == 1:
        label = "答对后选了再学一次"
    else:
        label = "无提示答对"
    if not anchor and label == "无提示答对":
        return
    target = _meaning_target(question)
    if not target:
        stats["grammar_return"] = None
    elif not anchor:
        stats["_grammar_anchor"] = day, key, target
    elif key == anchor[1] and target != anchor[2]:
        stats["grammar_return"] = None
    else:
        source = "原句" if key == anchor[1] else "本课另句"
        if source == "本课另句" and key in stats.get("first_meaning", {}):
            source += "（曾练过）"
        stats["grammar_return"] = day - anchor[0], source, label


def _grammar_return_line(units):
    evidence = [unit.get("answer_progress") or {} for unit in units
                if unit and unit.get("ability") == "understanding" and unit.get("review_count")]
    if len(evidence) != 1:
        return ()
    stats = evidence[0]
    if (not stats.get("_grammar_anchor") or stats.get("partial") or stats.get("unknown_action")
            or ("grammar_return" in stats and not stats["grammar_return"])):
        return ()
    heading = "本课选义首次待确认后"
    if "grammar_return" not in stats:
        return (f"{heading} · 暂无跨日选义复查",)
    gap, source, result = stats["grammar_return"]
    when = "次日" if gap == 1 else f"{gap} 天后"
    return (f"{heading} · {when}首道选义题 · {source} · {result}",)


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
    again = later.count("again")
    text = f"跨日换句 · 本课选义 {len(later)} 句，无提示首答对 {later.count('correct') + again} 句"
    if again:
        text += f"（其中 {again} 句选了再学）"
    if supported := later.count("assisted"):
        text += f"，借助提示或答案 {supported} 句"
    lines = [text]
    for flagged, label in ((False, "换句时没能独立答对"), (True, "换句时答对后选了再学")):
        revisits = [outcome for key, (_, outcome) in returns.items()
                    if key not in repeated and key in first and first[key][0] > start
                    and (first[key][1] == "again") == flagged
                    and outcome in ("correct", "again", "incorrect", "assisted")]
        if revisits:
            picked = revisits.count("again")
            note = f"（其中 {picked} 句选了再学）" if picked else ""
            lines.append(f"{label}的句子中，{len(revisits)} 句在另一天复查，"
                         f"{revisits.count('correct') + picked} 句首次复查就无提示答对{note}。")
    return tuple(lines)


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
            or q.get("family") != "grammar" or q.get("kind") != "grammar_meaning"
            or q.get("revision") and q.get("revision") != item.get("revision")
            or type(correct) is not bool or not isinstance(answer, str) or not answer.strip()
            or not isinstance(q.get("choices"), (list, tuple)) or answer not in q["choices"]
            or (q.get("answer") and (answer == q["answer"]) != correct)
            or not isinstance(q.get("prompt"), str) or not q["prompt"].strip()):
        return shown
    action = _action(q)
    label = {"选含义": "选义", "找信息": "找信息", "判断用法": "判断用法", "辨用法差异": "辨用法差异",
             "辨时态与肯否": "辨时态与肯否", "理解整句": "理解整句"}.get(action)
    if not label:
        return shown
    return shown + " · 引导" + label + ("答对" if correct else "未答对")


def lesson_progress(item, rechecks, now, *, study_day=None):
    if line_of(item.get("family"), item.get("domain")) == GRAMMAR:
        prompts = set()
        days = set()
        again = set()
        for unit in item.get("units") or ():
            if not unit:
                continue
            stats = unit.get("answer_progress") or {}
            prompts.update(stats.get("recognized", ()))
            days.update(stats.get("recognition_days", ()))
            if not stats.get("partial") and not stats.get("unknown_action"):
                again.update(stats.get("meaning_again", ()))
        recognition = "辨认含义 · 暂无独立答对记录"
        if prompts:
            recognition = f"辨认含义 · 无提示答对过 {len(prompts)} 种日文题干"
            if len(days) > 1:
                recognition += f"（共 {len(days)} 天）"
            if again:
                recognition += f"，其中 {len(again)} 种答对后选过「再学一次」"
        return (
            _grammar_guide(item),
            recognition,
            *_meaning_comparison_line(item.get("units") or ()),
            *_grammar_return_line(item.get("units") or ()),
            *_grammar_transfer_line(item.get("units") or ()),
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
    # Common expressions follow the vocabulary route but can have formal
    # grammar_meaning checks. Keep those separate from reading self-reports.
    if item.get("family") == "grammar" and item.get("domain") == "expression":
        lines = _grammar_return_line(item.get("units") or ()) + lines
    if reports:
        lines += ("原题自评 · " + " · ".join(f"{title} {reports[key]} 次"
                                         for key, title in REPORTS.items() if key in reports),)
    return lines + _reading_after_report(item, latest, study_day)

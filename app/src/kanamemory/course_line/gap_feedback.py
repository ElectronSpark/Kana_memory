"""Explain an exact response boundary after grading. No new grade or error attribution."""
from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
import re
from unicodedata import category, normalize

from ..question_presentation import (local_transform_cue, reviewed_partial_completion_cue, reviewed_segment_parts,
                                     typed_gap_parts, yesterday_past_task)
from .answer_display import CorrectionRecall, LocalChoice


_GAP_KINDS = frozenset({"grammar_cloze", "grammar_transform", "vocab_usage", "controlled_sentence_production"})


def _accepted_pair(question, result):
    """Compare only a recorded, independently correct response to a public prompt."""
    from ..question_presentation import has_public_prompt

    if (result.get("correct") is not True or result.get("outcome") != "correct"
            or any(result.get(key) for key in ("assisted", "revealed", "initial_diagnostic",
                                               "diagnostic_needs_teaching", "day0_practice"))
            or question.get("guided") or question.get("requires_audio") or not has_public_prompt(question)
            or question.get("ai_generated") or question.get("personal_rubric")):
        return None
    entered, sample = result.get("answered_text"), question.get("answer")
    if any(not isinstance(s, str) or not s or len(s) > 512 or not s.isprintable() for s in (entered, sample)):
        return None
    return entered, sample


def accepted_gap(question, result):
    """Keep a distinct typed completion visible. Spelling and readings alone need no comparison."""
    if (question.get("family") != "grammar" or question.get("kind") != "grammar_cloze"
            or question.get("input_mode") != "text" or question.get("domain") == "pronunciation"):
        return None
    presentation = result.get("presentation") or {}
    if not isinstance(presentation, dict) or any(
            result.get(key) or presentation.get(key)
            for key in ("assisted", "hint_used", "answer_revealed", "translation_opened")):
        return None
    pair = _accepted_pair(question, result)
    if not pair:
        return None
    from ..answer_furigana import answer_form
    from ..answer_policy.overlay import fold_katakana
    from ..learning_questions import typed_answer_normal
    from ..reading_form_answers import all_kana, certain_readings, matches

    normal = typed_answer_normal(question)

    def key(value):
        return fold_katakana(normal("".join(c for c in value if not category(c).startswith("P"))))

    entered, sample = pair
    actual, reference = key(entered), key(sample)
    if not actual or not reference or actual == reference:
        return None
    display, spans = answer_form(question)
    if matches(actual, display, spans, key):
        return None
    if all_kana(reference) and not all_kana(actual):
        # A kana reference may itself be the reading of the submitted spelling.
        # Respect known readings. A possible match only suppresses the comparison.
        text, anchors = answer_form(question, entered)
        if certain_readings(text, anchors, reference, key) is not None:
            return None
    return entered.strip()


def accepted_order(question, result):
    """Recover a complete correct sentence for comparison, never infer a verdict from a permutation."""
    from ..word_blocks import reorder_cue_index

    if (question.get("kind"), question.get("input_mode")) not in {
            ("vocab_usage", "reorder"), ("grammar_reorder", "reorder"), ("targeted_correction", "text")}:
        return None
    pair = _accepted_pair(question, result)
    if not pair:
        return None
    entered, sample = pair

    def key(value):
        return re.sub(r"[\s、,。.!?]+", "", normalize("NFKC", value))

    expected = key(sample)
    cue = reorder_cue_index(question)
    if cue is not None and len(key(entered)) < len(expected):
        entered = question["choices"][cue] + entered
    actual = key(entered)
    # Exclude punctuation, changes of notation and local-only repairs.
    return entered if actual != expected and sorted(actual) == sorted(expected) else None


def _fits_bank(sentence, pieces):
    """Use each position exactly once, including equal and overlapping blocks."""
    if not isinstance(sentence, str) or len(sentence) != sum(map(len, pieces)):
        return False
    # With at most 12 blocks, each set of used indices fixes the character offset.
    failed = set()

    def fits(offset, mask):
        if offset == len(sentence):
            return True
        if mask in failed:
            return False
        for i, part in enumerate(pieces):
            bit = 1 << i
            if not mask & bit and sentence.startswith(part, offset) and fits(offset + len(part), mask | bit):
                return True
        failed.add(mask)
        return False

    return fits(0, 0)


def order_recall(question, result, structure_error):
    """Only reconstruct a closed reviewed word bank. Never judge unlisted permutations."""
    from ..question_presentation import has_public_prompt
    from ..word_blocks import SENTENCE_END_ERROR, reorder_cue_index, requires_all_blocks
    from .answer_display import OrderRecall

    meta = question.get("practice")
    choices = question.get("choices")
    if (question.get("kind") not in ("grammar_reorder", "vocab_usage") or question.get("input_mode") != "reorder"
            or not has_public_prompt(question) or not isinstance(meta, dict)
            or meta.get("reviewed") is not True or meta.get("schema_version") != 1 or meta.get("scaffold") != "cued"
            or meta.get("task_family") not in ("sentence_reconstruction", "grammar_sentence_reorder",
                                               "sentence_reorder", "translation_wordbank")
            or any(question.get(k) for k in ("guided", "personal_rubric", "ai_generated", "requires_audio",
                                             "assessment_blocked_reason", "day0_practice"))
            or any(result.get(k) for k in ("initial_diagnostic", "diagnostic_needs_teaching", "day0_practice"))
            or not isinstance(choices, list) or not 2 <= len(choices) <= 12
            or not all(isinstance(c, str) and c.strip() == c and c.isprintable() and 1 <= len(c) <= 18 for c in choices)):
        return None
    outcome = result.get("outcome")
    correct = (outcome == "correct" and result.get("correct") is True
               and not result.get("assisted") and not result.get("revealed"))
    if not (correct or (outcome == "incorrect" and result.get("correct") is False and not result.get("assisted"))
            or (outcome == "unresolved" and structure_error == SENTENCE_END_ERROR)
            or (outcome == "revealed" and result.get("revealed") is True)):
        return None
    fixed = reorder_cue_index(question)
    if fixed is None and not requires_all_blocks(question):
        return None
    prefix = choices[fixed] if fixed is not None else ""
    pieces = tuple(c for i, c in enumerate(choices) if i != fixed)
    if len(pieces) < 2:
        return None

    def reconstructs(sentence):
        return (isinstance(sentence, str) and sentence.startswith(prefix)
                and _fits_bank(sentence[len(prefix):], pieces))

    sample = question.get("answer")
    if not reconstructs(sample):
        return None
    alternatives = question.get("accepted_answers")
    others = alternatives if isinstance(alternatives, (list, tuple)) else ()
    examples = tuple(dict.fromkeys([sample, *(s for s in others if reconstructs(s))]))
    # Keep the original cue in the graded exercise. Only a listed answer made
    # from the exact same blocks justifies a second, free-start exercise.
    changes = tuple(dict.fromkeys(s for s in others if prefix and isinstance(s, str)
                                  and not s.startswith(prefix) and _fits_bank(s, choices)))
    if correct and not changes:
        return None
    return OrderRecall(prefix, pieces, examples, changes, tuple(choices) if changes else ())


def correction_recall(question):
    """Keep the original dialogue. Substitute only a proven span from the saved example answer."""
    from ..question_kinds.grammar_production import correction_replacement
    from ..question_presentation import has_public_prompt

    meta = question.get("practice")
    if (question.get("kind") != "targeted_correction" or question.get("input_mode") != "text"
            or question.get("guided") or question.get("requires_audio") or question.get("ai_generated")
            or not isinstance(meta, dict) or meta.get("reviewed") is not True or meta.get("schema_version") != 1
            or not has_public_prompt(question)):
        return None
    fixed = correction_replacement(question)
    if not fixed:
        return None
    span = meta["target_spans"][0]
    prompt = question["prompt"]
    answer = question["answer"]
    wrong = prompt[span["start"]:span["end"]]
    if (span.get("quote") != wrong or not wrong.strip() or "\n" in answer
            or any(mark in prompt or mark in answer for mark in ("【", "】"))):
        return None
    left, right = prompt[:span["start"]], prompt[span["end"]:]
    return CorrectionRecall(f"{left}【{wrong}】{right}", f"{left}【{fixed}】{right}")


def meaning_recheck(question, result):
    """Keep homophones in context and contrast only the two choices from a miss."""
    from ..question_presentation import context_meaning_prompt, kana_meaning_prompt

    if (question.get("guided") or result.get("assisted") or result.get("revealed")
            or result.get("diagnostic_needs_teaching") or result.get("initial_diagnostic")):
        return None
    prompt = kana_meaning_prompt(question)
    if not prompt:
        presentation = result.get("presentation", {})
        if (result.get("correct") is not False or not isinstance(presentation, dict)
                or presentation.get("translation_opened")):
            return None
        prompt = context_meaning_prompt(question)
    check = _choice_contrast(question, result, *prompt) if prompt else None
    if not check or result.get("correct"):
        return check
    return _with_pair_notes(check, question)


def _with_pair_notes(check, question, *, required=False):
    from ..learning_questions import reviewed_option_notes

    notes = reviewed_option_notes(question)
    if not all(notes.get(value) for value in check.options):
        return None if required else check
    contrast = "\n".join(f"「{value}」{notes[value]}" for value in check.options)
    return replace(check, contrast_note=contrast)


def reading_instead(question):
    """A local visual exercise for an unheard question. Never submit it to the course."""
    from ..learning_questions import ambiguous_sound_question, has_single_choice_answer
    from ..question_sentences import reading_transcript
    from ..question_kinds import grammar_audio_meaning as heard
    from ..question_kinds.vocab_choice import AUDIO_MEANING_PROMPT
    from ..word_sound_questions import AUDIO_PROMPT, AUDIO_TASK

    kind, text = question.get("kind"), question.get("audio_text")
    task = question.get("task")
    meta = question.get("practice")
    if (question.get("input_mode") != "choice" or question.get("requires_audio") is not True
            or question.get("strict") is not True or question.get("guided") or question.get("day0_practice")
            or question.get("ai_generated") or question.get("personal_rubric") or question.get("assessment_blocked_reason")
            or not isinstance(text, str) or not text.strip() or len(text) > 320 or not isinstance(task, str)):
        return None
    if kind == "vocab_audio_word":
        if (question.get("prompt") != AUDIO_PROMPT or task != AUDIO_TASK
                or not re.fullmatch(r"[ぁ-ゖァ-ヺー]{1,32}", text)
                or any(text == option for option in question.get("choices", ()))
                or ambiguous_sound_question(question, for_selection=True)):
            return None
        cue = "看读音，选出对应的词"
    elif heard.chinese_instruction(text):
        return None
    elif meta is not None and (not isinstance(meta, dict) or meta.get("reviewed") is not True
                               or meta.get("schema_version") != 1 or meta.get("scaffold") != "recognition"):
        return None
    elif kind == "vocab_audio_meaning":
        prompt = question.get("prompt")
        bare_word = prompt == AUDIO_MEANING_PROMPT and task == "先播放，再选择。"
        category = re.fullmatch(r"听到的(寒暄语|动词|亲属词|时间词|动作词)是什么意思？", task)
        if ((meta is not None and meta.get("task_family") != "audio_meaning_choice")
                or not (bare_word or (prompt == "听音" and category))
                or not re.fullmatch(r"[ぁ-ゖァ-ヺー]{1,32}。?", text)):
            return None
        cue = f"选择这个{category[1]}的意思" if category else "读假名，选择词义"
    elif kind == "listening_comprehension":
        if not meta or meta.get("task_family") != "unseen_short_sentence_listening":
            return None
        from ..question_presentation import question_presentation
        instruction = question_presentation(question)["instruction"]
        cue = instruction.removeprefix("听句子回答：")
        if cue == instruction or len(cue) < 2 or not cue.endswith("？"):
            return None
    elif kind == heard.KIND and not heard.tests_expression_reading(question):
        cue = {heard.HEARD_TASK: "读句子，选出关键表达的意思",
               heard.HEARD_REPLY_TASK: "读对话，选出第二句中关键表达的意思",
               heard.HEARD_ROLE_TASK: "读句子，选出关键表达的作用"}.get(task)
        if not cue and "。听录音，" in task and task.endswith("？"):
            cue = task.replace("。听录音，", "。", 1)
        text = reading_transcript(question)
        if not cue or not text or len(text) > 320:
            return None
    else:
        return None
    if not re.search(r"[ぁ-ゖァ-ヺ]", text) or not has_single_choice_answer(question):
        return None
    return LocalChoice(cue, text, question["answer"], tuple(question["choices"]), question["answer"])


def _independent_heard_miss(question, result):
    presentation = result.get("presentation")
    return (question.get("input_mode") == "choice" and question.get("strict") is True
            and not question.get("guided") and not question.get("ai_generated") and not question.get("personal_rubric")
            and result.get("correct") is False and not result.get("revealed") and not result.get("assisted")
            and not result.get("initial_diagnostic") and not result.get("diagnostic_needs_teaching")
            and isinstance(presentation, dict) and presentation.get("audio_used") is True
            and presentation.get("options_before_audio") is False and not presentation.get("translation_opened"))


def _heard_miss(question, result):
    meta = question.get("practice")
    return (_independent_heard_miss(question, result)
            and isinstance(meta, dict) and meta.get("schema_version") == 1 and meta.get("reviewed") is True
            and meta.get("scaffold") == "recognition")


def heard_word_recheck(question, result, item):
    """Generated sound tasks have no authored practice metadata. Verify the original variant instead."""
    from .. import learning_questions, word_sound_questions as sound

    audio = question.get("audio_text")
    if (question.get("kind") != sound.AUDIO_WORD or question.get("family") != "word"
            or question.get("ability") != "listening" or question.get("day0_practice")
            or not _independent_heard_miss(question, result) or question.get("requires_audio") is not True
            or not item or item.get("family") != "word" or item.get("personal_reading")
            or item.get("ai_generated") or item.get("personal_revision") or not item.get("revision")
            or question.get("answer") != item.get("title") or audio != item.get("reading")
            or not isinstance(audio, str) or not re.fullmatch(r"[ぁ-ゖァ-ヺー]{1,32}", audio)
            or question.get("prompt") != sound.AUDIO_PROMPT or question.get("task") != sound.AUDIO_TASK
            or learning_questions.withdrawn_task(question)
            # A saved variant can still be graded without being safe to offer again.
            or learning_questions.ambiguous_sound_question(question, for_selection=True)
            or not learning_questions.matches_current_word_template(item, question)):
        return None
    check = _choice_contrast(question, result, "选刚才听到的词", "", audio, focus="听音选词")
    return _with_pair_notes(check, question) if check else None


def audio_meaning_recheck(question, result):
    """Replay a heard bare word only. The choice-free phase must not print the reading."""
    from ..question_kinds.vocab_choice import AUDIO_MEANING_PROMPT

    meta = question.get("practice")
    audio = question.get("audio_text")
    if (question.get("kind") != "vocab_audio_meaning" or question.get("family") != "word"
            or not _heard_miss(question, result) or question.get("task") != "先播放，再选择。"
            or question.get("prompt") != AUDIO_MEANING_PROMPT
            or not isinstance(audio, str) or not re.fullmatch(r"[ぁ-ゖァ-ヺー]{1,32}", audio)
            or meta.get("task_family") != "audio_meaning_choice"
            or meta.get("target_spans") != [{"start": 0, "end": len(AUDIO_MEANING_PROMPT),
                                             "quote": AUDIO_MEANING_PROMPT}]):
        return None
    check = _choice_contrast(question, result, "选刚才听到的词义", "", audio, focus="听词")
    return _with_pair_notes(check, question) if check else None


def heard_sentence_recheck(question, result):
    """Repeat a heard word-in-context or short passage, without claiming it is new."""
    from ..question_kinds.grammar_audio_meaning import chinese_instruction
    from ..question_presentation import question_presentation

    task, audio, prompt = (question.get(k) for k in ("task", "audio_text", "prompt"))
    if (question.get("kind") != "listening_comprehension" or question.get("family") != "word"
            or question.get("ability") != "listening" or question.get("day0_practice")
            or not _heard_miss(question, result) or question.get("requires_audio") is not True
            or not all(isinstance(v, str) and v.strip() and len(v) <= 320 for v in (task, audio, prompt))
            or chinese_instruction(audio) or not re.search(r"[ぁ-ゖァ-ヺ]", audio)):
        return None
    family = question["practice"].get("task_family")
    if family == "unseen_short_sentence_listening":
        cue = question_presentation(question)["instruction"]
        if (not cue.startswith("听句子回答：") or not cue.endswith("？") or len(cue) <= 7
                or re.search(r"[ぁ-ゖァ-ヺ\r\n]", cue) or any(c in cue for c in "「」【】")):
            return None
        cue = cue.replace("听句子回答：", "听一遍，想想", 1)
    elif family == "listening_comprehension" and task in ("先播放，再选择。", "词义", "意味"):
        cue = "听一句，想想关键词在句中的意思"
    else:
        return None
    check = _choice_contrast(question, result, cue, "", audio, focus="听句")
    if not check:
        return None
    # A yes/no question may contain an entire candidate. Never reveal which pair was selected.
    if any(option in cue for option in question["choices"]):
        check = replace(check, title="听一遍，想想这句话的意思")
    return _with_pair_notes(check, question)


def heard_expression_recheck(question, result):
    """Replay the original heard task. Neither of the two listening stages prints the passage."""
    from ..question_kinds import grammar_audio_meaning as heard

    task, audio, prompt = (question.get(k) for k in ("task", "audio_text", "prompt"))
    if (question.get("kind") != heard.KIND or question.get("family") != "grammar"
            or not _heard_miss(question, result) or question.get("requires_audio") is not True
            or not all(isinstance(v, str) and v.strip() and len(v) <= 320 for v in (task, audio, prompt))
            or not (task in (heard.HEARD_TASK, heard.HEARD_ROLE_TASK, heard.HEARD_REPLY_TASK)
                    or "。听录音，" in task and task.endswith("？"))
            or heard.chinese_instruction(audio) or not re.search(r"[ぁ-ゖァ-ヺ]", audio)
            or heard.tests_expression_reading(question)):
        return None
    check = _choice_contrast(question, result, task, "", prompt, focus="听句")
    if not check or not heard.shown_before_answer(question, task, *check.options):
        return None
    return _with_pair_notes(check, question)


def _grammar_miss(question, result):
    return _reviewed_choice(question, result, correct=False)


def _reviewed_choice(question, result, *, correct, kinds=("grammar_meaning",), family="grammar"):
    from ..question_presentation import has_public_prompt

    presentation = result.get("presentation")
    if (question.get("kind") not in kinds or question.get("family") != family
            or question.get("input_mode") != "choice" or question.get("strict") is not True
            or not has_public_prompt(question) or question.get("requires_audio") or question.get("guided")
            or result.get("correct") is not correct or result.get("revealed")
            or result.get("initial_diagnostic") or result.get("diagnostic_needs_teaching")
            or (presentation is not None and not isinstance(presentation, dict))
            or (not correct and (result.get("assisted") or (presentation or {}).get("translation_opened") is True))):
        return None
    meta = question.get("practice")
    if (not isinstance(meta, dict) or meta.get("schema_version") != 1 or meta.get("reviewed") is not True
            or meta.get("scaffold") != "recognition"):
        return None
    return meta


def pronunciation_recheck(question, result):
    """Contrast the two selected sounds or rules only after a public, reviewed miss."""
    from ..question_presentation import question_presentation

    meta = _reviewed_choice(question, result, correct=False,
                            kinds=("pronunciation_rule", "pronunciation_application"))
    if not meta or question.get("ai_generated") or question.get("personal_rubric"):
        return None
    spans = meta.get("target_spans")
    prompt, task = question.get("prompt"), question.get("task")
    if (not isinstance(spans, list) or len(spans) != 1 or not isinstance(spans[0], dict)
            or not isinstance(prompt, str) or "【" in prompt or "】" in prompt
            or not isinstance(task, str) or not task.strip()):
        return None
    start, end, quote = (spans[0].get(key) for key in ("start", "end", "quote"))
    if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(prompt)
            or prompt[start:end] != quote or not quote.strip() or question_presentation(question)["folded_hint"]):
        return None
    marked = prompt[:start] + "【" + quote + "】" + prompt[end:]
    check = _choice_contrast(question, result, "选出符合原题的一项", task + "\n" + marked, quote, focus="发音题")
    if not check or any(option in prompt or option in task for option in check.options):
        return None
    return _with_pair_notes(check, question, required=True)


def nuance_recheck(question, result):
    """Keep both quoted sentences in order, so references to the former and latter remain true."""
    from ..question_presentation import nuance_instruction, question_presentation
    if not _grammar_miss(question, result):
        return None
    scope = nuance_instruction(question)
    if not scope or scope[1] != "辨用法差异" or question_presentation(question)["folded_hint"]:
        return None
    prompt = question["prompt"]
    sentence = prompt.replace("」と「", "」\n「", 1)
    check = _choice_contrast(question, result, "选两句的区别", sentence, "两句对照", focus="差异")
    if not check or any(option in prompt for option in check.options):
        return None
    return _with_pair_notes(check, question)


def judgment_recheck(question, result):
    """When the verdict matches, contrast only the two reasons that were actually offered."""
    from ..question_presentation import question_presentation, usage_judgment_cue
    if not _grammar_miss(question, result) or not usage_judgment_cue(question):
        return None
    prompt = question.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or question_presentation(question)["folded_hint"]:
        return None
    check = _choice_contrast(question, result, "选判断和理由", prompt, "本题", focus="用法")
    if not check or any(option.partition("，")[2].strip() in prompt for option in check.options):
        return None
    # Notes are keyed by the original options, including the shared verdict.
    check = _with_pair_notes(check, question)
    verdict, _, reason = check.answer.partition("，")
    if any(option.partition("，")[0] != verdict for option in check.options):
        return check
    reasons = tuple(option.partition("，")[2].strip() for option in check.options)
    if len(set(reasons)) != 2:
        return None
    return LocalChoice(f"选「{verdict}」的理由", prompt, reason.strip(), reasons, check.answer,
                       focus="理由", contrast_note=check.contrast_note)


def _visible_retry(question, result):
    view = result.get("presentation") or {}
    return (not result.get("initial_diagnostic") and not question.get("requires_audio")
            and not question.get("audio_only") and question.get("prompt_visible") is not False
            and not question.get("has_hidden_transcript") and isinstance(view, dict)
            and not view.get("translation_opened"))


def pitch_level_check(question, result):
    """Only after the frozen and live judges agree that levels alone were wrong."""
    from ..pitch_practice import fixed_view
    entered = result.get("answered_text")
    if (question.get("input_mode") != "pitch_fill" or not _visible_retry(question, result)
            or result.get("pitch_errors") != ["levels"] or not entered):
        return ()
    spec = question["pitch_practice"]
    if spec["version"] != 1 and len(spec["accepted_pattern_ids"]) != 1:
        return ()
    given = fixed_view(question, answer=entered)
    reference = fixed_view(question, reveal=True)
    if not given["complete"]:
        return ()
    rows = []
    hint = (question.get("task") or "").partition("\n")[0]
    if spec["version"] == 3:
        for source, actual, expected in zip(spec["source_units"], given["surface"]["units"],
                                            reference["surface"]["units"]):
            if source["morae"]:
                rows.append((actual["text"], source["morae"], actual["levels"], expected["levels"]))
    else:
        groups = reference["groups"]
        if given["groups"] != groups:
            return ()
        chars = reference["characters"]
        rows.append(("", ["".join(chars[g["start"]:g["end"]]) for g in groups],
                     [given["levels"][g["start"]] for g in groups],
                     [reference["levels"][g["start"]] for g in groups]))
    checks = []
    for word, morae, levels, target in rows:
        if len(levels) != len(morae) or len(target) != len(morae):
            return ()
        for i, (actual, wanted) in enumerate(zip(levels, target)):
            if actual == wanted:
                continue
            if checks or actual not in ("H", "L"):
                return ()
            labels = ["高" if v == "H" else "低" for v in target]
            answer = labels[i]
            parts = [f"{m} {v}" for m, v in zip(morae, labels)]
            solution = " · ".join(parts)
            parts[i] = f"【{morae[i]} ？】"
            where = f"「{word}」" if word else ""
            checks.append(LocalChoice(f"选{where}第 {i + 1} 拍的音高",
                                      question["prompt"] + "\n" + " · ".join(parts),
                                      answer, ("高", "低"), solution, focus="音高", context_hint=hint))
    return tuple(checks)


def multi_gap_checks(question, result):
    """Local, ungraded contrasts anchored to the frozen multi-gap submission."""
    from ..multi_cloze import missed_slot_prompts
    from ..question_presentation import question_presentation
    if not _visible_retry(question, result):
        return ()
    checks = []
    hint = question_presentation(question)["folded_hint"]
    if question.get("kind") == "pronunciation_application":
        hint = question.get("task", "")
    for number, prompt, solution, right, other in missed_slot_prompts(question, result):
        seed = f"{question.get('id')}/slot/{number}".encode()
        options = (right, other) if sha256(seed).digest()[0] % 2 else (other, right)
        checks.append(LocalChoice(f"选第 {number} 空", prompt, right, options, solution,
                                  focus="多空", context_hint=hint))
    return tuple(checks)


def cloze_recheck(question, result):
    """Recall the blank, compare the two choices, then read the complete sentence."""
    from ..question_presentation import choice_gap_parts, choice_gap_scene, question_presentation, response_instruction

    word = question.get("kind") in ("vocab_usage", "vocab_context_choice")
    if not _reviewed_choice(question, result, correct=False, kinds=("grammar_cloze", "vocab_usage", "vocab_context_choice"),
                            family="word" if word else "grammar"):
        return None
    parts = choice_gap_parts(question)
    if not parts or any(mark in question["prompt"] for mark in "【】"):
        return None
    scene = choice_gap_scene(question)
    view = question_presentation(question)
    if scene and (view["fold_hint"] or view["folded_hint"] != scene or any(
            isinstance(value, str) and value in scene for value in question.get("choices") or ())):
        return None
    detail = response_instruction(question, view)[0].partition(" · ")[2]
    title = " · ".join(part for part in ("选空缺部分", detail, scene) if part)
    check = _choice_contrast(question, result, title, question["prompt"], "", focus="空缺")
    if not check or not all(re.fullmatch(r"[ぁ-ゖァ-ヺー一-鿿々]{1,24}", value) for value in check.options):
        return None
    before, _, after = parts
    hint = "" if scene else view["folded_hint"]
    check = replace(check, solution=f"{before}【{check.answer}】{after}", context_hint=hint)
    return _with_pair_notes(check, question)


def grammar_recheck(question, result):
    """Revisit only the marked function of an expression, with the same sentence and choices."""
    meta = _grammar_miss(question, result)
    if meta and meta.get("task_family") == "information_extraction":
        return _fact_recheck(question, result)
    return _grammar_choice(question, result, meta)


def _fact_recheck(question, result):
    """Keep the question and the full passage. Highlighting a target can give away the fact."""
    from ..question_presentation import question_presentation

    task, passage = question.get("task"), question.get("prompt")
    if (not isinstance(task, str) or not 2 <= len(task) <= 80 or not task.endswith(("？", "?", "か。"))
            or not isinstance(passage, str) or not passage.strip() or len(passage) > 320
            or any(mark in passage + task for mark in ("【", "】", "正解", "答案", "（　）"))
            or question.get("ai_generated") or question.get("personal_rubric")
            or question_presentation(question)["folded_hint"]):
        return None
    check = _choice_contrast(question, result, "选出答案 · " + task, passage, "原文信息", focus="细节")
    if not check or any(option in task for option in check.options):
        return None
    return _with_pair_notes(check, question)


def grammar_record_recall(question, result):
    """A correct selection flagged for later recall has no wrong alternative to contrast."""
    return _grammar_choice(question, result, _reviewed_choice(question, result, correct=True))


def _grammar_choice(question, result, meta):
    from ..question_presentation import grammar_context_focus, question_presentation

    if not meta:
        return None
    spans = meta.get("target_spans")
    prompt = question.get("prompt")
    if (not isinstance(spans, list) or len(spans) not in (1, 2)
            or not isinstance(prompt, str) or "【" in prompt or "】" in prompt):
        return None
    view = question_presentation(question)
    if view["folded_hint"] or view["target_spans"] != spans:
        return None
    focus = grammar_context_focus(question, view)
    if not focus and len(spans) == 1 and meta.get("task_family") == "grammar_in_context":
        task = question.get("task")
        if task == "这句话中，本课的表达起什么作用？":
            focus = "作用"
        elif task in ("这句话里的本课表达是什么意思？", "这句话中本课形式表达什么？"):
            focus = "含义"
    if not focus:
        return None
    sentence = prompt
    for span in reversed(spans):
        start, end, quote = span.get("start"), span.get("end"), span.get("quote")
        if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(prompt)
                or not isinstance(quote, str) or not quote.strip() or prompt[start:end] != quote or quote == prompt):
            return None
        sentence = sentence[:start] + "【" + quote + "】" + sentence[end:]
    label = "选两处合起来的" if len(spans) == 2 else "选标记处的"
    expression = "／".join(span["quote"] for span in spans)
    check = _choice_contrast(question, result, label + focus, sentence, expression, focus=focus)
    if not check or any(option in prompt for option in check.options):
        return None
    return check if result.get("correct") else _with_pair_notes(check, question)


def spelling_recheck(question, result):
    """Recall a marked spelling before seeing the two confused forms again."""
    from ..learning_questions import reviewed_option_notes
    from ..question_presentation import marked_spelling_prompt

    presentation = result.get("presentation")
    if ((isinstance(presentation, dict) and presentation.get("translation_opened") is True)
            or result.get("correct") is not False or result.get("assisted") or result.get("revealed")
            or result.get("diagnostic_needs_teaching") or result.get("initial_diagnostic")):
        return None
    prompt = marked_spelling_prompt(question)
    if not prompt:
        return None
    sentence, word = prompt
    check = _choice_contrast(question, result, "选标记处的写法", sentence, word)
    if not check or any(option in question["prompt"] for option in check.options):
        return None
    # Older forms without a reviewed contrast can include invented distractors.
    notes = reviewed_option_notes(question)
    if not all(option in notes and option in notes[option] for option in question["choices"]):
        return None
    from ..question_support import spelling_contrast_note
    return replace(check, contrast_note=spelling_contrast_note(question, result, word))


def _choice_contrast(question, result, cue, sentence, word, *, focus=""):
    from ..learning_questions import has_single_choice_answer

    choices = question.get("choices")
    answer = question.get("answer")
    entered = result.get("answered_text", result.get("answer"))
    if not isinstance(choices, (list, tuple)) or entered not in choices:
        return None
    right = entered == answer
    if result.get("correct") is not right or result.get("outcome") != ("correct" if right else "incorrect"):
        return None
    if not has_single_choice_answer(question):
        return None
    options = choices if right else (answer, entered)

    def order(value):
        return sha256((question["prompt"] + value).encode()).digest()

    return LocalChoice(cue, sentence, answer, tuple(sorted(options, key=order)), f"{word} · {answer}", focus=focus)


def _clean(value):
    return normalize("NFC", value.strip()).removesuffix("。")


def substitution_checks(question, entered):
    """Offer only contrasts explicitly covered by the installed answer table.

    A kana word like にほんご can begin immediately after the day. Try both
    boundaries and require exactly one reviewed interpretation of all four forms.
    """
    from ..answer_policy.source import policy_for
    from ..learning_questions import typed_answer_normal

    if not yesterday_past_task(question) or not isinstance(entered, str):
        return ()
    text = _clean(entered)
    if not re.fullmatch(r"[一-鿿々ぁ-ゖァ-ヺー、]{1,160}(?:ました|ます)", text):
        return ()
    days = re.findall("昨日|きのう", text)
    if len(days) != 1:
        return ()
    day, = days
    ending = "ます" if text.endswith("ます") else "ました"
    start, _, tail = text.removesuffix(ending).partition(day)
    normal = typed_answer_normal(question)
    policy = policy_for(question, normal=normal)
    accepted = {normal(a) for a in policy.accepted if isinstance(a, str)}
    reviewed = {normal(a) for a, note in policy.row_feedback if note.strip()}
    wrong = {normal(a) for a in policy.known_wrong if isinstance(a, str)}
    matches = []
    for particle in ("", "に"):
        if not tail.startswith(particle):
            continue
        rest = tail.removeprefix(particle)
        prefix = start + day
        right = normal(prefix + rest + "ました")
        others = {normal(prefix + p + rest + e) for p, e in (("に", "ました"), ("", "ます"), ("に", "ます"))}
        if (right in accepted and right not in wrong and len(others) == 3
                and others <= reviewed and not others & accepted and normal(text) in others):
            matches.append((particle, rest))
    if len(matches) != 1:
        return ()
    particle, rest = matches[0]
    checks = []

    def add(title, sentence, right, other):
        seed = f"{question.get('id')}/{title}".encode()
        pair = (right, other) if sha256(seed).digest()[0] % 2 else (other, right)
        checks.append(LocalChoice(title, sentence, right, pair, sentence.replace("（　）", right)))

    if particle:
        sentence = start + "（　）" + rest + ("…" if ending == "ます" else "ました。")
        add("选时间表达", sentence, day, day + "に")
    if ending == "ます":
        add("选礼貌过去式", start + day + rest + "（　）。", "ました", "ます")
    return tuple(checks)


def _fixed_stems(question, before):
    """The exact stem before the gap, optionally with its anchored reading."""
    stem = re.search(r"([一-鿿々]+)([ぁ-ゖ]{0,5})$", before)
    if not stem:
        return ()
    from ..question_readings import prompt_readings, question_entry

    spellings = [stem[0]]
    # Some target readings are intentionally hidden before submission. After
    # grading we can use the verified span of this exact, unchanged prompt.
    entry = question_entry(question)
    located = entry and entry["fields"].get("prompt")
    if located and located[0] == question.get("prompt"):
        for start, end, reading, _ in located[1]:
            if (start, end) == stem.span(1):
                return [stem[0], reading + stem[2]]
    for start, end, reading in prompt_readings(question, set()):
        if (start, end) == stem.span(1):
            spellings.append(reading + stem[2])
    return spellings


def _ending_feedback(question, original, entered, answers):
    """Contrast literal endings only. Never infer a conjugation class from a spelling."""
    source = re.fullmatch(r"([一-鿿々]+)([ぁ-ゖ]+)", original)
    if not source:
        return None
    base, old = source.groups()
    target = _clean(question["answer"])
    if not target.startswith(base):
        return None
    new = target[len(base):]
    if not re.fullmatch("[ぁ-ゖ]+", new) or new == old:
        return None
    # Recognise a kana spelling only when both the prompt annotation and the
    # reviewed alternatives support the same unchanged part.
    before = question["prompt"].partition(original)[0]
    for stem in _fixed_stems(question, before + base):
        if stem + new not in answers:
            continue
        if entered == stem + old:
            return f"你写的是原来的形式。对照词尾「{old} → {new}」。"
        for ending in ("ます", "ない"):
            if new.endswith(ending) and entered == stem + old + ending:
                return f"你在原词后直接加了「{ending}」。对照词尾「{old} → {new}」。"
    return None


# Literal contrasts for a single verb. The reviewed answer supplies the ending,
# never a conjugation guessed from the learner's spelling or from the dictionary form.
_TE_ENDINGS = {
    "って": ("て", "うて", "るて", "つて", "いて", "りて", "ちて"),
    "いて": ("くて", "きて", "って"),
    "んで": ("んて", "むて", "みて", "ぶて", "びて", "ぬて", "にて"),
}


def _te_contrast(question, entered, answers):
    task = question.get("task")
    target = question.get("target_id")
    te_lesson = isinstance(target, str) and target.startswith("grammar:te_form:")
    if (not isinstance(task, str) or not ("て形" in task or te_lesson)
            or not re.fullmatch("[一-鿿々ぁ-ゖァ-ヺー]+", entered)):
        return None
    matches = set()
    for answer in answers:
        if (target == "grammar:te_form:ichidan_irregular" and len(answer) > 1
                and answer.endswith("て") and not answer.endswith(("って", "いて"))):
            stem = answer[:-1]
            if entered in (stem + "って", stem + "るて"):
                matches.add((entered[len(stem):], "て"))
        for ending, variants in _TE_ENDINGS.items():
            if not answer.endswith(ending) or len(answer) <= len(ending):
                continue
            stem = answer[:-len(ending)]
            if entered.startswith(stem) and entered[len(stem):] in variants:
                matches.add((entered[len(stem):], ending))
    if len(matches) != 1:
        return None
    old, new = matches.pop()
    if new == "って" and old in ("て", "つて"):
        return f"这里要用小「っ」。对照词尾「{old} → って」。"
    if (old, new) == ("んて", "んで"):
        return "这里用浊音「で」。对照词尾「んて → んで」。"
    return f"对照这个动词的て形词尾「{old} → {new}」。"


def _rewrite_feedback(question, entered, answers):
    task = question.get("task")
    prompt = question.get("prompt")
    cue = local_transform_cue(question)
    if not isinstance(task, str) or not isinstance(prompt, str) or not cue:
        return None
    terms = re.findall("「([^「」]+)」", task)
    if not terms and cue[1] == "只写动词":
        final = re.search(r"(([一-鿿々]+)[ぁ-ゖ]+)。?$", prompt)
        if final and _clean(question["answer"]).startswith(final[2]):
            terms = [final[1]]
    if len(terms) != 1 or prompt.count(terms[0]) != 1:
        return None
    prefix, _, suffix = prompt.partition(terms[0])
    if hint := _ending_feedback(question, terms[0], entered, answers):
        return hint
    if not prefix and not _clean(suffix):
        return None
    if task.startswith("用て形把两句连成一句") and suffix.startswith("。"):
        suffix = "、" + suffix[1:].lstrip()
    if any(entered == _clean(prefix + answer + suffix) for answer in answers):
        return "你写了整句。这题只输入改动的部分。"
    return None


def reviewed_gap_check(question, entered, retry):
    """Reuse one authored blank and a marked contrast. Never put arbitrary input on buttons."""
    from ..answer_policy.source import policy_for
    from ..learning_questions import typed_answer_normal

    slot = "（　）"
    if (not retry or retry[1].count(slot) != 1 or not isinstance(entered, str)
            or question.get("family") != "grammar" or question.get("ability") != "application"
            or not isinstance(question.get("id"), str) or not question["id"]):
        return ()
    normal = typed_answer_normal(question)
    policy = policy_for(question, normal=normal)
    given = _clean(entered)
    approved = {normal(a) for a in policy.accepted if isinstance(a, str)}
    if normal(given) in approved:
        return ()
    wrong = {a for a, note in policy.row_feedback if isinstance(a, str) and note.strip()
             and a in policy.known_wrong and _clean(a) == given}
    if not wrong:
        return ()
    choices = set()
    for right in _answer_forms(question):
        if normal(right) not in approved:
            continue
        if {right, given} in ({"が", "を"}, {"に", "で"}):
            choices.add(("助词", right))
    if not choices:
        focus = {"grammar:ability:potential": "可能形", "grammar:usage:rareru_potential": "可能形",
                 "grammar:volitional:form": "意志形"}.get(question.get("target_id"))
        right = question.get("answer")
        if (not focus or not isinstance(right, str) or normal(right) not in approved
                or not all(re.fullmatch(r"[一-鿿々ぁ-ゖ]{2,10}", s) for s in (right, given))
                or right[0] != given[0] or right == given):
            return ()
        choices.add((focus, right))
    if len(choices) != 1:
        return ()
    focus, right = choices.pop()
    options = (right, given) if sha256(question["id"].encode()).digest()[0] % 2 else (given, right)
    sentence = retry[1]
    return (LocalChoice("选" + focus, sentence, right, options, sentence.replace(slot, right), focus=focus),)


def verb_ending_check(question, entered, retry):
    """A reviewed て/た-form contrast with a common stem and an unchanged continuation."""
    from ..answer_policy.source import policy_for
    from ..learning_questions import typed_answer_normal

    cid = str(question.get("target_id"))
    continuations = {
        "grammar:verb:ta": ("",),
        "grammar:te_iru:progressive": ("います", "いました", "いる", "いた"),
        "grammar:request:te_kudasai": ("ください",),
    }
    tails = ("",) if cid.startswith("grammar:te_form:") else continuations.get(cid)
    if (not tails or not retry or not isinstance(entered, str) or not isinstance(question.get("id"), str)
            or not question["id"]
            or question.get("family") != "grammar" or question.get("ability") != "application"):
        return ()
    given = _clean(entered)
    if not re.fullmatch(r"[一-鿿々ぁ-ゖ]{2,14}", given):
        return ()
    normal = typed_answer_normal(question)
    policy = policy_for(question, normal=normal)
    if (normal(given) not in {normal(a) for a in policy.known_wrong if isinstance(a, str)}
            or not any(note.strip() and normal(a) == normal(given) for a, note in policy.row_feedback)):
        return ()
    approved = {normal(a) for a in policy.accepted if isinstance(a, str)}
    if normal(given) in approved:
        return ()
    # Keep an actual common stem. Do not convert a kana stem to kanji or
    # infer a conjugation class, and never reuse arbitrary free text as an option.
    past = cid == "grammar:verb:ta"
    endings = ("んだ", "った", "いた", "いだ", "した", "た") if past else ("んで", "って", "いて", "いで", "して", "て")
    pairs = set()
    for target in _answer_forms(question):
        if normal(target) not in approved or not re.fullmatch(r"[一-鿿々ぁ-ゖ]{2,14}", target):
            continue
        tail = next((t for t in tails if target.endswith(t) and given.endswith(t)), None)
        if tail is None:
            continue
        verb = target.removesuffix(tail)
        ending = next((part for part in endings if verb.endswith(part)), None)
        if not ending:
            continue
        stem = verb[:-len(ending)]
        if not stem or not given.startswith(stem):
            continue
        wrong = given.removesuffix(tail)[len(stem):]
        if re.fullmatch("[ぁ-ゖ]?[ただ]" if past else "[ぁ-ゖ]?[てで]", wrong) and wrong != ending:
            pairs.add((stem, ending, wrong, tail))
    if len(pairs) != 1:
        return ()
    stem, ending, wrong, tail = pairs.pop()
    slot = "（　）"
    prompt = retry[1]
    gap = stem + slot + tail
    sentence = prompt.replace(slot, gap) if prompt.count(slot) == 1 else gap
    options = (ending, wrong) if sha256(question["id"].encode()).digest()[0] % 2 else (wrong, ending)
    focus = "た形词尾" if past else "て形词尾"
    return (LocalChoice("选" + focus, sentence, ending, options, sentence.replace(slot, ending), focus=focus),)


def reviewed_error_retry(question):
    """A public writing task to recall after hiding a specific known-wrong explanation."""
    from ..question_presentation import has_public_prompt, question_presentation, response_instruction, response_operation

    meta = question.get("practice")
    if (question.get("kind") not in ("grammar_cloze", "grammar_transform", "controlled_sentence_production")
            or question.get("input_mode") != "text" or not has_public_prompt(question)
            or any(question.get(k) for k in ("guided", "ai_generated", "personal_rubric", "requires_audio",
                                             "choices", "options"))
            or not isinstance(meta, dict) or meta.get("reviewed") is not True or meta.get("schema_version") != 1
            or meta.get("scaffold") != "retrieval"):
        return None
    retry = recall_prompt(question)
    if not retry:
        presentation = question_presentation(question)
        if response_operation(question, presentation) != "write_sentence" or presentation.get("fold_hint"):
            return None
        cue, _ = response_instruction(question, presentation)
        if not cue or not question.get("prompt"):
            return None
        retry = cue, question["prompt"]
    # Even reviewed tasks can include an example identical to the requested response.
    if any(answer and answer in _clean(part) for answer in _answer_forms(question) for part in retry):
        return None
    return retry


def unconfirmed_kana_hint(question, result):
    """Show the written difference, without treating an unlisted answer as a mistake."""
    if (question.get("family") != "word" or question.get("guided")
            or result.get("unresolved_reason") != "other_form" or result.get("correct") is not None
            or not _visible_retry(question, result)):
        return None
    from ..answer_policy.overlay import fold_katakana
    from ..answer_policy.source import shown_near_miss
    found = shown_near_miss(question, result.get("answered_text"), unconfirmed=True)
    if not found:
        return None
    differences = []
    for reference, entered in found.pairs:
        if fold_katakana(reference) == fold_katakana(entered):
            continue
        if not entered:
            differences.append(f"少了「{reference}」")
        elif not reference:
            differences.append(f"多了「{entered}」")
        else:
            differences.append(f"「{reference}」处写了「{entered}」")
    return f"和示范「{found.target}」相比，" + "，".join(differences) + "。"


def unconfirmed_gap_prompt(question, result):
    """A second look at an unlisted form. Never use it as a distractor or infer an error."""
    text = result.get("answered_text")
    if (result.get("outcome") != "unresolved" or result.get("correct") is not None
            or result.get("unresolved_reason") != "other_form" or not _visible_retry(question, result)
            or question.get("strict") or question.get("guided") or question.get("kind") not in _GAP_KINDS
            or not isinstance(text, str) or not text.strip() or not typed_gap_parts(question)):
        return None
    forms = _answer_forms(question)
    if not forms or _clean(text) in forms:
        return None
    return recall_prompt(question)


def recall_prompt(question):
    """The original public task for an optional, unscored second look."""
    task = question.get("task")
    prompt = question.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or not isinstance(task, str) or not task.strip():
        return None
    if cue := local_transform_cue(question):
        return cue[0], prompt
    if partial := reviewed_partial_completion_cue(question):
        return partial, prompt
    if question.get("kind") in _GAP_KINDS and typed_gap_parts(question):
        from ..question_presentation import question_presentation, response_instruction

        presentation = question_presentation(question)
        if presentation.get("fold_hint"):
            # The stored task can contain the translation hidden on the question page.
            cue, _ = response_instruction(question, presentation)
            hint = presentation["folded_hint"]
            return (cue, prompt) if cue and cue != task and hint not in cue else None
        return task, prompt
    return None


def _answer_forms(question):
    alternatives = question.get("accepted_answers")
    values = list(alternatives) if isinstance(alternatives, (list, tuple)) else []
    values.append(question.get("answer"))
    return tuple(dict.fromkeys(_clean(value) for value in values
                               if isinstance(value, str) and _clean(value)))


def _includes_fixed_text(parts, entered, answers):
    from ..question_presentation import gap_line_parts

    def copied(left, right):
        # Sentence punctuation alone can be part of a valid answer.
        return (any(char.isalnum() for char in left + right)
                and any(entered == _clean(left + answer + right) for answer in answers))

    before, _, after = parts
    if "\n" in before or "\n" in after:
        # The learner may have copied one turn, with or without its speaker label.
        left, _, right = gap_line_parts(parts)
        labelled = before.rsplit("\n", 1)[-1]
        if copied(left, right) or (labelled != left and copied(labelled, right)):
            return True
    return copied(before, after)


def whole_gap_response(question, text):
    """A literal filled sentence in an archived single-blank answer, never a new grade."""
    if (not question or question.get("kind") not in _GAP_KINDS or question.get("guided")
            or question.get("ai_generated") or question.get("personal_rubric")
            or not isinstance(text, str) or not text.strip()):
        return False
    parts = typed_gap_parts(question)
    if not parts:
        return False
    answers = _answer_forms(question)
    entered = _clean(text)
    return entered not in answers and _includes_fixed_text(parts, entered, answers)


def scope_feedback(question, result):
    """Explain a literal response boundary or an unchanged form after grading."""
    if (question.get("kind") not in _GAP_KINDS
            or result.get("outcome") not in ("incorrect", "unresolved") or result.get("correct") is True):
        return None
    text = result.get("answered_text", result.get("answer"))
    if not isinstance(text, str) or not text.strip():
        return None
    answers = _answer_forms(question)
    entered = _clean(text)
    if not answers or entered in answers:
        return None
    segments = reviewed_segment_parts(question)
    if segments and entered == "".join(segments):
        return "你写了整个表达。这题只输入括号里缺少的部分。"
    parts = typed_gap_parts(question)
    if not parts:
        if question.get("kind") == "grammar_transform" and isinstance(question.get("answer"), str):
            hint = _rewrite_feedback(question, entered, answers)
            if hint or not local_transform_cue(question):
                return hint
            if result.get("outcome") == "incorrect" and result.get("correct") is False:
                return _te_contrast(question, entered, answers)
        return None
    before, _, after = parts
    if _includes_fixed_text(parts, entered, answers):
        return "你写了整句。这题只输入括号里的部分。"
    ending = re.match(r"(?:でした|です|ます|ました)(?=[。、！？\s]|$)", after)
    stems = _fixed_stems(question, before)
    for answer in answers:
        if ending and entered == answer + ending[0]:
            return f"空后已有「{ending[0]}」，只输入空里的部分。"
        for stem in stems:
            if ending and entered == stem + answer + ending[0]:
                return "空前的词干和空后的句尾都已给出，只输入中间的部分。"
            if entered == stem + answer:
                return "空前的词干已给出，只输入空里的部分。"
    if (question.get("kind") in ("grammar_cloze", "grammar_transform") and result.get("outcome") == "incorrect"
            and result.get("correct") is False):
        return _te_contrast(question, entered, answers)
    return None

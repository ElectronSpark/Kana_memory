"""Explain an exact response boundary after grading. No new grade or error attribution."""
from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
import re
from unicodedata import normalize

from ..question_presentation import (local_transform_cue, reviewed_partial_completion_cue, reviewed_segment_parts,
                                     typed_gap_parts, yesterday_past_task)
from .answer_display import LocalChoice


def meaning_recheck(question, result):
    """Replay only a reviewed public kana prompt. Keep the context for homophones."""
    from ..question_presentation import kana_meaning_prompt

    if (question.get("guided") or result.get("assisted") or result.get("revealed")
            or result.get("diagnostic_needs_teaching") or result.get("initial_diagnostic")):
        return None
    prompt = kana_meaning_prompt(question)
    return _choice_contrast(question, result, *prompt) if prompt else None


def _grammar_miss(question, result):
    from ..question_presentation import has_public_prompt

    presentation = result.get("presentation")
    if (question.get("kind") != "grammar_meaning" or question.get("family") != "grammar"
            or question.get("input_mode") != "choice" or question.get("strict") is not True
            or not has_public_prompt(question) or question.get("requires_audio") or question.get("guided")
            or result.get("correct") is not False or result.get("revealed") or result.get("assisted")
            or result.get("initial_diagnostic") or result.get("diagnostic_needs_teaching")
            or (isinstance(presentation, dict) and presentation.get("translation_opened") is True)):
        return None
    meta = question.get("practice")
    if (not isinstance(meta, dict) or meta.get("schema_version") != 1 or meta.get("reviewed") is not True
            or meta.get("scaffold") != "recognition"):
        return None
    return meta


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
    return check if check and not any(option in prompt for option in check.options) else None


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
    verdict, _, reason = check.answer.partition("，")
    if any(option.partition("，")[0] != verdict for option in check.options):
        return check
    reasons = tuple(option.partition("，")[2].strip() for option in check.options)
    if len(set(reasons)) != 2:
        return None
    return LocalChoice(f"选「{verdict}」的理由", prompt, reason.strip(), reasons, check.answer, focus="理由")


def grammar_recheck(question, result):
    """Revisit only the marked function of an expression, with the same sentence and choices."""
    from ..question_presentation import grammar_context_focus, question_presentation

    meta = _grammar_miss(question, result)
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
    return check if check and not any(option in prompt for option in check.options) else None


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
    if question.get("kind") in ("grammar_cloze", "grammar_transform", "vocab_usage") and typed_gap_parts(question):
        return task, prompt
    return None


def scope_feedback(question, result):
    """Explain a literal response boundary or an unchanged form after grading."""
    if (question.get("kind") not in ("grammar_cloze", "grammar_transform", "vocab_usage")
            or result.get("outcome") not in ("incorrect", "unresolved") or result.get("correct") is True):
        return None
    text = result.get("answered_text", result.get("answer"))
    if not isinstance(text, str) or not text.strip():
        return None
    alternatives = question.get("accepted_answers")
    values = list(alternatives) if isinstance(alternatives, (list, tuple)) else []
    values.append(question.get("answer"))
    answers = tuple(dict.fromkeys(_clean(value) for value in values
                                  if isinstance(value, str) and _clean(value)))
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
    if any(entered == _clean(before + answer + after) for answer in answers):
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

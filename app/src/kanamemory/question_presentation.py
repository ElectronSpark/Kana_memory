"""Small, read-only question cues derived solely from public authored fields.

Unknown instructions remain intact. This is neither a new question format nor
an annotation/speech authorization: answers never supply highlighting anchors.
A kind's form_cue may add only a form category of the canonical answer (a
copula gap's negation/tense), never answer text.

Known Chinese translation cues move to folded_hint (the text) under a short
Japanese cue. The screen shows that text directly under the cue unless fold_hint
is True; only then is it one tap away. Formal practice records opening
separately from the assistance flag and grade.
"""
from collections.abc import Mapping
import re

from .question_kind_registry import KindPresentation
from .question_kinds import REGISTRY, grammar_audio_meaning
from .question_kinds.vocab_context import CONTEXT_CHOICE_TASK, CONTEXT_WORD_BANK_TASK
from .question_kinds.vocab_text import READING as READING_CUE


_RESPONSE_LABELS = frozenset({
    "读音", "选读音", "补一处", "选填空", "整句", "重排", "改错", "听音", "听句", "听对话", "选义", "选句意", "选作用",
    "只写动词", "只写动词到句尾", "只写改后的部分", "只写地点和助词", "写整个名词短语",
    "选写法", "写原形", "写整词",
})


def prominent_instruction(text: object) -> bool:
    """Whether the operation cue should stand out above its controls."""
    return isinstance(text, str) and text.split(" · ", 1)[0] in _RESPONSE_LABELS


FILL_GAP, WORD = "穴埋め", "単語"
# Every kind's cues are its registered presenter (question_kinds/<family>);
# a kind without one keeps its task as written.
_GENERIC = KindPresentation()
# Chinese-free context word choice: one gap, or several gaps sharing a word bank.
CONTEXT_CHOICE, CONTEXT_WORD_BANK = CONTEXT_CHOICE_TASK, CONTEXT_WORD_BANK_TASK
# Known translation cues of folding kinds, whichever kind shows them.
_HINT_PATTERNS = (
    (r"补全句子：(?P<hint>.+)", FILL_GAP),
    (r"按给定意思补全句子：(?P<hint>.+)", FILL_GAP),
    (r"本课词：(?P<hint>.+)", WORD),
)
KANA_FILL_GAP = "かなで穴埋め"
# The "word by its meaning" task family (brief J6 R9): its two frames, the meaning X in “ ”, ‘ ’ or " ".
_WORD_BY_MEANING = re.compile(
    r"(?:用本课表示(?:“(?P<xa>[^”]+)”|‘(?P<xb>[^’]+)’|\"(?P<xc>[^\"]+)\")的单词补全"
    r"|填入表示(?:“(?P<xd>[^”]+)”|‘(?P<xe>[^’]+)’|\"(?P<xf>[^\"]+)\")的本课单词)(?P<rest>.*)", re.DOTALL)
_KANA_INSTRUCTION, _FREE_INSTRUCTIONS = "用假名作答", ("可写汉字或假名", "可写假名或汉字")
_SEPARATORS, _OPEN, _CLOSE = "，,。；;", "（(「『", "）)」』"


def _rest_segments(rest):
    """The rest of a word-by-meaning task cut at top-level commas and full stops; None: unbalanced brackets."""
    segments, current, depth = [], [], 0
    for char in rest:
        if char in _OPEN:
            depth += 1
        elif char in _CLOSE:
            depth -= 1
            if depth < 0:
                return None
        if depth == 0 and char in _SEPARATORS:
            segments.append("".join(current))
            current = []
            continue
        current.append(char)
    if depth:
        return None
    segments.append("".join(current))
    return [segment.strip() for segment in segments if segment.strip()]


def _bracketed(segment):
    """The text inside a segment that is one outer （…） / (…) pair, else None."""
    if len(segment) < 2 or segment[0] not in "（(" or segment[-1] not in "）)":
        return None
    depth = 0
    for index, char in enumerate(segment):
        depth += char in _OPEN
        depth -= char in _CLOSE
        if depth == 0 and index < len(segment) - 1:
            return None
    return segment[1:-1].strip()


def word_by_meaning_task(task, *, choice):
    """(cue, line) of a "word by its meaning" task, or None when the task fits neither frame.

    The frames 「用本课表示 X 的单词补全…」 and 「填入表示 X 的本课单词…」 (X in “ ”, ‘ ’ or " "). The input
    instruction gives the cue and is not shown: 「用假名作答」 gives かなで穴埋め; 「可写汉字或假名」, no
    instruction or a choice question give 穴埋め. Everything else the line says limits the answer and is
    kept as a form hint: the line is X, then each hint, joined by 「 · 」, a hint that is one bracketed
    group without its outer brackets. Pure; reads no answer.
    """
    if not isinstance(task, str):
        return None
    match = _WORD_BY_MEANING.fullmatch(task.strip())
    if match is None:
        return None
    meaning = next(match[key] for key in ("xa", "xb", "xc", "xd", "xe", "xf") if match[key] is not None).strip()
    segments = _rest_segments(match["rest"])
    if segments is None or not meaning:
        return None
    kana, hints = False, []
    for segment in segments:
        # An instruction may carry a bracketed hint right after it: 「用假名作答（不用「きれい」）」.
        for instruction in (_KANA_INSTRUCTION, *_FREE_INSTRUCTIONS):
            if segment.startswith(instruction):
                kana = kana or instruction == _KANA_INSTRUCTION
                segment = segment[len(instruction):].strip()
                break
        if not segment:
            continue
        inner = _bracketed(segment)
        hints.append(inner if inner else segment)
    cue = FILL_GAP if choice or not kana else KANA_FILL_GAP
    return cue, " · ".join([meaning, *hints])


# Japanese study cues: every presenter's study cues and verbatim study tasks
# (Registry.study_cues), plus the folded-hint cues above. Pinned by
# test_question_kind_registry against its former literal value.
_JAPANESE_CUES = REGISTRY.study_cues() | {cue for _, cue in _HINT_PATTERNS} | {KANA_FILL_GAP}
# In these families the whole task is the translation of the sentence.
_TRANSLATION_TASK_FAMILIES = {"contextual_completion", "multi_gap", "dialogue_response"}


def _kind_presentation(kind):
    spec = REGISTRY.get(kind)
    return spec.presenter if spec is not None and spec.presenter is not None else _GENERIC


def _folded_translation(question, presentation, task):
    """(cue, hint) when a known cue is only a translation, otherwise None."""
    if not presentation.folds_translation or not task:
        return None
    for pattern, cue in _HINT_PATTERNS:
        match = re.fullmatch(pattern, task, re.DOTALL)
        if match:
            return cue, match["hint"]
    # A choice question: its stored input mode says so (a snapshot without one: it has options).
    mode = question.get("input_mode", question.get("response"))
    by_meaning = word_by_meaning_task(task, choice=mode == "choice" or mode is None and bool(question.get("choices")))
    if by_meaning is not None:
        return by_meaning
    if question.get("kind") == "grammar_cloze" and (
            task in _GENERIC_CLOZE_HINT_TASKS or task in _LOCAL_CLOZE_TASKS):
        return None    # Keep these input constraints in the main cue.
    if question.get("kind") == "grammar_cloze" and (
            task == "用假名补全句子（用过去普通体）。"
            or task.startswith(("不要填空", "不用填空", "不必填空", "用本课词翻译", "补全后写出"))):
        # A family-level translation fallback must not fold the requested form or
        # turn an explicit different operation into a request for just one gap.
        return None
    practice = question.get("practice")
    if isinstance(practice, Mapping) and practice.get("task_family") in _TRANSLATION_TASK_FAMILIES:
        return FILL_GAP, task
    return None


def _policy_folds(question):
    """The effective answer policy's fold mark (the overlay row of the question's own template)."""
    from .answer_policy.source import question_row
    row = question_row(question)
    return row is not None and row.get("fold") is True


_GAP_SENTENCE_KINDS = frozenset({"controlled_sentence_production", "grammar_transform", "targeted_correction"})
_ONE_GAP = re.compile(r"（[\s　]*）")
_GAP_SENTENCE_TASKS = (r"补全句子：(?P<hint>.+)", r"按给定意思补全句子：(?P<hint>.+)")
_PRODUCTION_GAPS = {
    "用假名补全句子": "补一处 · 假名",
    "用假名补全": "补一处 · 假名",
    "用「ないで」补全句子（只填括号部分，用假名）": "补一处 · 用「ないで」 · 假名",
    "补全对话": "补一处 · 对话",
}


def _typed_production(question):
    return (has_public_prompt(question) and not question.get("requires_audio")
            and question.get("input_mode", question.get("response")) in ("text", "typing", "free_text")
            and not question.get("choices") and not question.get("options"))


_INFLECTION_GAP_CUES = {
    "用本课的礼貌形补全（写假名）。": "本课礼貌形 · 假名",
    "用假名补全动词的词典形。": "动词词典形 · 假名",
}


def gap_sentence_task(question):
    """(hint, gap span) of a production question that is a sentence with one blank, else None (brief J6 R10).

    A controlled_sentence_production, grammar_transform or targeted_correction question whose prompt holds
    exactly one gap （　） and whose task is 「补全句子：X」 or 「按给定意思补全句子：X」 is shown as a cloze:
    the cue 穴埋め, X under it, the gap highlighted. Display only; its answer and judging do not change.
    """
    if not isinstance(question, Mapping) or question.get("kind") not in _GAP_SENTENCE_KINDS:
        return None
    prompt, task = question.get("prompt"), question.get("task")
    if not isinstance(prompt, str) or not isinstance(task, str):
        return None
    frame, sep, hint = task.strip().partition("：")
    if any(word in hint for word in ("整句", "完整句", "全句")):
        return None
    gaps = list(_ONE_GAP.finditer(prompt))
    if len(gaps) != 1:
        return None
    if question.get("kind") == "controlled_sentence_production" and _typed_production(question):
        if frame in _PRODUCTION_GAPS and sep and hint.strip():
            gap = gaps[0]
            return hint.strip(), {"start": gap.start(), "end": gap.end(), "quote": gap.group()}
    for pattern in _GAP_SENTENCE_TASKS:
        match = re.fullmatch(pattern, task.strip(), re.DOTALL)
        if match and match["hint"].strip():
            gap = gaps[0]
            return match["hint"].strip(), {"start": gap.start(), "end": gap.end(), "quote": gap.group()}
    return None


def hint_folds(question):
    """Whether the Chinese hint waits behind a button instead of being shown (rule T4).

    Exactly when the question has a folded hint and its effective answer policy says fold: the
    content marks it answerable from the Japanese context alone (answer_overlay ``fold``). Nothing
    else folds; the template field hint_policy is not read.
    """
    return question_presentation(question)["fold_hint"]


def _template_hint(question):
    """Read-only Chinese sentence hint for reorder/cloze questions, without changing snapshots."""
    if question.get("kind") not in {"grammar_reorder", "grammar_cloze"}:
        return ""
    from .learning_questions import template_hint
    return template_hint(question if isinstance(question, dict) else dict(question))


_GENERIC_CLOZE_HINT_TASKS = frozenset({
    "选出填入（　）最合适的一项。",
    "用假名补全句子。",
})
_KANA_CLOZE_CONSTRAINT_PREFIXES = ("用假名补全句子", "用普通体，用假名补全句子")


def _apply_template_hint(question, result, task):
    """Surface an authored Chinese sentence hint before answering (display only; never reads hint_policy)."""
    kind = question.get("kind")
    if kind == "grammar_reorder":
        if not result["folded_hint"]:
            hint = _template_hint(question)
            if hint:
                result["folded_hint"] = hint
        return
    if kind != "grammar_cloze":
        return
    hint = _template_hint(question)
    if not hint:
        return
    stripped = task.strip()
    if stripped == "选出填入（　）最合适的一项。":
        result["instruction"] = FILL_GAP
        result["folded_hint"] = hint
    elif stripped == "用假名补全句子。":
        result["instruction"] = KANA_FILL_GAP
        result["folded_hint"] = hint
    elif stripped.startswith(_KANA_CLOZE_CONSTRAINT_PREFIXES):
        result["instruction"] = stripped
        result["folded_hint"] = hint
    elif not result["folded_hint"]:
        result["folded_hint"] = hint


def _finish(result, question):
    result["instruction_role"] = "study" if result["instruction"] in _JAPANESE_CUES else "ui"
    if question.get("input_mode") == "multi_cloze" and result["folded_hint"].strip() in {"填空", "填空。"}:
        result["folded_hint"] = ""
    result["fold_hint"] = bool(result["folded_hint"]) and _policy_folds(question)
    return result


def has_public_prompt(question):
    return (isinstance(question, Mapping) and question.get("prompt_visible") is not False
            and not any(question.get(key) for key in ("audio_only", "has_hidden_transcript", "audio_text")))


def reviewed_kana_span(question, task_family):
    """One public, reviewed kana target at its original position in a choice task."""
    if (not has_public_prompt(question) or question.get("input_mode") != "choice"
            or not question.get("choices") or question.get("requires_audio")):
        return None
    practice = question.get("practice")
    if (not isinstance(practice, dict) or practice.get("reviewed") is not True
            or practice.get("task_family") != task_family or practice.get("schema_version") != 1):
        return None
    spans = practice.get("target_spans")
    if not isinstance(spans, list) or len(spans) != 1 or not isinstance(spans[0], dict):
        return None
    span = spans[0]
    start, end, word = span.get("start"), span.get("end"), span.get("quote")
    prompt = question.get("prompt")
    if (not isinstance(prompt, str) or not isinstance(word, str) or not word
            or type(start) is not int or type(end) is not int or not 0 <= start < end <= len(prompt)
            or prompt[start:end] != word or not all("ぁ" <= c <= "ゖ" or "ァ" <= c <= "ヺ" or c == "ー" for c in word)):
        return None
    return span


def nuance_instruction(question):
    """Preserve what is being compared, including in previously queued public questions."""
    meta, prompt = question.get("practice"), question.get("prompt")
    if (question.get("kind") != "grammar_meaning" or question.get("input_mode") != "choice"
            or not has_public_prompt(question) or question.get("requires_audio")
            or not isinstance(meta, Mapping) or meta.get("schema_version") != 1
            or meta.get("reviewed") is not True or meta.get("task_family") != "nuance_contrast"
            or meta.get("scaffold") != "recognition" or not isinstance(prompt, str)):
        return None
    spans = meta.get("target_spans")
    if not isinstance(spans, list) or len(spans) != 1 or not isinstance(spans[0], Mapping):
        return None
    start, end, quote = (spans[0].get(key) for key in ("start", "end", "quote"))
    if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(prompt)
            or prompt[start:end] != quote or not quote.strip()):
        return None
    task = question.get("task")
    old = "这句话中，本课的表达起什么作用？"
    pair = re.fullmatch(r"「([^「」\r\n]+)」と「([^「」\r\n]+)」", prompt.strip())
    if pair:
        first, second = pair.groups()
        if first.strip() == second.strip():
            return None
        if "・" in first and "・" in second and quote in (first, second):
            cue = f"其中「{quote}」在日语汉字字形上有什么特点？"
            if task == cue or (question.get("target_id") == "grammar:zh_ja:shinjitai_shapes"
                               and task == f"句中「{quote}」在这句话里表达什么？"):
                return cue, "辨汉字字形"
        cue = "这两句在语气或用法上有什么区别？"
        if (task in (cue, old) and any(quote in text for text in pair.groups())
                and all("・" not in text and re.search("[ぁ-ゖァ-ヺ]", text) for text in pair.groups())):
            return cue, "辨用法差异"
    cue = "选出符合题意的说法。"
    if (task in (cue, old) and f"「{quote}」" in prompt
            and prompt.endswith(("怎么回？", "什么意思？", "的是什么？", "差在哪？", "哪项说法正确？"))):
        return cue, "选合适说法"
    return None


def grammar_context_focus(question, presentation):
    """Match the reviewed expression, including explicitly paired, non-adjacent parts."""
    meta = question.get("practice")
    if (question.get("kind") != "grammar_meaning" or question.get("input_mode") != "choice"
            or not has_public_prompt(question) or question.get("requires_audio") or question.get("audio_text")
            or not isinstance(meta, Mapping) or meta.get("reviewed") is not True
            or meta.get("schema_version") != 1 or meta.get("scaffold") != "recognition"
            or meta.get("task_family") not in ("grammar_in_context", "low_vocab_grammar_meaning", "grammar_meaning_choice")
            or presentation.get("folded_hint")):
        return None
    spans = presentation.get("target_spans")
    if (not isinstance(spans, list) or len(spans) not in (1, 2) or spans != meta.get("target_spans")
            or not all(isinstance(span, Mapping) and isinstance(span.get("quote"), str)
                       and span["quote"].strip() for span in spans)):
        return None
    if len(spans) == 2:
        left, right = spans
        if (left["quote"] == right["quote"] or type(left.get("end")) is not int
                or type(right.get("start")) is not int or left["end"] >= right["start"]
                or any("／" in span["quote"] for span in spans)):
            return None
    word = "／".join(span["quote"] for span in spans)
    if word == question.get("prompt"):
        return None
    task = question.get("task")
    if task in (f"句中「{word}」的作用是什么？", f"句中「{word}」起什么作用？",
                f"句中「{word}」有什么作用？", f"句中「{word}」对应本课的什么作用？"):
        return "作用"
    if task in (f"句中「{word}」是什么意思？", f"句中「{word}」表达什么？", f"句中「{word}」表达什么意思？",
                f"句中「{word}」表示什么意思？", f"句中「{word}」在这句话里表达什么？"):
        return "含义"
    return None


def usage_judgment_cue(question):
    """Identify a reviewed judgment task from both poles of its public choices, never the key."""
    meta = question.get("practice")
    choices = question.get("choices")
    if (question.get("kind") != "grammar_meaning" or question.get("input_mode") != "choice"
            or not has_public_prompt(question) or question.get("requires_audio")
            or not isinstance(meta, Mapping) or meta.get("schema_version") != 1
            or meta.get("reviewed") is not True or meta.get("task_family") != "usage_judgment"
            or meta.get("scaffold") != "recognition" or not isinstance(choices, (tuple, list))
            or not 2 <= len(choices) <= 6 or not all(isinstance(option, str) for option in choices)
            or len(set(choices)) != len(choices)):
        return None
    heads = set()
    for option in choices:
        head, _, reason = option.partition("，")
        if not reason.strip():
            return None
        heads.add(head)
    if heads == {"得体", "不妥"}:
        cue = "这个场景下这样表达恰当吗？"
    elif heads in ({"对", "不对"}, {"用对了", "用错了"}):
        cue = "这种说法对不对？"
    else:
        return None
    task = question.get("task")
    if task in ("这个场景下这样表达恰当吗？", "这种说法对不对？"):
        return task
    return cue if task == "这句话中，本课的表达起什么作用？" else None


def marked_spelling_prompt(question):
    """Mark only the reviewed occurrence, with no extra hint or choices."""
    if (question.get("kind") != "vocab_orthography" or question.get("task") != "选出标记词的写法。"
            or question.get("strict") is not True or question.get("guided")):
        return None
    span = reviewed_kana_span(question, "contextual_orthography")
    if not span or question["practice"].get("scaffold") != "recognition":
        return None
    sentence = question["prompt"]
    if "【" in sentence or "】" in sentence or question_presentation(question)["folded_hint"]:
        return None
    word = span["quote"]
    return sentence[:span["start"]] + "【" + word + "】" + sentence[span["end"]:], word


def kana_meaning_prompt(question):
    """Keep the original sentence and reviewed occurrence for panels without span rendering."""
    cue = kana_meaning_cue(question)
    if not cue or question_presentation(question)["folded_hint"]:
        return None
    span = question["practice"]["target_spans"][0]
    word, sentence = span["quote"], question["prompt"]
    if sentence.find(word) != sentence.rfind(word):
        # This panel has no span renderer. Keep the reviewed occurrence
        # distinct even when matches overlap, as in ははは先生です。
        # A single kana can also be a particle elsewhere in the same
        # sentence. An exact substring match cannot verify which sense it has.
        if len(word) == 1 or "【" in sentence or "】" in sentence:
            return None
        sentence = sentence[:span["start"]] + "【" + word + "】" + sentence[span["end"]:]
    return cue, sentence, word


def kana_meaning_cue(question):
    """Only shorten an exact reviewed task with an unambiguous public target."""
    span = reviewed_kana_span(question, "kana_form_meaning")
    if not span or question.get("kind") != "vocab_meaning":
        return None
    prompt, word = question["prompt"], span["quote"]
    task = question.get("task")
    if prompt == word and task in (f"「{word}」在本课中的意思是？", f"选出「{word}」的意思。"):
        return "选本课词义"
    if prompt == word:
        return None
    # Some older reviewed tasks refer to the highlighted span alone.
    # Do not lose its position when the same reading occurs twice.
    unique = prompt.find(word) == prompt.rfind(word)
    if unique and task == "句中假名量词对应本课的哪个意思？":
        return f"选本课量词义 ·「{word}」"
    if task in (f"句中「{word}」原形在本课的意思是？", f"句中「{word}」的原形在本课中的意思是？"):
        return f"选原形的本课词义 ·「{word}」"
    if (task in (f"句中「{word}」在本课中的意思是？", f"句中「{word}」对应本课的哪个意思？",
                 f"句中「{word}」在本课的意思是？", f"「{word}」在本课中的意思是？") or (unique and task in (
                     "句中标出的词在本课中的意思是？",
                     "选出标记词在本课中的意思。", "句中假名词在本课中的意思是？", "句中画线部分在本课中的意思是？"))):
        return f"选本课词义 ·「{word}」"
    if (task in (f"句中「{word}」的意思是？", f"句中「{word}」是什么意思？",
                 f"句中「{word}」对应哪个意思？", f"句中「{word}」在这里的意思是？")
            or (unique and task in ("标记部分在这里是什么意思？", "句中画线部分在本句中的意思是？"))):
        return f"选句中词义 ·「{word}」"
    return None


def question_presentation(question):
    """Keep a minimal operation cue, indispensable constraints and exact focus.

    Frozen legacy sentence-reading questions encode their target in a known
    public instruction. Only an unambiguous occurrence can replace that text.
    Valid explicit spans may identify one of several identical occurrences.
    """
    if not isinstance(question, Mapping):
        return {"instruction": "", "target_spans": [], "folded_hint": "", "fold_hint": False,
                "instruction_role": "ui"}
    task = question.get("task", "")
    task = task if isinstance(task, str) else ""
    kind, prompt = question.get("kind"), question.get("prompt", "")
    if (kind == "listening_comprehension" and question.get("audio_text")
            and task.startswith("听未练过的新短句回答：")):
        # A template cannot establish that this learner has never heard the sentence.
        task = "听句子回答：" + task.removeprefix("听未练过的新短句回答：")
    result = {"instruction": task, "target_spans": [], "folded_hint": "", "fold_hint": False,
              "instruction_role": "ui"}
    if not isinstance(prompt, str):
        return result
    public = has_public_prompt(question)
    gap_sentence = gap_sentence_task(question) if public else None
    if gap_sentence is not None:
        result.update(instruction=FILL_GAP, folded_hint=gap_sentence[0], target_spans=[gap_sentence[1]])
        return _finish(result, question)
    roles = question.get('text_roles')
    instruction_prompt = (isinstance(roles, Mapping) and roles.get('prompt') == 'ui'
        or _kind_presentation(kind).prompt_is_instruction
        or isinstance(question.get('practice'), Mapping)
        and question['practice'].get('task_family') == 'translation_wordbank')
    if public and question.get("practice") is not None:
        from .learning_questions import validate_practice
        try:
            practice = validate_practice(question, target_id=question.get("target_id"))
        except (ValueError, KeyError, TypeError):
            return _finish(result, question)
        # Translation stimuli and category labels are instructions. Their
        # publication anchors must not turn Chinese into Japanese study text.
        result["target_spans"] = practice["target_spans"] if practice and not instruction_prompt else []
        partial = reviewed_partial_completion_cue(question, practice)
        if partial:
            result["instruction"] = partial
            return _finish(result, question)
    presentation = _kind_presentation(kind)
    for pattern in presentation.quoted_tasks:
        match = re.fullmatch(pattern, task)
        if not match:
            continue
        word = match["word"]
        spans = result["target_spans"]
        whole_prompt_span = (
            len(spans) == 1
            and spans[0].get("start") == 0
            and spans[0].get("end") == len(prompt)
            and spans[0].get("quote") == prompt
        )
        if public and (not spans or whole_prompt_span):
            positions = [m.start() for m in re.finditer("(?=" + re.escape(word) + ")", prompt)]
            if len(positions) == 1:
                start = positions[0]
                spans = [{"start": start, "end": start + len(word), "quote": word}]
        if spans and all(span["quote"] == word for span in spans):
            result.update(target_spans=spans, instruction=presentation.quoted_cue)
        return _finish(result, question)
    if (question.get("input_mode", "choice") == "choice"
            and task in {"选择最符合本题语境的答案。", "选择最符合语境的答案。"}):
        result["instruction"] = ""
        return _finish(result, question)
    focused, plain = dict(presentation.focused_tasks), dict(presentation.plain_tasks)
    if result["target_spans"] and task in focused:
        result["instruction"] = focused[task]
    elif task in plain:
        result["instruction"] = plain[task]
    elif presentation.task_cue is not None:
        cue = presentation.task_cue(task)
        if cue:
            # A probe page (probe_rules.bare_view) shows nothing of the item's own meaning: 読み alone (J6 R6).
            result["instruction"] = (cue.split(" · ", 1)[0] if question.get("probe_view") is True
                                     and cue.startswith(READING_CUE + " · ") else cue)
    folded = _folded_translation(question, presentation, task)
    if folded and result["instruction"] == task:
        result["instruction"], result["folded_hint"] = folded
    _apply_template_hint(question, result, task)
    if presentation.form_cue is not None:
        cue_question = question
        if kind == "vocab_usage" and question.get("input_mode") == "text":
            from .answer_policy.source import question_row
            row = question_row(question)
            extra = row.get("accepted") if isinstance(row, Mapping) else None
            if isinstance(extra, list) and extra:
                base = list(question.get("accepted_answers")
                            or ([question["answer"]] if question.get("answer") else []))
                cue_question = {**question, "accepted_answers": [*base, *extra]}
        cue = presentation.form_cue(cue_question, result["instruction"])
        if cue:
            result["instruction"] = cue
    return _finish(result, question)


def question_instruction(question):
    return question_presentation(question)["instruction"]


_LOCAL_CLOZE_TASKS = {
    "补全句子。": "",
    "用假名补全句子。": "假名",
    "用一个假名补全句子。": "一个假名",
    "用本课形式补全句子（写假名）。": "本课形式 · 假名",
    "用假名补全句子（本课形式）。": "本课形式 · 假名",
    "用假名补全句子（礼貌体）。": "礼貌体 · 假名",
    "用普通体补全句子。": "普通体",
    "用普通体，用假名补全句子。": "普通体 · 假名",
}
_PARTIAL_COMPLETION_FAMILIES = frozenset({"partial_segment_completion", "initial_mora_completion"})
_SEGMENT_COMPLETION_TASK = re.compile(
    r"按「(?P<segments>[ぁ-ゖ｜]+)」三段结构，只填入(?P<part>开头|中间|末尾)缺失的\s*"
    r"(?P<count>[1-9][0-9]?)\s*个平假名(?P<note>（注意长音）|（前后已给出，勿重复输入）)?。"
)
_INITIAL_COMPLETION_TASK = re.compile(
    r"用平假名补全「[^「」\n]+?（(?P<reading>[ぁ-ゖ]+)）」前面缺失的\s*"
    r"(?P<count>[1-9][0-9]?)\s*个假名（后面的「(?P<suffix>[ぁ-ゖ]+)」已给出(?:，勿重复输入)?）。"
)


def reviewed_partial_completion_cue(question, practice=None):
    """Replace a recognized authored answer quote with its public input constraints."""
    raw = question.get("practice")
    if (not isinstance(raw, Mapping) or raw.get("task_family") not in _PARTIAL_COMPLETION_FAMILIES
            or question.get("kind") not in {"grammar_cloze", "vocab_usage"}
            or question.get("input_mode", question.get("response")) != "text"
            or question.get("choices") or question.get("options") or question.get("prompt_visible") is False
            or any(question.get(key) for key in ("audio_text", "audio_only", "has_hidden_transcript"))):
        return None
    if practice is None:
        from .learning_questions import validate_practice
        try:
            practice = validate_practice(question, target_id=question.get("target_id"))
        except (ValueError, KeyError, TypeError):
            return None
    if not isinstance(practice, Mapping):
        return None
    prompt, task = question.get("prompt"), question.get("task")
    if not isinstance(prompt, str) or not isinstance(task, str):
        return None
    gaps = list(_ONE_GAP.finditer(prompt))
    if len(gaps) != 1 or practice["target_spans"] != [
            {"start": gaps[0].start(), "end": gaps[0].end(), "quote": gaps[0].group()}]:
        return None
    before, after = prompt[:gaps[0].start()], prompt[gaps[0].end():]
    if practice["task_family"] == "partial_segment_completion":
        match = _SEGMENT_COMPLETION_TASK.fullmatch(task)
        if match:
            segments = match["segments"].split("｜")
            index = {"开头": 0, "中间": 1, "末尾": 2}[match["part"]]
            count = int(match["count"])
            if (len(segments) == 3 and all(segments) and len(segments[index]) == count
                    and before.endswith("".join(segments[:index]))
                    and after.startswith("".join(segments[index + 1:]))):
                note = " · 注意长音" if match["note"] == "（注意长音）" else ""
                return f"补一处 · {count} 个平假名{note}"
    else:
        match = _INITIAL_COMPLETION_TASK.fullmatch(task)
        if match:
            suffix, count = match["suffix"], int(match["count"])
            if (after.startswith(suffix) and match["reading"].endswith(suffix)
                    and len(match["reading"]) == count + len(suffix)):
                return f"补一处 · {count} 个平假名"
    return None


def reviewed_segment_parts(question):
    """The three authored pieces around a validated gap, for post-answer practice only."""
    if not reviewed_partial_completion_cue(question):
        return None
    match = _SEGMENT_COMPLETION_TASK.fullmatch(question["task"])
    if not match:
        return None
    segments = match["segments"].split("｜")
    index = {"开头": 0, "中间": 1, "末尾": 2}[match["part"]]
    if question.get("answer") != segments[index]:
        return None
    return "".join(segments[:index]), segments[index], "".join(segments[index + 1:])


_FULL_SENTENCE_TASK = re.compile(
    r"(?:(?P<detail>.+?)[，。；]\s*)?写出(?:改后的|修改后的)?"
    r"(?:整句(?:表达)?|完整句子|连好的句子|合成后的句子)(?P<note>（[^（）\n]+）)?。?"
)
_REWRITE_SCOPES = {
    "只写动词": "只写动词",
    "写出动词即可": "只写动词",
    "只写动词部分": "只写动词",
    "只写出改后的动词": "只写动词",
    "只写出改后的动词部分": "只写动词",
    "只写出改后的动词（汉字或平假名均可）": "只写动词 · 汉字或平假名",
    "只写动词到句尾": "只写动词到句尾",
    "只写改后部分": "只写改后的部分",
    "只写改后的部分": "只写改后的部分",
    "写出改后的部分": "只写改后的部分",
    "写出替换后的部分": "只写改后的部分",
    "只写地点和助词": "只写地点和助词",
    "写出整个名词短语": "写整个名词短语",
}
_REWRITE_TASK = re.compile(r"(?P<rule>[^\n]{1,150})[，；](?P<scope>[^，；。\n]+)。")
_TE_JOIN_TASK = re.compile(r"用て形把两句连成一句[。，]只写「(?P<verb>[^「」\n]{1,60})」改成的形式。")
_SENTENCE_PARTS = re.compile(
    r"(?P<terms>[ぁ-ゖァ-ヺー一-鿿々]{1,32}(?:／[ぁ-ゖァ-ヺー一-鿿々]{1,32}){1,5})。"
    r"(?P<rule>(?:用|句末用|句尾用|以「|表达|把两个时间作对比)[^。\n]{1,90})。"
)


def local_transform_cue(question, *, annotated=None):
    """The visible instruction and field scope of an explicit local rewrite."""
    if not _typed_production(question) or question.get("kind") != "grammar_transform":
        return None
    task = question.get("task")
    if not isinstance(task, str):
        return None
    if task == "て形；只写标出的动词。":
        # The optional retry shows plain text without the original highlight.
        # Carry just the single public source verb across both presentations.
        from .learning_questions import validate_practice
        try:
            practice = validate_practice(question, target_id=question.get("target_id"))
        except (KeyError, TypeError, ValueError):
            return None
        if not practice or practice["task_family"] != "grammar_transform":
            return None
        spans = practice["target_spans"]
        prompt = question.get("prompt")
        if len(spans) != 1 or not isinstance(prompt, str):
            return None
        verb = spans[0]["quote"]
        if not re.fullmatch("[一-鿿々ぁ-ゖァ-ヺー]{1,32}", verb) or prompt.count(verb) != 1:
            return None
        return f"只写动词 · 「{verb}」的て形", "只写动词的て形"
    join = _TE_JOIN_TASK.fullmatch(task)
    if join:
        verb = join["verb"]
        prompt = question.get("prompt")
        if not isinstance(prompt, str) or verb not in prompt:
            return None
        marked = _TE_JOIN_TASK.fullmatch(annotated) if annotated else None
        if marked and re.sub(r"（[ぁ-ゖァ-ヺー]+）", "", marked["verb"]) == verb:
            verb = marked["verb"]
        return f"只写动词 · 「{verb}」的て形", "只写动词的て形"
    match = _REWRITE_TASK.fullmatch(task)
    if not match or match["scope"] not in _REWRITE_SCOPES:
        return None
    rule = match["rule"]
    if any(word in rule for word in ("整句", "完整句", "不用写", "不必写", "不要写", "或只写")):
        return None
    tail = task[len(rule):]
    if annotated and annotated.endswith(tail):
        rule = annotated[:-len(tail)]
    scope = _REWRITE_SCOPES[match["scope"]]
    return f"{scope} · {rule}", scope


def _sentence_recipe(question, task, annotated):
    """Reorder an authored list of building blocks and its sentence constraint, preserving readings."""
    practice = question.get("practice")
    prompt = question.get("prompt")
    if (question.get("kind") != "controlled_sentence_production" or not isinstance(practice, Mapping)
            or practice.get("task_family") != "controlled_sentence_production"
            or not isinstance(prompt, str) or not prompt.strip() or _ONE_GAP.search(prompt)
            or "＿" in prompt or "_" in prompt or task != question.get("task")):
        return None
    match = _SENTENCE_PARTS.fullmatch(task)
    if not match or re.search(
        "只|仅|局部|部分|短语|词组|单词|词尾|不必|无需|空格|不用写|不要写|补全|填空", match["rule"]
    ):
        return None
    terms, rule = match["terms"], match["rule"]
    if annotated and annotated.count("。") == 2 and annotated.endswith("。"):
        terms, rule = annotated[:-1].split("。")
    return f"整句 · {rule}\n{terms}"


_SENTENCE_SUBSTITUTION = re.compile(
    r"将「(?P<old>[^「」\r\n]{1,40})」替换为「(?P<new>[^「」\r\n]{1,40})」，改写并输入完整日语句子。"
)
_PAST_SUBSTITUTION = re.compile(
    r"把句中的「(?P<old>[^「」\r\n]{1,40})」换成昨天「(?P<new>[^「」\r\n]{1,40})」，"
    r"保持原有的礼貌过去时态，写出改后的完整日语句子（注意助词去留）。"
)


def _sentence_substitution(question):
    if question.get("kind") != "grammar_transform" or not _typed_production(question):
        return None
    task, prompt = question.get("task"), question.get("prompt")
    if not isinstance(task, str) or not isinstance(prompt, str) or _ONE_GAP.search(prompt):
        return None
    match = _SENTENCE_SUBSTITUTION.fullmatch(task) or _PAST_SUBSTITUTION.fullmatch(task)
    if (not match or prompt.count(match["old"]) != 1 or match["new"] in prompt
            or not all(re.fullmatch("[一-鿿々ぁ-ゖァ-ヺー]+", term) for term in match.groups())):
        return None
    return match


def yesterday_past_task(question):
    """Both the time expression and the tense must be explicit in the public task."""
    match = _sentence_substitution(question)
    return (match is not None and match.re is _PAST_SUBSTITUTION and match["new"] in {"昨日", "きのう"}
            and question["prompt"].removesuffix("。").endswith("ました"))


def sentence_substitution_cue(question, *, annotated=None):
    """A public, unambiguous substitution that requires rewriting the whole sentence."""
    match = _sentence_substitution(question)
    if not match:
        return None
    marked = match.re.fullmatch(annotated) if annotated else None
    if marked and all(re.sub(r"（[ぁ-ゖァ-ヺー]+）", "", m) == t for m, t in zip(marked.groups(), match.groups())):
        match = marked
    if match.re is _PAST_SUBSTITUTION:
        return f"整句 · 把「{match['old']}」换成昨天「{match['new']}」\n保留礼貌过去式，注意助词去留。"
    return f"整句 · 把「{match['old']}」换成「{match['new']}」"


def writing_cue(question, text, *, annotated=None):
    """Keep the decision tied to the original public text, never to the answer or added furigana."""
    if question.get("kind") not in ("grammar_transform", "controlled_sentence_production") or not _typed_production(question):
        return None
    if text == FILL_GAP and gap_sentence_task(question):
        frame = question["task"].strip().partition("：")[0]
        return _PRODUCTION_GAPS.get(frame, "补一处"), "ui", "fill_gap"
    if text == question.get("task") and (cue := sentence_substitution_cue(question, annotated=annotated)):
        return cue, "ui", "write_sentence"
    local = local_transform_cue(question, annotated=annotated)
    if local:
        return local[0], "ui", None
    recipe = _sentence_recipe(question, text, annotated)
    if recipe:
        return recipe, "ui", "write_sentence"
    match = _FULL_SENTENCE_TASK.fullmatch(text)
    if match:
        if annotated:
            match = _FULL_SENTENCE_TASK.fullmatch(annotated) or match
        constraints = "".join(part for part in (match["detail"], match["note"]) if part)
        return (f"整句 · {constraints}" if constraints else "整句"), "ui", "write_sentence"
    return None


def response_instruction(question, presentation=None, *, reading_focus=None):
    """Short visible action for a supported control, plus its text role."""
    text, role, _ = _response_description(question, presentation, reading_focus=reading_focus)
    return text, role


def response_operation(question, presentation=None):
    """The recognized answer scope, independent of the displayed wording."""
    return _response_description(question, presentation)[2]


def typed_gap_parts(question):
    """Split one public blank for the native course input, using the written stimulus alone."""
    if (not has_public_prompt(question) or question.get("requires_audio")
            or question.get("input_mode") not in ("text", "typing", "free_text")
            or question.get("choices") or question.get("options")):
        return None
    prompt = question.get("prompt")
    if not isinstance(prompt, str):
        return None
    gaps = list(_ONE_GAP.finditer(prompt))
    if len(gaps) != 1:
        return None
    # These authored cloze tasks name the missing inflection explicitly.
    task = question.get("task")
    inflection = question.get("kind") == "grammar_cloze" and isinstance(task, str) and task in _INFLECTION_GAP_CUES
    if not inflection and response_operation(question) != "fill_gap":
        return None
    gap = gaps[0]
    if "\n" in gap.group() or "\r" in gap.group():
        return None
    before, after = prompt[:gap.start()], prompt[gap.end():]
    return (before, gap.group(), after) if before.strip() or after.strip() else None


_GAP_WORD_FORM = re.compile(
    r"用本课表示“(?P<meaning>[^“”\r\n]+)”的(?P<word>词语|名词|动词|单词|い形容词|形容词|副词)"
    r"(?:的?(?P<form>て形|礼貌形|礼貌过去式|礼貌体过去式|适当形式|基本形|词典形))?补全，用假名作答。"
)
_GAP_SCENE = re.compile(
    r"(?P<scene>[^“”\r\n]+[。？])填入表示“(?P<meaning>[^“”\r\n]+)”的本课动词"
    r"（(?P<form>假名）（用词典形|假名，用礼貌形|ます形，汉字或假名|ます形，用假名作答)）。"
)


def _word_gap_instruction(text):
    """Separate the required form from the meaning without guessing from a solution."""
    if not text or _rest_segments(text) is None:
        return None
    match = _GAP_WORD_FORM.fullmatch(text)
    if match:
        word = match["word"] if match["word"] not in ("词语", "单词") else "词"
        form = f" · {match['form']}" if match["form"] else ""
        return f"补一处 · 假名{form}", f"本课{word} · {match['meaning']}"
    match = _GAP_SCENE.fullmatch(text)
    if match:
        form = {
            "假名）（用词典形": "假名 · 词典形", "假名，用礼貌形": "假名 · 礼貌形",
            "ます形，汉字或假名": "汉字或假名 · ます形", "ます形，用假名作答": "假名 · ます形",
        }[match["form"]]
        return f"补一处 · {form}", f"本课动词 · {match['meaning']}\n{match['scene']}"
    match = re.fullmatch(r"用本课表示“([^“”\r\n]+)”的片假名单词补全。", text)
    if match:
        return "补一处 · 片假名", f"本课词 · {match[1]}"
    match = re.fullmatch(r"用(て形|基本形|词典形)补全“([^“”\r\n]+)”，填假名。", text)
    if match:
        return f"补一处 · 假名 · {match[1]}", match[2]
    match = re.fullmatch(r"用本课词汇补全“([^“”\r\n]+)”，用假名作答。", text)
    if match:
        return "补一处 · 假名", f"本课词 · {match[1]}"
    return None


def typed_gap_instruction(question, view):
    """Put known inflection requirements on the native course cue and retain any separate hint."""
    text, role, hint, folded = view
    task = question.get("task")
    if (question.get("kind") == "vocab_usage" and text == "补一处" and not folded and hint == task
            and isinstance(task, str) and task.endswith("（只用平假名作答）。")
            and _reviewed_completion(question, task, contextual=True)):
        return "补一处 · 只写平假名", "ui", task.removesuffix("（只用平假名作答）。") + "。", False
    if (question.get("kind") == "vocab_usage" and not hint and not folded
            and isinstance(task, str) and _reviewed_completion(question, task)):
        # Parse what was actually rendered: keep inline readings in the scene.
        compact = _word_gap_instruction(text)
        if compact and (text == task or _word_gap_instruction(task)):
            return compact[0], "ui", compact[1], False
    if question.get("kind") != "grammar_cloze" or not isinstance(task, str):
        return view
    rule = _INFLECTION_GAP_CUES.get(task)
    if rule is None or text not in ("补一处", FILL_GAP, task):
        return view
    if hint == task:
        hint, folded = "", False
    return f"补一处 · {rule}", "ui", hint, folded


_RECALL_TASKS = {
    "请用平假名写出本课所学的代词（3 个假名）。": ("写本课代词 · 3 个平假名", "只输入平假名"),
    "请用平假名写出本课所学的代词。": ("写本课代词 · 平假名", "只输入平假名"),
    "写出该词的平假名读音（只写平假名）。": ("读音 · 只写平假名", "只输入平假名"),
    "写出对应的日语假名读音。": ("读音 · 假名", "输入假名读音"),
    "写出本课单词，用假名作答。": ("写整词 · 假名", "输入整个词的假名"),
    "写出本课学的单词。": ("写整词", "输入整个词"),
    "写出本课所学的单词基本形，可用本课汉字写法或假名。": ("写原形 · 汉字或假名", "输入单词原形"),
}


def recall_input_cue(question):
    """Only exact public tasks decide the recall form, never the spelling of the answer."""
    if (not has_public_prompt(question) or question.get("kind") != "vocab_recall"
            or question.get("input_mode", question.get("response")) not in ("text", "typing", "free_text")):
        return None
    task = question.get("task")
    if not isinstance(task, str):
        return None
    if task in _RECALL_TASKS:
        return _RECALL_TASKS[task]
    practice = question.get("practice")
    if (not isinstance(practice, Mapping) or practice.get("schema_version") != 1
            or practice.get("reviewed") is not True or practice.get("task_family") != "kana_reading_recall"
            or practice.get("scaffold") != "retrieval" or question.get("choices") or question.get("options")):
        return None
    if task == "请用平假名写出该词的标准读音（4 个假名，注意长音）。":
        return "读音 · 4 个平假名，注意长音", "只输入平假名"
    # Keep the public sense, including nested qualifiers. Only remove a
    # repeated noun gloss if the *whole* prompt already supplies it.
    match = re.fullmatch(
        r"写出该词（(?P<label>[一-鿿/]{1,16})“(?P<gloss>[^“”\n。]{1,64})”"
        r"(?P<scope>，非[一-鿿]{1,16}|（[^（）\n。]{1,48}）)?）对应的日语平假名读音。", task)
    if not match or re.search(r"[ぁ-ゖァ-ヺー]", task):
        return None
    label, gloss, scope = match.groups()
    detail = label
    if not label.endswith(("名词", "代词")) or gloss != question.get("prompt"):
        detail += f"“{gloss}”"
    return "读音 · 只写平假名 · " + detail + (scope or ""), "只输入平假名"


def _reviewed_completion(question, text, *, contextual=False):
    """An explicit single-gap direction can carry extra inflection or register requirements."""
    if not _typed_production(question) or text != question.get("task") or not text:
        return False
    practice = question.get("practice")
    if (not isinstance(practice, Mapping) or practice.get("reviewed") is not True
            or practice.get("schema_version") != 1):
        return False
    allowed = {
        "vocab_usage": ("contextual_completion",) if contextual else ("vocab_usage", "polite_form_completion"),
        "grammar_cloze": ("contextual_completion",),
    }
    if practice.get("task_family") not in allowed.get(question.get("kind"), ()):
        return False
    if re.search(r"整句|(?<!补)全句|完整|原句|(?:不要|不用|不|无需|不必)(?:填|补全)|两处|多处|标记|重写|改写|翻译", text):
        return False
    if question["kind"] == "vocab_usage" and (
        text.startswith("本课词（な形容词，只写这个词）：")
        or re.fullmatch(r"“[^”]+”单字（不用「[^」]+」），写假名。", text)
        or re.fullmatch(r"用本课表示“[^”]+”的动词（[^（）]+），用假名作答。", text)
    ):
        return True
    return bool(re.search(r"补全|填入|填空|填假名|填“|^填四拍假名", text))


def _response_description(question, presentation, *, reading_focus=None):
    """Use approved cues and exact frames, retaining the original text for unfamiliar tasks."""
    if presentation is None:
        presentation = question_presentation(question)
    text, role = presentation["instruction"], presentation["instruction_role"]
    if not isinstance(question, Mapping):
        return text, role, None
    mode = question.get("input_mode", question.get("response", "choice"))
    kind = question.get("kind")
    head, _, detail = text.partition(" · ")
    if kind == "vocab_recall":
        recall = recall_input_cue(question)
        if recall:
            return recall[0], "ui", None
        if (mode in ("text", "typing", "free_text") and has_public_prompt(question)
                and question.get("task") == "标记部分的基本形是？" and presentation["target_spans"]):
            return "写原形 · 标记处", "ui", None
    if mode == "choice":
        if kind in ("grammar_meaning", "grammar_audio_meaning"):
            judgment = usage_judgment_cue(question)
            if judgment and not presentation.get("folded_hint"):
                return judgment, "ui", "judge_usage"
            nuance = nuance_instruction(question)
            if nuance and not presentation.get("folded_hint"):
                return nuance[0], "ui", "compare_usage"
            if focus := grammar_context_focus(question, presentation):
                cue = "选作用" if focus == "作用" else "选义"
                if len(presentation["target_spans"]) == 2:
                    cue += " · 两处合看"
                return cue, "ui", "choose_meaning"
            meta = question.get("practice")
            if (isinstance(meta, Mapping) and meta.get("task_family") == "reading_recognition"
                    and meta.get("reviewed") is True and meta.get("scaffold") == "recognition"):
                if (kind == "grammar_audio_meaning" and question.get("audio_text")
                        and text == grammar_audio_meaning.HEARD_TASK):
                    return "听句 · 选读音", "ui", "listen_choice"
                spans = presentation["target_spans"]
                if (kind == "grammar_meaning" and has_public_prompt(question) and len(spans) == 1
                        and text == f"句中「{spans[0]['quote']}」正确的假名读音是什么？"):
                    return "选读音 · 标记处", "ui", "choose_reading"
        if has_public_prompt(question):
            practice = question.get("practice")
            prompt = question.get("prompt")
            if (not text and question.get("task") == "" and isinstance(practice, Mapping)
                    and practice.get("reviewed") is True and practice.get("scaffold") == "recognition"
                    and isinstance(prompt, str) and prompt.strip() and question.get("choices")):
                # Old reviewed packs include choice tasks with an explicitly empty instruction.
                # Derive the action from the public exercise shape, never from the solution.
                if (kind == "grammar_cloze" and practice.get("task_family") == "sentence_cloze"
                        and len(_ONE_GAP.findall(prompt)) == 1):
                    return "选填空", "ui", "choose_gap"
                if (kind == "grammar_meaning" and practice.get("task_family") == "contextual_meaning"
                        and not _ONE_GAP.search(prompt)):
                    return "选句意", "ui", "choose_meaning"
            if kind == "reading_comprehension" and question.get("task") == "选出整句的意思。":
                return "选句意", "ui", "choose_meaning"
            if kind == "vocab_orthography":
                if question.get("task") == "选出标记词的写法。" and presentation["target_spans"]:
                    return "选写法 · 标记处", "ui", "choose_spelling"
                if question.get("task") == "选择对应的常用写法。":
                    return "选写法 · 常用", "ui", "choose_spelling"
        if kind in {"vocab_meaning", "grammar_meaning"} and text == "意味":
            if kind == "vocab_meaning" and presentation["target_spans"]:
                return "选义 · 标记处", "ui", "choose_meaning"
            if kind == "grammar_meaning" and "作用" in (question.get("task") or ""):
                return "选作用", "ui", "choose_meaning"
            return "选义", "ui", "choose_meaning"
        if kind == "grammar_meaning" and text == "文の意味":
            return "选句意", "ui", "choose_meaning"
        if kind == "vocab_reading_choice" and text == READING_CUE and has_public_prompt(question):
            return "选读音", "ui", "choose_reading"
        if question.get("audio_text"):
            if kind == "vocab_audio_word" and text in {"", "聞いて、単語を選ぶ"}:
                return "听音 · 选词", "ui", "listen_choice"
            if kind == "listening_comprehension" and text in {"意味", "词义"}:
                return "听句 · 选词义", "ui", "listen_choice"
            if kind == "vocab_audio_meaning" and text == "意味":
                return "听音 · 选义", "ui", "listen_choice"
            if kind == "grammar_audio_meaning":
                tail = "听录音，这里的表达是什么意思？"
                if text.endswith(tail):
                    scene = text[:-len(tail)].strip()
                    if not scene or scene.endswith("。"):
                        return ("听句 · 选义 · " + scene if scene else "听句 · 选义"), "ui", "listen_choice"
                cue = {
                    "听录音，选出句中关键表达的意思。": "听句 · 选义",
                    "听录音，选出句中关键表达的作用。": "听句 · 选作用",
                    "听对话，选出第二句中关键表达的意思。": "听对话 · 选第二句的表达含义",
                }.get(text)
                if cue:
                    return cue, "ui", "listen_choice"
    if mode == "multi_cloze" and has_public_prompt(question) and text in {"", "填空", FILL_GAP, KANA_FILL_GAP}:
        spec = question.get("multi_cloze")
        slots = spec.get("slots") if isinstance(spec, Mapping) else None
        if isinstance(slots, list) and 2 <= len(slots) <= 6:
            return f"选填空 · {len(slots)} 处", "ui", "multi_cloze"
    if mode in {"text", "typing", "free_text"} and kind in {"vocab_reading", "vocab_usage"} and head == READING_CUE:
        if presentation["target_spans"]:
            if reading_focus == "":
                return question.get("task") or text, "ui", "word_reading"
            cue = "读音 · 标记处假名" if reading_focus is None else f"读音 · {reading_focus}的假名"
        else:
            cue = "读音 · 假名"
        return (f"{cue} · {detail}" if detail else cue), "ui", "word_reading"
    if (mode == "reorder" and kind == "grammar_reorder"
            and any(text == cue for _, cue in _kind_presentation(kind).plain_tasks)):
        from .learning_questions import reorder_cue
        choices = question.get("choices")
        source = dict(question, choices=list(choices)) if isinstance(choices, tuple) else question
        cue = "重排 · 第一个词块已给出" if reorder_cue(source) else "重排"
        return cue, "ui", "reorder"
    if mode == "reorder" and kind == "vocab_usage" and not text and has_public_prompt(question):
        practice = question.get("practice")
        blocks = question.get("choices")
        if (isinstance(practice, Mapping) and practice.get("schema_version") == 1
                and practice.get("task_family") == "translation_wordbank" and practice.get("reviewed") is True
                and not question.get("requires_audio") and not question.get("task") and question.get("prompt")
                and isinstance(blocks, (list, tuple)) and len(blocks) >= 2
                and all(isinstance(block, str) and block.strip() for block in blocks)):
            return "重排 · 不用变形", "ui", "reorder"
        return "重排", "ui", "reorder"
    prompt = question.get("prompt")
    if (kind in {"grammar_cloze", "vocab_usage"} and isinstance(prompt, str)
            and question.get("prompt_visible") is not False
            and not any(question.get(key) for key in ("audio_only", "has_hidden_transcript", "audio_text"))
            and len(_ONE_GAP.findall(prompt)) == 1):
        if mode == "choice" and (head == FILL_GAP or text == "选出填入（　）最合适的一项。"):
            return (f"选填空 · {detail}" if detail else "选填空"), "ui", "choose_gap"
        if mode in {"text", "typing", "free_text"}:
            if head == "补一处":
                return text, role, "fill_gap"
            if head in {FILL_GAP, KANA_FILL_GAP}:
                cue = "补一处 · 假名" if head == KANA_FILL_GAP else "补一处"
                return (f"{cue} · {detail}" if detail else cue), "ui", "fill_gap"
            if text in _LOCAL_CLOZE_TASKS:
                detail = _LOCAL_CLOZE_TASKS[text]
                return (f"补一处 · {detail}" if detail else "补一处"), "ui", "fill_gap"
            if _reviewed_completion(question, text):
                # Keep the full direction and its inline kana. Only scope the input field.
                return text, role, "fill_gap"
    return writing_cue(question, text) or (text, role, None)

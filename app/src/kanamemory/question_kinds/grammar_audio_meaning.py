"""Heard expression meaning: listen to the sentence of a meaning question, choose its meaning.

Pure rules: no Toga, database, platform, network or content loading. The kind
has no templates of its own. For an expression lesson (a grammar lesson whose
domain is "expression", nothing else) every reviewed grammar_meaning template
gives the variant with the same number: the same prompt, task, answer, options,
explanation and practice metadata, the fixed task HEARD_TASK (the source's task
names the expression; it stays in the template as source_task only), plus the
audio_text: what the app speaks for that prompt today (TemplateEnv.spoken_prompt)
without speaker labels. The prompt stays in the snapshot so
that both questions show the same sentence units (one sentence per lesson) and
the result page can show the sentence; the question page hides it, as for
every kind that needs audio.

A source whose prompt cannot be spoken as a whole (no spoken text, spoken text
that would carry a Chinese instruction or Latin letters, or an order
translation bound to the visible sentence) keeps its number with an empty
audio_text: learning_questions retires that variant, like the twin of a retired
source, so the numbers of the two kinds always agree. A lesson none of whose
sources can be spoken has no variant at all.
"""
from __future__ import annotations

from collections.abc import Mapping
import re

from ..question_sentences import heard_form, without_speaker_labels

KIND = "grammar_audio_meaning"
SOURCE_KIND = "grammar_meaning"
KINDS = (KIND,)
DOMAIN = "expression"
SPOKEN_FIELD = "audio_text"
# The twin's own default task line: a heard question never prints its sentence or the expression.
HEARD_TASK = "听录音，选出句中关键表达的意思。"
HEARD_ROLE_TASK = "听录音，选出句中关键表达的作用。"
HEARD_REPLY_TASK = "听对话，选出第二句中关键表达的意思。"
# The source's task, kept in the derived template only (learning_questions._derived_source).
SOURCE_TASK_FIELD = "source_task"
_LATIN = re.compile(r"[A-Za-z\uff21-\uff3a\uff41-\uff5a]")
_QUOTED = re.compile(r"「[^」]*」")
_QUOTED_EXPR = re.compile(r"「[^「」]+」|『[^『』]+』")
_CHINESE_PUNCT = re.compile(r"[，；“”‘’]")
_ANY_KANA = re.compile(r"[ぁ-ゖァ-ヺーゝゞヽヾ]")
_SCENE_QUESTION = re.compile(r"^(.*。)\s*(.+)$")

# Chinese instruction words the course writes in its tasks (learning_questions
# keeps the same list for order translations), and Han characters that Japanese
# text never uses (no Shift_JIS form: simplified Chinese).
_INSTRUCTION_WORDS = ("选择", "写出", "请用", "改成", "的意思", "怎么读")
_HAN = re.compile(r"[㐀-䶿一-鿿豈-﫿]")


def _chinese_scenario(text: str) -> bool:
    """Pure check matching answer_speech.is_chinese_narrative without adding an import."""
    if _CHINESE_PUNCT.search(text):
        return True
    outside = without_speaker_labels(_QUOTED_EXPR.sub("", text))
    return not _ANY_KANA.search(outside) and "、" not in outside and len(_HAN.findall(outside)) >= 6


def tests_expression_reading(question: Mapping) -> bool:
    """A written or heard expression can ask for kana even in the meaning pool.

    For support suppression, honour the marker even on an incomplete snapshot.
    Never infer the target from the offered answers.
    """
    if question.get("kind") not in (SOURCE_KIND, KIND):
        return False
    practice = question.get("practice")
    if isinstance(practice, Mapping) and practice.get("task_family") == "reading_recognition":
        return True
    task = question.get("task")
    return (question.get("kind") == SOURCE_KIND and isinstance(task, str)
            and bool(re.fullmatch("句中「[^「」\\r\\n]+」正确的假名读音是什么？", task)))


def eligible(item: Mapping) -> bool:
    """Only a bundled or library expression lesson; never AI or custom text."""
    return (isinstance(item, Mapping) and item.get("family") == "grammar" and item.get("domain") == DOMAIN
            and not item.get("ai_generated") and not str(item.get("id", "")).startswith("local:"))


def chinese_instruction(text: str) -> bool:
    """The spoken text carries a Chinese instruction: an instruction word, or a Han character Japanese lacks."""
    if any(word in text for word in _INSTRUCTION_WORDS):
        return True
    for char in _HAN.findall(text):
        try:
            char.encode("cp932")
        except UnicodeEncodeError:
            return True
    return False


def spoken_text(item: Mapping, raw: Mapping, env) -> str:
    """The twin's audio_text for one source template, or "" when the prompt cannot be spoken as a whole.

    The page's spoken prompt line after line without speaker labels (A：, B：; question_sentences). A raw
    prompt that is a Chinese scenario/narrative (whose optional speaker only reads a quoted Japanese phrase)
    cannot be spoken as a whole because a heard question hides the prompt text; a text with a Chinese
    instruction or with Latin letters (the Japanese voice misreads them) also gives none.
    """
    # An order translation is bound to a visible sentence: a heard question never carries one.
    if (not isinstance(raw, Mapping) or SPOKEN_FIELD in raw or SOURCE_TASK_FIELD in raw
            or "order_translation" in raw):
        return ""
    raw_prompt = raw.get("prompt")
    if (not isinstance(raw_prompt, str) or not raw_prompt.strip()
            or chinese_instruction(raw_prompt) or _chinese_scenario(raw_prompt)):
        return ""
    text = env.spoken_prompt(item, SOURCE_KIND, raw)
    # A Chinese instruction is looked for before the labels go: 「选择意思：…」 has the shape of a label.
    if not isinstance(text, str) or not text.strip() or chinese_instruction(text):
        return ""
    text = without_speaker_labels(text)
    if not text.strip() or chinese_instruction(text) or _LATIN.search(text):
        return ""
    return text


def heard_task(raw: Mapping, spoken: str = "") -> str:
    """Leak-free task line for a heard twin: keeps Chinese scene context, never quotes the heard Japanese."""
    source_task = str(raw.get("task") or "").strip() if isinstance(raw, Mapping) else ""
    prompt = str(raw.get("prompt") or "") if isinstance(raw, Mapping) else ""
    if not source_task:
        return HEARD_TASK
    # Preserve a Chinese scene sentence (e.g. "在失物处，工作人员拿出一把伞。B 的「…」是什么意思？")
    # while redacting any quoted Japanese expression so the heard phrase is never spoiled.
    scene_match = _SCENE_QUESTION.match(source_task)
    if scene_match:
        scene, question = scene_match.group(1).strip(), scene_match.group(2).strip()
        if scene and question and not _QUOTED.search(scene):
            redacted = _QUOTED.sub("这里的表达", question)
            redacted = redacted.replace("的这里的表达", "说的表达")
            candidate = f"{scene}听录音，{redacted}"
            if (not quotes_sentence(prompt, candidate)
                    and (not spoken or not quotes_sentence(spoken, candidate))):
                return candidate
    if "什么作用" in source_task or "起什么作用" in source_task:
        return HEARD_ROLE_TASK
    if source_task.startswith("B 的") and "\n" in prompt:
        return HEARD_REPLY_TASK
    return HEARD_TASK


def twin(item: Mapping, raw: Mapping, env) -> dict:
    """The heard twin of one source template: same fields, a leak-free heard task, the spoken text."""
    if not isinstance(raw, Mapping):
        return {}
    spoken = spoken_text(item, raw, env)
    return dict(raw, task=heard_task(raw, spoken), **{SOURCE_TASK_FIELD: raw.get("task"),
                                                      SPOKEN_FIELD: spoken})


def templates(item: Mapping, spec, env) -> list[dict]:
    """TemplateProvider: one heard twin per source template, same variant numbers; [] when none can be heard."""
    if not eligible(item) or spec.ability not in item.get("abilities", (spec.ability,)):
        return []
    sources = env.source_templates(item, spec.derived_from)
    twins = [twin(item, raw, env) for raw in sources]
    return twins if any(value.get(SPOKEN_FIELD) for value in twins) else []


def quotes_sentence(spoken: str, text: str) -> bool:
    """A page text quotes the heard sentence: a Japanese run (kana or kanji) of two or more characters of
    the text occurs in the sentence, or the text holds three or more running characters of the sentence
    (わかりました beside よくわかりません). A single kana (ね, は) names a particle, not the sentence."""
    if not isinstance(spoken, str) or not isinstance(text, str):
        return False
    if any(len(run) >= 2 and run in spoken for run in _JAPANESE_RUN.findall(text)):
        return True
    return any(run[start:start + 3] in text for run in _JAPANESE_RUN.findall(spoken)
               for start in range(len(run) - 2))


def shown_before_answer(question: Mapping, *texts) -> bool:
    """Reject lines quoting the written stimulus or what is actually played.

    Do not compare against options or the answer. A single particle may be named
    in a rule, but a one-character word can itself be the entire listening task.
    """
    if not isinstance(question, Mapping):
        return True
    kind = question.get("kind")
    if kind != KIND and (kind not in ("vocab_audio_word", "vocab_audio_meaning", "listening_comprehension")
                         or not (question.get("audio_text") or question.get("audio_only")
                                 or question.get("has_hidden_transcript") or question.get("prompt_visible") is False)):
        return True
    lines = tuple(heard_form(text) for text in texts if isinstance(text, str) and text)
    for field in ("prompt", "audio_text"):
        raw = question.get(field)
        if not isinstance(raw, str) or not raw.strip():
            continue
        sentence = heard_form(raw.strip())
        if any(quotes_sentence(sentence, line) for line in lines):
            return False
        if len(sentence) == 2 and any("ぁ" <= c <= "ゖ" for c in sentence) and any(sentence in line for line in lines):
            return False
        if len(sentence) == 1 and any(sentence in _JAPANESE_RUN.findall(line) for line in lines):
            return False
    return True


_JAPANESE_RUN = re.compile(r"[\u3041-\u3096\u30a1-\u30fa\u30fc\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff々]+")


# Presentation metadata only. The original task, prompt and audio are binding
# fields. Never consult the answer, option notes or a learner's choice.
_SPEAKER = re.compile(r"^([AB])\s*[：:]")
_GOALS = {"meaning": "选义", "role": "选作用", "reading": "选读音", "reaction": "选反应",
          "mood": "选心情", "action": "选对方接下来的行动", "intent": "选意图", "ask": "选所问内容"}


def _turn(lines, task, item, raw):
    if any(s in task for s in ("整段", "双方", "两人都", "两处合看")):
        return -1
    speakers = [m[1] if (m := _SPEAKER.match(line)) else None for line in lines]
    named = set(re.findall(r"(?<![A-Za-z])([AB])(?![A-Za-z])", _QUOTED.sub("", task)))
    turns = [i for i, s in enumerate(speakers) if s in named] if len(named) == 1 else []
    ordinal = re.search(r"第\s*([1-9一二三四五六七八九])\s*轮", task)
    if ordinal:
        index = "一二三四五六七八九".find(ordinal[1])
        if index < 0:
            index = int(ordinal[1]) - 1
        return index if index < len(lines) and (not turns or index in turns) else -1
    if len(turns) == 1:
        return turns[0]
    if turns and "最后" in task:
        return turns[-1]
    text = without_speaker_labels("\n".join(lines)).splitlines()
    # Reviewed spans on the written twin are authoritative when unique.
    # In an exchange both people may say the very same greeting.
    meta = raw.get("practice")
    if isinstance(meta, Mapping) and meta.get("reviewed") is True:
        marked = set()
        prompt = "\n".join(lines)
        for span in meta.get("target_spans") or ():
            if not isinstance(span, Mapping):
                continue
            start, end, quote = (span.get(k) for k in ("start", "end", "quote"))
            if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(prompt)
                    or prompt[start:end] != quote or "\n" in quote):
                continue
            match = prompt.count("\n", 0, start)
            if sum(quote in line for line in text) == 1 and (not turns or match in turns):
                if not (text[match].endswith(("か。", "か？"))
                        and any(quote[-3:] in line for line in text[match + 1:])):
                    marked.add(match)
        if marked:
            return next(iter(marked)) if len(marked) == 1 else -1
    quotes = [s[1:-1] for s in _QUOTED.findall(task)]
    for forms in (quotes, *(str(item.get(field) or "").split("／") for field in ("title", "reading"))):
        tokens = [s.split("（")[0].strip("〜～") for s in forms]
        found = [i for i in (turns or range(len(lines))) if any(t and t in text[i] for t in tokens)]
        if len(found) == 1:
            return found[0]
        if found:
            # A question repeats the expression used in a statement.
            statements = [i for i in found if not re.search(r"(?:か[。?？]|[?？])$", text[i])]
            if len(statements) == 1 and all(any(t and t + "か" in text[i] for t in tokens)
                                            for i in found if i not in statements):
                return statements[0]
            return -1
    return -1


def finish(question, raw, item):
    """Store a zero-based *turn*, never the transcript. -1 asks about the exchange."""
    lines = (question.get("prompt") or "").splitlines()
    if (len(lines) < 2 or len(lines) != len((question.get("audio_text") or "").splitlines())
            or not all(without_speaker_labels(line).strip() for line in lines)):
        return
    task = str(raw.get(SOURCE_TASK_FIELD) or "")
    question["heard_turn"] = _turn(lines, task, item, raw)
    question["heard_goal"] = (
        "reading" if tests_expression_reading(question) else "role" if "作用" in task
        else "action" if "接下来" in task else "mood" if "心情" in task
        else "reaction" if "说明" in task else "ask" if "想知道" in task
        else "intent" if "想做" in task else "meaning")


def has_local_task(question):
    """A projected instruction no longer carries the source's turn or intent."""
    return question.get("kind") == KIND and "task" in (question.get("local_edit") or {}).get("fields", ())


def turn_cue(question):
    """A speaker label alone is ambiguous in audio with the labels stripped."""
    if question.get("kind") != KIND or not question.get("requires_audio") or has_local_task(question):
        return ""
    lines = str(question.get("prompt") or "").splitlines()
    index = question.get("heard_turn")
    goal = question.get("heard_goal")
    if (type(index) is not int or not -1 <= index < len(lines) or len(lines) < 2
            or not isinstance(goal, str) or goal not in _GOALS
            or len(lines) != len(str(question.get("audio_text") or "").splitlines())):
        return ""
    if index == -1:
        target = "听整段"
    else:
        label = _SPEAKER.match(lines[index])
        target = f"听第 {index + 1} 轮" + (f"（{label[1]}）" if label else "")
    # 说明 in a preceding scene can describe what was heard, not the question being asked.
    if goal == "reaction" and _retells_previous_turn(question):
        goal = "meaning"
    return target + " · " + _GOALS[goal]


def _retells_previous_turn(question):
    return (question.get("heard_turn") == 1 and question.get("heard_goal") == "reaction"
            and bool(re.fullmatch(r"听对方说明[^，。；「」]+后。听录音，B 说的表达是什么意思？",
                                  str(question.get("task") or "")))
            and str(question.get("prompt") or "").startswith("A：")
            and "\nB：" in question["prompt"] and question["prompt"].count("\n") == 1)


def listening_scene(question, scene):
    """Keep circumstances, not the narrator announcing that the audio follows."""
    if not shown_before_answer(question, scene) or _retells_previous_turn(question):
        return ""
    return re.sub(r"(?<=.)，(?:最后)?这样说。$", "。", scene)


def short_meaning_options(question, options):
    """Compact uneven usage notes only for plain Chinese meanings, never for role or reading tests."""
    meta = question.get("practice")
    if (question.get("kind") != KIND or question.get("heard_goal") != "meaning"
            or not turn_cue(question) or question.get("input_mode") != "choice"
            or "choices" in (question.get("local_edit") or {}).get("fields", ())
            or not isinstance(meta, Mapping) or meta.get("reviewed") is not True
            or meta.get("task_family") not in {"grammar_in_context", "meaning_choice"}
            or question.get("guided") or question.get("personal_rubric") or question.get("ai_generated")
            or not 3 <= len(options) <= 5):
        return ()
    short = []
    for raw, shown in options:
        if raw != shown or not isinstance(raw, str):
            return ()
        match = re.fullmatch(r"([\u4e00-\u9fff，；？！、…]{2,16})(?:（[\u4e00-\u9fff、，]{2,20}）)?", raw)
        if not match:
            return ()
        short.append(match[1])
    stems = [re.sub(r"[，；？！、…]", "", text) for text in short]
    if (any(len(s) < 2 or any(s in t for j, t in enumerate(stems) if i != j) for i, s in enumerate(stems))
            or len({label != short[i] for i, (_, label) in enumerate(options)}) < 2):
        return ()
    return tuple(short)


def turn_spans(question):
    if not turn_cue(question) or question["heard_turn"] < 0:
        return ()
    lines = question["prompt"].splitlines(keepends=True)
    index = question["heard_turn"]
    start = sum(map(len, lines[:index]))
    line = lines[index].rstrip("\r\n")
    return (dict(start=start, end=start + len(line), quote=line),)

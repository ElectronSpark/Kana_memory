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

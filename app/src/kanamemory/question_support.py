"""Reviewed, presentation-only support for public Japanese question prompts.

The public prompt is the sole text source. Answers, options, feedback and the
mandatory stimulus of a listening question never enter this module's output.
``reviewed`` is a local authoring/validation decision, not an LLM confidence flag.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from copy import deepcopy
from hashlib import sha256
from functools import lru_cache
from math import isfinite
import re
import unicodedata

from .content_caches import content_cache
from .pitch_accent import morae
from .furigana_ui import (_PLAIN_PROMPT_UNIT, _POINT_TO_DP, _annotation_text,  # noqa: F401
                          _prompt_lines, _text_width, accent_caption, furigana_block)


PROMPT_DISPLAY_SETTING = "prompt_display_v1"
_MEANING_KINDS = frozenset({
    "vocab_meaning", "vocab_zh_ja_contrast", "grammar_meaning",
    "reading_comprehension",
})
_BACKGROUND_KINDS = frozenset({
    "vocab_usage", "vocab_context_choice", "grammar_cloze", "grammar_transform", "grammar_reorder",
    "targeted_correction", "controlled_sentence_production",
})
# Kinds whose reviewed background glosses and unmet-word glosses may be shown beside the prompt
# (15b: vocab_orthography tests the written form of the target word, never the background words
# of its sentence; target spans, answer, choices and lesson title/reading stay leak-protected).
_BACKGROUND_GLOSS_KINDS = _MEANING_KINDS | _BACKGROUND_KINDS | frozenset({"vocab_orthography"})
_UNSAFE_ABILITIES = frozenset({
    "reading", "listening", "spelling", "handwriting", "pitch", "pronunciation",
    "K识读", "K拼写", "K听辨", "K手写", "V读法", "V听辨理解", "P发音训练",
})
_GAP = re.compile(r"[_＿□■◯○]|[（(\[【]\s*[）)\]】]|（[①-⑥1-6]）|［[1-6]］|\{[^}]*\}|<[^>]*>|\.\.\.|…")
_KANA = re.compile(r"[ぁ-ゖァ-ヶー]+\Z")
_BACKGROUND_SUPPORT_VERSION = 2
_KANJI = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff々〆]")


def _own_answer_forms(question):
    """The answers a template or snapshot lists itself (build time: what a built question contains)."""
    forms = [question.get('answer', ''), *question.get('accepted_answers', ())]
    if question.get('input_mode') == 'multi_cloze':
        from .multi_cloze import specification
        forms.extend(value for row in specification(question)['accepted_combinations'] for value in row)
    return forms


def _added_answer_forms(question):
    """Accepted answers the effective answer policy adds to the question's own (an overlay row)."""
    from .answer_policy.source import policy_for
    try:
        policy = policy_for(question)
        accepted = (*policy.accepted, *(policy.row or {}).get("accepted_unscored", ()))
    except (ValueError, KeyError, TypeError, AttributeError):
        return []
    own = set(question.get('accepted_answers', ()) or ()) | {question.get('answer')}
    return [value for value in accepted if isinstance(value, str) and value not in own]


def _protected_answer_forms(question):
    """Display time: the effective accepted answers (answer_policy), so a form an overlay row adds is
    never glossed either."""
    forms = [question.get('answer', ''), *question.get('accepted_answers', ()), *_added_answer_forms(question)]
    if question.get('input_mode') == 'multi_cloze':
        from .multi_cloze import specification
        forms.extend(value for row in specification(question)['accepted_combinations'] for value in row)
    return forms


def clean_prompt_preferences(value):
    """Keep both independent switches enabled unless an actual bool overrides."""
    settings = value if isinstance(value, Mapping) else {}
    return {key: settings[key] if type(settings.get(key)) is bool else True
            for key in ("furigana", "number")}


def _hint_normal(value):
    # Normalization is used only to reject an answer-bearing hint, never to
    # change the visible question or its assessment/accepted-answer policy.
    value = unicodedata.normalize("NFKC", value) if isinstance(value, str) else ""
    return "".join(c for c in value if not c.isspace()
                   and unicodedata.category(c) not in {"Cf", "Cc", "Zs"})


def _hint_sound(value):
    value = _hint_normal(value)
    if not _KANA.fullmatch(value):
        return ""
    value = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in value)
    return value.translate(str.maketrans({"ぢ": "じ", "づ": "ず", "を": "お", "ゐ": "い", "ゑ": "え"}))


# Where a text divides into words for the gloss leak test (gloss_words): punctuation and spaces.
_WORD_BREAK = re.compile(r"[\s、。，．,.;；:：/／・･（）()［］\[\]「」『』【】〈〉《》…～〜!！?？\-—–]+")
_KANA_RUN = re.compile(r"[ぁ-ゖァ-ヺー]+|[^ぁ-ゖァ-ヺー]+")


def gloss_words(value, *, by_script=False):
    """The whole words of a text for the gloss leak test, normalised as _hint_normal does.

    The pieces between punctuation and spaces; by_script (a Chinese meaning): also the kana and non-kana runs of
    each piece, so a Japanese word written inside Chinese prose (在で) is a word of its own.
    """
    pieces = [piece for piece in _WORD_BREAK.split(unicodedata.normalize("NFKC", value or "")) if piece]
    if by_script:
        pieces = [run for piece in pieces for run in _KANA_RUN.findall(piece)]
    return {word for word in (_hint_normal(piece) for piece in pieces) if word}


def gloss_reveals(surface, meaning, reading, value, japanese=True):
    """Whether a background gloss gives a protected value (an answer, a target quote) away, by WHOLE words.

    Pure; the one rule of the App's display tests (_practice_background_context, _background_context) and of the
    authoring tools. The gloss's written form, its reading (as sound: ぢ/じ, を/お folded) and each word of its
    meaning are compared with each word of the value, written and as sound; a kanji they share still counts when
    the value is Japanese (the written answer would show). A Chinese value (japanese False: the answer of a
    meaning kind) is compared by its words, plus the gloss's meaning written inside it (Chinese has no spaces).
    So 日曜日 (にちようび) beside the answer に is shown, while a gloss read like the answer, a meaning holding
    the answer as a word (在で for で) or a shared kanji with a Japanese answer is refused.
    """
    normal, sound = _hint_normal(surface), _hint_sound(reading or surface)
    other = _hint_normal(value)
    if not other:
        return False
    theirs = gloss_words(value, by_script=not japanese) | {other}
    mine = {normal} | gloss_words(meaning, by_script=True)
    if mine & theirs or (japanese and set(_KANJI.findall(normal)) & set(_KANJI.findall(other))):
        return True
    if not japanese and any(word in other for word in gloss_words(meaning, by_script=True) if len(word) >= 2):
        return True
    sounds = {_hint_sound(word) for word in theirs} - {""}
    return bool(sound and sound in sounds)


def _gives_unique_sense(question, hint):
    """A whole dictionary sense in a gloss can identify just the correct option."""
    if question.get("kind") not in _MEANING_KINDS or not isinstance(hint, str):
        return False
    answer, choices = question.get("answer"), question.get("choices")
    if not isinstance(answer, str) or not isinstance(choices, (list, tuple)) or answer not in choices:
        return False
    others = [_hint_normal(v) for v in choices if isinstance(v, str) and v != answer]
    if not others:
        return False
    # Split synonyms, not sentences into arbitrary n-grams. A single shared
    # character or a term common to distractors is not a sufficient signal.
    text = _hint_normal(hint)
    return any(len(term) >= 2 and _KANJI.search(term) and term in text
               and not any(term in other for other in others)
               for term in map(_hint_normal, re.split(r"[；;/／、]", answer)))


def _background_span_safe(span, protected):
    """Exclude target roots/readings, including normalized and homophone forms."""
    surface, reading = span.get("surface", ""), span.get("reading", "")
    if (not isinstance(surface, str) or not isinstance(reading, str)
            or not _KANJI.search(surface) or _GAP.search(surface) or not _KANA.fullmatch(reading)):
        return False
    normal, sound = _hint_normal(surface), _hint_sound(reading)
    characters = set(_KANJI.findall(normal))
    for value in protected:
        other = _hint_normal(value)
        if not other:
            continue
        # Shared kanji are deliberately conservative: a transformed verb can
        # retain its lexical root without retaining its complete answer form.
        if normal in other or other in normal or characters.intersection(_KANJI.findall(other)):
            return False
        other_sound = _hint_sound(other)
        if other_sound and (sound == other_sound
                            or (len(sound) >= 2 and sound in other_sound)
                            or (len(other_sound) >= 2 and other_sound in sound)):
            return False
    return True


def _is_unchanged_correction_context(question, surface):
    """In targeted_correction, a prompt word copied verbatim into the canonical answer
    is shared sentence context rather than the corrected target."""
    if not isinstance(question, Mapping) or question.get("kind") != "targeted_correction":
        return False
    normal = _hint_normal(surface)
    if not normal:
        return False
    prompt = _hint_normal(question.get("prompt"))
    answer = _hint_normal(question.get("answer"))
    return bool(prompt and answer and normal in prompt and normal in answer)


def background_support(prompt, target, raw, kind, *, explicit=(), bundled=False, guided=False):
    """Authored non-target readings for application tasks, without speech.

    Full sentence enrichment is limited to exact bundled cloze/usage prompts.
    Other kinds require explicitly authored public readings. No answer or
    option is sent to the reading database; they only veto candidate spans.
    """
    if (kind not in _BACKGROUND_KINDS or guided or target.get("domain") == "pronunciation"
            or target.get("ai_generated") or raw.get("tests_reading") or raw.get("tests_pitch")
            or raw.get("audio_only") or raw.get("has_hidden_transcript")):
        return None
    candidates = list(explicit)
    if not candidates and bundled:
        from .sentence_annotations import sentence_annotation_plan
        plan = sentence_annotation_plan(prompt)
        if (plan.get('text') == prompt and plan.get('status') == 'precomputed'
                and (kind in {'grammar_cloze', 'vocab_usage', 'vocab_context_choice'} or plan.get('context_projection_sha256'))):
            candidates = plan.get("segments", [])
    protected = _own_answer_forms(raw)  # build time: the overlay never changes what a question contains
    if target.get("family") == "word":
        protected.extend((target.get("title", ""), target.get("reading", "")))
    valid = _aligned_segments({"prompt": prompt}, {"segments": candidates})
    approved = [dict(span, role="background", reading_safe=True, accent_safe=True)
                for span in valid if _source(span.get("reading_source_id"))
                and _background_span_safe(span, protected)]
    if not approved:
        return None
    segments, offset = [], 0
    for span in approved:
        if span["start"] > offset:
            segments.append({"start": offset, "end": span["start"], "surface": prompt[offset:span["start"]]})
        segments.append(span)
        offset = span["end"]
    if offset < len(prompt):
        segments.append({"start": offset, "end": len(prompt), "surface": prompt[offset:]})
    return {"reviewed": True, "content_revision": target["revision"], "prompt": prompt,
            "reading_safe": True, "accent_safe": True, "audio_safe": False,
            "has_gap": bool(_GAP.search(prompt)), "reading_ambiguity": False,
            "segments": segments, "background_support_version": _BACKGROUND_SUPPORT_VERSION}


def _local_question_identity(question, current):
    """Accept a template ID or the controller's per-ability review identity.

    LearningUIMixin gives each attempt a new ID; LearningStore then keeps both
    ID fields equal. This shape is not proof that imported material is safe:
    callers still compare its body against the reviewed local template, and
    derive display hints from local content rather than imported hint fields.
    """
    identity = question.get("id")
    if (not isinstance(identity, str) or question.get("question_id") != identity
            or question.get("ability") != current.get("ability")):
        return False
    if identity == current["id"] == current["question_id"]:
        return True
    prefix = f"{current['target_id']}:{current['ability']}:review:"
    return identity.startswith(prefix) and bool(re.fullmatch(r"0|[1-9][0-9]*", identity[len(prefix):]))


def _legacy_learning_question_display(question):
    """Read-only compatibility for exact old bundled snapshots, not imports.

    The original answer, ID, queue and draft are never rewritten. Only local
    public annotations and an exact legacy non-target instruction may be added.
    """
    if (not isinstance(question, Mapping) or question.get("kind") not in _BACKGROUND_KINDS
            or question.get("background_support_version") == _BACKGROUND_SUPPORT_VERSION
            or question.get("ai_generated") or question.get("guided")
            or question.get("audio_only") or question.get("has_hidden_transcript")
            or question.get("tests_reading") or question.get("tests_pitch")
            or question.get("domain") == "pronunciation"):
        return question
    target_id = question.get("target_id")
    if not isinstance(target_id, str) or question.get("content_id") != target_id:
        return question
    support = question.get("support")
    if (not isinstance(support, Mapping) or support.get("reviewed") is not True
            or support.get("prompt") != question.get("prompt")
            or support.get("content_revision") != _revision(question)
            or support.get('audio_safe') is not False
            or support.get("reading_ambiguity") is True or support.get("may_reveal_answer") is True):
        return question
    empty_legacy = not support.get('segments') and support.get('reading_safe') is False and support.get('accent_safe') is False
    previous_background = (question.get('background_support_version') == 1
                           and support.get('reading_safe') is True and support.get('accent_safe') is True
                           and all(s.get('role') == 'background' and s.get('reading_safe') is True
                                   and s.get('accent_safe') is True for s in support.get('segments', []) if s.get('reading')))
    if not (empty_legacy or previous_background):
        return question
    from .learning_content import get_learning_item
    from .learning_questions import build_learning_question
    item = get_learning_item(target_id)
    variant = question.get("variant")
    if (item is None or type(variant) is not int or variant < 0
            or _revision(question) != item["revision"] or question.get("family") != item["family"]):
        return question
    try:
        current = build_learning_question(item, question["kind"], variant=variant)
    except (TypeError, ValueError, KeyError):
        return question
    if not _local_question_identity(question, current):
        return question
    from .question_contexts import legacy_display_rules
    for rule in legacy_display_rules():
        variants = rule.get("variants", ())
        if not variants:
            continue
        expected = variants[variant % len(variants)]
        if (target_id == rule["target_id"] and question["kind"] == rule["kind"]
                and (question.get("prompt"), question.get("answer")) in rule["prompt_answer_pairs"]
                and question.get("accepted_answers") == expected["accepted_answers"]
                and question.get("task") == expected["task"]
                and question.get("input_mode") == "text" and question.get("response") == "text"
                and not question.get("choices")):
            return {**question, "context_hint": rule["context_hint"]}
    # Changes to an answer or distractor can change what information is being
    # tested. Only the exact unchanged local question receives new support.
    fields = ('prompt', 'answer', 'accepted_answers', 'choices', 'input_mode', 'task', 'practice', 'multi_cloze')
    if (not all(question.get(key) == current.get(key) for key in fields)
            or not current.get("background_support_version")):
        return question
    return {**question, "support": deepcopy(current["support"]), "spans": deepcopy(current["spans"]),
            "background_support_version": _BACKGROUND_SUPPORT_VERSION}


@content_cache
@lru_cache(maxsize=1)
def _background_word_senses():
    """Exact curated lesson senses, not arbitrary first dictionary meanings."""
    from .learning_content import learning_item_views
    indexed = {}
    for item in learning_item_views("word"):
        key = (item.get("title"), item.get("reading"))
        if all(isinstance(value, str) and value for value in key) and item.get("meaning"):
            indexed.setdefault(key, []).append((item["id"], item["meaning"]))
    result = {key: values[0] for key, values in indexed.items() if len(values) == 1}
    from .question_contexts import supplemental_background_senses
    for key, sense in supplemental_background_senses():
        result.setdefault(key, sense)
    return result


def _background_context(question):
    if (question.get("kind") not in {"grammar_meaning", "grammar_cloze"}
            or question.get("family") != "grammar" or question.get("domain") == "pronunciation"
            or question.get("ai_generated") or question.get("guided")
            or question.get("tests_reading") or question.get("tests_pitch")
            or question.get("audio_only") or question.get("has_hidden_transcript")):
        return {}
    from .learning_content import get_learning_item
    from .learning_questions import build_learning_question
    from .sentence_annotations import sentence_annotation_plan
    identity, variant = question.get("target_id"), question.get("variant")
    if (not isinstance(identity, str) or question.get("content_id") != identity
            or type(variant) is not int or variant < 0 or _reviewed(question) is None):
        return {}
    item = get_learning_item(identity)
    if not item or _revision(question) != item["revision"]:
        return {}
    try:
        current = build_learning_question(item, question["kind"], variant=variant)
    except (TypeError, ValueError, KeyError):
        return {}
    if (not _local_question_identity(question, current)
            or not all(question.get(key) == current.get(key) for key in (
                "prompt", "answer", "accepted_answers", "alternative_answers", "choices", "task", "input_mode"))):
        return {}
    from .question_contexts import reviewed_question_context
    context = reviewed_question_context(identity, question["prompt"])
    plan = sentence_annotation_plan(question["prompt"])
    protected = [*_protected_answer_forms(question), item['title']]
    answer_count = len(protected) - 1
    senses, results, seen = _background_word_senses(), [], set()
    spans = (_aligned_segments(question, {"segments": plan.get("segments")})
             if plan.get("status") == "precomputed" and plan.get("text") == question["prompt"] else ())
    for span in spans:
        if (span.get("unknown_token") or not _source(span.get("reading_source_id"))
                or not _background_span_safe(span, protected)):
            continue
        key = (span["surface"], span.get("reading"))
        sense = senses.get(key)
        if sense is None or key in seen:
            continue
        target_id, meaning = sense
        # A cognate repeated verbatim adds clutter, and an answer-equivalent
        # gloss would turn a grammar meaning question into a disclosed answer.
        normalized = _hint_normal(meaning)
        if (not normalized or normalized == _hint_normal(span["surface"])
                or len(meaning) > 80
                or any(normalized in _hint_normal(value) or _hint_normal(value) in normalized
                       for value in protected if _hint_normal(value))):
            continue
        results.append({"start": span["start"], "end": span["end"], "surface": span["surface"],
                        "reading": span["reading"], "meaning": meaning, "target_id": target_id})
        seen.add(key)
    for part in context["background_glosses"]:
        # Authored kana words (e.g. アレルギー) may supply lexical context too.
        # This path is exact-prompt-only; it never guesses a dictionary sense.
        normal, meaning = _hint_normal(part["surface"]), _hint_normal(part["meaning"])
        reading = next((s.get("reading") for s in spans if s["start"] == part["start"]
                        and s["end"] == part["end"]), "")
        if (not normal or not meaning or normal == meaning or _GAP.search(part["surface"])
                or any(old["start"] < part["end"] and part["start"] < old["end"] for old in results)):
            continue
        # Whole words (gloss_reveals): the answers of a meaning kind are Chinese, the title Japanese.
        chinese_answers = question.get("kind") in _MEANING_KINDS
        if any(gloss_reveals(part["surface"], part["meaning"], reading, value,
                             japanese=not (chinese_answers and index < answer_count))
               for index, value in enumerate(protected)):
            continue
        results.append({**part, "reading": reading})
    return {"background_glosses": sorted(results, key=lambda part: part["start"]),
            "context_hint": context["context_hint"]}


def _practice_background_context(question):
    """Only exact archived practice may offer reviewed, non-target glosses.

    The registry verifies the task body. This final display gate independently
    excludes target spans, answers, homophone readings and hidden transcripts.
    An imported question cannot authorize its own hint by copying a flag.
    """
    if (not isinstance(question, Mapping) or not question.get("practice_source")
            or question.get("kind") not in _BACKGROUND_GLOSS_KINDS
            or question.get("ability") in _UNSAFE_ABILITIES
            or question.get("ai_generated") or question.get("tests_reading")
            or question.get("tests_pitch") or question.get("requires_audio")
            or question.get("audio_only") or question.get("has_hidden_transcript")
            or question.get("domain") == "pronunciation"):
        return {}
    from .learning_questions import reviewed_practice_context
    context = reviewed_practice_context(question)
    if not isinstance(context, Mapping) or not context.get("background_glosses"):
        return {}
    prompt = question.get("prompt", "")
    meta = question.get("practice") or {}
    if not isinstance(prompt, str) or not isinstance(meta, Mapping):
        return {}
    targets = meta.get("target_spans", [])
    if (not isinstance(targets, list) or any(not isinstance(span, Mapping)
            or type(span.get("start")) is not int or type(span.get("end")) is not int
            or not isinstance(span.get("quote"), str) for span in targets)):
        return {}
    # (value, Japanese): the answers of a meaning kind are Chinese text; target quotes are Japanese.
    chinese_answers = question.get("kind") in _MEANING_KINDS
    protected = [(value, not chinese_answers) for value in _protected_answer_forms(question)]
    if question.get("kind") == "vocab_orthography":
        protected.extend((choice, True) for choice in (question.get("choices") or ()) if isinstance(choice, str))
        from .learning_content import get_learning_item
        target_id = question.get("target_id")
        lesson = get_learning_item(target_id) if isinstance(target_id, str) else None
        if isinstance(lesson, Mapping):
            protected.extend((lesson.get(k, ""), True) for k in ("title", "reading")
                             if isinstance(lesson.get(k), str) and lesson.get(k))
    protected.extend((span.get("quote", ""), True) for span in targets
                     if isinstance(span, Mapping) and not _GAP.search(span.get("quote", "")))
    results = []
    for part in context.get("background_glosses", ()):
        if not isinstance(part, Mapping):
            continue
        start, end = part.get("start"), part.get("end")
        surface, meaning = part.get("surface"), part.get("meaning")
        if (type(start) is not int or type(end) is not int
                or not 0 <= start < end <= len(prompt)
                or not isinstance(surface, str) or prompt[start:end] != surface
                or not isinstance(meaning, str) or not meaning or len(meaning) > 80
                or part.get("target_id") == question.get("target_id")
                or _GAP.search(surface)
                or any(s.get("start", 0) < end and start < s.get("end", 0) for s in targets)
                or any(s["start"] < end and start < s["end"] for s in results)):
            continue
        normal, gloss = _hint_normal(surface), _hint_normal(meaning)
        if not normal or gloss == normal:
            continue
        # Whole words (gloss_reveals): 日曜日 beside the answer に is shown.
        if not any(gloss_reveals(surface, meaning, part.get("reading"), value, japanese)
                   for value, japanese in protected if isinstance(value, str)):
            results.append(dict(part))
    return {"background_glosses": sorted(results, key=lambda part: part["start"])} if results else {}


def shared_requirements(question):
    """A reader of a scheduled question's declared requirements that looks its template up once.

    A page passes the same reader to unmet_requirement_glosses and unmet_rule_hints, so the
    lesson's templates are prepared once for both (nothing is read until one of them asks).
    It returns the frozenset of learning_questions.question_requires on the catalogue lesson,
    or None without a lesson, a template or a valid entry.
    """
    cell = []

    def read():
        if not cell:
            cell.append(_declared_requirements(question))
        return cell[0]
    return read


def _declared_requirements(question):
    from .learning_content import get_learning_item
    from .learning_questions import question_requires
    target_id = question.get("target_id") if isinstance(question, Mapping) else None
    item = get_learning_item(target_id) if isinstance(target_id, str) else None
    if item is None:
        return None
    try:
        return question_requires(item, question) or frozenset()
    except (ValueError, KeyError, TypeError):
        return None


def _find_word_in_prompt(prompt, title):
    """Locate ``title`` in ``prompt`` without matching a kanji word inside a longer kanji compound."""
    starts_kanji = bool(_KANJI.match(title[:1]))
    ends_kanji = bool(_KANJI.match(title[-1:]))
    pos = 0
    while True:
        start = prompt.find(title, pos)
        if start < 0:
            return -1
        end = start + len(title)
        left_ok = not (starts_kanji and start > 0 and _KANJI.match(prompt[start - 1]))
        right_ok = not (ends_kanji and end < len(prompt) and _KANJI.match(prompt[end]))
        if left_ok and right_ok:
            return start
        pos = start + 1


def grammar_example_words(text, known_ids, *, limit=3, reviewed_identity=None, word_answers=None):
    """Optional glossary for a teaching example only. Never use it to annotate a question."""
    if not isinstance(text, str) or not text or known_ids is None or limit < 1:
        return ()
    from .example_dependencies import teaching_requirements
    from .learning_content import get_learning_item
    _, requires = teaching_requirements(text, reviewed_identity)
    if not requires:
        return ()
    # Resolve only the exact lesson senses the author attached to this
    # sentence. Skip homographs, fragments of compounds and uncertain readings.
    learned = set(requires.get("words", ())).intersection(known_ids)
    if learned and callable(word_answers):
        answers = word_answers(learned)
        learned = {cid for cid in learned if {"reading", "understanding"}.issubset(answers.get(cid, ()))}
    by_title = {}
    for cid in requires.get("words", ()):
        item = get_learning_item(cid)
        if (not item or item.get("family") != "word" or item.get("ai_generated")
                or item.get("personal_revision") or item.get("dictionary_only")):
            continue
        title = item.get("title")
        if not isinstance(title, str) or not title or len(title) > 32 or title.strip() != title:
            continue
        if title in by_title or cid in learned or item.get("id") != cid:
            by_title[title] = None
            continue
        reading, meaning = item.get("reading"), item.get("meaning")
        by_title[title] = None
        if (not isinstance(reading, str) or not re.fullmatch(r"[ぁ-ゖァ-ヺー]{1,40}", reading)
                or not isinstance(meaning, str) or not meaning.strip() or len(meaning) > 80):
            continue
        if not _KANJI.search(title) and len(title) < 2:
            continue
        index = _find_word_in_prompt(text, title)
        if index >= 0:
            by_title[title] = (index, title, reading, meaning.strip(), cid in known_ids)
    chosen = []
    spans = set()
    for index, title, reading, meaning, introduced in sorted(
            (value for value in by_title.values() if value), key=lambda v: (-len(v[1]), v[0])):
        span = range(index, index + len(title))
        if spans.isdisjoint(span):
            chosen.append((introduced, index, title, reading, meaning))
            spans.update(span)
    # Keep room for genuinely new words first, then show the result in reading order.
    visible = sorted(sorted(chosen)[:limit], key=lambda entry: entry[1])
    return tuple((title, reading, meaning) for _, _, title, reading, meaning in visible)


def grammar_quote_words(item, fields, known_ids, *, word_answers=None, diagram=None, limit=3):
    """Optional glossary for a matched teaching card, never for an answer page or a question.

    A quote annotates kanji, sometimes only the stem of an inflected word.
    Require the whole dictionary spelling and its reading in the same quote.
    Diagrams can borrow a card annotation only for a matching Japanese node.
    """
    if (known_ids is None or limit < 1 or item.get("personal_revision") or item.get("ai_generated")
            or not isinstance(item.get("id"), str)):
        return ()
    from .card_quote_readings import QUOTE, checked_spans, quotes_for
    from .learning_content import get_learning_item
    from .question_readings import course_words

    nodes = None
    if diagram is not None:
        nodes = [n["text"] for n in diagram.get("nodes", ()) if n.get("text_role") == "study"]
        if not nodes:
            return ()
    candidates = {}
    ambiguous = set()
    for field, text in fields:
        annotations = quotes_for(item["id"], field)
        if not annotations:
            continue
        for match in QUOTE.finditer(text):
            quote = match[1]
            for start, end, sound, word in checked_spans(quote, annotations.get(quote)) or ():
                if not word:
                    continue
                title, reading = word
                if nodes is not None and quote not in nodes and title not in nodes:
                    continue
                tail = title[end - start:]
                if (not quote.startswith(title, start) or not title.startswith(quote[start:end])
                        or not re.fullmatch(r"[ぁ-ゖー]*", tail) or sound + tail != reading
                        or _find_word_in_prompt(quote, title) != start):
                    continue
                pool = course_words()
                if nodes is not None and quote not in nodes and any(t == title and r != reading for t, r in pool):
                    # A standalone node does not preserve the original sentence's reading context.
                    ambiguous.add(title)
                    continue
                ids = pool.get(word, ())
                if len(ids) != 1:
                    ambiguous.add(title)
                    continue
                cid, = ids
                if title in candidates:
                    if candidates[title][0] != cid:
                        ambiguous.add(title)
                    continue
                position = (nodes.index(quote if quote in nodes else title) if nodes is not None else len(candidates))
                candidates[title] = (cid, reading, position)
    familiar = _familiar_words({cid for cid, _, _ in candidates.values() if cid in known_ids}, word_answers)
    found = []
    for title, (cid, reading, position) in candidates.items():
        if title in ambiguous or cid in familiar:
            continue
        lesson = get_learning_item(cid)
        if (not lesson or lesson.get("family") != "word" or lesson.get("id") != cid
                or lesson.get("title") != title or lesson.get("reading") != reading
                or lesson.get("ai_generated") or lesson.get("personal_revision") or lesson.get("dictionary_only")):
            continue
        meaning = lesson.get("meaning")
        if isinstance(meaning, str) and meaning.strip() and len(meaning) <= 80:
            found.append((cid in known_ids, position, title, reading, meaning.strip()))
    selected = sorted(found, key=lambda row: row[:2])[:limit]
    return tuple(row[2:] for row in sorted(selected, key=lambda row: row[1]))


def _familiar_words(ids, word_answers):
    if not ids or not callable(word_answers):
        return ids
    answers = word_answers(ids)
    return {cid for cid in ids if {"reading", "understanding"}.issubset(answers.get(cid, ()))}


def wordbank_glosses(question, known_ids, word_answers=None):
    """Optional translations of unfamiliar, visible background words, in chip order.

    A Chinese translation prompt contains no Japanese spans. Only use the lesson
    senses declared by a matching reviewed template, never a reverse dictionary
    guess, the order of the answer, or a choice from a task with distractors.
    """
    from .word_blocks import requires_all_blocks
    if (not requires_all_blocks(question) or question.get("kind") != "vocab_usage"
            or question.get("ability") != "use" or question.get("guided")
            or question.get("tests_reading") or question.get("tests_pitch")
            or question.get("assessment_blocked_reason")):
        return ()
    from .learning_content import get_learning_item
    meta = question["practice"]
    target = question.get("target_id")
    if not isinstance(target, str) or meta.get("assessed_ids") != [target]:
        return ()
    lesson = get_learning_item(target)
    if not lesson or lesson.get("family") != "word":
        return ()
    background = meta.get("background_ids")
    if not isinstance(background, list) or not all(isinstance(cid, str) for cid in background):
        return ()
    needs = _declared_requirements(question)
    if not needs:
        return ()
    known = set(known_ids or ())
    candidates = []
    for cid in sorted(needs.intersection(background) - {target}):
        if not cid.startswith("word:"):
            continue
        word = get_learning_item(cid) or {}
        name, sound, gloss = (word.get(k) for k in ("title", "reading", "meaning"))
        if not all(isinstance(v, str) and v.strip() and len(v) <= 60 for v in (name, sound, gloss)):
            continue
        candidates.append((cid, name, sound, gloss))
    familiar = _familiar_words({row[0] for row in candidates if row[0] in known}, word_answers)
    result = []
    introduced = set()
    for block in question["choices"]:
        # An exact word or noun + する. Do not extract possible stems from compounds.
        text = block.rstrip("。！？、")
        hits = [row for row in candidates if text == row[1] or
                (text.startswith(row[1]) and text[len(row[1]):] in ("する", "します", "しました", "しません"))]
        if len(hits) != 1:
            continue
        cid, name, sound, gloss = hits[0]
        if (cid in familiar or _hint_normal(name) == _hint_normal(lesson.get("title"))
                or _hint_sound(sound) == _hint_sound(lesson.get("reading"))
                or _hint_normal(gloss) in ("", _hint_normal(name))
                or any(other and _hint_normal(other) in _hint_normal(gloss)
                       for other in (lesson.get("title"), lesson.get("reading")))):
            continue
        row = (name, sound, gloss)
        if row not in result:
            result.append(row)
            if cid in known:
                introduced.add(row)
        if len(result) - len(introduced) == 2:
            break
    # Preserve the existing two slots for unintroduced words. Fill only spare
    # places with reviews, then restore the order of the visible chips.
    selected = sorted(result, key=introduced.__contains__)[:2]
    return tuple(row for row in result if row in selected)


def gap_review_words(question, known_ids, word_answers):
    """Only introduced background words with an exact declared sense, never the tested word."""
    from .question_presentation import has_public_prompt
    if (question.get("kind") not in ("grammar_cloze", "vocab_usage")
            or question.get("input_mode") not in ("text", "typing", "free_text")
            or not has_public_prompt(question) or not known_ids or not callable(word_answers)
            or question.get("guided") or question.get("day0_practice") or question.get("personal_rubric")
            or question.get("assessment_blocked_reason") or question.get("audio_text")
            or question.get("choices") or not _GAP.search(question.get("prompt") or "")):
        return ()
    meta = question.get("practice")
    target = question.get("target_id")
    if (not isinstance(meta, Mapping) or meta.get("reviewed") is not True or meta.get("schema_version") != 1
            or not isinstance(target, str) or meta.get("assessed_ids") != [target]):
        return ()
    background = meta.get("background_ids")
    if not isinstance(background, list) or not all(isinstance(cid, str) for cid in background):
        return ()
    introduced = {cid for cid in background if cid.startswith("word:") and cid != target and cid in known_ids}
    if not introduced:
        return ()
    needs = _declared_requirements(question)
    if not needs or not introduced.intersection(needs):
        return ()
    from .learning_content import get_learning_item
    # Reuse all prompt, target-span, homophone and accepted-answer guards.
    hints = unmet_requirement_glosses(question, (), requires=lambda: needs)
    candidates = [h for h in hints if h["target_id"] in introduced]
    if not candidates:
        return ()
    familiar = _familiar_words({h["target_id"] for h in candidates}, word_answers)
    titles = [(get_learning_item(cid) or {}).get("title") for cid in needs if cid.startswith("word:")]
    lesson = get_learning_item(target) or {}
    result = []
    for h in candidates:
        name, reading, gloss = h["surface"], h["reading"], h["meaning"]
        if (h["target_id"] in familiar or titles.count(name) != 1
                or not re.fullmatch(r"[ぁ-ゖァ-ヺー]{1,40}", reading)
                or _hint_sound(reading) == _hint_sound(lesson.get("reading"))
                or any(_hint_sound(reading) == _hint_sound(text) for text in _protected_answer_forms(question))):
            continue
        result.append((name, reading, "" if reading == gloss else gloss))
    return tuple(result[:2])


def _bound_polite_verb(question, item, cid, lesson):
    """Only a marked object followed by を and a fully verified polite verb."""
    meta = question.get("practice")
    obj = item.get("title")
    if (question.get("kind") != "vocab_meaning" or question.get("input_mode") != "choice"
            or not isinstance(meta, Mapping) or meta.get("reviewed") is not True
            or meta.get("task_family") != "word_in_context" or meta.get("assessed_ids") != [item.get("id")]
            or not isinstance(obj, str) or not obj or not question["prompt"].endswith("ます。")
            or meta.get("target_spans") != [{"start": 0, "end": len(obj), "quote": obj}]
            or _revision(question) != item.get("revision") or _reviewed(question) is None
            or lesson.get("id") != cid or lesson.get("family") != "word"
            or lesson.get("personal_revision") or lesson.get("ai_generated")):
        return None
    from .learning_questions import reviewed_meaning_background
    from .question_readings import question_entry
    from .verb_drill.forms import inflect
    from .verb_drill.lexicon import bind

    # Match both the dictionary spelling and its reading in the reviewed paradigms.
    # Never back-form a verb from a kana ending or look it up by sound alone.
    prefix = obj + "を"
    if not _KANJI.fullmatch(lesson["title"][:-1]) or not question["prompt"].startswith(prefix + lesson["title"][0]):
        return None
    verbs = [v for v in bind([lesson]) if v.kind == "ichidan"]
    if len(verbs) != 1:
        return None
    form = inflect(verbs[0], "masu")
    if question["prompt"] != prefix + form.written + "。" or not reviewed_meaning_background(item, question, cid):
        return None
    entry = question_entry(question)
    if not entry:
        return None
    text, spans = entry["fields"].get("prompt", ("", ()))
    start = len(prefix)
    bound = [(a, b, sound) for a, b, sound, ref in spans if ref >= 0 and entry["ids"][ref] == cid]
    if text == question["prompt"] and bound == [(start, start + len(form.fixed), form.sound)]:
        return start, form.written, form.kana
    return None


def unmet_requirement_glosses(question, known_ids, *, requires=None):
    """Lesson glosses for the unmet declared words of a scheduled question.

    The 1T rule of the relaxed pass: a question served
    with a requirement the learner has not been introduced to explains that word
    from its own lesson sense (title, reading, curated meaning; a cognate whose
    meaning repeats the written form shows its reading instead). Only course word
    lessons named by the template's declared requirements qualify. Match a
    literal headword or a separately bound polite verb, never a guessed stem.
    requires: an optional shared_requirements reader (one template lookup per page).
    The same exclusions as reviewed background glosses apply: no target, gap,
    answer-bearing, homophone or reading/listening/pitch task. Display only:
    snapshots, drafts and grading are unchanged.
    """
    if (not isinstance(question, Mapping) or not isinstance(question.get("prompt"), str)
            or question.get("kind") not in _BACKGROUND_GLOSS_KINDS
            or question.get("ability") in _UNSAFE_ABILITIES
            or question.get("guided") or question.get("ai_generated") or question.get("tests_reading")
            or question.get("tests_pitch") or question.get("requires_audio")
            or question.get("audio_only") or question.get("has_hidden_transcript")
            or question.get("domain") == "pronunciation"):
        return []
    from .learning_content import get_learning_item
    target_id, prompt = question.get("target_id"), question["prompt"]
    item = get_learning_item(target_id) if isinstance(target_id, str) else None
    if item is None:
        return []
    requires = requires() if callable(requires) else _declared_requirements(question)
    if requires is None:
        return []
    known = {value for value in (known_ids or ()) if isinstance(value, str)} | {target_id}
    word_ids = {cid for cid in requires if cid.startswith("word:")}
    if word_ids <= known:
        return []
    meta = question.get("practice") if isinstance(question.get("practice"), Mapping) else {}
    targets = [span for span in meta.get("target_spans", ()) if isinstance(span, Mapping)
               and type(span.get("start")) is int and type(span.get("end")) is int]
    answers = _protected_answer_forms(question)
    protected = [*answers, item.get("title", "")]
    if question.get("kind") == "vocab_orthography":
        protected.append(item.get("reading", ""))
        protected.extend(choice for choice in (question.get("choices") or ()) if isinstance(choice, str))
    protected.extend(span.get("quote", "") for span in targets
                     if isinstance(span, Mapping) and isinstance(span.get("quote"), str) and not _GAP.search(span["quote"]))
    # Compare the visible glosses before filtering known lessons. Knowing one
    # sense of 高い cannot resolve the other. Both readings of 何 can still
    # share the same translation when the reading itself isn't the gloss.
    glosses = defaultdict(set)
    candidates = []
    for cid in word_ids:
        lesson = get_learning_item(cid)
        title, reading, meaning = ((lesson or {}).get(key) for key in ("title", "reading", "meaning"))
        if not all(isinstance(value, str) and value for value in (title, reading, meaning)):
            continue
        shown = meaning if _hint_normal(meaning) not in {"", _hint_normal(title)} else reading
        glosses[title].add(shown)
        if cid not in known:
            candidates.append((cid, title, reading, shown, lesson))
    candidates.sort(key=lambda row: (-len(row[1]), row[0]))
    from .learning_questions import retired_gloss_omissions
    omissions = retired_gloss_omissions(question) if candidates and question.get("practice_source") else ()
    results = []
    for cid, title, reading, shown, lesson in candidates:
        if len(glosses[title]) != 1:
            continue
        start = _find_word_in_prompt(prompt, title)
        if start < 0:
            match = _bound_polite_verb(question, item, cid, lesson)
            if (not match or shown == reading
                    or not _background_span_safe({"surface": title, "reading": reading}, [*protected, item.get("reading")])
                    or any(gloss_reveals(title, shown, reading, answer, japanese=False) for answer in answers)):
                continue
            start, title, reading = match
        end = start + len(title)
        if [cid, start, end, title] in omissions:
            continue
        if (_GAP.search(title)
                or any(span["start"] < end and start < span["end"] for span in (*targets, *results))):
            continue
        normal = _hint_normal(title)
        gloss, sound = _hint_normal(shown), _hint_sound(reading)
        if not gloss or len(shown) > 80 or _gives_unique_sense(question, shown):
            continue
        if any((other := _hint_normal(value)) and (
                normal in other or other in normal or gloss in other or other in gloss
                or set(_KANJI.findall(normal)).intersection(_KANJI.findall(other))
                or (sound and _hint_sound(value) and (sound in _hint_sound(value) or _hint_sound(value) in sound)))
               for value in protected):
            continue
        results.append({"start": start, "end": end, "surface": title, "reading": reading,
                        "meaning": shown, "target_id": cid})
    return sorted(results, key=lambda part: part["start"])


def unmet_rule_hints(question, known_ids, *, requires=None):
    """Hints for the rule lessons a scheduled question needs and the learner has not been taught.

    a question served in the opening with a simple rule
    ahead of its lesson (early_rules), or by the relaxed pass, names each such
    rule and gives its lesson's short rule text, for the page to show collapsed:
    [{"id", "title", "lines"}], at most three, in the order of their ids. Only
    declared requirements that are rule lessons (grammar family, pronunciation
    rules included) with a rule text; never a word, kana or out-of-vocabulary
    item, never the target, never a rule whose own form is the task's answer
    (early_rules.asks_for). Guided, tutor and model-written questions get none.
    It follows the known set at display time, not the opening: a waiting question
    keeps its hint until the rule is learned. Display only: snapshots, drafts,
    grading and evidence are unchanged, and opening a hint is not recorded as help.
    requires: an optional shared_requirements reader (one template lookup per page).
    """
    if (not isinstance(question, Mapping) or question.get("guided") or question.get("ai_generated")
            or question.get("tutor_practice")):
        return []
    from .early_rules import asks_for, rule_hint
    from .learning_content import get_learning_item
    target_id = question.get("target_id")
    requires = requires() if callable(requires) else _declared_requirements(question)
    if requires is None or not isinstance(target_id, str):
        return []
    known = {value for value in (known_ids or ()) if isinstance(value, str)} | {target_id}
    hints = []
    for cid in sorted(requires - known):
        hint = rule_hint(cid)
        if hint is not None and not asks_for(get_learning_item(cid) or {}, question):
            hints.append(hint)
    return hints[:3]


def glosses_showing(question, forms):
    """The glosses of the question (background glosses, the context hint, the readings its prompt can
    show to a learner who knows nothing yet) that would give away one of ``forms``: [(surface, text)].

    For content checks (tools/build_answer_overlay.py): an accepted answer an overlay row adds must not be
    shown by a gloss. Uses the guard the pages use (_background_span_safe), without the installed row.
    """
    forms = [value for value in forms if isinstance(value, str) and _hint_normal(value)]
    if not forms or not isinstance(question, Mapping):
        return []
    found = []
    display = learning_question_display(question)
    for part in (display.get("background_glosses") or []) if isinstance(display, Mapping) else []:
        if not isinstance(part, Mapping):
            continue
        surface, reading, meaning = (str(part.get(key) or "") for key in ("surface", "reading", "meaning"))
        if _gloss_gives_away(surface, reading, meaning, forms):
            found.append((surface, reading or meaning))
    hint = display.get("context_hint") if isinstance(display, Mapping) else None
    if isinstance(hint, str) and any(_hint_normal(value) in _hint_normal(hint) for value in forms):
        found.append(("context_hint", hint))
    plan = prompt_support(question, {"furigana": True, "number": True}, frozenset())
    for segment in plan["segments"]:
        reading = segment.get("reading")
        if (reading and not _is_unchanged_correction_context(question, segment["surface"])
                and _gloss_gives_away(segment["surface"], reading, "", forms)):
            found.append((segment["surface"], reading))
    return found


def _gloss_gives_away(surface, reading, meaning, forms):
    """A kanji word with its kana: the pages' guard (_background_span_safe); else any text containing a form."""
    if _KANJI.search(surface or "") and _KANA.fullmatch(_hint_normal(reading or "")):
        if not _background_span_safe({"surface": surface, "reading": reading}, forms):
            return True
    else:
        texts = [_hint_normal(surface), _hint_normal(reading)]
        if any(text and _hint_normal(value) in text for value in forms for text in texts):
            return True
    return any(meaning and _hint_normal(value) in _hint_normal(meaning) for value in forms)


def learning_question_display(question):
    """Add safe display support to a copy while retaining the original test."""
    # These are derived display fields, never trusted import/template inputs.
    # Rebuild both from exact local rules (including the legacy adapter below).
    if isinstance(question, Mapping) and ("background_glosses" in question or "context_hint" in question):
        question = {key: value for key, value in question.items()
                    if key not in {"background_glosses", "context_hint"}}
    display = _legacy_learning_question_display(question)
    if not isinstance(display, Mapping):
        return display
    context = (_practice_background_context(display) if display.get("practice_source")
               else _background_context(display))
    if context.get("background_glosses") or context.get("context_hint"):
        context = dict(context)
        context["background_glosses"] = [
            part for part in context.get("background_glosses", ())
            if not _gives_unique_sense(display, part.get("meaning"))
        ]
        if _gives_unique_sense(display, context.get("context_hint")):
            context.pop("context_hint")
    if context.get("background_glosses") or context.get("context_hint"):
        return {**display, **{key: value for key, value in context.items() if value}}
    if "background_glosses" in display:
        # Imported display metadata cannot promote itself into trusted hints.
        return {key: value for key, value in display.items() if key != "background_glosses"}
    return display


def _revision(question):
    return question.get("content_revision", question.get("revision"))


def _reviewed(question):
    from .question_presentation import has_public_prompt
    if not has_public_prompt(question):
        return None
    text, support = question.get("prompt"), question.get("support")
    identity = question.get("question_id", question.get("id"))
    revision = _revision(question)
    if (not isinstance(text, str) or not text.strip() or len(text) > 10000
            or not isinstance(identity, str) or not identity
            or type(revision) not in (str, int) or revision == ""
            or not isinstance(support, Mapping) or support.get("reviewed") is not True
            or support.get("content_revision") != revision or support.get("prompt") != text
            or any(unicodedata.category(c) in {"Cc", "Cf"} and c not in "\n\t" for c in text)):
        return None
    # Reading rules never gain answer-bearing support from forged safe flags.
    from .question_kinds.grammar_audio_meaning import tests_expression_reading
    if tests_expression_reading(question) or question.get("domain") == "pronunciation" or question.get("kind") in {
            "pronunciation_rule", "pronunciation_application"}:
        return None
    # Use kind as a hard upper bound, even if imported metadata claims safety.
    if question.get("kind") not in _MEANING_KINDS | _BACKGROUND_KINDS:
        return None
    abilities = question.get("target_abilities", ())
    if isinstance(abilities, str):
        abilities = (abilities,)
    if not isinstance(abilities, (list, tuple)):
        return None
    tested = (*abilities, question.get("ability"), question.get("primary_dimension"))
    if any(a is not None and (not isinstance(a, str) or a in _UNSAFE_ABILITIES) for a in tested):
        return None
    if question.get("tests_reading") or question.get("tests_pitch"):
        return None
    if support.get("reading_ambiguity") is True or support.get("may_reveal_answer") is True:
        return None
    return support


def prompt_audio_text(question):
    """Return only eligible public text, or None. Never substitute an answer.

    Call again on the active question when the speaker is pressed. The caller
    owns cancellation and question identity checks across async playback.
    Listening questions keep their separately defined mandatory stimulus.
    """
    return _display_prompt_audio_text(learning_question_display(question))


def _display_prompt_audio_text(question):
    """Use an already reviewed display copy without rebuilding it twice."""
    support = _reviewed(question)
    if support is None or question.get("kind") not in _MEANING_KINDS:
        return None
    response = question.get("response", question.get("input_mode"))
    if (response != "choice" or support.get("audio_safe") is not True
            or support.get("has_gap") is not False or _GAP.search(question["prompt"])
            or question.get("has_gap") is True or question.get("tests_reading") is True
            or question.get("tests_pitch") is True):
        return None
    prompt = question["prompt"]
    from .answer_speech import extract_quoted_japanese, is_chinese_narrative
    if is_chinese_narrative(prompt):
        quoted = extract_quoted_japanese(prompt)
        return quoted or None
    return prompt


def _aligned_segments(question, support):
    """Require an ordered, non-overlapping public text alignment.

    Either all ranges are explicit, or the complete list partitions the prompt.
    A single malformed span invalidates the annotations rather than printing
    metadata that may contain a completed answer.
    """
    text, items = question["prompt"], support.get("segments")
    if not isinstance(items, (list, tuple)) or len(items) > 256:
        return ()
    if not items:
        return ()
    explicit = all(isinstance(s, Mapping) and "start" in s and "end" in s for s in items)
    implicit = all(isinstance(s, Mapping) and "start" not in s and "end" not in s for s in items)
    if not explicit and not implicit:
        return ()
    result, offset = [], 0
    for segment in items:
        surface = segment.get("surface")
        if not isinstance(surface, str) or not surface:
            return ()
        start, end = ((segment.get("start"), segment.get("end")) if explicit
                      else (offset, offset + len(surface)))
        if (type(start) is not int or type(end) is not int or start < offset
                or not 0 <= start < end <= len(text) or text[start:end] != surface):
            return ()
        result.append({**segment, "start": start, "end": end, "surface": text[start:end]})
        offset = end
    if implicit and offset != len(text):
        return ()
    return tuple(result)


def _source(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 256


def _sentence_spans(question, support, spans):
    """Only enrich a public meaning prompt explicitly approved for readings.

    Readings marked unsafe never reach the sidecar. The lookup takes only the
    already visible prompt, never an answer, choice or hidden transcript.
    """
    if (support is None or question.get('kind') not in _MEANING_KINDS
            or support.get('reading_safe') is not True
            or question.get('ai_generated') is True or question.get('has_gap') is True
            or support.get('has_gap') is not False or _GAP.search(question['prompt'])
            or support.get('segments') and not spans):
        return spans
    from .sentence_annotations import sentence_annotation_plan
    plan = sentence_annotation_plan(question['prompt'])
    if not isinstance(plan, Mapping) or plan.get('text') != question['prompt']:
        return spans
    additions = _aligned_segments(question, {'segments': plan.get('segments')})
    if not additions:
        return spans
    merged = []
    for part in additions:
        if not part.get('reading'):
            continue
        segment = {**part, 'role': 'background',
                   'reading_safe': support.get('reading_safe') is True,
                   'accent_safe': support.get('accent_safe') is True}
        for old in spans:
            if old['start'] < part['end'] and part['start'] < old['end']:
                for key in ('reading_safe', 'accent_safe'):
                    if key in old:
                        segment[key] = segment[key] and old[key] is True
        exact = next((old for old in spans if old['start'] == part['start'] and old['end'] == part['end']
                      and old.get('reading') and _source(old.get('reading_source_id'))), None)
        if exact:
            # An authored contextual reading may disambiguate a homograph.
            # Do not retain an accent belonging to a different reading.
            if exact['reading'] != segment['reading']:
                segment.update(reading=exact['reading'], reading_source_id=exact['reading_source_id'],
                               accent_number=None, accent_source_id=None, accent_phrases=[],
                               accent_scope='word', accent_surface=None, accent_reading=None)
            for key in ('reading_safe', 'accent_safe'):
                segment[key] = segment[key] and exact.get(key) is True
            if exact.get('accent_number') is not None:
                segment.update(accent_phrases=[], accent_scope=exact.get('accent_scope', 'word'))
                for key in ('accent_number', 'accent_source_id', 'accent_reading', 'accent_surface', 'accent_scope'):
                    if key in exact:
                        segment[key] = exact[key]
            elif exact.get('accent_phrases'):
                for key in ('accent_number', 'accent_source_id', 'accent_reading', 'accent_surface',
                            'accent_scope', 'accent_phrases'):
                    segment[key] = deepcopy(exact.get(key))
        merged.append(segment)
    merged.extend(old for old in spans if old.get('reading') and not any(
        old['start'] < part['end'] and part['start'] < old['end'] for part in merged))
    return tuple(sorted(merged, key=lambda part: part['start']))


def option_labels(question, known_ids, shown=None):
    """Raw option -> button label with inline kana, when the options include an unlearned word.

    question_readings rule 4 (all options are then labelled, or none); {} without known ids.
    Display only: callbacks, drafts and submitted answers keep the raw option.
    """
    if known_ids is None:
        return {}
    from .question_readings import option_labels as labels
    return labels(question, known_ids, shown)


def word_bank_readings(question, known_ids, banks):
    """Avoid marking one gap when another gap lacks complete readings."""
    groups = {}
    for slot, shown in banks.items():
        labels = option_labels(question, known_ids, shown)
        if not labels and any(_KANJI.search(text) for text in shown.values()):
            return {}
        groups[slot] = labels
    return groups


def answering_prompt_support(question, preferences=None, known_ids=None):
    """Use the same native presentation for drawing and recording a block exercise."""
    if question.get("input_mode") in ("reorder", "multi_cloze"):
        # Unknown-word support can add readings even with furigana switched off.
        return prompt_support(question, {"furigana": False, "number": False}, None)
    return prompt_support(question, preferences, known_ids)


def prompt_support(question, preferences=None, known_ids=None):
    """Produce plain public spans plus only independently approved annotations.

    No source/technical captions are added to the visible prompt. Provenance
    stays in the frozen question record for the separate details view.
    With known_ids (the learner's course_planning.known_ids) the kana of
    question_readings joins the plan: every unlearned word of the prompt keeps
    its reading whatever the furigana switch says. Without them the plan is
    unchanged.
    """
    from .question_presentation import has_public_prompt
    from .sentence_annotations import validated_accent_phrases
    settings = clean_prompt_preferences(preferences)
    question = question if isinstance(question, Mapping) else {}
    public = has_public_prompt(question)
    if public:
        question = learning_question_display(question)
    text = question["prompt"] if public and isinstance(question.get("prompt"), str) else ""
    extra = ()
    if known_ids is not None and text:
        from .question_readings import prompt_readings
        extra = prompt_readings(question, known_ids, furigana=settings["furigana"])
    result = {"prompt": text, "segments": [], "audio_text": _display_prompt_audio_text(question),
              "question_id": question.get("question_id", question.get("id")),
              "content_revision": _revision(question), "furigana_visible": False,
              "accent_visible": False}
    result["payload_hash"] = sha256(str((result["question_id"], result["content_revision"], text)).encode("utf-8")).hexdigest()
    if not public:
        return result
    support = _reviewed(question)
    spans = _aligned_segments(question, support) if support is not None else ()
    spans = _sentence_spans(question, support, spans)
    approved = []
    for span in spans:
        # For cloze/transform/reorder/correction, only explicit unrelated spans
        # are eligible. Never annotate an empty target or normalize an error.
        background_only = (question.get("kind") in _BACKGROUND_KINDS or question.get("has_gap") is True
                           or support.get("has_gap") is True or bool(_GAP.search(text)))
        if background_only and span.get("role") != "background":
            continue
        if _GAP.search(span["surface"]):
            continue
        reading = span.get("reading")
        valid_reading = (isinstance(reading, str) and bool(_KANA.fullmatch(reading))
                         and _source(span.get("reading_source_id")))
        safe_reading = (support.get("reading_safe") is True and span.get("reading_safe") is True)
        # question_readings rule 5: with the switch off (extra then lists unlearned words only), a
        # reviewed reading still shows where it covers a word the learner has not learned.
        wanted = settings["furigana"] or any(start < span["end"] and span["start"] < end for start, end, _ in extra)
        visible_reading = (reading if wanted and valid_reading and safe_reading
                           and reading != span["surface"] else None)
        number = span.get("accent_number")
        # Unknown, booleans, negative and out-of-range values are not type 0.
        valid_accent = (valid_reading and type(number) is int
                        and 0 <= number <= len(morae(reading)) and len(morae(reading)) > 0
                        and _source(span.get("accent_source_id"))
                        and span.get("accent_surface") == span["surface"]
                        and span.get("accent_reading") == reading
                        and span.get("accent_scope", "word") in {"word", "inflected_unit"})
        safe_accent = support.get("accent_safe") is True and span.get("accent_safe") is True
        visible_number = number if settings["number"] and valid_accent and safe_accent else None
        phrases = validated_accent_phrases(span) if valid_reading else []
        visible_phrases = ([{"reading": p["reading"] if visible_reading is not None else None,
                             "accent_number": p["accent_number"]} for p in phrases]
                           if settings["number"] and safe_accent else [])
        if visible_reading is not None or visible_number is not None or visible_phrases:
            approved.append({"start": span["start"], "end": span["end"],
                             "surface": span["surface"], "reading": visible_reading,
                             "accent_number": visible_number,
                             **({"accent_phrases": visible_phrases} if visible_phrases else {})})
    added = _added_answer_forms(question)
    if added:
        # An answer the overlay adds is never given away by a stored gloss or a reading;
        # unchanged prompt context words in targeted_correction stay visible as for the canonical answer.
        approved = [span for span in approved if span["reading"] is None
                    or _is_unchanged_correction_context(question, span["surface"])
                    or _background_span_safe({"surface": span["surface"], "reading": span["reading"]}, added)]
        extra = tuple(span for span in extra
                      if _is_unchanged_correction_context(question, text[span[0]:span[1]])
                      or _background_span_safe({"surface": text[span[0]:span[1]], "reading": span[2]}, added))
    if extra:
        # Kana of question_readings fills only words no reviewed segment annotates; it never carries an accent.
        added = [{"start": start, "end": end, "surface": text[start:end], "reading": reading, "accent_number": None}
                 for start, end, reading in extra
                 if not any(old["start"] < end and start < old["end"] for old in approved)]
        approved = sorted([*approved, *added], key=lambda span: span["start"])
    offset = 0
    for span in approved:
        if span["start"] > offset:
            result["segments"].append({"surface": text[offset:span["start"]], "reading": None, "accent_number": None})
        result["segments"].append(span)
        offset = span["end"]
    if offset < len(text):
        result["segments"].append({"surface": text[offset:], "reading": None, "accent_number": None})
    result["furigana_visible"] = any(s["reading"] is not None for s in result["segments"])
    result["accent_visible"] = any(s["accent_number"] is not None or s.get("accent_phrases")
                                   for s in result["segments"])
    return result


def lesson_title_role(item):
    """Typography of a lesson title, from the lesson's kind, never from Hanzi shapes: a word's title and a common
    expression's (domain "expression") are Japanese study text; other grammar and pronunciation titles are Chinese
    descriptions in the interface face."""
    if not isinstance(item, Mapping):
        return "ui"
    return "study" if item.get("family") == "word" or item.get("domain") == "expression" else "ui"


def learning_text_role(question, field="prompt"):
    """Choose typography from the exercise contract, never from Hanzi shapes.

    A meaning such as 学校 is Chinese in a recall prompt but Japanese in its
    answer. Existing immutable snapshots need no new metadata or migration.
    Unknown question families conservatively keep the instruction typeface.
    """
    kind = question.get("kind") if isinstance(question, Mapping) else None
    if kind in {"pronunciation_rule", "pronunciation_application", "pronunciation_listen"}:
        roles = question.get("text_roles", {})
        key = "answer" if field in {"answer", "choice", "input"} else field
        role = roles.get(key) if isinstance(roles, Mapping) else None
        return role if role in {"ui", "study"} else "ui"
    if field == "prompt":
        from .question_presentation import gap_sentence_task
        if gap_sentence_task(question) is not None:
            return "study"   # a production question shown as a cloze: its prompt is Japanese
        practice = question.get("practice") if isinstance(question, Mapping) else None
        if isinstance(practice, Mapping) and practice.get('task_family') == 'translation_wordbank':
            return 'ui'
        if (isinstance(practice, Mapping) and isinstance(practice.get("task_family"), str)
                and (kind, practice["task_family"]) in {
                ("vocab_orthography", "contextual_orthography"),
                ("vocab_recall", "word_form_recall"),
                ("grammar_transform", "grammar_transform")}):
            return "study"
        kinds = {"vocab_meaning", "vocab_reading", "vocab_usage", "vocab_zh_ja_contrast",
                 "grammar_meaning", "grammar_cloze", "reading_comprehension", "targeted_correction",
                 "vocab_audio_word", "vocab_reading_choice", "vocab_context_choice"}
        return "study" if kind in kinds else "ui"
    if field in {"answer", "choice", "input"}:
        kinds = {"vocab_reading", "vocab_recall", "vocab_orthography", "vocab_usage",
                 "vocab_audio_word", "vocab_reading_choice", "vocab_context_choice",
                 "grammar_cloze", "grammar_transform", "grammar_reorder",
                 "targeted_correction", "controlled_sentence_production"}
        return "study" if kind in kinds else "ui"
    return "ui"


def _plain_prompt_parts(question, prompt):
    """Separate known mixed legacy fields without guessing their language."""
    kind = question.get("kind") if isinstance(question, Mapping) else None
    if kind == "vocab_orthography" and " · " in prompt:
        reading, meaning = prompt.split(" · ", 1)
        return [(reading, "study"), (meaning, "ui")]
    if (kind == "vocab_meaning" and question.get("guided")
            and "\n" in prompt and prompt.endswith("\n" + question.get("answer", ""))):
        stimulus, meaning = prompt.rsplit("\n", 1)
        return [(stimulus, "study"), (meaning, "ui")]
    if kind == "grammar_cloze":
        if prompt.startswith("变化已发生，状态仍持续："):
            instruction, stimulus = prompt.split("：", 1)
            return [(instruction + "：", "ui"), (stimulus, "study")]
        if question.get("target_id") == "grammar:te_form:godan_mu":
            # The old stem exercise includes a Chinese verb-class gloss inside
            # the stimulus. Leave that composite in the instruction face.
            return [(prompt, "ui")]
    return [(prompt, learning_text_role(question))]


def build_prompt_block(app, question, preferences=None, *, size=20, available_width=None, known_ids=None):
    """Render safe annotations, then emphasize only exact public target text.

    known_ids: see prompt_support (kana for words the learner has not learned).
    """
    from .question_presentation import has_public_prompt, question_presentation

    # A prosody canvas also uses its prompt as the screen reader description.
    # A hidden transcript must not reach the canvas or the emphasis fragment.
    if not has_public_prompt(question):
        return _build_prompt_block(app, question, preferences, size=size, available_width=available_width,
                                   known_ids=known_ids)
    if 'prosody_cue' in question:
        from .prosody_cue_ui import cue_widget
        return cue_widget(question, width=available_width or 320)

    block = _build_prompt_block(app, question, preferences, size=size, available_width=available_width,
                                known_ids=known_ids)
    presentation = question_presentation(question)
    fragment = block._feedback_fragment
    fragment["instruction"] = presentation["instruction"]
    spans = presentation["target_spans"]
    return _emphasize_prompt_block(block, question.get('prompt', ''), spans)


def _emphasize_prompt_block(block, prompt, spans, *, selected=False):
    from .example_highlight import configure_example_text, EMPHASIS_COLOR
    from .typography import configure_study_ranges

    fragment = block._feedback_fragment
    if not spans:
        return block
    if fragment.get("lines"):
        bodies = [cell.children[-1] for row in block.children for cell in row.children]
    else:
        bodies = list(block.children) if getattr(block, "children", ()) else [block]
    offset, aligned = 0, []
    for body in bodies:
        text = str(body.text)
        start = prompt.find(text, offset)
        if start < 0 or prompt[offset:start].strip(" \n\r\t·"):
            return block
        end = start + len(text)
        local = [{"start": max(start, span["start"]) - start,
                  "end": min(end, span["end"]) - start,
                  "quote": prompt[max(start, span["start"]):min(end, span["end"])]}
                 for span in spans if max(start, span["start"]) < min(end, span["end"])]
        aligned.append((body, local))
        offset = end
    if prompt[offset:].strip():
        return block
    for body, local in aligned:
        if local:
            configure_study_ranges(body, [(span["start"], span["end"]) for span in local],
                                   font_family='sans-serif' if selected else 'serif')
            configure_example_text(body, local)
            if len(local) == 1 and local[0]["start"] == 0 and local[0]["end"] == len(str(body.text)):
                if getattr(body, "style", None) is not None:
                    body.style.font_weight = "bold"
                    body.style.color = EMPHASIS_COLOR
    if selected:
        block._cloze_selected_spans = deepcopy(spans)
        fragment['selected_spans'] = deepcopy(spans)
    else:
        block._practice_target_spans = deepcopy(spans)
        fragment["target_spans"] = deepcopy(spans)
    return block


def render_prompt_plan(app, question, plan, *, size=20, available_width=None):
    """Render an already safety-filtered plan, including selected gap text."""
    block = _build_prompt_block(app, question, size=size, available_width=available_width, plan=plan)
    return _emphasize_prompt_block(block, plan['prompt'], plan.get('selected_spans', ()), selected=True)


_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_ANSWER_GAP = re.compile(r"（\s*）|\(\s*\)|_{2,}|＿{2,}")


def vocab_recall_meaning_context(question, prompt=None):
    """Split a two-line Chinese vocab_recall prompt ('<target meaning>\\n<example context>')
    into (meaning, context) for visual hierarchy; return None for single-line prompts,
    Japanese cloze/dialogue prompts, or non-vocab_recall questions.
    """
    if not isinstance(question, Mapping) or question.get("kind") != "vocab_recall":
        return None
    if learning_text_role(question, "prompt") != "ui":
        return None
    text = question.get("prompt", "") if prompt is None else prompt
    if not isinstance(text, str) or "\n" not in text:
        return None
    meaning, context = (part.strip() for part in text.split("\n", 1))
    if not meaning or not context or "\n" in context:
        return None
    if _ANSWER_GAP.search(meaning) or _ANSWER_GAP.search(context) or _KANA_RE.search(context):
        return None
    return meaning, context


def _build_prompt_block(app, question, preferences=None, *, size=20, available_width=None, plan=None,
                        known_ids=None):
    """Native wrapping word cells: annotation above body, no hidden answer links.

    All sizes can grow with the system font setting, and no fixed height clips
    the two text lines. Very long words retain their own wrapping cell rather
    than shrinking the user's requested type size. Works on both Toga backends.
    """
    from .ui_components import MUTED, label, col

    if plan is None:
        plan = answering_prompt_support(question, preferences, known_ids)
    if not plan["furigana_visible"] and not plan["accent_visible"]:
        recall_split = vocab_recall_meaning_context(question, plan["prompt"])
        if recall_split is not None:
            meaning, context = recall_split
            result = col(
                label(meaning, size=size, bold=True, text_role="ui", wrap=False, margin_bottom=4),
                label(f"例句语境：{context}", size=max(12, size - 6), color=MUTED, text_role="ui", wrap=False),
            )
            result._prompt_support = plan
            result._feedback_fragment = {"kind": "question_prompt", "question_id": question.get("id"),
                "target_id": question.get("target_id"), "plan": deepcopy(plan), "font_size": size}
            return result
        parts = _plain_prompt_parts(question, plan["prompt"])
        labels = [label(text, size=size, text_role=role, wrap=False) for text, role in parts]
        result = labels[0] if len(labels) == 1 else col(*labels)
        result._prompt_support = plan
        result._feedback_fragment = {"kind": "question_prompt", "question_id": question.get("id"),
            "target_id": question.get("target_id"), "plan": deepcopy(plan), "font_size": size}
        return result
    result, lines, available_width, scale = furigana_block(
        app, plan["segments"], size=size, available_width=available_width,
        text_role=learning_text_role(question))
    result._prompt_support = plan
    result._feedback_fragment = {"kind": "question_prompt", "question_id": question.get("id"),
        "target_id": question.get("target_id"), "plan": deepcopy(plan), "font_size": size,
        "available_width": available_width, "font_scale": scale, "lines": deepcopy(lines)}
    return result


def is_single_reading_recall(question):
    """Identify a reviewed kana retrieval in a saved use task, without consulting the current lesson."""
    from .kana_orthography import kana_sound_key
    from .learning_practice_policy import practice_metadata_view
    answer = question.get("answer")
    if (question.get("kind") != "vocab_recall" or question.get("guided")
            or question.get("family") != "word" or question.get("ability") != "use"
            or question.get("input_mode") != "text" or question.get("strict") is not True
            or not isinstance(answer, str) or not kana_sound_key(answer) or question.get("accepted_answers") != [answer]
            or any(question.get(field) for field in (
                "choices", "alternative_answers", "audio_only", "requires_audio", "audio_text", "optional_audio_text"))):
        return False
    meta = practice_metadata_view(question)
    return bool(meta and meta["task_family"] == "kana_reading_recall" and meta["scaffold"] == "retrieval")


def entered_reading_utterance(question: dict, result: dict, *, standard: str = "") -> str:
    """Speak only a different, graded kana reading from the saved response."""
    presentation = result.get("presentation")
    if (result.get("outcome") != "incorrect" or result.get("correct") is True
            or (isinstance(presentation, dict) and presentation.get("translation_opened") is True)
            or result.get("assisted") or result.get("revealed") or result.get("error_category") == "spelling"
            or question.get("guided") or result.get("initial_diagnostic") or result.get("diagnostic_needs_teaching")):
        return ""
    actual = result.get("answered_text")
    expected = question.get("answer")
    if question.get("kind") == "vocab_reading_choice":
        from .learning_questions import ambiguous_sound_question
        choices = question.get("choices")
        if (question.get("family") != "word" or question.get("ability") != "reading"
                or question.get("input_mode") != "choice" or result.get("correct") is not False
                or result.get("reading_correct") is True or not isinstance(choices, (list, tuple))
                or actual not in choices or expected not in choices or ambiguous_sound_question(question)):
            return ""
    elif question.get("kind") == "vocab_recall":
        if (result.get("correct") is not False or result.get("reading_correct") is True
                or expected != standard or not is_single_reading_recall(question)):
            return ""
    elif (question.get("kind") != "vocab_reading" or question.get("input_mode") != "text"
          or result.get("reading_correct") is not False):
        return ""
    return _different_reading(actual, expected)


def selected_word_utterance(check, result, standard):
    """Only offer a comparison for the two choices verified by the heard-word retry."""
    from .learning_questions import unique_sound_option_reading

    choice = result.get("answered_text")
    if check.focus != "听音选词" or choice not in check.options or choice == check.answer:
        return ""
    reading = unique_sound_option_reading(choice)
    return _different_reading(reading, standard) if reading else ""


def selected_spelling_utterance(question, result, standard):
    other = _selected_spelling_reading(question, result, standard)
    return _different_reading(other, standard) if other else ""


def spelling_contrast_note(question, result, marked):
    """Compare the actual inflected forms, and distinguish missing data from identical kana."""
    other = _selected_spelling_reading(question, result, marked)
    if not other:
        return ""
    if other == marked:
        return f"两项都读「{marked}」，要看句意来选。"
    if _different_reading(other, marked):
        if other == result["answered_text"]:
            return f"标记处读「{marked}」。再和「{other}」对照一下。"
        # A reviewed option span covers just the option. Joining it to a number
        # in the question can change the pronunciation of both (e.g. 一人).
        choice = result["answered_text"]
        if _KANJI.fullmatch(choice):
            start = question["practice"]["target_spans"][0]["start"]
            prefix = question["prompt"][:start].rstrip()
            if prefix and (prefix[-1].isdecimal() or prefix[-1] in "〇零一二三四五六七八九十百千万億兆"):
                return f"这里只对照选项「{choice}」的读音「{other}」。和数字连读时，读音可能会变。"
        return f"「{result['answered_text']}」读作「{other}」。"
    return ""


def _selected_spelling_reading(question, result, standard):
    """After a spelling miss, use only the exact template's reviewed option readings."""
    from .question_readings import question_entry

    presentation = result.get("presentation")
    if (question.get("kind") != "vocab_orthography" or question.get("ability") != "use"
            or result.get("correct") is not False or result.get("outcome") != "incorrect"
            or result.get("initial_diagnostic") or result.get("diagnostic_needs_teaching")
            or question.get("strict") is not True or (presentation is not None and not isinstance(presentation, dict))
            or (isinstance(presentation, dict) and presentation.get("translation_opened") is True)
            or result.get("revealed") or result.get("assisted") or question.get("guided")
            or not marked_recall_audio(question, standard)):
        return ""
    selected, expected = result.get("answered_text"), question.get("answer")
    choices = question.get("choices")
    if (not isinstance(choices, (tuple, list)) or not isinstance(selected, str) or not isinstance(expected, str)
            or selected == expected or selected not in choices or expected not in choices):
        return ""
    entry = question_entry(question)
    if entry is None:
        return ""

    if _option_reading(entry, expected) != standard:
        return ""
    # Kana-only loanwords have no kanji spans. Use their literal spelling only
    # for a reviewed, explicitly named choice, never to fill a missing kanji reading.
    if selected not in entry["options"] and re.fullmatch(r"[ァ-ヴー]{2,32}", selected):
        from .learning_questions import reviewed_option_notes
        if selected in reviewed_option_notes(question).get(selected, "") and _different_reading(selected, standard):
            return selected
    return _option_reading(entry, selected)


def _option_reading(entry, text):
    # Spans cover kanji. Keep the surrounding kana, including inflected endings.
    spans = entry["options"].get(text)
    if not spans:
        return ""
    for start, end, kana, _ in reversed(spans):
        text = text[:start] + kana + text[end:]
    return text


def _marked_spelling_voice(question, answer):
    """Prefer the exact inflected form when the prompt and the answer agree independently."""
    from .question_presentation import reviewed_kana_span
    from .question_readings import question_entry

    span = reviewed_kana_span(question, "contextual_orthography")
    if (not span or question.get("task") != "选出标记词的写法。"
            or not isinstance(question.get("choices"), (tuple, list)) or answer not in question["choices"]):
        return ""
    entry = question_entry(question)
    if not entry:
        return ""
    return _exact_recall_audio(span["quote"], _option_reading(entry, answer))


def _different_reading(actual, expected):
    from .answer_speech import clean_utterance
    from .kana_orthography import kana_sound_key
    from .pitch_accent import morae

    actual_key, expected_key = kana_sound_key(actual), kana_sound_key(expected)
    if not actual_key or not expected_key or actual_key == expected_key:
        return ""
    for key in (actual_key, expected_key):
        # A pitch group boundary alone does not make a synthesizable
        # contrast. Keep uncertain lengths/stops out of the learner voice.
        if (len(key) > 32 or key[0] in "ぁぃぅぇぉっゃゅょゎゕゖー" or not morae(key)
                or key.endswith("っ") or re.search("っ[あいうえおっんー]|[んー]ー", key)):
            return ""
    return clean_utterance(actual)


def meaning_recall_audio(question: dict, standard: str) -> str:
    """A listening cue may only replay the exact public kana, never a gloss or earlier recording."""
    from .question_presentation import kana_meaning_cue

    if question.get("family") != "word" or not standard or not kana_meaning_cue(question):
        return ""
    return _exact_recall_audio(question["practice"]["target_spans"][0]["quote"], standard)


def marked_recall_audio(question: dict, standard: str) -> str:
    """For an eligible local recheck, match the entire marked reading to the word voice."""
    from .question_presentation import reviewed_kana_span

    if question.get("kind") == "vocab_meaning":
        return meaning_recall_audio(question, standard)
    if (question.get("kind") != "vocab_orthography" or question.get("family") != "word"
            or question.get("task") != "选出标记词的写法。" or not standard):
        return ""
    span = reviewed_kana_span(question, "contextual_orthography")
    return _exact_recall_audio(span["quote"], standard) if span else ""


def _exact_recall_audio(word, standard):
    if word != standard or len(word) > 32 or word[0] in "ぁぃぅぇぉっゃゅょァィゥェォッャュョー":
        return ""
    return word


def course_replay_segments(question: dict, standard: str) -> tuple[str, ...]:
    """Optional post-answer replay. Keep the primary word speaker and autoplay unchanged."""
    from .answer_speech import answer_replay_segments, word_dialogue_segments
    from .learning_practice_policy import practice_metadata_view
    from .question_presentation import has_public_prompt

    segments = answer_replay_segments(standard)
    if (segments or not standard or question.get("family") != "word"
            or question.get("kind") != "vocab_meaning" or question.get("input_mode") != "choice"
            or question.get("guided") or question.get("requires_audio") or not has_public_prompt(question)):
        return segments
    prompt = question.get("prompt")
    if not isinstance(prompt, str) or "\n" not in prompt or learning_text_role(question) != "study":
        return ()
    practice = practice_metadata_view(question)
    if not practice or practice["task_family"] != "word_in_context":
        return ()
    return word_dialogue_segments(prompt)


def course_answer_audio_text(question: dict, *, lookup_item=None) -> str:
    """Speak the Japanese content of a course question on its result page, never a Chinese meaning or pitch chart.

    Shared by course result/guide pages (learning_ui) and practice-deck result pages (deck_course):
    gap answers are read in their completed Japanese context so particles such as は/へ are not
    pronounced as isolated kana names. ``lookup_item(target_id)`` supplies a word lesson's reading.
    """
    from .answer_speech import (clean_utterance, completed_cloze_utterance, extract_quoted_japanese,
                                is_chinese_narrative, pronunciation_utterance)
    from .learning_questions import LISTENING_KINDS, PRONUNCIATION_KINDS, READING_CHOICE_KIND
    from .multi_cloze import is_cloze_question
    from .pitch_practice import is_pitch_question

    if is_pitch_question(question):
        return ""
    kind = question.get("kind")
    answer = str(question.get("answer") or "").strip()
    if kind in LISTENING_KINDS:  # the heard stimulus is the Japanese of the question
        return clean_utterance(question.get("audio_text") or "")
    if kind in {"vocab_reading", READING_CHOICE_KIND}:
        return clean_utterance(answer)
    if question.get("family") == "word" and kind in {
            "vocab_meaning", "vocab_recall", "vocab_orthography", "vocab_zh_ja_contrast"}:
        item = (lookup_item(question.get("target_id")) if callable(lookup_item) else None) or {}
        if item.get("personal_reading", {}).get("pending"):
            return ""
        if item.get("reading"):
            if kind == "vocab_orthography" and not item.get("personal_reading"):
                voice = _marked_spelling_voice(question, answer)
                if voice:
                    return clean_utterance(voice)
            from .result_readings import marked_reading
            return clean_utterance(marked_reading(question, item) or item["reading"])
    prompt = str(question.get("prompt") or "").strip()
    parts = _plain_prompt_parts(question, prompt)
    japanese = [text for text, role in parts if role == "study"]
    if len(japanese) == 1:
        public_text = japanese[0]
    elif len(japanese) > 1 and len(japanese) == len(parts) and kind not in PRONUNCIATION_KINDS:
        public_text = "\n".join(japanese)
    else:
        public_text = ""
    if kind in PRONUNCIATION_KINDS:
        return pronunciation_utterance(question, public_text)
    if is_cloze_question(question):
        return completed_cloze_utterance(question)
    if learning_text_role(question, "answer") == "study":
        spoken_answer = re.split(r"／| / ", answer, maxsplit=1)[0]
        if public_text and len(_ANSWER_GAP.findall(public_text)) == 1:
            completed = clean_utterance(_ANSWER_GAP.sub(lambda match: spoken_answer, public_text))
            if completed:
                return completed
            if kind == "grammar_cloze" and "\n" in public_text:
                from .answer_speech import completed_dialogue_utterance
                from .learning_practice_policy import practice_metadata_view
                practice = practice_metadata_view(question)
                if practice and practice["task_family"] == "dialogue_response":
                    dialogue = completed_dialogue_utterance(public_text, spoken_answer)
                    if dialogue:
                        return dialogue
        spoken = clean_utterance(spoken_answer)
        if spoken:
            return spoken
        if question.get("family") == "word":
            item = (lookup_item(question.get("target_id")) if callable(lookup_item) else None) or {}
            if not item.get("personal_reading", {}).get("pending") and item.get("reading"):
                return clean_utterance(item["reading"])
        return ""
    if public_text and not _ANSWER_GAP.search(public_text):
        if is_chinese_narrative(public_text):
            return extract_quoted_japanese(public_text)
        spoken = clean_utterance(re.sub(r"／| / ", "、", public_text))
        if (not spoken and kind == "grammar_meaning" and question.get("input_mode") == "choice"
                and public_text == question.get("prompt") and not question.get("guided")
                and not any(question.get(k) for k in ("requires_audio", "ai_generated", "personal_rubric"))):
            from .answer_speech import meaning_scene_utterance
            from .learning_practice_policy import practice_metadata_view
            from .question_presentation import has_public_prompt
            practice = practice_metadata_view(question)
            if (practice and practice.get("reviewed") is True and practice["scaffold"] == "recognition"
                    and practice["task_family"] in ("grammar_in_context", "information_extraction")
                    and has_public_prompt(question)):
                return meaning_scene_utterance(public_text, practice["target_spans"],
                                               passage=practice["task_family"] == "information_extraction")
        return spoken
    return ""

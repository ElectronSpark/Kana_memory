"""One optional written or recognition reading check after a saved course result."""
from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
import json

from ..answer_input import available
from ..answer_policy.kana_answer import kana_text
from ..assessment_policy import assessment_decision, settlement_decision
from ..learning_evidence import LearningEvidenceStore, recheck_draft_key, recheck_event_id
from ..pitch_accent import morae
from ..reading_reflection import REPORTS, valid_report
from ..learning_questions import (READING_CHOICE_KIND, ambiguous_sound_question, build_learning_question,
                                  grade_learning_answer, practice_templates, retired_practice_variants, sound_variants,
                                  typed_answer_normal)
from ..word_sound_questions import is_kana_written_word, normal_reading

_READING_MODES = {"vocab_reading": "text", READING_CHOICE_KIND: "choice"}
_SELECTION_REASON = "post_answer_reading_recheck"


def reason_for(question, result):
    """The current answer can justify a short check of how the word sounds."""
    if question.get("kind") == "vocab_recall":
        from ..question_presentation import has_public_prompt
        from ..question_support import entered_reading_utterance
        if (not question.get("day0_practice") and has_public_prompt(question)
                and entered_reading_utterance(question, result, standard=question.get("answer"))):
            return "刚才写的假名和本课读音不同。看词再试一次，不重复评分。"
        return None
    if (question.get("family") != "word" or question.get("ability") != "reading"
            or question.get("kind") not in _READING_MODES or question.get("day0_practice")
            or result.get("initial_diagnostic") or result.get("diagnostic_needs_teaching")
            or result.get("error_category") == "spelling"):
        return None
    prompt, answer = question.get("prompt"), question.get("answer")
    if (not isinstance(prompt, str) or not isinstance(answer, str)
            or ambiguous_sound_question(question)
            or is_kana_written_word({"title": prompt, "reading": answer})):
        return None
    if (question["kind"] == READING_CHOICE_KIND and question.get("input_mode") == "choice"
            and result.get("outcome") == "correct" and result.get("correct") is True
            and not question.get("guided") and not result.get("assisted") and not result.get("revealed")):
        return "刚才选对了。若还不确定，可以再试一次，不重复评分。"
    if result.get("reading_correct") is True:
        return None
    if result.get("outcome") == "revealed":
        return "刚才查看了答案。"
    if (result.get("outcome") == "incorrect" and result.get("correct") is False
            and not result.get("assisted") and not result.get("revealed")
            and (question.get("input_mode") == "choice" or result.get("reading_correct") is False)):
        return "刚才的作答与本课读音不符。"
    return None


@dataclass(frozen=True)
class ReadingContrast:
    prompt: str
    options: tuple[str, str]
    answer: str
    segment: bool = False


def _length_contrast(target, given):
    """Pair a single extra/missing mora with the one before it, keeping both options readable."""
    longer, shorter = sorted((target, given), key=len, reverse=True)
    if len(longer) != len(shorter) + 1 or len(shorter) < 2 or len(longer) > 12:
        return None
    positions = [i for i in range(len(longer)) if longer[:i] + longer[i + 1:] == shorter]
    if len(positions) != 1 or positions[0] == 0:
        return None
    index = positions[0]
    # Keep an ordinary kana as the start of each option. Avoid giving away the
    # longer choice by mixing hiragana and katakana in the added mora.
    anchor = longer[index - 1]
    if normal_reading(anchor) in ("ー", "っ", "ん"):
        return None
    scripts = {normal_reading(part) == part for part in longer if part != "ー"}
    if len(scripts) != 1:
        return None
    suffix = longer[index + 1:]
    prompt = "".join(longer[:index - 1]) + "（　）" + "".join(suffix)
    pair = anchor + longer[index]
    return (prompt, pair, anchor) if len(target) > len(given) else (prompt, anchor, pair)


@dataclass(frozen=True)
class ReadingRecheck:
    source_id: str
    event_id: str
    reason: str
    question: dict
    answered: str | None = None
    correct: bool | None = None
    error_category: str | None = None
    recognition: dict | None = None
    self_report: str | None = None
    selected_correctly: bool = False
    original_contrast: ReadingContrast | None = None
    draft: dict | None = None

    @property
    def report_options(self):
        return tuple((key, title) for key, title in REPORTS.items()
                     if (key in {"guessed", "unsure"}) == self.selected_correctly)

    @property
    def standard_audio(self) -> str:
        from ..question_support import course_answer_audio_text
        return course_answer_audio_text(self.question) if self.answered is not None else ""

    @property
    def entered_audio(self) -> str:
        from ..question_support import entered_reading_utterance
        if self.correct is not False or not self.answered:
            return ""
        if self.question.get("kind") == READING_CHOICE_KIND:
            return entered_reading_utterance(self.question, {
                "answered_text": self.answered, "correct": False, "outcome": "incorrect",
                "error_category": self.error_category})
        if self.error_category != "reading" or self.question.get("kind") != "vocab_reading":
            return ""
        judgement = grade_learning_answer(self.question, self.answered)
        return entered_reading_utterance(self.question, {
            **judgement, "answered_text": self.answered, "outcome": judgement.get("status")})

    @property
    def recall_beats(self) -> tuple[str, ...]:
        """A hint for the whole reference reading, without labelling a guessed error location."""
        if (self.correct is not False or not self.answered or self.self_report == "typo"
                or ambiguous_sound_question(self.question)):
            return ()
        kind = self.question.get("kind")
        if kind == READING_CHOICE_KIND:
            if self.answered not in (self.question.get("choices") or ()) or self.error_category == "spelling":
                return ()
        elif kind != "vocab_reading" or self.error_category != "reading":
            return ()
        standard = self.question.get("answer")
        parts = morae(standard)
        if (not 3 <= len(parts) <= 12 or "".join(parts) != standard
                or not morae(self.answered) or normal_reading(self.answered) == normal_reading(standard)):
            return ()
        return parts

    @property
    def contrast(self) -> ReadingContrast | None:
        """A voluntary comparison after a definite mismatch, never an inferred error cause."""
        if (self.correct is not False or not self.answered or self.self_report == "typo"
                or ambiguous_sound_question(self.question)
                or self.error_category == "spelling" or self.question.get("kind") not in _READING_MODES):
            return None
        target = morae(self.question["answer"])
        given = morae(self.answered)
        typed_miss = self.question["kind"] == "vocab_reading" and self.error_category == "reading"
        chosen_miss = (self.question["kind"] == READING_CHOICE_KIND
                       and self.answered in (self.question.get("choices") or ()))
        return _reading_contrast(self.event_id, target, given, verified=typed_miss or chosen_miss)


def spelling_segment(question, result, standard):
    """Practice one same-sound spelling difference without implying a pronunciation error."""
    from ..kana_orthography import allowed_word_spellings
    from ..question_support import is_single_reading_recall
    from .answer_display import LocalChoice
    given = result.get("answered_text")
    presentation = result.get("presentation")
    if (result.get("error_category") != "spelling" or result.get("outcome") != "incorrect"
            or result.get("correct") is not False or result.get("reading_correct") is not True
            or result.get("spelling_correct") is not False or result.get("assisted") or result.get("revealed")
            or result.get("initial_diagnostic") or result.get("diagnostic_needs_teaching")
            or (isinstance(presentation, dict) and presentation.get("translation_opened") is True)
            or not question.get("id") or question.get("day0_practice") or not is_single_reading_recall(question)
            or standard != question["answer"] or not isinstance(given, str) or not 2 <= len(standard) <= 16
            or len(given) != len(standard) or given in allowed_word_spellings(standard)):
        return None
    offsets = [i for i, ch in enumerate(standard) if given[i] != ch]
    if len(offsets) != 1:
        return None
    i = offsets[0]
    right, other = standard[i], given[i]
    if ({right, other} not in ({"ず", "づ"}, {"じ", "ぢ"})
            or not all("ぁ" <= ch <= "ゖ" or ch == "ー" for ch in standard)
            or grade_learning_answer(question, given).get("error_category") != "spelling"):
        return None
    prompt = standard[:i] + "（　）" + standard[i + 1:]
    contrast = _contrast_options(question["id"], prompt, right, other, segment=False)
    return LocalChoice("同音，选本课写法", prompt, right, contrast.options, standard, focus="假名写法")


def _recall_contrast(question, result, standard):
    from ..question_support import entered_reading_utterance
    if question.get("kind") != "vocab_recall" or not question.get("id"):
        return None
    entered = entered_reading_utterance(question, result, standard=standard)
    if not entered:
        return None
    return _reading_contrast(question["id"], morae(standard), morae(entered), verified=True)


def contextual_reading_check(question, result, item):
    """Contrast an attested dictionary reading with the required sentence form."""
    import re
    from ..question_presentation import contextual_reading_span, question_presentation
    from ..question_support import entered_reading_utterance
    from .answer_display import LocalChoice

    if (not item or item.get("family") != "word" or item.get("id") != question.get("target_id")
            or item.get("personal_reading") or not question.get("id") or result.get("correct") is not False
            or question.get("day0_practice") or ambiguous_sound_question(question)):
        return None
    entered = entered_reading_utterance(question, result)
    title, base, answer = item.get("title"), item.get("reading"), question.get("answer")
    if (not entered or not isinstance(title, str) or not re.fullmatch(r"[一-鿿々]+[ぁ-ゖ]+", title)
            or not all(isinstance(s, str) and re.fullmatch("[ぁ-ゖ]{1,16}", s) for s in (base, answer))
            or normal_reading(entered) != base or answer == base):
        return None
    span = contextual_reading_span(question, question_presentation(question))
    if not span:
        return None
    start, end, surface = span
    stem = re.match(r"[一-鿿々]+", title).group()
    if (surface == title or not surface.startswith(stem) or not base.endswith(title[len(stem):])
            or not answer.endswith(surface[len(stem):]) or grade_learning_answer(question, base).get("correct") is not False
            or grade_learning_answer(question, answer).get("correct") is not True):
        return None
    options = (base, answer) if sha256(question["id"].encode()).digest()[0] % 2 else (answer, base)
    prompt = question["prompt"]
    marked = prompt[:start] + "【" + surface + "】" + prompt[end:]
    return LocalChoice("选句中标记处的读音", marked, answer, options,
                       f"句中「{surface}」读 {answer}\n原形「{title}」读 {base}", focus="句中读音")


def recall_segment(question, result, standard):
    """A local comparison of a reviewed kana recall with its target. No learning event."""
    from .answer_display import LocalChoice
    contrast = _recall_contrast(question, result, standard)
    if not contrast:
        return None
    part = "补回这一段" if contrast.segment else "补回这一拍"
    return LocalChoice(part, contrast.prompt, contrast.answer, contrast.options, standard, focus="本课读音")


def _reading_contrast(event_id, target, given, *, verified):
    if len(target) != len(given):
        if not verified:
            return None
        pair = _length_contrast(target, given)
        if not pair:
            return None
        prompt, right, other = pair
        return _contrast_options(event_id, prompt, right, other, segment=True)
    if not 2 <= len(target) <= 12:
        return None
    different = [i for i, (a, b) in enumerate(zip(target, given)) if normal_reading(a) != normal_reading(b)]
    if len(different) == 2 and len(target) > 2 and verified:
        # Keep the complete shared context. Joining separated differences
        # would produce a distractor that the learner never actually gave.
        start, end = different
        scripts = {normal_reading(m) == m for m in target + given if m != "ー"}
        if (end != start + 1 or len(scripts) != 1
                or any(normal_reading(parts[start]) in ("ー", "っ", "ん") for parts in (target, given))):
            return None
        prompt = "".join(target[:start]) + "（　）" + "".join(target[end + 1:])
        return _contrast_options(event_id, prompt, "".join(target[start:end + 1]),
                                      "".join(given[start:end + 1]), segment=True)
    if len(different) != 1:
        return None
    index = different[0]
    right, other = target[index], given[index]
    # Mixed scripts must not single out the right button by its writing system.
    if right != "ー" and other != "ー" and (normal_reading(right) == right) != (normal_reading(other) == other):
        return None
    prompt = "".join(target[:index]) + "（　）" + "".join(target[index + 1:])
    return _contrast_options(event_id, prompt, right, other, segment=False)


def _contrast_options(event_id, prompt, right, other, *, segment):
    options = (right, other)
    if sha256(event_id.encode()).digest()[0] % 2:
        options = (other, right)
    return ReadingContrast(prompt, options, right, segment)


def _source(store, learning, source_id):
    source = learning.get_question(source_id)
    if source is None or source["status"] != "pending" or not source.get("result"):
        return None
    result = source["result"]
    reason = reason_for(source, result)
    if not reason:
        return None
    from ..course_practice_source import for_assessment
    item = for_assessment(learning.get_item(source["target_id"]), source)
    if not item or is_kana_written_word(item):
        return None
    if source.get("kind") == "vocab_recall":
        units = {unit["ability"]: unit for unit in item.get("units", ())}
        if (item.get("revision") != source.get("revision") or source.get("answer") != item.get("reading")
                or item.get("personal_reading") or item.get("personal_revision") or item.get("ai_generated")
                or any(not units.get(key, {}).get("instruction_ready") or units[key].get("suspended")
                       for key in ("reading", "use"))):
            return None
    decision = settlement_decision(item, source, result.get("assessment"), store=store)
    if decision["settlement_channel"] != "formal":
        return None
    learning.require_available(item["id"])
    return source, item, reason


def _same_reading_question(question, item, source):
    """Use a plain written form and this exact dictionary reading and sense."""
    mode = _READING_MODES.get(question.get("kind"))
    return (mode is not None and question.get("input_mode") == mode
            and question.get("target_id") == item["id"]
            and question.get("revision") == item["revision"]
            and question.get("prompt") == item["title"]
            and not question.get("audio_text") and question.get("prompt_visible") is not False
            and normal_reading(question["answer"]) == normal_reading(source["answer"])
            and normal_reading(question["answer"]) not in normal_reading(item["title"]))


def _question(store, item, source, kind, templates, retired):
    if templates is not None:
        variants = enumerate(templates.get(kind, ()))
    elif kind == READING_CHOICE_KIND:
        variants = sound_variants(item, kind)
    else:
        variants = [(0, {})]
    source_choices = set(source.get("choices", ()))
    for variant, _ in sorted(variants, key=lambda pair: set(pair[1].get("choices", ())) == source_choices):
        if (kind, variant) in retired:
            continue
        try:
            question = build_learning_question(item, kind, variant=variant, templates=templates)
        except (KeyError, ValueError, TypeError):
            continue
        if (_same_reading_question(question, item, source)
                and assessment_decision(item, question, purpose="guided_practice", store=store)["assessment_eligible"]):
            return {**question, "selection_reason": _SELECTION_REASON, "evidence_mode": "exposure_only"}
    return None


def _original_contrast(source, check):
    """After a successful recheck, the original mistake may still merit a short comparison."""
    first = source["result"]
    entered = first.get("answered_text")
    if (check.correct is not True or check.self_report == "typo" or first.get("outcome") != "incorrect"
            or first.get("correct") is not False or first.get("assisted") or first.get("revealed")
            or first.get("error_category") == "spelling" or first.get("reading_correct") is True
            or not isinstance(entered, str) or not entered or len(entered) > 40
            or source.get("answer") != check.question.get("answer")):
        return None
    if source.get("kind") == "vocab_recall":
        from ..question_presentation import has_public_prompt
        if source.get("day0_practice") or not has_public_prompt(source):
            return None
        return _recall_contrast(source, first, check.question["answer"])
    if source.get("kind") == READING_CHOICE_KIND:
        if entered not in (source.get("choices") or ()):
            return None
    elif source.get("kind") != "vocab_reading" or first.get("reading_correct") is not False:
        return None
    return replace(check, question=source, answered=entered, correct=False, error_category="reading").contrast


def _receipt_check(receipt, source, item, reason):
    snapshot = json.loads(receipt["snapshot_json"])
    question = snapshot.get("assessment_question")
    answered = snapshot.get("answered_text")
    if (not isinstance(question, dict) or not _same_reading_question(question, item, source)
            or snapshot.get("selection_reason") != _SELECTION_REASON or receipt["eligible"]
            or receipt["retracted"] or not isinstance(answered, str) or not answered):
        return None
    outcome = receipt["outcome"]
    if question["input_mode"] == "choice":
        if outcome not in {"correct", "incorrect"} or answered not in question["choices"]:
            return None
    elif (outcome not in {"correct", "incorrect", "unresolved"}
          or not kana_text(answered, typed_answer_normal(question))):
        return None
    report = snapshot.get("reading_self_report")
    check = ReadingRecheck(source["id"], receipt["event_id"], reason, question, answered,
                           True if outcome == "correct" else False if outcome == "incorrect" else None,
                           snapshot.get("error_category") or None, self_report=report if valid_report(report) else None,
                           selected_correctly=source["result"].get("outcome") == "correct")
    return replace(check, original_contrast=_original_contrast(source, check))


def _draft_identity(question):
    # Local generated question IDs are not stable across processes.
    fields = ("target_id", "revision", "kind", "prompt", "answer", "input_mode")
    data = [question.get(key) for key in fields] + [sorted(question.get("choices") or ())]
    return sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def _valid_draft(check, text, script, report):
    return (isinstance(text, str) and len(text) <= 480 and all(c.isprintable() for c in text)
            and script in (None, "hiragana", "katakana")
            and (report is None or (valid_report(report) and report in dict(check.report_options)))
            and (check.question["input_mode"] == "text" or (not text and script is None)))


def save_draft(store, check, text, script, report):
    if check.answered is not None or not _valid_draft(check, text, script, report):
        return False
    draft = None
    if text or script == "katakana" or report or check.question["input_mode"] == "choice":
        draft = dict(identity=_draft_identity(check.question), text=text, script=script, report=report)
    return LearningEvidenceStore(store).save_recheck_draft(check.source_id, draft)


def _restore(store, check):
    draft = store.get_setting(recheck_draft_key(check.event_id))
    if not isinstance(draft, dict) or set(draft) != {"identity", "text", "script", "report"}:
        return check
    for candidate in (check, switch_to_recognition(check)):
        if (candidate and draft["identity"] == _draft_identity(candidate.question)
                and _valid_draft(candidate, draft["text"], draft["script"], draft["report"])):
            return replace(candidate, draft=draft)
    return check


def start(store, learning, source_id, *, writing=False, system_japanese=False):
    source_info = _source(store, learning, source_id)
    if source_info is None:
        return None
    source, item, reason = source_info
    event_id = recheck_event_id(source_id)
    receipt = LearningEvidenceStore(store).practice_exposure(event_id)
    if receipt:
        return _receipt_check(receipt, source, item, reason)
    templates = practice_templates(item)
    retired = retired_practice_variants(item, templates)
    question = _question(store, item, source, READING_CHOICE_KIND, templates, retired)
    success = source["result"].get("outcome") == "correct"
    if writing:
        typed = _question(store, item, source, "vocab_reading", templates, retired)
        if typed is not None and available(typed, system_japanese=system_japanese):
            return _restore(store, ReadingRecheck(source_id, event_id, reason, typed, recognition=question,
                                                  selected_correctly=success))
    if question:
        return _restore(store, ReadingRecheck(source_id, event_id, reason, question, selected_correctly=success))
    return None


def switch_to_recognition(check):
    if check.answered is None and check.recognition is not None:
        return replace(check, question=check.recognition, recognition=None, draft=None)
    return None


def submit(store, learning, check, answer, *, now=None, self_report=None):
    """Verify a single voluntary check with no formal score or exposure interval."""
    if check.answered is not None or not isinstance(answer, str):
        return None
    if self_report is not None and not valid_report(self_report):
        raise ValueError("请选择有效的自评，或跳过自评。")
    question = check.question
    if question["input_mode"] == "choice":
        if answer not in question["choices"]:
            return None
    elif len(answer) > 160 or not kana_text(answer, typed_answer_normal(question)):
        raise ValueError("请补全假名读音再核对。")
    source_info = _source(store, learning, check.source_id)
    if source_info is None:
        return None
    source, item, reason = source_info
    if (self_report is not None and
            (self_report in {"guessed", "unsure"}) != (source["result"].get("outcome") == "correct")):
        raise ValueError("自评与原题结果不符。")
    if (not _same_reading_question(question, item, source) or ambiguous_sound_question(question)
            or not assessment_decision(item, question, purpose="guided_practice", store=store)["assessment_eligible"]):
        return None
    judgement = grade_learning_answer(question, answer)
    status = judgement.get("status")
    if status not in {"correct", "incorrect"} and (question["input_mode"] == "choice" or status != "unresolved"):
        return None
    result = {**judgement, "answered_text": answer}
    if self_report is not None:
        result["reading_self_report"] = self_report
    receipt = LearningEvidenceStore(store).record_course_practice_exposure(check.event_id, question, result, now=now)
    return _receipt_check(receipt, source, item, reason)

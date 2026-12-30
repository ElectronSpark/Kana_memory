"""Headless, strictly read-only services for question bank & learning records browsing."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import CancelledError
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import re
import json
import pickle
import unicodedata
from threading import Lock
from typing import Any

from .. import learning_content, learning_questions, question_support, question_delta
from ..answer_policy import source as overlay_source
from ..answer_result_ui import answer_text
from ..card_management import CardManager
from ..content_availability import AVAILABLE, state_text
from ..content_caches import content_cache
from ..content_library_index import LazyMapping, SharedMapping, inventory_signature
from ..content_pack import shard_reads
from ..domain import _utc
from ..learning_store import pending_review_state
from ..practice_archive import archived_attempts
from ..records.service import archive_answer_text, course_history_question, course_history_response
from ..practice_preferences import PRACTICE_KINDS, WORD_PRACTICE_KINDS
from ..question_presentation import question_presentation
from .progress import action_snapshot, grammar_check_reason, history_attempt_details, lesson_progress
from . import answer_progress
from . import recall_cards
from ..result_explanations import course_explanation, shown_option_notes
from ..swipe_navigation import adjacent_ids
from ..word_blocks import reorder_cue_index
from .display import (
    build_item_questions_model,
    build_lessons_model,
    build_question_detail_model,
    build_records_browse_model,
    build_records_item_detail_model,
    build_records_kana_detail_model,
    domain_label,
)
from .model import (
    ABILITY_LABELS,
    ALL_FAMILIES,
    ALL_KINDS,
    COURSE_HISTORY_CHOICES,
    COURSE_HISTORY_LIMIT,
    COURSE_STATUS_CHOICES,
    EARLY_WORDS,
    NEXT_DAY_CHECK,
    FACT_CHECK,
    GRAMMAR_CHECK,
    HISTORY_PAGE_SIZE,
    HISTORY_SOURCE_CHOICES,
    KANA_STATUS_CHOICES,
    LESSONS_PAGE_SIZE,
    QUESTIONS_PAGE_SIZE,
    RATING_LABELS,
    RECORDS_PAGE_SIZE,
    SENTENCE_CHECK,
    WORD_CHECKS,
    QuestionBankDetailModel,
    QuestionBankItemModel,
    QuestionBankLessonsModel,
    RecordsBrowseItemDetailModel,
    RecordsBrowseKanaDetailModel,
    RecordsBrowseModel,
)

# Preserve existing imports of the headless record helpers.
_formal_answer_progress = answer_progress.formal_answer_progress
_reading_reports = answer_progress.reading_reports
_word_suggestion = answer_progress.word_suggestion
_grammar_recall_card = recall_cards.grammar_recall_card
_kana_recall_card = recall_cards.kana_recall_card
_last_word_check = recall_cards.last_word_check
_listening_recall_card = recall_cards.listening_recall_card
_meaning_recall_card = recall_cards.meaning_recall_card
_recall_voice = recall_cards.recall_voice
_safe_recall_prompt = recall_cards.safe_recall_prompt
_sentence_recall_card = recall_cards.sentence_recall_card
_visual_replay = recall_cards.visual_replay
_visual_word_card = recall_cards.visual_word_card


def _kind_label(kind: str) -> str:
    return learning_questions.KIND_LABELS.get(kind, kind)


def _heard_before_choice(row):
    """A prompt exposure, a short response tier and the final graded choice are separate observations."""
    from ..listening_replies import KINDS, report
    if (row["kind"] not in KINDS or row["retracted"] or row["choice_preview"] != "false"
            or row["outcome"] not in {"correct", "incorrect", "unresolved"}
            or not isinstance(row["answered_text"], str) or not row["answered_text"].strip()):
        return "", False
    presentation = action_snapshot(row, "presentation_json")
    if presentation.get("audio_used") is not True or presentation.get("options_before_audio") is not False:
        return "", False
    label = report(presentation)
    if label:
        return "选项前短答 · " + label, True
    if presentation.get("reply_prompt_seen") is True:
        return "看过短答提问", False
    return "", False


def _history_evidence(row, rated, before_choice):
    if row["retracted"]:
        return ("作答证据已撤回",)
    outcome = row["outcome"]
    status = {
        "correct": "答对", "incorrect": "未答对", "revealed": "已看答案",
        "device_failure": "设备异常", "invalid": "题目无效", "cancelled": "已取消",
    }.get(outcome, "仅记录")
    if outcome in {"device_failure", "invalid", "cancelled"}:
        return (status,)
    rating = RATING_LABELS.get(row["rating"], "") if rated else ""
    if rated and row["rating"] == 1:
        rating = ("选择再学一次" if outcome == "correct" and not row["assisted"]
                  else "自动记为再学一次")
    order = {"true": "先看选项", "false": "先听再看选项"}.get(row["choice_preview"], "")
    if before_choice:
        order = before_choice
        status = {"correct": "随后选对", "incorrect": "随后选错"}.get(outcome, "随后选择未计分")
    return (
        order,
        status,
        "用过提示" if row["assisted"] and outcome != "revealed" else "",
        "看过译文" if row["translated"] else "",
        rating,
    )


def _history_choice_comparison(question, selected):
    """Only the submitted pair, from inline notes or the matching reviewed template."""
    from ..learning_questions import DERIVED_KINDS, SOUND_KINDS, reviewed_option_notes
    from ..result_explanations import option_notes_parts
    if not question or question.get("input_mode") != "choice" or question.get("ai_generated"):
        return ""
    choices = question.get("choices")
    answer = question.get("answer")
    if (not isinstance(choices, list) or not all(isinstance(c, str) and c.strip() for c in choices)
            or len(set(choices)) != len(choices) or not isinstance(answer, str)
            or answer not in choices or selected not in choices or selected == answer):
        return ""
    if not isinstance(question.get("option_notes"), dict):
        if (not isinstance(question.get("practice_source"), dict)
                or question.get("kind") in DERIVED_KINDS or question.get("kind") in SOUND_KINDS):
            return ""
    notes = reviewed_option_notes(question)
    if answer not in notes or selected not in notes:
        return ""
    primary, _ = option_notes_parts({**question, "option_notes": notes}, selected)
    return primary


def _history_kana(text: str, *, query: bool = False) -> str:
    # Keep voicing, length and small kana distinct. Only fold kana queries.
    if query and not all("ぁ" <= ch <= "ゖ" or "ァ" <= ch <= "ヶ" or "ｦ" <= ch <= "ﾟ"
               or ch in "ー゙゚" for ch in text):
        return ""
    return "".join(chr(ord(ch) - 0x60) if "ァ" <= ch <= "ヶ" else ch
                   for ch in unicodedata.normalize("NFKC", text))


def _course_history_entry(row, chosen, *, include_response):
    rated = row["role"] == "primary" and row["rating"] is not None
    outcome = row["outcome"]
    source = "课程评分" if rated else "课程未计分"
    before_choice, replied = _heard_before_choice(row)
    if row["retracted"] and chosen in {"课程错答", "课程提示或揭晓"}:
        return None
    if chosen == "课程错答":
        if not rated or outcome != "incorrect":
            return None
    elif chosen == "课程提示或揭晓":
        if not rated or not (row["assisted"] or row["translated"] or outcome == "revealed"):
            return None
    elif chosen == "短答后选择":
        if not replied:
            return None
    elif chosen not in {"全部来源", source}:
        return None
    cid = str(row["content_id"])
    item = learning_content.get_learning_item(cid)
    parts = (
        ABILITY_LABELS.get(row["ability"], row["ability"]),
        _kind_label(row["kind"]) if row["kind"] else "",
        *_history_evidence(row, rated, before_choice),
    )
    response = course_history_response(row) if include_response and not row["retracted"] else ""
    filled_sentence = False
    comparison = ""
    if response and rated and outcome == "incorrect":
        from ..course_line.gap_feedback import whole_gap_response
        question = course_history_question(row)
        comparison = _history_choice_comparison(question, row["answered_text"])
        if not row["assisted"] and not row["translated"]:
            filled_sentence = whole_gap_response(question, row["answered_text"])
    return {
        "source_label": source,
        "title": str(item.get("title") if item else cid),
        "detail_line": " · ".join(p for p in parts if p),
        "at_utc": str(row["occurred_at_utc"] or ""),
        "response": response,
        "filled_sentence": filled_sentence,
        "choice_comparison": comparison,
        "final_choice": bool(before_choice),
    }


def _position_nav(
    sequence: Sequence[str],
    current_id: str,
    *,
    unit: str = "项",
) -> tuple[str | None, str | None, str | None]:
    idx, total, prev_id, next_id = adjacent_ids(sequence, current_id)
    if idx < 0:
        return None, None, None
    return f"第 {idx + 1} / {total} {unit} · 可左右滑动切换", prev_id, next_id


def _label_to_kind(label: str) -> str | None:
    if not label or label == ALL_KINDS:
        return None
    for code, name in learning_questions.KIND_LABELS.items():
        if name == label:
            return code
    return label


def _matches_lesson_family(item: Mapping[str, Any], family: str) -> bool:
    if family == ALL_FAMILIES:
        return True
    if family == "pronunciation":
        return item.get("domain") == "pronunciation"
    if family == "word":
        return item.get("family") == "word" and item.get("domain") != "pronunciation"
    if family == "grammar":
        return item.get("family") == "grammar" and item.get("domain") != "pronunciation"
    return True


def _matches_lesson_query(item: Mapping[str, Any], needle: str) -> bool:
    if not needle:
        return True
    fields = (
        item.get("id", ""),
        item.get("title", ""),
        item.get("reading", ""),
        item.get("meaning", ""),
        item.get("category", ""),
    )
    return any(needle in str(v).lower() for v in fields if v)


def _active_templates_for_item(item: Mapping[str, Any]) -> list[tuple[str, int, Mapping[str, Any]]]:
    """Return all non-retired (kind, variant_index, raw_template) tuples for one lesson (read-only).

    Falls back to legacy question builders (variant 0 per supported kind) when an item has no
    reviewed practice templates (for example, legacy or public demo word lessons).
    """
    if item.get("instruction_status") == "instruction_missing":
        return []
    item_dict = dict(item)
    templates = learning_questions.practice_templates(item_dict)
    if templates is None:
        return _legacy_questions(item_dict)
    kinds = set(learning_questions.question_kinds(item_dict, templates=templates))
    retired = learning_questions.retired_practice_variants(item_dict, templates)
    active: list[tuple[str, int, Mapping[str, Any]]] = []
    for kind, rows in templates.items():
        if kind not in kinds or not isinstance(rows, Sequence):
            continue
        for variant, raw in enumerate(rows):
            if (kind, variant) in retired:
                continue
            if isinstance(raw, Mapping):
                active.append((str(kind), variant, raw))
    return active


def _legacy_questions(item, *, kind=None):
    """The locally buildable fallback of a lesson which has no reviewed template table."""
    active = []
    kinds = learning_questions.question_kinds(item, templates=None)
    for name in kinds:
        if kind is not None and name != kind:
            continue
        try:
            built = learning_questions.build_learning_question(item, name, variant=0, templates=None)
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(built, Mapping):
            active.append((name, 0, built))
    return active


def _question_counts(item, *, kind=None):
    if item.get("instruction_status") == "instruction_missing":
        return {}
    counts = learning_questions.active_practice_counts(item, kind=kind)
    if counts is None:
        return {name: 1 for name, _, _ in _legacy_questions(item, kind=kind)}
    # question_kinds only needs the presence of a nonempty entry per kind.
    # Reuse the counters so list filters do not rebuild complete template tables.
    kinds = set(learning_questions.question_kinds(item, templates=counts))
    return {name: count for name, count in counts.items() if name in kinds}


class QuestionBankLessonUnavailable(KeyError):
    """A lesson is absent from the active question bank."""


class QuestionBankQuestionUnavailable(ValueError):
    """A listed question cannot still be opened by the displayed identity."""


def _personal_question_sha(question):
    if question.get("personal_rubric") or question.get("assessment_blocked_reason"):
        return learning_questions.template_fingerprint(question)
    return None


def _bank_question(item, entry):
    """Resolve an exact active slot, without the planner's modulo fallback."""
    kind, variant = str(entry["kind"]), int(entry["variant"])
    changed = "这道题已不在当前列表，请重新选择。"
    if item.get("instruction_status") == "instruction_missing":
        raise QuestionBankQuestionUnavailable(changed)
    templates = learning_questions.practice_templates(item)
    if kind not in learning_questions.question_kinds(item, templates=templates):
        raise QuestionBankQuestionUnavailable(changed)
    if templates is None:
        if variant != 0:
            raise QuestionBankQuestionUnavailable(changed)
    else:
        rows = templates.get(kind, ())
        if (not isinstance(rows, Sequence) or not 0 <= variant < len(rows)
                or not isinstance(rows[variant], Mapping)
                or (kind, variant) in learning_questions.retired_practice_variants(item, templates)
                or learning_questions.template_fingerprint(rows[variant]) != entry.get("source_sha")):
            raise QuestionBankQuestionUnavailable(changed)
    try:
        question = learning_questions.build_learning_question(item, kind, variant=variant, templates=templates)
    except (KeyError, TypeError, ValueError) as error:
        raise QuestionBankQuestionUnavailable("这道题暂时无法打开，请从题目列表选择其他题目。") from error
    if templates is None:
        if learning_questions.template_fingerprint(question) != entry.get("source_sha"):
            raise QuestionBankQuestionUnavailable(changed)
    elif _personal_question_sha(question) != entry.get("personal_sha"):
        raise QuestionBankQuestionUnavailable(changed)
    return question


@content_cache
@lru_cache(maxsize=1)
def _inventory_generation():
    return object()


def _inventory_item_key(item):
    """Exact lesson value, including personal edits, without retaining the full template data.

    Extension library document slices already carry an exact digest, and never
    have to be decoded solely to look up a previous count.
    """
    templates = item.get("question_templates")
    if isinstance(templates, LazyMapping):
        item = dict(item, question_templates=(LazyMapping.__name__, templates.content_sha256()))
    elif isinstance(templates, SharedMapping):
        # A core catalogue view is not picklable. A shallow table is sufficient.
        item = dict(item, question_templates=dict(templates))
    try:
        return hashlib.sha256(pickle.dumps(item, protocol=pickle.HIGHEST_PROTOCOL), usedforsecurity=False).digest()
    except (pickle.PickleError, TypeError, AttributeError, ValueError):
        return None


def inventory_payload(rows, digest):
    """Only the catalogue identity and display counts belong in this derived resource."""
    from ..build_info import VERSION
    data = json.dumps([1, VERSION, digest, rows], ensure_ascii=False, separators=(",", ":")).encode("utf8")
    return hashlib.sha256(data).hexdigest().encode("ascii") + b"\n" + data


@content_cache
@lru_cache(maxsize=1)
def _bundled_inventory():
    from ..build_info import VERSION
    from ..content_pack import bundled_inventory_source

    source = bundled_inventory_source()
    if not source:
        return {}
    path, digest = source
    try:
        if path.stat().st_size > 8 * 1024 * 1024:
            return {}
        checksum, raw = path.read_bytes().split(b"\n", 1)
        if hashlib.sha256(raw).hexdigest().encode("ascii") != checksum:
            return {}
        schema, version, content, rows = json.loads(raw)
        if (schema, version, content) != (1, VERSION, digest) or not isinstance(rows, dict):
            return {}
        for row in rows.values():
            if (not isinstance(row, list) or len(row) != 2 or not isinstance(row[0], str)
                    or not isinstance(row[1], dict)
                    or any(k not in learning_questions.KIND_LABELS or type(n) is not int or n <= 0
                           for k, n in row[1].items())):
                return {}
        return rows
    except (OSError, ValueError, TypeError, RecursionError):
        return {}


@content_cache
@lru_cache(maxsize=1)
def _bundled_inventory_changes():
    from ..content_library_merge import CATALOGUE_NAMESPACES, catalogue_items
    from ..content_pack import QUESTION_DEPENDENCIES, bundled_index_changes, effective_catalogue

    all_changed, ids = bundled_index_changes({
        "learning_questions": ("GRAMMAR_QUESTIONS",),
        "varied_practice": ("items", "template_retirements"),
        "context_choice": ("items",),
        "word_sound_mix": ("cognate_words",),
        QUESTION_DEPENDENCIES: ("items",),
    })
    # A generated sound variant can change even on a byte-identical lesson:
    # another authored word can enter its distractor or accepted-reading pool.
    catalogue = effective_catalogue()
    sound_changed = any(
        catalogue.library_of(cid) == lib
        for lib in catalogue.extension_ids for name in CATALOGUE_NAMESPACES
        for cid, item in catalogue_items(catalogue.payloads.get(lib, {}).get(name))
        if item.get("family") == "word" or cid in catalogue.core_ids()
    )
    return all_changed, ids, sound_changed


def _indexed_counts(index, item, changes=(False, (), False), kind=None):
    all_changed, ids, sound_changed = changes
    if (all_changed or item.get("id") in ids or (sound_changed and item.get("family") == "word"
            and (kind is None or kind in learning_questions.SOUND_KINDS))):
        return None
    row = index.get(item.get("id"))
    if row is not None and row[0] == inventory_signature(item):
        return row[1]
    return None


class QuestionBankService:
    """Strictly read-only browser over the installed learning question bank."""

    def __init__(self, *, items_provider: Callable[[], Sequence[Mapping[str, Any]]] | None = None):
        self._items_provider = items_provider or learning_content.learning_item_views
        self._has_custom_provider = items_provider is not None
        self._generation = None
        self._inventory = OrderedDict()
        self._inventory_lock = Lock()

    def _counts(self, item, kind=None):
        spec = learning_questions.KIND_REGISTRY.get(kind)
        family = "pronunciation" if item.get("domain") == "pronunciation" else item.get("family")
        if spec is not None and spec.family != family:
            return {}
        generation = _inventory_generation()
        fingerprint = _inventory_item_key(item)
        content_id = item.get("id")
        if fingerprint is None or not isinstance(content_id, str):
            return _question_counts(item, kind=kind)
        identity = (content_id, fingerprint)
        with self._inventory_lock:
            if self._generation is not generation:
                self._generation = generation
                self._inventory.clear()
            counts = self._inventory.get(identity)
            if counts is not None:
                self._inventory.move_to_end(identity)
                if kind in counts:
                    return counts[kind]
                if None in counts:
                    return {kind: counts[None][kind]} if kind in counts[None] else {}
        related = learning_questions.related_inventory_counts(item, kind) if kind is not None else None
        if related is None:
            result = _question_counts(item, kind=kind)
        else:
            result = {kind: related[kind]} if related[kind] else {}
        if kind is None or kind in learning_questions.KIND_LABELS:
            with self._inventory_lock:
                if self._generation is generation:
                    counts = self._inventory.setdefault(identity, {})
                    if kind is None:
                        counts.clear()
                    if None not in counts:
                        if related is not None:
                            counts.update({name: {name: count} if count else {}
                                           for name, count in related.items()})
                        else:
                            counts[kind] = result
                    if len(self._inventory) > 8192:
                        self._inventory.popitem(last=False)
        return result

    @staticmethod
    def catalogue_generation():
        """An opaque identity invalidated with the installed content caches."""
        return _inventory_generation()

    def snapshot_items(self) -> list[dict[str, Any]]:
        """Read the provider on its owning thread before passing rows to a bank worker."""
        return [dict(item) for item in self._items_provider()]

    def all_lesson_ids(self) -> tuple[str, ...]:
        return tuple(str(item["id"]) for item in self.snapshot_items())

    def get_item(self, content_id: str) -> dict[str, Any] | None:
        if self._has_custom_provider:
            return next((dict(item) for item in self._items_provider() if item.get("id") == content_id), None)
        return learning_content.get_learning_item(content_id)

    def lesson_question_count(self, item: Mapping[str, Any]) -> int:
        return sum(self._counts(dict(item)).values())

    @shard_reads()
    def list_lessons(
        self,
        *,
        family: str = ALL_FAMILIES,
        query: str = "",
        selected_kind: str = ALL_KINDS,
        offset: int = 0,
        limit: int = LESSONS_PAGE_SIZE,
        items: Sequence[dict[str, Any]] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> QuestionBankLessonsModel:
        def check_request():
            if cancelled is not None and cancelled():
                raise CancelledError()

        check_request()
        needle = (query or "").strip().lower()
        target_kind = _label_to_kind(selected_kind)
        filtered = [
            item
            for item in (self.snapshot_items() if items is None else items)
            if _matches_lesson_family(item, family) and _matches_lesson_query(item, needle)
        ]
        # Android supplies a merged snapshot. Only byte-equivalent bundled lessons
        # can reuse counts, even when local or edited lessons share their ids.
        index = _bundled_inventory()
        changes = _bundled_inventory_changes() if index else (False, (), False)
        if target_kind is not None:
            check_request()
            matched: list[dict[str, Any]] = []
            matched_counts: dict[str, int] = {}
            spec = learning_questions.KIND_REGISTRY.get(target_kind)
            if spec is not None:
                filtered = [item for item in filtered if
                            ("pronunciation" if item.get("domain") == "pronunciation" else item.get("family"))
                            == spec.family]
            for start in range(0, len(filtered), 128):
                check_request()
                chunk = filtered[start:start + 128]
                known = [_indexed_counts(index, item, changes, target_kind) for item in chunk]
                if target_kind in learning_questions.SOUND_KINDS:
                    missing = [item for item, counts in zip(chunk, known) if counts is None]
                    if missing:
                        learning_questions.prefetch_sound_inventory(missing, target_kind)
                for item, counts in zip(chunk, known):
                    check_request()
                    if counts is None:
                        counts = self._counts(item, target_kind)
                    count = counts.get(target_kind, 0)
                    if count:
                        matched.append(item)
                        matched_counts[item["id"]] = count
            filtered = matched

        total = len(filtered)
        safe_offset = min(max(0, offset), max(0, ((total - 1) // limit) * limit)) if total else 0
        page_items = filtered[safe_offset : safe_offset + limit]

        entries: list[dict[str, Any]] = []
        for item in page_items:
            check_request()
            if target_kind is None:
                counts = _indexed_counts(index, item, changes, None)
                if counts is None:
                    counts = self._counts(item)
            else:
                counts = {target_kind: matched_counts[item["id"]]}
            shown_total = sum(counts.values())
            summary_parts = [f"{_kind_label(k)} {c}" for k, c in list(counts.items())[:3]]
            if len(counts) > 3:
                summary_parts.append("…")
            entries.append(
                {
                    "id": item["id"],
                    "title": item.get("title", item["id"]),
                    "domain_label": domain_label(item),
                    "question_count": shown_total,
                    "kind_summary": " / ".join(summary_parts),
                    "study_title": item.get("family") == "word" or item.get("domain") == "expression",
                }
            )

        kind_choices = [ALL_KINDS, *dict.fromkeys(learning_questions.KIND_LABELS.values())]
        return build_lessons_model(
            entries,
            total=total,
            family=family,
            query=query,
            selected_kind=selected_kind if selected_kind in kind_choices else ALL_KINDS,
            kind_choices=kind_choices,
            offset=safe_offset,
            limit=limit,
            matched_ids=[str(item["id"]) for item in filtered],
        )

    def list_item_questions(
        self,
        content_id: str,
        *,
        query: str = "",
        selected_kind: str = ALL_KINDS,
        offset: int = 0,
        limit: int = QUESTIONS_PAGE_SIZE,
        lesson_ids: Sequence[str] = (),
        deltas=None,
    ) -> tuple[QuestionBankItemModel, tuple[dict[str, Any], ...]]:
        item = self.get_item(content_id)
        if item is None:
            raise QuestionBankLessonUnavailable(content_id)
        active = _active_templates_for_item(item)
        present_kinds = list(dict.fromkeys(_kind_label(k) for k, _, _ in active))
        kind_choices = [ALL_KINDS, *present_kinds]
        chosen_kind = selected_kind if selected_kind in kind_choices else ALL_KINDS
        target_kind = _label_to_kind(chosen_kind)
        needle = (query or "").strip().lower()
        personal_templates = learning_questions.practice_templates(item) if item.get("personal_question_versions") else None

        filtered: list[dict[str, Any]] = []
        for kind, variant, raw in active:
            if target_kind is not None and kind != target_kind:
                continue
            preview, personal_sha = raw, None
            if personal_templates is not None:
                try:
                    made = learning_questions.build_learning_question(item, kind, variant=variant, templates=personal_templates)
                except (KeyError, TypeError, ValueError):
                    pass  # the detail reports the unavailable template without blocking the whole list
                else:
                    personal_sha = _personal_question_sha(made)
                    if personal_sha:
                        preview = made
            note = ""
            change = (deltas or {}).get((kind, variant))
            if change:
                try:
                    original = learning_questions.build_learning_question(item, kind, variant=variant)
                    if question_delta.matches(original, change):
                        preview = question_delta.project(original, change)
                        note = "已停用" if change["disabled"] else "已修改"
                    else:
                        note = "待核对"
                except (KeyError, ValueError, TypeError):
                    note = "待核对"
            prompt_text = str(preview.get("prompt") or "")
            task_text = str(preview.get("task") or "")
            hint_text = str(preview.get("hint") or "")
            ans_text = str(preview.get("answer") or "")
            fb_text = str(preview.get("feedback") or "")
            audio_text = str(preview.get("audio_text") or "")
            if needle and not any(
                needle in field.lower() for field in (prompt_text, task_text, hint_text, ans_text, fb_text, audio_text)
            ):
                continue
            filtered.append(
                {
                    "list_index": len(filtered),
                    "kind": kind,
                    "kind_label": _kind_label(kind),
                    "variant": variant,
                    "source_sha": learning_questions.template_fingerprint(raw),
                    "personal_sha": personal_sha,
                    "edit_note": note,
                    "prompt_preview": prompt_text or (f"🔊 {audio_text}" if audio_text else ""),
                    "cue_preview": hint_text or task_text,
                    "audio_text": audio_text,
                }
            )

        total = len(filtered)
        safe_offset = min(max(0, offset), max(0, ((total - 1) // limit) * limit)) if total else 0
        page_entries = filtered[safe_offset : safe_offset + limit]
        lesson_pos, prev_id, next_id = _position_nav(lesson_ids, content_id, unit="项")
        model = build_item_questions_model(
            item,
            page_entries,
            total=total,
            all_active_count=len(active),
            query=query,
            selected_kind=chosen_kind,
            kind_choices=kind_choices,
            offset=safe_offset,
            limit=limit,
            lesson_position_line=lesson_pos,
            previous_content_id=prev_id,
            next_content_id=next_id,
        )
        return model, tuple(filtered)

    def question_detail(
        self,
        content_id: str,
        entries: Sequence[Mapping[str, Any]],
        index: int,
        *, deltas=None,
    ) -> QuestionBankDetailModel:
        item = self.get_item(content_id)
        if item is None:
            raise QuestionBankLessonUnavailable(content_id)
        if not entries:
            raise QuestionBankQuestionUnavailable("当前列表没有可查看的题目。")
        clamped = max(0, min(index, len(entries) - 1))
        entry = entries[clamped]
        kind = str(entry["kind"])
        question = _bank_question(item, entry)
        change = (deltas or {}).get((kind, entry["variant"]))
        note = ""
        if change:
            if question_delta.matches(question, change):
                question = question_delta.project(question, change)
                note = "已停用" if change["disabled"] else "已修改"
            else:
                note = "待核对"
        pres = question_presentation(question)
        cue_idx = reorder_cue_index(question) if question.get("input_mode") == "reorder" else None
        raw_choices = list(question.get("choices") or ())
        choices_display: list[str] = []
        for idx, opt in enumerate(raw_choices):
            tag = "（题干已预印首块）" if cue_idx is not None and idx == cue_idx else ""
            choices_display.append(f"{idx + 1}. {opt}{tag}")

        ans = answer_text(question)
        accepted = [str(a) for a in (question.get("accepted_answers") or ()) if str(a).strip() and str(a) != ans]

        known_wrong_lines: list[str] = []
        row = overlay_source.question_row(question)
        if isinstance(row, Mapping) and isinstance(row.get("known_wrong"), Sequence):
            for kw in row["known_wrong"]:
                if isinstance(kw, Mapping) and kw.get("answer"):
                    fb = str(kw.get("feedback") or "").strip()
                    known_wrong_lines.append(f"{kw['answer']}：{fb}" if fb else str(kw["answer"]))
        for kw in question.get("known_wrong") or ():
            text = str(kw)
            if text and not any(line.startswith(text) for line in known_wrong_lines):
                known_wrong_lines.append(text)

        display_info = question_support.learning_question_display(question)
        gloss_lines = [
            f"{g['surface']}：{g['meaning']}"
            for g in (display_info.get("background_glosses") or ())
            if g.get("surface") and g.get("meaning")
        ]
        detail = {
            "kind": kind,
            "kind_label": _kind_label(kind),
            "input_mode": question.get("input_mode", "choice"),
            "ability": question.get("ability", ""),
            "personal_note": (note or question.get("assessment_blocked_reason")
                              or ("个人修订" if question.get("personal_rubric") else "")),
            "strict": bool(question.get("strict")),
            "sha": entry["source_sha"],
            "prompt_text": str(question.get("prompt") or ""),
            "prompt_role": question_support.learning_text_role(question),
            "audio_text": question.get("audio_text") or question_support.prompt_audio_text(question) or "",
            "cue_text": pres.get("instruction", ""),
            "raw_task": question.get("task", ""),
            "hint_text": pres.get("folded_hint", ""),
            "fold_hint": bool(pres.get("fold_hint")),
            "gloss_lines": gloss_lines,
            "choices": choices_display,
            "answer_text": ans,
            "accepted_lines": accepted[:12],
            "known_wrong_lines": known_wrong_lines[:10],
            "feedback_text": course_explanation(question),
            "option_notes_text": shown_option_notes(question),
        }
        return build_question_detail_model(item, detail, index=clamped, total=len(entries))


def _pending_kana_checks(queries, successful, now):
    """Choosing a spelling after a miss is not an independent recall of its reading."""
    from itertools import groupby
    from ..question_presentation import has_public_prompt

    if not successful:
        return
    rows = list(queries.recent_spelling_steps(successful, now))
    reports = queries.reading_reports(((r["question_id"], r["content_id"], r["revision"]) for r in rows
                                       if r["kind"] == "vocab_recall"), now)
    for cid, window in groupby(rows, key=lambda row: row["content_id"]):
        for count, row in enumerate(window):
            if not row["confirmed"] or (not count and row["question_id"] != successful[cid]):
                break
            q = action_snapshot(row)
            if (not has_public_prompt(q) or q.get("guided") or q.get("ai_generated") or q.get("day0_practice")
                    or q.get("id") != row["question_id"] or q.get("target_id") != cid or q.get("family") != "word"
                    or q.get("revision") != row["revision"] or q.get("ability") != "use" or q.get("kind") != row["kind"]):
                break
            if (row["kind"] == "vocab_orthography" and q.get("input_mode") == "choice"
                    and row["outcome"] == "correct" and row["rating"] in (2, 3, 4)):
                continue
            if (count and row["kind"] == "vocab_recall" and row["outcome"] == "incorrect"
                    and row["reading"] == q.get("answer") and question_support.is_single_reading_recall(q)):
                yield dict(row, after_spelling=count), reports.get((row["question_id"], cid, row["revision"]))
            break


def _rule_review(item, now):
    """Return only the short explanation of a lesson the learner has already opened."""
    if (item.get("family") != "grammar" or item.get("domain") in ("pronunciation", "expression")
            or item.get("ai_generated") or item.get("personal_revision") or item.get("read_only")
            or not any(u.get("ability") == "understanding" and not u.get("suspended")
                       for u in item.get("units") or ())):
        return ()
    checkpoint, instruction = item.get("checkpoint"), item.get("instruction")
    if not isinstance(checkpoint, dict) or not isinstance(instruction, dict):
        return ()
    try:
        if datetime.fromisoformat(checkpoint.get("instruction_exposed_at_utc")) > now:
            return ()
    except (TypeError, ValueError):
        return ()
    rule = instruction.get("rule")
    if not isinstance(rule, str) or not rule.strip():
        return ()
    parts = (instruction.get("summary"), rule)
    return tuple(dict.fromkeys(s.strip() for s in parts if isinstance(s, str) and s.strip()
                               and s.strip() != item.get("title")))


def _previous_rule_example(queries, item, now, study_day):
    """Reuse only the last completed meaning question, after its local study day."""
    from ..course_line.gap_feedback import grammar_recheck, grammar_record_recall
    from ..learning_evidence import reviewed_question

    rows = list(queries.latest_grammar_checks(now, content_id=item["id"]))
    if len(rows) != 1:
        return None
    row = rows[0]
    if (not row["current_evidence"] or row["translated"] or row["assisted"]
            or row["outcome"] not in ("correct", "incorrect") or row["revision"] != item.get("revision")):
        return None
    try:
        if study_day(datetime.fromisoformat(row["finalized_at"])) >= study_day(now):
            return None
    except (TypeError, ValueError):
        return None
    q, result = action_snapshot(row), action_snapshot(row, "result_json")
    meta = q.get("practice")
    if (q.get("id") != row["question_id"] or q.get("target_id") != item["id"]
            or q.get("revision") != item.get("revision") or q.get("ability") != "understanding"
            or not isinstance(meta, dict) or meta.get("task_family") != "grammar_in_context"
            or q.get("day0_practice") or q.get("personal_rubric") or result.get("assisted")
            or result.get("outcome") != row["outcome"] or not reviewed_question(q)):
        return None
    check = (grammar_record_recall if row["outcome"] == "correct" else grammar_recheck)(q, result)
    if not check or not check.focus:
        return None
    return check.sentence + "\n想想" + check.title.removeprefix("选"), check.answer


def _meaning_comparison(queries, item, now):
    """Compare the two latest independent choices, never infer the cause of a miss."""
    from ..question_presentation import has_public_prompt

    if (item.get("family") != "word" or item.get("personal_reading") or item.get("personal_revision")
            or item.get("ai_generated") or not _recall_voice(item)):
        return ()
    pair = []
    for ability, kind in (("understanding", "vocab_meaning"), ("listening", "vocab_audio_meaning")):
        latest = list(queries.latest_word_checks(ability, now, content_id=item["id"]))
        if len(latest) != 1:
            return ()
        row, _ = latest[0]
        correct = row["outcome"] == "correct"
        if (not row["current_evidence"] or row["kind"] != kind or row["assisted"] or row["translated"]
                or row["outcome"] not in ("correct", "incorrect") or row["rating"] not in ((2, 3, 4) if correct else (1,))):
            return ()
        q, result = action_snapshot(row), action_snapshot(row, "result_json")
        entered, view = result.get("answered_text"), result.get("presentation")
        if (q.get("family") != "word" or q.get("ability") != ability or q.get("kind") != kind
                or q.get("id") != row["question_id"] or q.get("input_mode") != "choice"
                or q.get("guided") or q.get("ai_generated") or q.get("personal_rubric")
                or q.get("day0_practice") or result.get("initial_diagnostic") or result.get("assisted")
                or result.get("revealed") or result.get("diagnostic_needs_teaching")
                or result.get("correct") is not correct or result.get("outcome") != row["outcome"]
                or not isinstance(view, dict) or view.get("translation_opened")
                or not learning_questions.matches_current_word_template(item, q)
                or not learning_questions.has_single_choice_answer(q) or entered not in q["choices"]
                or (entered == q["answer"]) != correct):
            return ()
        if ability == "listening":
            if (not row["played"] or row["previewed"] or view.get("audio_used") is not True
                    or view.get("options_before_audio") is not False or q.get("audio_text") != item["reading"]):
                return ()
        elif (not has_public_prompt(q) or q.get("requires_audio") or q.get("prompt") != item.get("title")
              or view.get("audio_used")):
            return ()
        pair.append((correct, q["answer"], frozenset(q["choices"])))
    written, heard = pair
    if written[0] == heard[0] or written[1:] != heard[1:]:
        return ()
    if written[0]:
        return ("同组选项 · 上次看词选义答对，听词选义未答对。下次先听，想好意思再看选项。",)
    return ("同组选项 · 上次听词选义答对，看词选义未答对。下次先看日文回想读音和意思，再听音核对。",)


class ReadOnlyRecordsService:
    """Strictly read-only browser over course records, kana cards, and recent review history."""

    def __init__(
        self,
        store: Any,
        learning_store: Any,
        repo: Any,
        *,
        card_manager_cls: Any = CardManager,
        question_bank: QuestionBankService | None = None,
        include_course_responses: bool = False,
    ):
        self._store = store
        self._learning_store = learning_store
        self._repo = repo
        self._card_manager_cls = card_manager_cls
        # Only the local viewer opts into the learner's submitted text and search over it.
        self._include_course_responses = include_course_responses
        self._bank = question_bank or QuestionBankService()

    def _course_unit_status(
        self,
        item: Mapping[str, Any],
        content: Mapping[str, Any],
        unit: Mapping[str, Any],
        *,
        enabled: set[str],
        availability: str,
        dep_blocked: bool,
        now: datetime,
        non_typing: bool,
    ) -> tuple[str, str | None, bool, bool, bool]:
        state = pending_review_state(self._learning_store, unit, content, enabled=enabled, non_typing=non_typing,
                                     available=availability == AVAILABLE, blocked=dep_blocked, now=now)
        eff_due, awaiting, due = state["practice_due_at_utc"], state["awaiting_rating"], state["due"]
        if availability != AVAILABLE:
            status = state_text(availability)
        elif unit["suspended"]:
            status = "已暂停"
        elif state["reserved"]:
            status = "检查掌握中"
        elif state["has_pending"] and not state["question_enabled"]:
            status = "题型未启用"
        elif state["paused_text"]:
            status = "免键入中，已保留"
        elif dep_blocked:
            status = "待前置"
        elif awaiting:
            status = "待评分"
        elif due:
            status = "现在可练"
        elif state["has_pending"] and item["stage"] == "intro":
            status = "初学中" if (item.get("checkpoint") or {}).get("instruction_exposed_at_utc") else "待初学"
            # A queued question is inaccessible until the introduction ends.
            eff_due = None
        elif state["has_pending"] and item["stage"] == "guide":
            status = "引导中"
            eff_due = None
        elif state["has_pending"]:
            status = "待练"
        elif unit["review_count"]:
            status = "暂未安排"
        else:
            status = "未练"
        can_recall = (availability == AVAILABLE and not dep_blocked and not unit["suspended"]
                      and not awaiting and not state["reserved"] and not state["answer_started"]
                      and not state["listening_started"])
        return status, eff_due, due, awaiting, can_recall

    def _summary_lines(self) -> tuple[str, str]:
        kana_stats = self._store.stats() if self._store is not None else {}
        kana_line = (
            f"假名：已练 {int(kana_stats.get('total_items', kana_stats.get('learned_kana', 0)))} 项 · "
            f"累计复习 {int(kana_stats.get('total_reviews', 0))} 次"
        )
        if self._learning_store is None:
            return "课程：暂未初始化课程学习库", kana_line
        queries = self._learning_store.store.queries
        total = queries.course_count()
        reviewed = queries.reviewed_course_count()
        return f"课程：已加入 {total} 项 · 已练 {reviewed} 项", kana_line

    def load_page(
        self,
        *,
        active_tab: str = "course",
        query: str = "",
        status_filter: str = "",
        offset: int = 0,
        now: datetime | None = None,
    ) -> RecordsBrowseModel:
        now = _utc(now)
        tz = getattr(self._store, "zone", None)
        summary_line, kana_summary_line = self._summary_lines()
        needle = (query or "").strip().lower()

        if active_tab == "course":
            chosen = status_filter if status_filter in COURSE_STATUS_CHOICES else COURSE_STATUS_CHOICES[0]
            rows, total, safe_offset, matched_ids = self._load_course_rows(needle, chosen, offset, now)
            return build_records_browse_model(
                summary_line=summary_line,
                kana_summary_line=kana_summary_line,
                active_tab="course",
                query=query,
                status_filter=chosen,
                total=total,
                offset=safe_offset,
                course_entries=rows,
                tz=tz,
                matched_course_ids=matched_ids,
            )

        if active_tab == "kana":
            chosen = status_filter if status_filter in KANA_STATUS_CHOICES else KANA_STATUS_CHOICES[0]
            rows, total, safe_offset, matched_ids = self._load_kana_rows(query, chosen, offset, now=now)
            return build_records_browse_model(
                summary_line=summary_line,
                kana_summary_line=kana_summary_line,
                active_tab="kana",
                query=query,
                status_filter=chosen,
                total=total,
                offset=safe_offset,
                kana_entries=rows,
                tz=tz,
                matched_kana_ids=matched_ids,
            )

        chosen = status_filter if status_filter in HISTORY_SOURCE_CHOICES else HISTORY_SOURCE_CHOICES[0]
        rows, total, safe_offset = self._load_history_rows(needle, chosen, offset, now=now)
        return build_records_browse_model(
            summary_line=summary_line,
            kana_summary_line=kana_summary_line,
            active_tab="history",
            query=query,
            status_filter=chosen,
            total=total,
            offset=safe_offset,
            history_entries=rows,
            tz=tz,
        )

    def all_course_ids(self) -> tuple[str, ...]:
        if self._learning_store is None:
            return ()
        return tuple(str(cid) for cid in self._learning_store.store.queries.course_ids())

    def all_kana_ids(self) -> tuple[str, ...]:
        if self._store is None or self._repo is None:
            return ()
        mgr = self._card_manager_cls(self._repo, self._store)
        probe = mgr.list_items(query="", status="all", kind="kana", offset=0, limit=1)
        total = int(probe.get("total", 0))
        if total <= 0:
            return ()
        full = mgr.list_items(query="", status="all", kind="kana", offset=0, limit=total)
        return tuple(str(item["content_id"]) for item in full.get("items") or ())

    def _word_check_sources(self, direction, now, *, content_id=None):
        queries = self._learning_store.store.queries
        successful = {}
        for row, report in queries.latest_word_checks(direction, now, content_id=content_id):
            if (direction == "use" and row["kind"] == "vocab_orthography" and row["outcome"] == "correct"
                    and row["rating"] in (2, 3, 4) and not row["assisted"] and not row["translated"]):
                successful[row["content_id"]] = row["question_id"]
            else:
                yield row, report
        yield from _pending_kana_checks(queries, successful, now)

    def _word_checks(self, direction, now, *, kind=None):
        checks = self._word_check_sources(direction, now)
        return {row["content_id"]: (reason, row["finalized_day"], row) for row, report in checks
                if (not kind or row["kind"] == kind) and (reason := _last_word_check(row, report))}

    def word_check_counts(self, now=None):
        """Count the exact same words opened by each recent-answer shortcut."""
        if self._learning_store is None:
            return ()
        now = _utc(now)
        counts = {}
        for ability in dict.fromkeys(direction for direction, _ in WORD_CHECKS.values()):
            for row, report in self._word_check_sources(ability, now):
                if _last_word_check(row, report):
                    key = ability, row["kind"] if ability == "use" else None
                    counts[key] = counts.get(key, 0) + 1
        return tuple((name, counts[key]) for name, key in WORD_CHECKS.items() if key in counts)

    def _early_word_checks(self, now):
        from ..adaptive_word_intake import ACTIVE_WINDOW
        from ..read_only_lessons import retired_ability

        start = now - ACTIVE_WINDOW
        recent = set(self._learning_store.store.teaching_queries.recent_word_introductions(start, now))
        if not recent:
            return {}
        checks = {}
        for row, report in self._word_check_sources("reading", now):
            cid = row["content_id"]
            if (cid not in recent or not row["current_evidence"] or retired_ability(cid, "reading")
                    or datetime.fromisoformat(row["finalized_at"]) < start):
                continue
            reason = _last_word_check(row, report)
            if not reason and row["outcome"] != "correct":
                continue
            label = reason or ("上次选对读音" if row["kind"] == "vocab_reading_choice" else "上次写对读音")
            checks[cid] = (label, row["finalized_day"], row, bool(reason))
        return checks

    def _grammar_checks(self, now, *, content_id=None, fact=False):
        queries = self._learning_store.store.queries
        for row in queries.latest_grammar_checks(now, content_id=content_id):
            if reason := grammar_check_reason(row, fact=fact):
                yield row, reason

    def _reading_window(self, now, *, with_trend=False):
        from datetime import timedelta
        from .progress import reading_trend, reading_window

        if self._learning_store is None:
            return (), {}
        store = self._learning_store.store
        # Include full local study days, including offset changes.
        days = 16 if with_trend else 10
        rows = store.queries.reading_followups(now - timedelta(days=days), now)
        if not with_trend:
            return reading_window(rows, store.study_day, now)
        rows = tuple(rows)
        lines, misses = reading_window(rows, store.study_day, now)
        return lines + reading_trend(rows, store.study_day, now), misses

    def reading_week(self, now=None):
        return self._reading_window(_utc(now))[0]

    def reading_week_detail(self, now=None):
        now = _utc(now)
        lines, misses = self._reading_window(now, with_trend=True)
        count = self._load_course_rows("", NEXT_DAY_CHECK, 0, now, misses=misses)[1] if misses else 0
        return lines, (NEXT_DAY_CHECK, count) if count else None

    def _next_day_checks(self, now, misses):
        from ..read_only_lessons import retired_ability

        if not misses:
            return {}
        return {cid: ("次日首题 · 未答对", row["finalized_day"], row)
                for row, report in self._word_check_sources("reading", now)
                if (misses.get(cid := row["content_id"]) == row["question_id"]
                    and row["current_evidence"] and not retired_ability(cid, "reading")
                    and _last_word_check(row, report))}

    def check_shortcuts(self, now=None):
        """Use the same cut-off and predicates as each read-only filter."""
        if self._learning_store is None:
            return ()
        now = _utc(now)
        words = tuple((name, count, "词") for name, count in self.word_check_counts(now))
        # Apply the same draft, availability and reusable-prompt checks as the sheet.
        if count := self._load_course_rows("", EARLY_WORDS, 0, now)[1]:
            words += ((EARLY_WORDS, count, "词"),)
        if count := self._load_course_rows("", SENTENCE_CHECK, 0, now)[1]:
            words += ((SENTENCE_CHECK, count, "句"),)
        lessons = {GRAMMAR_CHECK: 0, FACT_CHECK: 0}
        for row in self._learning_store.store.queries.latest_grammar_checks(now):
            if grammar_check_reason(row):
                lessons[GRAMMAR_CHECK] += 1
            elif grammar_check_reason(row, fact=True):
                lessons[FACT_CHECK] += 1
        return words + tuple((name, count, "课") for name, count in lessons.items() if count)

    def _load_course_rows(
        self, needle: str, chosen: str, offset: int, now: datetime, *, misses=None
    ) -> tuple[list[dict[str, Any]], int, int, tuple[str, ...]]:
        if self._learning_store is None:
            return [], 0, 0, ()
        queries = self._learning_store.store.queries
        prefs = self._learning_store.store.get_setting("learning_preferences_v1", {})
        enabled = set(learning_questions.stored_enabled_kinds(prefs))
        availability = self._learning_store.availability()

        direction, kind = WORD_CHECKS.get(chosen, (None, None))
        if chosen == EARLY_WORDS:
            direction = "reading"
            checks = self._early_word_checks(now)
        elif chosen == NEXT_DAY_CHECK:
            direction = "reading"
            checks = self._next_day_checks(now, self._reading_window(now)[1] if misses is None else misses)
        elif chosen == SENTENCE_CHECK:
            direction = "listening"
            checks = {row["content_id"]: ("上次听句 · 未答对", row["finalized_day"], row)
                      for row, _ in self._word_check_sources(direction, now)
                      if row["kind"] == "listening_comprehension" and row["outcome"] == "incorrect"}
        elif chosen in (GRAMMAR_CHECK, FACT_CHECK):
            direction, kind = "understanding", "grammar_meaning"
            checks = {row["content_id"]: (reason, row["finalized_day"], row)
                      for row, reason in self._grammar_checks(now, fact=chosen == FACT_CHECK)}
        else:
            checks = self._word_checks(direction, now, kind=kind) if direction else {}
        non_typing = self._learning_store.non_typing_only()
        priorities = {}
        group_sources = {}
        all_rows: list[dict[str, Any]] = []
        for cid in (checks if chosen in (EARLY_WORDS, SENTENCE_CHECK, NEXT_DAY_CHECK) else queries.course_ids()):
            if direction and cid not in checks:
                continue
            item = self._learning_store.get_item(cid)
            if not item:
                continue
            title = str(item.get("title") or cid)
            if needle and not any(
                needle in str(v).lower()
                for v in (cid, title, item.get("reading", ""), item.get("meaning", ""))
                if v
            ):
                continue
            content = queries.course_row(cid)
            avail = availability.state_of(cid)
            dep_blocked = bool(self._learning_store.prerequisite_status(cid).get("blocked"))
            has_suspended = False
            has_due = False
            kana_recall = None
            spelling_recall = None
            meaning_recall = None
            listening_recall = None
            grammar_recall = None
            ab_parts: list[str] = [checks[cid][0]] if direction else []
            for unit in item.get("units") or ():
                if direction and unit["ability"] != direction:
                    continue
                status, _, due, awaiting, can_recall = self._course_unit_status(
                    item, content, unit, enabled=enabled, availability=avail, dep_blocked=dep_blocked, now=now,
                    non_typing=non_typing,
                )
                if direction:
                    # A due answer in another direction cannot put this check at the front.
                    priorities[cid] = (not due, not (due and awaiting), -checks[cid][1])
                    if kind == "vocab_recall" and can_recall:
                        kana_recall = _kana_recall_card(checks[cid][2], item)
                    elif kind == "vocab_orthography" and can_recall:
                        spelling_recall = _visual_word_card(checks[cid][2], item)
                    elif direction == "reading" and can_recall:
                        kana_recall = _visual_word_card(checks[cid][2], item)
                    elif kind == "grammar_meaning" and can_recall:
                        grammar_recall = _grammar_recall_card(checks[cid][2], fact=chosen == FACT_CHECK)
                    elif direction == "understanding" and can_recall:
                        meaning_recall = _meaning_recall_card(checks[cid][2], item)
                    elif chosen == SENTENCE_CHECK and can_recall:
                        listening_recall = _sentence_recall_card(checks[cid][2], item)
                    elif direction == "listening" and can_recall:
                        listening_recall = _listening_recall_card(checks[cid][2], item)
                    ab_parts.append(status)
                    break
                has_suspended = has_suspended or bool(unit.get("suspended"))
                has_due = has_due or due
                ab_label = ABILITY_LABELS.get(str(unit["ability"]), str(unit["ability"]))
                ab_parts.append(f"{ab_label}:{status}({int(unit.get('review_count', 0))}次)")

            if direction and cid not in priorities:
                continue
            if chosen == SENTENCE_CHECK and not listening_recall:
                continue
            if chosen == NEXT_DAY_CHECK and not kana_recall:
                continue
            if chosen == EARLY_WORDS:
                if not kana_recall:
                    continue
                priorities[cid] = (not checks[cid][3], checks[cid][1])
            if chosen == "学习中" and item.get("stage") == "done":
                continue
            if chosen == "已加入复习" and item.get("stage") != "done":
                continue
            if chosen == "有暂停" and not has_suspended:
                continue
            if chosen == "有待练" and not has_due:
                continue

            if (kana_recall or spelling_recall or meaning_recall
                    or (listening_recall and chosen != SENTENCE_CHECK)):
                group_sources[cid] = item

            all_rows.append(
                {
                    "id": cid,
                    "title": title,
                    "family": item.get("family"),
                    "domain": item.get("domain"),
                    "stage": item.get("stage"),
                    "availability": avail,
                    "ability_summary": " · ".join(ab_parts),
                    "kana_recall": kana_recall,
                    "spelling_recall": spelling_recall,
                    "meaning_recall": meaning_recall,
                    "listening_recall": listening_recall,
                    "grammar_recall": grammar_recall,
                    "recall_voice": (_visual_replay(item, checks[cid][2], kana_recall, spelling_recall)
                                     if kana_recall or spelling_recall else
                                     action_snapshot(checks[cid][2])["audio_text"] if listening_recall else
                                     _recall_voice(item) if meaning_recall else ""),
                }
            )

        if direction:
            all_rows.sort(key=lambda row: priorities[row["id"]])
        total = len(all_rows)
        limit = RECORDS_PAGE_SIZE
        safe_offset = min(max(0, offset), max(0, ((total - 1) // limit) * limit)) if total else 0
        matched_ids = tuple(str(row["id"]) for row in all_rows)
        page = all_rows[safe_offset : safe_offset + limit]
        if group_sources:
            from ..reviewed_audio import word_groups
            from .progress import reading_hint
            with shard_reads():
                for row in page:
                    if row["kana_recall"]:
                        row["reading_hint"] = reading_hint(checks[row["id"]][2], row["kana_recall"][1])
                    if row["id"] in group_sources:
                        row["voice_groups"] = word_groups(group_sources[row["id"]], row["recall_voice"])
        return page, total, safe_offset, matched_ids

    def _load_kana_rows(
        self, query: str, chosen: str, offset: int, *, now: datetime | None = None
    ) -> tuple[list[dict[str, Any]], int, int, tuple[str, ...]]:
        if self._store is None or self._repo is None:
            return [], 0, 0, ()
        status_map = {
            "全部状态": "all",
            "已到期": "due",
            "未学": "new",
            "学习中": "learning",
            "复习中": "review",
            "重学": "relearning",
            "已暂停": "suspended",
            "今日暂缓": "buried",
        }
        limit = RECORDS_PAGE_SIZE
        status_code = status_map.get(chosen, "all")
        mgr = self._card_manager_cls(self._repo, self._store)
        page = mgr.list_items(
            query=query or "",
            status=status_code, now=now,
            kind="kana",
            offset=max(0, offset),
            limit=limit,
        )
        total = int(page.get("total", 0))
        safe_offset = min(max(0, offset), max(0, ((total - 1) // limit) * limit)) if total else 0
        if safe_offset != max(0, offset) and total > 0:
            page = mgr.list_items(
                query=query or "",
                status=status_code, now=now,
                kind="kana",
                offset=safe_offset,
                limit=limit,
            )
        rows = [
            {
                "content_id": item["content_id"],
                "title": item["title"],
                "subtitle": item["subtitle"],
                "summary_line": (
                    item["state_label"]
                    + (" · 已到期" if item.get("due") else "")
                    + f" · 已复习 {int(item.get('review_count', 0))} 次"
                ),
            }
            for item in page.get("items") or ()
        ]
        if total <= 0:
            matched_ids: tuple[str, ...] = ()
        elif safe_offset == 0 and total <= limit:
            matched_ids = tuple(str(r["content_id"]) for r in rows)
        else:
            full = mgr.list_items(
                query=query or "",
                status=status_code, now=now,
                kind="kana",
                offset=0,
                limit=total,
            )
            matched_ids = tuple(str(item["content_id"]) for item in full.get("items") or ())
        return rows, total, safe_offset, matched_ids

    def _attach_reply_recall(self, page, now):
        """Offer a local listening check only for an unchanged short prompt on an available lesson."""
        from ..listening_replies import LABELS, feedback_check
        learning = self._learning_store
        queries = learning.store.queries
        prefs = learning.store.get_setting("learning_preferences_v1", {})
        enabled = set(learning_questions.stored_enabled_kinds(prefs))
        seen = set()
        for entry in page:
            row = entry.pop("_reply_source", None)
            if row is None or row["kind"] not in enabled:
                continue
            question = course_history_question(row)
            if (not question or question.get("guided") or question.get("ai_generated")
                    or question.get("personal_rubric") or not isinstance(question.get("choices"), (list, tuple))
                    or row["answered_text"] not in question["choices"]):
                continue
            voice = question.get("audio_text")
            if not isinstance(voice, str) or not voice.strip() or voice in seen:
                continue
            presentation = action_snapshot(row, "presentation_json")
            check = feedback_check(question, presentation)
            if not check:
                continue
            cid = row["content_id"]
            if learning.availability().state_of(cid) != AVAILABLE or learning.prerequisite_status(cid)["blocked"]:
                continue
            item = learning.get_item(cid)
            if (not item or item.get("personal_revision") or item.get("ai_generated")
                    or learning_questions.retired_queued_question(item, question)):
                continue
            unit = next((u for u in item["units"] if u["ability"] == row["ability"]), None)
            if not unit:
                continue
            *_, can_recall = self._course_unit_status(
                item, queries.course_row(cid), unit, enabled=enabled, availability=AVAILABLE, dep_blocked=False,
                now=now, non_typing=learning.non_typing_only(),
            )
            if can_recall:
                entry["reply_recall"] = check.example
                entry["reply_alternate"] = check.alternate
                if not learning.non_typing_only():
                    entry["reply_check"] = check
                # A later choice may have tested a different detail.
                tier = presentation["reply_before_choices"]
                entry["reply_note"] = LABELS[tier]
                entry["revisit_reply"] = tier in {"wrong", "partial"}
                entry["recall_voice"] = voice
                seen.add(voice)

    def _matches_history_day(self, value: str, needle: str) -> bool:
        if len(needle) != 11 or not needle.endswith("日"):
            return False
        try:
            local = datetime.fromisoformat(value).astimezone(getattr(self._store, "zone", None))
            return local.strftime("%Y年%m月%d日") == needle
        except (TypeError, ValueError, OverflowError):
            return False

    def _load_history_rows(self, needle: str, chosen: str, offset: int, *, now: datetime) -> tuple[list[dict[str, Any]], int, int]:
        events: list[dict[str, Any]] = []
        skill_titles = {value: title for title, value in PRACTICE_KINDS.items()}
        skill_titles["word_romaji"] = "单词假名与罗马音互练"

        if (chosen == "全部来源" or chosen in COURSE_HISTORY_CHOICES) and self._learning_store is not None:
            queries = self._learning_store.store.queries
            # Native category screens need the latest attempts of that type. Keep the
            # summary-only stream and its original window unchanged.
            category = {
                "课程评分": "rated", "课程错答": "incorrect", "课程提示或揭晓": "help",
                "短答后选择": "reply", "课程未计分": "unrated",
            }.get(chosen) if self._include_course_responses else None
            rows = (queries.recent_course_events(limit=COURSE_HISTORY_LIMIT, category=category) if category
                    else queries.recent_course_events(limit=COURSE_HISTORY_LIMIT))
            details = history_attempt_details(rows, queries, now) if self._include_course_responses else {}
            for row in rows:
                entry = _course_history_entry(row, chosen, include_response=self._include_course_responses)
                if entry is not None:
                    if entry["response"]:
                        entry["attempt_detail"] = details.get(row["question_id"], "")
                    if self._include_course_responses and chosen == "短答后选择":
                        entry["_reply_source"] = row
                    events.append(entry)

        if chosen in {"全部来源", "假名评分", "词汇评分"} and self._store is not None:
            # Grow the ordered prefix only for sparse categories. Keep the store's
            # row-id tie break across skills, and apply search after the window.
            limit = 80
            while True:
                history = self._store.review_history(limit=limit, newest_first=True, include_states=False)
                if chosen == "全部来源":
                    break
                want_words = chosen == "词汇评分"
                matches = [e for e in history if (e["skill"] in WORD_PRACTICE_KINDS) == want_words]
                if len(matches) >= 80 or len(history) < limit:
                    history = matches
                    break
                limit *= 2
            for ev in history[:80]:
                source = "词汇评分" if ev["skill"] in WORD_PRACTICE_KINDS else "假名评分"
                cid = str(ev["content_id"])
                rec = None
                if self._repo is not None:
                    rec = (
                        self._repo.get_word(cid)
                        if ev["skill"] in WORD_PRACTICE_KINDS
                        else self._repo.get_kana(cid)
                    )
                    title = str((rec.get("form") or rec.get(ev["script"]) or cid) if rec else cid)
                else:
                    title = cid
                skill = skill_titles.get(str(ev["skill"]), str(ev["skill"]))
                rating = RATING_LABELS.get(int(ev["rating"]), str(ev["rating"]))
                events.append(
                    {
                        "source_label": source,
                        "title": title,
                        "detail_line": f"{skill} · {rating}",
                        "_word_reading": (
                            str(rec.get("reading") or rec.get("display_reading") or "")
                            if rec and ev["skill"] in WORD_PRACTICE_KINDS else ""
                        ),
                        "at_utc": str(ev.get("occurred_at_utc") or ""),
                    }
                )

        if chosen in {"全部来源", "未评级作答"} and self._store is not None:
            for obs in archived_attempts(self._store):
                q = obs.get("question") or {}
                title = str(q.get("prompt") or q.get("title") or obs.get("content_id") or "")
                events.append(
                    {
                        "source_label": "未评级作答",
                        "title": title,
                        "detail_line": f"已保存作答　{archive_answer_text(obs, include_short_reply=self._include_course_responses)}",
                        "at_utc": str(obs.get("at") or ""),
                    }
                )

        if needle:
            # A separate full date restricts the same event. Keep the remaining
            # phrase intact, including internal spaces in titles.
            date_term = re.search(r"(?<!\S)[0-9]{4}年[0-9]{2}月[0-9]{2}日(?!\S)", needle)
            if date_term and date_term.group() != needle:
                day = date_term.group()
                before = needle[:date_term.start()].rstrip()
                after = needle[date_term.end():].lstrip()
                needle = " ".join(part for part in (before, after) if part)
                events = [e for e in events if self._matches_history_day(e["at_utc"], day)]
            kana = _history_kana(needle, query=True)
            events = [
                e
                for e in events
                if needle in e["title"].lower()
                or needle in e["detail_line"].lower()
                or needle in e["source_label"].lower()
                or (kana in _history_kana(e.get("_word_reading", ""))
                    if kana else needle in e.get("_word_reading", "").lower())
                or needle in e.get("response", "").lower()
                or needle in e.get("attempt_detail", "").lower()
                or self._matches_history_day(e["at_utc"], needle)
            ]
        def instant(event):
            # Keep the original timestamp for display and preserve ties across sources.
            try:
                stamp = datetime.fromisoformat(event["at_utc"])
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                return (True, stamp.astimezone(timezone.utc))
            except (TypeError, ValueError, OverflowError):
                return (False, None)

        events.sort(key=instant, reverse=True)
        total = len(events)
        limit = HISTORY_PAGE_SIZE
        safe_offset = min(max(0, offset), max(0, ((total - 1) // limit) * limit)) if total else 0
        page = events[safe_offset : safe_offset + limit]
        for row in page:
            reading = (row.pop("_word_reading", "") or "").strip()
            if reading and reading != row["title"]:
                row["detail_line"] = f"读音：{reading} · {row['detail_line']}"
        if page and self._include_course_responses and chosen == "短答后选择":
            self._attach_reply_recall(page, now)
        return page, total, safe_offset

    def course_item_detail(
        self,
        content_id: str,
        *,
        now: datetime | None = None,
        browse_ids: Sequence[str] = (),
        status_filter: str = "",
    ) -> RecordsBrowseItemDetailModel:
        if self._learning_store is None:
            raise ValueError("Course learning store unavailable")
        now = _utc(now)
        tz = getattr(self._store, "zone", None)
        queries = self._learning_store.store.queries
        item = self._learning_store.get_item(content_id)
        if not item:
            raise KeyError(f"Unknown enrolled item {content_id!r}")
        prefs = self._learning_store.store.get_setting("learning_preferences_v1", {})
        enabled = set(learning_questions.stored_enabled_kinds(prefs))
        avail = self._learning_store.availability().state_of(content_id)
        dep = self._learning_store.prerequisite_status(content_id)
        content = queries.course_row(content_id)
        item["availability"] = avail
        item["dependency_status"] = dep
        rechecks = tuple(queries.course_reading_rechecks(content_id))
        non_typing = self._learning_store.non_typing_only()
        progress = _formal_answer_progress(
            queries.course_answer_history(content_id), self._learning_store.store.study_day, now, rechecks=rechecks,
            item=item,
        )
        for unit in item.get("units") or ():
            unit["answer_progress"] = progress.get(unit["unit_id"])
            # Compaction can preserve the scheduler count while removing old answers.
            # Withdrawn evidence and incomplete histories cannot establish a first success.
            if unit["answer_progress"] and unit["answer_progress"]["total"] != unit["review_count"]:
                unit["answer_progress"]["partial"] = True
            event = queries.latest_primary_rating(unit["unit_id"])
            unit["latest_rating"] = dict(event) if event is not None else None
            status, eff_due, due, awaiting, _ = self._course_unit_status(
                item, content, unit, enabled=enabled, availability=avail, dep_blocked=bool(dep.get("blocked")), now=now,
                non_typing=non_typing,
            )
            unit["status_text"] = status
            unit["practice_due_at_utc"] = eff_due
            unit["due"] = due
            unit["awaiting_rating"] = awaiting
        item["progress_lines"] = lesson_progress(item, rechecks, now,
                                                 study_day=self._learning_store.store.study_day)
        item["rule_review"] = _rule_review(item, now) if avail == AVAILABLE and not dep.get("blocked") else ()
        if item["rule_review"]:
            item["rule_example"] = _previous_rule_example(queries, item, now, self._learning_store.store.study_day)
        if avail == AVAILABLE and {"understanding", "listening"}.issubset(
                u["ability"] for u in item.get("units") or () if not u.get("suspended") and u.get("review_count")):
            item["progress_lines"] = (*_meaning_comparison(queries, item, now), *item["progress_lines"])
        direction, kind = WORD_CHECKS.get(status_filter, (None, None))
        if status_filter in (GRAMMAR_CHECK, FACT_CHECK) and content_id in browse_ids:
            fact = status_filter == FACT_CHECK
            for row, reason in self._grammar_checks(now, content_id=content_id, fact=fact):
                if fact:
                    suggestion = "先读问题，再从原文找依据，最后核对答案。"
                elif row["translated"]:
                    suggestion = "下次先读日文，想好这个表达的意思再看中文。"
                elif row["assisted"] or row["outcome"] == "revealed":
                    suggestion = "下次先遮住提示，试着说出这个表达的意思。"
                elif row["outcome"] == "correct":
                    suggestion = "换一句话，看看你还能不能认出同一用法。"
                else:
                    suggestion = "回想这个表达在句中的意思，再核对规则。"
                item["progress_lines"] = (reason, suggestion, *item["progress_lines"])
        if direction and content_id in browse_ids:
            for row, report in self._word_check_sources(direction, now, content_id=content_id):
                if kind and row["kind"] != kind:
                    continue
                reason = _last_word_check(row, report)
                if not reason:
                    continue
                stats = next((unit.get("answer_progress") or {} for unit in item.get("units") or ()
                              if unit["ability"] == direction), {})
                suggestion = _word_suggestion(row, report, stats, item=item)
                item["progress_lines"] = (reason, suggestion, *item["progress_lines"])
                break
        cat_item = self._bank.get_item(content_id)
        has_bank = bool(cat_item is not None and self._bank.lesson_question_count(cat_item) > 0)
        pos_line, prev_id, next_id = _position_nav(browse_ids, content_id, unit="项")
        return build_records_item_detail_model(
            item,
            tz=tz,
            has_question_bank=has_bank,
            position_line=pos_line,
            previous_content_id=prev_id,
            next_content_id=next_id,
        )

    def kana_detail(self, content_id: str, *, browse_ids: Sequence[str] = ()) -> RecordsBrowseKanaDetailModel:
        if self._store is None or self._repo is None:
            raise ValueError("Kana store unavailable")
        detail = self._card_manager_cls(self._repo, self._store).detail(content_id, include_research=True)
        if not detail:
            raise KeyError(f"Unknown kana card {content_id!r}")
        tz = getattr(self._store, "zone", None)
        titles = {value: title for title, value in PRACTICE_KINDS.items()}
        pos_line, prev_id, next_id = _position_nav(browse_ids, content_id, unit="项")
        return build_records_kana_detail_model(
            detail,
            tz=tz,
            skill_titles=titles,
            position_line=pos_line,
            previous_content_id=prev_id,
            next_content_id=next_id,
        )

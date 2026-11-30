"""Headless, strictly read-only services for question bank & learning records browsing."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

from .. import learning_content, learning_questions, question_support
from ..answer_policy import source as overlay_source
from ..answer_result_ui import answer_text
from ..card_management import CardManager
from ..content_availability import AVAILABLE, state_text
from ..domain import _utc
from ..learning_store import _latest_due
from ..practice_archive import archived_attempts
from ..practice_preferences import PRACTICE_KINDS, WORD_PRACTICE_KINDS
from ..question_presentation import question_presentation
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
    COURSE_STATUS_CHOICES,
    HISTORY_PAGE_SIZE,
    HISTORY_SOURCE_CHOICES,
    KANA_STATUS_CHOICES,
    LESSONS_PAGE_SIZE,
    QUESTIONS_PAGE_SIZE,
    RATING_LABELS,
    RECORDS_PAGE_SIZE,
    QuestionBankDetailModel,
    QuestionBankItemModel,
    QuestionBankLessonsModel,
    RecordsBrowseItemDetailModel,
    RecordsBrowseKanaDetailModel,
    RecordsBrowseModel,
)


def _kind_label(kind: str) -> str:
    return learning_questions.KIND_LABELS.get(kind, kind)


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
    item_dict = dict(item)
    templates = learning_questions.practice_templates(item_dict)
    retired = learning_questions.retired_practice_variants(item_dict, templates)
    active: list[tuple[str, int, Mapping[str, Any]]] = []
    for kind, rows in templates.items():
        if not isinstance(rows, Sequence):
            continue
        for variant, raw in enumerate(rows):
            if (kind, variant) in retired:
                continue
            if isinstance(raw, Mapping):
                active.append((str(kind), variant, raw))
    if not active:
        for kind in learning_questions.question_kinds(item_dict):
            try:
                built = learning_questions.build_learning_question(item_dict, kind, variant=0)
            except (ValueError, KeyError, TypeError):
                continue
            if isinstance(built, Mapping):
                active.append((str(kind), 0, built))
    return active


class QuestionBankService:
    """Strictly read-only browser over the installed learning question bank."""

    def __init__(self, *, items_provider: Callable[[], Sequence[Mapping[str, Any]]] | None = None):
        self._items_provider = items_provider or learning_content.learning_items

    def _all_items(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._items_provider()]

    def all_lesson_ids(self) -> tuple[str, ...]:
        return tuple(str(item["id"]) for item in self._all_items())

    def get_item(self, content_id: str) -> dict[str, Any] | None:
        found = learning_content.get_learning_item(content_id)
        if found is not None:
            return dict(found)
        for item in self._all_items():
            if item.get("id") == content_id:
                return item
        return None

    def lesson_question_count(self, item: Mapping[str, Any]) -> int:
        return len(_active_templates_for_item(item))

    def list_lessons(
        self,
        *,
        family: str = ALL_FAMILIES,
        query: str = "",
        selected_kind: str = ALL_KINDS,
        offset: int = 0,
        limit: int = LESSONS_PAGE_SIZE,
    ) -> QuestionBankLessonsModel:
        needle = (query or "").strip().lower()
        target_kind = _label_to_kind(selected_kind)
        filtered = [
            item
            for item in self._all_items()
            if _matches_lesson_family(item, family) and _matches_lesson_query(item, needle)
        ]
        if target_kind is not None:
            matched: list[dict[str, Any]] = []
            for item in filtered:
                templates = learning_questions.practice_templates(item)
                if templates:
                    if not templates.get(target_kind):
                        continue
                    retired = learning_questions.retired_practice_variants(item, templates)
                    if any((target_kind, i) not in retired for i in range(len(templates[target_kind]))):
                        matched.append(item)
                elif target_kind in learning_questions.question_kinds(item):
                    matched.append(item)
            filtered = matched

        total = len(filtered)
        safe_offset = min(max(0, offset), max(0, ((total - 1) // limit) * limit)) if total else 0
        page_items = filtered[safe_offset : safe_offset + limit]

        entries: list[dict[str, Any]] = []
        for item in page_items:
            active = _active_templates_for_item(item)
            counts: dict[str, int] = {}
            for kind, _, _ in active:
                if target_kind is not None and kind != target_kind:
                    continue
                counts[kind] = counts.get(kind, 0) + 1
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
    ) -> tuple[QuestionBankItemModel, tuple[dict[str, Any], ...]]:
        item = self.get_item(content_id)
        if item is None:
            raise KeyError(f"Unknown lesson {content_id!r}")
        active = _active_templates_for_item(item)
        present_kinds = list(dict.fromkeys(_kind_label(k) for k, _, _ in active))
        kind_choices = [ALL_KINDS, *present_kinds]
        chosen_kind = selected_kind if selected_kind in kind_choices else ALL_KINDS
        target_kind = _label_to_kind(chosen_kind)
        needle = (query or "").strip().lower()

        filtered: list[dict[str, Any]] = []
        for kind, variant, raw in active:
            if target_kind is not None and kind != target_kind:
                continue
            prompt_text = str(raw.get("prompt") or "")
            task_text = str(raw.get("task") or "")
            hint_text = str(raw.get("hint") or "")
            ans_text = str(raw.get("answer") or "")
            fb_text = str(raw.get("feedback") or "")
            audio_text = str(raw.get("audio_text") or "")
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
    ) -> QuestionBankDetailModel:
        item = self.get_item(content_id)
        if item is None:
            raise KeyError(f"Unknown lesson {content_id!r}")
        if not entries:
            raise ValueError("Empty question list")
        clamped = max(0, min(index, len(entries) - 1))
        entry = entries[clamped]
        kind = str(entry["kind"])
        variant = int(entry["variant"])
        question = learning_questions.build_learning_question(item, kind, variant=variant)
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
        templates = learning_questions.practice_templates(item).get(kind) or []
        sha = (
            learning_questions.template_fingerprint(templates[variant])
            if 0 <= variant < len(templates) and isinstance(templates[variant], Mapping)
            else ""
        )
        detail = {
            "kind": kind,
            "kind_label": _kind_label(kind),
            "input_mode": question.get("input_mode", "choice"),
            "ability": question.get("ability", ""),
            "strict": bool(question.get("strict")),
            "sha": sha,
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
    ):
        self._store = store
        self._learning_store = learning_store
        self._repo = repo
        self._card_manager_cls = card_manager_cls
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
    ) -> tuple[str, str | None, bool, bool]:
        queries = self._learning_store.store.queries
        pending_id = queries.first_pending_question_id(unit["unit_id"])
        question = self._learning_store.get_question(pending_id) if pending_id else None
        q_enabled = bool(question and question["kind"] in enabled)
        awaiting = bool(question and question["result"] is not None)
        eff_due = (
            _latest_due(self._learning_store.serviceable_ability_due(unit, question, now), question["not_before_utc"])
            if question
            else None
        )
        if content["stage"] == "bridge" and not self._learning_store.retrieval_ready(content, now):
            eff_due = _latest_due(eff_due, content["retrieval_at_utc"])
        due = bool(
            question
            and q_enabled
            and not unit["suspended"]
            and availability == AVAILABLE
            and not dep_blocked
            and content["stage"] not in {"intro", "guide"}
            and (awaiting or not eff_due or datetime.fromisoformat(eff_due) <= now)
        )
        if availability != AVAILABLE:
            status = state_text(availability)
        elif unit["suspended"]:
            status = "已暂停"
        elif question is not None and not q_enabled:
            status = "题型未启用"
        elif dep_blocked:
            status = "待前置"
        elif awaiting:
            status = "待评分"
        elif due:
            status = "现在可练"
        elif question is not None and item["stage"] == "intro":
            status = "待介绍"
        elif question is not None and item["stage"] == "guide":
            status = "引导中"
        elif question is not None:
            status = "待练"
        elif unit["review_count"]:
            status = "暂未安排"
        else:
            status = "未练"
        return status, eff_due, due, awaiting

    def _summary_lines(self) -> tuple[str, str]:
        kana_stats = self._store.stats() if self._store is not None else {}
        kana_line = (
            f"假名：已练 {int(kana_stats.get('learned_kana', 0))} 项 · "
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
            rows, total, safe_offset, matched_ids = self._load_kana_rows(query, chosen, offset)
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
        rows, total, safe_offset = self._load_history_rows(needle, chosen, offset)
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

    def _load_course_rows(
        self, needle: str, chosen: str, offset: int, now: datetime
    ) -> tuple[list[dict[str, Any]], int, int, tuple[str, ...]]:
        if self._learning_store is None:
            return [], 0, 0, ()
        queries = self._learning_store.store.queries
        prefs = self._learning_store.store.get_setting("learning_preferences_v1", {})
        enabled = set(learning_questions.stored_enabled_kinds(prefs))
        availability = self._learning_store.availability()

        all_rows: list[dict[str, Any]] = []
        for cid in queries.course_ids():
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
            ab_parts: list[str] = []
            for unit in item.get("units") or ():
                status, _, due, _ = self._course_unit_status(
                    item, content, unit, enabled=enabled, availability=avail, dep_blocked=dep_blocked, now=now
                )
                has_suspended = has_suspended or bool(unit.get("suspended"))
                has_due = has_due or due
                ab_label = ABILITY_LABELS.get(str(unit["ability"]), str(unit["ability"]))
                ab_parts.append(f"{ab_label}:{status}({int(unit.get('review_count', 0))}次)")

            if chosen == "学习中" and item.get("stage") == "done":
                continue
            if chosen == "已加入复习" and item.get("stage") != "done":
                continue
            if chosen == "有暂停" and not has_suspended:
                continue
            if chosen == "有待练" and not has_due:
                continue

            all_rows.append(
                {
                    "id": cid,
                    "title": title,
                    "family": item.get("family"),
                    "domain": item.get("domain"),
                    "stage": item.get("stage"),
                    "availability": avail,
                    "ability_summary": " · ".join(ab_parts),
                }
            )

        total = len(all_rows)
        limit = RECORDS_PAGE_SIZE
        safe_offset = min(max(0, offset), max(0, ((total - 1) // limit) * limit)) if total else 0
        matched_ids = tuple(str(row["id"]) for row in all_rows)
        return all_rows[safe_offset : safe_offset + limit], total, safe_offset, matched_ids

    def _load_kana_rows(
        self, query: str, chosen: str, offset: int
    ) -> tuple[list[dict[str, Any]], int, int, tuple[str, ...]]:
        if self._store is None or self._repo is None:
            return [], 0, 0, ()
        status_map = {
            "全部状态": "all",
            "已到期": "due",
            "学习中": "learning",
            "复习中": "review",
            "已暂停": "suspended",
            "今日暂缓": "buried",
        }
        limit = RECORDS_PAGE_SIZE
        status_code = status_map.get(chosen, "all")
        mgr = self._card_manager_cls(self._repo, self._store)
        page = mgr.list_items(
            query=query or "",
            status=status_code,
            kind="kana",
            offset=max(0, offset),
            limit=limit,
        )
        total = int(page.get("total", 0))
        safe_offset = min(max(0, offset), max(0, ((total - 1) // limit) * limit)) if total else 0
        if safe_offset != max(0, offset) and total > 0:
            page = mgr.list_items(
                query=query or "",
                status=status_code,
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
                status=status_code,
                kind="kana",
                offset=0,
                limit=total,
            )
            matched_ids = tuple(str(item["content_id"]) for item in full.get("items") or ())
        return rows, total, safe_offset, matched_ids

    def _load_history_rows(self, needle: str, chosen: str, offset: int) -> tuple[list[dict[str, Any]], int, int]:
        events: list[dict[str, Any]] = []
        skill_titles = {value: title for title, value in PRACTICE_KINDS.items()}

        if chosen in {"全部来源", "课程评分"} and self._learning_store is not None:
            queries = self._learning_store.store.queries
            for row in queries.recent_course_events(limit=80):
                cid = str(row["content_id"])
                item = learning_content.get_learning_item(cid)
                title = str(item.get("title") if item else cid)
                ab = ABILITY_LABELS.get(str(row["ability"]), str(row["ability"]))
                kind_name = _kind_label(str(row["kind"] or "")) if row["kind"] else ""
                rating = (
                    RATING_LABELS.get(int(row["rating"]), str(row["rating"]))
                    if row["rating"] is not None
                    else str(row["outcome"] or "未评分")
                )
                suffix = " · 用提示" if row["assisted"] else ""
                detail = " · ".join(p for p in (ab, kind_name, rating) if p) + suffix
                events.append(
                    {
                        "source_label": "课程评分",
                        "title": title,
                        "detail_line": detail,
                        "at_utc": str(row["occurred_at_utc"] or ""),
                    }
                )

        if chosen in {"全部来源", "假名评分"} and self._store is not None:
            for ev in self._store.review_history(limit=80, newest_first=True, include_states=False):
                cid = str(ev["content_id"])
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
                        "source_label": "假名评分",
                        "title": title,
                        "detail_line": f"{skill} · {rating}",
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
                        "detail_line": f"已保存作答：{obs.get('answered_text', '')}",
                        "at_utc": str(obs.get("at") or ""),
                    }
                )

        if needle:
            events = [
                e
                for e in events
                if needle in e["title"].lower()
                or needle in e["detail_line"].lower()
                or needle in e["source_label"].lower()
            ]
        events.sort(key=lambda e: e["at_utc"], reverse=True)
        total = len(events)
        limit = HISTORY_PAGE_SIZE
        safe_offset = min(max(0, offset), max(0, ((total - 1) // limit) * limit)) if total else 0
        return events[safe_offset : safe_offset + limit], total, safe_offset

    def course_item_detail(
        self,
        content_id: str,
        *,
        now: datetime | None = None,
        browse_ids: Sequence[str] = (),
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
        for unit in item.get("units") or ():
            event = queries.latest_primary_rating(unit["unit_id"])
            unit["latest_rating"] = dict(event) if event is not None else None
            status, eff_due, due, awaiting = self._course_unit_status(
                item, content, unit, enabled=enabled, availability=avail, dep_blocked=bool(dep.get("blocked")), now=now
            )
            unit["status_text"] = status
            unit["practice_due_at_utc"] = eff_due
            unit["due"] = due
            unit["awaiting_rating"] = awaiting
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

"""Headless application service for AI tutoring (design 13, S7.4).

Imports neither Toga nor ui_components nor app. All store/learning_store
accesses formerly inside ``tutor_ui.py`` live here.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any

from .. import (
    ai_practice_store,
    answer_input,
    course_planning,
    learning_dependencies,
    learning_evidence,
    semantic_errors,
    tutor_context,
    tutor_engine,
    tutor_memory,
    tutor_native_routes,
    tutor_service,
)
from ..diagnostic_events import record_error
from ..draft_debounce import persist_with_lock_notice
from ..question_support import clean_prompt_preferences
from . import display
from .model import (
    TutorProfileEventModel,
    TutorProfileModel,
    TutorProfileNoteModel,
    TutorProfilePatternModel,
    TutorProfileTargetModel,
)


def _profile_error_text(evidence, target_id, event):
    """Keep encoded editor payloads off the profile even when an older example lacks its question."""
    from .. import multi_cloze, pitch_alignment, pitch_practice, pitch_sequence
    prompt, entered, reference = event.get("prompt", ""), event["answered_text"], event["answer"]
    prefixes = (multi_cloze.PREFIX, pitch_practice.PREFIX, pitch_sequence.PREFIX, pitch_alignment.PREFIX)
    if not reference.startswith(prefixes) and not entered.startswith(prefixes):
        return f"{prompt}\n{entered} → {reference}"
    question = evidence.frozen_error_question(target_id, event)
    if question:
        try:
            if multi_cloze.is_cloze_question(question):
                attempted, sample = multi_cloze.comparison_labels(question, entered)
                return f"我的回答　{attempted}\n参考　{sample}"
            if pitch_practice.is_pitch_question(question):
                pitch_practice.validate_snapshot(question)
                attempted = pitch_practice.answer_label(question, entered)
                sample = pitch_practice.answer_label(question)
                return f"{prompt}\n我的回答　{attempted}\n参考　{sample}"
        except (ValueError, TypeError, KeyError):
            # An unavailable historical pitch registry cannot be reconstructed from the current lesson.
            pass
    return f"{prompt}\n已记录错答，原题信息不足，无法显示对照。"


def presented_attempt(source: str, row: dict, current_ids: dict) -> bool:
    """A real active attempt, as opposed to an unseen scheduled snapshot."""
    draft = row.get("draft", {})
    parts = draft.get("parts")
    started = learning_dependencies.has_started_answer(draft) or (
        isinstance(parts, list) and any(type(part) is int and part >= 0 for part in parts)
    )
    return (
        draft.get("presented") is True
        or started
        or row["id"] == current_ids[source]
        or source == "tutor"
        and "presented" not in draft
    )


def profile_target_ids(store, context: dict, state: dict) -> list[str]:
    """Show actual recent work before filling with practice-scope suggestions.

    The bounded raw tail avoids replaying years of history. Only independent,
    unretracted records from that tail can add evidence targets. This is a
    display choice and never changes error weights or review scheduling.
    """
    targets: list[str] = []

    def add(value):
        if isinstance(value, str) and value and value not in targets and len(targets) < 6:
            targets.append(value)

    add((context.get("question") or {}).get("target_id"))
    add((context.get("target") or {}).get("id"))
    for row in reversed(state.get("entries", [])[-12:]):
        if len(targets) >= 3:
            break
        if row.get("result") is not None:
            add(row["question"]["target_id"])
    for row in store.queries.recent_evidence_rows():
        if row["eligible"] and not row["retracted"]:
            add(row["target_id"])
        if len(targets) >= 6:
            break
    for row in context.get("scope", {}).get("targets", []):
        add(row["id"])
    return targets


class TutorAppService:
    """Coordinates store operations for tutor sessions, chat and learner profile."""

    def __init__(self, store, learning_store=None, *, tutor_store_getter=None, ai_practice_store_getter=None):
        self.store = store
        self.learning_store = learning_store
        self._tutor_store_getter = tutor_store_getter
        self._ai_practice_store_getter = ai_practice_store_getter

    def _tutor_store(self):
        return self._tutor_store_getter() if callable(self._tutor_store_getter) else self._tutor_store_getter

    def _ai_practice_store(self):
        return (
            self._ai_practice_store_getter()
            if callable(self._ai_practice_store_getter)
            else self._ai_practice_store_getter
        )

    # --- Context & question preparation ------------------------------------------------------------------

    def prepare_context(
        self,
        enabled_kinds,
        *,
        queue_kinds=None,
        audio_ready: bool = False,
        handwriting_ready: bool = False,
    ) -> dict[str, Any]:
        state = self._tutor_store().snapshot()
        context = tutor_engine.prepare_tutor_context(self.learning_store, enabled_kinds, state)
        if context.get("target"):
            context["target"] = self.learning_store.get_item(context["target"]["id"]) or context["target"]
        completed = [row for row in state["entries"] if row["status"] == "completed"]
        latest = completed[-1] if completed else None
        # Cooling down prevents another test, not a useful explanation of the
        # error. Keep that question's full frozen context separate from the
        # legal new-question scope, and coach a given attempt only once.
        if (
            not any(row["status"] == "pending" for row in state["entries"])
            and latest
            and not latest.get("coached")
            and latest["question"]["kind"] in enabled_kinds
            and latest.get("source") == "local"
            and latest["result"].get("outcome") in {"incorrect", "revealed"}
        ):
            context["question"] = deepcopy(latest["question"])
            context["result"] = deepcopy(latest["result"])
            context["target"] = self.learning_store.get_item(latest["question"]["target_id"])
            context["correction_row_id"] = latest["id"]
        if queue_kinds is not None:
            routes, enabled = tutor_native_routes.native_route_candidates(
                self.store,
                queue_kinds,
                audio_ready=bool(audio_ready),
                handwriting_ready=bool(handwriting_ready),
            )
            tutor_native_routes.attach_native_routes(context, routes, enabled)
        return context

    def local_next_question(self, context: dict):
        return tutor_engine.local_next(context)

    def known_word_ids(self):
        return course_planning.known_ids(self.store.queries)

    def prompt_preferences(self) -> dict[str, Any]:
        return clean_prompt_preferences(self.store.get_setting("prompt_display_v1", {}))

    def independent_ready_ids(self):
        return learning_dependencies.independent_ready_ids(self.learning_store)

    def system_japanese_enabled(self) -> bool:
        return answer_input.system_japanese_enabled(self.store)

    def input_available(self, question: dict, *, system_japanese: bool | None = None) -> bool:
        enabled = self.system_japanese_enabled() if system_japanese is None else system_japanese
        return answer_input.available(question, system_japanese=enabled)

    def get_learning_item(self, target_id: str):
        return self.learning_store.get_item(target_id)

    # --- Draft persistence with lock notice --------------------------------------------------------------

    @staticmethod
    def valid_answer_text(value: str) -> bool:
        from ..tutor_store import valid_answer_text
        return valid_answer_text(value)

    def persist_answer_draft(self, row_id: str, state: dict, *, debouncer=None, on_busy=None):
        return persist_with_lock_notice(
            lambda: self._tutor_store().save_draft(row_id, state),
            record=lambda exc: record_error("tutor_draft", "save", exc),
            debouncer=debouncer,
            key=row_id,
            value=deepcopy(state),
            notice=on_busy,
        )

    def persist_chat_draft(self, text: str, origin: dict, *, debouncer=None, on_busy=None):
        return persist_with_lock_notice(
            lambda: self._tutor_store().save_chat_draft(text, origin),
            record=lambda exc: record_error("tutor_draft", "save", exc),
            debouncer=debouncer,
            key=deepcopy(origin),
            value=text,
            notice=on_busy,
        )

    # --- Origin rows, unanswered rows & assistance bookkeeping -------------------------------------------

    def resume_course_origin(self, origin, enabled):
        """Restore only the same eligible question or unrated result, never a stale snapshot."""
        target = origin.get("target_id")
        if not target:
            return None
        current = self.learning_store.current(enabled, only_contents=frozenset({target}))
        question = (current or {}).get("question") or {}
        if (question.get("id") == origin.get("question_id") and question.get("target_id") == target
                and (question.get("kind") in enabled or current.get("result"))):
            return current
        return None

    def origin_row(self, origin: dict, *, tutor_row_lookup, enabled_kinds_getter=None, ai_scope_getter=None):
        source, question_id = origin.get("source"), origin.get("question_id")
        if source == "learning":
            question = self.learning_store.get_question(question_id)
            if question is None:
                return None
            return {
                "id": question["id"],
                "question": question,
                "draft": question.get("draft") or {},
                "result": question.get("result"),
                "status": question.get("status"),
            }
        if source == "tutor":
            return tutor_row_lookup(question_id)
        if source == "ai":
            # AIPracticeStore's private loader is avoided: the visible current
            # record remains selected until the user explicitly advances it.
            row = self._ai_practice_store().current(enabled_kinds_getter(), ai_scope_getter())
            return row if row and row["id"] == question_id else None
        return None

    def unanswered_rows(self) -> list[tuple[str, dict[str, Any]]]:
        """Read pending destinations without advancing any practice lane."""
        rows = [
            ("tutor", row)
            for row in self._tutor_store().snapshot()["entries"]
            if row["status"] == "pending" and not row.get("result")
        ]
        value = self.store.get_setting(ai_practice_store.SETTING, {})
        rows.extend(
            ("ai", row)
            for row in value.get("entries", [])
            if row["status"] == "pending" and not row.get("result")
        )
        for record in self.store.queries.unanswered_course_rows():
            rows.append(
                (
                    "learning",
                    {
                        "id": record[0],
                        "question": {"target_id": record[1], "ability": record[3]},
                        "draft": json.loads(record[2]) or {},
                    },
                )
            )
        return rows

    def mark_visible_help(
        self,
        unanswered: list[tuple[str, dict[str, Any]]],
        current_ids: dict,
        target_ids: set[str],
        *,
        abilities_by_target=None,
        sources=None,
        on_learning_draft=None,
    ) -> None:
        for source, row in unanswered:
            if sources is not None and source not in sources:
                continue
            if row["question"]["target_id"] not in target_ids:
                continue
            if abilities_by_target is not None and row["question"].get("ability") not in abilities_by_target.get(
                row["question"]["target_id"], ()
            ):
                continue
            old = row.get("draft", {})
            if not presented_attempt(source, row, current_ids):
                # Unseen future reviews must still allow independent recall
                # after today's answer-exposure cooldown has elapsed.
                continue
            draft = {**old, "assisted": True, "hint_used": True}
            if source == "learning":
                self.learning_store.save_draft(row["id"], draft)
                if row["id"] == current_ids[source] and callable(on_learning_draft):
                    on_learning_draft(row["id"], draft)
            elif source == "ai":
                self._ai_practice_store().save_draft(row["id"], draft)
            else:
                self._tutor_store().save_draft(row["id"], draft)

    def mark_origin_assisted(self, origin: dict, row: dict | None, *, on_learning_draft=None) -> None:
        if origin.get("source") == "general":
            return
        if (not row or row.get("id") != origin["question_id"]
                or row["question"].get("target_id") != origin["target_id"]
                or bool(row.get("result")) != bool(origin.get("after_answer"))):
            raise ValueError("提问对应的题目已变化。")
        if row.get("result"):
            return
        if row.get("status", "pending") != "pending":
            raise ValueError("这道题已不在待答队列。")
        draft = deepcopy(row.get("draft") or {})
        draft.update(assisted=True, hint_used=True)
        if origin["source"] == "learning":
            receipt = self.learning_store.save_draft(origin["question_id"], draft)
            if (not receipt or receipt.get("id") != origin["question_id"]
                    or receipt.get("status") != "pending" or receipt.get("result") is not None):
                raise ValueError("提问对应的练习已结束。")
            saved = receipt.get("draft")
        elif origin["source"] == "ai":
            saved = self._ai_practice_store().save_draft(origin["question_id"], draft)
        else:
            saved = self._tutor_store().save_draft(origin["question_id"], draft)
        if not saved or saved.get("assisted") is not True or saved.get("hint_used") is not True:
            raise ValueError("提示状态尚未保存。")
        if origin["source"] == "learning" and callable(on_learning_draft):
            on_learning_draft(origin["question_id"], saved)
        self._tutor_store().mark_exposed(origin["target_id"])

    def build_chat_context(self, context: dict, origin: dict, row: dict | None) -> dict[str, Any]:
        result = deepcopy(context)
        if row:
            result["question"] = deepcopy(row["question"])
            result["target"] = self.learning_store.get_item(row["question"]["target_id"])
            result["result"] = deepcopy(row.get("result"))
            result["after_answer"] = bool(row.get("result"))
        elif origin.get("source") == "general":
            result["question"], result["target"], result["result"] = None, None, None
        return result

    # --- Request preparation & memory updates ------------------------------------------------------------

    def current_review_focus(self):
        from .. import app_clock, tutor_review
        key = tutor_review.active_focus(self.store, app_clock.utc_now())
        if not key:
            return None
        item = self.learning_store.get_item(key[0])
        if not item:
            return None
        review = tutor_review.current_review(self.store, dict(target_id=key[0], ability=key[1], revision=key[2]))
        title = item.get("title") or item.get("instruction", {}).get("title") or "已选项目"
        return review, title

    def generation_availability(self, review, enabled):
        from ..ai_questions import AI_CHOICE_KINDS, KIND_ABILITIES, build_learning_scope, focused_scope
        kinds = [k for k in AI_CHOICE_KINDS if KIND_ABILITIES[k] == review.ability]
        if not kinds or not review.revision:
            return False, ""
        if not set(kinds).intersection(enabled):
            return False, "本项的选择题已停用，仍可做原题自测。"
        item = self.learning_store.get_item(review.target)
        if not item or review.target in self.learning_store.availability().unavailable_ids:
            return False, ""
        scope = build_learning_scope(self.learning_store, enabled, _items=[item])
        try:
            focused_scope(scope, review.target, review.ability, review.revision)
        except ValueError:
            if not review.history.observations:
                return False, "先返回结果，保存一次独立作答，再来换个语境练习。"
            return False, "暂时不能为这项生成新题，可以先做原题自测。"
        if self.learning_store.prerequisite_status(review.target)["blocked"]:
            return False, "完成前置课程后可换个语境练习。"
        return True, ""

    def review_summary(self, question):
        from .. import app_clock, tutor_review
        now = app_clock.utc_now()
        return (tutor_review.current_review(self.store, question, now=now),
                tutor_review.active_focus(self.store, now))

    def change_review_focus(self, review, *, cancel=False):
        from ..tutor_review import change_focus
        return change_focus(self.store, review, cancel=cancel)

    def prepare_request(
        self,
        *,
        intent: str,
        context: dict,
        base_fingerprint: str,
        origin: dict,
        state: dict,
        message: str,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        from .. import tutor_review
        messages = state.get("messages", [])
        if (intent == "ask" and message.startswith(tutor_review.ASK) and context.get("result")
                and origin.get("target_id") and (context.get("question") or {}).get("target_id") == origin["target_id"]):
            tutor_review.restrict_context(context, origin["target_id"])
            messages = [m for m in messages if m.get("target_id") == origin["target_id"]]
        if intent == "ask" and origin.get("target_id"):
            messages = [row for row in messages if origin["target_id"] in display.tutor_message_targets(row)]
        wire_messages = [{"role": row["role"], "text": row["text"]} for row in messages[-6:]]
        request_fingerprint = sha256(
            json.dumps([base_fingerprint, intent, message, origin, wire_messages], sort_keys=True, ensure_ascii=False).encode(
                "utf-8"
            )
        ).hexdigest()
        saved = self._tutor_store().begin_request(intent, request_fingerprint)
        try:
            evidence_id = ""
            if intent == "ask" and message:
                evidence_id = tutor_memory.TutorMemoryStore(self.store).record_message(
                    saved["request_id"],
                    message,
                    (context.get("target") or {}).get("id", ""),
                )
            context["learner_context"] = tutor_context.build_learner_context(
                self.store,
                context,
                message_evidence=evidence_id,
                message=message if intent == "ask" else "",
            )
            request = tutor_service.make_tutor_request(
                context,
                intent,
                saved["request_id"],
                message=message,
                messages=wire_messages,
            )
        except Exception:
            self._tutor_store().cancel_request(saved["request_id"])
            raise
        return saved, request, request_fingerprint

    def apply_memory_updates(self, request_id: str, response: dict, context: dict) -> str:
        if not (response.get("memory_updates") and context.get("learner_context")):
            return ""
        memory = tutor_memory.TutorMemoryStore(self.store)
        try:
            applied = memory.apply(
                request_id,
                response["memory_updates"],
                **tutor_context.reference_sets(context["learner_context"]),
            )
            skipped = memory.last_skipped
        except (ValueError, KeyError):
            applied = False
            skipped = True
        if skipped:
            return "本次画像提议未全部应用；保留你较新的纠正和学习记录。"
        if applied:
            return "已保存这次画像更新。"
        return ""

    # --- Learner profile ---------------------------------------------------------------------------------

    def load_profile(
        self,
        context: dict,
        state: dict,
        *,
        target_ids_fn=None,
    ) -> tuple[TutorProfileModel, dict[str, set[str]]]:
        notes = tutor_memory.TutorMemoryStore(self.store).current(limit=20)
        targets = (target_ids_fn or profile_target_ids)(self.store, context, state)
        ledger = learning_evidence.LearningEvidenceStore(self.store)
        evidence = ledger.context(targets, limit=6)

        note_models = tuple(
            TutorProfileNoteModel(
                claim_id=note["claim_id"],
                source_label="你的说明" if note["source"] == "user" else "待确认的观察",
                text=note["text"],
                feedback_fragment={"kind": "tutor_profile_note", "note": deepcopy(note)},
            )
            for note in notes
        )

        exposed: dict[str, set[str]] = {}
        target_models: list[TutorProfileTargetModel] = []
        status_map = {"recurring": "多次出现", "tentative": "近期观察", "stale": "较早记录"}

        for target in evidence["targets"]:
            item = self.learning_store.get_item(target["target_id"])
            title = item.get("title", target["target_id"]) if item else target["target_id"]
            header = f"{title} · 答对 {target['successes']}/{target['opportunities']} 次"
            seen_events: set[str] = set()
            pattern_models: list[TutorProfilePatternModel] = []
            event_models: list[TutorProfileEventModel] = []

            if item:
                from ..records.model import ABILITY_LABELS
                from ..tutor_review import current_review
                for ability in item.get("abilities", []):
                    review = current_review(self.store, dict(target_id=target["target_id"], ability=ability,
                                                              revision=item.get("revision")))
                    if review and review.history.delayed:
                        pattern_models.append(TutorProfilePatternModel(
                            title=ABILITY_LABELS.get(ability, "复习") + " · 间隔复测",
                            subtitle=display.recall_description(review.history),
                            feedback_fragment={"kind": "recall_history", "target_id": target["target_id"],
                                               "ability": ability, "summary": review.history.summary()}))

            for pattern in [*target.get("semantic_patterns", []), *target["patterns"][:2]]:
                label = semantic_errors.pattern_label(target["target_id"], pattern) if pattern.get("semantic") else None
                if label and pattern.get("errors", 0) > 0:
                    exposed.setdefault(target["target_id"], set()).add(pattern["ability"])
                    status = status_map.get(pattern.get("status"), "近期观察")
                    pattern_models.append(
                        TutorProfilePatternModel(
                            title=label["title"],
                            subtitle=label["context"] + " · " + status,
                            feedback_fragment={
                                "kind": "semantic_error_pattern",
                                "target_id": target["target_id"],
                                "pattern": deepcopy(pattern),
                                "label": label,
                            },
                        )
                    )
                for event in pattern["examples"][:2]:
                    if event["outcome"] == "incorrect" and event["event_id"] not in seen_events:
                        exposed.setdefault(target["target_id"], set()).add(pattern["ability"])
                        seen_events.add(event["event_id"])
                        event_models.append(
                            TutorProfileEventModel(
                                event_id=event["event_id"],
                                text=_profile_error_text(ledger, target["target_id"], event),
                                feedback_fragment={
                                    "kind": "error_evidence",
                                    "target_id": target["target_id"],
                                    "event": deepcopy(event),
                                },
                            )
                        )
            target_models.append(
                TutorProfileTargetModel(
                    header=header,
                    patterns=tuple(pattern_models),
                    events=tuple(event_models),
                )
            )
        return TutorProfileModel(notes=note_models, targets=tuple(target_models)), exposed

    def correct_note(self, claim_id: str, text) -> None:
        tutor_memory.TutorMemoryStore(self.store).correct(claim_id, str(text or "")[:240])

    def retract_evidence(self, event_id: str) -> None:
        learning_evidence.LearningEvidenceStore(self.store).retract(event_id, "用户报告该归因不适用")

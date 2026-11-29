"""Kana grading, word-spelling analysis, feedback assembly and 16-arg rating commits (design 13, S6.3).

Imports neither Toga nor ui_components nor app.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from unicodedata import normalize

from ..answer_speech import clean_utterance
from ..domain import (
    StudyStore,
    check_answer as answer_matches,
    isolated_kana_question,
    word_kana_answer,
)
from ..draft_debounce import is_database_locked
from ..kana_audio import kana_audio_plan
from ..kana_orthography import allowed_word_spellings
from ..practice_kind_policy import set_queue_kind_policy
from ..practice_preferences import (
    ALL_MIXED_KINDS,
    PRACTICE_SCOPES,
    WORD_PRACTICE_KINDS,
    clean_preferences,
    enabled_preference_kinds,
)
from ..word_romaji_answer import analyze_word_romaji
from ..word_romaji_units import analyze_romaji_parts, compose_romaji_parts
from ..word_spelling import analyze_spelling
from ..word_spelling_practice import build_spelling_corrections
from .display import (
    FEEDBACK_TITLE_KANA,
    FEEDBACK_TITLE_WORD,
    FeedbackAction,
    KanaFeedbackModel,
)
from .evidence import AttemptFacts
from .model import KanaSession

JAPANESE_ANSWER_KINDS = frozenset({"romaji_kana", "romaji_kana_full", "romaji_handwriting", "kana_handwriting"})


@dataclass(frozen=True)
class GradeRefused:
    """Answer could not be graded (audio not heard or blank unrevealed submission)."""

    message: str


@dataclass(frozen=True)
class Graded:
    """Answer graded, timing frozen, feedback display model assembled."""

    model: KanaFeedbackModel
    practice_effect: Any = None


@dataclass(frozen=True)
class RateRefused:
    """Rating refused before committing (e.g. assisted item requires rating 1 or unscheduled)."""

    message: str


@dataclass(frozen=True)
class RateBusy:
    """SQLite lock timeout while committing a rating or practice-only step."""

    message: str


@dataclass(frozen=True)
class RateError:
    """Unexpected storage failure while committing a rating or practice-only step."""

    message: str


@dataclass(frozen=True)
class Rated:
    """Formal review committed to StudyStore and session position advanced."""

    result: dict


@dataclass(frozen=True)
class PractisedOn:
    """Practice-only reinforce-batch step committed and session position advanced."""


class KanaAnswering:
    """Headless grading, feedback-model and 16-arg record_review service for kana practice."""

    def __init__(self, store, repo, *, record_error=None):
        self.store = store
        self.repo = repo
        self._record_error = record_error

    def record_error(self, area: str, action: str, exc: Exception) -> None:
        if self._record_error is not None:
            self._record_error(area, action, exc)
            return
        from ..diagnostic_events import record_error
        record_error(area, action, exc)

    @staticmethod
    def word_romaji_submission(session: KanaSession, answer: str) -> dict:
        parts = list(session.word_romaji_parts)
        if (
            session.question is None
            or session.question.kind != "word_romaji"
            or session.evidence.answer_revealed
            or not session.word_romaji_unit_mode
            or answer != compose_romaji_parts(session.word_romaji_plan, parts)
        ):
            return {}
        return {"word_romaji_parts": parts, "word_romaji_plan": session.word_romaji_plan}

    def word_spelling_plan(
        self,
        session: KanaSession,
        answer: str,
        *,
        preferences: dict,
        handwriting_available: bool,
        audio_available: bool,
    ) -> tuple[list, dict, list]:
        question = session.question
        rows = self.repo.kana_list()
        rows = rows if isinstance(rows, list) else []
        revealed = session.evidence.answer_revealed
        unit_submission = self.word_romaji_submission(session, answer)
        if unit_submission:
            analysis = analyze_romaji_parts(
                question.metadata["kana_answer"],
                unit_submission["word_romaji_parts"],
                question.script,
                rows,
                unit_submission["word_romaji_plan"],
                assisted=revealed,
            )
        elif question.kind == "word_romaji":
            analysis = analyze_word_romaji(
                question.metadata["kana_answer"],
                answer,
                question.script,
                rows,
                assisted=revealed,
            )
        else:
            analysis = analyze_spelling(
                question.answer,
                answer,
                question.script,
                rows,
                assisted=revealed,
                accepted_answers=allowed_word_spellings(
                    question.answer,
                    metadata=question.metadata,
                    accepted_answers=question.accepted_answers,
                ),
            )
        if not revealed and answer_matches(question, answer, **unit_submission) and not analysis["correct"]:
            analysis = {
                **analysis,
                "correct": True,
                "units": [],
                "errors": [],
                "evidence_limited": True,
                "accepted_alternative": True,
            }
        if question.kind in WORD_PRACTICE_KINDS and session.word_used_conversion:
            analysis.update(
                used_conversion=True,
                input_method="romaji_conversion_v1",
                evidence_limited=True,
                units=[],
            )
            return rows, analysis, []
        if question.metadata.get("word_romaji_drill"):
            return rows, analysis, []
        regular = list(enabled_preference_kinds(preferences))
        policy = self.store.get_setting("practice_queue_kinds", {})
        kinds = regular
        if (
            isinstance(policy, dict)
            and policy.get("session_id") == session.session_id
            and policy.get("regular_kinds") == regular
            and isinstance(policy.get("kinds"), list)
            and all(kind in ALL_MIXED_KINDS for kind in policy["kinds"])
        ):
            kinds = policy["kinds"]
        cleaned = clean_preferences(preferences)
        categories = [category for scope in cleaned["scopes"] for category in PRACTICE_SCOPES[scope]]
        corrections = (
            build_spelling_corrections(
                self.repo,
                self.store,
                question,
                analysis,
                kinds=kinds,
                question_index=session.question_index,
                pending=session.questions[session.question_index + 1:],
                handwriting_available=handwriting_available,
                audio_available=audio_available,
                kana_categories=categories or None,
            )
            if rows and categories and isinstance(self.store, StudyStore)
            else []
        )
        return rows, analysis, corrections

    def feedback_audio(self, question) -> tuple[str, str]:
        """Resolve the answer-only feedback speaker utterance and optional caption."""
        text, caption = None, ""
        if question.kind in WORD_PRACTICE_KINDS:
            text = word_kana_answer(question)
        else:
            item = self.repo.get_kana(question.content_id)
            if isinstance(item, dict):
                plan = kana_audio_plan(item)
                text = plan.text
                caption = plan.label if not plan.isolated else ""
        return clean_utterance(text or ""), caption

    def practice_only_effect(self, session: KanaSession, practice_factory):
        """Return QueuePractice effect for a reinforce-batch practice-only answer, else None."""
        from ..arrangement.rules.reinforce import credit_applies
        question = session.question
        if not credit_applies(question) or not session.session_id or not isinstance(self.store, StudyStore):
            return None
        ev = session.evidence
        practice = None
        try:
            practice = practice_factory()
            return practice.answer(
                session.session_id,
                session.question_index,
                question,
                bool(ev.answer_correct),
                datetime.fromisoformat(ev.submitted_at),
                answered_text=ev.answered_text or "",
                assisted=bool(ev.answer_revealed),
            )
        except Exception as exc:
            self.record_error("practice_rating", "read", exc)
            return practice.settled(session.session_id, session.question_index) if practice is not None else None

    def go_on_after_practice(
        self,
        session: KanaSession,
        attempts: AttemptFacts,
        *,
        existing_practice,
        utc_now_fn=None,
    ) -> tuple[KanaSession, PractisedOn | RateBusy | RateError | None]:
        """Advance past a settled practice-only answer; returns None when the answer is formal."""
        if not session.session_id or existing_practice is None:
            return session, None
        if existing_practice.settled(session.session_id, session.question_index) is None:
            return session, None
        if utc_now_fn is None:
            from ..domain import utc_now as utc_now_fn
        try:
            existing_practice.go_on(
                session.session_id,
                session.question_index,
                session.session_right,
                attempts.session_assisted(session.session_id),
                utc_now_fn(),
            )
        except Exception as exc:
            self.record_error("practice_rating", "commit", exc)
            if is_database_locked(exc):
                return session, RateBusy("数据库正忙，练习进度尚未保存。请稍后再点一次。")
            return session, RateError(f"练习进度尚未保存：{exc}")
        return replace(session, question_index=session.question_index + 1), PractisedOn()

    def grade(
        self,
        session: KanaSession,
        attempts: AttemptFacts,
        answer: str,
        *,
        preferences: dict,
        handwriting_available: bool,
        audio_available: bool,
        monotonic_fn,
        utc_now_fn=None,
        practice_factory=None,
    ) -> tuple[KanaSession, GradeRefused | Graded]:
        """Validate, grade, freeze timing and assemble the feedback display model."""
        ev = session.evidence
        if not ev.question_audio_ok:
            return session, GradeRefused("请先完整播放声音。语音失败不会计入复习。")
        key = session.attempt_key
        revealed = bool(ev.answer_revealed) or attempts.is_assisted(key)
        if revealed != ev.answer_revealed:
            ev = ev.with_revealed(revealed)
            session = replace(session, evidence=ev)
        if not answer.strip() and not revealed:
            return session, GradeRefused("请先输入答案，或选择显示答案。")

        question = session.question
        unit_submission = self.word_romaji_submission(session, answer)
        correct = answer_matches(question, answer, **unit_submission) and not revealed

        submitted_at_utc = None
        mono = None
        if not ev.submitted_at:
            if utc_now_fn is None:
                from ..domain import utc_now as utc_now_fn
            submitted_at_utc = utc_now_fn().isoformat()
            mono = monotonic_fn()
        frozen = ev.freeze_submission(
            answered_text=answer,
            correct=correct,
            revealed=revealed,
            submitted_at_utc=submitted_at_utc,
            now_monotonic=mono,
        )
        attempts.mark_answered(key, assisted=revealed)
        session = replace(session, evidence=frozen)

        correct = bool(frozen.answer_correct)
        revealed = frozen.answer_revealed
        feedback_info: dict[str, Any] = {"correct": correct, "assisted": revealed}
        word_practice = question.kind in WORD_PRACTICE_KINDS
        mismatch_note: str | None = None
        notes: list[str] = []
        analysis = None

        if word_practice:
            _, analysis, corrections = self.word_spelling_plan(
                session,
                answer,
                preferences=preferences,
                handwriting_available=handwriting_available,
                audio_available=audio_available,
            )
            feedback_info.update(
                error_category=analysis.get("error_category"),
                accepted_alternative=analysis.get("accepted_alternative", False),
            )
            if unit_submission and not correct and answer == question.answer:
                mismatches = [
                    f"第 {index + 1} 个「{unit['kana']}」应选 {unit['answer']}（你选 {part}）"
                    for index, (unit, part) in enumerate(
                        zip(session.word_romaji_plan["units"], session.word_romaji_parts)
                    )
                    if unit["answer"] != part
                ]
                mismatch_note = "请按假名对应选择片段：" + "；".join(mismatches)
            if revealed:
                notes.append("本次不计入假名掌握记录。")
            elif analysis.get("used_conversion"):
                notes.append("转换辅助 · 本题不调整假名间隔")
            elif analysis.get("evidence_limited") and not analysis.get("accepted_alternative"):
                notes.append(
                    "本次无法确定错处对应的假名，不调整相关记忆记录。"
                    if question.kind == "word_romaji"
                    else "输入过长，本次不调整单个假名的记忆记录。"
                )
            elif analysis.get("error_category") == "spelling":
                notes.append("本次仅记录写法差异，不降低读音掌握程度。")
            elif question.metadata.get("word_romaji_drill"):
                notes.append("仅按有效证据轻调相关假名的识读复习间隔。")
            elif corrections:
                from ..practice_round import active as fixed_round
                notes.append(
                    "错处会用于下一轮安排。"
                    if fixed_round(self.store)
                    else f"保存后追加 {len(corrections)} 道错处补练。"
                )
            elif not correct:
                notes.append("保存后记录错处；补练遵循当前题型和范围。")
            if analysis.get("ambiguous"):
                notes.append("对应位置有多种可能，仅记录能确定的假名表现。")
            comparison_role = "ui"
            comparison_size = None
        else:
            japanese_answer = question.kind in JAPANESE_ANSWER_KINDS
            if (
                isolated_kana_question(question)
                and correct
                and normalize("NFC", answer).strip() != normalize("NFC", question.answer).strip()
            ):
                feedback_info["accepted_homophone"] = True
            comparison_role = "study" if japanese_answer else "ui"
            comparison_size = 24

        audio_text, audio_caption = self.feedback_audio(question)
        session = replace(session, evidence=session.evidence.with_feedback_audio_text(audio_text))

        rule_ids: tuple[str, ...] = ()
        if not correct or revealed:
            from ..kana_rule_ui import contextual_rule_ids
            rules = contextual_rule_ids(question, analysis if word_practice else None)
            if not word_practice:
                from ..kana_reading_rules import dependencies_for_kana, rule_for_kana
                record = self.repo.get_kana(question.content_id)
                if isinstance(record, dict):
                    rules = tuple(dict.fromkeys((
                        *rules,
                        *dependencies_for_kana(record),
                        *((rule_for_kana(record),) if rule_for_kana(record) else ()),
                    )))
            rule_ids = tuple(rules)

        correction = bool(question.metadata.get("spelling_correction_of"))
        raw_labels: list[tuple[int | None, str]] = [(1, "再学一次")]
        if word_practice:
            raw_labels = [(None, "保存并继续")]
        elif correct and correction:
            raw_labels = [(1, "已改对，稍后再复习")]
        elif correct:
            raw_labels += [(2, "有些困难"), (3, "记住了"), (4, "很轻松")]

        practice_effect = (
            self.practice_only_effect(session, practice_factory)
            if practice_factory is not None
            else None
        )
        actions = () if practice_effect is not None else tuple(
            FeedbackAction(
                rating=rating,
                label=text,
                primary=word_practice or rating == (3 if correct else 1),
                enabled=word_practice or correct or rating == 1,
            )
            for rating, text in raw_labels
        )

        model = KanaFeedbackModel(
            title=FEEDBACK_TITLE_WORD if word_practice else FEEDBACK_TITLE_KANA,
            word_practice=word_practice,
            feedback_info=feedback_info,
            expected_answer=question.answer,
            answered_text=answer,
            correct=correct,
            assisted=revealed,
            comparison_text_role=comparison_role,
            comparison_size=comparison_size,
            audio_text=audio_text,
            audio_caption=audio_caption,
            mismatch_note=mismatch_note,
            notes=tuple(notes),
            rule_ids=rule_ids,
            actions=actions,
        )
        return session, Graded(model=model, practice_effect=practice_effect)

    def rate(
        self,
        session: KanaSession,
        attempts: AttemptFacts,
        rating: int | None,
        *,
        preferences: dict,
        handwriting_available: bool,
        audio_available: bool,
        lazy: bool,
        utc_now_fn=None,
        existing_practice=None,
    ) -> tuple[KanaSession, Rated | PractisedOn | RateRefused | RateBusy | RateError]:
        """Commit either a practice-only continuation or a formal 16-arg record_review call."""
        ev = session.evidence
        key = session.attempt_key
        revealed = bool(ev.answer_revealed) or attempts.is_assisted(key)
        if revealed != ev.answer_revealed:
            ev = ev.with_revealed(revealed)
            session = replace(session, evidence=ev)

        session, practice_outcome = self.go_on_after_practice(
            session, attempts, existing_practice=existing_practice, utc_now_fn=utc_now_fn,
        )
        if practice_outcome is not None:
            return session, practice_outcome

        question = session.question
        if question.kind in WORD_PRACTICE_KINDS:
            rating = None
        if revealed and rating != 1 and question.kind not in WORD_PRACTICE_KINDS:
            return session, RateRefused("已查看学习提示，本题只能选择再学一次。")

        try:
            extra: dict[str, Any] = {}
            from ..session_content import fingerprint
            if utc_now_fn is None:
                from ..domain import utc_now as utc_now_fn
            finalized_at = utc_now_fn()
            if question.kind in WORD_PRACTICE_KINDS:
                rows, _, corrections = self.word_spelling_plan(
                    session,
                    ev.answered_text,
                    preferences=preferences,
                    handwriting_available=handwriting_available,
                    audio_available=audio_available,
                )
                if corrections:
                    set_queue_kind_policy(
                        self.store,
                        session.session_id,
                        corrections[0].metadata["practice_config"]["kinds"],
                        preferences,
                    )
                extra = {
                    "kana_rows": rows,
                    "spelling_corrections": corrections,
                    **self.word_romaji_submission(session, ev.answered_text),
                }
            result = self.store.record_review(
                question.content_id,
                question.kind,
                question.script,
                rating,
                session_id=session.session_id,
                question_index=session.question_index,
                answered_text=ev.answered_text,
                outcome="correct" if ev.answer_correct else "incorrect",
                audio_ok=ev.question_audio_ok,
                content_version=question.metadata["content_version"],
                assisted=ev.answer_revealed,
                duration_ms=0 if ev.duration_ms is None else ev.duration_ms,
                now=(
                    finalized_at
                    if question.kind in WORD_PRACTICE_KINDS
                    else datetime.fromisoformat(ev.submitted_at)
                    if ev.submitted_at
                    else None
                ),
                finalized_at=finalized_at,
                fair_new=lazy,
                question_fingerprint=fingerprint(question),
                **extra,
            )
            if not result["scheduled"]:
                return session, RateRefused("这次作答未安排复习：" + result.get("reason", "请重试"))
        except Exception as exc:
            if is_database_locked(exc):
                self.record_error("practice_rating", "commit", exc)
                return session, RateBusy("数据库正忙，复习记录尚未保存。请稍后再点一次评级。")
            return session, RateError(f"复习记录尚未保存：{exc}")

        session_right = session.session_right + (
            1 if ev.answer_correct and not question.metadata.get("spelling_correction_of") else 0
        )
        questions = session.questions
        if (
            question.metadata.get("practice_config", {}).get("schedule_mode") == "spaced"
            or result.get("queue_extended") is True
        ):
            questions = (
                self.store.get_session_questions(session.session_id, lazy=True)
                if lazy
                else self.store.get_session_questions(session.session_id)
            )
        next_session = replace(
            session,
            session_right=session_right,
            question_index=session.question_index + 1,
            questions=questions,
        )
        return next_session, Rated(result=result)

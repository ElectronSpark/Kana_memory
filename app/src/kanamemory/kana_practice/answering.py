"""Kana grading, word-spelling analysis, feedback assembly and 16-arg rating commits.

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


def _word_evidence_notes(question, analysis, correct, revealed, observations=(), *, visible_errors=None):
    from ..word_spelling import reading_evidence_unit

    alternative = correct and analysis.get("accepted_alternative")
    result = ("已查看答案" if revealed else "正确（允许的异写）" if alternative
              else "正确" if correct else "未答对")
    notes = ["整词结果 · " + result]
    if revealed:
        notes.append("单字 · 已查看，不计入掌握记录。")
    elif analysis.get("used_conversion"):
        notes.append("单字 · 使用转换辅助，不计入。")
    elif alternative:
        notes.append("单字 · 异写只计整词，不计入单字。")
    else:
        units = {u["content_id"] for u in analysis.get("units", ())
                 if u.get("content_id") and u.get("result") in ("correct", "incorrect")
                 and reading_evidence_unit(u)}
        if not units:
            notes.append("单字 · 无可确定的识读依据，不计入。")
        else:
            symbols = {}
            for unit in analysis.get("units", ()):
                key, symbol = unit.get("content_id"), unit.get("symbol")
                if (key in units and unit.get("result") in ("correct", "incorrect")
                        and reading_evidence_unit(unit) and isinstance(symbol, str) and symbol.strip()):
                    symbols.setdefault(key, symbol)
            outcomes = {key: set() for key in units}
            for key, ok in observations:
                if key in outcomes:
                    outcomes[key].add(ok)
            for unit in analysis.get("units", ()):
                key = unit.get("content_id")
                if key in outcomes and unit.get("result") in ("correct", "incorrect") and reading_evidence_unit(unit):
                    outcomes[key].add(unit["result"] == "correct")
            right = sum(values == {True} for values in outcomes.values())
            wrong = sum(values == {False} for values in outcomes.values())
            mixed = len(outcomes) - right - wrong
            notes.append(f"单字 · 全对 {right} 项，全错 {wrong} 项，正误并存 {mixed} 项，合计 {len(outcomes)} 项。")
            for title, group in (("全对", {True}), ("全错", {False}), ("正误并存", {True, False})):
                labels = dict.fromkeys(symbol for key, symbol in symbols.items() if outcomes[key] == group)
                if labels:
                    notes.append(title + " · " + "、".join(labels))
                    if visible_errors is not None and False in group:
                        visible_errors.update(labels)
            # Only the current submitted, fully aligned slot plan has an ordered trace.
            if (observations and analysis.get("romaji_unit_version") == 1
                    and not any(analysis.get(k) for k in ("assisted", "accepted_alternative",
                                                        "ambiguous", "evidence_limited"))
                    and len(analysis.get("romaji_parts", ())) == len(analysis.get("expected", ""))
                    and all(key in symbols and type(ok) is bool for key, ok in observations)
                    and "".join(symbols[key] for key, _ in observations) == analysis["expected"]):
                errors = {err["position"] for err in analysis.get("errors", ())}
                cursor = 0
                trace = {}
                for key, ok in observations:
                    end = cursor + len(symbols[key])
                    if ok != errors.isdisjoint(range(cursor, end)):
                        break
                    trace.setdefault(key, []).append(ok)
                    cursor = end
                else:
                    # Use the submitted observation order, before grouping repeated symbols.
                    if not correct:
                        start = None
                        for pos, (_, ok) in enumerate(observations, 1):
                            if not ok and start is None:
                                start = pos
                            if start is not None and (ok or pos == len(observations)):
                                last = pos - int(ok)
                                if last > start:
                                    notes.append(f"连续错读 · 第{start}至第{last}个识读单元")
                                start = None
                    for key, marks in trace.items():
                        if set(marks) == {True, False}:
                            detail = "、".join(f"第{i}次{'对' if ok else '错'}"
                                              for i, ok in enumerate(marks, 1))
                            notes.append(f"本词中「{symbols[key]}」 · {detail}")
            if (question.metadata.get("word_romaji_drill") is True
                    or isinstance(question.metadata.get("kana_context_v1"), dict)):
                notes.append("保存时仅符合条件的假名可能微调复习间隔。")
    return notes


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
        observations=None,
        feedback_attempts=None,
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
                assisted=revealed, observations=observations,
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
        if feedback_attempts is not None and rows and categories and not analysis.get("assisted"):
            from ..domain import HANDWRITING_SKILLS, LISTENING_SKILLS
            from ..kana_question_policy import question_allowed
            from ..word_spelling import reading_evidence_unit

            targets = {
                (unit["content_id"], question.script)
                for unit in analysis.get("units", ())
                if unit["result"] == "incorrect" and reading_evidence_unit(unit)
            }
            if targets and isinstance(self.store, StudyStore):
                existing = set()
                start = session.question_index + 1
                for index, item in enumerate(session.questions[start:], start):
                    key = (item.content_id, item.script)
                    if key not in targets or key in existing or item.kind not in kinds:
                        continue
                    if ((item.kind in HANDWRITING_SKILLS and not handwriting_available)
                            or (item.kind in LISTENING_SKILLS and not audio_available)
                            or not question_allowed(item)
                            or feedback_attempts.is_assisted((session.session_id, index))
                            or item.metadata.get("assisted") or item.metadata.get("auxiliary")
                            or item.metadata.get("disabled") or item.metadata.get("enabled") is False
                            or not self.store.is_content_available(item.content_id, None)):
                        continue
                    card = self.store.get_scheduling_card(item.content_id, item.kind, item.script)
                    if not (card and card["suspended"]):
                        existing.add(key)
                # Preserve the order of errors in this answer, never the order of later questions.
                matched = {}
                for unit in analysis.get("units", ()):
                    key = (unit.get("content_id"), question.script)
                    symbol = unit.get("symbol")
                    if (key in existing and unit.get("result") == "incorrect"
                            and reading_evidence_unit(unit) and isinstance(symbol, str) and symbol.strip()):
                        matched.setdefault(key, symbol)
                analysis = {**analysis, "existing_correction_targets": len(existing),
                            "matched_error_symbols": tuple(matched.values())}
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
        question = session.question
        if question is None:
            return session, GradeRefused("当前题目已失效，请重新打开练习。")
        first = attempts.first_answer(key, question)
        if first is None and key in attempts.submissions:
            return session, GradeRefused("作答结果已变化，请重新打开当前练习。")
        word_practice = question.kind in WORD_PRACTICE_KINDS
        if not word_practice and (
            not 0 <= session.question_index < len(session.questions)
            or session.questions[session.question_index] != question
        ):
            return session, GradeRefused("当前题目已失效，请重新打开练习。")
        revealed = bool(ev.answer_revealed) or attempts.is_assisted(key)
        if first is not None:
            answer = first.answered_text
            revealed = revealed or first.answer_revealed
            ev = first
        if revealed != ev.answer_revealed:
            ev = ev.with_revealed(revealed)
            session = replace(session, evidence=ev)
        if not answer.strip() and not revealed:
            return session, GradeRefused("请先输入答案，或选择显示答案。")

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
        mismatch_note: str | None = None
        notes: list[str] = []
        analysis = None

        if word_practice:
            observations = []
            _, analysis, corrections = self.word_spelling_plan(
                session,
                answer,
                preferences=preferences,
                handwriting_available=handwriting_available,
                audio_available=audio_available, observations=observations,
                feedback_attempts=attempts,
            )
            feedback_info.update(
                error_category=analysis.get("error_category"),
                accepted_alternative=analysis.get("accepted_alternative", False),
            )
            if unit_submission and not correct and not revealed:
                from ..word_romaji_units import romaji_mismatch_note
                mismatch_note = romaji_mismatch_note(session.word_romaji_plan, session.word_romaji_parts)
            visible_errors = set()
            notes.extend(_word_evidence_notes(question, analysis, correct, revealed, observations,
                                             visible_errors=visible_errors))
            unassisted = not (revealed or analysis.get("used_conversion") or analysis.get("accepted_alternative"))
            if unassisted and analysis.get("evidence_limited"):
                notes.append("无法确定错处对应的假名。" if question.kind == "word_romaji"
                             else "输入过长，无法分析单字。")
            elif unassisted and analysis.get("error_category") == "spelling":
                notes.append("本次仅记录写法差异，不降低读音掌握程度。")
            elif unassisted and not question.metadata.get("word_romaji_drill") and (
                corrections or "existing_correction_targets" in analysis
            ):
                from ..practice_round import active as fixed_round
                fixed = fixed_round(self.store)
                if fixed and corrections:
                    notes.append("错处会用于下一轮安排。")
                elif not fixed:
                    existing = analysis.get("existing_correction_targets", 0)
                    symbols = analysis.get("matched_error_symbols", ())
                    detail = ""
                    if symbols and len(symbols) == existing and visible_errors.issuperset(symbols):
                        detail = "（" + "、".join(symbols) + "）"
                    notes.append(f"后续已有 {existing} 个错处目标{detail}。")
                    if not corrections:
                        notes.append("保存后新增 0 道错处补练；补练遵循当前题型和范围。")
                if corrections and not fixed:
                    from collections import Counter
                    from ..practice_preferences import PRACTICE_KINDS

                    labels = {code: title for title, code in PRACTICE_KINDS.items()}
                    groups = Counter(q.kind for q in corrections)
                    detail = "、".join(
                        f"{labels.get(kind, '其他题型')} {count} 题"
                        for kind, count in groups.items()
                    )
                    notes.append(f"保存后追加 {len(corrections)} 道错处补练（{detail}）。")
            elif unassisted and not question.metadata.get("word_romaji_drill") and not correct:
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
        if not word_practice and first is None:
            attempts.submissions[key] = (question, session.evidence)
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
        question = session.question
        if (question is None or not session.session_id
                or not 0 <= session.question_index < len(session.questions)
                or not attempts.is_answered(key) or not ev.question_audio_ok
                or not ev.submitted_at or ev.answered_text is None or ev.answer_correct is None):
            return session, RateRefused("请先提交当前题目的答案。")
        word_practice = question.kind in WORD_PRACTICE_KINDS
        if not word_practice:
            first = attempts.first_answer(key, question)
            if (first is None or ev.submitted_at != first.submitted_at
                    or ev.answered_text != first.answered_text or ev.duration_ms != first.duration_ms
                    or (first.answer_revealed and not ev.answer_revealed)
                    or ev.answer_correct != (first.answer_correct and not ev.answer_revealed)):
                return session, RateRefused("作答结果已变化，请重新打开当前练习。")
        try:
            from ..session_content import retired
            if (session.questions[session.question_index] != question or retired(question)
                    or question.metadata.get("disabled") or question.metadata.get("enabled") is False
                    or (isinstance(self.store, StudyStore)
                        and not self.store.is_content_available(question.content_id, None))):
                return session, RateRefused("当前题目已失效，请重新打开练习。")
        except Exception as exc:
            if is_database_locked(exc):
                return session, RateBusy("数据库正忙，请稍后再试。")
            return session, RateError(f"无法确认当前题目：{exc}")
        revealed = bool(ev.answer_revealed) or attempts.is_assisted(key)

        session, practice_outcome = self.go_on_after_practice(
            session, attempts, existing_practice=existing_practice, utc_now_fn=utc_now_fn,
        )
        if practice_outcome is not None:
            return session, practice_outcome

        if word_practice:
            rating = None
        elif type(rating) is not int or rating not in (1, 2, 3, 4):
            return session, RateRefused("请选择本题的评分。")
        elif revealed and rating != 1:
            return session, RateRefused("已查看学习提示，本题只能选择再学一次。")
        elif rating != 1 and (not ev.answer_correct or question.metadata.get("spelling_correction_of")):
            return session, RateRefused("本题只能选择再学一次。")

        if revealed != ev.answer_revealed:
            ev = ev.with_revealed(revealed)

        try:
            extra: dict[str, Any] = {}
            from ..session_content import fingerprint
            if utc_now_fn is None:
                from ..domain import utc_now as utc_now_fn
            finalized_at = utc_now_fn()
            if word_practice:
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
            if result.get("already_recorded"):
                return session, RateRefused("本题已经评分，请继续练习。")
            if not result["scheduled"]:
                return session, RateRefused("这次作答未安排复习：" + result.get("reason", "请重试"))
        except Exception as exc:
            if is_database_locked(exc):
                self.record_error("practice_rating", "commit", exc)
                return session, RateBusy("数据库正忙，复习记录尚未保存。请稍后再点一次评级。")
            return session, RateError(f"复习记录尚未保存：{exc}")

        if not word_practice:
            attempts.submissions.pop(key, None)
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

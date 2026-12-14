"""Answering a course question (答题) as a service (design 13 C1): every read, write and judgment of a question
from the moment it is opened to its rating — the drafts, the aids, the submit, what its result page shows and
the rating.

The session (course_line.answer_model.AnswerSession) is handed in and, where a field of it is assigned,
handed back as a new object: this class keeps nothing between calls, so each method can be asked with a
hand-made session. The learner store owns every transaction; the methods make their calls in the order the
question page always made them.

No Toga, no control components, no app object.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import math
import time

from ..answer_result_ui import answer_text, asked_text, known_wrong_note, shown_answer, shown_explanation
from ..learning_questions import correction_partial_refusal, grade_learning_answer
from ..multi_cloze import is_cloze_question, specification as cloze_specification
from ..pitch_practice import answer_label as pitch_answer_label, editor_draft as pitch_editor_draft, is_pitch_question
from ..question_support import clean_prompt_preferences, learning_text_role, prompt_support
from ..result_explanations import course_explanation, shown_course_explanation, shown_option_notes_parts
from .answer_display import (ANSWER_COMPARISON, ANSWER_LABEL, ANSWER_PITCH, ANSWER_SEQUENCE, ASK_AI, DETAIL,
                             FEEDBACK_PAGE, FEEDBACK_TITLE, NEED_ANSWER, NEED_AUDIO, NEED_COMPLETE, NEEDS_TEACHING,
                             PROBE_REDUCED_NOTE, RATINGS, SAVE_AND_CONTINUE, SPELLING_UNRESOLVED, STRUCTURE_OTHER,
                             RECHECK_SAVED, STRUCTURE_WORD, AnswerButton, FeedbackModel)
from .answer_model import (AnswerAction, AnswerActionKind, AnswerSession, Busy, EditFailed, EditKept, EditLeft,
                           Edited, Graded, OpenAnswered, OpenAsk, OpenCancelled, Rated, Recorded, Refused)

# The setting that holds how a prompt is displayed (kana above kanji, the accent number).
PROMPT_PREFS = "prompt_display_v1"
# What the store records for each rating button.
RATING_NUMBERS = {"again": 1, "hard": 2, "good": 3, "easy": 4}

PITCH_PRACTICE_HINTS = {
    "morae": "先按示范分拍，再核对音高。",
    "mora_count": "先数清示范里的拍数，再核对音高。",
    "boundaries": "先对照示范核对分组的边界。",
    "accent": "听一遍示范，找出音高是否下降、从哪一拍后开始下降。",
    "levels": "听一遍示范，逐拍对照音高的高低。",
}


def _cloze_practice_hint(question, result):
    rows = result.get("slot_results")
    if not isinstance(rows, list) or not rows:
        return None
    slots = cloze_specification(question)["slots"]
    if len(rows) != len(slots) or any(
            not isinstance(row, dict) or row.get("slot_id") != slot["id"] for row, slot in zip(rows, slots)):
        return None

    def wrong_slots(role):
        numbers = [str(i) for i, (row, slot) in enumerate(zip(rows, slots), 1)
                   if row.get("correct") is False and slot["role"] == role]
        return f"第 {'、'.join(numbers)} 空" if numbers else None

    target = wrong_slots("primary")
    background = wrong_slots("background")
    if target and background:
        return f"{target}（目标）和{background}（背景）需核对。先看目标空。"
    if target:
        return f"{target}是本题要练的空。先对照示范核对这里的用法。"
    if background and result.get("primary_correct") is True:
        return f"目标空已填对。对照示范，看看{background}在句中的用法。"
    if background:
        return f"{background}需核对。目标空暂不能判断。"
    if result.get("outcome") == "unresolved":
        return "这次无法定位到某一空。把整句和示范对照。"
    return None


def _answer_practice_hint(question, result, *, pitch):
    if is_cloze_question(question):
        return _cloze_practice_hint(question, result)
    if pitch:
        errors = result.get("pitch_errors")
        if isinstance(errors, list) and len(errors) == 1 and isinstance(errors[0], str):
            return PITCH_PRACTICE_HINTS.get(errors[0])
        return None
    from .gap_feedback import scope_feedback
    if scope := scope_feedback(question, result):
        return scope
    if result.get("reading_correct") is True and result.get("spelling_correct") is False:
        return "对照示范核对这个词的假名写法。"
    if result.get("reading_correct") is False:
        return "对照示范核对这个词在本题里的读音。"
    return None


class CourseAnswering:
    """The answering of course questions over the learner's stores.

    ``learning_store``: the learner store (public methods only); ``store``: the
    study store (settings and the known ids); ``fair_new()``: whether new items
    are shared out fairly (design 12); ``early_submit(question_id)``: the extra
    arguments of a submit that extra practice handed out early (design 12 K13);
    ``record_error(area, action, error)``: notes an error for diagnostics;
    ``enabled_kinds()``: optional callable returning the enabled question kinds
    for the probe-first reduced result check.
    """

    def __init__(self, learning_store, store, *, fair_new, early_submit, record_error, enabled_kinds=None,
                 monotonic_fn=None):
        self.learning_store = learning_store
        self.store = store
        self._fair_new = fair_new
        self._early_submit = early_submit
        self.record_error = record_error
        self._enabled_kinds = enabled_kinds
        self._monotonic = monotonic_fn or time.monotonic

    # --- opening a question -------------------------------------------------------------------------------

    def begin(self, session: AnswerSession, current) -> AnswerSession:
        """The session of the question of ``current`` (the course head): the question and a copy of its saved
        draft; everything else stays what it was. Nothing is read or written."""
        return replace(session, question=current["question"], state=dict(current.get("draft") or {}))

    def settle_open(self, session: AnswerSession, current):
        """What opening the question of ``current`` comes to.

        A skip interrupted between submit and finalize is finished here
        (cancellation must never open answer feedback on restart); a saved
        answer leads to its result page; else the session gets what the
        question page starts from.
        """
        result = current.get("result")
        if (result or {}).get("outcome") == "cancelled":
            self.learning_store.finalize(session.question["id"], rating=None)
            return OpenCancelled()
        if result:
            return OpenAnswered(result)
        state = session.state
        return OpenAsk(replace(session, audio_ok=bool(state.get("audio_ok")), answer=state.get("answer", ""),
                               parts=list(state.get("parts", [])), started_at=self._monotonic()))

    # --- what the question page reads -------------------------------------------------------------------------

    def known_ids(self):
        """The ids the learner knows: one read per question page (unmet-word glosses and the kana of unlearned
        words share it)."""
        from ..course_planning import known_ids
        return known_ids(self.store.queries)

    def prompt_preferences(self):
        """How a prompt is displayed, as saved now."""
        return clean_prompt_preferences(self.store.get_setting(PROMPT_PREFS, {}))

    def system_japanese(self):
        """Whether the learner types with the system's Japanese keyboard."""
        from ..answer_input import system_japanese_enabled
        return system_japanese_enabled(self.store)

    def replaced(self, question):
        """The question this one replaced, as stored (None: it replaced none, or that row is gone)."""
        if not question.get("replacement_of"):
            return None
        return self.learning_store.get_question(question["replacement_of"])

    def hint_item(self, session: AnswerSession):
        """The lesson of the question on the page, for its teaching reference."""
        return self.learning_store.get_item(session.question["target_id"])

    # --- what a question being answered writes ----------------------------------------------------------------

    def presented(self, session: AnswerSession) -> None:
        """The question's page is drawn: note once that the learner has seen it. Call it after the drawing."""
        from ..day0_practice import is_day0_question
        if session.state.get("presented") is not True:
            if not is_day0_question(session.question):
                self.learning_store.save_draft(session.question["id"], {"presented": True})
            session.state["presented"] = True

    def save_draft(self, question_id, state):
        """Save the draft of a question; the store's answer."""
        from ..day0_practice import is_day0_question
        if is_day0_question(question_id):
            return {"id": question_id, "status": "pending", "draft": deepcopy(state), "result": None}
        return self.learning_store.save_draft(question_id, state)

    def open_translation(self, session: AnswerSession) -> bool:
        """Remember an optional translation once, separately from grading and lesson help."""
        from ..day0_practice import is_day0_question
        if session.state.get("translation_opened") is True:
            return True
        if not is_day0_question(session.question):
            saved = self.learning_store.save_draft(session.question["id"], {}, translation_opened=True)
            if saved.get("status") != "pending" or saved.get("result"):
                return False
        session.state["translation_opened"] = True
        return True

    def dispute_transfer(self, session: AnswerSession) -> bool:
        """Separate the earlier errors without changing the current answer or the scheduler."""
        if session.question.get("selection_reason") != "grammar_transfer" or session.state.get("transfer_disputed"):
            return False
        saved = self.save_draft(session.question["id"], {"transfer_disputed": True})
        if (not saved or saved.get("status") != "pending" or saved.get("result")
                or saved.get("draft", {}).get("transfer_disputed") is not True):
            return False
        session.state["transfer_disputed"] = True
        return True

    def decline_probe(self, question_id):
        """Record 「还不会」 on a probe question without an answer; the lesson is taught next."""
        return self.learning_store.decline_probe(question_id)

    def edit_parts(self, session: AnswerSession, index):
        """Add the offered block at ``index`` to the chosen ones, or take the last one back (None), and save
        the draft at once."""
        from ..day0_practice import is_day0_question
        from ..word_blocks import proposed_blocks
        question = session.question
        proposed = proposed_blocks(question["choices"], session.state, index)
        if proposed is None:
            return EditKept()
        if is_day0_question(question):
            return Edited(proposed)
        try:
            saved = self.learning_store.save_draft(question["id"], proposed)
        except Exception as exc:
            self.record_error("learning_word_blocks", "save", exc)
            return EditFailed(exc)
        if saved["status"] != "pending" or saved.get("result"):
            return EditLeft()
        return Edited(saved["draft"])

    def mark_assisted(self, session: AnswerSession) -> AnswerSession:
        """The learner used an aid (the teaching reference, the card, the answer): the draft says so from now
        on. For a pitch question the draft becomes the editor's draft first (a new session); otherwise the
        same draft is marked. Nothing is written: save the draft afterwards."""
        if is_pitch_question(session.question):
            session = replace(session, state=pitch_editor_draft(session.question, session.state))
        session.state["assisted"] = True
        return session

    def save_assistance(self, session: AnswerSession) -> AnswerSession | None:
        """A refused write must not make the next independent answer look assisted."""
        candidate = self.mark_assisted(replace(session, state=deepcopy(session.state)))
        question_id = session.question["id"]
        saved = self.save_draft(question_id, candidate.state)
        if (not saved or saved.get("id") != question_id or saved.get("status") != "pending"
                or saved.get("result") is not None or saved.get("draft", {}).get("assisted") is not True):
            return None
        if is_pitch_question(session.question):
            return candidate
        # Text and block controls still hold the same draft and its lists.
        session.state["assisted"] = True
        return session

    def audio_played(self, session: AnswerSession, question) -> AnswerSession:
        """The audio of ``question`` has played: save the mark, then the session carries it. A failing save
        raises and leaves the session as it was."""
        from ..day0_practice import is_day0_question
        marks = {"audio_ok": True}
        # Absence is unknown on older heard drafts. Replaying must not turn it
        # into evidence that the learner heard the stimulus before the choices.
        if (question.get("audio_text") and question.get("input_mode", "choice") == "choice"
                and not session.audio_ok and "options_before_audio" not in session.state):
            marks["options_before_audio"] = False
        if not is_day0_question(question):
            saved = self.learning_store.save_draft(question["id"], {**session.state, **marks})
            if saved["status"] != "pending" or saved.get("result"):
                raise ValueError("题目已结束。")
            if "options_before_audio" in saved["draft"]:
                marks["options_before_audio"] = saved["draft"]["options_before_audio"]
            else:
                marks.pop("options_before_audio", None)
        session.state.update(marks)
        return replace(session, audio_ok=True)

    def show_options_before_audio(self, session: AnswerSession) -> AnswerSession | None:
        """Pre-show choice text as recognition context, with no sound or answer credit."""
        from ..day0_practice import is_day0_question
        question = session.question
        if (not question.get("audio_text") or question.get("input_mode", "choice") != "choice"
                or session.audio_ok):
            return None
        if session.state.get("options_before_audio") is True:
            return session
        draft = {**session.state, "options_before_audio": True}
        if not is_day0_question(question):
            saved = self.learning_store.save_draft(question["id"], draft)
            if saved["status"] != "pending" or saved.get("result") or saved["draft"].get("audio_ok"):
                return None
        return replace(session, state=draft)

    def writing_enabled(self):
        """Optional checks should respect an explicit choice-only setup."""
        from ..answer_input import course_non_typing
        from ..learning_questions import TEXT_KINDS
        return not course_non_typing(self.store) and (
            self._enabled_kinds is None or not TEXT_KINDS.isdisjoint(self._enabled_kinds()))

    def reply_prompt(self, session):
        """Optional only on the first successful playback, before any choices or aid."""
        from .. import listening_replies
        from ..day0_practice import is_day0_question
        if (session.question.get("kind") not in listening_replies.KINDS or not session.audio_ok
                or session.state.get("options_before_audio") is not False
                or any(session.state.get(mark) for mark in ("assisted", "hint_used", "answer_revealed"))
                or "reply_before_choices" in session.state
                or is_day0_question(session.question)
                or self._enabled_kinds is None or not self.writing_enabled()):
            return None
        return listening_replies.optional_row(session.question)

    def reply_presented(self, session):
        """Remember that the optional question was visible, even if the learner never types."""
        self.learning_store.record_listening_prompt(session.question["id"])
        session.state["reply_prompt_seen"] = True

    def save_reply(self, session, row, text):
        from ..listening_replies import classify, reply_identity
        if session.state.get("assisted"):
            raise ValueError("已看提示，请直接选答案。")
        if not text.strip() or len(text.strip()) > 64:
            raise ValueError("请用 1 到 64 个字回答，或直接看选项。")
        # Settings or the active reviewed content may have changed while typing.
        try:
            current = self.reply_prompt(session)
        except (ValueError, KeyError, TypeError, OSError):
            current = None
        if not current or current != row:
            raise ValueError("这道短答已变化，请直接看选项。")
        tier = classify(current, text) or "unlisted"
        self.learning_store.record_listening_reply(session.question["id"], tier, identity=reply_identity(current))
        session.state["reply_before_choices"] = tier

    def skip_audio(self, session: AnswerSession) -> bool:
        """Release a saved listening question without a grade or answer exposure."""
        from ..day0_practice import is_day0_question
        question = session.question
        if not question.get("audio_text") or is_day0_question(question):
            return False
        saved = self.learning_store.submit(question["id"], "", correct=None, outcome="cancelled",
                                           **self._early_submit(question["id"]))
        if saved and saved.get("outcome") == "cancelled":
            self.learning_store.finalize(question["id"], rating=None)
            return True
        return False

    def skip(self, session: AnswerSession) -> bool:
        """Release a question this device cannot take an answer for (an old question that needs Japanese
        input), without revealing its answer, rewriting its snapshot or draft, or rating it: the cancelled
        answer, then its end, as two writes. False: the question can be answered here; nothing is written."""
        from ..answer_input import available, system_japanese_enabled
        question = session.question
        if available(question, system_japanese=system_japanese_enabled(self.store)):
            return False
        self.learning_store.submit(question["id"], session.state.get("answer", ""), correct=None, outcome="cancelled")
        self.learning_store.finalize(question["id"], rating=None)
        return True

    def item(self, content_id):
        """The lesson ``content_id`` as stored now (None: gone)."""
        return self.learning_store.get_item(content_id)

    # --- the submit ---------------------------------------------------------------------------------------------

    def grade(self, session: AnswerSession, answer, *, revealed: bool):
        """Judge ``answer`` (as the answer field prepared it) without writing: Refused with the text to show,
        or Graded. ``revealed``: the learner asked for the answer."""
        question = session.question
        if question.get("audio_text") and not session.audio_ok and not revealed:
            return Refused(NEED_AUDIO)
        if not str(answer).strip() and not revealed:
            return Refused(NEED_ANSWER)
        if not revealed:
            partial_refusal = correction_partial_refusal(question, answer)
            if partial_refusal:
                return Refused(partial_refusal)
        result = grade_learning_answer(question, answer)
        if is_pitch_question(question) and result.get("status") in {"empty", "invalid"} and not revealed:
            return Refused(result.get("message", NEED_COMPLETE))
        outcome = "revealed" if revealed else result["status"]
        if question.get("audio_text") and not session.audio_ok:
            outcome = "device_failure"
        return Graded(result, outcome)

    def _elapsed_ms(self, session: AnswerSession) -> int:
        if session.started_at is None:
            return 0
        elapsed = self._monotonic() - session.started_at
        if not math.isfinite(elapsed) or elapsed < 0:
            return 0
        return int(elapsed * 1000)

    def record(self, session: AnswerSession, answer, graded: Graded):
        """Record the judged answer as the question's first answer, with what the learner was shown while
        answering: the plan of the prompt the page drew (the plain plan when the remembered prompt belongs to
        another question) and whether the audio played. Busy: the database was locked; nothing was written."""
        from ..day0_practice import is_day0_question
        question = session.question
        shown, known = session.prompt_known
        plan = prompt_support(question, self.prompt_preferences(), known if shown is question else None)
        presentation = {"prompt_furigana_visible": plan["furigana_visible"],
                        "prompt_accent_visible": plan["accent_visible"], "audio_used": session.audio_ok}
        order = session.state.get("options_before_audio")
        if (question.get("audio_text") and question.get("input_mode", "choice") == "choice"
                and type(order) is bool and (order or session.audio_ok)):
            presentation["options_before_audio"] = order
        duration_ms = self._elapsed_ms(session)
        if is_day0_question(question):
            from ..domain import utc_now
            if session.state.get("translation_opened") is True:
                presentation["translation_opened"] = True
            now = utc_now()
            saved = {
                "answered_text": str(answer),
                "correct": None if graded.outcome in {"unresolved", "device_failure"} else graded.result["status"] == "correct",
                "assisted": bool(session.state.get("assisted")),
                "outcome": graded.outcome,
                "duration_ms": duration_ms,
                "submitted_at_utc": now.isoformat(),
                "presentation": presentation,
                "day0_practice": True,
            }
            if graded.outcome == "unresolved" and not saved["assisted"]:
                from ..assessment_policy import UNRESOLVED_REASON_MESSAGES
                reason = graded.result.get("unresolved_reason")
                if reason in UNRESOLVED_REASON_MESSAGES:
                    saved["unresolved_reason"] = reason
            try:
                self.learning_store.record_practice_exposure(question["id"], question, saved, now=now)
            except Exception as exc:
                from ..draft_debounce import is_database_locked
                if not is_database_locked(exc):
                    raise
                self.record_error("learning_submit", "save", exc)
                return Busy()
            return Recorded(saved)
        try:
            # Design 12 K13: only the course question extra practice handed out is submitted with the early permit.
            saved = self.learning_store.submit(
                question["id"], str(answer),
                None if graded.outcome in {"unresolved", "device_failure"} else graded.result["status"] == "correct",
                assisted=bool(session.state.get("assisted")), outcome=graded.outcome,
                duration_ms=duration_ms, presentation=presentation,
                **self._early_submit(question["id"]))
        except Exception as exc:
            from ..draft_debounce import is_database_locked
            if not is_database_locked(exc):
                raise
            # Rolled back: nothing was graded. The same press can be retried.
            self.record_error("learning_submit", "save", exc)
            return Busy()
        return Recorded(saved)

    # --- the result -----------------------------------------------------------------------------------------------

    def feedback(self, session: AnswerSession, result):
        """What the result page of ``result`` shows: (the session, now holding the result as shown; the page's
        model). The lesson is read and the result is settled once more; nothing is written."""
        from ..assessment_policy import settlement_decision
        from ..listening_replies import feedback_example, report
        from ..day0_practice import is_day0_question
        from ..word_blocks import structure_diagnostic
        question = session.question
        day0 = bool(result.get("day0_practice") or is_day0_question(question))
        originally_unresolved = result.get("outcome") == "unresolved"
        decision = settlement_decision(self.learning_store.get_item(question["target_id"]), question,
                                       result.get("assessment"), store=self.store)
        if not day0 and decision["settlement_channel"] != "formal":
            # An old saved feedback may predate eligibility metadata. This is
            # a view only; its original first answer remains frozen in storage.
            result = {**result, "correct": None, "outcome": "unresolved", "assessment": decision}
        session = replace(session, feedback_view=(question["id"], deepcopy(result)))
        correct = result.get("correct", False)
        assisted = result.get("assisted", False)
        rated = bool(not day0 and correct and not assisted and result.get("outcome") == "correct")

        def rating(caption, name):
            return AnswerButton(caption, AnswerAction(AnswerActionKind.RATE, rating=name, question_id=question["id"]))

        if (rated and self._enabled_kinds is not None
                and self.learning_store.probe_result_reduced(question["id"], enabled_kinds=self._enabled_kinds())):
            # Probe first (word lessons only): a right answer while another ability still has a probe open
            # or available shows the verdict, the question's own raw answer (no added reading furigana),
            # a one-line waiting note, and the four ratings — keeping unprobed reading/meaning hidden.
            return session, FeedbackModel(
                page=FEEDBACK_PAGE, title=FEEDBACK_TITLE, question=question, result=result,
                structure_error=None, answer_kind=ANSWER_LABEL, answer_text=answer_text(question) or None,
                answer_role=learning_text_role(question, "answer"), entered="",
                asked=None, asked_role=None, needs_teaching=None, entered_shown=None, diagnosis=None,
                known_wrong=None, explanation=None, option_notes=None,
                tutor=AnswerButton(ASK_AI, AnswerAction(AnswerActionKind.TUTOR, question_id=question["id"])),
                detail=AnswerButton(DETAIL, AnswerAction(AnswerActionKind.DETAIL)),
                unresolved=None, ratings=tuple(rating(caption, name) for caption, name in RATINGS),
                save=None, reduced=True, reduced_note=PROBE_REDUCED_NOTE)

        entered = result.get("answered_text", result.get("answer", ""))
        structure_error = (structure_diagnostic(question, entered)
            if originally_unresolved and decision["assessment_eligible"]
            and not assisted and not result.get("revealed")
            and not result.get("diagnostic_needs_teaching") else None)
        pitch = is_pitch_question(question)
        # An accepted sentence contour/segmentation is the learner's correct
        # answer. Do not replace it with a different canonical alternative.
        accepted_sequence = bool(correct and entered and question.get("pitch_practice", {}).get("version") in (2, 3))
        compare_reading = (question.get("kind") == "vocab_reading" and correct is False
                           and bool(entered) and not assisted and entered != question["answer"])
        answer_kind = (ANSWER_COMPARISON if compare_reading else ANSWER_SEQUENCE if accepted_sequence
                       else ANSWER_PITCH if pitch else ANSWER_LABEL)
        # One text with every result page of a course question (result_explanations; the deck's too).
        explanation = course_explanation(question)
        asked = None if pitch else asked_text(question, explanation)
        # After the answer every Japanese word shown here carries its kana (design 11 section 7, rule 9);
        # the comparisons keep using the plain strings.
        shown_entered = entered
        entered_shown = None
        if entered and not correct and entered != question["answer"] and not compare_reading:
            shown_entered = pitch_answer_label(question, entered) if pitch else shown_answer(question, entered)
            entered_shown = shown_entered
        note = known_wrong_note(question, result)
        diagnosis = practice_hint = retry = None
        checks = ()
        if (decision["assessment_eligible"] and correct is not True
                and result.get("outcome") in {"incorrect", "unresolved"}
                and not assisted and not result.get("revealed")
                and not result.get("diagnostic_needs_teaching")):
            practice_hint = _answer_practice_hint(question, result, pitch=pitch)
            if (not day0 and not pitch and not is_cloze_question(question)
                    and not originally_unresolved and result.get("outcome") == "incorrect"):
                from ..question_presentation import reviewed_partial_completion_cue
                if (partial := reviewed_partial_completion_cue(question)) and not question.get("requires_audio"):
                    # Authored tasks can quote the complete expression, including the answer.
                    retry = (partial, question["prompt"])
                elif note:
                    from ..question_presentation import sentence_substitution_cue
                    if cue := sentence_substitution_cue(question):
                        retry = (cue, question["prompt"])
                        if correct is False:
                            from .gap_feedback import substitution_checks
                            checks = substitution_checks(question, entered)
                elif (question.get("kind") == "vocab_usage" and correct is False
                      and not question.get("guided") and not result.get("initial_diagnostic")):
                    from ..segment_recall import segment_recall
                    short = segment_recall(self.store, question, entered)
                    if short:
                        practice_hint, retry = short
                if practice_hint and not note and not retry:
                    from .gap_feedback import recall_prompt
                    retry = recall_prompt(question)
            if pitch and practice_hint and shown_entered:
                detail = grade_learning_answer(question, entered)
                if detail.get("pitch_errors") == result["pitch_errors"]:
                    message = detail.get("message")
                    if message and message != explanation:
                        diagnosis = message
        known_wrong = shown_explanation(question, note) if note else None
        shown_exp = shown_course_explanation(question, explanation)
        opt_notes, extra_opt_notes = shown_option_notes_parts(question, entered)
        reading_recheck = None
        expression_reading = None
        meaning = None
        spelling = None
        if decision["settlement_channel"] == "formal" and not day0:
            if question.get("kind") == "vocab_meaning":
                from .gap_feedback import meaning_recheck
                meaning = meaning_recheck(question, result)
            if question.get("kind") == "grammar_meaning" and not originally_unresolved:
                from .gap_feedback import grammar_recheck, judgment_recheck, nuance_recheck
                meaning = (grammar_recheck(question, result) or judgment_recheck(question, result)
                           or nuance_recheck(question, result))
                if meaning and not practice_hint and not diagnosis and not known_wrong:
                    if meaning.focus == "理由":
                        practice_hint = "判断相同，理由不同。对照原句再选一次理由。"
                    elif meaning.focus == "用法":
                        practice_hint = "判断不同。先看说话的场景，再核对理由。"
                    elif meaning.focus == "差异":
                        practice_hint = "按原顺序读两句，比较语气和用法。"
            if question.get("kind") == "vocab_orthography" and not originally_unresolved:
                from .gap_feedback import spelling_recheck
                spelling = spelling_recheck(question, result)
            if (question.get("kind") == "vocab_recall" and correct is False and not checks
                    and not originally_unresolved):
                from ..question_support import course_answer_audio_text
                from .reading_recheck import recall_segment, spelling_segment
                standard = course_answer_audio_text(question, lookup_item=self.item)
                segment = (spelling_segment(question, result, standard) if result.get("error_category") == "spelling"
                           else recall_segment(question, result, standard))
                if segment:
                    checks = (segment,)
            if (rated and question.get("kind") == "grammar_reorder" and not question.get("guided")
                    and not result.get("revealed") and not result.get("diagnostic_needs_teaching")
                    and not result.get("initial_diagnostic") and self._enabled_kinds is not None
                    and "grammar_meaning" in self._enabled_kinds()):
                from .expression_reading import after_reorder
                expression_reading = after_reorder(self.store, question)
            from .reading_recheck import reason_for, start
            offer = reason_for(question, result)
            if offer:
                # A word may not have a reading unit or a supported check in the current input mode.
                try:
                    offer = start(self.store, self.learning_store, question["id"], writing=self.writing_enabled(),
                                  system_japanese=self.system_japanese())
                except (KeyError, ValueError):
                    offer = None
            if offer:
                if offer.self_report == "typo" and checks and checks[0].focus == "本课读音":
                    checks, retry = (), None
                caption = "再试读音" if result.get("outcome") == "correct" else "短练读音"
                reading_recheck = AnswerButton(
                      RECHECK_SAVED if offer.answered is not None else caption,
                      AnswerAction(AnswerActionKind.RECHECK_READING, question_id=question["id"]))
        unresolved = None
        if result.get("outcome") in {"unresolved", "device_failure", "invalid"}:
            from ..assessment_policy import unresolved_message
            unresolved = ((STRUCTURE_WORD if question.get("family") == "word" else STRUCTURE_OTHER)
                          if structure_error else
                          SPELLING_UNRESOLVED if result.get("error_category") == "spelling"
                          else unresolved_message(result))
        asked_role = None
        if asked:
            asked_role = ("study" if question.get("kind") in {"listening_comprehension", "vocab_audio_meaning"}
                          else learning_text_role(question, "prompt"))
        asked_highlights: tuple[dict, ...] = ()
        explanation_highlights: tuple[dict, ...] = ()
        if not pitch:
            from ..question_presentation import question_presentation
            from ..result_readings import result_prompt_highlights, stimulus
            prompt_text = question.get("prompt")
            if isinstance(prompt_text, str) and stimulus(question) == prompt_text:
                target_spans = question_presentation(question)["target_spans"]
                if target_spans:
                    if asked:
                        asked_highlights = result_prompt_highlights(prompt_text, asked, target_spans)
                    elif shown_exp:
                        explanation_highlights = result_prompt_highlights(prompt_text, shown_exp, target_spans)
        return session, FeedbackModel(
            page=FEEDBACK_PAGE, title=FEEDBACK_TITLE, question=question, result=result,
            structure_error=structure_error, answer_kind=answer_kind,
            answer_text=shown_answer(question) if answer_kind == ANSWER_LABEL else None,
            answer_role=learning_text_role(question, "answer"), entered=entered,
            asked=asked, asked_role=asked_role,
            needs_teaching=NEEDS_TEACHING if result.get("diagnostic_needs_teaching") else None,
            entered_shown=entered_shown, diagnosis=diagnosis, known_wrong=known_wrong,
            practice_hint=practice_hint, reading_recheck=reading_recheck,
            recall_prompt=retry, substitution_checks=checks, expression_reading=expression_reading,
            meaning_recheck=meaning, spelling_recheck=spelling,
            reply_label=report(result.get("presentation")),
            reply_example=feedback_example(question, result.get("presentation")),
            explanation=shown_exp or None, option_notes=opt_notes or None,
            extra_option_notes=extra_opt_notes or None,
            asked_highlights=asked_highlights, explanation_highlights=explanation_highlights,
            tutor=AnswerButton(ASK_AI, AnswerAction(AnswerActionKind.TUTOR, question_id=question["id"])),
            detail=AnswerButton(DETAIL, AnswerAction(AnswerActionKind.DETAIL)),
            unresolved=unresolved,
            ratings=tuple(rating(caption, name) for caption, name in RATINGS) if rated else None,
            save=None if rated else rating("继续" if day0 else SAVE_AND_CONTINUE, "good" if day0 else "again"))

    # --- the rating -----------------------------------------------------------------------------------------------

    def rate(self, session: AnswerSession, rating):
        """Finish the question with the learner's rating ("again", "hard", "good" or "easy"), then read its
        lesson for the queueing that follows. Busy: the database was locked; the rating can be repeated."""
        question = session.question
        try:
            self.learning_store.finalize(question["id"], RATING_NUMBERS[rating], fair_new=self._fair_new())
        except Exception as exc:
            from ..draft_debounce import is_database_locked
            if not is_database_locked(exc):
                raise
            # The busy timeout aborted the write transaction; the rating can be retried.
            self.record_error("learning_submit", "commit", exc)
            return Busy()
        return Rated(self.learning_store.get_item(question["target_id"]))

"""Answering a course question (答题) as a service: every read, write and judgment of a question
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

from ..answer_result_ui import answer_text, asked_text, cloze_practice_hint, known_wrong_note, shown_answer, shown_explanation
from ..learning_questions import correction_partial_refusal, grade_learning_answer, missing_listening_audio
from ..multi_cloze import is_cloze_question
from ..pitch_practice import answer_label as pitch_answer_label, editor_draft as pitch_editor_draft, is_pitch_question
from ..question_support import answering_prompt_support, clean_prompt_preferences, learning_text_role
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


class CourseAnswering:
    """The answering of course questions over the learner's stores.

    ``learning_store``: the learner store (public methods only); ``store``: the
    study store (settings and the known ids); ``fair_new()``: whether new items
    are shared out fairly; ``early_submit(question_id)``: the extra
    arguments of a submit that extra practice handed out early;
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

    def background_words(self, question, known):
        from ..question_support import gap_review_words, wordbank_glosses
        lookup = getattr(self.store.queries, "word_background_answers", None)
        if question.get("input_mode") == "reorder":
            return wordbank_glosses(question, known, lookup)
        return gap_review_words(question, known, lookup)

    def prompt_preferences(self):
        """How a prompt is displayed, as saved now."""
        return clean_prompt_preferences(self.store.get_setting(PROMPT_PREFS, {}))

    def spelling_mode(self):
        from ..spelling_input import default_mode
        return default_mode(self.store)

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
        from ..course_practice_source import for_assessment
        return for_assessment(self.learning_store.get_item(session.question["target_id"]), session.question)

    # --- what a question being answered writes ----------------------------------------------------------------

    def presented(self, session: AnswerSession) -> None:
        """The question's page is drawn: note once that the learner has seen it. Call it after the drawing."""
        from ..day0_practice import is_day0_question
        if session.state.get("presented") is not True:
            if not is_day0_question(session.question):
                self.learning_store.save_draft(session.question["id"], {"presented": True}, return_question=False)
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

    def edit_parts(self, session: AnswerSession, index, *, action=None):
        """Persist the word-block edit before changing the live editor."""
        from ..day0_practice import is_day0_question
        from ..word_blocks import proposed_blocks, reorder_cue_index
        question = session.question
        proposed = proposed_blocks(question["choices"], session.state, index,
                                   fixed=reorder_cue_index(question), action=action)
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
        if question.get("requires_audio") and (not session.audio_ok or "bridge_plays" in session.state):
            marks["bridge_plays"] = session.state.get("bridge_plays", 0) + 1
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
            # Assistance and the first reply may have been saved by another
            # view while the audio was playing. Never reopen the optional prompt.
            for key in ("assisted", "hint_used", "answer_revealed", "translation_opened",
                        "reply_prompt_seen", "reply_before_choices"):
                if saved["draft"].get(key):
                    marks[key] = saved["draft"][key]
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
        from ..learning.model import LEARNING_PREFS
        from ..learning_questions import stored_enabled_kinds
        if (session.question.get("kind") not in listening_replies.KINDS or not session.audio_ok
                or session.state.get("options_before_audio") is not False
                or any(session.state.get(mark) for mark in ("assisted", "hint_used", "answer_revealed", "translation_opened"))
                or "reply_before_choices" in session.state
                or is_day0_question(session.question)
                or self._enabled_kinds is None or not self.writing_enabled()):
            return None
        # Use the saved preference, not the current voice status. A successfully
        # heard sentence remains heard even if speech is temporarily unavailable.
        enabled = stored_enabled_kinds(self.store.get_setting(LEARNING_PREFS, {}))
        if not isinstance(enabled, list) or session.question["kind"] not in enabled:
            return None
        from ..question_kinds.grammar_audio_meaning import shown_before_answer
        row = listening_replies.optional_row(session.question)
        if row and shown_before_answer(session.question, row["question"]):
            return row
        return None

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
        if is_day0_question(question) or not (question.get("audio_text") or missing_listening_audio(question)):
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
        saved = self.learning_store.submit(question["id"], session.state.get("answer", ""), correct=None,
                                           outcome="cancelled")
        # A second view may already have submitted an answer awaiting the learner's rating.
        if not saved or saved.get("outcome") != "cancelled":
            return False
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
        if missing_listening_audio(question):
            return Refused("题目缺少录音，无法评分。")
        if question.get("audio_text") and not session.audio_ok and (not revealed or question.get("bridge_key")):
            return Refused(NEED_AUDIO)
        # Bridge verifies the complete joined text itself, even without a chip draft.
        if not revealed and question.get("input_mode") == "reorder" and not question.get("bridge_key"):
            from ..word_blocks import reorder_submit_notice
            used = session.used if session.used is not None else (session.state or {}).get("used")
            notice = reorder_submit_notice(question, used, compact=True)
            if notice:
                return Refused(notice)
        if not str(answer).strip() and not revealed:
            return Refused(NEED_ANSWER)
        if not revealed:
            partial_refusal = correction_partial_refusal(question, answer)
            if partial_refusal:
                return Refused(partial_refusal)
        result = grade_learning_answer(question, answer)
        if (is_pitch_question(question) or question.get("bridge_key")) and result.get("status") in {"empty", "invalid"} and not revealed:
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
        plan = answering_prompt_support(question, self.prompt_preferences(), known if shown is question else None)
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
            # only the course question extra practice handed out is submitted with the early permit.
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
        from ..listening_replies import feedback_check, report
        from ..day0_practice import is_day0_question
        from ..word_blocks import structure_diagnostic
        from .feedback_rules import FeedbackCase
        from .feedback_practice import correction_for, with_rechecks
        question = session.question
        cid = question["target_id"]
        from ..course_practice_source import for_assessment
        item = for_assessment(self.item(cid), question)
        day0 = bool(result.get("day0_practice") or is_day0_question(question))
        decision = settlement_decision(item, question, result.get("assessment"), store=self.store)
        case = FeedbackCase.settle(question, result, decision, day0=day0)
        result = case.result
        session = replace(session, feedback_view=(question["id"], deepcopy(result)))
        originally_unresolved = case.originally_unresolved
        correct = result.get("correct", False)
        assisted = result.get("assisted", False)
        rated = case.rated
        alternative = (cloze_practice_hint(question, result)
                       if correct is True and decision["assessment_eligible"] and is_cloze_question(question) else None)

        def rating(caption, name):
            return AnswerButton(caption, AnswerAction(AnswerActionKind.RATE, rating=name, question_id=question["id"]))

        def probe_pending(question_id):
            return self._enabled_kinds is not None and self.learning_store.probe_result_reduced(
                question_id, enabled_kinds=self._enabled_kinds())

        if case.reduced(probe_pending):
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
                save=None, reduced=True, reduced_note=(alternative or "") + PROBE_REDUCED_NOTE)

        entered = result.get("answered_text", result.get("answer", ""))
        structure_error = structure_diagnostic(question, entered) if case.allow_structure else None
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
        from ..question_kinds.grammar_audio_meaning import turn_cue, turn_spans
        # The explanation may be collapsed. Keep the spoken evidence in the result itself.
        asked = None if pitch else asked_text(question, "" if turn_cue(question) else explanation)
        # After the answer every Japanese word shown here carries its kana;
        # the comparisons keep using the plain strings.
        shown_entered = entered
        entered_shown = None
        order = None
        gap = None
        if rated and decision["assessment_eligible"] and entered != question.get("answer"):
            from .gap_feedback import accepted_gap, accepted_order
            if alternative_order := accepted_order(question, result):
                order = shown_answer(question, alternative_order)
            elif completion := accepted_gap(question, result):
                gap = shown_answer(question, completion)
        if entered and not correct and entered != question["answer"] and not compare_reading:
            shown_entered = pitch_answer_label(question, entered) if pitch else shown_answer(question, entered)
            entered_shown = shown_entered
        note = known_wrong_note(question, result)
        def segment(source, text):
            from ..segment_recall import segment_recall
            return segment_recall(self.store, source, text)

        practice = correction_for(case, entered=entered, shown_entered=shown_entered, pitch=pitch, note=note,
                                  structure_error=structure_error, explanation=explanation,
                                  alternative=alternative, segment=segment)
        known_wrong = shown_explanation(question, note) if note else None
        shown_exp = shown_course_explanation(question, explanation)
        # Only an unresolved alternative asks for comparison with an example.
        # A hint, reveal or ineligible assessment alone does not make the answer uncertain.
        reference_only = (originally_unresolved and correct is None and result.get("unresolved_reason") == "other_form"
                          and not structure_error and result.get("error_category") != "spelling")
        opt_notes, extra_opt_notes = shown_option_notes_parts(question, entered, reference_only=reference_only)
        reading_recheck = None
        expression_reading = None
        practice = with_rechecks(case, practice, known_wrong=known_wrong,
                                 lookup_item=lambda target: item if target == cid else self.item(target))
        checks, retry = practice.checks, practice.retry
        if case.allow_recheck:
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
                if offer.self_report == "typo" and checks and checks[0].focus in ("本课读音", "句中读音"):
                    checks, retry = (), None
                caption = "再试读音" if result.get("outcome") == "correct" else "短练读音"
                if offer.draft:
                    caption = "继续读音短练"
                reading_recheck = AnswerButton(
                      RECHECK_SAVED if offer.answered is not None else caption,
                      AnswerAction(AnswerActionKind.RECHECK_READING, question_id=question["id"]))
        reassemble = None
        # A correct formal answer can also have an approved alternative opening.
        # order_recall keeps its rating controls intact and rejects ordinary wins.
        if (not day0 and not expression_reading and question.get("input_mode") == "reorder"
                and (structure_error or (not originally_unresolved and decision["settlement_channel"] == "formal"))):
            from .gap_feedback import order_recall
            reassemble = order_recall(question, result, structure_error)
        unresolved = None
        if result.get("outcome") in {"unresolved", "device_failure", "invalid"}:
            from ..assessment_policy import unresolved_message
            unresolved = ((STRUCTURE_WORD if question.get("family") == "word" else STRUCTURE_OTHER)
                          if structure_error else
                          SPELLING_UNRESOLVED if result.get("error_category") == "spelling"
                          else "暂时无法判断你的写法是否合适。本题不计分，可对照示范再想一次。"
                          if retry and result.get("unresolved_reason") == "other_form"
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
                target_spans = (turn_spans(question) if turn_cue(question)
                                else question_presentation(question)["target_spans"])
                if target_spans:
                    if asked:
                        asked_highlights = result_prompt_highlights(prompt_text, asked, target_spans)
                    elif shown_exp:
                        explanation_highlights = result_prompt_highlights(prompt_text, shown_exp, target_spans)
        reply = feedback_check(question, result.get("presentation"))
        pause = None
        if (not day0 and result.get("outcome") in ("incorrect", "revealed")
                and self.learning_store.can_pause_retry(question, result)):
            from ..learning_store import RETRY_PAUSE_MINUTES
            pause = AnswerButton(f"保存，这项练习暂停 {RETRY_PAUSE_MINUTES} 分钟",
                                 AnswerAction(AnswerActionKind.RATE, rating="again", question_id=question["id"],
                                              pause_retry=True))
        return session, FeedbackModel(
            page=FEEDBACK_PAGE, title=FEEDBACK_TITLE, question=question, result=result,
            structure_error=structure_error, answer_kind=answer_kind,
            answer_text=shown_answer(question) if answer_kind == ANSWER_LABEL else None,
            answer_role=learning_text_role(question, "answer"), entered=entered,
            asked=asked, asked_role=asked_role,
            needs_teaching=NEEDS_TEACHING if result.get("diagnostic_needs_teaching") else None,
            entered_shown=entered_shown, diagnosis=practice.diagnosis, known_wrong=known_wrong,
            practice_hint=practice.hint, reading_recheck=reading_recheck,
            recall_prompt=retry, substitution_checks=checks, expression_reading=expression_reading,
            meaning_recheck=practice.meaning, spelling_recheck=practice.spelling,
            correction_recall=practice.correction, accepted_order=order, accepted_gap=gap, order_recall=reassemble,
            reply_label=report(result.get("presentation")),
            reply_example=reply.example if reply else None, reply_alternate=reply.alternate if reply else "",
            explanation=shown_exp or None, option_notes=opt_notes or None,
            extra_option_notes=extra_opt_notes or None,
            asked_highlights=asked_highlights, explanation_highlights=explanation_highlights,
            tutor=AnswerButton(ASK_AI, AnswerAction(AnswerActionKind.TUTOR, question_id=question["id"])),
            detail=AnswerButton("讲解" if pause else DETAIL, AnswerAction(AnswerActionKind.DETAIL)),
            unresolved=unresolved, pause_retry=pause,
            ratings=tuple(rating(caption, name) for caption, name in RATINGS) if rated else None,
            save=None if rated else rating("继续" if day0 else SAVE_AND_CONTINUE, "good" if day0 else "again"))

    # --- the rating -----------------------------------------------------------------------------------------------

    def rate(self, session: AnswerSession, rating, *, pause_retry=False, load_item=True):
        """Finish the question with the learner's rating ("again", "hard", "good" or "easy"), then optionally read
        its lesson for the queueing that follows. Busy: the database was locked; the rating can be repeated."""
        question = session.question
        try:
            event = self.learning_store.finalize(question["id"], RATING_NUMBERS[rating], fair_new=self._fair_new(),
                                                 **({"pause_retry": True} if pause_retry else {}))
        except Exception as exc:
            from ..draft_debounce import is_database_locked
            from ..learning_store import RetryPauseUnavailable
            if isinstance(exc, RetryPauseUnavailable):
                return Refused(str(exc))
            if not is_database_locked(exc):
                raise
            # The busy timeout aborted the write transaction; the rating can be retried.
            self.record_error("learning_submit", "commit", exc)
            return Busy()
        if load_item:
            from ..scheduler_explain import rated
            rated(self.store, event, course_id=question["id"])
        return Rated(self.learning_store.get_item(question["target_id"]) if load_item else None)

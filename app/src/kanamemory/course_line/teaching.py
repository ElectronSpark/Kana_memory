"""The teaching steps of the course line (讲解与引导) as a service: what a teaching head
becomes, opening a new scope (probe first), and the guide — its checkpoints, its judgment, "seen, go on" and
its end.

step() decides what a teaching head becomes and makes the writes that decision has always made on its way —
the shared introduction passed over, the guide sequence and the guide question frozen before they are shown,
the exposure of an introduction recorded when it is shown — in the order the page always made them, and
answers with a value of course_line.teaching_model. The learner store owns every transaction; this class
keeps nothing between calls.

No Toga, no control components, no app object.
"""
from __future__ import annotations

from copy import deepcopy

from .. import intro_batch
from ..learning_questions import grade_learning_answer
from ..pitch_practice import is_pitch_question
from .teaching_display import GUIDE_EMPTY, PASS_GUIDE, PASS_STEP, SCOPE_OPEN_FAILED
from .teaching_model import (BatchOwns, GuideAnswered, GuideEmpty, GuideFinished, GuideNext, GuideSaveFailed,
                             Guide, GuideBlocked, GuidePaused, GuideSkipped, GuideUnavailable, Introduce,
                             MaterialNotReady, OpenAbility, OpenNewScope, ScopeContinue,
                             ScopeError, ScopeProbe, ScopeTeach, ScopeWait)


class CourseTeaching:
    """The teaching steps over the learner's stores.

    ``learning_store``: the learner store (public methods only); ``store``: the
    study store (the known ids, the material checks); ``enabled_kinds()``: the
    kinds this device can present now — asked each time it is needed, never
    kept; ``fair_new()``: whether new items are shared out fairly;
    ``record_error(area, action, error)``: notes an error for diagnostics.
    """

    def __init__(self, learning_store, store, *, enabled_kinds, fair_new, record_error=None):
        self.learning_store = learning_store
        self.store = store
        self._enabled_kinds = enabled_kinds
        self._fair_new = fair_new
        self.record_error = record_error or (lambda *args: None)

    def step(self, item, keep):
        """What the teaching head ``item`` becomes.

        ``keep(item=...)`` / ``keep(guide=...)`` is called at each moment the line starts to hold another
        lesson object or guide question — after the two checks that stop before anything is held, after each
        write that returns the lesson anew, and before the guide question's kind is tested — so that the
        caller's session holds, at every moment and on every path, what it always held there.
        """
        from ..assessment_policy import teaching_allowed
        if not teaching_allowed(item, store=self.store):
            return MaterialNotReady(item, item.get("instruction_status") == "instruction_missing")
        keep(item=item)
        stage = item.get("stage", "intro")
        familiarity = item.get("checkpoint", {}).get("initial_familiarity")
        enrolled = bool(item.get("introduction_id") and item.get("units"))
        if (enrolled and item.get("instruction_scope") and stage == "intro" and not familiarity
                and self.learning_store.is_batch_route(item["id"])):
            # A later ability of a batch item: no full intro, no probe.
            return OpenAbility(item)
        batch_checkpoint = item.get("checkpoint", {})
        if (enrolled and not item.get("instruction_scope")
                and (stage == "intro" and not familiarity
                     or stage == "guide" and intro_batch.ITEM_KEY in batch_checkpoint)
                and batch_checkpoint.get(intro_batch.ROUTE_KEY) == intro_batch.ROUTE
                and any(entry["content_id"] == item["id"]
                        for entry in (self.learning_store.intro_batch() or {}).get("entries", ()))):
            # A batch item's quiz is never the single-item guide: the open batch owns both.
            return BatchOwns()
        # Probe first: no self-rating page. A scope
        # without a profile is started by the store: a probe question, teaching
        # (this page) or an ordinary first check. A failed probe (route full,
        # diagnostic_state needs_teaching, stage intro again) falls back to the
        # explanation page below, then goes straight to normal formal practice.
        if enrolled and stage == "intro" and not familiarity:
            return OpenNewScope(item)
        # Familiarity belongs to each ability; reopening the same overview does not.
        shared_intro = (enrolled and len(item.get('enrolled_abilities', [])) == 1
            # Exposure in another ability cannot replace this failed check's explanation.
            and (familiarity or {}).get('diagnostic_state') != 'needs_teaching'
            and self.learning_store.has_other_instruction_exposure(item['id'],
                instruction_scope=item.get('instruction_scope'), personal_revision=item.get('personal_revision')))
        checkpoint = item.get('checkpoint', {})
        if (stage == 'intro' and shared_intro
                and not any(k in checkpoint for k in ('guide_question', 'guide_sequence', 'guide_draft', 'guide_answer'))
                and not self.learning_store.prerequisite_status(item['id'], item.get('instruction_scope'))['blocked']):
            self.learning_store.mark_instruction_exposed(item['id'],
                expected_introduction_id=item['introduction_id'], instruction_scope=item.get('instruction_scope'))
            item = self.learning_store.advance_instruction(item['id'], 'bridge', fair_new=self._fair_new(),
                instruction_scope=item.get('instruction_scope'), skip_guide=True,
                expected_introduction_id=item["introduction_id"])
            keep(item=item)
            return GuideSkipped(item)
        if stage == "guide":
            if not enrolled or self.learning_store.prerequisite_status(
                    item["id"], item.get("instruction_scope"))["blocked"]:
                return Introduce(item, familiarity, enrolled)
            # New lessons skip guides, but an existing guide owns its saved work.
            sequence = checkpoint.get("guide_sequence")
            complete = (checkpoint.get("guide_completed_ids") == [q["id"] for q in sequence]
                        if sequence else checkpoint.get("guide_answer") is not None
                        and checkpoint.get("guide_correct") is True)
            if complete:
                item = self.learning_store.advance_instruction(
                    item["id"], "bridge", fair_new=self._fair_new(),
                    instruction_scope=item.get("instruction_scope"),
                    expected_introduction_id=item["introduction_id"])
                keep(item=item)
                return GuideSkipped(item)
            return self._resume_guide(item, keep, shared_intro)
        if enrolled:
            self.learning_store.mark_instruction_exposed(item["id"], expected_introduction_id=item["introduction_id"],
                                                         instruction_scope=item.get("instruction_scope"))
            keep(item=self.learning_store.instruction_item(item["id"], item.get("instruction_scope")))
        return Introduce(item, familiarity, enrolled)

    def _resume_guide(self, item, keep, shared_intro):
        from ..course_planning import known_ids
        from ..learning_questions import KIND_ABILITIES, question_kinds

        checkpoint = item.get("checkpoint", {})
        question = checkpoint.get("guide_question")
        enabled = self._enabled_kinds()
        if not question:
            abilities = item.get("enrolled_abilities") or [unit["ability"] for unit in item["units"]]
            kinds = [kind for kind in question_kinds(item)
                     if kind in enabled and KIND_ABILITIES.get(kind) in abilities]
            if not kinds:
                return GuidePaused()
            # Never attach a saved response to an arbitrary new example.
            if len(kinds) > 1 and (checkpoint.get("guide_draft") or checkpoint.get("guide_answer") is not None):
                return GuideUnavailable(item)
            for kind in kinds:
                question = self.learning_store.guided_question(item, kind)
                if question:
                    break
            if not question:
                return GuideUnavailable(item)
            item = self.checkpoint_guide(item, {"guide_question": question})
            keep(item=item)
            checkpoint = item["checkpoint"]
        keep(guide=question)
        if self.learning_store.content_question_blocked(item, question):
            return GuideBlocked(item)
        if question["kind"] not in enabled:
            return GuidePaused()
        known = {item["id"], *known_ids(self.store.queries)}
        return Guide(item, question, checkpoint, known, shared_intro)

    def open_new_scope(self, item):
        """Probe first: open a scope that has no profile yet.

        The store decides and writes; returns ScopeProbe, ScopeTeach, ScopeWait, ScopeContinue or ScopeError.
        """
        scope = item.get("instruction_scope")
        try:
            opened = self.learning_store.open_new_scope(
                item["id"], instruction_scope=scope,
                expected_introduction_id=item["introduction_id"],
                enabled_kinds=self._enabled_kinds(), fair_new=self._fair_new())
        except (ValueError, KeyError) as exc:
            return ScopeError(SCOPE_OPEN_FAILED + str(exc))
        route = opened["route"]
        if route == "probe":
            head = self.learning_store.probe_head(opened["question_id"])
            if head is not None:
                return ScopeProbe(head)
        elif route in {"teach", "existing"}:
            return ScopeTeach(self.learning_store.instruction_item(item["id"], scope))
        elif route == "wait":
            return ScopeWait(item["id"], scope)
        return ScopeContinue()

    def understanding_unit(self, item):
        """The lesson's unit of understanding as stored (the introduction page asks whether its explanation was
        already practised)."""
        return self.learning_store.get_unit(item['id'], 'understanding')

    def recovery_lesson(self, content_id):
        """Read a saved explanation without advancing its introduction or logging exposure."""
        from ..assessment_policy import teaching_allowed

        item = self.learning_store.get_item(content_id)
        if item and item.get("instruction") and teaching_allowed(item, store=self.store):
            availability = self.learning_store.availability()
            if not availability.refusal(content_id, {"dictionary_only": item.get("dictionary_only") is True}):
                return item
        return None

    def recovery_reference(self, current):
        """Offer the current explanation or the first unfinished course by its saved identity."""
        if current and current.get("stage") in {"intro", "guide", "bridge", "check"}:
            lesson = self.recovery_lesson(current["id"])
            if lesson:
                return lesson["id"], lesson["title"]
        row = self.store.queries.first_unfinished_course()
        lesson = self.recovery_lesson(row["content_id"]) if row else None
        return (lesson["id"], lesson["title"]) if lesson else None

    # --- the page 引导例题暂不可用 ---------------------------------------------------------------------------------

    def bridge_without_guide(self, content_id, instruction_scope):
        """Go on to independent practice without a guide — the ordinary guide -> bridge transition: no
        rating, no review event; independent practice follows after its delay."""
        self.learning_store.advance_instruction(content_id, "bridge", fair_new=self._fair_new(),
                                                instruction_scope=instruction_scope)

    # --- the guide ---------------------------------------------------------------------------------------------------

    def lesson(self, item):
        """The lesson ``item`` as stored now."""
        return self.learning_store.instruction_item(item["id"], item.get("instruction_scope"))

    def start_guide(self, item, *, shown_examples=()):
        """Complete the introduction directly into independent practice without a guided/demonstrated question."""
        options = {}
        if shown_examples and item.get("family") == "grammar":
            from ..example_catalogue import example_identity
            from ..structured_lessons import grammar_intro_examples

            ids = [example_identity(row["example"]) for row in grammar_intro_examples(item)
                   if row.get("example_text_role") == "study" and row["example"] in shown_examples]
            if ids:
                options["state"] = {"shown_example_ids": ids}
        self.learning_store.advance_instruction(
            item["id"], "bridge", fair_new=self._fair_new(),
            instruction_scope=item.get("instruction_scope"), skip_guide=True,
            expected_introduction_id=item["introduction_id"], **options,
        )
        return self.learning_store.instruction_item(item["id"], item.get("instruction_scope"))

    def checkpoint_guide(self, item, state):
        """Save ``state`` (the frozen question with its draft; an open demonstration) into the lesson's guide
        checkpoint, before the page shows the change. The store's refusal is raised."""
        return self.learning_store.advance_instruction(item["id"], "guide", state=state,
                                                       instruction_scope=item.get("instruction_scope"))

    def guide_archive(self, checkpoint):
        """What a replaced guide question looked like before it was replaced (the saved record), or None."""
        from ..learning_replacement import PREFIX
        identity = checkpoint.get('guide_replacement_id')
        return self.store.get_setting(PREFIX + 'guide:' + identity, None) if identity else None

    def answer_guide(self, item, question, answer, draft):
        """Judge and save one answer to the guide question. GuideEmpty: nothing to judge, nothing written;
        GuideSaveFailed: it could not be saved; GuideAnswered: the lesson's guide holds the answer (a right one
        stays in the guide stage, a wrong one is marked failed), with the draft of a pitch or practice question."""
        if question.get("input_mode") == "reorder" and draft and not question.get("bridge_key"):
            from ..word_blocks import reorder_submit_notice
            notice = reorder_submit_notice(question, draft.get("used"), compact=True)
            if notice:
                return GuideEmpty(notice)
        result = grade_learning_answer(question, answer)
        if result.get("status") in {"empty", "invalid"}:
            return GuideEmpty(result.get("message", GUIDE_EMPTY))
        state = {"guide_answer": answer, "guide_correct": result["status"] == "correct",
                 "guide_question": deepcopy(question)}
        if draft is not None and (is_pitch_question(question) or question.get("practice")):
            state["guide_draft"] = deepcopy(draft)
            if question.get("input_mode") == "text":
                state["guide_draft"]["answer"] = answer
        try:
            self.learning_store.advance_instruction(item["id"], "guide" if result["status"] == "correct" else "guide_failed",
                state=state, instruction_scope=item.get("instruction_scope"))
        except Exception as exc:
            self.record_error("learning_guide", "submit", exc)
            return GuideSaveFailed()
        return GuideAnswered(result["status"] == "correct", state.get("guide_draft"))

    def saved_guide_answer(self, item):
        """The answer saved in the lesson's guide (what a pitch guide's remark is drawn from after a restart)."""
        saved = self.learning_store.instruction_item(item["id"], item.get("instruction_scope")) or {}
        return saved.get("checkpoint", {}).get("guide_answer")

    def pass_caption(self, item, question):
        """the caption of "seen, go on" after a recorded wrong answer, or None.

        gates.guide_may_continue decides (breadth first only); the store checks
        again for a replaced guide and for each step of a guided sequence.
        """
        from ..arrangement.rules.gates import guide_may_continue
        if not guide_may_continue(self.learning_store.arrangement_orientation(), answered_wrong=True):
            return None
        saved = self.learning_store.instruction_item(item["id"], item.get("instruction_scope")) or {}
        checkpoint = saved.get("checkpoint", {})
        if (saved.get("stage") != "guide" or checkpoint.get("guide_answer") is None or checkpoint.get("guide_correct") is True
                or (checkpoint.get("guide_question") or {}).get("id") != question.get("id")):
            return None
        sequence = checkpoint.get("guide_sequence") or []
        if sequence and checkpoint.get("guide_index", 0) < len(sequence) - 1:
            return PASS_STEP
        return PASS_GUIDE

    def finish_guide(self, item, question, passed):
        """Go on after the guide question: the next question of a guided sequence (GuideNext), or the end of the
        guide — the lesson moves on ("bridge" for a guide passed after a wrong answer, whose checkpoint keeps
        guide_correct false) and the line goes on (GuideFinished)."""
        saved = self.learning_store.instruction_item(item["id"], item.get("instruction_scope"))
        if saved.get("checkpoint", {}).get("guide_sequence"):
            advanced = self.learning_store.advance_guided_sequence(saved["id"], question_id=question["id"],
                                                                   instruction_scope=item.get("instruction_scope"))
            if not advanced["finished"]:
                return GuideNext(advanced["item"])
        self.learning_store.advance_instruction(item["id"], "bridge" if passed else "guide_correct",
                                                fair_new=self._fair_new(), instruction_scope=item.get("instruction_scope"))
        return GuideFinished()

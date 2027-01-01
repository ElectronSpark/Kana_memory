"""Synthetic course transitions without loading question packs."""
import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.course_line.teaching_model import Guide, GuidePaused, GuideSkipped, GuideUnavailable, Introduce


def teaching_service():
    # Load a private copy so other tests never inherit the stubbed graders.
    spec = importlib.util.find_spec("kanamemory.course_line.teaching")
    module = importlib.util.module_from_spec(spec)
    stubs = {
        "kanamemory.learning_questions": SimpleNamespace(grade_learning_answer=None),
        "kanamemory.pitch_practice": SimpleNamespace(is_pitch_question=None),
    }
    missing = stubs.keys() - sys.modules.keys()
    try:
        for name in missing:
            sys.modules[name] = stubs[name]
        spec.loader.exec_module(module)
    finally:
        for name in missing:
            del sys.modules[name]
    return module.CourseTeaching


class TeachingRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.profile = dict(route="full", diagnostic_state="not_requested")
        self.item = dict(id="sample", stage="intro", introduction_id="second",
                         instruction_scope="reading", enrolled_abilities=["reading"],
                         units=[{"ability": "reading"}], checkpoint={"initial_familiarity": self.profile})
        self.advances = []
        self.exposures = []
        self.store = SimpleNamespace(
            has_other_instruction_exposure=lambda *args, **kwargs: True,
            prerequisite_status=lambda *args: {"blocked": False},
            mark_instruction_exposed=lambda cid, **opts: self.exposures.append((cid, opts)),
            advance_instruction=self.advance,
            content_question_blocked=lambda item, question: False,
            instruction_item=lambda cid, scope: self.item)
        study = SimpleNamespace(queries=SimpleNamespace(instruction_ready_ids=tuple))
        self.service = teaching_service()(self.store, study, enabled_kinds=lambda: ("reading", "choice"),
                                          fair_new=lambda: False)
        self.kinds = []
        modules = {
            "kanamemory.course_planning": SimpleNamespace(known_ids=lambda queries: frozenset()),
            "kanamemory.learning_questions": SimpleNamespace(
                KIND_ABILITIES={"reading": "reading", "choice": "reading"}, question_kinds=lambda item: self.kinds),
        }
        for name, module in modules.items():
            if name in sys.modules:
                self.addCleanup(sys.modules.__setitem__, name, sys.modules[name])
            else:
                self.addCleanup(sys.modules.pop, name, None)
            sys.modules[name] = module

    def advance(self, cid, stage, **opts):
        self.advances.append((cid, stage, opts))
        self.item["checkpoint"].update(opts.get("state", {}))
        self.item["stage"] = stage
        return self.item

    def assert_bridge(self):
        self.assertEqual(self.advances, [("sample", "bridge", dict(
            fair_new=False, instruction_scope="reading", skip_guide=True, expected_introduction_id="second"))])

    def test_failed_check_requires_explanation_even_after_other_ability(self):
        self.profile.update(diagnostic_state="needs_teaching", diagnostic_ability="reading")
        for _ in range(2):
            step = self.service.step(self.item, lambda **kwargs: None)
            self.assertIsInstance(step, Introduce)
            self.assertEqual(step.item["stage"], "intro")
            self.assertFalse(self.advances)
        self.assertEqual(self.exposures[-1], (
            "sample", dict(expected_introduction_id="second", instruction_scope="reading")))
        self.service.start_guide(self.item)
        self.assert_bridge()

    def test_shared_overview_still_skipped_without_failure(self):
        self.assertIsInstance(self.service.step(self.item, lambda **kwargs: None), GuideSkipped)
        self.assert_bridge()

    def test_resumed_guide_after_reteaching_does_not_repeat_explanation(self):
        self.profile.update(diagnostic_state="needs_teaching", diagnostic_ability="reading")
        self.item["stage"] = "guide"
        self.item["checkpoint"]["guide_draft"] = {"answer": "partial"}
        step = self.service.step(self.item, lambda **kwargs: None)
        self.assertIsInstance(step, GuidePaused)
        self.assertEqual(self.item["checkpoint"]["guide_draft"], {"answer": "partial"})
        self.assertFalse(self.exposures)
        self.assertFalse(self.advances)
        self.kinds.append("reading")
        self.store.guided_question = lambda item, kind: None
        self.assertIsInstance(self.service.step(self.item, lambda **kwargs: None), GuideUnavailable)
        self.assertFalse(self.advances)
        self.store.guided_question = lambda item, kind: dict(id="q1", kind=kind)
        for _ in range(2):
            resumed = self.service.step(self.item, lambda **kwargs: None)
            self.assertIsInstance(resumed, Guide)
            self.assertEqual(resumed.checkpoint["guide_draft"], {"answer": "partial"})
            self.assertEqual(resumed.question["id"], "q1")
        self.assertEqual([stage for _, stage, _ in self.advances], ["guide"])
        self.assertFalse(self.exposures)

    def test_resume_current_question_without_replaying_completed_step(self):
        self.profile.update(diagnostic_state="needs_teaching", diagnostic_ability="reading")
        self.item["stage"] = "guide"
        current = dict(id="q2", kind="reading")
        checkpoint = self.item["checkpoint"]
        checkpoint.update(guide_question=current, guide_draft={"answer": "partial"},
                          guide_sequence=[dict(id="q1", kind="reading"), current],
                          guide_index=1, guide_completed_ids=["q1"])
        for verdict in (None, False, True):
            if verdict is not None:
                checkpoint.update(guide_answer="submitted", guide_correct=verdict)
            held = {}
            step = self.service.step(self.item, held.update)
            self.assertIsInstance(step, Guide)
            self.assertEqual(held["guide"], current)
            self.assertEqual(step.question, current)
            self.assertEqual(step.checkpoint["guide_draft"], {"answer": "partial"})
            self.assertFalse(self.exposures)
            self.assertFalse(self.advances)
        checkpoint["guide_completed_ids"].append("q2")
        self.assert_completed_guide()

    def test_ambiguous_draft_is_not_assigned_to_a_new_question(self):
        self.item["stage"] = "guide"
        self.item["checkpoint"]["guide_draft"] = {"answer": "partial"}
        self.kinds.extend(["reading", "choice"])
        self.assertIsInstance(self.service.step(self.item, lambda **kwargs: None), GuideUnavailable)
        self.assertFalse(self.advances)

    def test_incomplete_single_question_stays_in_guide(self):
        self.item["stage"] = "guide"
        checkpoint = self.item["checkpoint"]
        checkpoint.update(guide_question=dict(id="q1", kind="reading"), guide_correct=True)
        self.assertIsInstance(self.service.step(self.item, lambda **kwargs: None), Guide)
        checkpoint.update(guide_answer="wrong", guide_correct=False)
        self.assertIsInstance(self.service.step(self.item, lambda **kwargs: None), Guide)
        self.assertFalse(self.advances)

    def test_completed_single_question_does_not_replay(self):
        self.item["stage"] = "guide"
        self.item["checkpoint"].update(guide_question=dict(id="q1", kind="reading"),
                                       guide_answer="submitted", guide_correct=True)
        self.assert_completed_guide()

    def assert_completed_guide(self):
        self.assertIsInstance(self.service.step(self.item, lambda **kwargs: None), GuideSkipped)
        self.assertFalse(self.exposures)
        self.assertEqual(len(self.advances), 1)
        cid, stage, options = self.advances[0]
        self.assertEqual((cid, stage, options["instruction_scope"]), ("sample", "bridge", "reading"))
        self.assertFalse(options.get("skip_guide"))

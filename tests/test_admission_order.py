"""Synthetic route with an off-route foundation and a shared prerequisite."""
import json
import sqlite3
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.admission.service import AddContentService, OUTSIDE_ROUTE
from kanamemory.study_path import PATH_SETTING, StudyPathService


class AdmissionOrderTests(unittest.TestCase):
    def setUp(self):
        paths = self.paths = StudyPathService.__new__(StudyPathService)
        paths.learning = None
        graph = {"T": ["B"], "U": ["B"], "B": ["A"], "optional": [], "A": []}
        paths.items = {k: dict(id=k, depends_on=v) for k, v in graph.items()}
        paths.learning_entries = {k: k for k in graph}
        paths.entries = {k: dict(id=k, content_id=k, kind="learning", title=k) for k in graph}
        entries = {k: v for k, v in paths.entries.items() if k != "A"}
        section = dict(id="s", entries=list(entries.values()))
        view = SimpleNamespace(entries=entries, sections=[section], by_id={"s": section},
                               entry_sections=dict.fromkeys(entries, "s"))
        paths._route_key = lambda rid: rid
        paths._route_view = lambda rid: view
        paths._states_for = lambda rid: dict.fromkeys(graph, "new")
        paths._closure_by_route = lambda rid, ids: ({}, {})
        paths._routes_state = lambda: {"routes": {}}
        paths._state = lambda: dict(version=1, added_sections=[], reference_read=[],
                                    reserved_entries=["old2", "old1"])
        self.overview = dict(stages=[dict(id="stage", units=[dict(id="unit", sections=[section])])])

    def test_expanded_titles_follow_dependencies_across_route_boundary(self):
        plan = self.paths.preview_entries(["T"], route_id="route")
        service = AddContentService(paths=lambda: self.paths, workload=None, restart=lambda: None)
        session = SimpleNamespace(plan=plan, route_id="route", selection=SimpleNamespace(overview=self.overview))
        self.assertEqual(service.prerequisites(session, open=True).titles, ("A" + OUTSIDE_ROUTE, "B"))
        self.assertEqual(plan["entry_ids"], ["A", "B", "T"])

    def test_preview_enrollment_and_saved_order_agree(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE app_setting (key TEXT PRIMARY KEY, value_json TEXT)")

        def enroll(targets, *, _after_enroll):
            with db:
                _after_enroll(db)
            return [item["id"] for item in targets]

        plan = self.paths._entry_plan(["U", "T"], route_id="route")
        result = self.paths._apply_entry_plan(plan, enroll=enroll, start_learning=False, route_id="route")
        saved = db.execute("SELECT value_json FROM app_setting WHERE key=?", (PATH_SETTING,)).fetchone()
        self.assertEqual(result["added_learning"], ["A", "B", "T", "U"])
        self.assertEqual(plan[0]["entry_ids"], result["added_learning"])
        self.assertEqual(json.loads(saved[0])["reserved_entries"], ["old2", "old1", "A", "B", "T", "U"])

    def test_invalid_or_cyclic_foundation_rejects_whole_plan(self):
        for dependency in ("missing", "T"):
            self.paths.items["A"]["depends_on"] = [dependency]
            with self.subTest(dependency=dependency), self.assertRaises(ValueError):
                self.paths.preview_entries(["T", "optional"], route_id="route")

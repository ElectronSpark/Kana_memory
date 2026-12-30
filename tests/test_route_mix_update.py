"""Synthetic route updates exercise persistence without requiring filesystem links."""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.route_mix import store
from kanamemory.route_mix.params import MixParams
from kanamemory.route_mix.plan import MixPlan, plan_key, tree_digest
from kanamemory.route_mix.service import MainRouteMix


class RouteUpdateTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory(dir=Path(__file__).resolve().parent))
        self.file = store.PlanFile(root)
        sections = [dict(id=s, entries=[dict(id=s, content_id=s, kind="learning")]) for s in "abc"]
        self.tree = dict(stages=[dict(id="stage", units=[dict(id="unit", sections=sections)])])
        self.file.save(self.plan("cab", kinds=("old",)).to_json())
        self.mix = self.reopen()

    def reopen(self):
        return MainRouteMix(self.file.path.parent.parent, params=MixParams(kinds=("new",)),
                            identity=lambda: "synthetic", plan_file=self.file)

    def plan(self, order, *, kinds=("new",), identity="synthetic", summary=None):
        key = plan_key(MixParams(kinds=kinds), tree_digest(self.tree), identity)
        return MixPlan(key, (("stage", tuple((sid, "unit") for sid in order)),), summary or {})

    def order(self, mix):
        return [section["id"] for stage in mix.mixed(self.tree)["stages"]
                for unit in stage["units"] for section in unit["sections"]]

    def update(self, plan):
        with patch.object(self.mix, "compute", return_value=plan):
            return self.mix.prepare(self.tree, {}, {})

    def check_rejected(self, plan):
        self.assertEqual(self.order(self.mix), list("cab"))
        self.assertFalse(self.update(plan))
        self.assertEqual(self.mix.generation, 0)
        for mix in (self.mix, self.reopen()):
            self.assertEqual(self.order(mix), list("cab"))
            self.assertFalse(mix.current_for(self.tree))
        self.assertFalse(self.file.temporary.exists())

    def test_wrong_content_key(self):
        self.check_rejected(self.plan("bca", identity="other"))

    def test_duplicate_section(self):
        self.check_rejected(self.plan("bbc"))

    def test_unreadable_on_reopen(self):
        # A long stage ID fits the in-memory tree but exceeds the stored format.
        long_id = "s" * 1025
        self.tree["stages"].append(dict(id=long_id, units=[]))
        self.file.save(self.plan("cab", kinds=("old",)).to_json())
        plan = self.plan("bca")
        self.check_rejected(MixPlan(plan.key, plan.stages + ((long_id, ()),)))

    def test_size_limit(self):
        with patch.object(store, "MAX_BYTES", self.file.path.stat().st_size + 10):
            self.check_rejected(self.plan("bca", summary={"padding": "x" * 100}))

    def test_replace_failure_and_retry(self):
        with patch.object(store.os, "replace", side_effect=OSError) as replace:
            self.check_rejected(self.plan("bca"))
            replace.assert_called_once()
        self.assertTrue(self.update(self.plan("bca")))
        self.assertIsNone(self.mix.last_error)
        for mix in (self.mix, self.reopen()):
            self.assertEqual(self.order(mix), list("bca"))
            self.assertTrue(mix.current_for(self.tree))

    def test_repeated_reads(self):
        with patch.object(self.file, "load", wraps=self.file.load) as load:
            for _ in range(3):
                self.mix.mixed(self.tree)
                self.mix.current_for(self.tree)
            load.assert_called_once()


    def test_unserializable_summary(self):
        self.check_rejected(self.plan("bca", summary={"invalid": object()}))

    def test_first_plan_remains_available_in_memory_on_io_error(self):
        with patch.object(self.file, "present", return_value=False), \
                patch.object(self.file, "save", side_effect=OSError):
            self.assertTrue(self.update(self.plan("bca")))
        self.assertEqual(self.order(self.mix), list("bca"))
        self.assertEqual(self.mix.last_error, "OSError")

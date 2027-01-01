"""Synthetic course rows only. Compare actual heads at the same service opportunities."""
import json
import sqlite3
import sys
import unittest
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app' / 'src'))
from kanamemory import bridge_dispatch, study_goal
from kanamemory.scheduler_priority import PeerPriority
from kanamemory.teaching_queries import TeachingQueries


NOW = datetime(2026, 12, 24, tzinfo=timezone.utc)


def unit(cid, ability='reading', **values):
    row = dict(unit_id=cid + '-' + ability, content_id=cid, ability=ability,
               question_id='current-' + cid + '-' + ability, review_count=3,
               result_json=None, draft_json=None, instruction_ready=True,
               due_at_utc=(NOW - timedelta(days=1)).isoformat())
    return row | values


def event(cid, rating, ability='reading', **values):
    row = dict(unit_id=cid + '-' + ability, content_id=cid, ability=ability,
               question_id='prior-' + cid, scheduled=1, correct=1, outcome='correct',
               rating=rating, eligible=1, retracted=0, content_revision='v1', revision='v1',
               assisted=0, hinted=0, translated=0, heard=0, kind='vocab_reading',
               occurred_at_utc=(NOW - timedelta(days=8)).isoformat(), finalized=None)
    return row | values


class PriorityTests(unittest.TestCase):
    def setUp(self):
        self.rows = [unit('A'), unit('B')]
        self.goal = study_goal.Goal(frozenset((r['content_id'], r['ability']) for r in self.rows),
                                    new_cards=(set(), set()))
        self.history = []
        self.reports = {}
        self.store = SimpleNamespace(
            teaching_queries=SimpleNamespace(review_window=lambda uids: iter(self.history)),
            queries=SimpleNamespace(reading_reports=lambda sources, now: self.reports))

    def head(self, turn=0, level=1, *, gap=5, window=None, depth=False, ranks=None, boundary=None):
        priority = None if depth else PeerPriority(
            self.store, self.goal, NOW, turn, SimpleNamespace(familiar=level, same_gap=gap))
        tier = lambda row: row.get('tier', 3)
        if window:
            ordered = window.order(self.goal, self.rows, tier,
                                   boundary or (lambda row: ((False, False, False), None)),
                                   self.store.teaching_queries.review_window, NOW, priority=priority)
        else:
            ordered = self.goal.order(self.rows, tier, review_rank=ranks, peers=priority)
        result = list(ordered)
        self.assertCountEqual([id(r) for r in result], [id(r) for r in self.rows])
        return result[0]

    def test_fixed_opportunity_counts_both_paths(self):
        original = [dict(r) for r in self.rows]
        for bridge in (False, True):
            for rating in (3, 4):
                self.history = [event('A', rating), event('B', 2)]
                for level in range(4):
                    with self.subTest(bridge=bridge, rating=rating, level=level):
                        window = bridge_dispatch.Window('limited') if bridge else None
                        selected = [self.head(turn, level, window=window)['content_id'] for turn in range(110)]
                        self.assertEqual(selected.count('A'), 110 - 10 * level * (rating - 2))
                        self.assertNotIn('BBB', ''.join(selected))
        self.assertEqual(original, self.rows)

    def test_only_latest_correct_formal_independent_current_answer(self):
        for changes in (dict(rating=None), dict(rating=1), dict(rating=2), dict(outcome='incorrect'),
                        dict(correct=0), dict(assisted=1), dict(scheduled=0), dict(translated=1),
                        dict(hinted=1), dict(eligible=0), dict(retracted=1), dict(heard=1),
                        dict(content_revision='old'), dict(finalized='bad timestamp'),
                        dict(finalized=(NOW + timedelta(hours=1)).isoformat())):
            with self.subTest(changes=changes):
                self.history = [event('A', 4) | changes, event('A', 4)]
                self.assertEqual(self.head(level=3)['content_id'], 'A')
        self.history = [event('A', 4, kind='vocab_reading_choice')]
        for report in ('guessed', 'unsure'):
            self.reports = {('prior-A', 'A', 'v1'): report}
            self.assertEqual(self.head()['content_id'], 'A')
        self.reports = {('prior-A', 'A', 'old'): 'guessed'}
        self.assertEqual(self.head()['content_id'], 'B')

    def test_no_evidence_depth_off_new_revisit_and_sibling(self):
        self.assertEqual(self.head()['content_id'], 'A')
        self.history = [event('A', 4, 'listening')]
        self.assertEqual(self.head()['content_id'], 'A')
        self.history = [event('A', 4)]
        self.assertEqual(self.head()['content_id'], 'B')
        self.assertEqual(self.head(depth=True)['content_id'], 'A')
        self.assertEqual(self.head(level=0)['content_id'], 'A')
        for group in (*self.goal.new_cards, self.goal.revisits, self.goal.first_units):
            key = ('A', 'reading')
            if isinstance(group, dict):
                group[key] = 'A-reading'
            else:
                group.add(key)
            self.assertEqual(self.head()['content_id'], 'A')
            group.clear()

    def test_no_filter_protected_heads_and_wait_budget(self):
        self.history = [event('A', 4)]
        for changes in (dict(tier=2), dict(draft_json='{"answer":"x"}'), dict(result_json='{}'),
                        dict(instruction_ready=False)):
            self.rows[0] = unit('A', **changes)
            self.assertEqual(self.head()['content_id'], 'A')
        self.rows[0] = unit('A')
        for rank in ((False, 0), (True, -96)):
            self.assertEqual(self.head(ranks=lambda r: rank)['content_id'], 'A')
        w = bridge_dispatch.Window('limited', skipped={('A', 'reading'): 3})
        self.assertEqual(self.head(window=w)['content_id'], 'A')
        self.assertEqual(w.comparison[2], 'wait')
        self.assertEqual(self.head(window=bridge_dispatch.Window('limited'),
                                   boundary=lambda r: ((False, True, False), None))['content_id'], 'A')
        self.history.append(event('B', 4))
        self.assertEqual(self.head()['content_id'], 'A')
        self.rows.pop()
        self.goal.recent = ['A']
        self.assertEqual(self.head()['content_id'], 'A')

    def test_gap_by_content_including_all_recent_and_zero(self):
        self.goal.recent = ['A', 'X', 'Y']
        for window in (None, bridge_dispatch.Window('limited')):
            self.assertEqual(self.head(gap=2, window=window)['content_id'], 'A')
            self.assertEqual(self.head(gap=3, window=window)['content_id'], 'B')
            self.goal.recent = ['B', 'A']
            self.assertEqual(self.head(gap=10, window=window)['content_id'], 'B')
            self.assertEqual(self.head(gap=0, window=window)['content_id'], 'A')
            self.goal.recent = ['A', 'X', 'Y']
        self.goal.first_units = {('A', 'reading'): 'A-reading', ('B', 'reading'): 'B-reading'}
        self.goal.seen.update(('1', '2'))
        self.assertEqual(self.goal.first_checks(same_gap=3), ('B-reading',))
        self.assertIn('A-reading', self.goal.first_checks(same_gap=0))

    def test_gap_on_fresh_peers_does_not_change_short_step_or_revisit(self):
        self.rows = [unit(cid, tier=4, review_count=0) for cid in 'AB']
        self.goal.first_units = {('A', 'reading'): 'A-reading', ('B', 'reading'): 'B-reading'}
        self.goal.recent = ['A']
        for window in (None, bridge_dispatch.Window('limited')):
            self.assertEqual(self.head(gap=5, window=window)['content_id'], 'B')
            self.assertEqual(self.head(gap=0, window=window)['content_id'], 'A')
            self.goal.revisits.add(('A', 'reading'))
            self.assertEqual(self.head(gap=5, window=window)['content_id'], 'A')
            self.goal.revisits.clear()
            self.rows[0]['tier'] = 2
            self.assertEqual(self.head(gap=5, window=window)['content_id'], 'A')
            self.rows[0]['tier'] = 4

    def test_commit_and_restore_window_no_preview_charge(self):
        for i, cid in enumerate('XA123456789'):
            q = dict(id=str(i), target_id=cid, ability='listening')
            self.goal.complete(q)
            self.goal.complete(q)
        self.assertEqual(self.goal.recent, list('A123456789'))
        self.assertEqual(self.head(gap=9)['content_id'], 'A')
        self.assertEqual(self.head(gap=10)['content_id'], 'B')
        self.assertEqual(self.head(gap=10)['content_id'], 'B')
        state = study_goal._pack_goal(self.goal, self.goal.new_cards)
        self.assertEqual(json.loads(state['data'])['recent'], list('A123456789'))
        from kanamemory.practice_round import _NEW_LEDGER
        record = dict(sitting=state, members=[], later=[])
        store = SimpleNamespace(get_setting={_NEW_LEDGER: record}.get)
        app = SimpleNamespace(store=store, study_arrangement=lambda: SimpleNamespace(
            dispatcher=SimpleNamespace(active=lambda: True)))
        self.goal = study_goal._restore_goal(app)
        self.assertEqual(self.goal.recent, list('A123456789'))
        self.assertEqual(self.head(gap=10)['content_id'], 'B')

    def test_live_dispatch_uses_profile_and_preserves_fsrs_and_time_floor(self):
        import test_breadth_recovery as recovery
        from kanamemory import learning_evidence, practice_round, scheduler_profile
        from kanamemory.arrangement.model import Orientation
        from kanamemory.learning_store import FEEDBACK_COOLDOWN_SECONDS
        h = recovery.BreadthRecoveryTests()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.now = NOW - timedelta(days=2)
        h.add('A', 'B')
        # The two invented lessons have no installed source pack. Stub only
        # the catalogue signature; use real submit, finalize and review rows.
        with patch.object(learning_evidence, 'reviewed_question', return_value=True):
            h.grade('A', recovery.GOOD, notify=False)
            h.now += timedelta(hours=1)
            h.grade('B', 2, notify=False)
        h.learning.append_questions([recovery.question(cid, 2) for cid in 'AB'], now=NOW)
        practice_round.restart(h.store)
        targets = frozenset(recovery.slot(cid) for cid in 'AB')
        h.store._study_goal = study_goal.Goal(targets, new_cards=(set(), set()))
        before = [h.learning.get_unit(*key) for key in sorted(targets)]

        def choose(level, gap=0, **probe):
            h.store.set_setting(scheduler_profile.KEY,
                                asdict(scheduler_profile.Rules(familiar=level, same_gap=gap)))
            head = h.learning.current([recovery.KIND], now=NOW, fair_new=True, **probe)
            return head['question']['target_id'], head.get('scheduler_reason')

        for bridge in (None, bridge_dispatch.Window('limited')):
            goal = h.store._study_goal
            goal.window = bridge
            goal.recent = []
            self.assertEqual([choose(n) for n in (0, 1, 1, 0)],
                             [('A', None), ('B', 'familiar'), ('B', 'familiar'), ('A', None)])
            # Displacing an excluded row is not a reason. Neither is being
            # the fallback after the projected winner failed its own gates.
            self.assertEqual(choose(1, only_contents={'B'}), ('B', None))
            self.assertEqual(choose(1, only_contents={'A'}), ('A', None))
            goal.recent = ['A']
            self.assertEqual(choose(0, 1), ('B', 'spaced'))
            self.assertEqual(choose(0, 1, only_contents={'B'}), ('B', None))
            self.assertEqual(choose(0, 1, only_contents={'A'}), ('A', None))
            # A redundant preference alone cannot explain the winner.
            self.assertEqual(choose(1, 1), ('B', None))
            goal.recent = ['B']
            self.assertEqual(choose(0, 1), ('A', None))
            self.assertEqual(choose(0), ('A', None))
        h.store._study_goal.window = None
        # Prevent the primary answer supplying evidence of independence for
        # another direction of the same word, even if gap=0.
        unit_b = h.learning.get_unit(*recovery.slot('B'))
        other = dict(unit_b, due_at_utc=None, probe_due_at_utc=None, ability='reading')
        due = h.learning.effective_question_due(other, {}, now=h.now)
        self.assertEqual(datetime.fromisoformat(due), h.now + timedelta(seconds=FEEDBACK_COOLDOWN_SECONDS))
        h.app.study_arrangement().choose_orientation(Orientation.THOROUGH)
        self.assertEqual(choose(3), ('A', None))
        self.assertEqual([h.learning.get_unit(*key) for key in sorted(targets)], before)
        self.assertEqual(len(h.learning.history()), 2)

    def test_fallback_uses_all_comparable_alternatives_and_explains_actual_pick(self):
        import test_breadth_recovery as recovery
        from kanamemory import learning_evidence, practice_round, scheduler_profile
        h = recovery.BreadthRecoveryTests()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.now = NOW - timedelta(days=6)
        h.add('A','B','C')
        with patch.object(learning_evidence, 'reviewed_question', return_value=True):
            for cid in 'ABC':
                h.grade(cid, recovery.GOOD, notify=False)
                h.now += timedelta(minutes=10)
        h.learning.append_questions([recovery.question(c,2) for c in 'ABC'],now=NOW)
        practice_round.restart(h.store)
        targets = frozenset(recovery.slot(cid) for cid in 'ABC')
        g = h.store._study_goal = study_goal.Goal(targets, new_cards=(set(),set()))
        g.recent = ['A']
        h.store.set_setting(scheduler_profile.KEY,asdict(scheduler_profile.Rules(familiar=0,same_gap=1)))
        def choose(**scope):
            head = h.learning.current([recovery.KIND], now=NOW, fair_new=True, **scope)
            return head['question']['target_id'],head.get('scheduler_reason')
        for name in ('ordinary','limited'):
            g.window = bridge_dispatch.Window('limited') if name=='limited' else None
            with self.subTest(path=name):
                h.store._db.execute("UPDATE learning_question SET not_before_utc=NULL WHERE status='pending'")
                self.assertEqual(choose(),('B','spaced'))
                self.assertEqual(choose(only_contents={'A','C'}),('C','spaced'))
            with self.subTest(path=name, cooling=True):
                h.store._db.execute("UPDATE learning_question SET not_before_utc=? WHERE question_id=?",
                    ((NOW+timedelta(minutes=2)).isoformat(),recovery.question('B',2)['id']))
                self.assertEqual(choose(),('C','spaced'))
                self.assertEqual(choose(only_contents={'A','B'}),('A',None))
                self.assertEqual(choose(only_contents={'B','C'}),('C',None))
        self.assertEqual(len(h.learning.history()),3)

    def test_real_sql_projection_primary_only_newest_wins(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE learning_content(content_id, family, revision);
            CREATE TABLE learning_unit(unit_id, content_id, ability);
            CREATE TABLE learning_event(event_id, question_id, unit_id, role, outcome, assisted,
                                        rating, occurred_at_utc, result_json);
            CREATE TABLE learning_question(question_id, kind, snapshot_json, draft_json);
            CREATE TABLE learning_evidence(event_id, eligible, retracted, content_revision);
            INSERT INTO learning_content VALUES ('A','word','v1');
            INSERT INTO learning_unit VALUES ('A-reading','A','reading');
        """)
        self.store.teaching_queries = TeachingQueries(db)
        for qid, role, outcome, first in [('q1', 'primary', 'correct', 'B'),
                                          ('q2', 'unresolved', 'incorrect', 'B'),
                                          ('q3', 'primary', 'incorrect', 'A')]:
            db.execute("INSERT INTO learning_question VALUES (?,'vocab_reading','{}','{}')", (qid,))
            db.execute("INSERT INTO learning_event VALUES (?,?,'A-reading',?,?,0,4,?,?)",
                       (qid, qid, role, outcome, NOW.isoformat(),
                        json.dumps(dict(scheduled=True, answer=dict(correct=outcome == 'correct')))))
            db.execute("INSERT INTO learning_evidence VALUES (?,1,0,'v1')", ('course:' + qid,))
            writes = db.total_changes
            self.assertEqual(self.head()['content_id'], first)
            self.assertEqual(db.total_changes, writes)


if __name__ == '__main__':
    unittest.main()

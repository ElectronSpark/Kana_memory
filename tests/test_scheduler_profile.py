"""Saved preferences and their real effect on a synthetic course."""
from dataclasses import replace
from datetime import datetime, timedelta
import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import test_breadth_recovery as suite
from kanamemory import scheduler_profile as cfg, scheduler_settings_ui as page, study_goal
from kanamemory.backup.validation import validate_setting
from kanamemory.arrangement import settings
from kanamemory.arrangement.model import Focus, FocusScope, KanaTilt, LineTilt, Unit
from kanamemory.arrangement.services.dispatch import ShareDispatcher


def mounted(parts, widget):
    if parts is widget:
        return True
    children = parts if isinstance(parts, (tuple, list)) else getattr(parts, 'children', ())
    return any(mounted(child, widget) for child in children)


class SchedulerProfileTests(unittest.TestCase):
    def setUp(self):
        h = self.h = suite.BreadthRecoveryTests()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.store = h.store

    def test_presets_import_and_bounds(self):
        for p in cfg.presets().values():
            with self.subTest(mode=p.mode, steps=p.learn):
                self.assertEqual(cfg.decode(cfg.encode(p)), p)
                self.assertIn(p.mode, page.MODES)
        raw = cfg.encode(cfg.Plan())
        for bad in ('[]', '{"rules":1}', 'NaN', raw * 20, raw[:-1]+',"extra":1}',
                    raw.replace('"retention":90', '"retention":45,"retention":90'),
                    raw.replace('"retention":90', '"retention":true'),
                    raw.replace('"familiar":1', '"familiar":9'),
                    raw.replace('"' + cfg.SCHEMA + '"', '"foreign"'),
                    raw.replace('"relearn":[10]', '"relearn":[]')):
            with self.assertRaises(ValueError):
                cfg.decode(bad)
        for key in ('learn', 'relearn'):
            for bad in ([], [3, 3], [0], [True], [1, 2, -5], [2, 1], [1441], list(range(1, 10))):
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    cfg.decode(json.dumps({**json.loads(raw), key: bad}))
        validate_setting(cfg.KEY, json.loads(raw)['rules'])
        with self.assertRaises(ValueError):
            validate_setting(cfg.KEY, dict(same_gap=-1))

    def test_strict_profile_and_backup_envelopes(self):
        from kanamemory import retention_schedule, scheduler_long
        data = json.loads(cfg.encode(cfg.Plan()))
        for change in [dict(format=cfg.LEGACY), dict(maximum_interval=False),
                       dict(course=dict(data['course'], hidden=True)), dict(parameters=None),
                       dict(parameters=[float('nan'), *data['parameters'][1:]]),
                       dict(returning=dict(data['returning'], gap_days=1)),
                       dict(returning=[]), dict(enable_fuzzing=1)]:
            with self.subTest(field=next(iter(change))), self.assertRaises(ValueError):
                cfg.decode(json.dumps({**data, **change}))
        raw = self.store.scheduler.to_dict()
        validate_setting('scheduler', raw)
        for key, bad in [('scheduler',dict(raw, maximum_interval=0)), ('scheduler',dict(raw, enable_fuzzing=1)),
                         ('scheduler',dict(raw, parameters=[False, *raw['parameters'][1:]])),
                         ('scheduler',dict(raw, desired_retention=.65)), ('scheduler',dict(raw,learning_steps=[])),
                         ('scheduler',dict(raw, learning_steps=[600,60])), ('scheduler',dict(raw,relearning_steps=[-30])),
                         (scheduler_long.COURSE_KEY,dict(window=5,days=[1,3,6],tail=0)),
                         (retention_schedule.POLICY,dict(gap_days=14,confirm_hours=24,expiry_days=1))]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_setting(key, bad)

    def test_atomicity_and_stale_page(self):
        store = self.store
        orig = cfg.current(store)
        old = store.scheduler
        self.assertIsNone(store.get_setting(cfg.KEY))
        store._db.execute("CREATE TEMP TRIGGER deny_queue BEFORE INSERT ON app_setting "
                          "WHEN NEW.key='course_queue_v1' BEGIN SELECT RAISE(ABORT, 'injected'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            cfg.apply(store, cfg.presets()['轻量'])
        self.assertIs(old, store.scheduler)
        self.assertEqual(orig, cfg.current(store))
        self.assertEqual(old.to_dict(), store.get_setting("scheduler"))
        store._db.execute("DROP TRIGGER deny_queue")
        cfg.apply(store, cfg.presets()['巩固'])
        with self.assertRaises(ValueError):
            cfg.apply(store, cfg.Plan(), expected=orig)

    def test_actual_interval_retention_and_restore(self):
        h = self.h
        g = h.start('A', 'B', 'C')
        old = h.grade('A', suite.GOOD)
        before = h.learning.get_unit(*suite.slot("A"))['scheduler_state']
        plan = cfg.Plan('breadth','new',94,(2,7,16),(5,15),cfg.Rules(1,2,3,0,2))
        cfg.apply(self.store, plan)
        self.assertEqual(self.store.learning_steps_preset(), 'custom')
        self.assertEqual(self.store.scheduler.desired_retention, .94)
        self.assertEqual(self.store.scheduler.relearning_steps, (timedelta(minutes=5),timedelta(minutes=15)))
        self.assertEqual(before, h.learning.get_unit(*suite.slot('A'))['scheduler_state'])
        restored = h.restart()
        self.assertEqual(restored.sitting_id, g.sitting_id)
        self.assertEqual(restored.revisits, {suite.slot('A')})
        self.assertEqual(len(restored.objectives), 3)
        self.assertEqual(plan,cfg.current(h.store))
        h.learning.append_questions([suite.question("B")], now=h.now)
        event = h.grade('B', suite.GOOD)
        self.assertEqual(datetime.fromisoformat(event['due_at_utc'])-h.now, timedelta(minutes=7))
        self.assertEqual(datetime.fromisoformat(old['due_at_utc'])-h.now, timedelta(minutes=10))
        both = {suite.slot('A'), suite.slot('B')}
        self.assertEqual(cfg.urgent_slots(h.store, both, h.now+timedelta(minutes=8)), set())
        self.assertEqual(cfg.urgent_slots(h.store, both, h.now+timedelta(minutes=16)), {suite.slot('B')})
        h.store.set_learning_steps_preset('standard')
        self.assertEqual(cfg.current(h.store), replace(plan,learn=(1,10)))

    def test_new_group_cap_and_persisted_members(self):
        h = self.h
        cfg.apply(self.store, cfg.Plan("breadth", rules=cfg.Rules(new_limit=2)))
        h.add("A", "B", "C","D")
        study_goal.open_card(h.app, suite.question("D"))
        goal = study_goal.current(h.store)
        self.assertIn(suite.slot("D"), goal.objectives)
        self.assertEqual(len(goal.objectives), 2)
        self.assertEqual(goal.objectives, goal.new_cards[0])
        self.assertEqual(len(goal.new_cards[1]), 2)
        restored = h.restart()
        self.assertEqual(restored.new_cards, goal.new_cards)
        h.learning.append_questions([suite.question("D")], now=h.now)
        h.grade("D", suite.GOOD, notify=False)
        self.assertEqual(h.restart().new_cards, goal.new_cards)

    def test_mixed_decisions_respect_cap_during_a_short_step(self):
        from kanamemory import continue_runtime, practice_round, learning_evidence
        h = self.h
        start=h.now
        with patch.object(learning_evidence, 'reviewed_question', return_value=True):
            h.now=start-timedelta(days=120)
            h.add('O','P')
            for c in ('O','P'):
                h.grade(c,suite.EASY,notify=False)
            h.now=start-timedelta(days=8)
            h.add('A','B')
            h.now=start
            h.learning.append_questions([suite.question(c,2) for c in ('O','P')],now=start)
            practice_round.restart(h.store)
            study_goal.arm(h.app)
            practice_round.begin(h.store)
            cfg.apply(h.store,cfg.Plan("breadth",rules=cfg.Rules(new_limit=1)))
            order=[]
            for n in range(3):
                when=start+timedelta(seconds=5*n)
                step=continue_runtime.decide(h.app,None,None,when,None,None,None,scope=None)
                q=step.selected_current["question"]
                order.append(q["target_id"])
                if n < 2:
                    study_goal.open_card(h.app,q)
                    h.learning.submit(q["id"],"yes",True,now=when)
                    h.learning.finalize(q["id"],suite.GOOD,now=when)
                    study_goal.rated(h.app,q)
            self.assertEqual(len(set(order) & {'A','B'}),1)
            self.assertEqual(set(order) & {'O','P'},{'O','P'})
            self.assertEqual(len(study_goal.current(h.store).revisits),1)

    def test_first_word_reservation_cannot_replace_review_with_next_round(self):
        from kanamemory.continue_runtime import _first_word_check
        h = self.h
        cfg.apply(h.store, cfg.Plan("breadth", rules=cfg.Rules(new_limit=1)))
        h.now -= timedelta(days=120)
        h.add("OLD")
        h.grade("OLD", suite.EASY, notify=False)
        h.now += timedelta(days=112)
        h.add("A", "B", "C")
        h.learning.append_questions([suite.question("OLD",2)], now=h.now)
        h.now += timedelta(days=8)
        study_goal.open_card(h.app, suite.question("A"))
        h.grade("A", suite.GOOD)
        when = h.now + timedelta(seconds=1)
        old = h.learning.current([suite.KIND],now=when,fair_new=True)
        self.assertEqual(old['question']['id'],suite.question('OLD',2)['id'])
        promoted = _first_word_check(h.app, old, when, None, scope=None, skipped=())
        self.assertIsNone((promoted or {}).get('type'))

    def test_waiting_at_new_limit_keeps_later_cards_out_of_real_picks(self):
        from kanamemory.adaptive_word_intake import first_checks
        h = self.h
        cfg.apply(h.store, cfg.Plan("breadth", rules=cfg.Rules(new_limit=1)))
        h.now -= timedelta(days=8)
        h.add("A", "B", "C")
        h.now += timedelta(days=8)
        study_goal.open_card(h.app, suite.question("A"))
        due = datetime.fromisoformat(h.grade("A", suite.GOOD)["due_at_utc"])
        for cold in (False, True):
            goal = h.restart() if cold else study_goal.current(h.store)
            if cold:
                h.learning.append_questions([suite.question("A", 2), suite.question("B"), suite.question("C")], now=h.now)
            else:
                h.learning.append_questions([suite.question("A", 2)], now=h.now)
            self.assertEqual(goal.revisits, {suite.slot("A")})
            self.assertEqual(goal.new_cards[1], {suite.slot("B"),suite.slot("C")})
            ids = tuple(h.learning.get_unit(*suite.slot(c))["unit_id"] for c in ("B","C"))
            self.assertEqual(set(ids), set(first_checks(h.store, h.now+timedelta(seconds=1))))
            for probe in ({}, {"first_checks":ids}, {"teaching_only":True,"include_unassessed":True}):
                with self.subTest(cold=cold, probe=probe):
                    current=h.learning.current([suite.KIND],now=due-timedelta(seconds=1),fair_new=True,**probe)
                    self.assertNotIn((current or {}).get('type'), ('instruction','question'))
            pick=h.learning.current([suite.KIND],now=due,fair_new=True)
            self.assertEqual(pick['question']['id'],suite.question("A",2)['id'])

    def test_preserves_filters_and_no_private_export(self):
        scope = FocusScope.node("study","local-scope")
        self.store.set_setting(settings.FOCUS_KEY, settings.focus_value(Focus(scope=scope,kana=KanaTilt.MORE)))
        self.store.set_setting(settings.LINES_KEY,settings.lines_value(LineTilt.WORDS))
        cfg.apply(self.store,cfg.presets()['轻量'])
        p = self.h.app.study_arrangement().preferences
        self.assertEqual((p.focus().scope,p.focus().kana,p.focus().lines),(scope,KanaTilt.MORE,LineTilt.WORDS))
        self.assertNotIn("local-scope",cfg.encode(cfg.current(self.store)))
        self.assertEqual(p.focus().tilt.value,"new")
        cfg.apply(self.store,cfg.presets()['默认'])
        self.assertEqual(cfg.current(self.store), cfg.Plan())
        self.assertFalse(self.h.app.study_arrangement().dispatcher.active())

    def test_limit_charges_reviews_only(self):
        h=self.h
        h.add("A","B","C")
        for cid in ("A","B"):
            h.grade(cid,4,notify=False)
        goal=study_goal.Goal(frozenset({suite.slot("C")}),first_units={suite.slot("C"):"uid"},
                             new_cards=({suite.slot("C")},set()),seen_order=[suite.question(n)['id'] for n in ('A','B')])
        cfg.apply(self.store,cfg.Plan('breadth',rules=cfg.Rules(old_limit=2)))
        self.assertTrue(cfg.prefer_first(self.store,goal))
        goal.seen_order.append('missing')
        self.assertFalse(cfg.prefer_first(self.store,goal))
        dispatcher=h.app.study_arrangement().dispatcher
        with patch.object(ShareDispatcher,'_tasks',return_value=[SimpleNamespace(unit=Unit.COURSE)]*2):
            self.assertTrue(dispatcher.lesson_turn(h.now))
            cfg.apply(self.store,cfg.Plan("breadth",rules=cfg.Rules(old_limit=3)))
            self.assertFalse(dispatcher.lesson_turn(h.now))

    def test_late_slot_priority_does_not_override_eligibility(self):
        from kanamemory.arrangement.sources.candidates import DispatchCandidates
        h = self.h
        h.start('A','B','C')
        due = datetime.fromisoformat(h.grade('B',suite.GOOD)['due_at_utc'])
        h.now += timedelta(minutes=1)
        h.grade('A',suite.GOOD)
        goal=h.restart()
        h.learning.append_questions([suite.question('A',2),suite.question('B',2)],now=h.now)
        def pick():
            source=DispatchCandidates(h.store,h.learning,pending=None,kana=None,course=None,
                enabled_kinds=[suite.KIND],kana_kinds=(),now=due+timedelta(minutes=2))
            return source.round_revisit(goal.revisits)
        self.assertEqual(pick()['question']['id'],suite.question("B",2)['id'])
        self.assertEqual(pick()['scheduler_reason'],'urgent')
        h.learning.set_suspended("B",suite.ABILITY,True)
        self.assertEqual(pick()['question']['id'],suite.question("A",2)['id'])
        self.assertNotIn("scheduler_reason", pick())

    def open_form(self):
        """Use the actual page callbacks and store even for controls in collapsed groups."""
        import kanamemory
        from kanamemory.presentation import error_message

        actions, warnings = {}, []

        def button(name, action, **kwargs):
            actions[name] = action
            return name

        ui = SimpleNamespace(
            MUTED=None, selection=SimpleNamespace, Pack=SimpleNamespace, button=button,
            row=lambda *items, **kw: items, label=lambda text, **kw: text,
            col=lambda *items, **kw: SimpleNamespace(children=list(items)),
            sync_children=lambda box, items: setattr(box, 'children', list(items)),
            toga=SimpleNamespace(TextInput=lambda **kw: SimpleNamespace(multiline=False, **kw),
                                 MultilineTextInput=lambda **kw: SimpleNamespace(multiline=True, **kw)))
        app = SimpleNamespace(store=self.store, page='scheduler_settings',
                              alert=lambda msg: warnings.append(error_message(msg)))

        def show(**options):
            actions.clear()
            app.parts = page.widgets(app, **options)

        app.show_scheduler_settings = show
        widgets = patch.object(kanamemory, 'ui_components', ui, create=True)
        widgets.start()
        self.addCleanup(widgets.stop)
        show()
        return app, actions, warnings

    @staticmethod
    def fill_slots(fields, group, *values):
        for i in range(8):
            fields[f'{group}_{i + 1}'].value = str(values[i]) if i < len(values) else ''

    def expand_slots(self, app, actions):
        for section, group, label in (('短期间隔', 'learn', '初学'), ('短期间隔', 'relearn', '重学'),
                                      ('课程复习', 'days', '日程')):
            actions[section]()
            for i in range(1, 9):
                entry = app._scheduler_controls[f'{group}_{i}']
                if not mounted(app.parts, entry):
                    actions['＋ 增加' + label]()
                self.assertTrue(mounted(app.parts, entry), (group, i))

    def test_independent_slots_skip_gaps_and_use_all_eight_positions(self):
        app, actions, warnings = self.open_form()
        fields = app._scheduler_controls
        self.assertTrue({'learn', 'relearn', 'days', 'parameters'}.isdisjoint(fields))
        keys = [f'{group}_{i}' for group in ('learn', 'relearn', 'days') for i in range(1, 9)]
        keys += [f'w{i}' for i in range(21)]
        self.assertEqual(len({id(fields[k]) for k in keys}), 45)
        self.assertFalse(any(fields[k].multiline for k in keys))
        self.assertTrue(fields['plan'].multiline)
        self.assertTrue(fields['export'].readonly)

        original = cfg.current(self.store)
        self.expand_slots(app, actions)
        self.fill_slots(fields, 'learn', '', 1, '', 5, '', '', '', 10)
        self.fill_slots(fields, 'relearn', 9, '', 1440)
        self.fill_slots(fields, 'days', '', 1, '', 5, '', 13)
        actions['保存调度设置']()
        self.assertEqual(warnings, [])
        self.assertEqual(cfg.current(self.store), replace(
            original, learn=(1, 5, 10), relearn=(9, 1440), course=replace(original.course, days=(1, 5, 13))))

        full = tuple(range(1, 9))
        self.expand_slots(app, actions)
        for group in ('learn', 'relearn', 'days'):
            self.fill_slots(app._scheduler_controls, group, *full)
        actions['保存调度设置']()
        self.assertEqual(warnings, [])
        self.assertEqual(cfg.current(self.store), replace(
            original, learn=full, relearn=full, course=replace(original.course, days=full)))

    def test_bad_single_slots_are_not_split_sorted_or_silently_dropped(self):
        app, actions, warnings = self.open_form()
        original = cfg.current(self.store)
        changes = self.store._db.total_changes
        fields = app._scheduler_controls
        self.expand_slots(app, actions)
        for group, values in (
                ('learn', ()), ('relearn', ()), ('learn', (3, '', 3)),
                ('learn', ('true',)), ('relearn', (1, 2, -5)), ('learn', (0,)),
                ('relearn', (2, '', 1)), ('learn', (1441,)), ('learn', (',1',)),
                ('learn', ('1， 5,10',)), ('relearn', ('1,10',)), ('days', ('2，5,9',)),
                ('days', (1, '', 1)), ('days', (4, '', 2)), ('days', (14,))):
            with self.subTest(group=group, values=values):
                self.fill_slots(fields, group, *values)
                actions['学习安排']()
                warnings.clear()
                actions['保存调度设置']()
                self.assertEqual(len(warnings), 1)
                self.assertIs(fields, app._scheduler_controls)
                self.assertTrue(mounted(app.parts, fields[group + '_1']))
                self.assertEqual(self.store._db.total_changes, changes)
                self.assertEqual(cfg.current(self.store), original)
                saved = original.course.days if group == 'days' else getattr(original, group)
                self.fill_slots(fields, group, *saved)

    def test_bad_single_coefficient_blocks_preview_and_save_without_losing_edits(self):
        app, actions, warnings = self.open_form()
        original = cfg.current(self.store)
        fields = app._scheduler_controls
        fields['retention'].value = '82'
        changes = self.store._db.total_changes
        for key, bad in (('w0', ''), ('w3', '1,2'), ('w17', '0.1，0.2'), ('w7', 'NaN'),
                         ('w4', '0.99'), ('w12', '0.251'), ('w20', '0.099'), ('w20', 'Infinity')):
            with self.subTest(key=key, bad=bad):
                old = fields[key].value
                fields[key].value = bad
                for action in ('试算长期复习间隔', '保存调度设置'):
                    actions['长期调度']()
                    self.assertFalse(mounted(app.parts, fields[key]))
                    warnings.clear()
                    actions[action]()
                    self.assertEqual(len(warnings), 1)
                    self.assertIn(key, warnings[0])
                    self.assertTrue(mounted(app.parts, fields[key]))
                    self.assertEqual(self.store._db.total_changes, changes)
                    self.assertEqual(cfg.current(self.store), original)
                    self.assertEqual(app._scheduler_controls[key].value, bad)
                    self.assertEqual(app._scheduler_controls['retention'].value, '82')
                fields[key].value = old

    def test_parameter_reset_changes_only_draft_and_can_recover_invalid_input(self):
        app, actions, warnings = self.open_form()
        original = cfg.current(self.store)
        # Give every index a distinct in-range value so a swapped pair is detectable.
        weights = tuple(float(f"{int(i in (4, 16))}.{1200 + i}") for i in range(21))
        custom = replace(cfg.presets()['轻量'], parameters=weights)
        app._scheduler_controls['plan'].value = cfg.encode(custom)
        actions['预览导入方案']()
        self.assertEqual(cfg.current(self.store), original)
        self.assertEqual(cfg.decode(app._scheduler_controls['export'].value), original)
        self.assertEqual(tuple(float(app._scheduler_controls[f'w{i}'].value) for i in range(21)), weights)
        stale_reset = actions['仅重置模型系数']
        actions['保存调度设置']()
        self.assertEqual(cfg.current(self.store), custom)

        fields = app._scheduler_controls
        self.expand_slots(app, actions)
        fields['learn_8'].value = '130'
        fields['days_8'].value = '12'
        fields['retention'].value = '8'   # Unfinished and unrelated to coefficient reset.
        fields['plan'].value = cfg.encode(original)
        fields['w4'].value = ''
        actions['模型参数']()
        changes = self.store._db.total_changes
        stale_reset()
        self.assertEqual(fields['w4'].value, '')
        actions['仅重置模型系数']()
        fields = app._scheduler_controls
        self.assertEqual(tuple(float(fields[f'w{i}'].value) for i in range(21)), cfg.Plan().parameters)
        self.assertEqual(fields['retention'].value, '8')
        self.assertEqual(fields['plan'].value, cfg.encode(original))
        self.assertEqual(cfg.decode(fields['export'].value), custom)
        self.assertEqual(self.store._db.total_changes, changes)
        self.assertEqual(cfg.current(self.store), custom)
        fields['retention'].value = '88'
        actions['保存调度设置']()
        self.assertEqual(cfg.current(self.store), replace(
            custom, parameters=cfg.Plan().parameters, retention=88, learn=(1, 10, 130),
            course=replace(custom.course, days=(1, 3, 6, 10, 12))))

    def test_settings_form_preview_save_reset_and_stale_event(self):
        app, actions, warnings = self.open_form()
        original = cfg.current(self.store)
        stale = actions['保存调度设置']
        actions['轻量']()
        self.assertEqual(original, cfg.current(self.store))
        actions['保存调度设置']()
        self.assertEqual(cfg.current(self.store), cfg.presets()['轻量'])
        stale()
        self.assertEqual(cfg.current(self.store), cfg.presets()['轻量'])
        fields = app._scheduler_controls
        fields['retention'].value = '500'
        actions['保存调度设置']()
        self.assertEqual(len(warnings), 1)
        self.assertEqual(cfg.current(self.store), cfg.presets()['轻量'])
        fields['plan'].value = cfg.encode(cfg.presets()['巩固'])
        actions['预览导入方案']()
        self.assertEqual(cfg.current(self.store), cfg.presets()['轻量'])
        actions['保存调度设置']()
        self.assertEqual(cfg.current(self.store), cfg.presets()['巩固'])
        actions['恢复默认值']()
        self.assertEqual(cfg.current(self.store), cfg.presets()['巩固'])
        actions['保存调度设置']()
        self.assertEqual(cfg.current(self.store), cfg.Plan())
        fields = app._scheduler_controls
        self.assertEqual(fields['maximum_interval'].value, '36500')
        params = list(cfg.Plan().parameters)
        params[3] = 14.
        for field, value in dict(maximum_interval='3', enable_fuzzing=page.SPREAD[True],
                                 w3='14', window='12', tail='0', gap_days='15',
                                 confirm_hours='9', expiry_days='4').items():
            fields[field].value = value
        self.fill_slots(fields, 'days', 2, 5, 9)
        changes = self.store._db.total_changes
        with patch("fsrs.scheduler.random", side_effect=AssertionError("unexpected random draw")):
            actions['试算长期复习间隔']()
        self.assertEqual(self.store._db.total_changes, changes)
        self.assertIn('8 → 3 天', warnings[-1])
        self.assertIn('记住了', warnings[-1])
        self.assertIn('未保存', warnings[-1])
        actions['保存调度设置']()
        plan = cfg.Plan(maximum_interval=3, enable_fuzzing=True, parameters=tuple(params),
                        course=cfg.CourseDays(12, (2, 5, 9), 0), returning=cfg.ReturnPolicy(15, 9, 4))
        self.assertEqual(cfg.current(self.store), plan)
        self.assertIn('最长 3 天', page.label_for(plan))
        exported = app._scheduler_controls['export']
        actions['方案管理']()
        self.assertFalse(mounted(app.parts, exported))
        actions['显示或收起方案文本']()
        self.assertTrue(mounted(app.parts, exported))
        self.assertTrue(exported.readonly)
        self.assertEqual(cfg.decode(exported.value), plan)
        actions['显示或收起方案文本']()
        self.assertFalse(mounted(app.parts, exported))
        old = json.loads(cfg.encode(cfg.presets()['轻量']))
        legacy = dict(format='KM-scheduler-1', **{k: old[k] for k in cfg.LEGACY_FIELDS})
        # Old plans inherit the saved long-term settings, not an unsaved draft.
        app._scheduler_controls['w3'].value = '22'
        app._scheduler_controls['plan'].value = json.dumps(legacy)
        actions['预览导入方案']()
        self.assertEqual(cfg.current(self.store), plan)
        self.assertEqual(float(app._scheduler_controls['w3'].value), params[3])
        actions['保存调度设置']()
        self.assertEqual(cfg.current(self.store), replace(cfg.presets()['轻量'], maximum_interval=3,
                         parameters=tuple(params), enable_fuzzing=True, course=plan.course, returning=plan.returning))
        actions['仅重置模型系数']()
        self.fill_slots(app._scheduler_controls, 'days')
        actions['保存调度设置']()
        self.h.restart()
        self.assertEqual(cfg.current(self.h.store).parameters, cfg.Plan().parameters)
        self.assertEqual(cfg.current(self.h.store).course, cfg.CourseDays(12, (), 0))

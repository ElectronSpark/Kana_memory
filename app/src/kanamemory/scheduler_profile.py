"""Study preferences, independent of content, answers and existing FSRS card history."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import json

from .arrangement import settings
from .arrangement.model import Orientation, Tilt
from . import retention_schedule
from . import scheduler_long as long
from .scheduler_long import CourseDays, ReturnPolicy, course_days

KEY = 'course_queue_v1'
SCHEMA = 'KM-scheduler-2'
LEGACY = 'KM-scheduler-1'
LEGACY_FIELDS = {'mode', 'tilt', 'retention', 'learn', 'relearn', 'rules'}
# Bounds are on preference values, not limits on the number of attempts per item.
BOUNDS = dict(new_limit=(0, 100), old_limit=(0, 20), familiar=(0, 3),
              same_gap=(0, 10), revisit_minutes=(0, 60))


@dataclass(frozen=True)
class Rules:
    new_limit: int = 0
    old_limit: int = 0
    familiar: int = 1
    same_gap: int = 5
    revisit_minutes: int = 0


@dataclass(frozen=True)
class Plan:
    mode: str = "thorough"
    tilt: str = "even"
    retention: int = 90
    learn: tuple = (1, 10, 30, 120)
    relearn: tuple = (10,)
    rules: Rules = Rules()
    maximum_interval: int = long.MAX_INTERVAL
    enable_fuzzing: bool = False
    parameters: tuple = long.DEFAULT_PARAMETERS
    course: CourseDays = CourseDays()
    returning: ReturnPolicy = ReturnPolicy()


def presets():
    return {
        '轻量': Plan('breadth', 'new', 85, (1, 10), (10,), Rules(6, 3, 2, 4, 0)),
        '均衡': Plan('breadth', 'even', 90, (1, 10, 30), (10,), Rules(12, 4, 1, 5, 0)),
        '巩固': Plan('breadth', 'review', 93, rules=Rules(8, 6, 1, 5, 0)),
        '默认': Plan(),
    }


def validate_rules(raw):
    if type(raw) is not dict or set(raw) != set(BOUNDS):
        raise ValueError("调度选项字段不完整或不受支持")
    for key, (lo, hi) in BOUNDS.items():
        v = raw[key]
        if type(v) is not int or not lo <= v <= hi:
            raise ValueError("调度选项超出范围，请检查各项数字")
    return Rules(**raw)


def read(store):
    """Fast path used by dispatch. Old backups do not have this key."""
    if not callable(getattr(store, 'get_setting', None)):
        return Rules()
    raw = store.get_setting(KEY, None)
    return Rules() if raw is None else validate_rules(raw)


def steps(values):
    if (type(values) not in (list, tuple) or not 1 <= len(values) <= 8
            or any(type(n) is not int or not 1 <= n <= 1440 for n in values)
            or sorted(set(values)) != list(values)):
        raise ValueError("请按递增顺序填写 1 至 8 个间隔，每个为 1 至 1440 分钟的整数")
    return tuple(values)


def validate(plan):
    if not isinstance(plan, Plan) or not isinstance(plan.rules, Rules):
        raise ValueError("调度方案结构不正确")
    if plan.mode not in tuple(i.value for i in Orientation) or plan.tilt not in tuple(i.value for i in Tilt):
        raise ValueError("学习方式或新旧权重不正确")
    if type(plan.retention) is not int or not 70 <= plan.retention <= 99:
        raise ValueError("目标保持率请填写 70 至 99 的整数")
    validate_rules(asdict(plan.rules))
    if not isinstance(plan.course, CourseDays) or not isinstance(plan.returning, ReturnPolicy):
        raise ValueError("长期调度参数结构不正确")
    return replace(plan, learn=steps(plan.learn), relearn=steps(plan.relearn),
                   parameters=long.checked_fsrs(plan.maximum_interval, plan.enable_fuzzing, plan.parameters),
                   course=long.checked_course(asdict(plan.course)),
                   returning=long.checked_return(asdict(plan.returning)))


def current(store):
    scheduler = store.scheduler
    def minutes(values):
        return tuple(int(s.total_seconds() // 60) for s in values)
    return Plan(settings.orientation_of(store.get_setting(settings.ORIENTATION_KEY)).value,
                settings.focus_of(store.get_setting(settings.FOCUS_KEY)).tilt.value,
                round(100 * scheduler.desired_retention),
                minutes(scheduler.learning_steps), minutes(scheduler.relearning_steps), read(store),
                scheduler.maximum_interval, scheduler.enable_fuzzing, tuple(scheduler.parameters),
                course_days(store), ReturnPolicy(**retention_schedule.policy(store)))


def encode(plan):
    """Portable parameters only, never individual card state, scope, answers or identity."""
    return json.dumps(dict(format=SCHEMA, **asdict(validate(plan))), separators=(',', ':'), allow_nan=False)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("方案中有重复字段")
    return obj


def decode(text, *, base=None):
    try:
        if not isinstance(text, str) or len(text) > 2048:
            raise ValueError
        data = json.loads(text, object_pairs_hook=_unique)
        if type(data) is not dict:
            raise ValueError
        version = data.pop('format', None)
        if version == LEGACY and set(data) == LEGACY_FIELDS:
            # A 1.0.55 plan never specified these fields. Retain the reader's local settings.
            data['rules'] = validate_rules(data['rules'])
            return validate(replace(base if base is not None else Plan(), **data))
        if version != SCHEMA or set(data) != set(Plan.__dataclass_fields__):
            raise ValueError
        data['course'] = long.checked_course(data['course'])
        data['returning'] = long.checked_return(data['returning'])
        data['rules'] = validate_rules(data['rules'])
        return validate(Plan(**data))
    except (TypeError, RecursionError, ValueError) as exc:
        raise ValueError("调度方案无效，请完整复制本版导出的方案并检查参数范围") from exc


def make_scheduler(plan):
    from datetime import timedelta
    from fsrs import Scheduler
    return Scheduler(parameters=plan.parameters, desired_retention=plan.retention / 100,
                     maximum_interval=plan.maximum_interval, enable_fuzzing=plan.enable_fuzzing,
                     learning_steps=tuple(timedelta(minutes=n) for n in plan.learn),
                     relearning_steps=tuple(timedelta(minutes=n) for n in plan.relearn))


def examples(plan):
    """Compute sample ratings with FSRS without randomness or access to the learner database."""
    from datetime import datetime, timedelta, timezone
    from fsrs import Card, Rating, State
    scheduler = make_scheduler(replace(validate(plan), enable_fuzzing=False))
    now = datetime(2026, 1, 31, tzinfo=timezone.utc)
    new = Card(card_id=1, due=now)
    review = Card(card_id=2, state=State.Review, stability=30, difficulty=5, due=now,
                  last_review=now - timedelta(days=30))
    def interval(card, rating):
        updated, _ = scheduler.review_card(card, rating, review_datetime=now)
        return (updated.due - now).days
    return interval(new, Rating.Easy), interval(review, Rating.Good)


def apply(store, plan, *, expected=None):
    """Validate everything before one transaction, then publish the live scheduler."""
    from .domain import LEARNING_STEPS_BY_PRESET, LEARNING_STEPS_PRESET_SETTING
    plan = validate(plan)
    old = current(store)
    if expected is not None and expected != old:
        raise ValueError("调度设置已改变，请重新进入此页")
    learning = [n * 60 for n in plan.learn]
    scheduler = make_scheduler(plan)
    code = next((k for k, s in LEARNING_STEPS_BY_PRESET.items() if s == tuple(learning)), 'custom')
    related = {KEY: asdict(plan.rules), LEARNING_STEPS_PRESET_SETTING: code}
    related.update(long.related(plan.course, plan.returning))
    if old.mode != plan.mode:
        related[settings.ORIENTATION_KEY] = settings.orientation_value(Orientation(plan.mode))
    if old.tilt != plan.tilt:
        focus = settings.focus_of(store.get_setting(settings.FOCUS_KEY))
        related[settings.FOCUS_KEY] = settings.focus_value(replace(focus, tilt=Tilt(plan.tilt)))
    store.set_setting("scheduler", scheduler.to_dict(), _allow_reserved=True, related=related)
    store.scheduler = scheduler
    if (old.mode, old.tilt) != (plan.mode, plan.tilt):
        from .practice_round import restart
        restart(store, lane="main")
    return plan


def limit_new(store, groups, ordered, started):
    """Freeze the active group once. Never split an answer that already exists."""
    limit = read(store).new_limit
    members, later = groups
    if not limit or len(members) <= limit:
        return groups
    chosen = set(started) & members
    for key in ordered:
        if len(chosen) >= limit:
            break
        if key in members:
            chosen.add(key)
    active = frozenset(chosen)
    return active, later | (members - active)


def prefer_first(store, goal):
    """Charge only valid old reviews actually submitted during this sitting."""
    if not goal.first_units or goal.review_only or goal.new_cards is None:
        return False
    limit = read(store).old_limit
    if not limit or len(goal.seen_order) < limit:
        return False
    ids = goal.seen_order[-limit:]
    rows = store._db.execute(
        "SELECT u.content_id,u.ability FROM learning_event e JOIN learning_unit u USING(unit_id) "
        "WHERE e.rating IS NOT NULL AND e.role='primary' AND e.question_id IN (" +
        ','.join('?' for _ in ids) + ')', tuple(ids)).fetchall()
    return len(rows) == limit and not any((r[0], r[1]) in goal.first_units for r in rows)


def urgent_slots(store, pending, now):
    """Highlight late steps among siblings. Only the normal selector can admit them."""
    from datetime import datetime, timedelta
    if len(pending) < 2 or not hasattr(store, '_db'):
        return frozenset()
    threshold = now - timedelta(minutes=read(store).revisit_minutes)
    found = []
    slots = list(pending)
    for start in range(0, len(slots), 200):
        batch = slots[start:start + 200]
        times = store._db.execute(
            "SELECT content_id,ability,due_at_utc FROM learning_unit "
            "WHERE (content_id,ability) IN (" + ','.join('(?,?)' for _ in batch) +
            ") AND due_at_utc IS NOT NULL", tuple(x for entry in batch for x in entry))
        for cid, ability, value in times:
            due = datetime.fromisoformat(value)
            if due <= threshold:
                found.append((due, (cid, ability)))
    if not found:
        return frozenset()
    oldest = min(row[0] for row in found)
    return frozenset(slot for due, slot in found if due == oldest)

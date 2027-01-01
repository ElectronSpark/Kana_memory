"""Day-based course preferences and the actual FSRS-6 configuration, without card state."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite

from fsrs.scheduler import DEFAULT_PARAMETERS, LOWER_BOUNDS_PARAMETERS, UPPER_BOUNDS_PARAMETERS

from . import retention_schedule

COURSE_KEY = 'course_review_days_v1'
MAX_INTERVAL = 36500


@dataclass(frozen=True)
class CourseDays:
    window: int = 14
    days: tuple = (1, 3, 6, 10)
    tail: int = 3


@dataclass(frozen=True)
class ReturnPolicy:
    gap_days: int = retention_schedule.DEFAULT['gap_days']
    confirm_hours: int = retention_schedule.DEFAULT['confirm_hours']
    expiry_days: int = retention_schedule.DEFAULT['expiry_days']


def checked_course(raw):
    if type(raw) is not dict or set(raw) != set(CourseDays.__dataclass_fields__):
        raise ValueError('课程复习日程字段不完整或不受支持')
    window, days, tail = raw['window'], raw['days'], raw['tail']
    if type(window) is not int or not 0 <= window <= 365:
        raise ValueError('近期窗口请填写 0 至 365 的整数天数')
    if (type(days) not in (tuple, list) or len(days) > 8
            or any(type(n) is not int or not 1 <= n < (window or 365) for n in days)
            or list(days) != sorted(set(days))):
        raise ValueError('复习日程请留空或填写最多 8 个递增正整数，每项小于窗口天数。关闭时可保留原日程。')
    if type(tail) is not int or not 0 <= tail <= 365:
        raise ValueError('末段阈值请填写 0 至 365 的整数天数')
    return CourseDays(window, tuple(days), tail)


def course_days(store):
    get = getattr(store, 'get_setting', None)
    raw = get(COURSE_KEY, None) if callable(get) else None
    return CourseDays() if raw is None else checked_course(raw)


def checked_return(raw):
    try:
        return ReturnPolicy(**retention_schedule.validate_policy(raw))
    except ValueError as exc:
        raise ValueError('复学间隔应为 7 至 365 天，确认等待为 1 至 168 小时，有效期为 1 至 30 天且须长于等待时间') from exc


def checked_parameters(values):
    if type(values) not in (tuple, list) or len(values) != len(DEFAULT_PARAMETERS):
        raise ValueError(f'FSRS 需要 {len(DEFAULT_PARAMETERS)} 个参数。请检查是否缺项或多项。')
    result = []
    for i, (v, lo, hi) in enumerate(zip(values, LOWER_BOUNDS_PARAMETERS, UPPER_BOUNDS_PARAMETERS)):
        if type(v) not in (int, float) or not lo <= v <= hi or not isfinite(v):
            raise ValueError(f'FSRS 第 {i+1} 项（w{i}）应在 {lo:g} 至 {hi:g} 之间')
        result.append(float(v))
    return tuple(result)


def checked_fsrs(maximum_interval, enable_fuzzing, parameters):
    if type(maximum_interval) is not int or not 1 <= maximum_interval <= MAX_INTERVAL:
        raise ValueError(f'最长间隔请填写 1 至 {MAX_INTERVAL} 的整数天数')
    if type(enable_fuzzing) is not bool:
        raise ValueError('请确认是否分散复习日期')
    return checked_parameters(parameters)


def validate_backup_scheduler(raw):
    # The library constructor itself accepts e.g. True, 0 or 1.5 as an interval.
    if not isinstance(raw, dict):
        raise ValueError('备份中的复习算法设置不正确')
    checked_fsrs(raw.get('maximum_interval'), raw.get('enable_fuzzing'), raw.get('parameters'))
    retention = raw.get('desired_retention')
    if (type(retention) not in (float, int) or not .70 <= retention <= .99
            or round(retention * 100) / 100 != retention):
        raise ValueError('备份中的目标保持率不正确')
    for key in ('learning_steps', 'relearning_steps'):
        values = raw.get(key)
        if (type(values) not in (list, tuple) or not 1 <= len(values) <= 8
                or any(type(s) not in (int, float) or not 60 <= s <= 86400 or s % 60 for s in values)
                or sorted(set(values)) != list(values)):
            raise ValueError('备份中的学习步骤须为 1 至 8 个递增的整分钟间隔，每项不超过 1440 分钟')


def related(course, returning):
    return {COURSE_KEY: asdict(course), retention_schedule.POLICY: asdict(returning)}

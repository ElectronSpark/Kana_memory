"""Reviewed Japanese readings by unit. Never strip a counter to guess a reading."""
from dataclasses import dataclass

GROUPS = {"number": "数字", "calendar": "月份与日期", "clock": "时刻与分钟",
          "length": "时长", "people": "人数", "age": "年龄", "objects": "计件", "sound": "助数词音变"}
# Group is part of the prompt. In particular, 1日 is not a sufficient cue.
UNITS = {
    "number": ("number", "", "数字"),
    "month": ("calendar", "月", "月份"), "date": ("calendar", "日", "日期"),
    "hour": ("clock", "時", "整点"), "minute": ("clock", "分", "分钟"),
    "time": ("clock", "", "时刻"),
    "hours": ("length", "時間", "时长"), "days": ("length", "日", "天数"),
    "weeks": ("length", "週間", "时长"), "months": ("length", "か月", "时长"),
    "years": ("length", "年", "年数"),
    "people": ("people", "人", "人数"), "age": ("age", "歳", "年龄"),
    "native": ("objects", "つ", "和语计数"),
    "piece": ("objects", "個", "个数"), "sheet": ("objects", "枚", "薄片"),
    "volume": ("objects", "冊", "书册"), "machine": ("objects", "台", "机器"),
    "long": ("sound", "本", "细长物"), "animal": ("sound", "匹", "小动物"),
    "cup": ("sound", "杯", "杯数"), "floor": ("sound", "階", "楼层"),
    "times": ("sound", "回", "次数"),
}


@dataclass(frozen=True)
class Quantity:
    unit: str
    value: int
    readings: tuple[str, ...]

    @property
    def group(self):
        return UNITS[self.unit][0]

    @property
    def written(self):
        if self.unit == "time":
            return f"{self.value // 100}時{self.value % 100}分"
        if self.unit == "native" and self.value == 10:
            return "10"
        return str(self.value) + UNITS[self.unit][1]


_DIGITS = "ぜろ いち に さん よん ご ろく なな はち きゅう".split()
_DAY = "ついたち ふつか みっか よっか いつか むいか なのか ようか ここのか とおか".split()
_DATES = {**dict(enumerate(_DAY, 1)), 14: "じゅうよっか", 20: "はつか", 24: "にじゅうよっか"}


def _small(n):
    tens, ones = divmod(n, 10)
    prefix = (_DIGITS[tens] if tens > 1 else "") + ("じゅう" if tens else "")
    return prefix + (_DIGITS[ones] if ones or not tens else "")


def _number(n):
    if n < 100:
        yield _small(n)
        if n in (0, 4, 7, 9):
            yield {0: "れい", 4: "し", 7: "しち", 9: "く"}[n]
        elif n > 10 and n % 10 in (4, 7, 9):
            yield _small(n - n % 10) + {4: "し", 7: "しち", 9: "く"}[n % 10]
        return
    if n == 10000:
        yield "いちまん"
        return
    base = 1000 if n >= 1000 else 100
    k = n // base
    sound = {300: "さんびゃく", 600: "ろっぴゃく", 800: "はっぴゃく",
             3000: "さんぜん", 8000: "はっせん"}
    yield sound.get(n, ("" if k == 1 else _DIGITS[k]) + ("せん" if base == 1000 else "ひゃく"))
    if n == 1000:
        yield "いっせん"


def _hours(n):
    yield {4: "よ", 7: "しち", 9: "く"}.get(n, _small(n)) + "じ"
    if n == 7:
        yield "ななじ"


def _minutes(n):
    tens, last = divmod(n, 10)
    if not last:
        head = _DIGITS[tens] if tens > 1 else ""
        return (head + "じゅっぷん", head + "じっぷん")
    special = {1: ("いっぷん",), 3: ("さんぷん",), 4: ("よんぷん",), 6: ("ろっぷん",),
               8: ("はっぷん", "はちふん")}
    prefix = _small(n - last) if tens else ""
    return tuple(prefix + s for s in special.get(last, (_DIGITS[last] + "ふん",)))


def _calendar():
    for n in range(1, 13):
        month = {4: "し", 7: "しち", 9: "く"}.get(n, _small(n)) + "がつ"
        yield Quantity("month", n, (month,))
    for n in range(1, 32):
        day = _DATES.get(n, {17: "じゅうしち", 19: "じゅうく", 27: "にじゅうしち",
                             29: "にじゅうく"}.get(n, _small(n)) + "にち")
        readings = (day,)
        if n == 7:
            readings += ("なぬか",)
        elif n in (17, 27):
            readings += (_small(n) + "にち",)
        yield Quantity("date", n, readings)
        if n <= 10:
            yield Quantity("days", n, ("いちにち",) if n == 1 else readings)


def _clock():
    for n in range(1, 13):
        hours = tuple(_hours(n))
        yield Quantity("hour", n, hours)
        yield Quantity("hours", n, tuple(s + "かん" for s in hours))
        for minute in (5, 8, 15, 30, 45):
            endings = _minutes(minute) + (("はん",) if minute == 30 else ())
            yield Quantity("time", n * 100 + minute, tuple(h + m for h in hours for m in endings))
    for n in range(1, 61):
        yield Quantity("minute", n, _minutes(n))


def _age(n):
    if n == 20:
        yield "はたち"
    last = n % 10
    if not last:
        head = _small(n // 10) if n > 10 else ""
        yield head + "じゅっさい"
        yield head + "じっさい"
    elif last in (1, 8):
        yield (_small(n - last) if n >= 10 else "") + ("いっさい" if last == 1 else "はっさい")
    else:
        yield _small(n) + "さい"


def _people(n):
    if n <= 2:
        return ("ひとり" if n == 1 else "ふたり",)
    if n % 10 == 4:
        return ((_small(n - 4) if n > 4 else "") + "よにん",)
    ordinary = _small(n) + "にん"
    if n % 10 == 7:
        return (ordinary, (_small(n - 7) if n > 7 else "") + "しちにん")
    return (ordinary,)


# Explicit exceptional rows. A slash separates interchangeable readings of one value.
_COUNTERS = {
    "years": ("ねん", {4: "よねん", 7: "しちねん/ななねん"}),
    "weeks": ("しゅうかん", {1: "いっしゅうかん", 8: "はっしゅうかん", 10: "じゅっしゅうかん/じっしゅうかん"}),
    "months": ("かげつ", {1: "いっかげつ", 6: "ろっかげつ", 8: "はちかげつ/はっかげつ", 10: "じゅっかげつ/じっかげつ"}),
    "sheet": ("まい", {}), "machine": ("だい", {}),
    "piece": ("こ", {1: "いっこ", 6: "ろっこ", 8: "はっこ/はちこ", 10: "じゅっこ/じっこ"}),
    "volume": ("さつ", {1: "いっさつ", 8: "はっさつ/はちさつ", 10: "じゅっさつ/じっさつ"}),
    "long": ("ほん", {1: "いっぽん", 3: "さんぼん", 6: "ろっぽん", 8: "はっぽん", 10: "じゅっぽん/じっぽん"}),
    "animal": ("ひき", {1: "いっぴき", 3: "さんびき", 6: "ろっぴき", 8: "はっぴき", 10: "じゅっぴき/じっぴき"}),
    "cup": ("はい", {1: "いっぱい", 3: "さんばい", 6: "ろっぱい", 8: "はっぱい", 10: "じゅっぱい/じっぱい"}),
    "floor": ("かい", {1: "いっかい", 3: "さんがい/さんかい", 6: "ろっかい", 8: "はっかい/はちかい", 10: "じゅっかい/じっかい"}),
    "times": ("かい", {1: "いっかい", 6: "ろっかい", 8: "はっかい/はちかい", 10: "じゅっかい/じっかい"}),
}


def quantities():
    for n in (*range(101), *range(200, 1000, 100), *range(1000, 10001, 1000)):
        yield Quantity("number", n, tuple(_number(n)))
    yield from _calendar()
    yield from _clock()
    for n in range(1, 31):
        yield Quantity("people", n, _people(n))
    for n in range(1, 100):
        yield Quantity("age", n, tuple(_age(n)))
    for n, sound in enumerate("ひとつ ふたつ みっつ よっつ いつつ むっつ ななつ やっつ ここのつ とお".split(), 1):
        yield Quantity("native", n, (sound,))
    for unit, (suffix, exceptions) in _COUNTERS.items():
        for n in range(1, 11):
            yield Quantity(unit, n, tuple(exceptions.get(n, _small(n) + suffix).split("/")))

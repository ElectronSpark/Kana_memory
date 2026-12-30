"""Forward generation only. Blanks are teaching boundaries, not string differences."""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

LABELS = dict(base="辞书形", masu="ます形", masen="ません形", mashita="ました形",
              masendeshita="ませんでした形", nai="ない形", nakatta="なかった形",
              te="て形", ta="た形", vol="意向形", ba="ば形（假定）", potential="可能形",
              imperative="命令形", prohibition="禁止形", passive="被动形",
              causative="使役形", causative_passive="使役被动形")
GROUPS = {"godan": "五段", "ichidan": "一段", "special": "特殊"}
ORIGINAL = frozenset(("base", "masu", "masen", "mashita", "masendeshita", "nai", "nakatta", "te", "ta", "vol"))
POLITE = dict(masu="ます", masen="ません", mashita="ました", masendeshita="ませんでした")
NEGATIVE = dict(nai="ない", nakatta="なかった")
# a, i, e, o, sound change, voiced ending
ROWS = dict(zip("うくぐすつぬぶむる", (
    "わいえおっ清", "かきけこい清", "がぎげごい濁", "さしせそし清", "たちてとっ清",
    "なにねのん濁", "ばびべぼん濁", "まみめもん濁", "らりれろっ清",
)))
KANJI = re.compile(r"[一-龯々]+")
KANA = re.compile(r"[ぁ-ゖー]+")


def normalize(text):
    value = unicodedata.normalize("NFKC", text).strip()
    return "".join(chr(ord(c) - 96) if "ァ" <= c <= "ヶ" else c for c in value)


def ready_words(lessons):
    return {(item["title"], item["reading"]) for item in lessons
            if item.get("instruction_status") == "ready" and not item.get("dictionary_only")}


@dataclass(frozen=True)
class Verb:
    word: str
    kana: str
    kind: str

    @property
    def record_key(self):
        # Stable across installs with one or both readings. Preserve existing keys.
        return self.kana if self.word == "止める" else self.word

    @property
    def group(self):
        return self.kind if self.kind in ("godan", "ichidan") else "special"

    @property
    def needs_class(self):
        return self.kana.endswith("る") and self.kind in ("godan", "ichidan") and (
            self.kana[-2] in "いきぎしじちぢにひびぴみりえけげせぜてでねへべぺめれ")

    @property
    def family(self):
        return self.kana[-1] if self.kind == "godan" else self.kind


@dataclass(frozen=True)
class Form:
    fixed: str
    sound: str
    change: str
    ending: str
    written: str
    note: str = ""

    @property
    def kana(self):
        return self.sound + self.change + self.ending

    @property
    def tail(self):
        return self.change + self.ending

    def slot(self, blank, right):
        if blank == "whole":
            return self.kana
        if blank == "tail":
            return self.tail
        return self.change if self.ending == right else ""


def variants(v: Verb, target: str) -> tuple[Form, ...]:
    """First form is the model. Additional answers need not share its blank boundaries."""
    if target not in LABELS:
        raise ValueError(target)
    cut = 2 if v.kind in {"suru", "kuru"} else 1
    fixed, sound = v.word[:-cut], v.kana[:-cut]
    last = v.kana[-1]
    if v.kind == "aru" and target in NEGATIVE:
        return (Form("", "", NEGATIVE[target], "", NEGATIVE[target]),)

    def form(change, ending="", note="", *, spelling=None):
        written = fixed + change + ending
        if v.kind == "kuru":
            written = "来" + written[1:]
        return Form(fixed, sound, change, ending, spelling or written, note)

    if v.kind == "kuru":
        row = ("こ", "き", "くれ", "こ", "き", "清")
    elif v.kind == "suru":
        row = ("し", "し", "すれ", "し", "し", "清")
    elif v.kind == "ichidan":
        row = ("", "", "れ", "", "", "清")
    else:
        row = ROWS[last]
    a, i, e, o, shift, voice = row
    godan = v.kind in {"godan", "iku", "aru"}
    if target == "base":
        change, ending = v.kana[-cut:], ""
    elif target in POLITE:
        change, ending = i, POLITE[target]
    elif target in NEGATIVE:
        change, ending = a, NEGATIVE[target]
    elif target == "vol":
        change = o
        ending = "よう" if v.kind in {"ichidan", "suru", "kuru"} else "う"
    elif target in {"te", "ta"}:
        change = "っ" if v.kind == "iku" else shift
        ending = ("てで" if target == "te" else "ただ")[voice == "濁"]
    elif target == "ba":
        change, ending = e, "ば"
    elif target == "prohibition":
        change, ending = v.kana[-cut:], "な"
    elif target == "imperative":
        if v.word == "くれる":
            return (form(""),)
        if v.kind == "suru":
            return form("しろ"), form("せよ", note="书面")
        if v.kind == "ichidan":
            return form("ろ"), form("よ", note="书面")
        return (form("こい" if v.kind == "kuru" else e),)
    elif target == "potential":
        if v.kind == "suru":
            return form("でき", "る"), form("でき", "る", "汉字写法", spelling=fixed + "出来る")
        if godan:
            return (form(e, "る"),)
        return form(a + "られ", "る"), form(a + "れ", "る", "口语 · ら抜き")
    else:
        # Passive and causative use さ, not the negative stem し, for する.
        prefix = "さ" if v.kind == "suru" else a
        short_row = godan or v.kind == "suru"
        if target == "passive":
            return (form(prefix, "れる") if short_row else form(prefix + "られ", "る"),)
        if target == "causative":
            stem = prefix if short_row else prefix + "さ"
            return form(stem, "せる"), form(stem, "す", "口语短形")
        full = form(prefix, "せられる") if short_row else form(prefix + "さ", "せられる")
        if godan and last != "す":
            return full, form(a, "される", "缩约")
        return (full,)
    return (form(change, ending),)


def inflect(v: Verb, target: str) -> Form:
    return variants(v, target)[0]


def ruby(text, kana):
    """Annotate only when the visible kana unambiguously delimit the kanji runs."""
    runs = list(KANJI.finditer(text))
    plain = [{"surface": text}]
    if not runs:
        return plain
    prefix, suffix = text[:runs[0].start()], text[runs[-1].end():]
    if not kana.startswith(prefix) or not kana.endswith(suffix):
        return plain
    reading = kana[len(prefix):len(kana)-len(suffix)]
    # Every run needs a reading. Require agreement between the earliest and
    # latest possible boundaries, even when a kana repeats (聞き方, 言い方).
    chunks, boundaries = [], []
    start = 0
    for left, right in zip(runs, runs[1:]):
        middle = text[left.end():right.start()]
        at = reading.find(middle, start + 1)
        if at < 0:
            return plain
        boundaries.append((at, middle))
        chunks.append(reading[start:at])
        start = at + len(middle)
    if start >= len(reading):
        return plain
    chunks.append(reading[start:])
    end = len(reading)
    for at, middle in reversed(boundaries):
        if reading.rfind(middle, 0, end - 1) != at:
            return plain
        end = at
    result = []
    pos = 0
    for run, sound in zip(runs, chunks):
        if pos < run.start():
            result.append({"surface": text[pos:run.start()]})
        result.append({"surface": run.group(), "reading": sound})
        pos = run.end()
    if suffix:
        result.append({"surface": suffix})
    return result

"""Forward generation only. Blanks are teaching boundaries, not string differences."""
from __future__ import annotations

from dataclasses import dataclass
import re

LABELS = dict(base="辞書形", masu="ます形", masen="ません形", mashita="ました形",
              masendeshita="ませんでした形", nai="ない形", nakatta="なかった形",
              te="て形", ta="た形", vol="意向形")
GROUPS = {"godan": "五段", "ichidan": "一段", "special": "特殊"}
POLITE = dict(masu="ます", masen="ません", mashita="ました", masendeshita="ませんでした")
NEGATIVE = dict(nai="ない", nakatta="なかった")
# a, i, o, sound change, voiced ending
ROWS = dict(zip("うくぐすつぬぶむる", (
    "わいおっ清", "かきこい清", "がぎごい濁", "さしそし清", "たちとっ清",
    "なにのん濁", "ばびぼん濁", "まみもん濁", "らりろっ清",
)))
KANJI = re.compile(r"[一-龯々]+")
KANA = re.compile(r"[ぁ-ゖー]+")


@dataclass(frozen=True)
class Verb:
    word: str
    kana: str
    kind: str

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

    @property
    def kana(self):
        return self.sound + self.change + self.ending

    @property
    def tail(self):
        return self.change + self.ending


def inflect(v: Verb, target: str) -> Form:
    if target not in LABELS:
        raise ValueError(target)
    cut = 2 if v.kind in {"suru", "kuru"} else 1
    fixed, sound = v.word[:-cut], v.kana[:-cut]
    last = v.kana[-1]
    if v.kind == "aru" and target in NEGATIVE:
        return Form("", "", NEGATIVE[target], "", NEGATIVE[target])
    if v.kind == "kuru":
        row = ("こ", "き", "こ", "き", "清")
    elif v.kind == "suru":
        row = ("し", "し", "し", "し", "清")
    elif v.kind == "ichidan":
        row = ("", "", "", "", "清")
    else:
        row = ROWS[last]
    a, i, o, shift, voice = row
    if target == "base":
        change, ending = v.kana[-cut:], ""
    elif target in POLITE:
        change, ending = i, POLITE[target]
    elif target in NEGATIVE:
        change, ending = a, NEGATIVE[target]
    elif target == "vol":
        change = o
        ending = "よう" if v.kind in {"ichidan", "suru", "kuru"} else "う"
    else:
        change = "っ" if v.kind == "iku" else shift
        ending = ("てで" if target == "te" else "ただ")[voice == "濁"]
    written = fixed + change + ending
    if v.kind == "kuru":
        written = "来" + written[1:]
    return Form(fixed, sound, change, ending, written)


def ruby(text, kana):
    """One reviewed initial kanji run. Never annotate the okurigana."""
    match = KANJI.match(text)
    if not match:
        return [{"surface": text}]
    rest = text[match.end():]
    if not kana.endswith(rest) or len(rest) >= len(kana) or KANJI.search(rest):
        return [{"surface": text}]
    head = {"surface": match.group(), "reading": kana[:len(kana) - len(rest)]}
    return [head, {"surface": rest}] if rest else [head]

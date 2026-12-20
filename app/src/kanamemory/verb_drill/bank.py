"""Resolve ambiguity against every paradigm before filtering the learner's selection."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import unicodedata

from .forms import GROUPS, KANJI, LABELS, Form, Verb, inflect
from .lexicon import HEADS, paradigms

MEDIA = {"text": "文字", "audio": "声音", "mixed": "混合"}
SCRIPTS = {"plain": "原写法", "ruby": "带注音", "kana": "仅假名"}
BLANKS = {"whole": "整个词", "tail": "补全词尾", "change": "只填变化"}
CUES = {"form": "给出词形", "head": "只给汉字"}


@dataclass(frozen=True)
class Options:
    medium: str = "text"
    script: str = "ruby"
    cue: str = "form"
    blank: str = "tail"
    sources: tuple = ("base",)
    targets: tuple = ("masu", "nai", "te", "ta")
    groups: tuple = tuple(GROUPS)
    hints: bool = False
    count: int = 12

    def __post_init__(self):
        for name, choices in (("medium", MEDIA), ("script", SCRIPTS), ("cue", CUES),
                              ("blank", BLANKS), ("sources", LABELS), ("targets", LABELS), ("groups", GROUPS)):
            values = getattr(self, name)
            if name in {"sources", "targets", "groups"}:
                if not isinstance(values, (tuple, list)) or not 0 < len(values) <= len(choices):
                    raise ValueError(name)
                object.__setattr__(self, name, tuple(values))
            else:
                values = (values,)
            if any(not isinstance(v, str) or v not in choices for v in values) or len(set(values)) != len(values):
                raise ValueError(name)
        if self.cue == "head" and (self.script == "kana" or self.medium != "text"):
            raise ValueError("只给汉字需要文字题和汉字字形")
        if type(self.hints) is not bool or type(self.count) is not int or not 1 <= self.count <= 60:
            raise ValueError("options")


@dataclass(frozen=True)
class Card:
    verb: Verb
    source: str
    target: str
    script: str
    blank: str
    given: Form
    result: Form
    left: str
    right: str
    answer: str
    accepted: tuple
    hint: str = ""
    shared: bool = False

    @property
    def key(self):
        return "|".join((self.verb.word, self.source, self.target, self.script, self.blank))

    @property
    def rule(self):
        return ("同音" if self.shared else self.verb.family) + "→" + self.target

    @property
    def label(self):
        # The irregular negative of ある would otherwise be printed in the question.
        if self.answer == LABELS[self.target].removesuffix("形"):
            return {"nai": "普通否定", "nakatta": "普通過去否定"}[self.target]
        return LABELS[self.target]

    @property
    def prompt(self):
        if self.script == "audio":
            return ""
        if self.script == "kana":
            return self.given.kana
        return self.given.written

    @property
    def reason(self):
        if self.shared:
            return self.given.kana + " → " + self.result.kana
        if self.verb.kind == "godan" and self.target != "base":
            return self.verb.family + " → " + self.result.tail
        return self.verb.kana + " → " + self.result.kana

    def grade(self, text):
        value = unicodedata.normalize("NFKC", text).strip()
        value = "".join(chr(ord(c) - 96) if "ァ" <= c <= "ヶ" else c for c in value)
        if value in self.accepted:
            return "correct"
        if (not self.shared and self.blank == "whole" and self.result.sound
                and self.result.tail and value.endswith(self.result.tail) and len(value) > len(self.result.tail)):
            return "stem"
        return "wrong"


class Bank:
    def __init__(self, verbs):
        self.verbs = tuple(verbs)
        # Non-selected words and known homophones remain ambiguity witnesses.
        universe = dict.fromkeys((*paradigms(), *self.verbs, Verb("要る", "いる", "godan"),
                                  Verb("済む", "すむ", "godan"), Verb("居る", "いる", "ichidan"),
                                  Verb("履く", "はく", "godan"), Verb("履ける", "はける", "ichidan"),
                                  Verb("買える", "かえる", "ichidan"), Verb("折る", "おる", "godan"),
                                  Verb("売れる", "うれる", "ichidan"), Verb("刈る", "かる", "godan")))
        self.forms = {v: {t: inflect(v, t) for t in LABELS} for v in universe}
        self.sounds = defaultdict(list)
        self.words = defaultdict(list)
        for v, forms in self.forms.items():
            for f in forms.values():
                self.sounds[f.kana].append(v)
                self.words[f.written].append(v)

    def _card(self, v, source, target, script, options):
        given, result = self.forms[v][source], self.forms[v][target]
        spoken = script in ("audio", "kana")
        head = options.cue == "head"
        if head:
            match = KANJI.match(v.word)
            if not match or match.group() not in HEADS or target == "base" and options.blank == "change":
                return None
            root = match.group()
            if not v.kana.endswith(v.word[len(root):]):
                return None
            given = Form("", "", v.kana[:len(v.kana)-len(v.word)+len(root)], "", root)
            source = "head"
            peers = [v]
        else:
            if given.kana == result.kana:
                return None
            peers = (self.sounds[given.kana] if spoken else self.words[given.written])
        forms = {self.forms[other][target] for other in peers}
        if any(f.kana != result.kana for f in forms):
            return None
        shared = len(set(peers)) > 1
        hint = ""
        if v.needs_class and source == "base":
            if not options.hints:
                return None
            hint = GROUPS[v.group]
        blank = options.blank
        left = right = ""
        answer = result.kana
        if blank != "whole":
            if v.kind == "aru" and target in {"nai", "nakatta"}:
                return None
            left = result.sound if spoken else result.fixed
            if head and left != given.written:
                return None
            if any((f.sound, f.tail) != (result.sound, result.tail) for f in forms):
                return None
            answer = result.tail
            if blank == "change":
                if not result.ending:
                    return None
                answer, right = result.change, result.ending
                if any(f.change != answer for f in forms):
                    return None
            if not answer or answer == LABELS[target].removesuffix("形"):
                return None
        accepted = {answer, result.kana, *(f.written for f in forms)}
        return Card(v, source, target, script, blank, given, result, left, right, answer,
                    tuple(sorted(accepted)), hint, shared)

    def cards(self, options):
        scripts = {"audio": ("audio",), "mixed": (options.script, "audio"),
                   "text": (options.script,)}[options.medium]
        seen = set()
        for v in self.verbs:
            if v.group not in options.groups:
                continue
            for source in (("base",) if options.cue == "head" else options.sources):
                for target in options.targets:
                    if source == target and options.cue != "head":
                        continue
                    for script in scripts:
                        card = self._card(v, source, target, script, options)
                        if card is None:
                            continue
                        identity = (script, card.prompt or card.given.kana, target)
                        if identity not in seen:
                            seen.add(identity)
                            yield card


@lru_cache(maxsize=1)
def installed_bank():
    from .lexicon import installed
    return Bank(installed())

"""Resolve ambiguity against every paradigm before filtering the learner's selection."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache, partial

from ..content_caches import content_cache
from .forms import GROUPS, KANJI, LABELS, ORIGINAL, Form, Verb, normalize, variants
from .lexicon import ALTERNATE_STEMS, HEADS, READINGS, ambiguity_witnesses, paradigms, suitable

MEDIA = {"text": "文字", "audio": "声音", "mixed": "混合"}
SCRIPTS = {"plain": "原写法", "ruby": "带注音", "kana": "仅假名"}
BLANKS = {"whole": "整个词", "tail": "补全词尾", "change": "只填变化"}
FILL_MODES = {"auto": "自动填法", **BLANKS}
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
                              ("blank", FILL_MODES), ("sources", LABELS), ("targets", LABELS), ("groups", GROUPS)):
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
    slots: tuple
    alternatives: tuple
    hint: str = ""
    shared: bool = False

    @property
    def item(self):
        return self.verb

    @property
    def allow_hint(self):
        return self.target != "base" and not self.shared

    @property
    def key(self):
        return "|".join((self.verb.record_key, self.source, self.target, self.script, self.blank))

    @property
    def rule(self):
        return ("同音" if self.shared else self.verb.family) + "→" + self.target

    @property
    def label(self):
        # The irregular negative of ある would otherwise be printed in the question.
        if self.answer == LABELS[self.target].removesuffix("形"):
            return {"nai": "普通否定", "nakatta": "普通过去否定"}[self.target]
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

    normalize = staticmethod(normalize)

    def submitted_form(self, text):
        value = self.normalize(text)
        alt = ALTERNATE_STEMS.get(self.verb.word)
        for f in (self.result, *self.alternatives):
            if alt and value == alt + f.tail:
                return replace(f, written=value)
            if value and value in (f.written, f.kana, f.slot(self.blank, self.right)):
                return f
        return self.result

    def grade(self, text):
        value = self.normalize(text)
        if value in self.accepted:
            return "correct"
        if (not self.shared and self.blank == "whole" and self.result.sound
                and any(f.tail and value.endswith(f.tail) and len(value) > len(f.tail)
                        for f in (self.result, *self.alternatives))):
            return "stem"
        return "wrong"


class Bank:
    def __init__(self, verbs, *, original=False, legacy=False, expanded=True):
        self.legacy = original or legacy
        expanded = expanded and not self.legacy
        self.suitable = partial(suitable, legacy=self.legacy, expanded=expanded)
        universe = dict.fromkeys(paradigms(expanded=expanded))
        self.verbs = tuple(v for v in verbs if expanded or v in universe)
        # Non-selected words and known homophones remain ambiguity witnesses.
        universe.update(dict.fromkeys(self.verbs))
        universe.update(dict.fromkeys((
            Verb("要る", "いる", "godan"), Verb("済む", "すむ", "godan"), Verb("居る", "いる", "ichidan"),
            Verb("履く", "はく", "godan"), Verb("履ける", "はける", "ichidan"), Verb("買える", "かえる", "ichidan"),
            Verb("折る", "おる", "godan"), Verb("売れる", "うれる", "ichidan"), Verb("刈る", "かる", "godan"),
        )))
        if expanded:
            universe.update(dict.fromkeys(READINGS))
        if not original:
            for word, kana in (("掛ける", "かける"), ("生ける", "いける")):
                universe[Verb(word, kana, "ichidan")] = None
        if not self.legacy:
            universe.update(dict.fromkeys(ambiguity_witnesses()))
        labels = ORIGINAL if original else LABELS
        self.forms = {v: {t: variants(v, t) for t in labels} for v in universe}
        self.sounds = defaultdict(set)
        self.words = defaultdict(set)
        self.annotated = defaultdict(set)
        for v, forms in self.forms.items():
            for target, readings in forms.items():
                # A new standalone restriction must not erase an existing competing
                # interpretation from the index. Reject the ambiguous cue below.
                if not suitable(v, target, legacy=self.legacy, expanded=False):
                    continue
                for f in readings:
                    self.sounds[f.kana].add(v)
                    self.words[f.written].add(v)
                    self.annotated[f.written, f.kana].add(v)

    def _card(self, v, source, target, script, options):
        if not self.suitable(v, source) or not self.suitable(v, target):
            return None
        given = self.forms[v][source][0]
        answers = self.forms[v][target]
        result = answers[0]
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
            peers = {v}
        else:
            if any(f.kana == given.kana for f in answers):
                return None
            if spoken:
                peers = self.sounds[given.kana]
            elif script == "ruby" and not self.legacy:
                peers = self.annotated[given.written, given.kana]
            else:
                peers = self.words[given.written]
        shared = len(peers) > 1
        if shared:
            # A hidden group filter must never decide which homophone the user heard.
            sounds = {f.kana for f in answers}
            for other in peers:
                if not self.suitable(other, source):
                    return None
                if not self.suitable(other, target) or {f.kana for f in self.forms[other][target]} != sounds:
                    return None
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
            if shared and any(self.forms[other][target][0].sound != result.sound for other in peers):
                return None
            answer = result.tail
            if blank == "change":
                if not result.ending or (target == "prohibition" and source == "base"):
                    return None
                answer, right = result.change, result.ending
                if shared and any(self.forms[other][target][0].change != answer for other in peers):
                    return None
            if not answer or answer == LABELS[target].removesuffix("形"):
                return None
        # Alternatives must fit the *visible* prefix/suffix. Keep complete valid words
        # acceptable in a partial blank as in the regular course editor.
        slots = tuple(dict.fromkeys(slot for f in answers if (slot := f.slot(blank, right))))
        accepted = set(slots)
        for other in peers:
            for f in self.forms[other][target]:
                accepted.update((f.written, f.kana))
                if other.word in ALTERNATE_STEMS:
                    accepted.add(ALTERNATE_STEMS[other.word] + f.tail)
                if f.note == "汉字写法" and blank != "whole":
                    accepted.add(f.written[len(f.fixed):len(f.written)-len(right)])
        return Card(v, source, target, script, blank, given, result, left, right, answer,
                    tuple(sorted(accepted)), slots, answers[1:], hint, shared)

    def cards(self, options):
        attempts = ((replace(options, blank="tail"), replace(options, blank="whole"))
                    if options.blank == "auto" else (options,))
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
                        for attempt in attempts:
                            card = self._card(v, source, target, script, attempt)
                            if card is not None:
                                break
                        if card is None:
                            continue
                        reading = card.given.kana if script == "ruby" else ""
                        identity = (script, card.prompt or card.given.kana, reading, target)
                        if identity not in seen:
                            seen.add(identity)
                            yield card

    def resume_index(self, saved):
        opts = Options(**saved["options"])
        bank = Bank(self.verbs, original=True) if saved["version"] == 1 else self
        index = {c.key: c for c in bank.cards(opts)}
        # A previous v2 draft may contain a now-excluded ambiguous prompt.
        # Restore only those persisted keys, never add them to new practice.
        missing = set(saved["keys"]) - index.keys()
        for legacy in (False, True):
            if not missing or saved["version"] != 2:
                break
            old = Bank(self.verbs, expanded=False, legacy=legacy)
            index.update((c.key, c) for c in old.cards(opts) if c.key in missing)
            missing.difference_update(index)
        return index


@content_cache
@lru_cache(maxsize=1)
def installed_bank():
    from .lexicon import installed
    return Bank(installed())

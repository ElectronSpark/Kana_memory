"""Build a prompt only when all readings compatible with the cue can be graded together."""
from collections import defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache

from ..content_caches import content_cache
from ..verb_drill.bank import BLANKS, MEDIA, SCRIPTS, Card
from .forms import ALTERNATE_STEMS, DUAL, GROUPS, LABELS, SOURCES, TERMS, WITNESSES, bind, variants

ZERO = "不加"
# Only explicitly tested connectors permit an empty morpheme. Empty input is never an answer.
CONNECT = frozenset("nara to report you rashii kamo node kara noni ndesu".split())
RIGHT = dict(neg="ない", past_neg="なかった", pol_past="です", join_neg="なくて", tara="たら",
             ba_neg="なければ", nara_neg="ないなら", to_neg="ないと",
             tara_neg="たら", to="と", nara="なら", temo="も", temo_neg="なくても", naru="なる",
             suru="する", report="そうだ", you="ようだ",
             rashii="らしい", kamo="かもしれない", node="ので", kara="から", noni="のに", ndesu="んです")


@dataclass(frozen=True)
class Options:
    groups: tuple = ("i", "na")
    sources: tuple = ("auto",)
    targets: tuple = ("neg", "past", "join", "before")
    medium: str = "text"
    script: str = "ruby"
    blank: str = "whole"
    count: int = 10
    hints: bool = False

    def __post_init__(self):
        for name, choices in (("groups", GROUPS), ("sources", SOURCES), ("targets", LABELS)):
            values = getattr(self, name)
            if (not isinstance(values, (list, tuple)) or not 0 < len(values) <= len(choices)
                    or any(not isinstance(v, str) or v not in choices for v in values)
                    or len(set(values)) != len(values)):
                raise ValueError(name)
            object.__setattr__(self, name, tuple(values))
        if (len(self.sources) != 1 or self.medium not in MEDIA or self.script not in SCRIPTS
                or self.blank not in BLANKS or type(self.hints) is not bool
                or type(self.count) is not int or not 1 <= self.count <= 60):
            raise ValueError("无效的词形设置")


class PredicateCard(Card):
    @property
    def label(self):
        return LABELS[self.target]

    @property
    def reason(self):
        return self.given.kana + " → " + self.result.kana

    @property
    def connector_choices(self):
        if self.blank == "change" and self.target in CONNECT:
            return ("い", "な", "の", "だ", "に", ZERO)
        return ()

    def grade(self, text):
        return "correct" if self.normalize(text) in self.accepted else "wrong"

    def submitted_form(self, text):
        value = self.normalize(text)
        for f in (self.result, *self.alternatives):
            alt = ALTERNATE_STEMS.get(self.verb.word)
            if alt and value == alt + f.tail:
                return replace(f, written=value)
            if value in (f.written, f.kana, f.slot(self.blank, self.right) or ZERO):
                return f
        return self.result


def source_for(source, target):
    if source != "auto":
        return source
    return "pol" if target in {"base", "plain", "before"} else "plain"


def required_role(term, target):
    """Part of the task when the adjective and noun take different endings."""
    return GROUPS[term.group] if term.word in DUAL and target in {"before", "you"} else ""


def _visible(form, script):
    if script in ("kana", "audio"):
        return form.kana
    return (form.written, form.kana) if script == "ruby" else form.written


def _blank(forms, target, blank):
    if blank == "whole":
        return forms, tuple(dict.fromkeys(f.kana for f in forms))
    if not forms[0].fixed or target == "base":
        return None
    if blank == "change":
        end = RIGHT.get(target)
        if not end or not all(f.tail.endswith(end) for f in forms):
            return None
        forms = tuple(replace(f, change=f.tail[:-len(end)], ending=end) for f in forms)
    slots = tuple(dict.fromkeys(f.change or ZERO for f in forms))
    if ZERO in slots and not (blank == "change" and target in CONNECT):
        return None
    return forms, slots


class Bank:
    def __init__(self, terms):
        self.terms = tuple(terms)
        self.universe = tuple(dict.fromkeys((*TERMS, *WITNESSES, *self.terms)))
        self._indices = {}

    def peers(self, source, script):
        # Every question explicitly gives a source type, or a surface that
        # identifies it. Never use a group filter to disambiguate an audio cue.
        key = source, "kana" if script == "audio" else script
        if key not in self._indices:
            index = defaultdict(set)
            for term in self.universe:
                for f in variants(term, source):
                    index[_visible(f, script)].add(term)
            self._indices[key] = index
        return self._indices[key]

    def cards(self, opts):
        scripts = {"audio": ("audio",), "mixed": (opts.script, "audio"), "text": (opts.script,)}[opts.medium]
        seen = set()
        for target in opts.targets:
            source = source_for(opts.sources[0], target)
            if source == target:
                continue
            for term in self.terms:
                if term.group not in opts.groups:
                    continue
                sources, forms = variants(term, source), variants(term, target)
                if not sources or not forms or any(f.kana == sources[0].kana for f in forms):
                    continue
                frame = _blank(forms, target, opts.blank)
                if not frame:
                    continue
                answers, slots = frame
                hint = GROUPS[term.group] if opts.hints else required_role(term, target)
                for script in scripts:
                    visible = _visible(sources[0], script)
                    peers = self.peers(source, script)[visible]
                    if hint:
                        peers = {t for t in peers if t.group == term.group}
                    sig = script, visible, hint, target
                    if sig in seen:
                        continue
                    card = _resolve(term, source, target, script, opts.blank, sources[0], answers, slots, hint, peers)
                    if card:
                        seen.add(sig)
                        yield card

    def resume_index(self, saved):
        opts = Options(**saved["options"])
        index = {c.key: c for c in self.cards(opts)}
        # Older rounds may contain a sound now excluded from new selection.
        # Retain the existing prompt and grading when the word is still installed.
        missing = set(saved["keys"]) - index.keys()
        if missing:
            for c in self.cards(replace(opts, medium="text", script="ruby")):
                if c.verb.word != "医師" or "naru" not in (c.source, c.target):
                    continue
                for script in ("kana", "audio"):
                    old = replace(c, script=script, left=c.result.sound if c.left else "")
                    if old.key in missing:
                        index[old.key] = old
        return index


def _resolve(term, source, target, script, blank, given, forms, slots, hint, peers):
    result = forms[0]
    sounds = {f.kana for f in forms}
    accepted = set(slots) | sounds
    for other in peers:
        alternatives = variants(other, target)
        if {f.kana for f in alternatives} != sounds:
            return None
        if blank != "whole" and any(f.sound != result.sound for f in alternatives):
            return None
        accepted.update(f.written for f in alternatives)
        if other.word in ALTERNATE_STEMS:
            accepted.update(ALTERNATE_STEMS[other.word] + f.tail for f in alternatives)
    fixed = result.sound if script in ("audio", "kana") else result.fixed
    return PredicateCard(term, source, target, script, blank, given, result,
                         "" if blank == "whole" else fixed, result.ending, slots[0],
                         tuple(sorted(accepted)), slots, forms[1:], hint, len(peers) > 1)


@content_cache
@lru_cache(maxsize=1)
def installed_bank():
    from .._vocabulary_catalog import WORD_LESSONS
    return Bank(bind(WORD_LESSONS))

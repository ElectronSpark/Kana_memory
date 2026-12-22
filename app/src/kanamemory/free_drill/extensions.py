"""Build exact transformations from checked paradigms, never from a guessed suffix."""
from dataclasses import dataclass
from functools import lru_cache

from ..content_caches import content_cache
from ..predicate_drill import forms as pf
from ..verb_drill import bank as vb, lexicon, paired
from ..verb_drill.forms import GROUPS, Form, Verb, inflect, normalize, ready_words
from .vocabulary import EXTRA, allowed

# Source form, number of kana to remove, required ending, task label.
DIRECT = {
    "stem": ("masu", 2, "", "连用形 · ます前"),
    "mashou": ("masu", 2, "ましょう", "礼貌意向 · ましょう"),
    "nakereba": ("nai", 1, "ければ", "否定条件 · なければ"),
    "tara": ("ta", 0, "ら", "条件 · たら／だら"),
    "tari": ("ta", 0, "り", "列举 · たり／だり"),
    "naide": ("nai", 0, "で", "否定接续 · ないで"),
    "nakute": ("nai", 1, "くて", "否定接续 · なくて"),
}
FORMAL = {
    "past": ("书面过去", ("であった",)),
    "negative": ("书面否定", ("ではない", "でない")),
    "past_negative": ("书面过去否定", ("ではなかった", "でなかった")),
}
# Restrict combinations to individually reviewed readings and senses.
_ACTIVE = "読む 書く 飲む 食べる 話す 聞く 歌う 泳ぐ 遊ぶ 歩く 走る 見る 作る 勉強する 使う 待つ 選ぶ 呼ぶ"
_PREPARE = "読む 書く 買う 作る 調べる 準備する 予約する 開ける 閉める 洗う 決める 選ぶ 呼ぶ 頼む"
_MOVE = "歩く 走る 泳ぐ 飛ぶ 持つ 持って行く 運ぶ 連れる 買う 食べる 乗る"
ASPECT = {
    "iru": ("いる", _ACTIVE + " 寝る 住む 働く 知る"),
    "shimau": ("しまう", _ACTIVE + " 忘れる 落とす なくす 寝る 壊す"),
    "oku": ("おく", _PREPARE),
    "miru": ("みる", _ACTIVE + " 着る 履く 買う 調べる 考える"),
    "iku": ("いく", _MOVE + " 続く 増える 減る 変わる"),
    "kuru": ("くる", _MOVE + " 帰る 増える 減る 変わる"),
    "aru": ("ある", "書く 置く 開ける 閉める 並べる 掛ける 用意する 準備する 予約する 貼る 飾る 作る"),
}
SPECIAL = {"polite": "ます形", "negative": "ない形", "past": "た形", "join": "て形"}
LABELS = {k: v[-1] for k, v in DIRECT.items()}
LABELS.update({"exception_" + k: v for k, v in SPECIAL.items()})
LABELS.update({s + "_" + k: name + " · である体" for s in ("adjective", "noun")
               for k, (name, _) in FORMAL.items()})
LABELS.update({k: "て／で＋" + v[0] for k, v in ASPECT.items()})


def section(topic):
    return topic.split("_")[0] if topic.startswith(("noun_", "adjective_")) else "verb"


@content_cache
@lru_cache(maxsize=2)
def verb_bank(complete):
    verbs = tuple(lexicon.paradigms())
    extra = sorted(EXTRA, key=lambda v: v.word)
    if not complete:
        from .._vocabulary_catalog import WORD_LESSONS
        verbs = lexicon.installed()
        ready = ready_words(WORD_LESSONS)
        extra = [v for v in extra if (v.word, v.kana) in ready]
    bank = vb.Bank((*verbs, *extra))
    suitable = bank.suitable
    bank.suitable = lambda v, target: allowed(v, target) and suitable(v, target)
    return bank


def terms(complete):
    if complete:
        return pf.TERMS
    from .._vocabulary_catalog import WORD_LESSONS
    return pf.bind(WORD_LESSONS)


@dataclass(frozen=True)
class Pair:
    item: object
    topic: str
    path: tuple


class Card(paired.TransformCard):
    forward = "convert"

    def spellings(self, pair):
        for value in super().spellings(pair):
            yield normalize(value)

    @property
    def label(self):
        if self.source == self.forward:
            return LABELS[self.target]
        return "还原词条" if section(self.target) != "verb" else "还原辞书形"

    @property
    def hint(self):
        if self.source == self.forward and not self.shared and getattr(self.item, "needs_class", False):
            return GROUPS[self.item.group]
        return ""


def form(word, kana):
    return Form("", "", normalize(kana), "", word)


def append(f, suffix, trim=0):
    return form(f.written[:len(f.written)-trim] + suffix, f.kana[:len(f.kana)-trim] + suffix)


def legacy_answer(card, value):
    """Recognise an already scored 1.0.30 result only. Never extend live grading."""
    if (getattr(card.item, "word", "") != "抜け出す"
            or card.source not in ("convert", "base")):
        return False
    old = Verb("抜け出す", "ぬけだす", "ichidan")
    if card.source == "convert" and card.target in DIRECT:
        src, trim, suffix, _ = DIRECT[card.target]
        previous = append(inflect(old, src), suffix, trim)
    elif card.source == "base":
        previous = inflect(old, card.target)
    else:
        return False
    allowed = {previous.written, previous.kana}
    if card.blank == "tail" and card.target == "ba":
        allowed.add(previous.tail)
    return normalize(value) in allowed


def specials():
    for word in ("いらっしゃる", "おっしゃる", "くださる", "なさる"):
        v = Verb(word, word, "honorific")
        for key, ending in zip(SPECIAL, ("います", "らない", "った", "って")):
            yield Pair(v, "exception_" + key, (form(word, word), append(form(word, word), ending, 1)))
    # Never derive these from a regular godan or a generic suru paradigm.
    for word, kana, stem, sound, endings in (
        ("問う", "とう", "問", "と", ("います", "わない", "うた", "うて")),
        ("愛する", "あいする", "愛", "あい", ("します", "さない/しない", "した", "して")),
        ("信ずる", "しんずる", "信", "しん", ("じます", "じない", "じた", "じて")),
        ("信じる", "しんじる", "信", "しん", ("じます", "じない", "じた", "じて")),
    ):
        v = Verb(word, kana, "exception")
        for key, suffixes in zip(SPECIAL, endings):
            for suffix in suffixes.split("/"):
                yield Pair(v, "exception_" + key, (form(word, kana), form(stem + suffix, sound + suffix)))


def pairs(bank, focus):
    if not focus or focus.startswith("exception_"):
        yield from (p for p in specials() if not focus or p.topic == focus)
    for v in bank.verbs:
        base = inflect(v, "base")
        for key, (src, trim, tail, _) in DIRECT.items():
            if focus and focus != key:
                continue
            if key == "mashou" and not bank.suitable(v, "vol"):
                continue
            if key in ("naide", "nakute", "nakereba") and v.kind == "aru":
                continue
            pivot = inflect(v, src)
            yield Pair(v, key, (base, pivot, append(pivot, tail, trim)))
        for key, (suffix, choices) in ASPECT.items():
            if (not focus or key == focus) and v.word in choices.split():
                te = inflect(v, "te")
                yield Pair(v, key, (base, te, append(te, suffix)))


def available(c, medium):
    return medium == "mixed" or (c.script == "audio") == (medium == "audio")


def cards(medium, focus="", *, complete=False):
    if section(focus) != "verb":
        yield from formal_cards(section(focus), medium, complete=complete, focus=focus)
        return
    bank = verb_bank(complete)
    for c in paired.transformations(pairs(bank, focus), Card, "restore", topic_cue=True):
        if not available(c, medium):
            continue
        if c.source == "restore":
            # A bare stem or a sound shift can collapse several dictionary forms.
            # In particular an audio reverse must not depend on installed vocabulary.
            if c.target in DIRECT:
                continue
            if c.script == "audio" and c.target in ASPECT:
                te = c.solutions[0].path[1].kana
                if bank.sounds[te] - {p.item for p in c.solutions}:
                    continue
        elif c.script == "audio" and not c.target.startswith("exception_"):
            if bank.sounds[c.given.kana] - {p.item for p in c.solutions}:
                continue
        yield c


def formal_cards(group, medium, *, complete=False, focus=""):
    def entries():
        for t in terms(complete):
            if t.group != ("n" if group == "noun" else "na"):
                continue
            base = form(t.word, t.kana)
            for k, (_, endings) in FORMAL.items():
                key = group + "_" + k
                if not focus or key == focus:
                    for ending in endings:
                        yield Pair(t, key, (base, append(base, ending)))

    for c in paired.transformations(entries(), Card, "restore", topic_cue=True):
        if available(c, medium):
            yield c

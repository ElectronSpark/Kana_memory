"""Reviewed mappings only. Model the requested relationship, never infer a speaker."""
from dataclasses import dataclass

from ..predicate_drill.forms import Term, variants
from ..verb_drill.forms import POLITE, Form, Verb, inflect
from ..verb_drill.lexicon import paradigms

TOPICS = {
    "respect": "尊敬专用词", "humble": "谦让Ⅰ专用词",
    "formal": "郑重语（谦让Ⅱ）", "polite": "礼貌语",
    "naru": "お／ご〜になる", "suru": "お／ご〜する",
    "reru": "尊敬れる／られる", "benefit": "授受敬语",
}
# Plain verb target, polite verb target, and the parallel noun-predicate ending.
_TENSES = (("base", "masu", "pol"), ("ta", "mashita", "pol_past"),
           ("nai", "masen", "pol_neg"), ("nakatta", "masendeshita", "pol_past_neg"))
# Store the stem BEFORE ます. In particular, いらっしゃる／くださる do not take り.
_SPECIAL = {
    "respect": (
        ("行く 来る いる", "いらっしゃい", "いらっしゃい"),
        ("行く 来る いる", "おいでになり", "おいでになり"),
        ("来る", "お越しになり", "おこしになり"),
        ("来る", "お見えになり", "おみえになり"),
        ("言う", "おっしゃい", "おっしゃい"),
        ("見る", "ご覧になり", "ごらんになり"),
        ("食べる 飲む", "召し上がり", "めしあがり"),
        ("する", "なさい", "なさい"),
        ("くれる", "ください", "ください"),
        ("着る", "お召しになり", "おめしになり"),
    ),
    "humble": (
        ("行く 来る 聞く 訪ねる 尋ねる", "伺い", "うかがい"),
        # These three combinations are conventional exceptions, not a productive doubling rule.
        ("行く 来る 聞く 訪ねる 尋ねる", "お伺いし", "おうかがいし"),
        ("行く 来る 聞く 訪ねる 尋ねる", "お伺いいたし", "おうかがいいたし"),
        ("行く 来る 聞く 訪ねる 尋ねる", "お伺い申し上げ", "おうかがいもうしあげ"),
        ("言う", "申し上げ", "もうしあげ"),
        ("見る", "拝見し", "はいけんし"),
        ("食べる 飲む もらう", "いただき", "いただき"),
        ("あげる", "差し上げ", "さしあげ"),
        ("会う", "お目にかかり", "おめにかかり"),
        ("見せる", "お目にかけ", "おめにかけ"),
        ("借りる", "拝借し", "はいしゃくし"),
    ),
    "formal": (
        ("行く 来る", "参り", "まいり"), ("いる", "おり", "おり"),
        ("言う", "申し", "もうし"), ("する", "いたし", "いたし"),
    ),
    "polite": (("ある", "ござい", "ござい"),),
}
# An honorific is not a mechanical prefix for every verb, even within one paradigm.
_NARU = "読む 書く 聞く 帰る 使う 持つ 待つ 乗る 選ぶ 休む 座る 買う 話す 考える 決める 利用する 出発する".split()
_SURU = "聞く 尋ねる 訪ねる 届ける 送る 待つ 持つ 貸す 返す 伝える 見せる 手伝う 迎える 渡す 案内する 説明する 紹介する 連絡する 報告する 提案する 相談する".split()
_RERU = "読む 書く 話す 使う 休む 出る 出かける 帰る 来る 行く 食べる 見る 考える 参加する 説明する 研究する".split()
_POLITE = "ある 行く 来る する 言う 見る 食べる 飲む 読む 書く 聞く 休む 待つ 持つ 帰る 乗る 話す 教える 会う 案内する 説明する".split()
_BENEFIT = "読む 書く 教える 貸す 送る 手伝う 見せる 案内する 説明する 連絡する".split()


@dataclass(frozen=True, slots=True)
class Pair:
    item: Verb
    topic: str
    path: tuple[Form, Form]


def _form(word, kana, tail=""):
    return Form(word, kana, "", tail, word + tail)


def _patterns(v):
    stem = inflect(v, "masu")
    if v.kind == "suru":
        prefix, word, kana = "ご", v.word[:-2], v.kana[:-2]
    else:
        prefix, word, kana = "お", stem.written[:-2], stem.kana[:-2]
    if v.word in _NARU:
        yield "naru", prefix + word + "になり", prefix + kana + "になり"
    if v.word in _SURU:
        for ending in ("し", "いたし"):
            yield "suru", prefix + word + ending, prefix + kana + ending
    if v.word in _RERU:
        passive = inflect(v, "passive")
        yield "reru", passive.written[:-1], passive.kana[:-1]
    if v.word in _POLITE:
        yield "polite", stem.written[:-2], stem.kana[:-2]


def _know(v, plain, polite, noun):
    # 知っている is a state. The neutral negative is 知らない.
    base = (_form("知っている", "しっている") if plain == "base" else
            _form("知っていた", "しっていた") if plain == "ta" else inflect(v, plain))
    endings = variants(Term("ご存じ", "ごぞんじ", "n"), noun)
    for end in sorted(endings, key=lambda f: not f.tail.startswith("ではありません")):
        yield Pair(v, "respect", (base, end))
    for stem in (("存じており", "存じ") if plain in ("nai", "nakatta") else ("存じており",)):
        yield Pair(v, "formal", (base, _form(stem, "ぞんじ" + stem[2:], POLITE[polite])))


def _benefit(v, plain, polite):
    te = inflect(v, "te")
    for verb, stem in ((Verb("くれる", "くれる", "ichidan"), "ください"),
                       (Verb("もらう", "もらう", "godan"), "いただき")):
        tail = inflect(verb, plain).kana
        source = _form(te.written, te.kana, tail)
        target = _form(te.written, te.kana, stem + POLITE[polite])
        yield Pair(v, "benefit", (source, target))


def pairs():
    words = {v.word: v for v in paradigms()}
    # A valid reverse answer even if no separate 尋ねる lesson is installed.
    words.setdefault("尋ねる", Verb("尋ねる", "たずねる", "ichidan"))
    for topic, rows in _SPECIAL.items():
        for bases, word, kana in rows:
            for base in bases.split():
                v = words[base]
                for plain, polite, _ in _TENSES:
                    yield Pair(v, topic, (inflect(v, plain), _form(word, kana, POLITE[polite])))
    for name in sorted(set(_NARU + _SURU + _RERU + _POLITE + _BENEFIT + ["知る"])):
        v = words[name]
        for plain, polite, noun in _TENSES:
            if name == "知る":
                yield from _know(v, plain, polite, noun)
            if name in _BENEFIT:
                yield from _benefit(v, plain, polite)
            for topic, word, kana in _patterns(v):
                yield Pair(v, topic, (inflect(v, plain), _form(word, kana, POLITE[polite])))

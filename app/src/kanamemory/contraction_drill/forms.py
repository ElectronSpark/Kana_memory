"""Generate paired forms only at known grammatical boundaries."""
from dataclasses import dataclass

from ..predicate_drill import forms as predicates
from ..verb_drill.forms import Form, Verb, inflect
from ..verb_drill.lexicon import paradigms

TOPICS = {"ongoing": "ている", "finish": "てしまう", "prepare": "ておく", "duty": "义务省略",
          "ban": "禁止", "ending": "说明与判断", "chain": "连续缩约", "rough": "随意音变"}
# Pick verbs for which the corresponding action or state is plausible without a sentence.
_ACTIONS = frozenset(("読む 呼ぶ 書く 聞く 飲む 話す 作る 買う 待つ 泳ぐ 遊ぶ 持つ 取る 撮る 切る 行く 言う "
                      "見る 食べる 起きる 着る 教える 借りる 調べる 来る する 勉強する 練習する 料理する 予約する "
                      "準備する 確認する 連絡する 送る 入れる やる 使う 開ける 閉める 寝る 帰る").split())
_PREPARE = frozenset(("読む 書く 聞く 飲む 買う 作る 待つ 持つ 取る 撮る 見る 食べる 調べる 送る 入れる 開ける 閉める "
                      "準備する 予約する 確認する 練習する 連絡する する やる 言う").split())
_STATES = frozenset("知る 住む 降る 立つ".split())
_NOMINALS = frozenset("学生 先生 医者 友達 元気 静か 便利 好き 大丈夫 きれい".split())
_ROUGH = {"すごい": "すげえ", "うまい": "うめえ", "痛い": "いてえ", "うるさい": "うるせえ",
          "遅い": "おせえ", "怖い": "こええ", "高い": "たけえ", "長い": "なげえ"}
_ENDINGS = ("base", "ta", "nai", "nakatta", "masu", "masen", "mashita", "masendeshita")


@dataclass(frozen=True, slots=True)
class Pair:
    item: Verb | predicates.Term
    topic: str
    path: tuple[Form, ...]
    rule: str
    omitted: bool = False
    aliases: tuple[str, ...] = ()


def _surface(written, kana):
    return Form("", "", kana, "", written)


def _append(head, ending, cut=0):
    end = -cut if cut else None
    return _surface(head.written[:end] + ending, head.kana[:end] + ending)


def _aux(text, kind, tense):
    return inflect(Verb(text, text, kind), tense).kana


def _obligation(item, stem, short_stem=None):
    # Do not infer an obligation from a bare condition outside this explicitly labelled task.
    topic = "chain" if short_stem else "duty"
    for long, short in (("なければ", "なきゃ"), ("なくては", "なくちゃ")):
        for tail in ("いけない", "ならない", "だめだ"):
            full = _append(stem, long + tail)
            middle = (_append(short_stem, long + tail),) if short_stem else ()
            compact = _append(short_stem or stem, short + tail)
            path = (full, *middle, compact)
            rule = f"{long} → {short}"
            yield Pair(item, topic, path, rule)
            yield Pair(item, topic, (*path, _append(short_stem or stem, short)), rule, omitted=True)


def _explain(item, full, short=None):
    for end in ("だ", "です"):
        original = _append(full, "の" + end)
        middle = (_append(short, "の" + end),) if short else ()
        final = _append(short or full, "ん" + end)
        yield Pair(item, "chain" if short else "ending", (original, *middle, final), "の → ん")


def _te_pairs(item):
    te = inflect(item, "te")
    voiced = te.kana.endswith("で")
    cha, toku = ("じゃ", "どく") if voiced else ("ちゃ", "とく")
    for tense in _ENDINGS:
        iru = _aux("いる", "ichidan", tense)
        full, short = _append(te, iru), _append(te, iru[1:])
        yield Pair(item, "ongoing", (full, short), "ている／でいる → てる／でる")
        if tense in ("base", "ta", "nai", "nakatta"):
            yield from _explain(item, full, short)
    if item.word in _STATES:
        return
    for tense in (*_ENDINGS, "vol", "te"):
        shimau = _aux("しまう", "godan", tense)
        full = _append(te, shimau)
        short = _append(te, _aux(cha + "う", "godan", tense), 1)
        aliases = (te.written + "仕舞" + shimau[2:],)
        yield Pair(item, "finish", (full, short), "てしまう／でしまう → ちゃう／じゃう", aliases=aliases)
        if tense in ("base", "ta"):
            yield from _explain(item, full, short)
            rough = _append(te, ("じ" if voiced else "ち") + shimau[1:], 1)
            yield Pair(item, "rough", (full, rough), "てしまう／でしまう → ちまう／じまう", aliases=aliases)
        if tense == "te":
            for end in ("いる", "いた"):
                path = (_append(full, end), _append(short, end), _append(short, end[1:]))
                yield Pair(item, "chain", path, "先缩短しまう，再省去い")
                longer = tuple(_append(f, "のだ") for f in path)
                yield Pair(item, "chain", (*longer, _append(path[-1], "んだ")), "缩短しまう，再省去い，最后把の变成ん")
        if item.word in _PREPARE:
            oku = _aux("おく", "godan", tense)
            full = _append(te, oku)
            short = _append(te, _aux(toku, "godan", tense), 1)
            yield Pair(item, "prepare", (full, short), "ておく／でおく → とく／どく",
                       aliases=(te.written + "置" + oku[1:],))
            if tense == "nai":
                yield from _obligation(item, _append(full, "", 2), _append(short, "", 2))
    for tail in ("いけない", "いけません", "だめ", "だめだ"):
        full = _append(te, "は" + tail)
        short = _append(te, cha + tail, 1)
        yield Pair(item, "ban", (full, short), "ては／では → ちゃ／じゃ")


def _nominal_pairs(term):
    base = predicates.variants(term, "base")[0]
    yield from _explain(term, _append(base, "な"))
    for tense in ("neg", "past_neg", "pol_neg", "pol_past_neg"):
        forms = predicates.variants(term, tense)
        for full in forms:
            if full.tail.startswith("では"):
                short = next(f for f in forms if f.tail == "じゃ" + full.tail[2:])
                yield Pair(term, "ending", (full, short), "では → じゃ")
                if tense in ("neg", "past_neg"):
                    yield from _explain(term, full, short)


def pairs():
    for v in paradigms():
        if v.word not in _ACTIONS | _STATES:
            continue
        yield from _te_pairs(v)
        if v.word not in _ACTIONS and v.word != "知る":
            continue
        neg = inflect(v, "nai")
        if v.word in _ACTIONS:
            yield from _obligation(v, _append(neg, "", 2))
            for tense in ("base", "ta", "nai", "nakatta"):
                yield from _explain(v, inflect(v, tense))
        yield Pair(v, "rough", (neg, _append(neg, "ねえ", 2)), "随意说法 · ない → ねえ")
    for term in predicates.TERMS:
        if term.word in _NOMINALS:
            yield from _nominal_pairs(term)
        if term.word in _ROUGH:
            full = predicates.variants(term, "base")[0]
            kana = _ROUGH[term.word]
            yield Pair(term, "rough", (full, _surface(kana, kana)), "随意说法 · 元音合并")

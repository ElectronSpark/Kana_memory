"""Generate supported chains in the forward direction, including accepted variants."""
from dataclasses import dataclass
from itertools import product

from ..predicate_drill import forms as predicates
from ..verb_drill import forms as verbs
from ..verb_drill.lexicon import suitable

TOPICS = {"basic": "肯否与时态", "want": "愿望", "voice": "语态", "layers": "使役叠加", "guess": "推测"}
TAGS = {"cause": "使役", "passive": "被动", "can": "可能", "respect": "尊敬", "want": "愿望",
        "neg": "否定", "past": "过去", "guess": "推测", "polite": "礼貌"}
TARGETS = {**TAGS, "guess": "推测（だろう系）", "want": "愿望（たい）"}
VOICES = {("cause",): "causative", ("passive",): "passive", ("can",): "potential",
          ("cause", "passive"): "causative_passive"}
# Limit standalone derivations to reviewed senses. The installed catalogue supplies the readings.
# Saved split answers reference the seeded options. Keep the distractor pools
# stable even when new lessons become playable or a smaller pack is installed.
VERB_DISTRACTORS = frozenset(("読む 呼ぶ 書く 聞く 飲む 話す 作る 買う 待つ 泳ぐ 遊ぶ 持つ 取る 撮る 切る 行く "
                              "見る 食べる 起きる 着る 教える 借りる 調べる 来る する できる 勉強する 練習する 料理する 予約する").split())
PREDICATE_DISTRACTORS = frozenset("いい 高い 新しい 寒い 難しい きれい 静か 元気 便利 学生 先生 医者".split())
MORE_VERBS = frozenset("滑る 蹴る 焦る 目立つ 転ぶ 防ぐ 飽きる 着せる 欠席する 到着する".split())
MORE_PREDICATES = frozenset("苦い 酸っぱい 汚い つまらない 悲しい 幼い 丁寧 親切 曖昧 にぎやか 大学生 会社員 看護師 警察官".split())
VERBS = VERB_DISTRACTORS | MORE_VERBS
PREDICATES = PREDICATE_DISTRACTORS | MORE_PREDICATES
ROOT_POOLS = {word: pool for pool in (VERB_DISTRACTORS, PREDICATE_DISTRACTORS, MORE_VERBS, MORE_PREDICATES)
              for word in pool}
# Do not drill a standalone passive that needs an affected party to make sense.
INTRANSITIVE = frozenset("行く 来る 起きる 泳ぐ 遊ぶ".split())


def labels(tags, names=TAGS):
    return " ＋ ".join(names[k] for k in tags)


def _form(written, kana, note=""):
    return verbs.Form("", "", kana, "", written, note)


def _predicate(term, negative, past, polite, guess):
    if guess and not negative and not past:
        key = "deshou" if polite else "darou"
    else:
        key = ("past_neg" if past else "neg") if negative else ("past" if past else "plain")
        if polite and not guess:
            key = "pol" if key == "plain" else "pol_" + key
    forms = predicates.variants(term, key)
    alt = predicates.ALTERNATE_STEMS.get(term.word)
    if alt:
        forms += tuple(_form(alt + f.tail, f.kana, "汉字写法") for f in forms)
    return forms


def _verb(v, negative, past, polite):
    key = ("nakatta" if past else "nai") if negative else ("ta" if past else "base")
    plain = verbs.inflect(v, key)
    if not polite:
        return (plain,)
    polite_key = ("masendeshita" if past else "masen") if negative else ("mashita" if past else "masu")
    answers = (verbs.inflect(v, polite_key),)
    if negative:
        answers += (_form(plain.written + "です", plain.kana + "です", "ない系列"),)
    return answers


def _bases(item, tags):
    voice = tuple(t for t in tags if t in {"cause", "passive", "can"})
    if voice:
        for f in verbs.variants(item, VOICES[voice]):
            # Short 使役 ends in す and follows 五段. Other derived verbs end in る.
            kind = "godan" if f.kana.endswith("す") else "ichidan"
            yield verbs.Verb(f.written, f.kana, kind), f.note
    else:
        yield item, ""


def forms_for(item, tags):
    """Tags describe features, not an instruction to concatenate literal suffixes."""
    neg, past, polite, guess = (k in tags for k in ("neg", "past", "polite", "guess"))
    answers = {}
    for base, note in _bases(item, tags):
        if "want" in tags:
            masu = verbs.inflect(base, "masu")
            base = predicates.Term(masu.written[:-2] + "たい", masu.kana[:-2] + "たい", "i")
        if isinstance(base, verbs.Verb):
            forms = _verb(base, neg, past, polite and not guess)
        else:
            forms = _predicate(base, neg, past, polite, guess)
        end = ""
        if guess and (isinstance(base, verbs.Verb) or neg or past):
            end = "でしょう" if polite else "だろう"
        for f in forms:
            written, kana = f.written + end, f.kana + end
            answers.setdefault((written, kana), _form(written, kana, note or f.note))
            if item.word == "できる":
                spelling = "出来" + written.removeprefix("でき")
                answers[spelling, kana] = _form(spelling, kana, "汉字写法")
    return tuple(answers.values())


@dataclass(frozen=True)
class Chain:
    item: verbs.Verb | predicates.Term
    topic: str
    tags: tuple[str, ...]
    forms: tuple[verbs.Form, ...]


def _prefixes(item):
    yield "basic", ()
    yield "guess", ()
    if not isinstance(item, verbs.Verb) or item.word == "できる" or not suitable(item, "vol"):
        return
    yield "want", ("want",)
    if suitable(item, "causative"):
        yield "layers", ("cause", "want")
    for voice, key in VOICES.items():
        if key == "passive" and item.word in INTRANSITIVE:
            continue
        if suitable(item, key):
            yield "layers" if len(voice) > 1 else "voice", voice
            if key == "potential":
                yield "guess", voice


def chains(item):
    for topic, prefix in _prefixes(item):
        for negative, past, polite in product((False, True), repeat=3):
            tags = prefix + tuple(k for k, include in (("neg", negative), ("past", past),
                                                       ("guess", topic == "guess"), ("polite", polite)) if include)
            if tags:
                yield Chain(item, topic, tags, forms_for(item, tags))


def interpretations(chain, form):
    """Extra analyses for recognition only. Never infer the speaker's intention."""
    tags = chain.tags
    yield tags
    if "passive" in tags:
        if "cause" in tags and not form.kana.startswith(verbs.inflect(chain.item, "causative_passive").kana[:-1]):
            return
        # A long causative + られる also admits the potential of the derived verb.
        if "cause" in tags:
            yield tuple("can" if k == "passive" else k for k in tags)
        yield tuple("respect" if k == "passive" else k for k in tags)
    elif ("can" in tags and chain.item.kind in ("ichidan", "kuru")
          and form.kana.startswith(verbs.inflect(chain.item, "passive").kana[:-1])):
        # Include the other readings even in a potential-only focus or before でしょう.
        for role in ("passive", "respect"):
            yield tuple(role if k == "can" else k for k in tags)


def stages(item, tags, final):
    """Rebuild intermediate words with the same generator, following the submitted spelling."""
    previous = item.word
    for i in range(1, len(tags)):
        partial = tags[:i]
        if ("respect" in partial or partial[:2] == ("cause", "can")):
            partial = tuple("passive" if k in {"can", "respect"} else k for k in partial)
        options = forms_for(item, partial)
        match = max(options, key=lambda f: _common(f.written, final.written))
        if match.written != previous:
            yield tags[:i], match
            previous = match.written
    if previous != final.written:
        yield tags, final


def steps(item, tags, final):
    return " → ".join([item.word, *(f.written for _, f in stages(item, tags, final))])


def _common(a, b):
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))

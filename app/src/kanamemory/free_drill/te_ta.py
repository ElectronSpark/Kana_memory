"""Parallel sound changes for two independent practice targets."""
from .. import ui_components as u
from ..romanization import romanize_kana
from ..verb_drill.contrast import reading_ranges
from ..verb_drill.forms import Verb, inflect
from ..verb_drill.surface import box, link, note, tile

NAMES = ("一段", "五段", "特殊")
TITLES = ("去掉る，接て或た", "五组音变，て换た，で换だ", "する用し，来る用き")
RECALL = (Verb("食べる", "たべる", "ichidan"), Verb("遊ぶ", "あそぶ", "godan"),
          Verb("勉強する", "べんきょうする", "suru"))
STEPS = ("base", "te", "ta")
IKU = Verb("行く", "いく", "iku")
MODELS = (
    (Verb("加える", "くわえる", "ichidan"), Verb("見る", "みる", "ichidan")),
    tuple(Verb(w, k, "godan") for w, k in (("待つ", "まつ"), ("読む", "よむ"), ("書く", "かく"),
                                          ("泳ぐ", "およぐ"), ("話す", "はなす"))),
    (Verb("する", "する", "suru"), Verb("来る", "くる", "kuru"), IKU),
)
MORE = (("同样以る结尾，帰る呢？", "帰る是五段，两种形式都用小っ。", Verb("帰る", "かえる", "godan")),
        ("行く也和書く一样吗？", "行く是例外，两种形式都用小っ。", IKU),
        ("复合的する怎么变？", "只改最后的する，前面保持不变。", Verb("勉強する", "べんきょうする", "suru")))


def category(verb):
    return 0 if verb.kind == "ichidan" else 1 if verb.kind in ("godan", "aru") else 2


def family(verb):
    last = verb.kana[-1]
    return next((g for g in ("うつる", "むぶぬ") if last in g), last)


def triple(verb, roman):
    forms = [inflect(verb, k) for k in STEPS]
    compact = max(len(f.written) for f in forms) > 4
    cells = []
    for i, f in enumerate(forms):
        role = "target" if i else "source"
        text = f.written
        marks = [[len(f.fixed), len(text), role]]
        items = [note(text, 17 if compact else 21, "ink", bold=True, marks=marks,
                      readings=reading_ranges(text, f.kana), center=True)]
        if verb.kind == "kuru":
            items.append(note(f.kana, 15, "ink", center=True, marks=[[0, 1, role]]))
        if roman:
            latin = romanize_kana(f.kana)
            n = len(romanize_kana(f.sound))
            items.append(note(latin, 13 if len(latin) > 8 else 15, "ink", center=True,
                              marks=[[n, len(latin), role]]))
        cells.append(box(*items, role="plain", weight=1))
    return u.row(*cells)


def table(drill, page, roman, move, verb=None):
    group = list(MODELS[page])
    if verb and category(verb) == page:
        group = [verb] + [v for v in group if (family(v) != family(verb) if page == 1 else v.kind != verb.kind)]
    yield u.row(*(tile(s, lambda i=i: move(i), i == page) for i, s in enumerate(NAMES)))
    yield note(TITLES[page], 21, "ink", bold=True)
    yield u.row(*(note(h, 14, "accent", weight=1, center=True) for h in ("辞书形", "て形", "た形")))
    for v in group:
        if page == 1:
            yield note("・".join(family(v)), 14, "accent", bold=True, center=True)
        yield box(triple(v, roman))
    def play():
        drill.app.speak_text("。".join(inflect(v, k).kana for v in group for k in STEPS))
    yield link("听读三列", play, "ear")

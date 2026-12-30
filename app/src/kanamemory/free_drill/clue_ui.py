"""Render optional rule diagrams. The open level belongs only to the current view."""
from .. import ui_components as u
from ..romanization import romanize_kana
from ..verb_drill.forms import KANJI
from ..verb_drill.surface import box, link, note
from . import clue_cards as cards


def annotated(raw, size=20):
    text = ""
    marks = []
    for i, token in enumerate(raw.split("|")):
        if i % 2:
            pivot = next((p for p in ("→", "・", "／") if p in raw), None)
            kind = "source" if pivot and pivot not in text else "target"
            marks.append([len(text), len(text)+len(token), kind])
        text += token
    return note(text, size, "ink", marks=marks, center=True)


def lines(row, roman):
    jp, explicit, latin = row.partition("/")
    yield annotated(jp, 18 if len(jp.replace("|", "")) > 14 else 20)
    if roman:
        # A marked span contains whole morae (including any following geminate).
        # Row shifts instead supply hand-marked vowels, and old spellings opt out.
        if not explicit and not KANJI.search(jp):
            latin = "|".join(romanize_kana(piece) for piece in jp.split("|"))
        if latin:
            yield annotated(latin, 15)


def _example(clue, reserved):
    # The dictionary form occurs on every row of the ワ chart.
    if clue is cards.WA and ("かう" in reserved or "買う" in reserved):
        return cards.WA_USE
    return clue


def diagram(clue, roman, *, shown=(), reserved=()):
    clue = _example(clue, reserved)
    yield note(clue.title, 18, "ink", bold=True)
    yield note(clue.why, 16, "ink")
    if clue in (cards.WA, cards.WA_USE):
        if roman:
            stem = "「使う」的词干想成 tsukaw-" if clue is cards.WA_USE else "「買う」的词干想成 kaw-"
            yield note(f"把{stem}。只在 a 前读出 w，其他格不补写 w。", 16, "ink")
        if not shown:
            yield u.row(*(note(k + ("\n" + romanize_kana(k) if roman else ""), 18,
                               "target" if k == "わ" else "neutral", center=True, weight=1)
                          for k in "わいうえお"))
    seen = {s.partition("/")[0].replace("|", "") for s in shown}
    for row in clue.rows:
        jp = row.partition("/")[0].replace("|", "")
        if jp in seen or any(part in reserved for part in jp.replace("→", " ").replace("／", " ").split()):
            continue
        yield box(*lines(row, roman))
    if clue.boundary:
        yield note(clue.boundary, 15, "muted")


def disclosure(clue, roman, level, change, *, caption="为什么这样变？", extra=(), shown=(), reserved=()):
    """Keep optional history and the existing short guide check under one control."""
    # Native redraw starts at the top. Swap the note in place so the new
    # explanation is visible immediately, even after scrolling to its link.
    if level == 2 and clue in cards.HISTORY:
        yield link("收起来历", lambda: change(1), "expand")
        detail = _example(clue, reserved)
        yield from diagram(cards.HISTORY[detail], roman, shown=shown, reserved=reserved)
        if detail in (cards.WA, cards.WA_USE):
            example = "使う读成 tsukawu" if detail is cards.WA_USE else "買う读成 kawu"
            history = ("ゐ、ゑ曾分别表示 wi、we，后来与い、え合流。を现在通常读 o。"
                       f"五十音表的空格不能推出一个独立的 wu，也不要把{example}。"
                       if roman else "ゐ、ゑ后来与い、え合流。を现在通常和お同音。五十音表的空格不需要补出读音。")
            yield box(note(history, 16, "ink"), role="mint")
        return
    yield link("收起补充" if level else "＋ " + caption, lambda: change(0 if level else 1), "expand")
    if not level:
        return
    if extra:
        yield box(*extra, role="mint")
    if not clue:
        return
    yield from diagram(clue, roman, shown=shown, reserved=reserved)
    if clue in cards.HISTORY:
        yield link("＋ 再看来历", lambda: change(2), "expand")

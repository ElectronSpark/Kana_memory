"""Compare visible spellings and sounds separately without changing grading."""
from difflib import SequenceMatcher
from unicodedata import normalize

from .. import ui_components as u
from ..romanization import romanize_kana
from .surface import box, link, note
from .forms import ruby


def differences(a, b, error=False):
    left, right = [], []
    for tag, i, j, k, l in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            if j > i:
                left.append([i, j, "bad" if error else "source"])
            if l > k:
                right.append([k, l, "target"])
    return left, right


def reason(entered, expected, default):
    errors = [(a, b) for a, b in zip(entered, expected) if a != b]
    if len(errors) != 1 or len(entered) != len(expected):
        return default
    a, b = errors[0]
    if normalize("NFD", a) + "\u3099" == normalize("NFD", b):
        return "只差一个浊点　把「" + a + "」改成「" + b + "」。"
    return "把「" + a + "」改成「" + b + "」。"


def reading_ranges(text, kana):
    ranges = []
    start = 0
    for part in ruby(text, kana):
        base = part["surface"]
        end = start + len(base)
        if part.get("reading"):
            ranges.append([start, end, base, part["reading"]])
        start = end
    return ranges


def row_marks(forms, roman=False):
    marks = []
    for form, kind in zip(forms, ("source", "target")):
        start = len(form.fixed)
        end = start + len(form.change)
        if roman:
            end = len(romanize_kana(form.sound + form.change))
            start = end - 1
        marks.append([[start, end, kind]] if form.change else [])
    return marks


def comparison(a, b, sounds, roman, play=None, *, wrong=False, row=None):
    left, right = row_marks(row) if row else differences(a, b, wrong)
    columns = [[], []]
    for i, (s, marks) in enumerate(((a, left), (b, right))):
        if wrong:
            columns[i].append(note(("你的答案", "正确答案")[i], 13, center=True))
        columns[i].append(note(s, 23 if max(len(a), len(b)) <= 5 else 19, "ink", center=True,
                               marks=marks, readings=[] if wrong else reading_ranges(s, sounds[i])))
    if roman:
        x, y = map(romanize_kana, sounds)
        offsets = row_marks(row, True) if row else differences(x, y, wrong)
        for col, text, marks in zip(columns, (x, y), offsets):
            col.append(note(text, 15, "ink", marks=marks, center=True))
    items = [box(*columns[0], role="plain", weight=4), note("→", 16, center=True, weight=.8),
             box(*columns[1], role="plain", weight=4)]
    if play:
        items.append(link("听读", play, "ear", weight=1.6))
    return u.row(*items)

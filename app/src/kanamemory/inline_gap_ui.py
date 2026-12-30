"""Flow one Android editor with the public sentence, without remounting it."""
from math import ceil
import re

from toga.style import Pack
from toga.platform import current_platform

from .furigana_ui import _annotation_text, _text_width
from .text_layout import editor_width, font_scale


# Keep short kana endings such as です or ました with the final punctuation.
_UNIT = re.compile(r"(?<![ぁ-ゖ])[ぁ-ゖ]{2,4}(?=[。！？])|[AB]：|[\s\S]")


def _units(text):
    """Android selection offsets are UTF-16 units, not Python string indices."""
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def native_selection(text, event):
    """Decode the projected editor's UTF-16 range into Python string offsets."""
    end = event.get("end", -1)
    start = event.get("start", end)
    if start < 0 or end < 0:
        return len(text), len(text)
    encoded = text.encode("utf-16-le", errors="surrogatepass")
    first, last = sorted((start, end))
    return tuple(len(encoded[:2 * offset].decode("utf-16-le", errors="ignore")) for offset in (first, last))


def composing_romaji(text, event):
    """Preview only a Latin composing run with its cursor at the end."""
    from .answer_input import ROMAJI_RUN, has_latin
    first, last = event.get("composing_start", -1), event.get("composing_end", -1)
    if not (0 <= first < last <= _units(text) and event.get("start") == event.get("end") == last):
        return False
    start, end = native_selection(text, {"start": first, "end": last})
    run = text[start:end]
    return bool(ROMAJI_RUN.fullmatch(run) and has_latin(run))


def selection(field, text):
    if current_platform != "android" or field.readonly:
        return len(text), len(text)
    view = field._impl.native
    start, end = sorted((view.getSelectionStart(), view.getSelectionEnd()))
    if start < 0:
        return len(text), len(text)
    encoded = text.encode("utf-16-le", errors="surrogatepass")
    return tuple(len(encoded[:2 * n].decode("utf-16-le", errors="ignore")) for n in (start, end))


def use_latin_keyboard(field):
    if current_platform == "android" and not field.readonly:
        from android.text import InputType
        view = field._impl.native
        view.setRawInputType((view.getInputType() & ~InputType.TYPE_TEXT_FLAG_AUTO_CORRECT)
                             | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS)


def replace_edit(field, before, after, caret):
    """Replace just the changed run in the existing Editable, retaining focus and the suffix."""
    if before == after:
        return
    if current_platform != "android":
        field.value = after
        return
    from android.view.inputmethod import BaseInputConnection
    view = field._impl.native
    editable = view.getText()
    start = 0
    while start < min(len(before), caret) and before[start] == after[start]:
        start += 1
    end = len(before) - (len(after) - caret)
    if end < start or before[end:] != after[caret:]:
        end, stop = len(before), len(after)
    else:
        stop = caret
    BaseInputConnection.removeComposingSpans(editable)
    editable.replace(_units(before[:start]), _units(before[:end]), after[start:stop])
    view.setSelection(_units(after[:caret]))


def _cells(parts, plan):
    """Yield (surface, ruby), with None for the marker and explicit line breaks intact."""
    before, marker, after = parts
    start, end = len(before), len(before) + len(marker)
    spans = plan.get("segments") or ()
    if "".join(span["surface"] for span in spans) != before + marker + after:
        spans = ({"surface": before + marker + after},)
    offset = 0
    for span in spans:
        text = span["surface"]
        ruby = _annotation_text(span)
        if ruby and (offset >= end or offset + len(text) <= start):
            yield text, ruby
        else:
            for match in _UNIT.finditer(text):
                i = offset + match.start()
                char = match[0]
                if i == start:
                    yield None, ""
                elif (i < start or i >= end) and char != "\r":
                    yield char, ""
        offset += len(text)


def _lines(cells, available, draft_width):
    """Keep punctuation with its preceding word, even after a very long entry."""
    line, used = [], 0
    for index, (surface, natural, newline) in enumerate(cells):
        if newline and line:
            yield line
            line, used = [], 0
        width = min(available, natural if surface is not None else draft_width)
        if line and used + width > available:
            previous, last = line[-1]
            closing = surface and surface[0] in "。、，．！？!?」』）】"
            if closing and cells[previous][0] is None and width + 48 <= available:
                last = min(last, available - width)
            if (closing or cells[previous][0] in ("「", "『", "（", "【")) and last + width <= available:
                if len(line) > 1:
                    yield line[:-1]
                line, used = [(previous, last)], last
            else:
                yield line
                line, used = [], 0
        line.append((index, width))
        used += width
    if line:
        yield line


class GapPack(Pack):
    """Lay out flat siblings in measured lines. A line break never detaches the focused EditText."""

    def _layout_children(self, available_width, available_height, use_all_width, use_all_height):
        node = self._applicator.node
        width = max(1, int(available_width))
        top = 0
        children = node.children
        for line in _lines(node._gap_cells, width, node._gap_width):
            left = height = 0
            for index, allocated in line:
                child = children[index]
                child.style._layout_node(allocated, 0, True, False)
                # The backend's default minimum for a standalone text input
                # must not push the next word off the sentence.
                child.layout.content_width = allocated
                child.layout.content_left = left
                left += allocated
                height = max(height, child.layout.content_height)
            # EditText reserves space for the underline below the baseline.
            inset = 8 if len(line) > 1 and any(node._gap_cells[i][0] is None for i, _ in line) else 0
            for index, _ in line:
                layout = children[index].layout
                layout.content_top = top + height - layout.content_height
                if node._gap_cells[index][0] is None:
                    layout.content_top += inset
            top += height + inset + 6
        return 0, width, top, top


GapPack._PROPERTIES = Pack._PROPERTIES.copy()
GapPack._ALL_PROPERTIES = Pack._ALL_PROPERTIES.copy()


def inline_gap(u, field, gap, role):
    from .ui_components import mark_native_answer as mark
    parts, prompt = gap
    fragment = prompt._feedback_fragment
    plan = fragment["plan"]
    scale = font_scale()
    size = max(24, fragment.get("font_size", 20))
    ruby_size = max(11, size * .55)
    widgets, cells = [], []
    newline = False
    for text, ruby in _cells(parts, plan):
        if text == "\n":
            newline = True
            continue
        if text is None:
            widget, width = field, 0
        else:
            width = ceil(max(_text_width(text, size, scale), _text_width(ruby, ruby_size, scale))
                         + (max(4, 4 * scale) if ruby else 2))
            body = u.label(text, size=size, text_role=role, text_align="center", margin_bottom=0, wrap=False)
            mark(body, size=size)
            widget = u.col(u.label(ruby, size=ruby_size, text_role="study", color=u.MUTED,
                                   text_align="center", margin_bottom=0, wrap=False), body) if ruby else body
            if ruby:
                mark(body, reading=ruby)
                mark(widget, children=(body,), inline_surface=body)
        cells.append((text, width, newline))
        widgets.append(widget)
        newline = False

    block = u.col(*widgets, _pack=GapPack, margin_bottom=4)
    block._feedback_fragment = fragment
    block._prompt_support = plan
    block._gap_cells = cells
    block._gap_width = 64

    def resize(raw):
        # No expected answer or accepted variants participate in sizing.
        width = editor_width(field, raw)
        if width is None:
            width = ceil(max(_text_width(text, 18, scale) for text in (raw, field.placeholder or ""))) + 16
        block._gap_width = max(64, width)
        if getattr(block, "parent", None) is not None:
            block.refresh()

    resize(field.value or "")
    return block, resize

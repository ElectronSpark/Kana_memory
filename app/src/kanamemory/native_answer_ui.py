"""Publish the current answer controls to Android's native answer layout.

The retained course, check and practice bindings own all mutations. This adapter
publishes the controls those bindings expose, including their current enabled
state. It never sends an option, grade or page name back to the engine as code.
"""
from __future__ import annotations

from itertools import count

from .native_selection import selection_options


from .interaction_policy import QUESTIONS, RESULTS, SUPPORT, choice_layout


class UnsupportedControl(ValueError):
    """A retained page needs a control for which the native shell has no view."""


def refresh(app):
    if getattr(app, "page", None) in QUESTIONS | RESULTS | SUPPORT:
        from .native_ui import request_refresh
        request_refresh(app)


_PAGE_IDS = count(1)


def answer_page(app, name, children, *, answer_id=None):
    if name not in QUESTIONS | RESULTS | SUPPORT:
        return None
    capture = _AnswerPage(app, name, tuple(children), _card(app, name, answer_id))
    return capture


def compact_controls(children, indices):
    """Measure fixed buttons first. The text or ruby flow wraps in the remaining width."""
    for index, child in enumerate(children):
        if index in indices:
            child.pop("weight", None)
            child["compact"] = True
        else:
            child.setdefault("weight", 1)
    return children


def choice_panel(ui, options, role):
    """Keep labels and guarded actions together until the active host needs them."""
    panel = ui.col()
    panel._native_choices = (tuple(options), role, ui)
    panel._native_answer_dock = True
    return panel


class DeferredButton:
    """An answer action whose compatibility widget is needed only on fallback."""

    def __init__(self, text, handler, **options):
        self._text, self.handler, self.options = text, handler, options
        self.enabled = True
        self._text_role = options.get("text_role", "ui")
        self._native_answer = dict(size=options.get("font_size", 14), weight=options.get("flex", 1),
                                   style="primary" if options.get("primary") else "secondary")
        self.description = ""
        self._button = None

    @property
    def text(self):
        return self._text

    @text.setter
    def text(self, caption):
        self._text = caption
        if self._button is not None:
            self._button.text = caption

    def describe(self, value):
        self.description = value
        if self._button is not None:
            self._button._impl.native.setContentDescription(value)

    def on_press(self, widget=None):
        if self.enabled:
            return self.handler(self)

    def mount(self, ui):
        if self._button is None:
            self._button = ui.button(self.text, self.on_press, **self.options)
            if self.description:
                self.describe(self.description)
        return self._button


class _CueText:
    def __init__(self, text, **options):
        from types import SimpleNamespace
        self.text, self.options = str(text), options
        self.style = SimpleNamespace(font_size=options.get("size", 14),
                                     font_weight="bold" if options.get("bold") else "normal")
        self._text_role = options.get("text_role", "ui")
        self._label = None

    def mount(self, ui):
        if self._label is None:
            self._label = ui.label(self.text, **self.options)
        return self._label


class _CueGroup:
    """Keep expanded help and translation state across a host fallback."""

    def __init__(self, layout, children):
        self._native_answer = {"layout": layout}
        self.children = list(children)
        self._box = None

    def mount(self, ui):
        if self._box is None:
            self._ui = ui
            factory = ui.row if self._native_answer["layout"] == "row" else ui.col
            self._box = factory(*(child.mount(ui) for child in self.children))
        return self._box

    def add(self, child):
        self.children.append(child)
        if self._box is not None:
            self._box.add(child.mount(self._ui))

    def remove(self, child):
        self.children.remove(child)
        if self._box is not None:
            self._box.remove(child.mount(self._ui))

    def clear(self):
        self.children.clear()
        if self._box is not None:
            self._box.clear()


class InstructionUI:
    """The small widget interface used by question_instruction_ui."""

    current_platform = "android"
    button = DeferredButton
    label = _CueText

    def __init__(self, ui):
        self.ui = ui
        self.INK, self.MUTED = ui.INK, ui.MUTED

    def row(self, *children):
        return _CueGroup("row", children)

    def col(self, *children):
        return _CueGroup("column", children)

    def panel(self, *children):
        panel = self.ui.col()
        panel._native_answer = dict(layout="column", children=children)
        panel._answer_cue_ui = self.ui
        return panel


def button_row(ui, *actions):
    """A top-level row. Keep the same action identities over refresh and fallback."""
    row = ui.row()
    row._native_answer = dict(layout="row", children=actions)
    row._answer_button_ui = ui
    return row


def _card(app, name, identity):
    if name in {"question", "word_question", "ink_question", "feedback"}:
        from .kana_practice_runtime import attempt_key

        session, position = attempt_key(app)
        if session is not None and position is not None:
            return f"{name}.{session}.{position}"
    if name == "learning_feedback":
        from .course_answer_runtime import answer_session

        identity = (answer_session(app).question or {}).get("id")
    if identity is not None:
        return f"{name}.{identity if isinstance(identity, (str, int)) else id(identity)}"
    return None


class _AnswerPage:
    def __init__(self, app, name, children, card):
        self.app = app
        self.name = name
        self.children = children
        self.key = f"{name}.{next(_PAGE_IDS)}"
        self.card = card
        self.guard_ms = 100 if card or name in RESULTS else 0
        self._ids = count(1)
        self._identity = object()
        bridge = getattr(app, "_native_ui", None)
        self.dual = getattr(bridge, "dual_choices", False) is True
        if bridge is not None and name in QUESTIONS | RESULTS:
            # Settings can rebuild the page while the same attempt is still open.
            # Keep only its layout preference, never the old controls or callbacks.
            previous = getattr(bridge, "_choice_attempt", None)
            if name in QUESTIONS and card:
                if previous and previous[0] == card:
                    self.dual = previous[1]
                bridge._choice_attempt = (card, self.dual)
            else:
                bridge._choice_attempt = None
        self._choice_layout = None

    def defer_choice_layout(self, mount):
        self._choice_layout = mount

    def mount_compat(self):
        # Also needed when a later refresh or restoring feedback fails.
        for panel in self.children:
            cues = getattr(panel, "_answer_cue_ui", None)
            if cues is not None and not panel.children:
                for child in panel._native_answer["children"]:
                    panel.add(child.mount(cues) if isinstance(child, (_CueText, _CueGroup, DeferredButton)) else child)
            ui = getattr(panel, "_answer_button_ui", None)
            if ui is not None and not panel.children:
                panel.add(*(key.mount(ui) for key in panel._native_answer["children"]))
            choices = getattr(panel, "_native_choices", None)
            if choices is not None and not panel.children:
                options, role, ui = choices
                for label, press in options:
                    panel.add(ui.button(label, press, multiline=True, text_role=role))
        if self._choice_layout is not None:
            self._choice_layout()
            self._choice_layout = None

    def __call__(self):
        from .native_ui import Page, node
        self.node = node
        self.actions, self.edits, self.images = {}, {}, {}
        self.verdict = self.verdict_id = self.reference = ""
        self.review_allowed = False
        self.advance = {}
        self.banks = {}
        body, dock = [], []
        targets = {id(target) for child in self.children for target in getattr(child, "_answer_targets", ())}
        try:
            for widget in self.children:
                in_dock = (getattr(widget, "_answer_dock", False)
                           or getattr(widget, "_native_answer_dock", False))
                converted, extracted = self._control(widget)
                dock.extend(extracted)
                if converted is not None:
                    if self._dock_bank(widget, converted, dock):
                        continue
                    single_button = id(widget) in targets and len(targets) == 1 and converted["kind"] == "button"
                    target = id(widget) in targets and (len(targets) > 1 or single_button)
                    if getattr(widget, "_native_answer_pin", False) or single_button:
                        converted["pin"] = True
                    if getattr(widget, "_native_answer_before_bank", False):
                        dock.insert(0, converted)
                    elif in_dock or target:
                        dock.append(converted)
                    else:
                        body.append(converted)
        except UnsupportedControl:
            return None
        for group in self.banks.values():
            choice_layout(group, self.dual)
        if self.advance:
            dock.append(node("row", pin=True, children=[self.advance[role] for role in ("more", "reveal", "clear", "backspace", "submit")
                                                        if role in self.advance]))
        # The platform uses the dock's natural size, which allows the body to
        # scroll on a short display. Large multi-row forms remain in the body.
        return Page(body=body, actions=self.actions, edits=self.edits, dock=dock,
                    key=self.key, card=self.card or "", guard_ms=self.guard_ms, layout="answer", images=self.images,
                    verdict=self.verdict, verdict_id=self.verdict_id, reference=self.reference,
                    review_allowed=self.review_allowed)

    def _dock_bank(self, widget, item, dock):
        bank = getattr(widget, "_native_answer", {}).get("bank")
        if bank is None:
            return False
        if bank not in self.banks:
            group = self.node("grid", f"{item['id']}.bank", children=[])
            self.banks[bank] = group
            dock.append(group)
        self.banks[bank]["children"].append(item)
        return True

    def _id(self, widget):
        previous = getattr(widget, "_native_answer_identity", ())
        if previous and previous[0] is self._identity:
            return previous[1]
        name = (getattr(widget, "_native_answer_key", None) or getattr(widget, "_native_answer", {}).get("key")
                or type(widget).__name__.lower())
        identity = f"answer.{name}.{next(self._ids)}"
        widget._native_answer_identity = (self._identity, identity)
        return identity

    def _control(self, widget):
        if (getattr(widget, "visible", True) is False
                or str(getattr(getattr(widget, "style", None), "display", "")) == "none"):
            return None, []
        accessibility = _accessibility(widget)
        item, dock = self._project(widget, accessibility)
        if item is not None:
            item.update(accessibility)
            forms = getattr(widget, "_forms_spec", None)
            if forms:
                help_text = forms.get("answerHelp")
                if help_text:
                    self.actions["forms.help"] = lambda: self.app.alert(help_text)
                item["forms"] = forms
                for key in ("weight", "gap", "center", "padding"):
                    if key in forms:
                        item[key] = forms[key]
        return item, dock

    def _project(self, widget, accessibility):
        meta = getattr(widget, "_native_answer", {})
        choices = getattr(widget, "_native_choices", None)
        if choices is not None:
            options, role, _ = choices
            identity = self._id(widget)
            buttons = []
            ruby = any("（" in label or "(" in label for label, _ in options)
            for index, (label, callback) in enumerate(options):
                key = f"{identity}.choice.{index}"
                self.actions[key] = callback
                buttons.append(self.node("button", key, text=label, enabled=True, style="secondary",
                                         selected=False, description="", size=18 if role == "study" else 16,
                                         study=role == "study",
                                         **({"choiceRuby": True, "height": 60} if ruby else {}),
                                         weight=1, repeatable=False))
            group = self.node("grid", identity, children=buttons)
            choice_layout(group, self.dual)
            return group, []
        kind = next((base.__name__ for base in type(widget).__mro__ if base.__name__ in _CONTROLS), None)
        if kind == "Button" or isinstance(widget, DeferredButton):
            identity = self._id(widget)
            enabled = bool(widget.enabled)
            text = _text(widget)

            def press():
                if not widget.enabled or (meta.get("same_caption") and _text(widget) != text):
                    return None
                result = widget.on_press()
                if callable(getattr(result, "add_done_callback", None)):
                    result.add_done_callback(lambda _: refresh(self.app))
                    return None
                return result

            if enabled:
                self.actions[identity] = press
            style = meta.get("style", "secondary")
            item = self.node("button", identity, text=text, style=style, enabled=enabled,
                             selected=meta.get("selected", False), description=_description(widget),
                             size=meta.get("size", 16), study=getattr(widget, "_text_role", "ui") == "study",
                             weight=meta.get("weight", 1), repeatable=meta.get("repeatable", False))
            key = meta.get("key") or ""
            if str(key).startswith("spelling.key."):
                item.update(size=21, height=55)
            elif key in ("spelling.mode", "spelling.group", "spelling.undo", "spelling.clear"):
                item.update(style="quiet", size=14)
            if role := meta.get("advance"):
                self.advance[role] = item
                return None, []
            return item, []
        if kind in ("TextInput", "MultilineTextInput", "PasswordInput"):
            if kind == "PasswordInput":
                raise UnsupportedControl(kind)
            identity = self._id(widget)
            readonly = bool(widget.readonly or not widget.enabled)
            submit = None
            if not readonly:
                self.edits[identity] = lambda edit: _edit(widget, edit)
                if confirm := getattr(widget, "_native_answer_confirm", None):
                    submit = f"{identity}.submit"
                    self.actions[submit] = confirm
            selection = getattr(widget, "_native_answer_selection", None)
            preview = getattr(widget, "_native_answer_preview", None)
            force_text = getattr(widget, "_native_answer_force_text", False)
            if force_text:
                widget._native_answer_force_text = False
            return self.node("field", identity, text=widget.value or "", hint=widget.placeholder or "",
                             answer=True, answerInput=bool(meta.get("answer_input")), readonly=readonly,
                             multiline=kind == "MultilineTextInput", submit=submit,
                             focus="editor" if not readonly and getattr(widget, "_native_answer_focus", False) else "none",
                             inline=meta.get("inline", False), latin=meta.get("latin", False), forceText=force_text,
                             **({"aboveKeys": True} if readonly and meta.get("above_keys") and not meta.get("inline") else {}),
                             **({"romajiSource": preview} if preview is not None else {}),
                             **({"selectionStart": selection[0], "selectionEnd": selection[1]} if selection else {})), []
        if kind == "Label" or isinstance(widget, _CueText):
            if not (text := _text(widget)) and not (meta.get("placeholder") or accessibility.get("live")):
                return None, []
            return self._label(widget, text, meta), []
        if kind == "Selection":
            identity = self._id(widget)
            if len(widget.items) > 12:
                raise UnsupportedControl(kind)
            options = []
            for index, (value, title, selected) in enumerate(selection_options(widget)):
                action = f"{identity}.{index}"
                if widget.enabled:
                    self.actions[action] = lambda option=value: setattr(widget, "value", option)
                options.append(self.node("button", action, text=title, enabled=widget.enabled,
                                         selected=selected, style="secondary"))
            return self.node("flow", identity, children=options), []
        if kind == "Switch":
            identity = self._id(widget)
            if widget.enabled:
                self.actions[identity] = lambda: setattr(widget, "value", not widget.value)
            return self.node("checkbox", identity, text=_text(widget), checked=bool(widget.value),
                             enabled=bool(widget.enabled)), []
        if kind == "Canvas" and self.name in {"ink_question", "free_ink"}:
            from . import ink_runtime

            identity = self._id(widget)
            w, h = ink_runtime.ink_dimensions(self.app)

            def stroke(event):
                points = event.get("points", [])
                if not points or not 0 < event.get("width", 0) or not 0 < event.get("height", 0):
                    return
                ink_runtime.ink_resize(self.app, widget, event["width"], event["height"])
                ink_runtime.ink_touch_batch(self.app, widget, "down", points[:1])
                ink_runtime.ink_touch_batch(self.app, widget, "up", points[1:])

            enabled = not ink_runtime.is_busy(self.app)
            if enabled:
                self.edits[identity] = stroke
            return self.node("ink", identity, inkWidth=w, inkHeight=h, enabled=enabled,
                             strokes=ink_runtime.strokes(self.app), description="假名手写区"), []
        if kind == "Canvas":
            if vector := vector_node(widget, self._id(widget)):
                return vector, []
        if kind == "ImageView":
            return image_node(widget, self._id(widget), self.images), []
        if kind in ("ActivityIndicator", "ProgressBar"):
            return self.node("progress", self._id(widget), value=getattr(widget, "value", 0) or 0,
                             max=getattr(widget, "max", 0) or 0), []
        if kind == "Divider":
            return self.node("divider"), []
        if kind == "ScrollContainer":
            if widget.content is None:
                return None, []
            return self._control(widget.content)
        if kind != "Box" and not isinstance(widget, _CueGroup):
            raise UnsupportedControl(type(widget).__name__)
        return self._box(widget, meta)

    def _label(self, widget, text, meta):
        size = float(meta.get("size") or getattr(widget.style, "font_size", 14) or 14)
        bold = str(getattr(widget.style, "font_weight", "normal")) == "bold"
        style = meta.get("style") or ("prompt" if size >= 20 else "title" if bold else "caption" if size < 14 else "body")
        highlight = _ranges(text, getattr(widget, "_example_highlights", ()))
        links = []
        binding = getattr(widget, "_kana_link_state", None)
        if binding and binding["text"] == text:
            for index, (start, end, target) in enumerate(binding["offsets"]):
                identity = f"{self._id(widget)}.link.{index}"

                def follow(target=target):
                    if widget._kana_link_state is binding:
                        return binding["callback"](target)
                    return None

                self.actions[identity] = follow
                links.append({"start": start, "end": end, "id": identity})
        resolved = []
        prose = getattr(widget, "_lesson_prose", False)
        if (prose or self.name in RESULTS or self.name == "learning_feedback_detail") and ("（" in text or "(" in text):
            from toga.platform import current_platform
            resolved = resolved_readings(widget, text, current_platform)
        cue_ruby = self.name == "learning_question" and not prose and "（" in text and not links and not highlight
        return self.node("text", self._id(widget), text=text, style=style, bold=bold,
                         **({"cueRuby": True} if cue_ruby else {}),
                         study=getattr(widget, "_text_role", "ui") == "study", highlight=highlight, links=links,
                         weight=meta.get("weight", 1), size=size, description=_description(widget),
                         **({"resolvedReadings": resolved} if resolved else {}),
                         **({"reading": meta["reading"]} if meta.get("reading") else {}))

    def _box(self, widget, meta):
        if verdict := meta.get("verdict"):
            self.verdict = verdict[0]
            self.verdict_id = self._id(widget)
            self.reference = meta.get("reference", "")
            self.review_allowed = meta.get("review_allowed", True)
            return verdict_node(self.verdict_id, verdict), []
        if cells := meta.get("annotation_cells"):
            # Project the original labels, preserving their links, highlight
            # offsets and explicit newlines. Let Android wrap to actual width.
            parts = []
            for surface, reading, new_line in cells:
                label = surface if surface is not None else reading
                item = self._label(label, _text(label), getattr(label, "_native_answer", {}))
                item.update(breakBefore=new_line)
                if surface is None:
                    item.update(style="pitch_mark", center=True)
                elif reading is not None:
                    item.update(reading=_text(reading), readingSize=float(reading.style.font_size),
                                pitchMark=meta.get("pitch_contour", False))
                parts.append(item)
            headings = [self._label(h, _text(h), getattr(h, "_native_answer", {}))
                        for h in meta.get("annotation_headings", ())]
            flow = self.node("flow", self._id(widget), children=parts)
            return (self.node("column", children=[*headings, flow]) if headings else flow), []
        if segments := meta.get("ruby"):
            highlights = getattr(widget, "_practice_target_spans", ()) or getattr(widget, "_cloze_selected_spans", ())
            size = meta.get("ruby_size", 26)
            parts = ruby_nodes(segments, highlights=highlights, size=size, bold=meta.get("ruby_bold", True))
            return self.node("flow", self._id(widget), children=parts), []
        if sentence := meta.get("sentence"):
            return self._sentence(widget, *sentence), []
        if cells := getattr(widget, "_gap_cells", ()):
            converted = []
            dock = []
            for child, (_, _, line_break) in zip(widget.children, cells):
                child = getattr(child, "_native_answer", {}).get("inline_surface", child)
                item, extracted = self._control(child)
                dock.extend(extracted)
                if item is not None:
                    item["breakBefore"] = line_break
                    converted.append(item)
            return self.node("flow", self._id(widget), children=converted), dock
        rendered, dock = [], []
        flow = meta.get("layout") == "flow"
        children = meta.get("children") or (_row_items(widget) if flow else widget.children)
        first = meta.get("first")
        if first is not None and first in children:
            children = [first, *(child for child in children if child is not first)]
        for child in children:
            item, extracted = self._control(child)
            dock.extend(extracted)
            if item is None:
                if meta.get("table_row"):
                    rendered.append(self.node("spacer", dp=48, weight=1))
                continue
            if meta.get("table_row"):
                item["weight"] = 1
            if getattr(child, "_native_answer_pin", False):
                item["pin"] = True
            if self._dock_bank(child, item, dock):
                continue
            if getattr(child, "_native_answer_dock", False):
                dock.append(item)
            else:
                rendered.append(item)
        if not rendered:
            return None, dock
        layout = meta.get("layout") or ("row" if str(getattr(widget.style, "direction", "")) == "row" else "column")
        layout_args = meta.get("layout_args", {})
        if meta.get("trailing_speaker") and len(rendered) == 2:
            compact_controls(rendered, (1,))
            layout_args = {"align": "top", **layout_args}
        if layout == "answer_table":
            rendered = [self.node("column", children=rendered)]
        return self.node(layout, self._id(widget), children=rendered, **layout_args), dock

    def _sentence(self, widget, text, ranges, slots):
        parts, offset = [], 0
        for start, end, key in (*ranges, (len(text), len(text), None)):
            parts.extend(ruby_nodes(({"surface": text[offset:start]},)))
            if key is not None:
                slot, _ = self._control(slots[key])
                if text[offset:start].endswith("\n"):
                    slot["breakBefore"] = True
                parts.append(slot)
            offset = end
        return self.node("flow", self._id(widget), children=parts)


def _row_items(widget):
    for row in widget.children:
        if type(row).__name__ == "Box" and str(getattr(row.style, "direction", "")) == "row":
            yield from row.children
        else:
            yield row


_CONTROLS = frozenset({"Box", "Button", "TextInput", "MultilineTextInput", "PasswordInput", "Label",
                       "ActivityIndicator", "ProgressBar", "Divider", "ScrollContainer", "Selection", "Switch",
                       "Canvas", "ImageView"})


def _text(widget):
    native = getattr(getattr(widget, "_impl", None), "native", None)
    if callable(getattr(native, "getText", None)):
        return str(native.getText())
    return str(widget.text or "")


def _description(widget):
    if isinstance(widget, DeferredButton):
        return widget.description
    native = getattr(getattr(widget, "_impl", None), "native", None)
    getter = getattr(native, "getContentDescription", None)
    return str(getter() or "") if callable(getter) else ""


def _accessibility(widget):
    native = getattr(getattr(widget, "_impl", None), "native", None)
    result = {}
    region = getattr(native, "getAccessibilityLiveRegion", None)
    if callable(region):
        value = region()
        if value == 1:
            result["live"] = "polite"
        elif value == 2:
            result["live"] = "assertive"
    heading = getattr(native, "isAccessibilityHeading", None)
    if callable(heading) and heading() is True:
        result["heading"] = True
    return result


def _ranges(text, spans):
    return [[len(text[:span[point]].encode("utf-16-le")) // 2 for point in ("start", "end")]
            for span in spans if text[span["start"]:span["end"]] == span["quote"]]


def resolved_readings(widget, text, platform):
    """Only carry annotations that the original Android label actually resolved."""
    if platform != "android" or ("（" not in text and "(" not in text):
        return []
    native = getattr(getattr(widget, "_impl", None), "native", None)
    if native is None:
        return []
    import json
    from java import jclass
    bridge = jclass("org.example.kanamemory.KanaRubySpan")
    ranges = json.loads(str(bridge.exportReadings(native, text)))
    if ranges:
        from .card_quote_readings import optional_piece
        # A known word may have its reading switched off. A following
        # optional particle must not become that word's reading instead.
        return [span for span in ranges if not optional_piece(span[2], span[3])]
    return ranges


def verdict_node(key, verdict):
    from .native_ui import node

    state, symbol, caption, description = verdict
    title = {"incorrect": "回答错误", "correct": "回答正确", "assisted": "已用提示", "ungraded": "未评分"}[state]
    if state in {"incorrect", "correct"} and caption:
        caption = f"{title} · {caption}"
    return node("text", key, text=f"{symbol}  {caption or title}", style="result_" + state,
                size=19 if state == "incorrect" else 16, bold=True, live="polite", description=description)


def ruby_nodes(segments, *, style="prompt", highlights=(), size=None, bold=None):
    from .furigana_ui import _annotation_text, _prompt_units, _segment_size
    from .native_ui import node

    parts, next_line, offset = [], False, 0
    for segment in segments:
        reading = _annotation_text(segment)
        surface_size = _segment_size(segment, size)
        for surface in _prompt_units(segment, reading):
            end = offset + len(surface)
            if surface == "\n":
                next_line = True
            elif surface != "\r":
                ranges = []
                for span in highlights:
                    start, stop = max(offset, span["start"]), min(end, span["end"])
                    if start < stop:
                        ranges.append([len(surface[:point - offset].encode("utf-16-le")) // 2 for point in (start, stop)])
                parts.append(node("text", text=surface, reading=reading, style=style,
                                  study=True, highlight=ranges, breakBefore=next_line))
                if surface_size is not None:
                    parts[-1].update(size=surface_size, readingSize=max(10, round(surface_size * 0.52, 1)))
                if bold is not None:
                    parts[-1]["bold"] = bold
                next_line = False
            offset = end
    return parts


def _edit(widget, edit):
    if not widget.enabled or widget.readonly:
        return
    widget._native_answer_composing = edit.get("composing_start", -1) >= 0
    if not widget._native_answer_composing and getattr(widget, "_native_composition_notice", None) is not None:
        from .ui_components import clear_composing_submission_notice

        clear_composing_submission_notice(widget)
    if handler := getattr(widget, "_native_answer_edit", None):
        handler(edit)
    else:
        text = edit["text"][:10000]
        if text != widget.value:
            widget.value = text


def image_node(widget, identity, images):
    """Share the decoded app-owned bitmap with the current native scene in memory."""
    from .native_ui import node

    bitmap = getattr(getattr(getattr(widget, "image", None), "_impl", None), "native", None)
    if bitmap is None:
        return None
    images[identity] = bitmap
    size = {}
    for name in ("width", "height"):
        value = getattr(widget.style, name, None)
        if isinstance(value, (int, float)) and value > 0:
            size[name] = int(value)
    description = getattr(widget, "_native_image_description", None) or _description(widget)
    return node("answer_image", identity, description=description, **size)


def vector_node(widget, identity):
    from .native_ui import node

    scene = _vector(widget)
    return node("answer_vector", identity, **scene, description=_description(widget)) if scene is not None else None


def _vector(widget):
    if scene := getattr(widget, "_pitch_scene", None):
        layout = scene["layout"]
        return dict(width=layout.get("content_width", layout["width"]), height=scene["height"],
                    elements=scene["elements"])
    if scene := getattr(widget, "_diagram_scene", None):
        return {name: scene[name] for name in ("width", "height", "elements")}
    if scene := getattr(widget, "_prosody_layout", None):
        colors = ("#175E55", "#935121", "#4356A0", "#824467")
        elements = []
        for unit in scene["units"]:
            color = colors[unit["color_index"]]
            for first, second in zip(unit["points"], unit["points"][1:]):
                elements.append(dict(kind="line", color=color, weight=2.5,
                                     x1=first[0], y1=first[1], x2=second[0], y2=second[1]))
            elements.append(dict(kind="text", text=unit["text"], x=unit["x"], baseline_y=unit["y"],
                                 size=unit["font_size"], color=color, family="serif"))
        return dict(width=scene["width"], height=scene["height"], elements=elements)
    return None

"""Bind existing form controls inside Android pages that share a desktop form controller."""
from functools import partial

import toga
from toga.platform import current_platform

from .native_study_pages import StudyPage, caption, form, native_args, node
from .native_answer_ui import (
    _accessibility, _description, _ranges, _text, compact_controls, image_node, resolved_readings, vector_node,
)
from .native_selection import selection_options


class UnsupportedWidget(ValueError):
    """Use the original complete page when a control has no native projection."""


def form_args(page_id, widgets, *, heading=None):
    def source():
        page = StudyPage()
        try:
            parts = widget_parts(page, widgets, page_id)
        except UnsupportedWidget:
            return None
        # Keep a form's sole final primary action within reach. Preserve contextual
        # controls, previews and multi-step decisions in their original positions.
        dock = []
        if (parts and parts[-1].get("kind") == "button" and parts[-1].get("style") == "primary"
                and not any(item.get("style") == "primary" for item in parts[:-1])):
            dock = [parts.pop()]
        if heading:
            parts = [form(heading, *parts)]
        return page.page(parts, dock=dock)

    return native_args(source)


def widget_parts(page, widgets, namespace):
    result = []
    for widget in widgets:
        item = widget_part(page, widget, namespace)
        if item is not None:
            result.append(item)
    return result


def widget_part(page, widget, namespace):
    if not getattr(widget, "visible", True):
        return None
    key = f"{namespace}.{widget.id}"
    enabled = bool(getattr(widget, "enabled", True))
    meta = getattr(widget, "_native_answer", {})
    if isinstance(widget, toga.Button):
        def press():
            if widget.enabled and callable(widget.on_press):
                return widget.on_press()

        return {**page.button(key, _text(widget), press, enabled=enabled,
                              selected=meta.get("selected", False), style=meta.get("style", "secondary"),
                              description=_description(widget)),
                "repeatable": meta.get("repeatable", False)}
    if isinstance(widget, toga.Label):
        value = _text(widget)
        accessibility = _accessibility(widget)
        if not value and not accessibility.get("live"):
            return None
        style = "title" if str(widget.style.font_weight) == "bold" else "body"
        links = []
        link_state = getattr(widget, "_kana_link_state", None)
        if link_state and link_state.get("text") == value:
            for index, (start, end, kana_id) in enumerate(link_state.get("offsets", ())):
                action = f"{key}.link.{index}"
                def follow(target=kana_id):
                    if widget._kana_link_state is link_state:
                        return link_state["callback"](target)
                    return None
                page.actions[action] = follow
                links.append({"start": start, "end": end, "id": action})
        resolved = resolved_readings(widget, value, current_platform)
        return node("text", key, text=value, style=style, reading=meta.get("reading", ""),
                    highlight=_ranges(value, getattr(widget, "_example_highlights", ())),
                    teachingHighlight=bool(getattr(widget, "_example_emphasis_color", "")),
                    study=getattr(widget, "_text_role", "ui") == "study", description=_description(widget),
                    links=links, **({"resolvedReadings": resolved} if resolved else {}), **accessibility)
    if isinstance(widget, toga.Switch):
        return page.check(key, str(widget.text), bool(widget.value), partial(set_value, widget, not widget.value),
                          enabled=enabled)
    if isinstance(widget, toga.Selection):
        options = selection_options(widget)
        title = next((title for _, title, selected in options if selected), "选择")
        return node("study_choices", key, title=title, children=[
            page.button(f"{key}.{index}", title, partial(set_value, widget, value), enabled=enabled, selected=selected)
            for index, (value, title, selected) in enumerate(options)
        ])
    if key in page.private_fields:
        callback, hint, revision = page.private_fields[key]
        page.inputs[key] = callback
        return node("field", key, text="", hint=hint, password=True, sensitive=True,
                    revision=revision, enabled=enabled)
    if isinstance(widget, toga.PasswordInput) or getattr(widget, "_feedback_sensitive", False):
        raise UnsupportedWidget(type(widget).__name__)
    if isinstance(widget, (toga.TextInput, toga.MultilineTextInput)):
        readonly = getattr(widget, "readonly", False)
        if readonly or not enabled:
            return node("text", key, text=str(widget.value or ""), style="body", selectable=readonly)
        submit = None
        on_confirm = getattr(widget, "on_confirm", None)
        if callable(on_confirm) and getattr(on_confirm, "_raw", on_confirm) is not None:
            submit = key + ".confirm"
            page.actions[submit] = on_confirm
        field = page.field(key, str(widget.value or ""), partial(set_value, widget),
                           hint=str(widget.placeholder or ""), submit=submit,
                           multiline=isinstance(widget, toga.MultilineTextInput))
        if meta.get("answer_input"):
            field["answerInput"] = True
        return field
    if isinstance(widget, toga.ScrollContainer):
        return widget_part(page, widget.content, namespace) if widget.content is not None else None
    if isinstance(widget, toga.ActivityIndicator):
        return caption("正在准备…") if widget.running else None
    if isinstance(widget, toga.Divider):
        return node("divider")
    if isinstance(widget, toga.ProgressBar):
        return node("progress", key, value=widget.value or 0, max=widget.max or 0)
    if isinstance(widget, toga.ImageView):
        return image_node(widget, key, page.images)
    if isinstance(widget, toga.Canvas):
        if vector := vector_node(widget, key):
            return vector
        raise UnsupportedWidget(type(widget).__name__)
    if not isinstance(widget, toga.Box):
        raise UnsupportedWidget(type(widget).__name__)
    if verdict := meta.get("verdict"):
        from .native_answer_ui import verdict_node
        return verdict_node(key, verdict)
    if segments := meta.get("ruby"):
        from .native_answer_ui import ruby_nodes
        highlights = getattr(widget, "_practice_target_spans", ()) or getattr(widget, "_cloze_selected_spans", ())
        return node("flow", key, children=ruby_nodes(segments, style="body", highlights=highlights,
                    size=meta.get("ruby_size"), bold=meta.get("ruby_bold")))
    if cells := meta.get("annotation_cells"):
        parts = [_annotation_cell(page, namespace, cell, meta.get("pitch_contour", False)) for cell in cells]
        flow = node("flow", key + ".readings", children=parts)
        headings = widget_parts(page, meta.get("annotation_headings", ()), namespace)
        return node("column", key, children=[*headings, flow]) if headings else {**flow, "id": key}
    if getattr(widget, "_kana_browse_row", False):
        cells = [widget_part(page, child, namespace) or node("spacer", dp=1) for child in widget.children]
        return node("row", key, children=[{"weight": 0.8 if index == 0 else 1, "gap": 1, **cell}
                                          for index, cell in enumerate(cells)])
    pairs = [(child, part) for child in widget.children
             if (part := widget_part(page, child, namespace)) is not None]
    children = [part for _, part in pairs]
    if not children:
        return None
    horizontal = str(getattr(widget.style, "direction", "")) == "row" and len(children) <= 3
    if horizontal and any(part["kind"] in {"text", "flow", "column"} for part in children):
        compact = [i for i, (child, part) in enumerate(pairs) if part["kind"] == "button"
                   and isinstance(getattr(child.style, "width", None), (int, float))]
        if compact:
            return node("row", key, align="top", children=compact_controls(children, compact))
    if horizontal and len(children) == 2 and getattr(widget, "_origin_pair", False):
        return node("row", key, align="top", children=[{"weight": 1, **part} for part in children])
    return node("row" if horizontal else "column", key,
                children=[{"weight": 1, **child} for child in children] if horizontal else children)


def _annotation_cell(page, namespace, cell, pitch):
    surface, annotation, new_line = cell
    if surface is None:
        mark = widget_part(page, annotation, namespace)
        return {**mark, "style": "pitch_mark", "size": _label_size(annotation), "center": True}
    result = widget_part(page, surface, namespace)
    result.update(size=_label_size(surface), breakBefore=new_line)
    if annotation is not None:
        result.update(reading=_text(annotation), readingSize=_label_size(annotation), pitchMark=pitch)
    return result


def _label_size(widget):
    size = getattr(widget.style, "font_size", 14)
    return float(size) if isinstance(size, (int, float)) else 14.0


def set_value(widget, value):
    if not widget.enabled or getattr(widget, "readonly", False) or widget.value == value:
        return
    # Toga widget setters dispatch their existing on_change handler.
    widget.value = value

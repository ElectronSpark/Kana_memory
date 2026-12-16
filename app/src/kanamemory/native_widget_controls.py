"""Bind existing form controls inside Android pages that share a desktop form controller."""
from functools import partial

import toga

from .native_study_pages import StudyPage, caption, form, native_args, node
from .native_answer_ui import _accessibility, _description, _ranges, _text, image_node, vector_node


class UnsupportedWidget(ValueError):
    """Use the original complete page when a control has no native projection."""


def form_args(page_id, widgets, *, heading=None):
    def source():
        page = StudyPage()
        try:
            parts = widget_parts(page, widgets, page_id)
        except UnsupportedWidget:
            return None
        if heading:
            parts = [form(heading, *parts)]
        return page.page(parts)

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

        return page.button(key, _text(widget), press, enabled=enabled,
                           selected=meta.get("selected", False), style=meta.get("style", "secondary"),
                           description=_description(widget))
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
        return node("text", key, text=value, style=style, reading=meta.get("reading", ""),
                    highlight=_ranges(value, getattr(widget, "_example_highlights", ())),
                    study=getattr(widget, "_text_role", "ui") == "study", description=_description(widget),
                    links=links, **accessibility)
    if isinstance(widget, toga.Switch):
        return page.check(key, str(widget.text), bool(widget.value), partial(set_value, widget, not widget.value),
                          enabled=enabled)
    if isinstance(widget, toga.Selection):
        values = tuple(widget.items)
        return node("study_choices", key, title=str(widget.value or "选择"), children=[
            page.button(f"{key}.{index}", str(value), partial(set_value, widget, value), enabled=enabled,
                        selected=widget.value == value)
            for index, value in enumerate(values)
        ])
    if key in page.private_fields:
        callback, hint, revision = page.private_fields[key]
        page.inputs[key] = callback
        return node("field", key, text="", hint=hint, password=True, sensitive=True,
                    revision=revision, enabled=enabled)
    if isinstance(widget, toga.PasswordInput) or getattr(widget, "_feedback_sensitive", False):
        raise UnsupportedWidget(type(widget).__name__)
    if isinstance(widget, (toga.TextInput, toga.MultilineTextInput)):
        if getattr(widget, "readonly", False) or not enabled:
            return caption(str(widget.value or ""), "body")
        submit = None
        on_confirm = getattr(widget, "on_confirm", None)
        if callable(on_confirm):
            submit = key + ".confirm"
            page.actions[submit] = on_confirm
        return page.field(key, str(widget.value or ""), partial(set_value, widget),
                          hint=str(widget.placeholder or ""), submit=submit,
                          multiline=isinstance(widget, toga.MultilineTextInput))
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
    if segments := meta.get("ruby"):
        from .native_answer_ui import ruby_nodes
        return node("flow", key, children=ruby_nodes(segments, style="body"))
    if getattr(widget, "_kana_browse_row", False):
        cells = [widget_part(page, child, namespace) or node("spacer", dp=1) for child in widget.children]
        return node("row", key, children=[{"weight": 0.8 if index == 0 else 1, "gap": 1, **cell}
                                          for index, cell in enumerate(cells)])
    children = widget_parts(page, widget.children, namespace)
    if not children:
        return None
    horizontal = str(getattr(widget.style, "direction", "")) == "row" and len(children) <= 3
    return node("row" if horizontal else "column", key,
                children=[{"weight": 1, **child} for child in children] if horizontal else children)


def set_value(widget, value):
    if not widget.enabled or getattr(widget, "readonly", False) or widget.value == value:
        return
    # Toga widget setters dispatch their existing on_change handler.
    widget.value = value

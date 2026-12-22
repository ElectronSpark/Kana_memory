"""Presentation hints for existing widgets. No actions or storage in native artwork."""
from .. import ui_components as u
from .ui import button, pinned


def style(widget, role, **data):
    widget._forms_spec = dict(role=role, **data)
    return widget


def note(text, size=15, role="muted", *, bold=False, **data):
    return style(u.label(text, size=size, bold=bold), role, **data)


def box(*items, role="paper", **data):
    return style(u.col(*items), role, **data)


def link(title, action, role="link", **data):
    return style(button(title, action, quiet=True), role, **data)


def heading(title, label, action):
    return u.row(note(title, 18, "ink", bold=True, weight=2), link(label, action))


def bar(done, total, trying=0):
    return note(f"{done} / {total}", role="bar", done=done, total=total, trying=trying)


def footer(primary, action, secondary=None, *, enabled=True):
    main = style(button(primary, action, primary=True, enabled=enabled), "main", weight=1.8)
    return pinned(u.row(secondary, main) if secondary else main)


def pager(book, page, count, move):
    """The native host animates only adjacent renders of the same book."""
    def arrow(title, delta):
        btn = link(title, lambda: move(page + delta), "link")
        btn.enabled = 0 <= page + delta < count
        return btn
    dots = "".join("●" if n == page else "○" for n in range(count))
    center = note(f"{page+1} / {count}\n{dots}", 12, "accent", center=True, weight=2)
    return style(u.row(arrow("上一页", -1), center, arrow("下一页", 1)),
                 "pager", book=book, page=page)


def tile(name, callback, selected, symbol=""):
    return style(button(name, callback, selected=selected), "tile" if symbol else "option", symbol=symbol)


def switch(label, enabled, callback):
    return link(label, callback, "switch", on=enabled)


def roman_switch(drill, refresh):
    enabled = getattr(drill.app, "_forms_roman", True)

    def toggle():
        drill.app._forms_roman = not enabled
        refresh()
    return enabled, switch("罗马音", enabled, toggle)

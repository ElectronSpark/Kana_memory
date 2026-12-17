"""Keep native selections aligned with Toga's displayed titles and values."""


def selection_options(widget):
    """Return (assignable value, displayed title, selected) for each Toga row."""
    selected = widget._impl.get_selected_index()
    rows = []
    for index, item in enumerate(widget.items):
        value = item.value if widget._accessor is None else item
        rows.append((value, widget._title_for_item(item), index == selected))
    return tuple(rows)

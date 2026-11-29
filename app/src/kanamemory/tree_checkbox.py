"""Native tree checkboxes with separate selection, enrollment, and review states."""


def tree_checkbox(u, on_change, *, width=48, margin_right=6):
    factory = u.toga.Switch
    if u.current_platform == "android":
        from org.example.kanamemory import KanaTreeCheckBox
        from toga_android.widgets.switch import Switch, OnCheckedChangeListener

        class AndroidTreeSwitch(Switch):
            def create(self):
                self.native = KanaTreeCheckBox(self._native_activity)
                self.native.setOnCheckedChangeListener(OnCheckedChangeListener(self))
                self.cache_textview_defaults()

        class TreeSwitch(u.toga.Switch):
            def _create(self):
                return AndroidTreeSwitch(interface=self)

        factory = TreeSwitch
    return factory("", on_change=on_change,
                   style=u.Pack(width=width, height=48, margin_right=margin_right, margin_bottom=0))


def _apply_native_state(widget, u, visual, *, checked, enabled, description):
    handler = getattr(widget.on_change, "_raw", widget.on_change)
    widget.on_change = None
    try:
        widget.value = checked
        widget.enabled = enabled
        if u.current_platform == "android":
            native = widget._impl.native
            native.setMixed(visual == "partial")
            native.setContentDescription(description)
        elif u.current_platform == "windows" and getattr(widget, "_impl", None) is not None:
            import System.Windows.Forms as WinForms
            native = widget._impl.native
            native.ThreeState = True
            native.CheckState = (WinForms.CheckState.Indeterminate if visual == "partial" else
                                 WinForms.CheckState.Checked if widget.value else WinForms.CheckState.Unchecked)
    finally:
        widget.on_change = handler


def update_tree_checkbox(widget, u, state, counts, title):
    selectable = bool(counts["new_count"])
    checked_count = counts["added_count"] + counts["selected_count"]
    # Disabled enrolled leaves are still checked. A parent with both enrolled
    # and unselected leaves therefore keeps the normal tree's mixed indicator.
    visual = ("all" if checked_count == counts["total_count"] else "partial" if checked_count else "none") if selectable else (
        "added" if counts["total_count"] else "empty")
    widget._study_selection_state = visual
    status = {"none": "未选择", "partial": "部分已加入" if state == "none" else "部分已选", "all": "已选",
              "added": "已加入", "empty": "无内容"}[visual]
    # Native checked-change callbacks also fire for programmatic updates.
    # Never let a repaint select content or reverse a parent toggle.
    _apply_native_state(
        widget, u, visual,
        checked=visual in {"all", "added"},
        enabled=selectable,
        description=status + "，" + title,
    )


def update_review_checkbox(widget, u, status, title):
    """Paint an independent review-participation tree checkbox (checked = review, unchecked = paused)."""
    enabled = bool(status.reviewable_count)
    visual = status.state if enabled else "empty"
    widget._study_review_state = visual
    label = {"all": "参与复习", "partial": "部分暂不复习", "none": "暂不复习", "empty": "无需复习"}[visual]
    _apply_native_state(
        widget, u, visual,
        checked=visual == "all",
        enabled=enabled,
        description=label + "，" + title,
    )

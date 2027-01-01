"""Native tree checkboxes with separate selection, enrollment, and review states."""

_ANDROID_TREE_SWITCH = {}


def _android_tree_checkbox_class(switch_cls):
    cached = _ANDROID_TREE_SWITCH.get(switch_cls)
    if cached is not None:
        return cached
    from org.example.kanamemory import KanaTreeCheckBox
    from toga_android.widgets.label import TextViewWidget
    from toga_android.widgets.switch import OnCheckedChangeListener
    from travertino.size import at_least

    class AndroidTreeSwitch(TextViewWidget):
        """Fixed-size native CheckBox without ContainedWidget's extra wrapper RelativeLayout."""

        focusable = True

        def create(self):
            self.native = KanaTreeCheckBox(self._native_activity)
            self.native.setOnCheckedChangeListener(OnCheckedChangeListener(self))
            self.cache_textview_defaults()

        def get_text(self):
            return str(self.native.getText())

        def set_text(self, text):
            self.native.setSingleLine(False)
            self.native.setText(str(text))

        def get_value(self):
            return self.native.isChecked()

        def set_value(self, value):
            self.native.setChecked(bool(value))

        def rehint(self):
            # Tree checkboxes carry explicit Pack(width=..., height=...); read them directly to avoid JNI measure().
            style = getattr(self.interface, "style", None)
            raw_w = style.get("width") if isinstance(style, dict) else getattr(style, "width", None)
            raw_h = style.get("height") if isinstance(style, dict) else getattr(style, "height", None)
            resolved_w = raw_w if isinstance(raw_w, (int, float)) and raw_w > 0 else 48
            resolved_h = raw_h if isinstance(raw_h, (int, float)) and raw_h > 0 else 48
            self.interface.intrinsic.width = at_least(resolved_w)
            self.interface.intrinsic.height = resolved_h

    class TreeSwitch(switch_cls):
        def _create(self):
            return AndroidTreeSwitch(interface=self)

    _ANDROID_TREE_SWITCH[switch_cls] = TreeSwitch
    return TreeSwitch


def tree_checkbox(u, on_change, *, width=48, height=48, margin_right=6):
    factory = _android_tree_checkbox_class(u.toga.Switch) if u.current_platform == "android" else u.toga.Switch
    return factory("", on_change=on_change,
                   style=u.Pack(width=width, height=height, margin_right=margin_right, margin_bottom=0))


def _apply_native_state(widget, u, visual, *, checked, enabled, label, status):
    handler = getattr(widget.on_change, "_raw", widget.on_change)
    widget.on_change = None
    try:
        widget.value = checked
        widget.enabled = enabled
        if u.current_platform == "android":
            native = widget._impl.native
            native.setMixed(visual == "partial")
            native.setTreeAccessibility(label, status)
        elif u.current_platform == "windows" and getattr(widget, "_impl", None) is not None:
            import System.Windows.Forms as WinForms
            native = widget._impl.native
            native.AccessibleName = label
            native.AccessibleDescription = status
            native.ThreeState = True
            native.CheckState = (WinForms.CheckState.Indeterminate if visual == "partial" else
                                 WinForms.CheckState.Checked if widget.value else WinForms.CheckState.Unchecked)
    finally:
        widget.on_change = handler


def update_tree_checkbox(widget, u, state, counts, title):
    total = counts["total_count"]
    added = counts["added_count"]
    removed = counts.get("removed_count", 0)
    selected = counts["selected_count"]
    checked_count = (added - removed) + selected
    enabled = bool(total)
    if not total:
        visual = "empty"
    elif checked_count == total:
        visual = "all" if selected else "added"
    elif checked_count > 0:
        visual = "partial"
    else:
        visual = "none"
    widget._study_selection_state = visual
    status = {
        "none": "待移出" if removed and not counts["new_count"] else ("部分待移出" if removed else "未选择"),
        "partial": "部分待移出" if removed else ("部分已加入" if state == "none" else "部分已选"),
        "all": "已选",
        "added": "已加入",
        "empty": "无内容",
    }[visual]
    if counts.get("separate_count"):
        status = status + "，选修项请单独勾选" if total else "选修项请展开后单独勾选"
    # Native checked-change callbacks also fire for programmatic updates.
    # Never let a repaint select content or reverse a parent toggle.
    _apply_native_state(
        widget, u, visual,
        checked=visual in {"all", "added"},
        enabled=enabled,
        label="选课，" + title,
        status=status,
    )


def update_review_checkbox(widget, u, status, title):
    """Paint an independent review-participation tree checkbox (checked = review, unchecked = paused)."""
    enabled = bool(status.reviewable_count)
    visual = status.state if enabled else "empty"
    widget._study_review_state = visual
    state = {"all": "参与复习", "partial": "部分暂不复习", "none": "暂不复习", "empty": "无需复习"}[visual]
    _apply_native_state(
        widget, u, visual,
        checked=visual == "all",
        enabled=enabled,
        label="复习，" + title,
        status=state,
    )

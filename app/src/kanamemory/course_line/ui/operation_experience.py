"""A voluntary, local report for a pair of adjacent course reviews."""
import kanamemory.ui_components as u


def operation_experience(options, initial, save, active, *, guidance=None):
    """Optional, editable until the rating succeeds. Keep it below the rating buttons."""
    panel = u.col()
    selected = initial

    def display(covered=False, *, opened=False):
        panel.clear()
        if covered:
            return

        def choose(widget, value):
            nonlocal selected
            if widget in panel.children and active() and save(value):
                selected = value
                display()

        def toggle(widget):
            if widget in panel.children and active():
                display(opened=not opened)

        caption = "本题操作感受（可选）" if not selected else f"操作感受 · {selected}（可改）"
        panel.add(u.button("收起操作感受" if opened else caption, toggle, compact=True, font_size=13))
        if not opened and selected in ("没看懂怎么答", "切换费力") and guidance:
            if tip := guidance(selected):
                panel.add(u.label(tip, size=14))
        if opened:
            panel.add(u.label("只在本轮保存。完成评分后可在作答设置查看，不影响评分。", size=13, color=u.MUTED))
            for value in options:
                panel.add(u.button(value, lambda w, v=value: choose(w, v), compact=True))
            if selected:
                panel.add(u.button("清除此项", lambda w: choose(w, None), compact=True))

    display()
    return panel, display

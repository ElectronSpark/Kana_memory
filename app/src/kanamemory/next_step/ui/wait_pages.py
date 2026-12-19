"""Pure C4 widget builders for continue wait, error, and enrollment notice (Design 13 S7.6c).

Holds no reference to app, store, or services: accepts only strings and callbacks.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import kanamemory.ui_components as u


def build_continue_wait_page(*, on_home: Callable[[Any], Any], refreshing=False) -> tuple[tuple[Any, ...], Any]:
    late = u.col()
    children = (
        u.label("正在刷新可答题目…" if refreshing else "正在准备题目…", size=17, color=u.MUTED),
        late,
        u.button("回到今日", on_home),
    )
    return children, late


def populate_continue_wait_overdue(late_column: Any, *, on_retry: Callable[[Any], Any]) -> None:
    late_column.add(u.label("准备时间比预期长。", size=16))
    late_column.add(u.label("已保存的进度不受影响。可以重试，或先回到今日。", size=13, color=u.MUTED))
    late_column.add(u.button("重试", on_retry, primary=True))


def build_continue_error_page(
    reason: str,
    *,
    title: str | None,
    on_retry: Callable[[Any], Any],
    on_home: Callable[[Any], Any],
    on_feedback: Callable[[Any], Any] | None,
) -> tuple[Any, ...]:
    children: list[Any] = []
    if title:
        children.append(u.label(title, size=19, bold=True))
    children.extend(
        [
            u.label("准备下一题时出错，学习记录与草稿已保留。", size=16),
            u.label("原因：" + reason, size=13, color=u.MUTED),
            u.button("重试", on_retry, primary=True),
            u.button("回到今日", on_home),
        ]
    )
    if on_feedback is not None:
        children.append(u.button("反馈", on_feedback))
    return tuple(children)


def enrollment_notice_label(text: str) -> Any:
    return u.label(text, size=13, bold=True)

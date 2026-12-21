"""Completion controls for a single native study sitting."""
from . import ui_components as u


def goal_rows(totals, ready, more, leave):
    done, total, answers = totals
    rows = [u.label(f"已完成 {done} / {total} 项 · 共答 {answers} 题")]
    if ready is None:
        rows.extend([u.label("进度已保存，暂时无法统计剩余内容。"), u.button("继续学习", more)])
    elif ready:
        rows.extend([u.label(f"另外有 {ready} 题可答，稍后练也可以。"), u.button("再练一轮", more)])
    else:
        rows.append(u.label("进度已保存。到期的复习会在下次学习时出现。"))
    rows.append(u.button("回到今日", leave, primary=True))
    return rows


def pause_rows(goal, seconds, resume, leave):
    rows = [u.label(goal.caption()), u.label(f"本轮还剩 {len(goal.targets) - len(goal.completed)} 项")]
    if seconds and seconds <= 60:
        rows.append(u.label(f"约 {seconds} 秒后自动继续。"))
    else:
        rows.append(u.label("已保存进度，可以重新检查剩余题目。"))
    rows.extend([u.button("继续本轮", resume), u.button("结束本轮", leave, primary=True)])
    return rows

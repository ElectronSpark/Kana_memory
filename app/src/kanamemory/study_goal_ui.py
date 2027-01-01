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


_ABILITY_NAMES = {
    "understanding": "理解", "application": "应用", "reading": "读法",
    "use": "使用", "listening": "听辨", "spelling": "拼写",
    "handwriting": "手写", "legacy_combined": "综合练习",
}


def pause_rows(goal, seconds, resume, leave):
    from collections import Counter

    pending = goal.objectives.difference(goal.completed)
    groups = Counter(
        ability.strip() if isinstance(ability, str) and ability.strip() else ""
        for _, ability in pending
    )
    done, total, answers = goal.totals()
    cards = getattr(goal, "new_cards", None)
    waiting = pending.intersection(goal.revisits)
    rows = [u.label(f"本轮已完成 {done} / {total} 项 · 累计作答 {answers} 题")]
    if goal.review_only:
        rows.append(u.label("独立复习 · 可随时退出，新卡进度已保存。"))
    elif cards is not None:
        rows.append(u.label(f"本轮新卡 {len(cards[0])} 张 · 下轮新增 {len(cards[1])} 张"))
    rows.append(u.label(f"本轮还剩 {len(pending)} 项 · 待回访 {len(waiting)} 张"))
    if waiting:
        rows.append(u.label("待回访的卡片尚未达标，计入本轮剩余。"))
    for ability in sorted(groups):
        name = _ABILITY_NAMES.get(ability, f"其他能力（{ability}）" if ability else "未标记能力")
        rows.append(u.label(f"{name}：{groups[ability]} 项"))
    if seconds and seconds <= 60:
        rows.append(u.label(f"约 {seconds} 秒后自动继续。"))
    else:
        rows.append(u.label("已保存进度，可以重新检查剩余题目。"))
    leave_label = "暂停并返回" if getattr(goal, "sitting_id", "") else "结束本轮"
    rows.extend([u.button("继续本轮", resume), u.button(leave_label, leave, primary=True)])
    return rows

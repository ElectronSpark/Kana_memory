"""Home actions and unit navigation. Viewing the catalogue never starts a round."""
from .. import ui_components as u
from ..verb_drill import runtime
from ..verb_drill.surface import bar, box, footer, link, note
from ..verb_drill.ui import button
from . import course, course_ui
from .curriculum import GROUPS, OPTIONAL, ROUTE, UNITS


def directory(owner, unit=None):
    data = runtime.load_course(owner)
    next_key = course.next_key(data)
    done = set(data["done"])
    rows = []
    if unit is None:
        for name, groups in UNITS.items():
            keys = {g.key for g in groups}
            main, extra = keys - OPTIONAL, keys & OPTIONAL
            count = f"{len(main & done)}/{len(main)}"
            if extra:
                count += f" · 选练 {len(extra & done)}/{len(extra)}"
            rows.append(link(f"{name}　{count}", lambda k=name: directory(owner, k)))
        close = owner.home
    else:
        def close():
            directory(owner)

        for g in UNITS[unit]:
            label = course.label(data, g.key) if g.key in done else "当前" if g.key == next_key else "学习"
            if g.key in OPTIONAL:
                label = "选练" if label == "学习" else "选练 · " + label
            rows.append(link(g.title + "　·　" + label, lambda k=g.key: course_ui.open_group(owner, [k])))
        rows.append(footer("全部单元", close))
    owner.screen("verb_track", *rows, title=unit or "规则单元", on_back=close)


def home(owner):
    data = runtime.load_course(owner)
    topic = GROUPS.get(course.next_key(data))
    done = data["done"]
    total = len(ROUTE)
    count = len(set(done) - OPTIONAL)
    name = topic.title if topic else "主线规则已学完"
    desc = topic.unit if topic else "综合复习"
    if topic:
        unit = [g for g in UNITS[topic.unit] if g.key not in OPTIONAL]
        desc += "   ·   选练" if topic.key in OPTIONAL else f"   ·   第 {unit.index(topic)+1}/{len(unit)} 组"
    if data["learn"]:
        bundle = data["learn"]
        label, pos, size = course.progress(bundle)
        detail = {"overview": "先看规律，再跟着例子试做", "complete": "试做结束 · 待合练",
                  "example": f"例子 {pos+1} / {size}"}.get(course.stage(bundle), f"{label} {pos+1} / {size}")
    else:
        detail = "看规律 → 逐例试做 → 合练" if topic else "可回到单元重学任意规则"
    progress = f"已学 {count} / {total} 组"
    if len(done) > count:
        progress += f" · 另已选练 {len(done)-count} 组"
    hero = box(note(desc, 14, "badge"), note(name, 24, "white", bold=True),
               note(detail, 15, "white", gap=8), note(progress, 14, "white"),
               role="hero", textWidth=max(24 * len(name), 14 * len(desc.replace(" ", ""))))
    rows = [hero, bar(count, total)]
    if done:
        weak = sum(course.label(data, k) == "待巩固" for k in done)
        solo = sum(course.label(data, k) == "有独立答对" for k in done)
        rows.append(note(f"仅学过 {len(done)-solo-weak}　·　有独立答对 {solo}　·　待巩固 {weak}", 14))
    rows.append(link("规则单元目录  〉", lambda: directory(owner)))
    if done:
        last = GROUPS[data["last"]["groups"][0] if data["last"] else done[-1]]
        rows.append(note(("复习中　" if data["last"] else "上一组　") + last.unit + " · " + last.title, 14))

    def review(slot, title, keys):
        pending = data[slot]
        if pending:
            r = pending["practice"]["round"]
            title = ("继续上组" if slot == "last" else "继续综合复习") + f" · {r['pos']+1}/{len(r['keys'])}"
        return button(title, lambda: course_ui.open_group(owner, None if pending else keys, slot=slot),
                      enabled=bool(keys))

    rows.append(u.row(review("last", "练习上一组", done[-1:]),
                      review("review", "练习所有学过的规则", done)))
    action = "继续本组规则" if data["learn"] else "学习下一个规则"
    main = (footer(action, lambda: course_ui.open_group(owner)) if topic else
            footer("查看全部单元", lambda: directory(owner)))
    return rows, main

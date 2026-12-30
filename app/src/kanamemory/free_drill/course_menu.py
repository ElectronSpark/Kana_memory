"""Home actions and unit navigation. Viewing the catalogue never starts a round."""
from .. import ui_components as u
from ..verb_drill import runtime
from ..verb_drill.surface import bar, box, footer, link, note
from ..verb_drill.ui import button
from . import course, course_ui
from .curriculum import GROUPS, OPTIONAL, ROUTE, UNITS


def directory(owner, unit=None, *, pending=None, query=""):
    data = runtime.load_course(owner)
    next_key = course.next_key(data)
    done = set(data["done"])
    rows = []
    names = {None: "全部", "main": "主线待学", "extra": "选练待学"}

    def wanted(key, completed):
        return pending is None or (key not in completed and (key in OPTIONAL) == (pending == "extra"))

    if unit is None:
        query = query.strip()
        field = u.toga.TextInput(value=query, placeholder="搜索规则组标题")

        def search(*args, **kwargs):
            directory(owner, pending=pending, query=field.value or "")

        def clear():
            directory(owner, pending=pending)

        def open_match(key):
            # Re-read the active filter before handing off to the draft guard.
            if not wanted(key, set(runtime.load_course(owner)["done"])):
                return directory(owner, pending=pending, query=query)
            return course_ui.open_group(owner, [key])

        u.bind_enter_submit(field, search)
        rows.extend([field, u.row(button("搜索", search), button("清空", clear))])
        rows.append(u.row(*(button(label, lambda m=mode: directory(
            owner, pending=m, query=field.value or ""), selected=pending == mode)
                            for mode, label in names.items())))
        header = len(rows)
        if query:
            needle = query.casefold()
            for index, (name, groups) in enumerate(UNITS.items(), 1):
                for number, group in enumerate(groups, 1):
                    key = group.key
                    if needle not in group.title.casefold() or not wanted(key, done):
                        continue
                    kind = "选练" if key in OPTIONAL else "主线"
                    status = (course.label(data, key) if key in done else
                              "当前" if key == next_key else "待学")
                    caption = (f"单元 {index} · {name} · 第 {number} 组 · {kind}"
                               f" · {group.title} · {status}")
                    rows.append(link(caption, lambda k=key: open_match(k)))
            if len(rows) == header:
                rows.append(note("没有符合条件的规则组。请更换关键词或筛选条件。", 14))
            rows.append(footer("返回单元目录", clear))
            return owner.screen("verb_track", *rows, title="规则组搜索结果", on_back=clear)
        for name, groups in UNITS.items():
            keys = {g.key for g in groups}
            main, extra = keys - OPTIONAL, keys & OPTIONAL
            if pending:
                remaining = [k for k in keys if wanted(k, done)]
                if not remaining:
                    continue
                count = f"{names[pending]} {len(remaining)} 组"
                if next_key in remaining:
                    count += " · 当前"
            else:
                count = f"{len(main & done)}/{len(main)}"
                if extra:
                    count += f" · 选练 {len(extra & done)}/{len(extra)}"
            rows.append(link(f"{name}　{count}", lambda k=name: directory(owner, k, pending=pending)))
        if pending and len(rows) == header:
            rows.append(note(f"暂无{names[pending]}的规则组。", 14))
        close = owner.home
    else:
        def close():
            directory(owner, pending=pending)

        def open_remaining(key):
            if pending and not wanted(key, set(runtime.load_course(owner)["done"])):
                return directory(owner, unit, pending=pending)
            return course_ui.open_group(owner, [key])

        for g in UNITS[unit]:
            if not wanted(g.key, done):
                continue
            label = course.label(data, g.key) if g.key in done else "当前" if g.key == next_key else "学习"
            if g.key in OPTIONAL:
                label = "选练" if label == "学习" else "选练 · " + label
            rows.append(link(g.title + "　·　" + label, lambda k=g.key: open_remaining(k)))
        if not rows and pending:
            rows.append(note("本单元已无符合条件的规则组。", 14))
        rows.append(footer("返回" + names[pending] if pending else "全部单元", close))
    owner.screen("verb_track", *rows, title=unit or "规则单元", on_back=close)


def _first_solo_keys(data):
    done = set(data["done"])
    return {key for key in done if course.label(data, key) == "已学过"}


def first_solo_directory(owner):
    available = _first_solo_keys(runtime.load_course(owner))
    rows = []

    def practice(key):
        if key not in _first_solo_keys(runtime.load_course(owner)):
            return first_solo_directory(owner)
        # A single-group review leaves the lesson order and mixed round intact.
        return course_ui.open_group(owner, [key], slot="last")

    names = [str(unit) for unit in UNITS]
    for index, (unit, groups) in enumerate(UNITS.items(), 1):
        heading = str(unit)
        if names.count(heading) > 1:
            heading = f"{heading}（单元 {index}）"
        for number, group in enumerate(groups, 1):
            if group.key not in available:
                continue
            kind = "选练" if group.key in OPTIONAL else "主线"
            caption = f"{heading} · 第 {number} 组 · {kind} · {group.title}"
            rows.append(link(caption, lambda key=group.key: practice(key)))
    if not rows:
        rows.append(note("当前没有仅学过的规则组。", 14))
    rows.append(footer("返回规则首页", owner.home))
    owner.screen("verb_track", *rows, title="仅学过的规则组", on_back=owner.home)


def weak_directory(owner):
    data = runtime.load_course(owner)
    done = set(data["done"])
    rows = []
    for unit, groups in UNITS.items():
        for number, group in enumerate(groups, 1):
            key = group.key
            if key not in done or course.label(data, key) != "待巩固":
                continue
            kind = "选练" if key in OPTIONAL else "主线"
            label = f"{unit} · 第 {number} 组 · {kind} · {group.title}"
            rows.append(link(label, lambda k=key: course_ui.open_group(owner, [k])))
    if not rows:
        rows.append(note("当前没有待巩固的规则组。", 14))
    rows.append(footer("返回规则首页", owner.home))
    owner.screen("verb_track", *rows, title="待巩固的规则组", on_back=owner.home)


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
        first = len(_first_solo_keys(data))
        if first:
            rows.append(link(f"查看仅学过的 {first} 组  〉", lambda: first_solo_directory(owner)))
        if weak:
            rows.append(link(f"查看待巩固的 {weak} 组  〉", lambda: weak_directory(owner)))
    rows.append(link("规则单元目录  〉", lambda: directory(owner)))
    if done:
        last = GROUPS[data["last"]["groups"][0] if data["last"] else done[-1]]
        rows.append(note(("复习中　" if data["last"] else "上一组　") + last.unit + " · " + last.title, 14))

    if hint := course_ui.pending_retry_hint(data):
        rows.append(note(hint, 14))

    def review(slot, title, keys):
        pending = data[slot]
        if pending:
            r = pending["practice"]["round"]
            title = ("继续复习「" + last.title + "」" if slot == "last" else "继续综合复习") + f" · {r['pos']+1}/{len(r['keys'])}"
            submitted = len(r["results"])
            phase = "查看结果" if submitted > r["pos"] else "继续答题"
            title += f" · {phase} · 待答 {len(r['keys']) - submitted} 题"
        return button(title, lambda: course_ui.open_group(owner, None if pending else keys, slot=slot),
                      enabled=bool(keys))

    rows.append(u.row(review("last", "练习上一组", done[-1:]),
                      review("review", "练习所有学过的规则", done)))
    action = "继续本组规则" if data["learn"] else "学习下一个规则"
    main = (footer(action, lambda: course_ui.open_group(owner)) if topic else
            footer("查看全部单元", lambda: directory(owner)))
    return rows, main

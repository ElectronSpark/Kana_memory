"""One entry point. Inspecting recommendations never starts or replaces a round."""
from dataclasses import replace

from . import dashboard, insights, route, runtime
from .surface import bar, box, footer, heading, link, note, tile
from .ui import row_buttons


def resolve(owner, step):
    if step.section == "free":
        from ..free_drill.ui import FreeDrill
        return FreeDrill(owner.app, owner.mode)
    drill = runtime.controller(owner.app, step.section, remember=False)
    if drill and step.chapter:
        return drill.open_track(render=False)
    return drill


def open_step(owner, step, *, inspect=False, back=None):
    drill = resolve(owner, step)
    if not drill:
        return
    owner.app._verb_drill = drill
    # A shortcut skips setup. Return through the live controller with its updated progress.
    if not inspect and (step.chapter or step.resume):
        drill.round_back = (lambda: back(drill)) if back else drill.home
    if step.chapter:
        if not drill.enter(step.chapter, render=False):
            owner.app._verb_drill = owner
            return
        if inspect:
            return drill.setup()
        return drill.resume() if route.pending(drill.state) else drill.practice()
    if step.resume and not inspect:
        return drill.resume()
    if step.focus:
        drill.options = replace(drill.options, focus=step.focus)
    elif step.topic:
        changes = {"groups": (step.topic,)} if step.section == "number" else {"topic": step.topic}
        drill.options = replace(drill.options, **changes)
    drill.setup()


def switch(owner, settings=False, back=None):
    def select(key):
        if settings or key not in route.BRANCHES:
            return runtime.open_drill(owner.app, key)
        drill = runtime.controller(owner.app, key)
        if drill:
            drill.open_track()
    rows = row_buttons([tile(name, lambda k=k: select(k), k == owner.section, symbol)
                        for (k, name), symbol in zip(runtime.SECTIONS.items(), SYMBOLS)], 3)
    owner.screen("verb_options", *rows, title="专项设置" if settings else "切换专项",
                 on_back=back or (owner.menu if hasattr(owner, "menu") else owner.setup))


SYMBOLS = ("動", "い", "名", "三", "＋", "てる", "敬", "音", "さ")


def stages(owner, expanded=None, *, unseen=False, resumable=False, needs_solo=False,
           started_idle=False, title_query=None):
    """Each stage is a separate swipe target, so a late stage also opens at its first row."""
    from ..free_drill import guide
    independent = set()
    pending, _, passed, seen, _ = route.inventory(
        owner.app.store, runtime.plan(owner), independent=independent)
    active = {replace(s, resume=False) for s in pending}

    def move(position):
        stages(owner, position)

    def return_here():
        stages(owner, expanded, unseen=unseen, needs_solo=needs_solo,
               started_idle=started_idle, title_query=title_query)

    def select(step):
        if not step.chapter:
            from ..free_drill import topic_ui
            return topic_ui.show(owner, step, return_here, lambda: setup(step))
        setup(step)

    def setup(step):
        open_step(owner, step, inspect=True)
        child = owner.app._verb_drill
        if child is not owner:
            child.on_back = return_here

    def directory():
        switch(owner, back=lambda: move(expanded))

    owner.app._verb_drill = owner
    if title_query is not None:
        from unicodedata import normalize
        from .surface import u

        def norm(t):
            return normalize("NFKC", t or "").strip().casefold()

        def find(value):
            stages(owner, title_query=value or "")

        field = u.toga.TextInput(value=title_query, placeholder="输入标题的一部分")
        controls = [field, link("查找标题", lambda: find(field.value)),
                    link("清空搜索词", lambda: find(""))]
        query = norm(title_query)
        if query:
            hits = []
            for i, (title, steps) in enumerate(route.STAGES):
                kind = "必修" if i < route.CORE_STAGES else "选修"
                for number, step in enumerate(steps, 1):
                    if query in norm(step.title):
                        text = f"{kind} · 阶段{i + 1} {title} · 第{number}项　{step.title}"
                        hits.append(link(text, lambda s=step: select(s)))
            controls.append(note(f"「{title_query}」 · 找到 {len(hits)} 项" if hits else "没有匹配的条目。"))
            controls.extend(hits)
        else:
            controls.append(note("输入条目标题后查找，查看不会自动开练。"))
        controls.append(link("全部阶段", lambda: move(None)))
        owner.screen("verb_track", *controls, title="按标题查找", on_back=lambda: move(None))
        return

    untouched = [(i, title, step) for i, (title, steps) in enumerate(route.STAGES)
                 for step in steps if step not in passed and step not in seen and step not in active]
    targets = [(index, title, number, step)
               for index, (title, steps) in enumerate(route.STAGES)
               for number, step in enumerate(steps, 1)
               if step.chapter and step in passed and step not in independent]
    def available(lessons_seen, reached, waiting):
        return {s for s in lessons_seen if s.chapter} - reached - waiting

    idle = available(seen, passed, active)
    lessons = [(i, title, number, step)
               for i, (title, steps) in enumerate(route.STAGES)
               for number, step in enumerate(steps, 1) if step in idle]
    if started_idle:
        def inspect_idle(step):
            pending_now, _, reached, current, _ = route.inventory(
                owner.app.store, runtime.plan(owner))
            waiting = {replace(s, resume=False) for s in pending_now}
            if step not in available(current, reached, waiting):
                return return_here()
            select(step)

        controls = [note("这些分课已有作答记录，尚未达标，也没有待续练习。点选只打开设置。"
                         if lessons else "暂无已接触、未达标且无待续练习的分课。")]
        for i, title, number, step in lessons:
            kind = "必修" if i < route.CORE_STAGES else "选修"
            caption = f"{kind} · 阶段{i + 1} {title} · 第{number}项　{step.title}"
            controls.append(link(caption, lambda s=step: inspect_idle(s)))
        controls.append(link("全部阶段", lambda: move(None)))
        owner.screen("verb_track", *controls, title="已接触未达标 · 无待续", on_back=lambda: move(None))
        return
    if needs_solo:
        def inspect_lesson(step):
            now = set()
            _, _, reached, _, _ = route.inventory(
                owner.app.store, runtime.plan(owner), independent=now)
            if step not in reached or step in now:
                return return_here()
            select(step)

        controls = [note("以下分课已起步达标，尚无独立答对记录。点击查看分课，不会自动开练。"
                         if targets else "没有已达标但未独立答对的分课。")]
        for index, title, number, step in targets:
            kind = "必修" if index < route.CORE_STAGES else "选修"
            suffix = " · 待续" if step in active else ""
            caption = f"{kind} · 阶段{index + 1} {title} · 第{number}项　{step.title}{suffix}"
            controls.append(link(caption, lambda s=step: inspect_lesson(s)))
        controls.append(link("全部阶段", lambda: move(None)))
        owner.screen("verb_track", *controls, title="达标未独立答对", on_back=lambda: move(None))
        return
    if resumable:
        def resume(step):
            current = runtime.route_inventory(owner)[0]
            target = next((s for s in current if replace(s, resume=False) == step), None)
            if target is None:
                return stages(owner, resumable=True)
            open_step(owner, target, back=lambda _: stages(owner, resumable=True))

        controls = []
        for i, (title, steps) in enumerate(route.STAGES):
            kind = "必修" if i < route.CORE_STAGES else "选修"
            for number, step in enumerate(steps, 1):
                if step in active:
                    label = f"{kind} · {title} · 第{number}项　{step.title}"
                    controls.append(link(label, lambda s=step: resume(s)))
        if not controls:
            controls.append(note("没有待续的练习"))
        controls.append(link("全部阶段", lambda: move(None)))
        owner.screen("verb_track", *controls, title="待续练习", on_back=lambda: move(None))
        return
    if unseen:
        controls = [note("未接触条目" if untouched else "没有未接触的条目")]
        for index, title, step in untouched:
            number = route.STAGES[index][1].index(step) + 1
            kind = "必修" if index < route.CORE_STAGES else "选修"
            controls.append(link(f"{kind} · {title} · 第{number}项　{step.title}", lambda s=step: select(s)))
        controls.append(link("全部阶段", lambda: move(None)))
        owner.screen("verb_track", *controls, title="未接触", on_back=lambda: move(None))
        return
    controls = [heading("按变化学习" if expanded is None else route.STAGES[expanded][0],
                        "全部讲解", lambda: guide.menu(owner, back=lambda: move(expanded)))]
    if expanded is None:
        controls.append(note("进度表示已接触条目，待续表示有未完练习的条目。分课起步和独立作答单独记录。"))
        def totals(steps):
            return (f"起步达标 {sum(s in passed for s in steps)}/{len(steps)} · "
                    f"独立答对过 {sum(s in independent for s in steps)} 项")

        controls.append(note("分母为全部条目，只有分课计起步达标。独立答对另计，可与达标、待续重叠。"))
        for label, group in (("必修", route.STAGES[:route.CORE_STAGES]),
                             ("选修", route.STAGES[route.CORE_STAGES:])):
            controls.append(note(f"{label} · {totals([s for _, rows in group for s in rows])}"))
        controls.append(link("按标题查找", lambda: stages(owner, title_query="")))
        controls.append(link(f"已接触未达标且无待续 · {len(lessons)} 课",
                             lambda: stages(owner, started_idle=True)))
        controls.append(link(f"达标未独立答对 · {len(targets)} 课",
                             lambda: stages(owner, needs_solo=True)))
        waiting_total = sum(len(active.intersection(steps)) for _, steps in route.STAGES)
        controls.append(link(f"待续练习 · {waiting_total} 项", lambda: stages(owner, resumable=True)))
        for i, (title, steps) in enumerate(route.STAGES):
            if i == route.CORE_STAGES:
                controls.append(note("选修 · 随时可学", 18, "ink", bold=True))
            reached = sum(s in passed or s in seen for s in steps)
            waiting = len(active.intersection(steps))
            controls.append(note(f"{title} · {totals(steps)}"))
            controls.append(tile(f"{title}   {reached}/{len(steps)} · 待续 {waiting} 项",
                                 lambda j=i: move(j), False))
        controls.append(link(f"未接触 · {len(untouched)} 项", lambda: stages(owner, unseen=True)))
        controls.append(link("按专项查看分课", directory))
    else:
        from .ui import button
        steps = route.STAGES[expanded][1]
        controls.append(note("左右滑动切换阶段。选修可跳过。" if expanded >= route.CORE_STAGES
                             else "左右滑动切换阶段，点选任一项查看。"))
        for step in steps:
            status = ("继续" if step in active else "起步达标" if step in passed else
                      "已接触" if step in seen else "试学")
            controls.append(link(f"{step.title}　·　{status}", lambda s=step: select(s)))
        controls.append(footer("全部阶段", lambda: move(None), button("按专项查看分课", directory)))
    owner.screen("verb_track", *controls, title="学习路线", on_back=owner.home)
    if expanded is not None:
        owner.bind_pages(expanded, len(route.STAGES), move)


def timeline(branch, *, full=False, gaps=False):
    chapters = dict(dashboard.chapters(branch))
    key = next((k for k, c in chapters.items() if c.active), branch.key if branch.progress["lessons"] else next(iter(chapters)))
    if chapters[key].passed and not chapters[key].active:
        key = next((k for k, c in chapters.items() if not c.passed), key)
    title = branch.title
    controls = [heading(title, "切换专项 ⇄", lambda: switch(branch)),
                link("全部阶段与选修  〉", lambda: stages(branch)), note("可跳到任意一课，已有进度会保留。")]
    first = 1 if full else max(1, chapters[key].position - 1)
    plan = runtime.plan(branch)
    if gaps:
        controls.append(link("清除筛选", lambda: timeline(branch, full=full)))
        found = False
        for k, c in chapters.items():
            if not c.passed:
                continue
            done, total, _ = dashboard.rule_counts(branch, plan, k)
            if total > done:
                found = True
                controls.append(link(c.name, lambda k=k: branch.enter(k), "lesson",
                                     example=c.example, status=f"尚未独立答对 {total - done} 类",
                                     current=k == key, passed=True, number=c.position))
        if not found:
            controls.append(note("暂无已达标且仍有规则缺口的课程。"))
        branch.screen("verb_track", *controls, title="已达标课程的规则缺口",
                      on_back=lambda: timeline(branch, full=full))
        return
    controls.append(link("只看达标未覆盖", lambda: timeline(branch, full=full, gaps=True)))
    if not full:
        label = f"展开前 {first-1} 课及规则覆盖" if first > 1 else "展开各课规则覆盖"
        controls.append(link(label, lambda: timeline(branch, full=True)))
    else:
        controls.append(link("收起各课规则覆盖", lambda: timeline(branch)))
    for k, c in chapters.items():
        if c.position < first:
            continue
        current = k == key
        status = "学习中" if c.active or current and not c.passed else "已练习" if c.passed else "可试学 ›"
        if c.tutorial_status:
            exercise = "练习达标" if c.passed else "练习中" if c.active else "练习未达标"
            status = c.tutorial_status + " · " + exercise
        elif c.read:
            status = "已读 · " + status
        line = link(c.name, lambda k=k: branch.enter(k), "lesson", example=c.example,
                    status=status, current=current, passed=c.passed, number=c.position)
        if current or full:
            done, total, trying = dashboard.rule_counts(branch, plan, k)
            caption = (f"已独立答对 {done} 类 · 尝试中 {trying} 类 · 共 {total} 类"
                       if total else "暂无可独立核对的类别 · 共 0 类")
            if current and total:
                controls.append(box(line, bar(done, total, trying), note(caption, 13), role="current"))
            else:
                controls.append(box(line, note(caption, 13), role="current" if current else "paper"))
        else:
            controls.append(line)

    def settings():
        branch.app._verb_drill = branch.owner
        branch.owner.setup()
    controls.append(link("专项设置", settings))
    controls.append(footer("继续 · " + chapters[key].name,
                           lambda: open_step(branch, route.Step(branch.section, key),
                                             back=lambda active: timeline(active, full=full))))
    branch.screen("verb_track", *controls, title="学习路线", on_back=branch.home)


def show(owner):
    from .review_ui import records
    from ..free_drill import course_menu, guide

    plan = runtime.plan(owner)
    pending, pick, _, _ = runtime.recommendations(owner, plan)
    step = pending[0] if pending else pick
    drill = resolve(owner, step)
    if not drill:
        return
    branch = drill if step.chapter else None
    chapter = dict(dashboard.chapters(branch))[step.chapter] if branch else None
    name = chapter.name if chapter else step.title
    stage = route.POSITION.get(replace(step, resume=False))
    badge = "自由练习" if step.section == "free" else "单项练习"
    if chapter:
        badge = f"{branch.title}   /   第 {chapter.position} 课"
    if stage is not None:
        badge = ("选修  /  " if stage >= route.CORE_STAGES else "") + route.STAGES[stage][0]
    example = chapter.example if chapter else "本组可单独练习"
    if step.resume:
        state = branch.progress["lessons"][step.chapter]["practice"] if branch else drill.state
        r = state["round"]
        if not branch:
            from .bank import MEDIA
            example = MEDIA.get(r["options"].get("medium"), "专项") + "练习"
            if step.section == "verb":
                from .forms import LABELS
                name = LABELS[r["keys"][r["pos"]].split("|")[2]]
                badge = "动词 · 单项练习"
        verb = "查看" if len(r["results"]) > r["pos"] else "继续"
        detail = f"{verb}第 {r['pos']+1} 题 · 共 {len(r['keys'])} 题"
    else:
        detail = ""
    rows = list(insights.records(plan, step))
    if branch:
        done, total, trying = dashboard.rule_counts(branch, runtime.plan(branch), step.chapter)
        medium = branch.chapter_options(step.chapter).medium
        rows = [r for r in rows if medium == "mixed" or r.key.endswith("|" + medium)]
    rule = step.chapter
    if step.resume and step.section == "verb" and not rule:
        rule = r["keys"][r["pos"]].split("|")[2]
        rows = [row for row in rows if row.target == rule]
    if not branch:
        done, total, trying = insights.counts(rows)
    weak = insights.focus(rows, plan.day)

    def rules():
        if step.section == "verb" and rule:
            from .lesson_ui import short
            short(owner, rule, lambda: open_step(owner, step), owner.home, resume=step.resume)
        elif branch:
            open_step(owner, step, inspect=True)
        else:
            guide.for_step(owner, step, owner.home)

    def path():
        stages(owner, stage)

    try:
        controls, main = course_menu.home(owner)
    except ValueError:
        owner.app.alert("规则进度无法读取，已保留原记录。")
        controls, main = [], None
    controls.append(box(link("学习路线", path, "nav", icon=0),
                        link("自由练习", owner.open_free, "nav", icon=1),
                        link("学习记录", lambda: records(owner, step), "nav", icon=2), role="menu", gap=14))
    if pending:
        others = [link(("分课练习 · " if s.chapter else "继续 · ") + s.title,
                       lambda s=s: open_step(owner, s)) for s in pending[1:]]
        if not any(replace(s, resume=False) == pick for s in pending):
            others.append(link("接下来 · " + pick.title, lambda: open_step(owner, pick, inspect=True)))
        controls.extend(row_buttons(others, 2))
    action = "继续分课练习"
    if len(pending) > 1:
        action += f" · {chapter.name if chapter else badge} {r['pos']+1}/{len(r['keys'])}"
    status = detail or (weak.caption if weak else example)
    legacy = [heading("分课练习 · " + name, "看规则  〉", rules), note(status)]
    if total and (done or trying):
        legacy.append(note(f"已独立答对 {done}/{total} 类 · 练习中 {trying} 类", 13))
    legacy.append(link(action, lambda: open_step(owner, step)))
    controls.append(box(*legacy))
    if main:
        controls.append(main)
    owner.screen("verb_setup", *controls, title="形式与变化")

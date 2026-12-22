"""One entry point. Inspecting recommendations never starts or replaces a round."""
from .. import ui_components as u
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
    if step.resume:
        return drill.resume()
    if step.focus:
        return drill.choose("focus", step.focus)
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


def timeline(branch, *, full=False):
    chapters = dict(dashboard.chapters(branch))
    key = next((k for k, c in chapters.items() if c.active), branch.key)
    if chapters[key].passed and not chapters[key].active:
        key = next((k for k, c in chapters.items() if not c.passed), key)
    title = branch.title
    controls = [heading(title, "切换专项 ⇄", lambda: switch(branch)),
                note("可跳到任意一课，已有进度会保留。")]
    first = 1 if full else max(1, chapters[key].position - 1)
    if first > 1:
        controls.append(link(f"展开前 {first-1} 课", lambda: timeline(branch, full=True)))
    for k, c in chapters.items():
        if c.position < first:
            continue
        current = k == key
        status = "学习中" if c.active or current and not c.passed else "已练习" if c.passed else "可试学 ›"
        if c.read:
            status = "已读 · " + status
        line = link(c.name, lambda k=k: branch.enter(k), "lesson", example=c.example,
                    status=status, current=current, passed=c.passed, number=c.position)
        if current:
            done, total, trying = dashboard.rule_counts(branch, runtime.plan(branch), k)
            controls.append(box(line, bar(done, total, trying),
                                note(f"{done} / {total} 类已独立答对", 13), role="current"))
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
    from ..free_drill import guide

    plan = runtime.plan(owner)
    pending, pick, _, _ = runtime.recommendations(owner, plan)
    step = pending[0] if pending else pick
    drill = resolve(owner, step)
    if not drill:
        return
    branch = drill if step.chapter else None
    chapter = dict(dashboard.chapters(branch))[step.chapter] if branch else None
    name = chapter.name if chapter else step.title
    badge = "自由练习" if step.section == "free" else "单项练习"
    if chapter:
        badge = f"{branch.title}   /   第 {chapter.position} 课"
    example = chapter.example if chapter else "自主选择练习范围"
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
        detail = "本轮 5 题 · 约 2 分钟" if branch else "开始前可调整范围"
    rows = list(insights.records(plan, step))
    if branch:
        done, total, trying = dashboard.rule_counts(branch, runtime.plan(branch), step.chapter)
        medium = branch.chapter_options(step.chapter).medium
        rows = [r for r in rows if medium == "mixed" or r.key.endswith("|" + medium)]
    else:
        done, total, trying = insights.counts(rows)
    rule = step.chapter
    if step.resume and step.section == "verb" and not rule:
        rule = r["keys"][r["pos"]].split("|")[2]
        rows = [row for row in rows if row.target == rule]
    weak = insights.focus(rows, plan.day)

    def rules():
        if step.section == "verb" and rule:
            from .lesson_ui import short
            short(owner, rule, lambda: open_step(owner, step), owner.home, resume=step.resume)
        elif branch:
            open_step(owner, step, inspect=True)
        else:
            guide.menu(owner, back=owner.home)

    def path():
        if branch:
            runtime.enter_track(branch)
        elif step.section in route.BRANCHES:
            drill.open_track()
        else:
            switch(owner, back=owner.home)

    controls = [box(note(badge, 13, "badge"), note(name, 26, "white", bold=True),
                    note(example, 15, "white"), note(detail, 15, "white", gap=12), role="hero"),
                box(u.row(note((name + " · 本课规则" if branch else step.title + " · 已练规则"), 16, "ink", bold=True, weight=3),
                          note(f"{done} / {total}", 16, "accent", bold=True, weight=1, center=True)),
                    bar(done, total, trying),
                    u.row(note(f"● 已独立答对 {done} 类", 13, "accent"),
                          note(f"● 正在练习 {trying} 类", 13, "amber", center=True))),
                heading("本轮重点" if branch else "复习重点", "看规则  〉", rules)]
    focus = "先看词尾，再听变化后的词。" if chapter else "保留已选范围和作答进度。"
    tip = example or name
    if not chapter:
        tip = weak.caption if weak else "独立作答"
        focus = ("上次有误，换个词再试。" if weak and weak.evidence.errors else
                 "点选练习后，试试键盘独答。")
    if not chapter and not weak and step.section == "verb" and rule:
        from .lesson_ui import RULES
        tip = name
        focus = RULES[rule]
    if step.section == "verb" and step.chapter == "base":
        tip = "ます形 → 辞书形"
        focus = "先分五段和一段，再还原词尾。"
    if branch and step.section == "verb" and step.chapter in ("te", "ta"):
        tip = "んで ／ って" if step.chapter == "te" else "んだ ／ った"
    audio = chapter and chapter.speech
    if chapter and weak and weak.evidence.errors:
        tip = weak.caption
        focus = weak.direction + " · 换个词再练"
        audio = None
    tips = [box(note(tip, 19, "ink", bold=True), note(focus, 15), role="plain", weight=4)]
    if audio:
        tips.append(link("听读", lambda: owner.app.speak_text(audio), "ear"))
    controls.append(box(u.row(*tips)))
    controls.append(box(link("学习路线", path, "nav", icon=0),
                        link("自由练习", owner.open_free, "nav", icon=1),
                        link("学习记录", lambda: records(owner, step), "nav", icon=2), role="menu", gap=14))
    if pending:
        others = [link(("分课练习 · " if s.chapter else "继续 · ") + s.title,
                       lambda s=s: open_step(owner, s)) for s in pending[1:]]
        if not any((s.section, s.chapter, s.focus) == (pick.section, pick.chapter, pick.focus) for s in pending):
            others.append(link("接下来 · " + pick.title, lambda: open_step(owner, pick, inspect=True)))
        controls.extend(row_buttons(others, 2))
    action = "继续学习"
    if len(pending) > 1:
        action += f" · {chapter.name if chapter else badge} {r['pos']+1}/{len(r['keys'])}"
    controls.append(footer(action, lambda: open_step(owner, step)))
    owner.screen("verb_setup", *controls, title="形式与变化")

"""Evidence and round summaries never award credit or change the scheduler."""
from collections import Counter

from .. import ui_components as u
from . import insights, mastery, route, runtime, session
from .surface import bar, box, footer, heading, link, note
from .ui import button


def records(owner, step, back=None):
    from .route_ui import open_step
    plan = runtime.plan(owner)
    rows = list(insights.records(plan, step))
    attempted = sum(r.evidence.attempts for r in rows)
    independent = sum(r.evidence.independent for r in rows)
    proved, eligible, _ = insights.counts(rows)
    weak = sum(bool(r.evidence.errors) for r in rows if r.eligible)
    due = [r for r in rows if r.eligible and r.evidence.due(plan.day + 1)]
    focus = insights.focus(rows, plan.day)

    def metric(n, label):
        return box(note(str(n), 23, "accent", center=True, bold=True),
                   note(label, 13, center=True), role="plain", weight=1)
    controls = [note(step.title + "    ·    累计", 19, "ink", bold=True),
                box(u.row(metric(attempted, "作答次数"), metric(independent, "独立答对"),
                          metric(f"{proved}/{eligible}" if eligible else "—", "规则独答"))),
                note(f"已接触 {len(rows)} 组 · 可独答验证 {eligible} 组", 15)]
    if eligible < len(rows):
        controls.append(note(f"共答或拆解 {len(rows)-eligible} 组只计作答，不计入规则独答。", 14))
    controls.append(note(f"待巩固 {weak} 类", 18, "amber" if weak else "ink", bold=True, gap=12))
    if focus:
        controls.append(note(focus.direction + " · " + focus.caption, 18, "ink", bold=True))
    directions = []
    for name in ("看词变形", "听音还原", "看词还原", "听音变形", "多层拆解"):
        group = [r.evidence for r in rows if r.direction == name and r.eligible]
        if not group:
            continue
        n, d = sum(bool(e.proof_day) for e in group), len(group)
        status = f"{n} / {d}"
        tip = ("换词再练" if any(e.errors for e in group)
               else "隔日再验证" if any(e.due(plan.day+1) for e in group)
               else "已换词验证" if all(e.transfers for e in group) else "继续独立作答")
        directions += [u.row(note(name, 16, "ink", bold=True, weight=1.5),
                             bar(n, d), note(status, 14, "ink", center=True)),
                       note(tip, 13, gap=0)]
    if directions:
        controls.append(box(*directions))
    controls += [note(f"截至明天 · {len(due)} 类到期", 16, "accent", bold=True),
                 note("按已练规则统计。保留旧课达标记录，不计入主线。", 13)]
    close = back or owner.home

    def preview():
        lines = [note("根据现有记录估算，实际顺序随练习结果调整。")]
        for direction in dict.fromkeys(r.direction for r in rows if r.eligible):
            group = [r.evidence for r in rows if r.direction == direction and r.eligible]
            count = sum(bool(e.due(plan.day+1)) for e in group)
            errors = sum(bool(e.errors) for e in group)
            if count or errors:
                lines.append(box(note(direction, 17, "ink", bold=True),
                                 note(f"截至明天到期 {count} 类 · 待巩固 {errors} 类")))
        if len(lines) == 1:
            lines.append(note("暂无到期规则，可继续下一课。"))
        owner.screen("verb_options", *lines, title="预览明天", on_back=lambda: records(owner, step, back))

    def revisit(active):
        records(active, step)

    target = practice_target(owner, focus, revisit) if focus else None
    if back is None:
        controls.append(link("重置整个活用支线…", lambda: confirm_reset(owner, step)))
    controls.append(footer("预览明天", preview, button("针对练习" if target else "现在试练",
                                                      target or (lambda: open_step(owner, step, back=revisit)))))
    owner.screen("verb_options", *controls, title="学习记录", on_back=close)


def confirm_reset(owner, step):
    pending, totals, passed, _, _ = runtime.route_inventory(owner)
    data = runtime.load_course(owner)
    total = sum(n for _, n in totals.values())

    def cancel():
        records(owner, step)

    def reset():
        app = owner.app
        if app._verb_drill is not owner or owner.view is not view or app.page != "verb_options":
            return
        try:
            runtime.reset_progress(owner)
        except Exception:
            app.alert("重置失败，原进度已保留。请重试。")
            return
        owner.home()

    owner.screen("verb_options",
                 note("从第一课「ます形」重新开始？", 21, "ink", bold=True),
                 note(f"已学 {len(data['done'])} 组规则 · 已达标 {len(passed)}/{total} 课"),
                 note(f"未完成 {len(pending) + sum(bool(data[k]) for k in ('learn', 'last', 'review'))} 轮"),
                 box(note("清除整个「形式与变化」支线", 17, "bad", bold=True),
                     note("包括全部专项和自由练习的阅读进度、作答记录、规则掌握情况、待复习项和未完成的草稿。")),
                 note("保留主线、假名学习记录和练习设置。此操作无法撤销。", 16, "ink"),
                 button("确认重置整个支线", reset),
                 footer("取消", cancel), title="重置活用支线", on_back=cancel)
    view = owner.view


def practice_target(owner, focus, revisit):
    """Use an ordinary short lesson round. Never replace a pending lesson."""
    from dataclasses import replace
    from ..predicate_drill import progress
    from .route_ui import resolve
    from .forms import LABELS
    section, source, target, _, medium = focus.key.split("|")
    if section == "verb":
        chapter = target if target in LABELS else None
    elif section in progress.BRANCHES:
        chapter = next((k for k, targets in progress.lessons(section).items() if target in targets), None)
    else:
        return None
    if not chapter:
        return None
    branch = resolve(owner, route.Step(section, chapter))
    if not branch or route.pending(branch.progress["lessons"].get(chapter, {}).get("practice", {})):
        return None
    opts = replace(branch.chapter_options(chapter), medium=medium)
    pool = list(branch.bank.cards(opts))
    matches = [c for c in pool if mastery.skill(c, section) == focus.key]
    if not matches:
        return None

    def start():
        profile = runtime.plan(branch)
        cards = session.choices(matches, 3, branch.rng, profile)
        branch.app._verb_drill = branch
        if branch.enter(chapter, render=False):
            branch.round_back = lambda: revisit(branch)
            branch.supplement(opts, cards, pool)
        else:
            branch.app._verb_drill = owner
    return start


def recap(card):
    c = getattr(card, "card", card)
    form = getattr(c, "result", None)
    if form and not c.shared:
        return c.given.written + " → " + form.written
    return c.reason


def summary(drill, *, expanded=False):
    r = drill.state["round"]
    counts = Counter(r["results"])
    total = len(r["keys"])
    n = counts["correct"]
    missed = total - counts["skip"] - n
    proof = getattr(drill, "round_proof", {}).get(r["id"], {})
    known = all(i in proof for i, value in enumerate(r["results"]) if value == "correct")
    label = f"独立答对 {sum(proof.values())} 题" if known else f"答对 {n} 题"
    step = (route.Step(drill.section, drill.key) if hasattr(drill, "owner")
            else route.Step(drill.section, focus=r["options"].get("focus", ""),
                            topic=route.pending_step(drill.section, drill.state).topic))
    rows = list(zip((drill.index[k] for k in r["keys"]), r["results"]))
    mistake = next((c for c, result in rows if result not in ("correct", "skip")), None)
    outcome = dict(correct="✓", skip="跳过", unknown="不知道", wrong="×", stem="×")
    body = [box(u.row(note(f"{n} / {total}", 24, "ring", total=total, done=n, center=True, weight=1),
                      box(note(f"完成 {total - counts['skip']} 题", 18, "ink", bold=True),
                          note(label), note(f"需要巩固 {missed} 题"), role="plain", weight=1.5)))]
    if known and n > sum(proof.values()):
        shared = sum(c.shared and result == "correct" for c, result in rows)
        assisted = n - sum(proof.values()) - shared
        parts = [f"答对 {n} 题中，独答 {sum(proof.values())}"]
        if shared:
            parts.append(f"共答 {shared}")
        if assisted:
            parts.append(f"辅助或拆解 {assisted}")
        body.append(note(" · ".join(parts), 15))
    if counts["skip"] or counts["unknown"]:
        body.append(note(f"不知道 {counts['unknown']} 题计入巩固 · 跳过 {counts['skip']} 题不计错", 14))
    outcome_note = insights.reflection(rows, drill.section, proof)
    if outcome_note:
        title, examples = outcome_note
        key = mastery.skill(examples[0], drill.section)
        rule = next((r.caption for r in insights.records(runtime.plan(drill), step) if r.key == key), "")
        body.append(box(note(title, 17, "ink", bold=True),
                        *([note(rule, 16, "ink")] if rule else []),
                        *(note(recap(c), 18, "accent") for c in examples), role="mint"))
    elif mistake:
        body.append(box(note("再看一次变化", 16, "ink", bold=True), note(recap(mistake), 18), role="mint"))
    else:
        body.append(box(note("有跳过的题，暂不判断。" if counts["skip"] else "本轮全部答对，可隔日换词再练。"),
                        role="mint"))
    body.append(heading("本轮回顾", "学习记录  〉", lambda: records(drill, step, drill.done)))
    if total > 10:
        if not expanded:
            rows = [row for row in rows if row[1] not in ("correct", "skip")][:5]
        body.append(link("收起全部" if expanded else f"查看全部 {total} 题",
                         lambda: summary(drill, expanded=not expanded)))
    for start in range(0, len(rows), 10):
        body.append(box(*(u.row(note(recap(c), 18, "ink", weight=4, gap=7),
                                note(outcome[result], 15, "accent" if result == "correct" else "bad", center=True))
                          for c, result in rows[start:start+10])))
    follow = drill.finish_button() if hasattr(drill, "owner") else link("练习设置", drill.setup)
    if hasattr(drill, "owner"):
        u.mark_native_answer(follow, style="quiet")
    body.append(follow)

    def retry():
        new = session.retry(drill.state, drill.index)
        if new and drill.save(new):
            drill.round_back = drill.home
            drill.show()
    body.append(footer("结束练习", drill.home, button(f"重练 {missed} 题", retry) if missed else None))
    drill.screen("verb_done", *body, title="本轮小结", on_back=drill.home)

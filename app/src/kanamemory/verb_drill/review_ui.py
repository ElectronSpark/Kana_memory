"""Evidence and round summaries never award credit or change the scheduler."""
from collections import Counter

from .. import ui_components as u
from . import dashboard, route, runtime, session
from .surface import bar, box, footer, heading, link, note
from .ui import button


def records(owner, step, back=None):
    from .route_ui import open_step
    plan = runtime.plan(owner)
    rows = list(dashboard.evidence(plan, step))
    attempted = sum(e.attempts for _, _, e in rows)
    independent = sum(e.independent for _, _, e in rows)
    proved = sum(bool(e.proof_day) for _, _, e in rows)
    weak = sum(bool(e.errors) for _, _, e in rows)
    due = [e for _, _, e in rows if e.due(plan.day + 1)]

    def metric(n, label):
        return box(note(str(n), 23, "accent", center=True, bold=True),
                   note(label, 13, center=True), role="plain", weight=1)
    controls = [note(step.title + "    ·    累计", 19, "ink", bold=True),
                box(u.row(metric(attempted, "作答次数"), metric(independent, "独立答对"),
                          metric(f"{proved}/{len(rows)}", "已练规则"))),
                note(f"待巩固 {weak} 类", 17, "amber" if weak else "ink", bold=True, gap=15)]
    directions = []
    for name in ("看词变形", "听音还原", "看词还原", "听音变形", "多层拆解"):
        group = [e for direction, _, e in rows if direction == name]
        n, d = sum(bool(e.proof_day) for e in group), len(group)
        status = "未练习" if not d else f"{n} / {d}"
        tip = ("暂不判断" if not d else "换词再练" if any(e.errors for e in group)
               else "隔日再验证" if any(e.due(plan.day+1) for e in group)
               else "已换词验证" if all(e.transfers for e in group) else "继续独立作答")
        directions += [u.row(note(name, 16, "ink", bold=True, weight=1.5),
                             bar(n, d), note(status, 14, "ink", center=True)),
                       note(tip, 13, gap=0)]
    controls += [box(*directions), note(f"截至明天 · {len(due)} 类到期", 16, "accent", bold=True),
                 note("按已练规则统计。保留旧课达标记录，不计入主线。", 13)]
    close = back or owner.home

    def preview():
        lines = [note("根据现有记录估算，实际顺序随练习结果调整。")]
        for direction in dict.fromkeys(name for name, _, _ in rows):
            group = [e for name, _, e in rows if name == direction]
            count = sum(bool(e.due(plan.day+1)) for e in group)
            errors = sum(bool(e.errors) for e in group)
            if count or errors:
                lines.append(box(note(direction, 17, "ink", bold=True),
                                 note(f"截至明天到期 {count} 类 · 待巩固 {errors} 类")))
        if len(lines) == 1:
            lines.append(note("暂无到期规则，可继续下一课。"))
        owner.screen("verb_options", *lines, title="预览明天", on_back=lambda: records(owner, step, back))

    controls.append(footer("预览明天", preview, button("现在试练", lambda: open_step(owner, step))))
    owner.screen("verb_options", *controls, title="学习记录", on_back=close)


def recap(card):
    c = getattr(card, "card", card)
    form = getattr(c, "result", None)
    if form and not c.shared:
        return c.given.written + " → " + form.written
    return c.reason


def summary(drill):
    r = drill.state["round"]
    counts = Counter(r["results"])
    total = len(r["keys"])
    n = counts["correct"]
    missed = total - counts["skip"] - n
    proof = getattr(drill, "round_proof", {}).get(r["id"], {})
    label = f"独立答对 {sum(proof.values())} 题" if len(proof) + counts["skip"] == total else f"答对 {n} 题"
    step = route.Step(drill.section, drill.key if hasattr(drill, "owner") else "",
                      r["options"].get("focus", ""))
    rows = list(zip((drill.index[k] for k in r["keys"]), r["results"]))
    mistake = next((c for c, result in rows if result not in ("correct", "skip")), None)
    outcome = dict(correct="✓", skip="跳过", unknown="不知道", wrong="×", stem="×")
    body = [box(u.row(note(f"{n} / {total}", 24, "ring", total=total, done=n, center=True, weight=1),
                      box(note(f"完成 {total - counts['skip']} 题", 18, "ink", bold=True),
                          note(label), note(f"需要巩固 {missed} 题"), role="plain", weight=1.5)))]
    if mistake:
        body.append(box(note("再看一次变化", 16, "ink", bold=True), note(recap(mistake)), role="mint"))
    else:
        body.append(box(note("有跳过的题，暂不判断。" if counts["skip"] else "本轮全部答对，可隔日换词再练。"),
                        role="mint"))
    body.append(heading("本轮回顾", "学习记录  〉", lambda: records(drill, step, drill.done)))
    for start in range(0, len(rows), 10):
        body.append(box(*(u.row(note(recap(c), 16, "ink", weight=4, gap=7),
                                note(outcome[result], 15, "accent" if result == "correct" else "bad", center=True))
                          for c, result in rows[start:start+10])))
    follow = drill.finish_button() if hasattr(drill, "owner") else link("练习设置", drill.setup)
    if hasattr(drill, "owner"):
        u.mark_native_answer(follow, style="quiet")
    body.append(follow)

    def retry():
        new = session.retry(drill.state, drill.index)
        if new and drill.save(new):
            drill.show()
    body.append(footer("结束练习", drill.home, button(f"重练 {missed} 题", retry) if missed else None))
    drill.screen("verb_done", *body, title="本轮小结", on_back=drill.home)

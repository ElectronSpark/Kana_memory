"""One continuation surface inside the existing drill setup."""
from .. import ui_components as u
from . import route, runtime
from .ui import button, pinned, row_buttons


def open_step(owner, step):
    app = owner.app
    if step.section == "free":
        drill = owner.open_free()
        if not drill:
            return
        if step.focus:
            drill.choose("focus", step.focus)
    else:
        drill = runtime.open_drill(app, step.section)
        if not drill:
            return
        if step.chapter:
            drill.open_track()
            branch = app._verb_drill
            if getattr(branch, "owner", None) is not drill:
                return
            branch.enter(step.chapter)
            if branch.key != step.chapter:
                return
            drill = branch
    if step.resume:
        drill.resume()


def show(owner):
    plan = runtime.plan(owner)
    pending, pick, totals, review = runtime.recommendations(owner, plan)
    controls = []

    def action(step, label="", primary=False):
        return button(label + step.title, lambda: open_step(owner, step), primary=primary)

    if pending:
        controls.append(u.label("未完成 · 保留原题和输入", bold=True))
        controls.extend(action(s, "继续 · ") for s in pending[1:])
    controls.append(u.label("待巩固或到期" if review else "接下来可以练", bold=True))
    if pending:
        controls.append(action(pick))
    else:
        controls.append(u.label(pick.title, size=20))
    controls.append(u.label("起步进度 · 每课先练 5 个词", bold=True))
    for section, (done, total) in totals.items():
        def branch(k=section):
            drill = runtime.open_drill(owner.app, k)
            if drill:
                drill.open_track()
        controls.append(button(f"{runtime.SECTIONS[section]}　{done}/{total}", branch))
    controls.append(u.label("单项与选修", bold=True))
    controls.extend(row_buttons([action(route.Step(s)) for s in tuple(runtime.SECTIONS)[3:]]))
    rows = list(plan.rules.items())
    for medium, label in (("text", "看词"), ("audio", "听音")):
        items = [e for key, e in rows if key.endswith("|" + medium)]
        status = (f"练过 {len(items)} · 独答 {sum(bool(e.proof_day) for e in items)}"
                  f" · 隔日换词 {sum(bool(e.transfers) for e in items)}" if items else "未测")
        controls.append(u.label(f"{label}　{status}", size=15))
    controls.append(u.label("仅统计新版规则记录。旧达标与教程进度保留。", size=14))
    def explore(guide):
        drill = owner.open_free()
        if drill:
            drill.guide_menu() if guide else drill.targets()

    controls.append(u.row(button("规则讲解", lambda: explore(True)),
                          button("指定变形", lambda: explore(False))))
    primary = pending[0] if pending else pick
    controls.append(pinned(action(primary, "继续 · " if pending else "前往 · ", True)))
    owner.screen("verb_options", *controls, title="继续专项学习",
                 subtitle="广度优先" if plan.breadth else "深度优先")

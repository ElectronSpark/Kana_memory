"""Worked examples for supplementary steps, read from the same eligible card pools."""
from .. import ui_components as u
from ..verb_drill import contrast
from ..verb_drill.surface import box, footer, link, note, roman_switch
from . import bank


def example(step):
    if step.focus:
        pool = bank.extensions.cards("text", step.focus)
    else:
        pool = bank.topic_cards(step.section, "text")
    # Keep every accepted analysis. Some topics exist only in the reverse direction.
    fallback = None
    for c in pool:
        if step.topic and c.target != step.topic or c.shared:
            continue
        if c.source == "split":
            continue
        if c.source in ("restore", "expand") and step.topic not in ("rough", "duty"):
            continue
        if step.section == "number":
            return c
        if c.solutions:
            if len(c.solutions) == 1 or step.section == "compound":
                return c
            if fallback is None or len(c.solutions) < len(fallback.solutions):
                fallback = c
    return fallback


def show(owner, step, back, practice=None, level=0):
    from . import clue_rules, clue_ui, curriculum, guide

    def refresh(depth=level):
        show(owner, step, back, practice, depth)
    roman, switch = roman_switch(owner, refresh)
    body = [u.row(link("全部讲解", lambda: guide.menu(owner, back=refresh)), switch),
            note(step.title, 20, "ink", bold=True)]
    c = example(step)
    if not c:
        body.append(note("本组可从题目查看适用的写法与读音。"))
    elif step.section == "number":
        body.append(box(note(c.item.written, 23, "ink"), note(" ／ ".join(c.item.readings), 20, "accent")))
    else:
        chosen = next((x for x in c.solutions if getattr(x, "topic", None) == step.topic), c.solutions[0])
        if step.section == "auxiliary":
            from ..auxiliary_drill.forms import steps
            body += [note(chosen.description, 17, "accent"),
                     note(steps(chosen.item, chosen.tags, chosen.form), 18, "ink")]
        elif step.section == "compound":
            from ..compound_drill.ui import CompoundDrill
            body.extend(CompoundDrill.explanation(owner, c, chosen))
        else:
            path = c.steps(chosen)
            for a, b in zip(path, path[1:]):
                body.append(box(contrast.comparison(a.written, b.written, (a.kana, b.kana), roman,
                                                    lambda x=a, y=b: owner.app.speak_text(x.kana + "。" + y.kana))))
            others = dict.fromkeys(c.steps(x)[-1].written for x in c.solutions
                                   if c.steps(x)[-1].written != path[-1].written)
            if others:
                body.append(note("同一题面还可接受　" + " ／ ".join(others), 16, "ink"))
        if step.section != "compound":
            body.append(note("先找没变的部分，再看词尾。还原时按题面指定的方向作答。"))
    if c:
        section = bank.extensions.section(step.focus) if step.focus else step.section
        slot = curriculum.classify(section, c)
        if slot:
            clue = clue_rules.lesson(curriculum.GROUPS[slot[0]], c.item)
            body.extend(clue_ui.disclosure(clue, roman, level, refresh))
    body.append(footer("进入练习设置" if practice else "返回", practice or back))
    owner.screen("verb_options", *body, title="本组变化", on_back=back)

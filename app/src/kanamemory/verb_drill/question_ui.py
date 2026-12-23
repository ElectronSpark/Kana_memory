"""Reuse the course editor, spelling controls, annotations and feedback signals."""
from .. import ui_components as u
from ..answer_feedback import build_answer_feedback
from ..answer_input import JapaneseBlank, has_latin
from ..answer_input_ui import answer_controls, prepare_submission
from . import contrast, mastery
from .surface import box, link, note, style, roman_switch
from ..ui_components import mark_native_answer as mark
from . import session
from .forms import LABELS, Verb, normalize
from .ui import button, pinned, row_buttons, word


def gap_for(card):
    parts = (card.left, "（　）", card.right)
    text = "".join(parts)
    segments = []
    if card.left:
        segments.append({"surface": card.left})
    segments.append({"surface": parts[1] + parts[2]})
    prompt = u.label(text, size=24, text_role="study")
    prompt._feedback_fragment = {"plan": {"prompt": text, "segments": segments}, "font_size": 24}
    return parts, prompt


def help_text(card, state):
    c = getattr(card, "card", card)
    if c.source == "split":
        return ""
    if c.script == "audio" and hasattr(c, "width"):
        return ""
    if getattr(c, "connector_choices", ()):
        return "从下方选择接续方式，再提交。"
    text = "先听原题。可重播，或改看文字。" if c.script == "audio" and not state["text"] else ""
    return text + {"tail": "只填下划线处的完整词尾，保留前面的部分。",
                   "change": "只填中间变化的部分，两侧文字已给出。"}.get(
                       c.blank, "写出要求的完整形式，不加句子。多种合法答案任选一种。")


def prompt(drill, card, audio):
    target = card.label
    if card.hint:
        target += " · " + card.hint
    goal = {"tail": "填完整词尾", "change": "只填变化部分"}.get(card.blank, "写出完整词形")
    if getattr(card, "connector_choices", ()):
        goal = "选择接续方式"
    if audio:
        goal = "听一听，" + goal
    elif drill.state["round"]["text"]:
        goal = "已看文字 · 本题不验证听力"
    body = [note(goal, 20, "ink", center=True, bold=True, gap=18)]
    if audio:
        heard = drill.state["round"]["heard"]
        body.append(link("重播" if heard else drill.play_label, drill.listen, "wave"))
        if heard:
            body.append(u.row(note("点按重播", 14, center=True), link("改看文字", drill.as_text)))
        else:
            body.append(note("点按播放", 14, center=True))
    else:
        cue = card.given.kana if drill.state["round"]["text"] else card.prompt
        kana = card.given.kana if card.script == "ruby" else ""
        body.append(style(word(drill.app, cue, kana, 39 if len(cue) <= 8 else 27), "plain", center=True, gap=18))
    if drill.state["round"].get("hint"):
        body.append(word(drill.app, card.verb.word, card.verb.kana, 19))
    body.append(note(target, 14, "chip", center=True, gap=9))
    return body


def ask(drill, card, identity, subtitle):
    app = drill.app
    r = drill.state["round"]
    status = u.label("", size=13, color=u.MUTED)
    audio = card.script == "audio" and not r["text"]
    cue = card.given.kana if r["text"] else card.prompt
    body = prompt(drill, card, audio)
    gap = gap_for(card)
    visible = cue + "".join(gap[0])
    choices = getattr(card, "connector_choices", ())
    question = JapaneseBlank(identity, visible, (list(card.slots), [])) if not choices else None
    field = None
    view = None

    def active():
        return (view is not None and app.page == "verb_question"
                and drill.view is view and app._verb_drill is drill)

    def save_field(widget, **kwargs):
        if active():
            drill.update(draft=widget.value or "", mode=getattr(widget, "spelling_mode", r["mode"]),
                         script=widget.kana_script)

    def submit(*args, reveal=False, **kwargs):
        if not active():
            return
        value = (field.value if field is not None else r["draft"]) or ""
        if not reveal and field is not None:
            ok, value = prepare_submission(question, value, status, field=field)
            if not ok:
                return
            if has_latin(value):
                status.text = "请先补全罗马音。"
                return
        try:
            new = session.submit(drill.state, drill.index, value, reveal=reveal)
        except ValueError as err:
            status.text = str(err)
            return
        if drill.save(new):
            if field is not None:
                u.dismiss_keyboard(field)
            drill.show()

    tools = u.col()

    def toggle():
        if tools.children:
            tools.clear()
            return
        actions = [button("跳过", drill.skip), button("反馈", lambda: drill.app.begin_page_feedback())]
        if card.allow_hint and not r["hint"]:
            def hint():
                if drill.update(hint=True):
                    drill.show()
            actions.append(button("看原形读音", hint))
        tools.add(u.row(*actions))

    actions = u.row(mark(button("更多", toggle, quiet=True), advance="more"),
                    mark(button("不知道", lambda: submit(reveal=True)), advance="reveal"),
                    mark(button("提交", submit, primary=True), advance="submit", weight=2))
    if choices:
        def pick(value):
            if active() and drill.update(draft=value if value != r["draft"] else ""):
                drill.show()
        body.append(word(app, card.left + "［" + (r["draft"] or "　") + "］" + card.right))
        body.extend((tools, status))
        keys = [button(k, lambda k=k: pick(k), selected=k == r["draft"]) for k in choices]
        body.extend(pinned(row) for row in row_buttons(keys))
        body.append(pinned(actions))
        drill.screen("verb_question", *body, subtitle=subtitle, identity=identity)
        view = drill.view
        return
    guided_verb = r["options"].get("guided", False) and drill.index[r["keys"][r["pos"]]].section == "verb"
    field, controls = answer_controls(
        u, question, r["draft"], save_field, active, gap=gap, spelling=(r["mode"], r["mode"]),
        saved_script=r["script"], on_script_change=save_field, on_submit=submit,
        submit_control=actions, native_rows=u.current_platform == "android", tap_undo_last=guided_verb)
    style(controls[0], "input", center=True, gap=3 if audio else 9)
    body.extend((*controls, tools, status))
    drill.screen("verb_question", *body, subtitle=subtitle, identity=identity)
    view = drill.view
    u.focus_answer(field, active)


def result(drill, card, identity, subtitle, expanded=None):
    app = drill.app
    r = drill.state["round"]
    outcome = r["results"][-1]
    signal = {"correct": "correct", "unknown": "revealed"}.get(outcome, "incorrect")
    if expanded is None:
        expanded = outcome != "correct" or getattr(drill, "compare_rule", False)

    def refresh(show=expanded):
        if app._verb_drill is drill and drill.state["round"] is r and app.page in ("verb_result", "verb_options"):
            result(drill, card, identity, subtitle, show)
    roman, toggle = roman_switch(drill, refresh)
    answer = card.submitted_form(r["entered"]) if outcome == "correct" else card.result
    body = [build_answer_feedback({"outcome": signal, "revealed": signal == "revealed"},
                                  distinguish_reveal=True)]
    reason = card.reason if answer == card.result else card.given.kana + " → " + answer.kana
    if card.target == "base" and card.source == "masu" and not card.shared:
        kind = getattr(card.item, "kind", "")
        if kind == "ichidan":
            reason = "一段动词去掉「ます」，再接「る」。"
        elif kind in ("godan", "iku", "aru"):
            reason = f"去掉「ます」，把「{card.given.kana[-3]}」换回「{answer.kana[-1]}」。"
        else:
            reason = card.given.kana + " → " + answer.kana
    if outcome in ("stem", "wrong"):
        expected = card.answer
        if card.blank == "whole" and not card.shared and any("一" <= c <= "龯" for c in r["entered"]):
            expected = answer.written
        entered = normalize(r["entered"])
        if card.script == "audio":
            body.append(note("原题　" + card.given.kana, 21, "ink", center=True, bold=True))
        wrong = card.left + entered + card.right
        correct = card.left + expected + card.right
        body.append(box(contrast.comparison(wrong, correct, (entered, expected) if not card.left else
                                            (card.result.sound + entered + card.right, answer.kana),
                                            roman, wrong=True)))
        reason = ("词尾正确，请核对前面的部分。" if outcome == "stem" else
                  contrast.reason(entered, expected, reason, target=card.target))
        if card.script == "audio" and not set(entered).intersection(expected):
            reason = "先对照原音和目标音。" + reason
    else:
        body.append(word(app, answer.kana if card.shared else answer.written, answer.kana, 27))
    if answer.note:
        body.append(note(answer.note, 14))
    for other in (card.result, *card.alternatives):
        text = other.kana if card.shared else other.written
        if text != (answer.kana if card.shared else answer.written):
            body.append(word(app, text, other.kana, 20, target=other.note or "常用写法"))
    if outcome != "correct" or expanded or card.shared:
        body.append(box(note(reason, 17, "ink", bold=True), role="mint"))
    if card.shared:
        body.append(note("共用题面 · 记录对错，不单独验证具体词项。", 15))
    else:
        body.append(u.row(note("同一条规则" if expanded else "词形变化", 17, "ink", weight=2, bold=True),
                          toggle))
        group = mastery.skill(drill.index[r["keys"][r["pos"]]], drill.section)
        reserved = {drill.index[k].item for k in r["keys"][r["pos"]+1:]}
        peer = next((getattr(c, "card", c) for c in drill.index.values()
                     if c.item not in reserved and c.item != card.item and not c.shared
                     and mastery.skill(c, drill.section) == group and hasattr(c, "result")), None)
        def rule(c, target):
            src = c.given
            kind = getattr(c.item, "kind", "")
            change_row = (kind == "godan" and c.target not in mastery.SOUND_CHANGES
                          and c.source not in mastery.SOUND_CHANGES and src.change != target.change)
            tails = kind in ("ichidan", "suru", "kuru", "godan", "aru", "iku") and c.target != "prohibition"
            return contrast.comparison(src.written, target.written, (src.kana, target.kana), roman,
                                       lambda: app.speak_text(src.kana + "。" + target.kana),
                                       row=(src, target) if change_row else None,
                                       tails=(src, target) if tails else None)
        pairs = [rule(card, answer)]
        if peer and expanded:
            pairs.append(rule(peer, peer.result))
        body.append(box(*pairs))
        if outcome == "correct":
            body.append(link("收起讲解" if expanded else "展开讲解与例词", lambda: refresh(not expanded)))
        from ..predicate_drill.bank import PredicateCard
        if isinstance(card.item, Verb) and card.target in LABELS and card.source in ("base", "masu") and expanded:
            from .lesson_ui import short
            body.append(link("查看规则 · " + LABELS[card.target],
                             lambda: short(drill, card.target, refresh, refresh, returning=True,
                                           card=card, answer=answer)))
        elif expanded and isinstance(card, PredicateCard):
            from ..predicate_drill.ui import predicate_rule
            body.append(link("查看规则 · " + card.label,
                             lambda: predicate_rule(drill, card, answer, refresh)))
    actions = [link("听正确词形", lambda: app.speak_text(answer.kana))]
    if card.source != "head":
        actions.insert(0, link("听原题", lambda: app.speak_text(card.given.kana)))
    body.append(u.row(*actions))
    body.append(pinned(button(drill.next_label(r), drill.next_card, primary=True)))
    drill.screen("verb_result", *body, subtitle=subtitle, identity=identity)

"""Reuse the course editor, spelling controls, annotations and feedback signals."""
from .. import ui_components as u
from ..answer_feedback import build_answer_feedback
from ..answer_input import JapaneseBlank, has_latin
from ..answer_input_ui import answer_controls, prepare_submission
from ..spelling_display import build_spelling_comparison
from ..ui_components import mark_native_answer as mark
from . import session
from .forms import ruby
from .ui import button, pinned, row_buttons, word


def gap_for(card):
    parts = (card.left, "（　）", card.right)
    text = "".join(parts)
    segments = ruby(card.left, card.result.sound) if card.left and card.script == "ruby" else []
    if not segments and card.left:
        segments.append({"surface": card.left})
    segments.append({"surface": parts[1] + parts[2]})
    prompt = u.label(text, size=24, text_role="study")
    prompt._feedback_fragment = {"plan": {"prompt": text, "segments": segments}, "font_size": 24}
    return parts, prompt


def ask(drill, card, identity, subtitle):
    app = drill.app
    r = drill.state["round"]
    status = u.label("", size=13, color=u.MUTED)
    body = []
    audio = card.script == "audio" and not r["text"]
    cue = card.given.kana if r["text"] else card.prompt
    target = card.label
    if card.hint:
        target += " · " + card.hint
    if audio:
        body.append(u.row(button("重播", drill.listen), u.label("→ " + target, size=20, bold=True, flex=1)))
    else:
        body.append(word(app, cue, card.given.kana if card.script == "ruby" else "", target=target))
    if r["hint"]:
        body.append(word(app, card.verb.word, card.verb.kana, 19))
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
        actions = [button("跳过", drill.skip)]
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
    field, controls = answer_controls(
        u, question, r["draft"], save_field, active, gap=gap, spelling=(r["mode"], r["mode"]),
        saved_script=r["script"], on_script_change=save_field, on_submit=submit,
        submit_control=actions, native_rows=u.current_platform == "android")
    body.extend((*controls, tools, status))
    drill.screen("verb_question", *body, subtitle=subtitle, identity=identity)
    view = drill.view
    u.focus_answer(field, active)


def result(drill, card, identity, subtitle):
    app = drill.app
    r = drill.state["round"]
    outcome = r["results"][-1]
    signal = {"correct": "correct", "unknown": "revealed"}.get(outcome, "incorrect")
    answer = card.submitted_form(r["entered"]) if outcome == "correct" else card.result
    body = [build_answer_feedback({"outcome": signal, "revealed": signal == "revealed"},
                                  distinguish_reveal=True),
            word(app, answer.kana if card.shared else answer.written, answer.kana, 27)]
    if answer.note:
        body.append(u.label(answer.note, size=14))
    for other in (card.result, *card.alternatives):
        text = other.kana if card.shared else other.written
        if text != (answer.kana if card.shared else answer.written):
            body.append(word(app, text, other.kana, 20, target=other.note or "常用写法"))
    if outcome in ("stem", "wrong"):
        expected = card.answer
        if card.blank == "whole" and not card.shared and any("一" <= c <= "龯" for c in r["entered"]):
            expected = answer.written
        body.append(build_spelling_comparison(app, expected, r["entered"], size=21))
        if outcome == "stem":
            body.append(u.label("词尾正确，请核对前面的部分。", size=14))
    reason = card.reason if answer == card.result else card.given.kana + " → " + answer.kana
    body.append(u.label(reason, size=18, text_role="study"))
    if getattr(drill, "compare_rule", False) and not card.shared:
        from .mastery import skill
        group = skill(drill.index[r["keys"][r["pos"]]])
        reserved = set(r["keys"][r["pos"]+1:])
        peer = next((other for other in drill.index.values()
                     if other.key not in reserved and other.item != card.item and not other.shared
                     and skill(other) == group and hasattr(other, "result")), None)
        if peer:
            body.append(u.label("同一规律　" + peer.given.kana + " → " + peer.result.kana,
                                size=17, text_role="study"))
    actions = [button("听正确词形", lambda: app.speak_text(answer.kana))]
    if card.source != "head":
        actions.insert(0, button("听原题", lambda: app.speak_text(card.given.kana)))
    body.append(u.row(*actions))
    last = r["pos"] + 1 == len(r["keys"])
    body.append(pinned(button("查看结果" if last else "下一题", drill.next_card, primary=True)))
    drill.screen("verb_result", *body, subtitle=subtitle, identity=identity)

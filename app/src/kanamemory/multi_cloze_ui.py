"""One shared retained control for reviewed multi-gap exercises."""
from copy import deepcopy
import unicodedata

import kanamemory.multi_cloze as cloze
from .cloze_presentation import choice_display, draft_prompt_plan


def prompt_view(app, u, question, draft, preferences=None, *, size=20, known_ids=None):
    """A retained sentence view; only saved edits may replace its blank markers.

    known_ids: see question_support.prompt_support (kana for unlearned words of the sentence).
    """
    from .question_support import prompt_support, render_prompt_plan

    base = prompt_support(question, preferences, known_ids)
    holder = u.col()
    holder._feedback_fragment = {'kind': 'multi_cloze_prompt', 'question_id': question.get('id')}

    def update(value):
        plan = draft_prompt_plan(question, value, base)
        block = render_prompt_plan(app, question, plan, size=size)
        holder.clear()
        holder.add(block)
        holder._prompt_support = plan
        holder._feedback_fragment.update(plan=deepcopy(plan), draft=deepcopy(value), font_size=size)

    holder._render_cloze_draft = update
    update(draft)
    return holder


def _columns(app, u, labels):
    try:
        width = max(160, float(app.main_window.size.width) - 48)
    except (AttributeError, TypeError, ValueError):
        width = 312
    scale = getattr(u, "font_scale", lambda: 1)()
    longest = max((sum(2 if unicodedata.east_asian_width(c) in {"W", "F"} else 1
                       for c in label) for label in labels), default=1)
    return 2 if longest * 8 * max(1, scale) + 32 <= width / 2 else 1


def _style(widget, **values):
    for key, value in values.items():
        if isinstance(widget.style, dict):
            widget.style[key] = value
        else:
            setattr(widget.style, key, value)


def _bank_labels(question, slots, known_ids, *, shorten):
    """Keep values intact. A word shared by two gaps can have different displayed fragments."""
    from .question_support import word_bank_readings

    displayed = {}
    for slot in slots:
        choices = slot["choices"]
        # A shortened choice only makes sense alongside its in-sentence context.
        if shorten:
            rows = choice_display(choices)["choices"]
            shown = {row["value"]: row["label"] for row in rows}
        else:
            shown = {value: value for value in choices}
        displayed[slot["id"]] = shown
    readings = word_bank_readings(question, known_ids, displayed)
    return {key: [(raw, "不加字" if text == "∅" and raw != text else readings.get(key, {}).get(raw, text))
                  for raw, text in choices.items()] for key, choices in displayed.items()}


def controls(app, u, question, draft, on_change, on_submit, is_active, *, prompt=None, known_ids=None):
    """Persist before display; callbacks are inert after leaving or submitting.

    With known_ids the word-bank buttons of every gap show inline kana when the
    bank holds a word the learner has not learned (question_support.option_labels:
    all words or none); a button still selects the raw value.
    """
    spec = cloze.specification(question)
    cloze.validate_draft(question, draft)
    bank = _bank_labels(question, spec["slots"], known_ids, shorten=prompt is not None)
    phone = getattr(u, "current_platform", None) == "android"
    narrow = phone and _columns(app, u, ["还差 2 空", "撤销 ②"]) == 1
    state = {**deepcopy(draft), **(cloze.initial_draft(question) if cloze.STATE_KEY not in draft else {})}
    holder, slots_box, choices_box = u.col(), u.col(), u.col()
    status = u.label("", size=12, color=u.MUTED)
    if hasattr(u, "announce_changes"):
        u.announce_changes(status)
    context = {"question": question, "draft": state, "locked": False,
               "slots": {}, "choices": [], "status": status, "prompt": prompt}
    holder._multi_cloze_context = context
    holder._feedback_fragment = {"kind": "multi_cloze", "question": deepcopy(question), "draft": deepcopy(state)}

    def active():
        return not context["locked"] and is_active()

    def save(proposal):
        if not active():
            return
        if proposal == context["draft"]:
            return
        try:
            result = on_change(deepcopy(proposal))
        except Exception as exc:
            from .diagnostic_events import record_error
            record_error("multi_cloze", "save", exc)
            status.text = "输入未保存，请重试。"
            return
        if result is False:
            status.text = "输入未保存，请重试。"
            return
        previous = context["draft"][cloze.STATE_KEY]
        updated = proposal[cloze.STATE_KEY]
        context["draft"] = proposal
        holder._feedback_fragment["draft"] = deepcopy(proposal)
        status.text = ""
        next_slot = updated["active_slot"]
        if phone and previous["active_slot"] != next_slot and previous["values"] != updated["values"]:
            status.text = f"当前是第 {positions[next_slot]} 空。"
        render()

    def choose_slot(identity):
        if active():
            save(cloze.edit_slot(question, context["draft"], slot_id=identity))

    def choose_value(identity, value, source):
        if (active() and context["choices"] is source
                and context["draft"][cloze.STATE_KEY]["active_slot"] == identity):
            save(cloze.edit_slot(question, context["draft"], slot_id=identity, value=value))

    def clear(widget=None):
        if active():
            save(cloze.undo_selection(question, context["draft"]))

    def submit(widget=None):
        if not active() or not context["draft"].get("answer"):
            return
        context["locked"] = True
        render(update_prompt=False)
        try:
            result = on_submit(context["draft"]["answer"])
        except Exception as exc:
            from .diagnostic_events import record_error
            record_error("multi_cloze", "commit", exc)
            result = False
        if result is False:
            context["locked"] = False
            status.text = "未提交，请重试。"
            render(update_prompt=False)
        elif result is not True:
            # A guide can show local feedback and keep this same exercise
            # editable. Only an explicit terminal receipt locks its controls.
            context["locked"] = False
            status.text = ""
            render(update_prompt=False)

    labels = [chr(0x2460 + index) for index in range(len(spec["slots"]))]
    numbers = {slot["id"]: label for slot, label in zip(spec["slots"], labels)}
    positions = {slot["id"]: number for number, slot in enumerate(spec["slots"], 1)}
    count = min(2 if narrow else 3, len(labels))
    buttons = []
    for index, slot in enumerate(spec["slots"]):
        button = u.button(labels[index], lambda w=None, identity=slot["id"]: choose_slot(identity),
                          flex=1, compact=True, multiline=True, text_role="study")
        context["slots"][slot["id"]] = button
        buttons.append(button)
    for start in range(0, len(buttons), count):
        slots_box.add(u.row(*buttons[start:start + count]))
    context["clear"] = u.button("撤销", clear, compact=True, multiline=True, **({} if narrow else {"flex": 1}))
    context["submit"] = u.button("提交", submit, primary=True, **({} if narrow else {"flex": 2}),
                                 **({"multiline": True} if phone else {}))
    actions = (u.col if narrow else u.row)(context["clear"], context["submit"])
    if phone:
        # The next slot can have more or longer choices. Never insert a live submit button
        # at the position of a choice the learner has just tapped.
        holder.add(slots_box, actions, status, choices_box)
    else:
        holder.add(slots_box, choices_box, actions, status)

    choice_slot = None

    def render(*, update_prompt=True):
        nonlocal choice_slot
        draft_state = context["draft"][cloze.STATE_KEY]
        identity, values = draft_state["active_slot"], draft_state["values"]
        for number_in_sentence, slot in enumerate(spec["slots"], 1):
            button = context["slots"][slot["id"]]
            selected = slot["id"] == identity
            filled = slot["id"] in values
            number = numbers[slot["id"]]
            text = (("换 " if filled else "填 ") + number if selected
                    else number + (" 已填" if filled else ""))
            if button.text != text or not getattr(button, "_cloze_named", False):
                button.text = text
                description = f"第 {number_in_sentence} 空，{('已填' if filled else '未填')}"
                if hasattr(u, "describe_android"):
                    u.describe_android(button, description + ("，当前空" if selected else ""))
                button._cloze_named = True
            _style(button, font_weight="bold" if selected else "normal",
                   background_color=u.GREEN if selected else "#E4EEE8",
                   color=u.WHITE if selected else u.GREEN)
            button.enabled = not context["locked"]
        if identity != choice_slot:
            choices = []
            captions = [caption for _, caption in bank[identity]]
            for raw, caption in bank[identity]:
                button = u.button(caption, lambda w=None, i=identity, v=raw: choose_value(i, v, choices),
                                  flex=1, multiline=True, text_role="ui" if caption == "不加字" else "study")
                choices.append(button)
            context["choices"] = choices
            choice_slot = identity
            columns = _columns(app, u, captions)
            rows = [u.row(*choices[start:start + columns]) for start in range(0, len(choices), columns)]
            u.sync_children(choices_box, rows)
        for button in context["choices"]:
            button.enabled = not context["locked"]
        undo = cloze.undo_target(spec["slots"], draft_state)
        context["clear"].text = f"撤销 {numbers[undo]}" if undo else "撤销"
        context["clear"].enabled = bool(undo) and not context["locked"]
        context["submit"].enabled = bool(context["draft"].get("answer")) and not context["locked"]
        if phone:
            remaining = len(numbers) - len(values)
            context["submit"].text = f"还差 {remaining} 空" if remaining else "提交"
        if prompt is not None and update_prompt:
            prompt._render_cloze_draft(context['draft'])

    render()
    return holder

"""One shared retained control for reviewed multi-gap exercises."""
from copy import deepcopy
import unicodedata

import kanamemory.multi_cloze as cloze
from .cloze_presentation import choice_display, draft_prompt_plan


def prompt_view(app, u, question, draft, preferences=None, *, size=20, known_ids=None):
    """A retained sentence view; only saved edits may replace its blank markers.

    Keep the full sentence in the feedback plan even when its slots are buttons.
    """
    from .question_support import answering_prompt_support, render_prompt_plan

    base = answering_prompt_support(question, preferences, known_ids)
    holder = u.col()
    holder._feedback_fragment = {'kind': 'multi_cloze_prompt', 'question_id': question.get('id')}

    def update(value):
        ranges = []
        plan = draft_prompt_plan(question, value, base, slot_ranges=ranges)
        inline = getattr(holder, "_inline_slots", None)
        if inline is None:
            block = render_prompt_plan(app, question, plan, size=size)
            holder.clear()
            holder.add(block)
        else:
            inline(plan["prompt"], ranges)
        holder._prompt_support = plan
        holder._feedback_fragment.update(plan=deepcopy(plan), draft=deepcopy(value), font_size=size)

    holder._render_cloze_draft = update
    update(draft)
    return holder


def _layout_metrics(app, u):
    try:
        width = max(160, float(app.main_window.size.width) - 48)
    except (AttributeError, TypeError, ValueError):
        width = 312
    return width, max(1, getattr(u, "font_scale", lambda: 1)())


def _text_width(text, em):
    return sum(em if unicodedata.east_asian_width(c) in "WFA" else em * .6 for c in text)


def _sentence_rows(app, u, text, ranges, captions, make_slot):
    """Wrap in reading order. Preserve newlines and keep each gap as one touch target."""
    width, scale = _layout_metrics(app, u)
    rows, widgets = [], []
    used = 0

    def flush():
        nonlocal used
        if widgets:
            if width - used > width * .25:
                widgets.append(u.col(flex=round(width - used)))
            rows.append(u.row(*widgets))
            widgets.clear()
            used = 0

    def add(caption, key=None):
        nonlocal used
        # The label has no Android button inset. Let very long text wrap
        # inside one full row instead of splitting a touch target.
        text_width = _text_width(caption, 16 * scale * 96 / 72)
        units = min(width, text_width + 8 if key is None else max(56, text_width + 32))
        if used + units > width:
            flush()
        style = dict(flex=max(1, round(units)), margin_right=4, text_role="study")
        if key is None:
            widgets.append(u.label(caption, size=16, wrap=False, margin_top=9, **style))
        else:
            widgets.append(make_slot(key, style))
        used += units + 4

    previous = 0
    for start, end, key in [*ranges, (len(text), len(text), None)]:
        for line, part in enumerate(text[previous:start].split("\n")):
            if line:
                flush()
            if part:
                add(part)
        if key is not None:
            add(captions[key], key)
        previous = end
    flush()
    return rows


def _columns(app, u, labels):
    width, scale = _layout_metrics(app, u)
    longest = max((_text_width(label, 16 * scale) for label in labels), default=0)
    return 2 if longest + 32 <= width / 2 else 1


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
    readings = {} if known_ids is None else word_bank_readings(question, known_ids, displayed)
    return {key: [(raw, "不加字" if text == "∅" and raw != text else readings.get(key, {}).get(raw, text))
                  for raw, text in choices.items()] for key, choices in displayed.items()}


def controls(app, u, question, draft, on_change, on_submit, is_active, *, prompt=None, known_ids=None, more=None,
             reveal=None):
    """Persist before display; callbacks are inert after leaving or submitting.

    Visible Android sentences own their slot controls. Other surfaces, including
    listening tasks without a visible prompt, retain an explicit slot selector.
    """
    spec = cloze.specification(question)
    cloze.validate_draft(question, draft)
    phone = getattr(u, "current_platform", None) == "android"
    inline = phone and prompt is not None and hasattr(prompt, "_render_cloze_draft")
    bank = _bank_labels(question, spec["slots"], None if phone else known_ids, shorten=prompt is not None)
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
        if phone and not inline and previous["active_slot"] != next_slot and previous["values"] != updated["values"]:
            status.text = f"当前是第 {positions[next_slot]} 空。"
        render()

    def choose_slot(identity):
        if active():
            save(cloze.edit_slot(question, context["draft"], slot_id=identity, clear=inline))

    def choose_value(identity, value, source):
        if (active() and context["choices"] is source
                and not (inline and context["draft"].get("answer"))
                and context["draft"][cloze.STATE_KEY]["active_slot"] == identity):
            save(cloze.edit_slot(question, context["draft"], slot_id=identity, value=value))

    def clear(widget=None):
        if active():
            save(cloze.undo_selection(question, context["draft"]))

    def reset(widget=None):
        if active():
            save({**context["draft"], **cloze.initial_draft(question)})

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
    for index, slot in enumerate(() if inline else spec["slots"]):
        button = u.button(labels[index], lambda w=None, identity=slot["id"]: choose_slot(identity),
                          flex=1, compact=True, multiline=True, text_role="study")
        context["slots"][slot["id"]] = button
        buttons.append(button)
    for start in range(0, len(buttons), count):
        slots_box.add(u.row(*buttons[start:start + count]))
    if inline:
        context["reset"] = u.button("重置", reset, compact=True, flex=1, font_size=13, height=52, multiline=True)
        context["clear"] = u.button("撤销", clear, compact=True, flex=1, font_size=13, height=52, multiline=True)
        context["submit"] = u.button("提交", submit, primary=True, flex=2, multiline=True, font_size=16)
        shortcut = (reveal,) if reveal is not None else ()
        actions = u.row(more if more is not None else context["reset"], context["clear"], *shortcut, context["submit"])
        status._native_answer_dock = True
        holder.add(status, choices_box)
        prompt._native_answer = {"layout": "flow", "key": "cloze.sentence"}
        choices_box._native_answer_dock = True
        if more is None:
            holder.add(actions)
        else:
            context["actions"] = actions
    else:
        context["clear"] = u.button("撤销", clear, compact=True, multiline=True, **({} if narrow else {"flex": 1}))
        context["submit"] = u.button("提交", submit, primary=True, **({} if narrow else {"flex": 2}),
                                     **({"multiline": True} if phone else {}))
        actions = (u.col if narrow else u.row)(context["clear"], context["submit"])
        if phone:
            holder.add(slots_box, actions, status, choices_box)
        else:
            holder.add(slots_box, choices_box, actions, status)

    def draw_slots(text, ranges):
        current = context["draft"][cloze.STATE_KEY]
        slots = {}

        def make_slot(key, style):
            value = current["values"].get(key)
            selected = current["active_slot"] == key and value is None

            def edit(widget=None):
                if context["slots"] is slots:
                    choose_slot(key)

            button = u.button(value or numbers[key], edit, compact=True, multiline=True,
                              font_size=16, primary=selected, selected=bool(value), **style)
            button._native_answer_key = f"cloze.slot.{positions[key]}"
            button.enabled = not context["locked"]
            if hasattr(u, "describe_android"):
                label = f"第 {positions[key]} 空，" + (f"{value}，点按改填" if value else "未填")
                u.describe_android(button, label + ("，当前空" if selected else ""))
            slots[key] = button
            return button

        rows = _sentence_rows(app, u, text, ranges, {**numbers, **current["values"]}, make_slot)
        context["slots"] = slots
        prompt._native_answer["sentence"] = (text, tuple(ranges), slots)
        u.sync_children(prompt, rows)

    if inline:
        prompt._inline_slots = draw_slots
        if hasattr(u, "announce_changes"):
            u.announce_changes(prompt)

    choice_slot = None

    def render(*, update_prompt=True):
        nonlocal choice_slot
        draft_state = context["draft"][cloze.STATE_KEY]
        identity, values = draft_state["active_slot"], draft_state["values"]
        for number_in_sentence, slot in enumerate(() if inline else spec["slots"], 1):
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
        if identity != choice_slot or inline:
            choices = []
            captions = [caption for _, caption in bank[identity]]
            for raw, caption in bank[identity]:
                button = u.button(caption, lambda w=None, i=identity, v=raw: choose_value(i, v, choices),
                                  flex=1, multiline=True, text_role="ui" if caption == "不加字" else "study")
                choices.append(button)
            columns = _columns(app, u, captions)
            if inline:
                choices_box._native_answer = {"layout": "grid", "children": tuple(choices),
                                              "layout_args": {"columns": columns}}
            context["choices"] = choices
            choice_slot = identity
            rows = [u.row(*choices[start:start + columns]) for start in range(0, len(choices), columns)]
            u.sync_children(choices_box, rows)
        complete = bool(context["draft"].get("answer"))
        for button in context["choices"]:
            button.enabled = not context["locked"] and not (inline and complete)
        submit_button = context["submit"]
        submit_button.enabled = complete and not context["locked"]
        undo = cloze.undo_target(spec["slots"], draft_state)
        context["clear"].enabled = bool(undo) and not context["locked"]
        remaining = len(numbers) - len(values)
        if phone:
            submit_button.text = f"还差 {remaining} 空" if remaining else "提交"
        if inline:
            status.text = f"正在填第 {positions[identity]} 空" if remaining else "已填完，可点已填的词修改"
            context["reset"].enabled = bool(values or identity != spec["slots"][0]["id"]) and not context["locked"]
            _style(submit_button, background_color=u.GREEN if submit_button.enabled else u.NEUTRAL,
                   color=u.WHITE if submit_button.enabled else u.MUTED)
            if not update_prompt:
                for button in context["slots"].values():
                    button.enabled = not context["locked"]
        else:
            context["clear"].text = f"撤销 {numbers[undo]}" if undo else "撤销"
        if prompt is not None and update_prompt:
            prompt._render_cloze_draft(context['draft'])

    render()
    return holder

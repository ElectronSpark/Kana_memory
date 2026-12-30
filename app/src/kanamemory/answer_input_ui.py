"""One answer composer for course, guides, tutoring and retention checks."""
from .answer_input import BASIC, VOICED, SMALL, SYMBOLS, EXTRA, JapaneseBlank, katakana, public_characters, japanese_text
from .answer_input import (TEXT_MODES, has_latin, invalid_romaji_submission, mixed_script_input, prepare_invalid_romaji_text,
                           reading_input_conversion, romaji_reading_input)
from .question_kinds.grammar_production import PARTIAL_CORRECTION_REFUSAL, correction_slot
from .question_support import learning_text_role
from .typography import configure_text_role
from .ui_components import (INCOMPLETE_IME, bind_enter_submit, bind_keyboard_companion, clear_native_editor_composition,
                            defer_composing_submission, dismiss_keyboard, keep_above_keyboard, mark_native_answer as mark)

INCOMPLETE_ROMAJI = "请补全罗马音，或切换假名按键修改。"
# Latin letters typed into a kana keypad field (via ABC) when the kind has no
# romaji composition: refused, never graded as a wrong kana answer.
KANA_ONLY = "请用假名作答（可切到罗马音输入）"
KANA_ONLY_PLAIN = "请用假名作答"
REFUSALS = frozenset({INCOMPLETE_ROMAJI, INCOMPLETE_IME, KANA_ONLY, KANA_ONLY_PLAIN, PARTIAL_CORRECTION_REFUSAL})
SYSTEM_KEYBOARD = "系统键盘 · 直接输入假名或汉字"


def kana_only_message(question):
    """Name the romaji switch only where that keypad button exists."""
    return KANA_ONLY if romaji_reading_input(question) else KANA_ONLY_PLAIN


def _describe_key(ui, button, description):
    """Keep symbol-only keys compact while naming their action for TalkBack."""
    if getattr(ui, "current_platform", None) == "android":
        from .native_answer_ui import DeferredButton
        if isinstance(button, DeferredButton):
            button.describe(description)
        else:
            button._impl.native.setContentDescription(description)


def _refuse(message, status, field, *, near_field=False):
    if status is not None:
        status.text = message
    if field is not None:
        field.refused_status = status
        note = getattr(field, "refusal_note", None)
        if near_field and note is not None:
            note(message)
        # The message sits below Submit: with the keyboard up it would be off screen.
        dismiss_keyboard(field)


def _check_partial_correction(question, prepared, status, field, *, revealed):
    if revealed or not isinstance(question, dict) or question.get("kind") != "targeted_correction":
        return True
    from .learning_questions import correction_partial_refusal
    refusal = correction_partial_refusal(question, prepared)
    if refusal:
        _refuse(refusal, status, field, near_field=True)
        return False
    return True


def _complete_kana(result):
    return bool(result and result["complete"] and 0 < len(result["text"]) <= 10000
                and not has_latin(result["text"]))


def prepare_submission(question, answer, status, *, revealed=False, field=None):
    """Resolve current UI input only; never reinterpret stored past answers.

    `field` is the answer_controls input, whose script choice matches its preview.
    A kana keypad field (`kana_only`) refuses Latin letters it cannot convert.
    """
    script = getattr(field, "kana_script", None) or "hiragana"
    result = None if revealed else reading_input_conversion(question, answer, script=script)
    # Some keyboards keep the entire Latin word composing even on Done.
    # Accept only this editor's latest complete reading, never an IME candidate.
    ready_preview = (getattr(field, "_composing_romaji", None) == answer
                     and getattr(field, "kana_question", None) is question
                     and _complete_kana(result) and field.value == answer)
    if not revealed and not ready_preview and defer_composing_submission(field, status):
        return False, answer
    composer = getattr(field, "inline_kana", None)
    if (not revealed and getattr(field, "kana_question", None) is question
            and composer is not None and answer == composer.text and next(composer.errors(), None)):
        # The in-field spelling warning is already visible. Keep the keyboard
        # up and do not count a malformed composition as a learning attempt.
        keep_above_keyboard(field)
        return False, answer
    if result is None:
        # Only this question's own kana keypad field (answer_controls) can
        # refuse: a pitch/choice question submits through other controls, and
        # a stale field of an earlier text question must not judge its answer.
        if (not revealed and getattr(field, "kana_only", False) and getattr(field, "kana_question", None) is question
                and question.get("input_mode", question.get("response", "choice")) in TEXT_MODES and has_latin(answer)):
            _refuse(kana_only_message(question), status, field, near_field=True)
            return False, answer
        if not _check_partial_correction(question, answer, status, field, revealed=revealed):
            return False, answer
        return True, answer
    if not result["complete"]:
        if invalid_romaji_submission(question, answer) is not None:
            return True, prepare_invalid_romaji_text(question, answer, script=script)
        _refuse(INCOMPLETE_ROMAJI, status, field, near_field=True)
        return False, answer
    prepared = result["text"]
    if not _check_partial_correction(question, prepared, status, field, revealed=revealed):
        return False, answer
    return True, prepared


def _input_placeholder(question, *, native: bool, romaji: bool = False, group: str | None = None,
                       scope: str | None = None) -> str:
    """Name what to enter and, when needed, the current keyboard."""
    if isinstance(question, dict) and question.get("kind") == "targeted_correction":
        local_ok = correction_slot(question) is not None
        if local_ok:
            if group == "罗马音":
                return "输入修正后的高亮部分或完整句子（罗马音）"
            if group == "ABC":
                return "用系统键盘输入修正后的高亮部分或完整句子"
            if native:
                return "用下方按键输入修正后的高亮部分或完整句子"
            return "输入修正后的高亮部分或完整句子（罗马音或假名）" if romaji else "输入修正后的高亮部分或完整句子"
        if group == "罗马音":
            return "输入修改后的完整句子（罗马音）"
        if group == "ABC":
            return "用系统键盘输入修改后的完整句子"
        if native:
            return "用下方按键输入修改后的完整句子"
        return "输入修改后的完整句子（罗马音或假名）" if romaji else "输入修改后的完整句子"
    if scope:
        if group == "罗马音":
            return f"{scope}（罗马音）"
        if romaji and not native:
            return f"{scope}（可用罗马音）"
        return scope
    if group == "罗马音":
        return "输入罗马音，例如 a・ka・sa"
    if group == "ABC":
        return "用系统键盘输入假名或汉字"
    if native:
        return "用下方按键作答"
    return "输入罗马音或假名，例如 a・ka・sa" if romaji else "输入答案"


def _field_scope(question):
    from .question_presentation import (local_transform_cue, marked_rewrite_scope, question_presentation, recall_input_cue,
                                        response_instruction, response_operation, sentence_addressee)

    presentation = question_presentation(question)
    operation = response_operation(question, presentation)
    if operation == "word_reading":
        cue = response_instruction(question, presentation)[0]
        if cue.startswith("读音 · 整词假名"):
            return "输入整词的假名"
        if cue == "写标记处的假名 · 保留句中词尾":
            return "输入标记处的假名，含词尾"
        if cue.startswith("读音 · 标记处假名"):
            return "只输入标记处的假名"
        return "输入假名读音"
    if operation == "fill_gap":
        return "只填括号中的空缺"
    if operation == "write_sentence":
        if sentence_addressee(question):
            return "写出改后的整句，不含开头括号"
        return "输入修改后的整句" if question.get("kind") == "grammar_transform" else "输入整句"
    local = local_transform_cue(question)
    if local:
        return local[1]
    if marked := marked_rewrite_scope(question):
        return marked[0]
    if question.get("kind") == "vocab_recall":
        recall = recall_input_cue(question)
        if recall:
            return recall[1]
        cue = presentation["instruction"]
        if cue == "単語":
            return "输入整个词"
        if cue == "単語 · かな":
            return "输入整个词的假名"
        if cue == "基本形" or cue.startswith(("基本形（", "基本形 · ")):
            return "输入单词原形"
    return None


def _gap_scope(parts):
    """Point to the visible speaker, including a missing first turn or a return to A."""
    before, _, after = parts
    if "\n" in before or "\n" in after:
        line = before.rsplit("\n", 1)[-1].lstrip()
        if line.startswith(("A：", "B：")):
            return f"只填 {line[0]} 的空缺"
    return "空缺"


def _short_gap(gap):
    if gap is None:
        return False
    parts, prompt = gap
    before, _, after = parts
    fixed = before + after
    # Use the existing rendered block for wrapped, annotated or mixed prompts.
    if len(fixed) > 6 or "\n" in fixed or "\r" in fixed or "\t" in fixed:
        return False
    if getattr(prompt, "text", None) != "".join(parts):
        return False
    from .text_layout import font_scale, narrow_controls
    return font_scale() <= 1.3 and not narrow_controls()


def answer_controls(u, question, value, changed, active, *, system_japanese=False, on_submit=None, gap=None,
                    saved_script=None, on_script_change=None, submit_control=None, spelling=None,
                    native_rows=False):
    """Return a normal value-bearing field and its small native control tree.

    Programmatic edits use the same draft callback as ordinary keyboard edits.
    The fixed alphabet is never filtered to letters in a correct answer. The
    separate public-character drawer can only repeat characters already shown.
    """
    native = japanese_text(question) and not system_japanese
    romaji = romaji_reading_input(question)
    scope = _gap_scope(gap[0]) if gap is not None else _field_scope(question)
    inline = (gap is not None and getattr(u, "current_platform", None) == "android"
              and gap[1]._feedback_fragment.get("plan", {}).get("prompt") == "".join(gap[0]))
    live = inline and mixed_script_input(question)
    spec = None
    if spelling is not None and (gap is None or live) and u.current_platform == "android":
        from .spelling_input import course_readings
        paths = (question.kana_choices if isinstance(question, JapaneseBlank)
                 else course_readings(question, inline=live))
        if paths:
            spec = (*spelling, paths, question.get("id") or id(question))
    standalone = isinstance(question, JapaneseBlank)
    prompt_role = ("study" if standalone else learning_text_role(question, "prompt")) if gap else None
    compact_gap = not inline and gap is not None and prompt_role == "study" and _short_gap(gap)
    field_layout = {"flex": 1} if compact_gap else {}
    script_saved = saved_script in ("hiragana", "katakana")
    state = {"script": saved_script if script_saved and (native or romaji) else "hiragana",
             "group": "清音", "editing": False}
    # Empty unrestricted reading/grammar answers open Latin input directly.
    # Inline gaps can continue a committed kana draft directly in the same editor.
    if live or (romaji and (not (value or "").strip() or reading_input_conversion(question, value) is not None)):
        state["group"] = "罗马音"
    group = state["group"] if native else None
    if live:
        from . import inline_gap_ui as gap_ui
        from .romaji_input import InlineKana
        composer = InlineKana(value or "", state["script"])
        value = composer.text

    def placeholder(group):
        if inline:
            if group == "罗马音" or (not native and romaji):
                return "罗马音"
            return "かな" if native and group != "ABC" else "填空"
        return _input_placeholder(question, native=native, group=group, scope=scope, romaji=romaji and not native)

    field = configure_text_role(u.toga.TextInput(value=value, readonly=native and group != "罗马音",
        placeholder=placeholder(group),
        style=u.text_style(font_size=18, margin_bottom=0 if inline else 4, **field_layout)),
        "study" if standalone else learning_text_role(question, "input"))
    field.kana_script = state["script"]
    field.kana_only = native
    field.kana_question = question  # prepare_submission refuses only for this question
    if u.current_platform == "android":
        mark(field, key="draft", inline=inline, latin=live and native)
    if live:
        field.inline_kana = composer
        if native:
            gap_ui.use_latin_keyboard(field)
    original_change = changed
    can_fix = not live and getattr(u, "current_platform", None) == "android" and mixed_script_input(question)
    preview = u.label("", size=22, text_role="study", margin_bottom=4, **({"flex": 1} if can_fix else {}))
    pending = u.label("", size=12, color="#A62A37" if live else u.MUTED, margin_bottom=4)
    typed = u.col()
    answer_widgets = [field]
    resize_gap = None
    if inline:
        from .inline_gap_ui import inline_gap
        from .text_layout import configure_text
        configure_text(field, minimum_height=48, editor=True)
        sentence, resize_gap = inline_gap(u, field, gap, prompt_role)
        answer_widgets = [sentence]
    elif gap is not None:
        (before, _, after), prompt = gap
        if compact_gap:
            left = [u.label(before, size=20, text_role="study", wrap=False, margin_bottom=4)] if before else []
            right = [u.label(after, size=20, text_role="study", wrap=False, margin_bottom=4)] if after else []
            row = u.row(*left, field, *right)
            row._feedback_fragment = prompt._feedback_fragment
            answer_widgets = [row]
        else:
            answer_widgets.append(prompt)
            # The Android keyboard bridge keeps companions below its focused field visible.
            bind_keyboard_companion(field, prompt)
    if live:
        bind_keyboard_companion(field, typed)
    elif romaji:
        bind_keyboard_companion(field, typed, preview, pending)
    if submit_control is not None:
        bind_keyboard_companion(field, submit_control)

    # The projected Android field and the compatibility editor own separate
    # selections. Keep the former in Python character offsets for edit actions.
    native_selection = None

    def edit(value, caret=None):
        nonlocal native_selection
        if not active() or not field.enabled:
            return
        state["editing"] = True
        try:
            value = value[:10000]
            if live:
                composer.accept(value, len(value) if caret is None else min(len(value), caret))
                if native_selection is None and not field.readonly:
                    gap_ui.replace_edit(field, field.value or "", value, composer.caret)
                else:
                    clear_native_editor_composition(field)
                    field.value = value
                    native_selection = (composer.caret, composer.caret)
                    offset = gap_ui._units(value[:composer.caret])
                    field._native_answer_selection = (offset, offset)
            else:
                # Explicit keypad edits (including 固定假名) replace the IME buffer too.
                clear_native_editor_composition(field)
                field.value = value
        finally:
            state["editing"] = False
        original_change(field)
        clear_refusal()
        refresh_preview(reveal=True)

    def fix_kana(widget):
        # Freeze only the complete conversion currently on screen. No inference
        # from the answer, no change to old drafts, no submission.
        if not active() or not field.enabled or not widget.enabled or preview_row not in typed.children:
            return
        current = reading_input_conversion(question, field.value, script=state["script"])
        if not _complete_kana(current) or current["text"] != preview.text:
            return
        edit(current["text"])
        if active() and (not native or not field.readonly):
            control = field._impl.native
            control.setSelection(control.length())

    if can_fix:
        fix_style = (dict(width=88, height=48, multiline=True)
                     if getattr(u, "current_platform", None) == "android" else {})
        fix = u.button("固定假名", fix_kana, compact=True, font_size=12, **fix_style)
        _describe_key(u, fix, "把罗马音换成预览的假名，继续输入时保留这些字")
        preview_row = u.row(preview, fix)
    else:
        preview_row = preview

    def refresh_preview(*, reveal=False):
        raw = field.value or ""
        if spec and hasattr(field, "spelling_refresh"):
            field.spelling_refresh()
        if resize_gap:
            resize_gap(raw)
        if live:
            bad = next(composer.errors(), None)
            pending.text = f"「{bad[0][:24]}」拼写有误，移到它后面按一次退格即可删除。" if bad else ""
            u.sync_children(typed, [pending] if bad else [])
            if reveal and not field.readonly:
                keep_above_keyboard(field)
            return
        result = reading_input_conversion(question, raw, script=state["script"])
        preview.text = result["text"] if result else ""
        if result and not result["complete"]:
            label_prefix = "无效罗马音：" if invalid_romaji_submission(question, raw) is not None else "未完成："
            pending.text = label_prefix + result["pending"][:40]
        else:
            pending.text = ""
        if native or romaji:
            # An empty label still takes a line; keep Submit close to the keyboard.
            show_preview = (state["group"] == "罗马音" or can_fix) if native else romaji
            if can_fix:
                fix.enabled = _complete_kana(result)
            wanted = []
            if show_preview and preview.text:
                wanted.append(preview_row)
            if show_preview and pending.text:
                wanted.append(pending)
            # A system keyboard can start a Latin draft too. Keep its switch
            # inside the preview so Android scrolls it above the IME.
            if not native and result is not None and not spec:
                wanted.append(script_row)
            u.sync_children(typed, wanted)
        if reveal and (romaji or gap is not None) and (not native or state["group"] in {"ABC", "罗马音"}):
            keep_above_keyboard(field)

    # Beside the field: shown only for a refusal (an empty label still takes a line).
    note = u.label("", size=12, color=u.MUTED)
    note_slot = u.col()

    def show_note(text):
        note.text = text
        if list(note_slot.children) != ([note] if text else []):
            note_slot.clear()
            if text:
                note_slot.add(note)
    field.refusal_note = show_note

    def clear_refusal():
        # The answer changed, so the refusal no longer describes it. The pending
        # hint still names what is missing; any other status text is left alone.
        status = getattr(field, "refused_status", None)
        if status is not None and status.text in REFUSALS:
            status.text = ""
        if note.text:
            show_note("")

    def on_change(widget=None, **kwargs):
        nonlocal native_selection
        if active() and field.enabled and not state["editing"]:
            if live:
                native_selection = None
                field._native_answer_selection = None
                edited = field.value or ""
                _, caret = gap_ui.selection(field, edited)
                composer.update(edited, caret, state["script"])
                state["editing"] = True
                try:
                    gap_ui.replace_edit(field, edited, composer.text, composer.caret)
                finally:
                    state["editing"] = False
            original_change(field)
            clear_refusal()
            refresh_preview(reveal=True)
    field.on_change = on_change
    if live:
        def native_edit(event):
            nonlocal native_selection
            if not active() or not field.enabled or field.readonly:
                return
            raw = event["text"][:10000]
            composing = event.get("composing_start", -1) >= 0
            start, end = gap_ui.native_selection(raw, event)
            # Keep the IME's own spelling intact while showing and saving the
            # converted kana. Leave Japanese and other candidate lists alone.
            previous = getattr(field, "_native_answer_preview", None)
            previewing = composing and state["group"] == "罗马音" and gap_ui.composing_romaji(raw, event)
            field._native_answer_preview = raw if previewing else None
            if not composing or previewing:
                if composer.ime_edit(raw, end, state["script"], previous):
                    clear_native_editor_composition(field)
                value = composer.text
            else:
                value = raw
            if value != raw:
                mapped_end = composer.caret
                # The suffix after end is retained by the composer. A
                # selection crossing changed spelling includes its replacement.
                if start == end:
                    start = mapped_end
                else:
                    same_prefix = 0
                    for before, after in zip(raw[:start], value[:mapped_end]):
                        if before != after:
                            break
                        same_prefix += 1
                    start = same_prefix
                end = mapped_end
                field._native_answer_selection = tuple(gap_ui._units(value[:point]) for point in (start, end))
            else:
                field._native_answer_selection = None
            native_selection = (start, end)
            state["editing"] = True
            try:
                if field.value != value:
                    field.value = value
            finally:
                state["editing"] = False
            original_change(field)
            clear_refusal()
            if not composing or previewing:
                refresh_preview()
            elif spec:
                # Native Japanese composition owns the text until commit, but
                # Clear and the mode lock must already reflect the draft.
                field.spelling_refresh()

        field._native_answer_edit = native_edit
    elif romaji and u.current_platform == "android":
        from .inline_gap_ui import composing_romaji

        def plain_edit(event):
            if not active() or not field.enabled or field.readonly:
                return
            raw = event["text"]
            # Recheck on selection-only events too. The field keeps the raw draft
            # for editing and undo, while the separate preview shows the kana.
            field._composing_romaji = (raw if state["group"] == "罗马音" and len(raw) <= 10000
                                       and composing_romaji(raw, event) else None)
            if field.value != raw:
                field.value = raw[:10000]

        field._native_answer_edit = plain_edit
    if on_submit is not None:
        bind_enter_submit(field, on_submit, active=active)

    def describe_script():
        current, other = ("片假名", "平假名") if state["script"] == "katakana" else ("平假名", "片假名")
        _describe_key(u, script, f"当前是{current}，切换到{other}")

    def switch_script(widget=None):
        if spec and getattr(field, "spelling_mode", None) == "tap":
            return
        if active() and field.enabled and (live or native or spec or has_latin(field.value)):
            if live:
                # Existing kana are fixed. A partially entered syllable uses the new script.
                if getattr(field, "_native_answer_preview", None) is not None:
                    clear_native_editor_composition(field)
                composer.accept(field.value or "", composer.caret)
            state["script"] = "katakana" if state["script"] == "hiragana" else "hiragana"
            field.kana_script = state["script"]
            script.text = "アイウ" if state["script"] == "katakana" else "あいう"
            describe_script()
            if spec:
                field.spelling_render()
            elif native:
                render()
            else:
                refresh_preview(reveal=True)
            if on_script_change is not None:
                on_script_change(field)

    key_button, toolbar = u.button, u.row
    if native_rows and native and not spec:
        from .native_answer_ui import DeferredButton, button_row
        from functools import partial
        key_button, toolbar = DeferredButton, partial(button_row, u)
    if native or romaji:
        script = key_button("アイウ" if state["script"] == "katakana" else "あいう", switch_script,
                          compact=True, flex=1, text_role="study")
        describe_script()
    # Keep the course action next to the draft. Switching from Latin input to
    # the full kana table must not push it down by the height of the keypad.
    actions = [submit_control] if submit_control is not None else []

    def insert_key(char):
        raw = field.value or ""
        if not live:
            return edit(raw + char)
        start, end = native_selection if native_selection is not None else gap_ui.selection(field, raw)
        if len(raw) - (end - start) + len(char) <= 10000:
            edit(raw[:start] + char + raw[end:], start + len(char))

    def erase(widget):
        raw = field.value or ""
        if not live:
            return edit(raw[:-1])
        start, end = native_selection if native_selection is not None else gap_ui.selection(field, raw)
        if start == end:
            if not start:
                return
            start = composer.erase_start(start)
        edit(raw[:start] + raw[end:], start)

    if spec:
        from .spelling_input_ui import course_pad
        bar, menu, pad = course_pad(u, field, state, spec, edit=edit, active=active,
                                    changed=original_change, script=script, refresh_preview=refresh_preview,
                                    scope=scope, public="".join(public_characters(question)),
                                    actions=[] if inline else actions, inline_erase=erase if inline else None)
        # Deferred inline controls must remain top-level for compatibility mounting.
        return field, [*answer_widgets, note_slot, typed, bar, menu, *(actions if inline else []), pad]
    if not native:
        if romaji:
            script_row = u.row(script)
            refresh_preview()
            answer_widgets.append(typed)
            if live:
                answer_widgets.append(script_row)
        return field, [*answer_widgets, *actions]
    keyboard = keys = None
    key_slot = u.col()
    system_note = None
    visible_keys = "".join(public_characters(question))

    def render():
        nonlocal keyboard, keys, system_note, native_selection
        if keyboard is not None:
            keyboard.clear()
        group = state["group"]
        readonly = group not in {"ABC", "罗马音"}
        if field.readonly != readonly:
            # The compatibility editor stops reporting its range when read-only.
            if live and readonly and native_selection is None:
                native_selection = gap_ui.selection(field, field.value or "")
            field.readonly = readonly
            if inline:
                from .text_layout import wrap_editor
                wrap_editor(field)
            if live and not readonly:
                gap_ui.use_latin_keyboard(field)
        hint = placeholder(group)
        if field.placeholder != hint:
            field.placeholder = hint
        refresh_preview()
        # Typing modes have no keys: a reserved key area would only push Submit
        # further from the system keyboard. Pack display="none" keeps the space.
        # ABC is the system keyboard; one line says so instead of an empty area.
        if group in {"ABC", "罗马音"}:
            key_slot.clear()
            if group == "ABC":
                if system_note is None:
                    system_note = u.label("系统键盘" if scope else SYSTEM_KEYBOARD, size=12, color=u.MUTED)
                key_slot.add(system_note)
            return
        if keys is None:
            # A romaji-only session never needs a second, scrollable IME.
            keyboard = u.col()
            keys = u.toga.ScrollContainer(content=keyboard, horizontal=True, vertical=False,
                                          style=u.Pack(margin_bottom=6))
        if list(key_slot.children) != [keys]:
            key_slot.clear()
            key_slot.add(keys)
        letters = {"清音": BASIC, "浊音": VOICED, "小字": SMALL,
                   "符号": SYMBOLS + EXTRA, "题干用字": visible_keys}[group]
        if state["script"] == "katakana" and group in {"清音", "浊音", "小字"}:
            letters = katakana(letters)
        from .kana_keyboard_ui import key_table
        from .text_layout import font_scale
        table, height, _ = key_table(u, list(letters), insert_key, scale=font_scale())
        # The whole group is visible at its own height; the page scrolls vertically.
        keys.style.height = height
        keyboard.add(table)

    compact_tools = None

    def select(group):
        if active() and field.enabled:
            changed_group = state["group"] != group
            state["group"] = group
            if changed_group:
                if getattr(field, "_native_answer_preview", None) is not None:
                    clear_native_editor_composition(field)
                render()
                if compact_tools and not field.readonly:
                    compact_tools()
            if field.readonly:
                dismiss_keyboard(field)  # It would cover the keys just opened.
            else:
                u.focus_answer(field, lambda: active() and state["group"] == group, user_initiated=True)

    from .text_layout import narrow_controls
    tabs = [script, *[key_button(group, lambda w, g=group: select(g), compact=True, flex=1)
                      for group in ("清音", "浊音", "小字")]]
    extra = [key_button("符号", lambda w: select("符号"), compact=True, flex=1),
             key_button("罗马音" if romaji else "ABC", lambda w: select("罗马音" if romaji else "ABC"), compact=True, flex=1)]
    if visible_keys:
        extra.append(key_button("题干用字", lambda w: select("题干用字"), compact=True, flex=1))
    backspace = key_button("⌫", erase, compact=True, flex=1)
    if u.current_platform == "android":
        mark(backspace, repeatable=True)
    _describe_key(u, backspace, "删除选中内容或光标前一个字符" if live else "删除最后一个字符")
    def erase_all(widget):
        if active():
            clear_native_editor_composition(field)
            edit("")

    clear = key_button("清空", erase_all, compact=True, flex=1)
    _describe_key(u, clear, "清空本题输入")
    _describe_key(u, extra[1], "切换到系统键盘输入罗马音" if romaji else "切换到系统键盘直接输入")
    extra.extend([clear, backspace])
    if narrow_controls():
        # Keep each control in a single row of at most two buttons. A long
        # prompt-character caption gets its own row ahead of the edit keys.
        toolbars = [toolbar(*tabs[:2]), toolbar(*tabs[2:]), toolbar(*extra[:2])]
        if visible_keys:
            toolbars.append(toolbar(extra[2]))
        toolbars.append(toolbar(clear, backspace))
    else:
        toolbars = [toolbar(*tabs), toolbar(*extra)]
    if inline and native_rows and not spec:
        # Keep a single full row above the system IME. The kana palette
        # remains available, including the explicit return to Latin input.
        palette = u.col()
        full = toolbars

        def tools(widget=None):
            if not active():
                return
            palette.clear()
            for row in full:
                palette.add(row)
            select("清音")

        def compact_tools():
            palette.clear()
            palette.add(toolbar(script, key_button("假名键", tools, compact=True, flex=1),
                                clear, backspace))

        if state["group"] in {"ABC", "罗马音"}:
            compact_tools()
        else:
            for row in full:
                palette.add(row)
        toolbars = [palette]
    if u.current_platform == "android":
        mark(typed, key="conversion-preview")
        mark(key_slot, key="kana-keys")
    render()
    # Keep the live kana preview directly under the input field (above the keypad
    # tab rows) so typing with the Android soft keyboard never hides the preview.
    return field, [*answer_widgets, note_slot, typed, *actions, *toolbars, key_slot]

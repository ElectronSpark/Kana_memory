"""Accessible native diagrams for introductions, details and explicit hints."""
import re
import unicodedata
from copy import deepcopy

from .card_quote_readings import CardReadings, drop_kana_echo
from .lesson_notes import corrected_sections
from .structured_lessons import grammar_intro_details, grammar_intro_selection, lesson_view, original_sections
from .typography import configure_study_ranges


def lesson_label(u, text, **style):
    # Quotes are an explicit content annotation, not a guess based on shared
    # Han characters. No artificial newlines: Android wraps at the actual size.
    widget = u.label(text, wrap=False, **style)
    # The same page can also contain a live question. Only this label has
    # already passed the teaching card's reading/visibility rules.
    widget._lesson_prose = True
    spans = [(match.start(1), match.end(1)) for match in re.finditer(r"「([^「」]+)」", text)]
    if spans:
        configure_study_ranges(widget, spans)
    return widget


def unbroken_groups(text):
    """Let a pattern wrap only at its ideographic-space group separators.

    Display only: a word joiner never splits a base character from its combining
    mark, and an over-wide group still wraps where Android has to. The stored
    block text and its feedback fragment stay exact.
    """
    if "　" not in text:
        return text
    groups = []
    for group in text.split("　"):
        # A joiner inside a base or reading breaks Android's ruby span.
        # The span already wraps as one unit, even at large font scales.
        if "（" in group or "(" in group:
            groups.append(group)
            continue
        joined = ""
        for char in group.replace(" ", " "):
            joined += char if not joined or unicodedata.combining(char) else "⁠" + char
        groups.append(joined)
    # Break long patterns between examples, never inside a resolved ruby.
    # Keep separators with the next example, even if the previous line is full.
    if text.count("「") < 3 or len(re.sub(r"（[ぁ-ゖー]+）", "", text)) <= 17:
        return "　".join(groups)
    lines = []
    pending = ""
    for group in groups:
        if group in {"／", "→", "・", "＋"}:
            pending += group + "　"
            continue
        part = pending + group
        pending = ""
        if lines and len(re.sub(r"（[ぁ-ゖー]+）|⁠", "", lines[-1] + "　" + part)) <= 17:
            lines[-1] += "　" + part
        else:
            lines.append(part)
    if pending:
        lines.append(pending.rstrip("　"))
    return "\n".join(lines)


def block_widget(u, block, index=0, readings=None):
    """One teaching block; readings (card_quote_readings.CardReadings of its card) adds the readings of the
    Japanese inside its 「」 (field blocks.<index>...); without it the texts are shown as they are, but for a
    bracket that only repeats the kana before it (card_quote_readings.drop_kana_echo, display only)."""
    def shown(field, text):
        return readings.text(f"blocks.{index}.{field}", text) if readings is not None else drop_kana_echo(text)
    if block['kind'] == 'prosody':
        from .prosody_cue_ui import cue_widget
        result = cue_widget({'prompt': block['text'], 'prosody_cue': block['prosody_cue']})
        if block.get('caption'):
            result.add(lesson_label(u, shown('caption', block['caption']), size=14, color=u.MUTED))
        result._lesson_block_kind = 'prosody'
        result._feedback_fragment = {'kind': 'teaching_block', 'index': index, 'block': deepcopy(block)}
        return result
    if block['kind'] == 'pitch_sequence':
        from .pitch_practice import fixed_view
        from .pitch_practice_ui import fixed_pitch_diagram
        data = fixed_view({'input_mode': 'pitch_fill', 'pitch_practice': block['pitch_practice']}, reveal=True)
        data['label'] = block['label']
        result = fixed_pitch_diagram(u, **data, show_counts=False)
        if block.get('caption'):
            result.add(lesson_label(u, shown('caption', block['caption']), size=14, color=u.MUTED))
        result._lesson_block_kind = 'pitch_sequence'
        result._feedback_fragment = {'kind': 'teaching_block', 'index': index, 'block': deepcopy(block)}
        return result
    if block['kind'] == 'pitch':
        from .pitch_practice_ui import pitch_diagram
        data = {key: block[key] for key in ('morae', 'levels', 'word_mora_count', 'label', 'number') if key in block}
        result = pitch_diagram(u, **data, show_counts=True)
        if block.get('caption'):
            result.add(lesson_label(u, shown('caption', block['caption']), size=14, color=u.MUTED))
        result._lesson_block_kind = 'pitch'
        result._feedback_fragment = {'kind':'teaching_block', 'index':index, 'block':deepcopy(block)}
        return result
    children = [u.label(block["label"], size=12, bold=True, color=u.MUTED, margin_bottom=5)]
    kind = block["kind"]
    if kind == "pattern":
        children.append(lesson_label(u, unbroken_groups(shown("text", block["text"])), size=19, bold=True,
                                     color=u.GREEN))
    elif kind == "flow":
        # A vertical path keeps every node readable at large accessibility
        # font sizes; it never squeezes several sentences into narrow columns.
        for n, node in enumerate(block["nodes"]):
            if n:
                children.append(u.label("↓", size=16, color=u.MUTED, margin_bottom=3))
            children.append(lesson_label(u, shown(f"nodes.{n}", node), size=17, bold=True, margin_bottom=3))
    elif kind == "compare":
        for n, (title, text) in enumerate(block["rows"]):
            children.append(u.col(lesson_label(u, shown(f"rows.{n}.0", title), size=16, bold=True, color=u.GREEN,
                                              margin_bottom=3),
                                  lesson_label(u, shown(f"rows.{n}.1", text), size=16, margin_bottom=2),
                                  margin_top=5 if n else 0, margin_left=8))
    elif kind == "beats":
        # Keep a beat in its own tile. A joined text line may wrap a separator
        # onto the next line and make a small-kana combination look ambiguous.
        cells = [shown(f"cells.{i}", text) for i, text in enumerate(block["cells"])]
        large = u.font_scale() > 1.3
        columns = 2 if large else 3
        if max(map(len, cells)) > 9:
            columns = 1 if large else 2
        for start in range(0, len(cells), columns):
            tiles = []
            for offset, cell in enumerate(cells[start:start + columns]):
                tiles.append(u.col(u.label(str(start + offset + 1), size=11, color=u.MUTED, margin_bottom=2),
                    lesson_label(u, cell, size=19, bold=True, color=u.GREEN, margin_bottom=0),
                    flex=1, margin=5, background_color=u.WHITE))
            tiles.extend(u.col(flex=1, margin_right=4) for _ in range(columns - len(tiles)))
            children.append(u.row(*tiles, margin_bottom=5))
    else:
        for j, value in enumerate(block["items"]):
            children.append(lesson_label(u, "• " + shown(f"items.{j}", value), size=16, margin_bottom=5))
    if block.get("caption"):
        children.append(lesson_label(u, shown("caption", block["caption"]), size=14, color=u.MUTED, margin_top=5))
    result = u.col(*children, margin=12,
                   background_color=u.ENTRY_BACKGROUNDS[index % len(u.ENTRY_BACKGROUNDS)])
    result._lesson_block_kind = kind
    result._feedback_fragment = {"kind": "teaching_block", "index": index, "block": deepcopy(block)}
    return result


def teaching_block(u, item, *, compact=False, speak=None, question=None, furigana=True, known_ids=None):
    """The teaching card of ``item``. question: the question shown on the same page; the readings of the
    Japanese inside the card's 「」 leave out what that question hides (card_quote_readings). furigana,
    known_ids: a course page before or without an answer (card_reading_options.course_page); a learned word
    then keeps its reading only while the switch is on. Without known_ids every reading is drawn."""
    view = lesson_view(item)
    readings = CardReadings(item.get("id"), question, furigana=furigana, known_ids=known_ids)
    blocks = deepcopy(view["blocks"][:1] if compact else view["blocks"])
    from .lesson_diagram_ui import diagram_widget
    diagram = view.get('diagram')
    duplicate_pitch = False
    if diagram and diagram['kind'] == 'pitch':
        from .pitch_practice_ui import diagram_data, validate_pitch_data
        try:
            data = diagram_data(diagram)
            validate_pitch_data(data['morae'], data['levels'], data['word_mora_count'], data.get('number'))
        except ValueError:
            data = None
        if data:
            for block in blocks:
                if block['kind'] != 'pitch' or any(block.get(k) != data.get(k)
                        for k in ('morae', 'levels', 'word_mora_count', 'number')):
                    continue
                # Keep any distinct authored wording; only the identical
                # diagram is suppressed. The persisted teaching plan is intact.
                for key in ('label', 'caption'):
                    extra = diagram.get(key)
                    if extra and extra not in (block.get(key) or ''):
                        block[key] = ' · '.join(x for x in (block.get(key), extra) if x)
                duplicate_pitch = True
                break
    diagrams = ([diagram_widget(u, diagram, speak=speak)]
                if diagram and not compact and not duplicate_pitch else [])
    extras = []
    if not compact and question is None and view.get("authored") and item.get("family") == "word":
        from .lesson_diagrams_words_sounds import WEEKDAY_STORY
        panel = _weekday_panel(u, item, WEEKDAY_STORY)
        if panel is not None:
            extras.append(panel)
    result = u.col(lesson_label(u, readings.text("focus", view["focus"]), size=18, margin_bottom=12),
                   *diagrams,
                   *[block_widget(u, block, index, readings) for index, block in enumerate(blocks)], *extras)
    result._lesson_view = view
    result._feedback_fragment = {"kind": "teaching_plan", "target_id": item.get("id"),
        "content_revision": item.get("revision"), "item_snapshot": deepcopy(item),
        "plan": deepcopy(view), "compact": compact, "visible_block_count": len(blocks)}
    return result


def _weekday_panel(u, item, story):
    """Optional shared cultural note. Keep canvases out of the initial layout and answer hints."""
    from .lesson_diagram_ui import diagram_widget
    from .lesson_art_weekdays import story_for

    sections = story_for(story, item)
    if not sections:
        return None
    title, diagrams = sections
    body = u.col()

    def toggle(button):
        if body.children:
            body.clear()
            button.text = title
        else:
            for diagram in diagrams:
                # Use normal, reflowable text for the longer historical notes.
                figure = {k: v for k, v in diagram.items() if k != "caption"}
                body.add(diagram_widget(u, figure))
                body.add(u.label(diagram["caption"], size=16, margin_bottom=14))
            button.text = "收起七曜图解"

    return u.col(u.button(title, toggle, compact=True, multiline=True, height=48), body)


def original_notes(u, item, *, furigana=True, known_ids=None):
    """Secondary, local expansion; never changes navigation or study progress. furigana, known_ids: as
    teaching_block's."""
    sections = corrected_sections(item, original_sections(item))
    readings = CardReadings(item.get("id"), furigana=furigana, known_ids=known_ids)
    body = u.col()
    opened = [False]

    def toggle(widget=None, **kwargs):
        opened[0] = not opened[0]
        result._feedback_fragment["expanded"] = opened[0]
        body.clear()
        if opened[0]:
            body.add(*[u.col(u.label(label, size=12, color=u.MUTED, bold=True),
                             *[lesson_label(u, readings.text(f"notes.{i}.{j}", text), size=14)
                               for j, text in enumerate(values)])
                       for i, (label, values) in enumerate(sections)])
        trigger.text = "收起补充说明" if opened[0] else "补充说明"

    trigger = u.button("补充说明", toggle, compact=True, font_size=12)
    result = u.col(trigger, body) if sections else body
    result._feedback_fragment = {"kind": "original_notes", "target_id": item.get("id"),
        "expanded": False, "sections": deepcopy(sections)}
    return result


def word_intro_recall(u, item, children, *, speak, active, on_cover):
    """Hide the entire introduction, including inline readings, while recalling a just-taught word."""
    from .pitch_accent import morae

    if (item.get("family") != "word" or item.get("personal_reading", {}).get("pending")
            or item.get("read_only") or item.get("ai_generated")):
        return children
    reading = item.get("reading")
    parts = morae(reading)
    if not parts or len(parts) > 24 or "".join(parts) != reading:
        return children
    title, meaning = item.get("title"), item.get("meaning")
    if not isinstance(title, str) or not title.strip():
        return children
    # A written kana word can give away the whole answer. Use its short gloss instead.
    written = bool(re.search(r"[㐀-䶿一-鿿々]", title)) and reading not in title
    if not written and (not isinstance(meaning, str) or not meaning.strip() or len(meaning) > 120
                        or re.search(r"[ぁ-ヿ]", meaning)):
        return children
    panel = u.col()

    def show(widget=None, step=None):
        if widget is not None and (widget not in panel.children or not active()):
            return
        panel.clear()
        on_cover(step is not None)
        if step is None:
            panel.add(*children[:2], u.button("遮住读音试试", lambda w: show(w, 0), compact=True), *children[2:])
            return
        panel.add(u.label(("看词读一遍" if written else "看词义想读音") + " · 不计分", size=15, color=u.MUTED),
                  u.label(title if written else meaning, size=23, text_role="study" if written else "ui"))
        if step == len(parts):
            panel.add(u.label(reading, size=22, text_role="study"))
            if not written and title != reading:
                panel.add(u.label(title, size=18, text_role="study"))
            if len(parts) > 1:
                panel.add(u.label("・".join(parts), size=18, text_role="study"))
            if speak:
                panel.add(u.button("听完整读音", lambda w: speak(reading) if active() and w in panel.children
                                   else None, compact=True))
            panel.add(u.button("再遮一次", lambda w: show(w, 0), compact=True))
        else:
            if step:
                hint = parts[:step] + ("＿",) * (len(parts) - step)
                panel.add(u.label("・".join(hint), size=20, text_role="study"))
            panel.add(u.button("核对完整读音", lambda w: show(w, len(parts)), primary=True))
            if step + 1 < len(parts):
                panel.add(u.button("提示下一拍" if step else "提示第一拍", lambda w: show(w, step + 1), compact=True))
        panel.add(u.button("回到词卡", lambda w: show(w), compact=True))

    show()
    return [panel]


def _example_word_help(u, words, speak, active, *, parent=None, subject="例句"):
    body = u.col()

    def visible():
        return active() and (parent is None or panel in parent.children)

    def draw(mask=False):
        body.clear()
        can_cover = False
        rows = []
        for title, reading, meaning in words:
            can_cover |= title != reading
            label = title if mask or title == reading else f"{title}（{reading}）"

            def listen(button, value=reading, **_kwargs):
                if visible() and any(row in body.children and button in row.children for row in rows):
                    speak(value)

            controls = [u.speaker_button(listen, f"播放「{title}」的读音")] if speak and not mask else []
            row = u.row(u.label(label, size=17, text_role="study", flex=1), *controls)
            rows.append(row)
            body.add(row)
            if not mask and meaning not in (title, reading):
                body.add(u.row(u.label(meaning, size=14, flex=1)))
        if can_cover:
            def change(button, **_kwargs):
                if visible() and button in body.children:
                    draw(not mask)

            body.add(u.button("核对词义和读音" if mask else "只看词，试着读", change, compact=True))

    def toggle(widget, **_kwargs):
        if not visible():
            return
        if body.children:
            body.clear()
            widget.text = f"看{subject}词义和读音"
            return
        draw()
        widget.text = f"收起{subject}词义和读音"
    panel = u.col(u.button(f"看{subject}词义和读音", toggle, compact=True, multiline=True, height=48), body)
    return panel


def grammar_introduction(u, item, *, example_rows, speak=None, furigana=True, known_ids=None, active=lambda: True,
                         reference_targets=None, reviewed_identity=None, word_answers=None):
    """Native first-contact grammar. Opening details changes only this page's widgets."""
    view = lesson_view(item)
    readings = CardReadings(item.get("id"), None, furigana=furigana, known_ids=known_ids)
    instruction = item.get("instruction") or {}
    rule = instruction.get("rule")
    if not isinstance(rule, str):
        rule = ""
    core = [lesson_label(u, readings.text("focus", view["focus"]), size=18, margin_bottom=6)]
    # One read per word on this drawing, including absent evidence. A fresh
    # visit gets a fresh answer map. This never creates a review event.
    evidence = {}

    def answers(ids):
        missing = set(ids) - evidence.keys()
        if missing:
            found = word_answers(missing)
            evidence.update((cid, found.get(cid, ())) for cid in missing)
        return evidence

    reader = answers if callable(word_answers) else None
    fields = None

    def quote_help(rows, prefix, *, diagram=None, parent=None):
        nonlocal fields
        if not view.get("authored") or known_ids is None:
            return
        from .card_quote_readings import card_fields
        from .question_support import grammar_quote_words
        if fields is None:
            fields = card_fields(view, original_sections(item))
        visible = fields if diagram else [(k, t) for k, t in fields if k.startswith(prefix)
                                           and not (k.startswith("notes.") and t == rule)]
        words = grammar_quote_words(item, visible, known_ids, word_answers=reader, diagram=diagram)
        if words:
            rows.append(_example_word_help(u, words, speak, active, parent=parent,
                                           subject="图中" if diagram else "这段的"))

    quote_help(core, "focus")
    examples, extra_examples, support = grammar_intro_selection(
        item, authored=view.get("authored"), known_ids=known_ids, reference_targets=reference_targets,
        reviewed_identity=reviewed_identity, word_answers=reader)
    # A second long paragraph can push the first sentence off a phone.
    # Keep the author's focus intact and move the whole rule, never a clipped
    # fragment, to the first topic. Older cards keep their existing rule.
    separate_rule = bool(view.get("authored") and examples and view["focus"].strip()
                         and len(rule.strip()) > 80 and len(view["focus"]) < len(rule.strip()))
    if rule.strip() and rule != view["focus"] and not separate_rule:
        core.append(lesson_label(u, rule, size=16, margin_bottom=6))

    def help_for(example):
        from .question_support import grammar_example_words
        if (not view.get("authored") or item.get("personal_revision") or item.get("ai_generated")
                or example.get("example_text_role") != "study"):
            return ()
        return grammar_example_words(example["example"], known_ids, reviewed_identity=reviewed_identity,
                                     word_answers=reader)

    for index, example in enumerate(examples):
        if support and index == len(examples) - 1:
            core.append(u.label(support, size=13, color=u.MUTED))
        core.extend(example_rows(example))
        if words := help_for(example):
            core.append(_example_word_help(u, words, speak, active))
    blocks, prerequisites, notes = grammar_intro_details(item, view, rule)
    capture = {"kind": "teaching_plan", "target_id": item.get("id"), "content_revision": item.get("revision"),
               "item_snapshot": deepcopy(item), "plan": deepcopy(view), "compact": True, "visible_block_count": 0}
    if not (separate_rule or blocks or prerequisites or notes or view.get("diagram") or extra_examples):
        result = u.col(*core)
        result._feedback_fragment = capture
        return result

    details = u.col()
    topics = []
    if separate_rule:
        topics.append(("rule", "规则详解", rule))
    if view.get("diagram"):
        topics.append(("diagram", "图解", view["diagram"]))
    topics.extend(("block", block["label"], (index, block)) for index, block in blocks)
    if prerequisites:
        topics.append(("prerequisite", "先掌握", prerequisites))
    topics.extend(("notes", label, (index, values)) for label, index, values in notes)
    if extra_examples:
        topics.append(("examples", "更多例句", extra_examples))
    trial = [row for row in extra_examples if row.get("example_text_role") == "study"
             and isinstance(row.get("translation"), str) and row["translation"].strip()
             and row["translation"].strip() != row["example"].strip()] if view.get("authored") else []

    def render(topic):
        kind, label, data = topic
        helpers = []
        if kind == "rule":
            details.add(lesson_label(u, data, size=16, margin_bottom=6))
        elif kind == "diagram":
            from .lesson_diagram_ui import diagram_widget
            details.add(diagram_widget(u, data, speak=speak))
            quote_help(helpers, "", diagram=data, parent=details)
        elif kind == "block":
            index, block = data
            details.add(block_widget(u, block, index, readings))
            quote_help(helpers, f"blocks.{index}.", parent=details)
        elif kind == "examples":
            for example in data:
                details.add(*example_rows(example))
                if words := help_for(example):
                    details.add(_example_word_help(u, words, speak, active, parent=details))
        else:
            lines = data
            if kind == "notes":
                index, values = data
                lines = [readings.text(f"notes.{index}.{position}", text) for position, text in values]
                quote_help(helpers, f"notes.{index}.", parent=details)
            details.add(u.col(u.label(label, size=12, bold=True, color=u.MUTED),
                              *[lesson_label(u, text, size=15) for text in lines]))
        for helper in helpers:
            details.add(helper)

    mode = None

    def collapse():
        nonlocal mode
        mode = None
        details.clear()
        full.text = "完整讲解"
        if picker is not None:
            picker.text = "分项查看"
        capture.update(compact=True, visible_block_count=0)

    def select(widget, position):
        if not active() or widget not in details.children:
            return
        details.clear()
        topic = topics[position]
        render(topic)
        capture.update(compact=True, visible_block_count=int(topic[0] == "block"))
        if position + 1 < len(topics):
            details.add(u.button("下一项", lambda w: select(w, position + 1), compact=True))
        details.add(u.button("改看其他项", menu, compact=True))

    def try_read(widget, position=0, revealed=False):
        if not active() or widget not in details.children:
            return
        details.clear()
        example = trial[position]
        details.add(u.label(f"例句 {position + 1}/{len(trial)} · 先读日文，想想句意。不计分。", size=13, color=u.MUTED))
        details.add(*example_rows(example, show_translation=revealed))
        if words := help_for(example):
            details.add(_example_word_help(u, words, speak, active, parent=details))
        details.add(u.button("再读一次" if revealed else "核对句意",
                             lambda w: try_read(w, position, not revealed), compact=True))
        if position:
            details.add(u.button("上一句", lambda w: try_read(w, position - 1), compact=True))
        if position + 1 < len(trial):
            details.add(u.button("下一句", lambda w: try_read(w, position + 1), compact=True))
        details.add(u.button("改看其他项", menu, compact=True))

    def menu(widget, **_kwargs):
        nonlocal mode
        if not active() or (widget is not picker and widget not in details.children):
            return
        closing = widget is picker and mode == "topic"
        collapse()
        if closing:
            return
        mode = "topic"
        picker.text = "收起分项"
        if trial:
            details.add(u.button(f"逐句试读 · {len(trial)} 句", try_read, compact=True, height=48))
        for i, (_, label, _) in enumerate(topics):
            details.add(u.button(f"{i + 1} · {label}", lambda w, pos=i: select(w, pos),
                                 compact=True, multiline=True, height=48, start_aligned=True))

    def toggle(widget, **_kwargs):
        nonlocal mode
        if not active():
            return
        closing = mode == "full"
        collapse()
        if closing:
            return
        mode = "full"
        for topic in topics:
            render(topic)
        widget.text = "收起讲解"
        capture.update(compact=False, visible_block_count=len(blocks))

    picker = None
    split = view.get("authored") and (len(topics) > 1 or bool(trial))
    full = u.button("完整讲解", toggle, compact=True, multiline=True, height=48, **({"flex": 1} if split else {}))
    if split:
        picker = u.button("分项查看", menu, compact=True, multiline=True, height=48, flex=1)
    result = u.col(*core, u.row(picker, full) if picker is not None else full, details)
    result._feedback_fragment = capture
    return result

"""Accessible native diagrams for introductions, details and explicit hints."""
import re
import unicodedata
from copy import deepcopy

from .card_quote_readings import CardReadings, drop_kana_echo
from .structured_lessons import grammar_intro_details, grammar_intro_selection, lesson_view, original_sections
from .typography import configure_study_ranges


def lesson_label(u, text, **style):
    # Quotes are an explicit content annotation, not a guess based on shared
    # Han characters. No artificial newlines: Android wraps at the actual size.
    widget = u.label(text, wrap=False, **style)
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
        joined = ""
        for char in group.replace(" ", " "):
            joined += char if not joined or unicodedata.combining(char) else "⁠" + char
        groups.append(joined)
    return "　".join(groups)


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
                                  margin_top=5 if n else 0, padding_left=8))
    elif kind == "beats":
        # Keep a beat in its own tile. A joined text line may wrap a separator
        # onto the next line and make a small-kana combination look ambiguous.
        cells = block["cells"]
        columns = 2 if u.font_scale() > 1.3 else 3
        if max(map(len, cells)) > 9:
            columns = 1 if u.font_scale() > 1.3 else 2
        for start in range(0, len(cells), columns):
            tiles = []
            for offset, cell in enumerate(cells[start:start + columns]):
                tiles.append(u.col(u.label(str(start + offset + 1), size=11, color=u.MUTED, margin_bottom=2),
                    lesson_label(u, shown(f"cells.{start + offset}", cell), size=19, bold=True, color=u.GREEN,
                                 margin_bottom=0),
                    flex=1, padding=5, margin_right=4, background_color=u.WHITE))
            tiles.extend(u.col(flex=1, margin_right=4) for _ in range(columns - len(tiles)))
            children.append(u.row(*tiles, margin_bottom=5))
    else:
        for j, value in enumerate(block["items"]):
            children.append(lesson_label(u, "• " + shown(f"items.{j}", value), size=16, margin_bottom=5))
    if block.get("caption"):
        children.append(lesson_label(u, shown("caption", block["caption"]), size=14, color=u.MUTED, margin_top=5))
    result = u.col(*children, padding=12, margin_bottom=10,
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
    result = u.col(lesson_label(u, readings.text("focus", view["focus"]), size=18, margin_bottom=12),
                   *diagrams,
                   *[block_widget(u, block, index, readings) for index, block in enumerate(blocks)])
    result._lesson_view = view
    result._feedback_fragment = {"kind": "teaching_plan", "target_id": item.get("id"),
        "content_revision": item.get("revision"), "item_snapshot": deepcopy(item),
        "plan": deepcopy(view), "compact": compact, "visible_block_count": len(blocks)}
    return result


def original_notes(u, item, *, furigana=True, known_ids=None):
    """Secondary, local expansion; never changes navigation or study progress. furigana, known_ids: as
    teaching_block's."""
    sections = original_sections(item)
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


def _example_word_help(u, words, speak, active):
    body = u.col()
    def toggle(widget, **_kwargs):
        if not active():
            return
        if body.children:
            body.clear()
            widget.text = "看例句词义和读音"
            return
        for title, reading, meaning in words:
            label = title if title == reading else f"{title}（{reading}）"
            def listen(button, value=reading, **_kwargs):
                if active() and any(button in row.children for row in body.children):
                    speak(value)
            controls = [u.speaker_button(listen, f"播放「{title}」的读音")] if speak else []
            body.add(u.row(u.label(label, size=17, text_role="study", flex=1), *controls))
            if meaning not in (title, reading):
                body.add(u.row(u.label(meaning, size=14, flex=1)))
        widget.text = "收起例句词义和读音"
    return u.col(u.button("看例句词义和读音", toggle, compact=True, multiline=True, height=48), body)


def grammar_introduction(u, item, *, example_rows, speak=None, furigana=True, known_ids=None, active=lambda: True,
                         reference_targets=None, reviewed_identity=None):
    """Native first-contact grammar. Opening details changes only this page's widgets."""
    view = lesson_view(item)
    readings = CardReadings(item.get("id"), None, furigana=furigana, known_ids=known_ids)
    instruction = item.get("instruction") or {}
    rule = instruction.get("rule")
    if not isinstance(rule, str):
        rule = ""
    core = [lesson_label(u, readings.text("focus", view["focus"]), size=18, margin_bottom=6)]
    if rule.strip() and rule != view["focus"]:
        core.append(lesson_label(u, rule, size=16, margin_bottom=6))
    examples, extra_examples, support = grammar_intro_selection(
        item, authored=view.get("authored"), known_ids=known_ids, reference_targets=reference_targets,
        reviewed_identity=reviewed_identity)
    for index, example in enumerate(examples):
        if support and index == len(examples) - 1:
            core.append(u.label(support, size=13, color=u.MUTED))
        core.extend(example_rows(example))
        if support and index == len(examples) - 1:
            from .question_support import grammar_example_words
            words = grammar_example_words(example["example"], known_ids, reviewed_identity=reviewed_identity)
            if words:
                core.append(_example_word_help(u, words, speak, active))
    blocks, prerequisites, notes = grammar_intro_details(item, view, rule)
    capture = {"kind": "teaching_plan", "target_id": item.get("id"), "content_revision": item.get("revision"),
               "item_snapshot": deepcopy(item), "plan": deepcopy(view), "compact": True, "visible_block_count": 0}
    if not (blocks or prerequisites or notes or view.get("diagram") or extra_examples):
        result = u.col(*core)
        result._feedback_fragment = capture
        return result

    details = u.col()

    def toggle(widget, **_kwargs):
        if details.children:
            details.clear()
            widget.text = "完整讲解"
            capture.update(compact=True, visible_block_count=0)
            return
        from .lesson_diagram_ui import diagram_widget
        diagram = view.get("diagram")
        if diagram:
            details.add(diagram_widget(u, diagram, speak=speak))
        details.add(*[block_widget(u, block, index, readings) for index, block in blocks])
        if prerequisites:
            details.add(u.col(u.label("先掌握", size=12, bold=True, color=u.MUTED),
                              *[lesson_label(u, text, size=15) for text in prerequisites]))
        for label, index, values in notes:
            lines = [readings.text(f"notes.{index}.{position}", text) for position, text in values]
            details.add(u.col(u.label(label, size=12, bold=True, color=u.MUTED),
                              *[lesson_label(u, text, size=15) for text in lines]))
        for example in extra_examples:
            details.add(*example_rows(example))
        widget.text = "收起讲解"
        capture.update(compact=False, visible_block_count=len(blocks))

    result = u.col(*core, u.button("完整讲解", toggle, compact=True, multiline=True, height=48), details)
    result._feedback_fragment = capture
    return result

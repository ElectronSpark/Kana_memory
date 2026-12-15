"""Read-only, versioned teaching views; never replace saved learning snapshots.

The authored blocks describe the current catalogue only. A changed or imported
instruction keeps its own explanation, rather than silently inheriting another
sense's diagram. Neither this module nor its renderer touches review state.
"""
from copy import deepcopy
from functools import lru_cache

from .content_caches import content_cache

FORMAT = "kanamemory-lesson-view"
VERSION = 1
KINDS = {"pattern", "flow", "compare", "points", "beats", "pitch", "pitch_sequence", "prosody"}
SOURCE_FIELDS = ("id", "revision", "family", "domain", "title", "reading", "meaning", "instruction")


def source_matches(item, original):
    if all(item.get(key) == original.get(key) for key in SOURCE_FIELDS):
        return True
    from .kana_reading_rules import TEACHING_RULE_IDS
    # A reviewed pronunciation overlay intentionally retains the enrolled
    # revision. Match every actual display field before using today's diagram;
    # a marker alone must never attach a diagram to edited or generated prose.
    return (item.get("id") in TEACHING_RULE_IDS and not item.get("ai_generated")
            and item.get("teaching_revision") == original.get("revision")
            and all(item.get(key) == original.get(key) for key in SOURCE_FIELDS if key != "revision"))


@content_cache
@lru_cache(maxsize=1)
def catalogue():
    from .learning_content import learning_item_views
    from .structured_lessons_grammar_a import LESSONS as a
    from .structured_lessons_grammar_b import LESSONS as b
    from .structured_lessons_words import LESSONS as words
    from .structured_lessons_pronunciation import LESSONS as pronunciation
    plans = {}
    for source in (a, b, words, pronunciation):
        if plans.keys() & source.keys():
            raise ValueError("Duplicate structured lesson")
        plans.update(source)
    from .material_review import reviewed_plan
    plans = {cid: reviewed_plan(cid, plan) for cid, plan in plans.items()}
    # Kept for the process: views (source_matches reads SOURCE_FIELDS only), not copies with every template.
    originals = {item["id"]: item for item in learning_item_views()}
    for plan in plans.values():
        validate_plan(plan)
    return originals, plans


def validate_plan(plan):
    def text(value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Lesson block needs nonempty text")
    text(plan.get("focus"))
    blocks = plan.get("blocks")
    if not isinstance(blocks, list) or not 1 <= len(blocks) <= 3:
        raise ValueError("Use one to three teaching blocks")
    for block in blocks:
        kind = block.get("kind")
        if kind not in KINDS:
            raise ValueError("Unknown lesson block")
        text(block.get("label"))
        if kind == 'prosody':
            from .prosody_cue import validate_cue
            validate_cue(block.get('prosody_cue'), block.get('text'))
        elif kind == "pitch_sequence":
            from .pitch_practice import specification
            specification({"input_mode": "pitch_fill", "pitch_practice": block.get("pitch_practice")})
        elif kind == "pitch":
            from .pitch_practice_ui import validate_pitch_data
            validate_pitch_data(block.get('morae'), block.get('levels'),
                                block.get('word_mora_count'), block.get('number'), partial=False)
        elif kind == "pattern":
            text(block.get("text"))
        elif kind == "compare":
            rows = block.get("rows")
            if not isinstance(rows, list) or not 2 <= len(rows) <= 4:
                raise ValueError("A comparison needs two to four rows")
            for row in rows:
                if not isinstance(row, (list, tuple)) or len(row) != 2:
                    raise ValueError("A comparison needs a label and explanation")
                for value in row:
                    text(value)
        else:
            key = {"flow": "nodes", "points": "items", "beats": "cells"}[kind]
            values = block.get(key)
            if not isinstance(values, list) or not values:
                raise ValueError("A diagram needs labelled parts")
            for value in values:
                text(value)
        if "caption" in block:
            text(block["caption"])


def original_sections(item):
    """Deduplicate intact authored sections, without slicing linguistic clauses."""
    instruction = item.get("instruction") or {}
    seen = {str(instruction.get("summary") or item.get("meaning") or "")}
    sections = []
    for label, values in (("用法", [instruction.get("rule")]),
                          ("步骤", instruction.get("steps") or []),
                          ("辨别", [instruction.get("contrast")]),
                          ("使用场合", [item.get("register")])):
        unique = []
        for value in values:
            if value and str(value) not in seen:
                unique.append(str(value))
                seen.add(str(value))
        if unique:
            sections.append((label, unique))
    return sections


def lesson_view(item):
    originals, plans = catalogue()
    key = item.get("id")
    original = originals.get(key)
    if original and key in plans and source_matches(item, original):
        from .lesson_diagrams import diagram_for
        diagram = diagram_for(key)
        return {"format": FORMAT, "version": VERSION, "authored": True,
                **deepcopy(plans[key]), **({'diagram': diagram} if diagram else {})}
    instruction = item.get("instruction") or {}
    # Imported/older material retains all its own information. Do not invent a
    # construction or hide a warning merely because the ID resembles a lesson.
    return {"format": FORMAT, "version": VERSION, "authored": False,
            "focus": str(instruction.get("summary") or item.get("meaning") or item.get("title") or ""),
            "blocks": [{"kind": "points", "label": label, "items": values}
                       for label, values in original_sections(item)]}


def grammar_intro_examples(item):
    """The author's primary sentence followed by the other authored examples in their order."""
    instruction = item.get("instruction") or {}
    primary = {"example": instruction.get("example"), "translation": instruction.get("translation"),
               "example_text_role": instruction.get("example_text_role", "study"),
               "order_translation": instruction.get("order_translation")}
    examples = [primary]
    for source in (item.get("examples"), instruction.get("examples")):
        if isinstance(source, (list, tuple)):
            for example in source:
                if isinstance(example, dict):
                    examples.append({"example": example.get("text"), "translation": example.get("translation"),
                                     "example_text_role": example.get("text_role", "study"),
                                     "order_translation": example.get("order_translation")})
    unique = {}
    for example in examples:
        text = example["example"]
        if isinstance(text, str) and text.strip():
            unique.setdefault(text.strip(), example)
    return tuple(unique.values())


def grammar_intro_selection(item, *, authored, known_ids, reference_targets=None, reviewed_identity=None,
                            word_answers=None):
    """Choose from this lesson's own examples. Return visible, folded and an optional support note.

    Only compare examples with explicit dependency entries, by exact Japanese text.
    Keep the primary when its background is unknown. Never substitute catalogue
    text, infer familiarity from missing metadata or alter the stored lesson.
    """
    examples = grammar_intro_examples(item)
    original = examples[:1], examples[1:], ""
    if not examples or not authored or known_ids is None or item.get("personal_revision"):
        return original
    from .example_dependencies import teaching_requirements, unlearned_dependencies
    ranked, background = [], {}
    for index, example in enumerate(examples):
        if example.get("example_text_role") != "study":
            continue
        text = example["example"]
        identity, requirements = teaching_requirements(text, reviewed_identity)
        if requirements is None:
            continue
        missing, outside = unlearned_dependencies(identity, item["id"], known_ids, requirements=requirements)
        # An explicit link may add a construction the derived dependencies missed.
        # Only a ready candidate can change status, so skip other store lookups.
        links = ()
        if not missing and not outside and reference_targets is not None:
            links = tuple(reference_targets(identity, text) or ())
            missing, outside = unlearned_dependencies(identity, item["id"], known_ids,
                requirements=requirements, reference_targets=links)
        background[index] = {cid for cid in (*requirements.get("words", ()), *links)
                             if isinstance(cid, str) and cid.startswith("word:") and cid != item["id"]}
        ranked.append((len(missing) + len(outside), index))
    if not ranked or ranked[0][1] != 0:
        return original
    # A lesson may contrast two senses or forms. Do not silently replace
    # its main example with a different branch to reduce vocabulary.
    need = ranked[0][0]
    visible = [0]
    if len(examples[0]["example"]) <= 24:
        ready = [i for count, i in ranked[1:] if count == 0 and len(examples[i]["example"]) <= 24]
        if ready:
            # Keep the author's primary example. Among eligible companions prefer the lowest
            # number of reading and meaning checks still lacking independent evidence.
            costs = {}
            compare = ready if need else [0, *ready]
            if len(compare) > 1 and word_answers is not None:
                words = set().union(*(background[i] for i in compare))
                answers = word_answers(words) if words else {}
                # Even without any formal scores, fewer linked words mean
                # fewer unconfirmed readings and meanings to handle at once.
                costs = {i: sum(ability not in answers.get(cid, ()) for cid in background[i]
                                for ability in ("reading", "understanding")) for i in compare}
            index = min(ready, key=lambda i: costs.get(i, 0))
            lead = need or costs.get(index, 0) < costs.get(0, 0)
            visible = [index, 0] if lead else [0, index]
    note = ""
    if need:
        note = ("这句含未学内容，可以对照译文读。" if examples[0].get("translation")
                else "这句含未学内容，先看本课用法即可。")
    return (tuple(examples[i] for i in visible),
            tuple(example for i, example in enumerate(examples) if i not in visible), note)


def grammar_intro_details(item, view, core_rule):
    """Unabridged authored blocks and remaining instruction, keeping their reading paths."""
    notes = []
    instruction = item.get("instruction") or {}
    prerequisites = instruction.get("prerequisite")
    if isinstance(prerequisites, dict):
        prerequisites = tuple(prerequisites.values())
    elif isinstance(prerequisites, str):
        prerequisites = (prerequisites,)
    prerequisite_lines = ([value for value in prerequisites if isinstance(value, str) and value.strip()]
                          if isinstance(prerequisites, (tuple, list)) else [])
    if view["authored"]:
        for index, (label, values) in enumerate(original_sections(item)):
            extra = [(position, value) for position, value in enumerate(values) if value != core_rule]
            if extra:
                notes.append((label, index, extra))
    blocks = [(index, block) for index, block in enumerate(view["blocks"])
              if view["authored"] or block.get("items") != [core_rule]]
    return blocks, prerequisite_lines, notes

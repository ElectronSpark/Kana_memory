"""Tiny opt-in trial, referencing existing material by identity, never by row order.

Only a supplied snapshot of taught content is consulted. This module does not
enrol, show, mark, grade or persist a lesson. It never opens learner storage.
"""
from __future__ import annotations

from dataclasses import dataclass

from .panel import Mode, Prompt


@dataclass(frozen=True)
class Selection:
    course_id: str
    fingerprint: str
    example_id: str
    context_digest: str


# Public core 20261223.3. Re-review a changed sense, reading or example before
# replacing its pin. No example bodies or derived audio are distributed here.
SELECTIONS = (
    Selection("word:jmdict:1385070:きって:jmdict:1385070:sense:1",
              "dfa1e861123b425d7118686c6035d7ae31f9c90f83d85cdce6ee33b85fcca6a4",
              "example:f03c910b111aa12c3ddfc3551ae61206",
              "35393b8279cb0a8cfa70430fa0819466027524df300a0dea453066200df291c2"),
    Selection("word:jmdict:1371260:みず:jmdict:1371260:sense:1",
              "252cc513be1cc367b24e6b6db466e6bfe23143b2f92048b0a6326caa31418655",
              "example:c23a5e55e45086446d3ac1b6b29d0d0f",
              "2f557525c87056eda4a917707dbe5c918f2263330b8a3024d4c079f7e7705563"),
)


@dataclass(frozen=True)
class Card:
    course_id: str
    sense_id: str
    revision: str
    example_id: str | None
    prompt: Prompt


def _sentence(pin, word, taught):
    from ..example_catalogue import bundled_example_pack, example_identity
    from ..example_dependencies import DEPENDENCY_ID_FIELDS, example_requirements, is_example_ready
    from ..material_review import fingerprint
    from ..sentence_annotations import KANA, sentence_annotation_plan

    matches = [row for row in word.get("examples", ())
               if row.get("scope") == "original_example_for_this_sense"
               and row.get("sense_id") == word["sense_id"]
               and row.get("answer") == word["title"]
               and example_identity(row["text"]) == pin.example_id]
    if len(matches) != 1:
        return None
    row, = matches
    text = row["text"]
    plan = sentence_annotation_plan(text)
    requirements = example_requirements(pin.example_id)
    if (not requirements or pin.course_id not in requirements.get("words", ())
            or fingerprint([row, plan, requirements]) != pin.context_digest
            or plan.get("status") != "precomputed" or plan.get("text") != text
            or plan.get("unresolved")):
        return None
    known = {cid for key in DEPENDENCY_ID_FIELDS for cid in requirements.get(key, ())
             if _taught_item(cid, taught) is not None}
    if not is_example_ready(pin.example_id, pin.course_id, known, requirements=requirements):
        return None
    # Check the app's reviewed catalogue too. A replaced or unlinked sentence
    # must not silently fall back to a raw expansion or a similarly named word.
    pack = bundled_example_pack([word])
    if not any(r["example_id"] == pin.example_id and r["target_id"] == pin.course_id
               and r["hint"]["reading"] == word["reading"] for r in pack["references"]):
        return None
    parts, end, anchored = [], 0, False
    for segment in plan["segments"]:
        start, stop = segment["start"], segment["end"]
        reading = segment.get("reading", "")
        if (not end <= start < stop <= len(text) or text[start:stop] != segment["surface"]
                or not KANA.fullmatch(reading) or not segment.get("reading_source_id")
                or segment.get("unknown_token") or segment.get("review_status") == "pending"):
            return None
        if segment["surface"] == word["title"] and reading == word["reading"]:
            anchored = True
        parts.extend((text[end:start], reading))
        end = stop
    # Retain written kana (including particles) for visual review only.
    # Never pass reconstructed text to a TTS engine as a reference recording.
    kana = "".join(parts) + text[end:]
    if not anchored or not KANA.fullmatch(kana.removesuffix("。")):
        return None
    return Prompt(Mode.SENTENCE, text, kana)


def _taught_item(cid, taught):
    from ..learning_content import get_learning_item

    revision = taught.get(cid)
    if isinstance(revision, str) and revision:
        item = get_learning_item(cid)
        if (item and item["id"] == cid and revision == item.get("revision")
                and not item.get("personal_revision") and not item.get("ai_generated")):
            return item
    return None


def taught_cards(taught, seen_examples=()):
    """Resolve only positively taught course revisions and seen original examples.

    taught maps taught course IDs (including dependencies) to the revisions
    actually taught. seen_examples contains (course ID, example ID) pairs.
    Missing dependencies suppress just the sentence. No catalogue-wide scan.
    """
    from ..material_review import item_fingerprint

    seen = frozenset(seen_examples)
    cards = []
    for pin in SELECTIONS:
        word = _taught_item(pin.course_id, taught)
        if word is None:
            continue
        if (word.get("family") != "word" or word.get("dictionary_only")
                or word.get("instruction_status") != "ready" or word.get("alternative_readings")
                or word.get("accepted_readings") != [word.get("reading")]
                or not word.get("reading_source_id") or not word.get("sense_id")
                or pin.course_id != f"word:{word['reading_source_id']}:{word['reading']}:{word['sense_id']}"
                or item_fingerprint(word) != pin.fingerprint):
            continue
        identity = pin.course_id, word["sense_id"], word["revision"]
        for mode in (Mode.REPEAT, Mode.WORD):
            cards.append(Card(*identity, None, Prompt(mode, word["title"], word["reading"])))
        if (pin.course_id, pin.example_id) in seen:
            prompt = _sentence(pin, word, taught)
            if prompt is not None:
                cards.append(Card(*identity, pin.example_id, prompt))
    return tuple(cards)

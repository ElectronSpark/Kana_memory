"""Offline preview only. No practice cards, answers from learners, or scheduler evidence."""
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
import json

from ..content_pack import validate_question_reading_spans
from .bank import Guide, _text, bind
from .integrity import DIGEST


@dataclass(frozen=True)
class Sentence:
    course_id: str
    kind: str
    index: int
    sha256: str
    prompt: str


@dataclass(frozen=True)
class Check:
    rule: str
    title: str
    prompt: str
    readings: tuple
    answer: str
    why: str
    requirements: tuple
    examples: tuple[str, ...]
    explanation: str
    reference: tuple[str, ...] = ()
    sentence: Sentence | None = None
    guide: Guide | None = None

    def available(self, evidence):
        """The caller confirms each prerequisite for this preview, with no default credit."""
        return (isinstance(evidence, Mapping) and bool(self.requirements)
                and all(evidence.get((self.rule, kind, value)) is True for kind, value in self.requirements))


def _reading_spans(source, text):
    original = source["prompt"]
    readings = source["readings"]
    spans = validate_question_reading_spans(readings["fields"]["prompt"], len(readings.get("ids", ())))
    if spans[-1][1] > len(original) or not text.startswith(original):
        raise ValueError("reading offsets require the original sentence")
    return tuple((a, b, kana) for a, b, kana, _ in spans)


def _reference(plan, existing):
    ref = plan["reference_only"]
    eid = ref["entry_id"]
    row, = (r for r in existing["rows"] if r["entry_id"] == eid)
    record = existing["records"][eid]
    lesson = existing["lessons"][row["course_id"]]
    entry = bind(row, lesson)
    expected = dict(entry_id=eid, course_id=entry.course_id, sense_id=entry.sense_id,
                    focus_sense_id=entry.focus_sense_id, reading_id=entry.reading_id,
                    revision=lesson["revision"], source_ids=record["source_ids"])
    if (ref != expected or any(record[k] != ref[k] for k in ("course_id", "revision", "focus_sense_id"))
            or not record["source_ids"] or not set(record["source_ids"]) <= existing["sources"].keys()):
        raise ValueError("unverified self-check reference")
    return row


def _parse(plan, guide, existing):
    rule, source = plan["rule"], plan["source"]
    prompt = _text(plan["prompt"], 600)
    if (guide["example"] != plan["guide_example"] or not isinstance(plan["needs"], list)
            or not plan["needs"] or not source):
        raise ValueError("missing lesson or prerequisite")
    required = [("guide", guide["example"]), *(("need", _text(n, 600)) for n in plan["needs"])]
    spans = ()
    reference = ()
    sentence = None
    examples = {guide["example"], _text(plan["example"])}
    if guide.get("beats"):
        examples.add("".join(guide["beats"]))
    if rule == "derivation":
        if (plan["relation"] != "same_word" or plan["example"] != guide["example"]
                or plan["reference_only"] is not None or source["rule_id"] != rule):
            raise ValueError("derivation is only a same-word review")
        required.append(("basis", _text(source["basis"])))
    else:
        if plan["relation"] != "other_word" or plan["example"] == guide["example"]:
            raise ValueError("expected a distinct example")
        row = _reference(plan, existing)
        ref = plan["reference_only"]
        reference = (ref["course_id"], ref["revision"], ref["sense_id"], row["reading"])
        examples.add(row["reading"])
        if rule == "clipping":
            task, = (t for t in row["drills"] if t["task_id"] == source["task_id"])
            if (task["axis"] != "restore" or task.get("full") is not True or not row.get("full_form")
                    or row["reading"] != plan["example"]):
                raise ValueError("missing Japanese full form")
            required.extend([("separated", task["task_id"]), ("source", source["source_hash"]),
                             ("source", source["task_hash"])])
        elif rule == "shift":
            if (row["course_id"] != source["course_id"] or row["reading"] != plan["example"]
                    or row["focus_sense_id"] == row["sense_id"]):
                raise ValueError("missing distinct context sense")
            spans = _reading_spans(source, prompt)
            required.extend([("focus", row["focus_sense_id"]), ("source", source["sha256"])])
            for family in ("words", "grammar"):
                ids = source["deps"][family]
                if not isinstance(ids, list) or not ids:
                    raise ValueError("missing context dependencies")
                required.extend(("course", _text(cid, 1024)) for cid in ids)
        elif rule == "compound":
            # The source sentence supplies the spelling only, never a course target.
            if row["reading"] not in plan["example"] or plan["example"] not in source["prompt"]:
                raise ValueError("missing compound reference")
            required.append(("source", source["sha256"]))
        else:
            raise ValueError("unsupported self-check")
        if rule in ("shift", "compound"):
            index = source["index"]
            if type(index) is not int or index < 0 or source["kind"] not in ("vocab_meaning", "vocab_usage"):
                raise ValueError("invalid reviewed question")
            sentence = Sentence(_text(source["course_id"], 1024), source["kind"], index,
                                source["sha256"], _text(source["prompt"], 600))
    if any(not DIGEST(value) for kind, value in required if kind == "source"):
        raise ValueError("unknown source")
    # Older standalone previews can lack a complete demonstration. Never identify it by title alone.
    try:
        demo = Guide.from_row(guide)
    except (KeyError, TypeError, ValueError):
        demo = None
    return Check(rule, _text(guide["title"]), prompt, spans, _text(plan["reveal"]["answer"], 600),
                 _text(plan["reveal"]["why"], 600), tuple(required), tuple(sorted(examples)),
                 _text(guide["explanation"], 600) if "explanation" in guide else "", reference, sentence, demo)


def load(raw, existing_raw, rules_raw, *, expected_sha256):
    """Read pinned bytes only. A mismatched bundle or ambiguous plan offers no action."""
    if not isinstance(raw, bytes) or sha256(raw).hexdigest() != expected_sha256:
        return ()
    try:
        data = json.loads(raw)
        if (data["preview_only"] is not True or data["approved_revisions"] != {}
                or data["scoring"] is not False or data["record_attempt"] is not False
                or data["mode"] != "think_then_reveal"
                or data["source_hashes"] != {"existing.json": sha256(existing_raw).hexdigest(),
                                             "rules.json": sha256(rules_raw).hexdigest()}):
            return ()
        existing, guides = json.loads(existing_raw), json.loads(rules_raw)
        if (existing["schema_version"] != 1 or existing["scope"] != "existing" or existing["preview_only"] is not True
                or existing["approved_revisions"] != {}):
            return ()
        plans = data["plans"]
        if len({p["rule"] for p in plans}) != len(plans):
            return ()
    except (ValueError, KeyError, TypeError):
        return ()
    checks = []
    for plan in plans:
        try:
            guide, = (g for g in guides if g["id"] == plan["rule"])
            checks.append(_parse(plan, guide, existing))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return tuple(checks)

"""Build and compare public example-dependency documents with an injected analyzer.

Callers provide a tokenizer and requirements engine. Explicit references stay in
the example pack and are merged at read time by unlearned_dependencies().
"""
from __future__ import annotations

import json
from pathlib import Path

from kanamemory import content_pack, example_dependencies as ed

EXAMPLE_TARGET_ID = "example:__analysis_target__"


def derive_examples(ctx, pack):
    """Tokenize identical sentences once. Reject invalid or oversized results."""
    examples = {}
    for row in pack["examples"]:
        eid, text = row["id"], row["text"]
        if eid in examples or not isinstance(text, str) or not text.strip():
            raise ed.ExampleDependencyError("Duplicate example id or empty text")
        examples[eid] = text
    texts = list(dict.fromkeys(examples.values()))
    tokens = ctx.lib.tokenise(texts, Path(ctx.cache) / "example_tokens.json") if texts else {}
    results = {}
    for text in texts:
        if text not in tokens:
            raise ed.ExampleDependencyError("Tokenizer omitted an example")
        raw = ctx.deriver.requirements(EXAMPLE_TARGET_ID, "example", [text], [], tokens)
        if not isinstance(raw, dict) or set(raw) - set(ed.DEPENDENCY_FIELDS):
            raise ed.ExampleDependencyError("Unknown analyzer result")
        clean = {}
        for key, values in raw.items():
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise ed.ExampleDependencyError("Invalid analyzer field")
            unique = list(dict.fromkeys(v for v in values if v != EXAMPLE_TARGET_ID))
            if unique:
                clean[key] = unique
        results[text] = clean
    entries = {eid: {k: list(v) for k, v in results[text].items()} for eid, text in examples.items()}
    payload = {"schema_version": ed.SCHEMA_VERSION, "examples": entries}
    ed.validate_namespace(payload)
    return payload, {
        "examples": len(entries), "nonempty": sum(bool(entry) for entry in entries.values()),
        "truncated_fields": 0, "unique_texts": len(texts),
    }


def check_document(path, payload):
    """Report malformed envelopes and mismatches without printing example text."""
    ed.validate_namespace(payload)
    expected = content_pack.namespace_document(ed.NAMESPACE, payload)
    try:
        actual = json.loads(Path(path).read_text(encoding="utf-8"))
        if (not isinstance(actual, dict) or actual.keys() != expected.keys()
                or type(actual["version"]) is not int
                or any(actual[k] != expected[k] for k in ("format", "version", "name"))):
            return ["Invalid example dependencies document header"]
        ed.validate_namespace(actual["payload"])
    except (OSError, ValueError) as exc:
        return [f"Invalid example dependencies document ({type(exc).__name__})"]
    left, right = actual["payload"]["examples"], payload["examples"]
    count = sum(left.get(key) != right.get(key) for key in left.keys() | right.keys())
    return [f"Example dependencies differing entries: {count}"] if count else []

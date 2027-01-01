"""Optional, reviewed cross-word practice. No grades, queue writes or new cards."""
from __future__ import annotations

from collections.abc import Mapping
import json
import re

NAMESPACE = "grammar_transfer"
KINDS = frozenset({"grammar_transform", "grammar_cloze", "controlled_sentence_production"})
_HASH = re.compile(r"[a-f0-9]{64}")
_TAG = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}")


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _identifier(value, prefix):
    return (isinstance(value, str) and value.startswith(prefix) and len(prefix) < len(value) <= 256
            and value.isprintable() and not any(c.isspace() for c in value))


def validate_item(cid, entry):
    """Key each reviewed error by lesson, template and exact written form."""
    if (not _identifier(cid, "grammar:") or not isinstance(entry, Mapping)
            or set(entry) != {"item_fingerprint", "templates"}
            or not _matches(_HASH, entry["item_fingerprint"])
            or not isinstance(entry["templates"], Mapping) or not entry["templates"]
            or not set(entry["templates"]) <= KINDS):
        raise ValueError("Invalid grammar transfer lesson")
    for templates in entry["templates"].values():
        if not isinstance(templates, Mapping) or not 1 <= len(templates) <= 256:
            raise ValueError("Invalid grammar transfer table")
        for digest, row in templates.items():
            if (not _matches(_HASH, digest) or not isinstance(row, Mapping)
                    or set(row) != {"rule", "word", "errors"}
                    or not _identifier(row["word"], "word:") or not _matches(_TAG, row["rule"])
                    or not isinstance(row["errors"], Mapping) or not 1 <= len(row["errors"]) <= 24):
                raise ValueError("Invalid grammar transfer binding")
            for text, error in row["errors"].items():
                if (not isinstance(text, str) or not 1 <= len(text) <= 192
                        or text.strip() != text or not text.isprintable() or not _matches(_TAG, error)):
                    raise ValueError("Invalid grammar transfer error")
    return entry


def validate_namespace(value):
    if (not isinstance(value, Mapping) or set(value) != {"schema_version", "items"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or not isinstance(value["items"], Mapping)):
        raise ValueError("Invalid grammar transfer namespace")
    for cid, entry in value["items"].items():
        validate_item(cid, entry)
    return value


def _entry(item):
    from .content_pack import load_core_namespace
    from .material_review import item_fingerprint
    source = load_core_namespace(NAMESPACE, {})
    if not isinstance(source, Mapping) or source.get("schema_version") != 1:
        return None
    items = source.get("items")
    entry = items.get(item["id"]) if isinstance(items, Mapping) else None
    if not entry:
        return None
    validate_item(item["id"], entry)
    return entry if entry["item_fingerprint"] == item_fingerprint(item) else None


def _recent_attempts(history):
    # The usual recovery after a miss includes up to two recognition or
    # cued tasks. Passing those does not resolve a production error.
    from .learning_practice_policy import question_scaffold
    recovery = 0
    for row in reversed(history):
        if (row.get("role") != "primary" or not row.get("event_id")
                or row.get("scheduled") is not True or row.get("assisted") is not False
                or row.get("translation_opened") or row["question"].get("guided")
                or row["question"].get("day0_practice") or row["question"].get("initial_diagnostic")):
            break
        if (row.get("outcome") == "correct" and row.get("correct") is True
                and question_scaffold(row["question"]) in {"cued", "recognition"} and recovery < 2):
            recovery += 1
        elif (row.get("outcome") == "incorrect" and row.get("correct") is False
              and row["question"].get("kind") in KINDS and question_scaffold(row["question"]) == "retrieval"):
            recovery = 0
        else:
            break
        yield row
        # A correction concerns the earlier pair. This answer may still
        # serve as the first independent attempt of a later sequence.
        if row.get("transfer_disputed"):
            break


def _recovery_matches(row, receipt):
    if receipt is None or receipt[1] is not None:
        return False
    frozen = json.loads(receipt[0])
    return (isinstance(frozen, dict) and not frozen.get("guided")
            and frozen.get("question_id") == row.get("question_id")
            and all(frozen.get(k) == row["question"].get(k) for k in (
                "target_id", "revision", "ability", "kind", "variant", "input_mode", "prompt", "practice")))


def _eligible_templates(item, templates, entry, known):
    from . import learning_questions as questions
    from .learning_practice_policy import question_scaffold
    retired = questions.retired_practice_variants(item, templates)
    for kind, bindings in entry["templates"].items():
        for index, raw in enumerate(templates.get(kind, ())):
            if (kind, index) in retired:
                continue
            digest = questions.template_fingerprint(raw)
            binding = bindings.get(digest)
            if not binding or question_scaffold(raw) != "retrieval":
                continue
            requires = questions.template_requires(item, kind, raw)
            if (requires and binding["word"] in requires and requires <= known
                    and not any(cid.startswith(questions.OOV_TOKEN_PREFIX) for cid in requires)):
                yield (kind, index), (digest, binding)


def _mistake(row, receipt, eligible, item, templates):
    from .learning_questions import build_learning_question, grade_learning_answer
    q = row["question"]
    kind, variant = q["kind"], q.get("variant")
    if type(variant) is not int or (kind, variant) not in eligible or receipt is None:
        return None
    digest, binding = eligible[kind, variant]
    snapshot, text = receipt
    if not isinstance(text, str) or text not in binding["errors"]:
        return None
    frozen = json.loads(snapshot)
    if not isinstance(frozen, dict):
        return None
    current = build_learning_question(item, kind, variant=variant, templates=templates)
    source = current.get("practice_source")
    if (not source or source.get("template_sha256") != digest or frozen.get("guided")
            or frozen.get("day0_practice") or frozen.get("initial_diagnostic")
            or frozen.get("question_id") != row.get("question_id")
            or any(frozen.get(k) != current.get(k) for k in (
                "target_id", "revision", "ability", "kind", "variant", "input_mode", "practice_source",
                "prompt", "task", "answer", "accepted_answers", "known_wrong"))
            or grade_learning_answer(current, text).get("status") != "incorrect"):
        return None
    return (binding["rule"], binding["errors"][text]), binding["word"]


def kana_listening_identity(item):
    """Only a kana lesson with no separate reading ability may use sound-first evidence."""
    if (item and item.get("family") == "word" and not item.get("ai_generated")
            and not item.get("personal_revision") and "reading" not in item.get("abilities", ())
            and "listening" in item.get("abilities", ()) and item.get("reading") == item.get("title")
            and re.fullmatch(r"[ぁ-ゖァ-ヺー]{1,40}", item.get("title") or "")):
        return str(item["revision"]), item["reading"]
    return None


def _familiar_words(eligible, answers, heard):
    from .learning_content import get_learning_item
    familiar = set()
    kana = {}
    for word in {binding["word"] for _, binding in eligible.values()}:
        evidence = answers.get(word, ())
        if "understanding" not in evidence:
            continue
        if "reading" in evidence:
            familiar.add(word)
        elif callable(heard):
            identity = kana_listening_identity(get_learning_item(word))
            if identity:
                kana[word] = identity
    if kana:
        familiar.update(kana.keys() & heard(kana))
    return familiar


def preferred(item, candidates, history, templates, known, answers, attempts, *, heard=None, exposures=None):
    """Indices of comparable tasks, only after the same error on two distinct familiar words."""
    if (not callable(attempts) or not callable(answers) or not templates or len(history) < 2
            or len(candidates) < 2 or item.get("ai_generated") or item.get("personal_revision")):
        return set()
    recent = list(_recent_attempts(history))
    if sum(row["outcome"] == "incorrect" for row in recent) < 2:
        return set()
    try:
        entry = _entry(item)
        if not entry:
            return set()
        eligible = dict(_eligible_templates(item, templates, entry, known))
        if len(eligible) < 3:
            return set()
        receipts = attempts(item["id"], item["revision"], [r["event_id"] for r in recent])
        familiar = _familiar_words(eligible, answers(), heard)
        pattern = None
        words = set()
        for row in recent:
            receipt = receipts.get(row["event_id"])
            if row["outcome"] == "correct":
                if not _recovery_matches(row, receipt):
                    break
                continue
            mistake = _mistake(row, receipt, eligible, item, templates)
            if not mistake or mistake[1] not in familiar or (pattern and pattern != mistake[0]):
                break
            pattern = mistake[0]
            words.add(mistake[1])
        if len(words) < 2:
            return set()
        seen = {(row["question"].get("kind"), row["question"].get("variant")) for row in history}
        used = words | {binding["word"] for slot, (_, binding) in eligible.items() if slot in seen}
        proposed = {}
        for index, candidate in enumerate(candidates):
            slot = candidate["kind"], candidate["variant"]
            if slot not in eligible or any(candidate.get(k) for k in (
                    "relaxed", "fallback", "stem_gloss", "early_rules", "top_up")):
                continue
            _, binding = eligible[slot]
            if (binding["rule"] == pattern[0] and pattern[1] in binding["errors"].values()
                    and binding["word"] not in used and binding["word"] in familiar):
                proposed[index] = binding["word"]
        if proposed and callable(exposures):
            from .course_line.sentence_history import transfer_utterance
            utterances, prior = exposures()
            for (kind, variant), (digest, binding) in eligible.items():
                if ((item["id"], digest) in prior
                        or transfer_utterance(kind, templates[kind][variant]) in utterances):
                    used.add(binding["word"])
        return {i for i, word in proposed.items() if word not in used}
    except (KeyError, TypeError, ValueError, IndexError, OSError):
        # Missing or mismatched optional material must not block normal practice.
        return set()

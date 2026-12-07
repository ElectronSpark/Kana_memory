"""Collect immutable public Japanese text for build-time sentence annotation.

This tool never opens learner databases, rewrites content IDs, or reads private
AI input. Candidate text is not permission to display hints in a quiz: runtime
question support must still independently enforce the anti-answer-leak gate.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
RESOURCE_DIR = ROOT / "app/src/kanamemory/resources"
sys.path.insert(0, str(ROOT / "app/src"))


def public_prompt_parts(question):
    """Only Japanese text actually printed in a question, never answer/audio."""
    from kanamemory.question_support import _plain_prompt_parts
    if (question.get("prompt_visible") is False or question.get("audio_only") is True
            or question.get("requires_audio") is True
            or question.get("has_hidden_transcript") is True):
        return ()
    prompt = question.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return ()
    return tuple(text for text, role in _plain_prompt_parts(question, prompt)
                 if role == "study" and isinstance(text, str) and text.strip())


def _fast_prompt_question(item, target, kind, variant, templates):
    """Lightweight equivalent of build_learning_question for public_prompt_parts.

    Preserves template validation, pronunciation finishers, cloze/pitch audio rules
    and falls back to full build_learning_question whenever material_review or
    personal_question_versions could alter a question's prompt/visibility/roles.
    """
    from kanamemory import multi_cloze, pitch_practice
    from kanamemory.learning_questions import (
        KIND_REGISTRY, LISTENING_KINDS, _grammar_question, _word_question,
        checked_practice, variant_template,
    )
    if templates is not None:
        raw = variant_template(target, kind, variant, templates)
        if not raw.get("prompt") or not raw.get("answer") or not raw.get("feedback"):
            raise ValueError("A local question requires a prompt, answer and explanation")
        if raw.get("input_mode", "choice") == "choice":
            choices = raw.get("choices", [])
            if len(choices) < 2 or len(set(choices)) != len(choices) or raw["answer"] not in choices:
                raise ValueError("A choice template requires distinct options including the answer")
    else:
        raw = (_word_question if target["family"] == "word" else _grammar_question)(target, kind, variant)
    target_id = target["id"]
    practice = checked_practice(raw, target_id=target_id)
    question = {
        "target_id": target_id,
        "content_id": target_id,
        "kind": kind,
        "prompt": raw["prompt"],
        "task": raw.get("task", ""),
        "answer": raw["answer"],
        "guided": False,
        "requires_audio": kind in LISTENING_KINDS,
    }
    if practice is not None:
        question["practice"] = practice
    if multi_cloze.is_cloze_question(raw):
        question["requires_audio"] = False
    finisher = KIND_REGISTRY.get(kind).snapshot_finisher
    if finisher is not None:
        finisher(question, raw, target)
    if pitch_practice.is_pitch_question(raw):
        question["requires_audio"] = False
    return question


def lesson_text_records(items):
    """Yield explicit example fields and each local public prompt variant."""
    from kanamemory import content_pack
    from kanamemory.learning_questions import (
        DERIVED_KINDS, build_learning_question, practice_templates, question_kinds,
    )
    from kanamemory.material_review import (
        _question_entries, has_item_review, review_data, reviewed_item,
    )
    rev_data = review_data()
    with content_pack.shard_reads():
        for item in items:
            identity = item["id"]
            instruction = item.get("instruction", {})
            example = instruction.get("example")
            if isinstance(example, str) and example.strip():
                yield example, {"category": "instruction_example", "id": identity}
            for origin, examples in (("item_examples", item.get("examples", [])),
                                     ("instruction_examples", instruction.get("examples", [])),
                                     ("instruction_audio_examples", instruction.get("audio_examples", []))):
                for index, sample in enumerate(examples):
                    if not isinstance(sample, dict) or sample.get("text_role", "study") != "study":
                        continue
                    text = sample.get("text")
                    if isinstance(text, str) and text.strip():
                        yield text, {"category": origin, "id": identity, "index": index}
            if item.get("instruction_status") == "instruction_missing":
                continue
            templates = practice_templates(item)
            kinds = question_kinds(item, templates=templates)
            if has_item_review(identity):
                target = reviewed_item(item)
                target_templates = practice_templates(target)
            else:
                target = item
                target_templates = templates
            has_personal = bool(target.get("personal_question_versions"))
            target_id = target["id"]
            for kind in kinds:
                if kind in DERIVED_KINDS:
                    continue  # A heard twin hides its prompt, which is its source's anyway.
                # The original grammar builder has two authored variants; expanded
                # curricula enumerate their own templates. Repeated prompts dedupe.
                count = len(templates[kind]) if templates is not None else 2
                needs_full = has_personal or bool(_question_entries(
                    rev_data, {"content_id": target_id, "target_id": target_id, "kind": kind}))
                for variant in range(count):
                    if needs_full:
                        question = build_learning_question(
                            item, kind, variant=variant, templates=target_templates)
                    else:
                        question = _fast_prompt_question(
                            item, target, kind, variant, target_templates)
                    for text in public_prompt_parts(question):
                        yield text, {"category": "public_question_prompt", "id": identity,
                                     "question_kind": kind, "variant": variant}


def _iter_lexical_examples(resource_dir):
    """Yield (text, id, review_state) equivalent to ContentRepository.get_example for every example."""
    from kanamemory.content import ContentRepository
    from kanamemory.lexical_review import fingerprint as lexical_fingerprint, word_fingerprint

    with ContentRepository(Path(resource_dir) / "content.sqlite3") as repo:
        reviewed = repo.lexical_review
        review_rows = {}
        if reviewed is not None:
            review_rows = {
                row[0]: (row[1], row[2])
                for row in reviewed.db.execute("SELECT id, fingerprint, payload FROM review")
            }
            if review_rows:
                expected_words = {
                    row[0]: row[1]
                    for row in reviewed.db.execute("SELECT id, fingerprint FROM reviewed_word")
                }
                for word_id, raw_payload in repo._db.execute("SELECT id, payload FROM word"):
                    exp = expected_words.get(word_id)
                    if exp is None:
                        reviewed._valid_words[word_id] = False
                    else:
                        reviewed._valid_words[word_id] = (
                            word_fingerprint(json.loads(raw_payload)) == exp
                        )
        for row in repo._db.execute("SELECT id, text, payload FROM example ORDER BY id"):
            identity, text, raw_payload = row[0], row[1], row[2]
            rev = review_rows.get(identity)
            if rev is not None:
                expected_fp, review_payload = rev
                payload_obj = json.loads(raw_payload) if raw_payload else {}
                if lexical_fingerprint(identity, text, payload_obj) == expected_fp:
                    decision = json.loads(review_payload)
                    state = decision["state"]
                    for link in decision["associations"]:
                        entry_id = link["entry_id"]
                        valid_word = reviewed._valid_words.get(entry_id)
                        if valid_word is None:
                            valid_word = reviewed._word_matches(entry_id)
                        if not valid_word:
                            state = "uncertain"
                            break
                    yield decision["text"], identity, state
                    continue
                yield text, identity, payload_obj.get("review_state", "unreviewed")
                continue
            if raw_payload and "review_state" in raw_payload:
                payload_obj = json.loads(raw_payload)
                state = payload_obj.get("review_state", "unreviewed") if isinstance(payload_obj, dict) else "unreviewed"
            else:
                state = "unreviewed"
            yield text, identity, state


def collect_sentence_records(*, items=None, resource_dir=RESOURCE_DIR, include_lexical=True):
    """Return sorted text records, preserving source categories and exact text.

    Dictionaries are read through ContentRepository.get_example semantics so
    fingerprinted semantic-review corrections match the app. Never normalize
    punctuation, kana, whitespace or Unicode: annotation offsets target the
    original text.
    """
    from kanamemory import content_pack
    from kanamemory.example_catalogue import bundled_example_pack
    from kanamemory.learning_content import learning_items

    with content_pack.shard_reads():
        items = learning_items() if items is None else list(items)
        records = {}
        seen_sources = {}

        def add(text, source):
            if not isinstance(text, str) or not text.strip():
                return
            key = json.dumps(source, ensure_ascii=False, sort_keys=True)
            seen = seen_sources.get(text)
            if seen is None:
                seen_sources[text] = {key}
                records[text] = {"text": text, "sources": [(key, source)]}
            elif key not in seen:
                seen.add(key)
                records[text]["sources"].append((key, source))

        for example in bundled_example_pack(items, copies=False)["examples"]:
            add(example["text"], {"category": "shared_example", "id": example["id"],
                                 "revision": example["revision"]})
        for text, source in lesson_text_records(items):
            add(text, source)
        if include_lexical:
            for text, identity, review_state in _iter_lexical_examples(resource_dir):
                add(text, {"category": "lexical_example", "id": identity,
                           "review_state": review_state})
        out = []
        for text in sorted(records):
            entry = records[text]
            entry["sources"].sort(key=lambda pair: pair[0])
            out.append({"text": text, "sources": [src for _, src in entry["sources"]]})
        return out


def collect_sentences(**kwargs):
    """Simple builder API: sorted unique exact public Japanese text strings."""
    return [row["text"] for row in collect_sentence_records(**kwargs)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    records = collect_sentence_records()
    counts = Counter(source["category"] for record in records for source in record["sources"])
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps({"format": "kanamemory-public-sentence-corpus",
            "version": 1, "records": records}, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print(json.dumps({"unique_texts": len(records), "source_counts": dict(sorted(counts.items()))},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()

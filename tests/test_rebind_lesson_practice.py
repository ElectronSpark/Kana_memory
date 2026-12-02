"""Tests for tools/rebind_lesson_practice.py (synthetic fixtures only)."""
from __future__ import annotations

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys

import pytest

from kanamemory import content_pack, learning_questions, material_review
from support.paths import ROOT


def _load_tool(name, filename):
    path = ROOT / "tools" / filename
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


rebind = _load_tool("test_rebind_lesson_practice_mod", "rebind_lesson_practice.py")
splitter = _load_tool("test_rebind_splitter_mod", "content_source_split.py")
pack_builder = _load_tool("test_rebind_pack_builder_mod", "build_teaching_content.py")


def _word_item(cid="word:demo:call", *, title="電話をかける", reading="でんわをかける",
               meaning="打电话", revision="r1"):
    return {
        "id": cid,
        "revision": revision,
        "family": "word",
        "domain": "vocabulary",
        "title": title,
        "reading": reading,
        "meaning": meaning,
        "instruction": {"summary": f"{title} 的用法", "examples": []},
        "question_templates": {},
        "source_urls": [],
    }


def _grammar_item(cid="grammar:demo:rule", *, title="〜てみる", rule="尝试做某事", revision="r1"):
    return {
        "id": cid,
        "revision": revision,
        "family": "grammar",
        "domain": "grammar",
        "title": title,
        "reading": "",
        "meaning": rule,
        "instruction": {"rule": rule, "examples": []},
        "question_templates": {},
        "source_urls": [],
    }


def _write_ns(directory: Path, name: str, payload: dict, *, compact: bool = False):
    doc = content_pack.namespace_document(name, payload)
    if compact:
        text = json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n"
    else:
        text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    (directory / f"{name}.json").write_text(text, encoding="utf-8")


def _read_ns(directory: Path, name: str) -> dict:
    doc = json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))
    return content_pack.decode_value(doc["payload"])


def _setup_teaching_dir(directory: Path, *, word_item, grammar_item, compact=False):
    directory.mkdir(parents=True, exist_ok=True)
    word_fp = material_review.item_fingerprint(word_item)
    gram_fp = material_review.item_fingerprint(grammar_item)

    raw_word_tpl = {"prompt": "（　）をする。", "task": "补全。", "answer": "電話",
                    "choices": ["電話", "本"], "input_mode": "choice", "strict": True, "safe": False}
    raw_cc_tpl = {"prompt": "友だちに（　）。", "task": "文脈で選ぶ", "answer": "電話をかける",
                  "choices": ["電話をかける", "本を読む"], "input_mode": "choice", "strict": True, "safe": False}
    raw_gram_tpl = {"prompt": "食べて（　）。", "task": "补全。", "answer": "みる",
                    "choices": ["みる", "いる"], "input_mode": "choice", "strict": True, "safe": False}

    word_sha = rebind._template_digest(raw_word_tpl)
    cc_sha = rebind._template_digest(raw_cc_tpl)
    gram_sha = rebind._template_digest(raw_gram_tpl)
    retired_word_sha = "a" * 64
    retired_cc_sha = "b" * 64

    _write_ns(directory, "vocabulary_catalog", {"WORD_LESSONS": [word_item]}, compact=compact)
    _write_ns(directory, "grammar_curriculum", {"_ITEMS": [grammar_item]}, compact=compact)
    _write_ns(directory, "varied_practice", {
        "schema_version": 1,
        "revision": "vp-1",
        "items": {
            word_item["id"]: {
                "item_fingerprint": word_fp,
                "item_revision": word_item["revision"],
                "templates": {"vocab_usage": [raw_word_tpl]},
                "contexts": {word_sha: {"background_glosses": []}},
            },
            grammar_item["id"]: {
                "item_fingerprint": gram_fp,
                "item_revision": grammar_item["revision"],
                "templates": {"grammar_cloze": [raw_gram_tpl]},
                "contexts": {gram_sha: {"background_glosses": []}},
            },
        },
        "provenance": [],
        "template_retirements": {
            word_item["id"]: {
                word_fp: {
                    "vocab_usage": [retired_word_sha],
                    "vocab_context_choice": [retired_cc_sha],
                }
            }
        },
        "coverage": {"archived_bindings": 0},
    }, compact=compact)
    _write_ns(directory, "context_choice", {
        "schema_version": 1,
        "revision": "cc-1",
        "items": {
            word_item["id"]: {
                "item_fingerprint": word_fp,
                "item_revision": word_item["revision"],
                "templates": {"vocab_context_choice": [raw_cc_tpl]},
                "contexts": {cc_sha: {"background_glosses": []}},
            }
        },
        "provenance": [],
        "coverage": {},
    }, compact=compact)
    return {
        "word_fp": word_fp,
        "gram_fp": gram_fp,
        "word_sha": word_sha,
        "cc_sha": cc_sha,
        "retired_word_sha": retired_word_sha,
        "retired_cc_sha": retired_cc_sha,
    }


def test_rebind_archives_history_copies_retirements_and_matches_runtime_binding(tmp_path, monkeypatch):
    teaching = tmp_path / "teaching"
    old_word = _word_item(revision="r1")
    grammar = _grammar_item(revision="r1")
    meta = _setup_teaching_dir(teaching, word_item=old_word, grammar_item=grammar, compact=True)

    # Edit the word lesson title and bump revision (Rule c).
    new_word = _word_item(title="電話をかける／出る", revision="r2")
    new_fp = material_review.item_fingerprint(new_word)
    _write_ns(teaching, "vocabulary_catalog", {"WORD_LESSONS": [new_word]}, compact=True)

    # Dry-run leaves files untouched.
    before_vp_bytes = (teaching / "varied_practice.json").read_bytes()
    dry = rebind.rebind_teaching(teaching, apply=False, repo_roots=set())
    assert dry["applied"] is False
    assert dry["counts"]["rebound_lessons"] == 1
    assert dry["counts"]["retirements_copied"] == 2
    assert dry["counts"]["revision_errors"] == 0
    assert (teaching / "varied_practice.json").read_bytes() == before_vp_bytes

    # Apply writes rebound varied_practice and context_choice, preserving compact formatting.
    applied = rebind.rebind_teaching(teaching, apply=True, repo_roots=set())
    assert applied["applied"] is True
    assert len(applied["written_files"]) == 2
    assert b"\n  " not in (teaching / "varied_practice.json").read_bytes()  # compact style preserved

    vp = _read_ns(teaching, "varied_practice")
    cc = _read_ns(teaching, "context_choice")
    for payload, ns_kind in ((vp, "vocab_usage"), (cc, "vocab_context_choice")):
        rec = payload["items"][old_word["id"]]
        assert rec["item_fingerprint"] == new_fp
        assert rec["item_revision"] == "r2"
        assert meta["word_fp"] in rec["history"]
        archived = rec["history"][meta["word_fp"]]
        assert archived["item_fingerprint"] == meta["word_fp"]
        assert archived["item_revision"] == "r1"
        assert "history" not in archived  # never nested
        assert archived["templates"][ns_kind] == rec["templates"][ns_kind]

    # Retirements stay on old_fp AND are copied to new_fp (including context_choice kinds).
    ret = vp["template_retirements"][old_word["id"]]
    assert ret[meta["word_fp"]] == {
        "vocab_usage": [meta["retired_word_sha"]],
        "vocab_context_choice": [meta["retired_cc_sha"]],
    }
    assert ret[new_fp] == ret[meta["word_fp"]]
    assert vp["coverage"]["archived_bindings"] == 1

    # Unedited grammar lesson stays completely untouched.
    assert vp["items"][grammar["id"]]["item_fingerprint"] == meta["gram_fp"]
    assert "history" not in vp["items"][grammar["id"]]

    # Runtime binding parity: BOTH old_word and new_word resolve cleanly!
    monkeypatch.setattr(learning_questions, "_PRACTICE", vp)
    monkeypatch.setattr(learning_questions, "_CONTEXT_CHOICE", cc)
    assert learning_questions._practice_binding(old_word)["item_revision"] == "r1"
    assert learning_questions._practice_binding(new_word)["item_revision"] == "r2"
    assert learning_questions._practice_binding(old_word, cc)["item_revision"] == "r1"
    assert learning_questions._practice_binding(new_word, cc)["item_revision"] == "r2"

    # Verify retired_practice_variants matches the retired sha under BOTH old_word and new_word!
    retired_tpl = {"prompt": "old", "answer": "a"}
    retired_sha = learning_questions.template_fingerprint(retired_tpl)
    vp["template_retirements"][old_word["id"]][meta["word_fp"]]["vocab_usage"].append(retired_sha)
    vp["template_retirements"][old_word["id"]][new_fp]["vocab_usage"].append(retired_sha)
    sample_templates = {"vocab_usage": [retired_tpl, vp["items"][old_word["id"]]["templates"]["vocab_usage"][0]]}
    assert learning_questions.retired_practice_variants(old_word, sample_templates) == {("vocab_usage", 0)}
    assert learning_questions.retired_practice_variants(new_word, sample_templates) == {("vocab_usage", 0)}


def test_rebind_refuses_unchanged_revision_unless_overridden(tmp_path):
    teaching = tmp_path / "teaching"
    old_word = _word_item(revision="r1")
    grammar = _grammar_item(revision="r1")
    _setup_teaching_dir(teaching, word_item=old_word, grammar_item=grammar)

    # Change title WITHOUT bumping revision.
    edited = _word_item(title="電話をかける／出る", revision="r1")
    _write_ns(teaching, "vocabulary_catalog", {"WORD_LESSONS": [edited]})

    dry = rebind.rebind_teaching(teaching, apply=False, repo_roots=set())
    assert dry["counts"]["revision_errors"] == 1

    with pytest.raises(rebind.RebindError, match="revision did not change"):
        rebind.rebind_teaching(teaching, apply=True, repo_roots=set())

    ok = rebind.rebind_teaching(teaching, apply=True, allow_unchanged_revision=True, repo_roots=set())
    assert ok["applied"] is True and ok["counts"]["rebound_lessons"] == 1


def test_rebind_reports_learning_material_review_references_and_applies_overlay(tmp_path):
    teaching = tmp_path / "teaching"
    old_word = _word_item(revision="r1")
    grammar = _grammar_item(revision="r1")
    meta = _setup_teaching_dir(teaching, word_item=old_word, grammar_item=grammar)

    review = {
        "revision": "rev-1",
        "items": {
            old_word["id"]: {
                "before_sha256": meta["word_fp"],
                "after_sha256": "c" * 64,
                "input_sha256s": [meta["word_fp"]],
                "original_fields": {"meaning": "打电话"},
                "replacement_fields": {"meaning": "打电话（修）"},
            }
        },
        "lesson_presentations": {
            "items": {
                old_word["id"]: {
                    "input_sha256s": [material_review.presentation_fingerprint(old_word)],
                    "after_sha256": "d" * 64,
                    "replacement_fields": {},
                }
            }
        },
        "target_fingerprints": {
            old_word["id"]: [meta["word_fp"]],
        },
    }

    edited = _word_item(title="電話をかける／出る", revision="r2")
    _write_ns(teaching, "vocabulary_catalog", {"WORD_LESSONS": [edited]})

    report = rebind.rebind_teaching(teaching, review=review, apply=False, repo_roots=set())
    sections = {w["section"] for w in report["review_warnings"]}
    assert sections == {"items", "lesson_presentations", "target_fingerprints"}
    assert all(w["still_matches"] is False for w in report["review_warnings"])


def test_rebind_supports_before_from_split_dir_and_sqlite_and_lesson_filter(tmp_path):
    before_dir = tmp_path / "before_flat"
    after_dir = tmp_path / "after_flat"
    old_word = _word_item(revision="r1")
    old_gram = _grammar_item(revision="r1")
    _setup_teaching_dir(before_dir, word_item=old_word, grammar_item=old_gram)
    _setup_teaching_dir(after_dir, word_item=old_word, grammar_item=old_gram)

    # Split before_dir's vocabulary_catalog into a split source tree AND build a sqlite pack from before_dir.
    split_before = tmp_path / "before_split"
    splitter.split_document((before_dir / "vocabulary_catalog.json").read_bytes(), split_before / "vocabulary_catalog")
    splitter.split_document((before_dir / "grammar_curriculum.json").read_bytes(), split_before / "grammar_curriculum")
    sqlite_before = tmp_path / "teaching_content.sqlite3"
    pack_builder.build(before_dir, sqlite_before, profile="demo", layout="legacy")

    # Edit BOTH lessons in after_dir.
    new_word = _word_item(title="電話をかける／出る", revision="r2")
    new_gram = _grammar_item(rule="尝试做某事（改）", revision="r2")
    _write_ns(after_dir, "vocabulary_catalog", {"WORD_LESSONS": [new_word]})
    _write_ns(after_dir, "grammar_curriculum", {"_ITEMS": [new_gram]})

    # --before as split dir, filtering to only the word lesson.
    report_split = rebind.rebind_teaching(
        after_dir, before=split_before, lesson_ids=[old_word["id"]], apply=False, repo_roots=set()
    )
    assert [r["lesson_id"] for r in report_split["rebound"]] == [old_word["id"]]
    assert report_split["other_drifted_lessons"] == [old_gram["id"]]

    # --before as sqlite pack, rebinding all drifted lessons.
    report_sql = rebind.rebind_teaching(after_dir, before=sqlite_before, apply=True, repo_roots=set())
    assert {r["lesson_id"] for r in report_sql["rebound"]} == {old_word["id"], old_gram["id"]}

    # Reverting word lesson back to r1 pops r1 from history cleanly without losing templates.
    _write_ns(after_dir, "vocabulary_catalog", {"WORD_LESSONS": [old_word]})
    reverted = rebind.rebind_teaching(after_dir, apply=True, repo_roots=set())
    assert reverted["rebound"][0]["returned_from_history"] == ["varied_practice", "context_choice"]
    vp = _read_ns(after_dir, "varied_practice")
    rec = vp["items"][old_word["id"]]
    assert rec["item_fingerprint"] == material_review.item_fingerprint(old_word)
    assert material_review.item_fingerprint(new_word) in rec["history"]
    assert material_review.item_fingerprint(old_word) not in rec["history"]


def test_rebind_refuses_repository_write_without_allow_repository(tmp_path):
    teaching = tmp_path / "repo" / "teaching"
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    old_word = _word_item(revision="r1")
    _setup_teaching_dir(teaching, word_item=old_word, grammar_item=_grammar_item())
    with pytest.raises(rebind.RebindError, match="Refusing to write inside repository"):
        rebind.rebind_teaching(teaching, apply=True, repo_roots=set())

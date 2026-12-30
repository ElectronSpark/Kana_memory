"""Cross-namespace checks on verified teaching databases. Never consult a learner's library."""
from __future__ import annotations

from collections.abc import Mapping
import json
import re

from . import bridge_contract, content_pack as pack
from .answer_policy import overlay
from .reading_binding import _KANJI, binding_issues

_COURSES = {
    "learning_content": ("_WORDS", "_GRAMMAR"),
    "vocabulary_catalog": ("WORD_LESSONS",),
    "grammar_curriculum": ("_ITEMS",),
    "exam_grammar_curriculum": ("_ITEMS",),
    "usage_grammar_curriculum": ("_ITEMS",),
    "pronunciation_curriculum": ("_ITEMS",),
}
_SOURCES = ("varied_practice", "context_choice", "grammar_transfer")
_JAPANESE = re.compile(r"[ぁ-ゖァ-ヺ]")


class _Reader:
    """At most one lesson's question shards in memory. Legacy namespaces are whole."""
    def __init__(self, db, manifests):
        self.db = db
        self.shards = {}
        self.whole = {}
        names = set(_COURSES) | set(_SOURCES) | {
            "question_dependencies", "question_readings", "answer_overlay", "bridge_v1"}
        if manifests is None:
            for name, raw in db.execute("SELECT name,payload_json FROM namespace"):
                if name in names:
                    self.whole[name] = pack.decode_value(json.loads(raw))
        else:
            for name in names.intersection(manifests):
                layout, _, table, ids = manifests[name]
                if layout == pack.WHOLE:
                    self.whole[name] = self.read(name, pack.WHOLE_KEY)
                else:
                    self.shards[name] = (table, ids)

    def read(self, name, key):
        raw, sha, size = self.db.execute(
            "SELECT payload,sha256,size FROM shard WHERE namespace=? AND shard_key=?", (name, key)).fetchone()
        return pack._decode_payload(raw, sha, size)

    def section(self, name, key, *, item=False):
        if name in self.shards:
            token = (pack.ITEM_PREFIX if item else pack.TOP_PREFIX) + key
            return self.read(name, token) if token in self.shards[name][0] else {}
        value = self.whole.get(name, {})
        if item:
            value = value.get("items", {})
        return value.get(key, {}) if isinstance(value, Mapping) else {}

    def ids(self, name):
        if name in self.shards:
            return self.shards[name][1]
        entries = self.whole.get(name, {}).get("items", {})
        return entries if isinstance(entries, Mapping) else ()


def _catalogue(reader):
    return {row["id"]: row for name, fields in _COURSES.items() for field in fields
            for row in reader.section(name, field) if isinstance(row, dict) and "id" in row}


def _require(cid, kind, sha, field, ref, catalogue, complete, report):
    if not isinstance(ref, str) or not ref:
        raise pack.ContentPackError(f"{cid}/{kind}/{sha} invalid {field} reference")
    if ref.startswith(("word:", "grammar:", "pronunciation:")):
        if field == "kana":
            raise pack.ContentPackError(f"{cid}/{kind}/{sha} conflicting kana: {ref}")
        if ref == cid or (field == "words" and not ref.startswith("word:")) or (
                field == "grammar" and ref.startswith("word:")):
            raise pack.ContentPackError(f"{cid}/{kind}/{sha} conflicting {field}: {ref}")
        if ref not in catalogue:
            if complete:
                raise pack.ContentPackError(f"{cid}/{kind}/{sha} missing {field}: {ref}")
            report("external", field, ref)
    elif field in ("words", "grammar"):
        raise pack.ContentPackError(f"{cid}/{kind}/{sha} invalid {field}: {ref}")
    elif field != "kana":
        report("unknown_namespace", field, ref)


def _check_readings(raw, record, key, report):
    if record is not None:
        issues = binding_issues(record, raw)
        if issues:
            raise pack.ContentPackError(f"{key} invalid question_readings: {', '.join(issues)}")
        if raw.get("input_mode") == "choice" and isinstance(raw.get("choices"), list):
            if set(record.get("options", {})).difference(raw["choices"]):
                raise pack.ContentPackError(f"{key} reading option not in choices")
    prompt = raw.get("prompt")
    if not isinstance(prompt, str) or not _JAPANESE.search(prompt) or not _KANJI.search(prompt):
        return
    # Coverage is advisory. Deliberate masking and other ruby sources are not errors.
    spans = (record or {}).get("fields", {}).get("prompt", ())
    marked = {n for a, b, *_ in spans for n in range(a, b)}
    targets = (raw.get("practice") or {}).get("target_spans", [])
    for target in targets:
        a, b = target.get("start"), target.get("end")
        if type(a) is int and type(b) is int and 0 <= a < b <= len(prompt):
            if target.get("quote") == prompt[a:b]:
                marked.update(range(a, b))
    missing = [m.start() for m in _KANJI.finditer(prompt) if m.start() not in marked]
    if missing:
        report("missing_reading" if not record else "partial_reading", "prompt", str(missing))


def _check_omissions(cid, item, retired, deps, catalogue):
    for sha, context in item.get("contexts", {}).items():
        if not isinstance(context, Mapping) or "omit_auto_glosses" not in context:
            continue
        stopped = retired.get(item.get("item_fingerprint"), {})
        matched = [(kind, raw) for kind, group in item.get("templates", {}).items()
                   if sha in stopped.get(kind, ()) for raw in group
                   if bridge_contract.digest(bridge_contract.canonical(raw)) == sha]
        rows = context["omit_auto_glosses"]
        message = f"{cid}/{sha} invalid retired omit_auto_glosses"
        if len(matched) != 1 or not isinstance(rows, list) or not 1 <= len(rows) <= 40:
            raise pack.ContentPackError(message)
        kind, raw = matched[0]
        prompt = raw.get("prompt", "")
        practice = raw.get("practice") or {}
        refs = set(practice.get("background_ids", ())) | set(deps.get(kind, {}).get(sha, {}).get("words", ()))
        for row in rows:
            if not isinstance(row, list) or len(row) != 4:
                raise pack.ContentPackError(message)
            ref, a, b, quote = row
            if (not isinstance(ref, str) or not ref.startswith("word:") or ref not in refs or ref == cid
                    or type(a) is not int or type(b) is not int or not 0 <= a < b <= len(prompt)
                    or not isinstance(quote, str) or prompt[a:b] != quote or catalogue.get(ref, {}).get("title") != quote
                    or any(t["start"] < b and a < t["end"] for t in practice.get("target_spans", ()))):
                raise pack.ContentPackError(message)


def check_lesson(cid, sources, retired, reads, deps, answers, catalogue, *, complete, review):
    """Check stored source templates. Derived listening tasks inherit their written source."""
    seen = set()
    for origin, item in sources:
        _check_omissions(cid, item, retired, deps, catalogue)
        for old in item.get("history", {}).values():
            _check_omissions(cid, old, retired, deps, catalogue)
        stopped = retired.get(item.get("item_fingerprint"), {})
        for kind, templates in item.get("templates", {}).items():
            for raw in templates:
                if not isinstance(raw, Mapping):
                    continue
                sha = bridge_contract.digest(bridge_contract.canonical(raw))
                if (kind, sha) in seen or sha in stopped.get(kind, ()):
                    continue
                seen.add((kind, sha))
                key = f"{cid}/{kind}/{sha}"

                def report(reason, field, detail):
                    if review is not None:
                        review.append(dict(source=origin, target=cid, kind=kind, fingerprint=sha,
                                           reason=reason, field=field, detail=detail))

                if raw.get("target_id", cid) != cid:
                    raise pack.ContentPackError(f"{key} conflicting template target")
                record = reads.get(kind, {}).get(sha)
                if record and complete:
                    for ref in record.get("ids", ()):
                        if ref.startswith(("word:", "grammar:")) and ref not in catalogue:
                            report("reading_id_outside_catalogue", "ids", ref)
                if record is not None or review is not None:
                    _check_readings(raw, record, key, report)
                policy = answers.get(kind, {}).get(sha, {})
                if policy.get("accepted_unscored"):
                    lesson = catalogue.get(cid, {})
                    question = dict(raw, kind=kind, family=lesson.get("family", cid.partition(":")[0]),
                                    domain=lesson.get("domain"))
                    from .answer_policy.source import credit_issues
                    problems = credit_issues(question, overlay.validate_row(policy), item=lesson)
                    if problems:
                        raise pack.ContentPackError(f"{key} {problems[0]}")
                side = deps.get(kind, {}).get(sha, {})
                practice = (raw.get("practice") or {}).get("background_ids", ())
                if not isinstance(practice, (tuple, list)):
                    raise pack.ContentPackError(f"{key} invalid background_ids")
                for field, refs in (("background_ids", practice), ("words", side.get("words", ())),
                                    ("grammar", side.get("grammar", ())), ("kana", side.get("kana", ()))):
                    if not isinstance(refs, (list, tuple)):
                        raise pack.ContentPackError(f"{key} invalid {field}")
                    for ref in refs:
                        _require(cid, kind, sha, field, ref, catalogue, complete, report)
    return seen


def inspect(db, manifests, *, complete, review=None):
    """Called inside the deep validation transaction, including incremental builds."""
    reader = _Reader(db, manifests)
    catalogue = _catalogue(reader)
    retired = reader.section("varied_practice", "template_retirements")
    ids = set(catalogue)
    for name in (*_SOURCES, "bridge_v1", "question_dependencies", "question_readings", "answer_overlay"):
        ids.update(reader.ids(name))
    for cid in sorted(ids):
        lesson = catalogue.get(cid, {})
        sources = [(name, reader.section(name, cid, item=True)) for name in _SOURCES]
        sources.append(("curriculum", {"templates": lesson.get("question_templates", {}),
                                       "item_fingerprint": sources[0][1].get("item_fingerprint")}))
        reads, deps, answers = (reader.section(name, cid, item=True) for name in
                                ("question_readings", "question_dependencies", "answer_overlay"))
        seen = check_lesson(cid, sources, retired.get(cid, {}), reads, deps, answers, catalogue,
                            complete=complete, review=review)
        for row in reader.section("bridge_v1", cid, item=True).get("listening", ()):
            for ref in row.get("background", ()):
                _require(cid, "listening", row.get("id"), "background", ref, catalogue, complete, lambda *_: None)
        if not (answers or reads or deps):
            continue
        historical = {(k, h) for entry in retired.get(cid, {}).values() for k, hashes in entry.items() for h in hashes}
        bound = seen | historical
        if complete:
            for kind, entries in answers.items():
                for sha, row in entries.items():
                    if row.get("accepted_unscored") and (kind, sha) not in bound:
                        raise pack.ContentPackError(f"{cid}/{kind}/{sha} unbound accepted_unscored")
        for name, table in (("question_readings", reads), ("question_dependencies", deps)):
            for kind, entries in table.items():
                for sha, row in entries.items():
                    if (kind, sha) in bound:
                        continue
                    if name == "question_dependencies" and kind in {
                            "vocab_reading_choice", "vocab_audio_word", "vocab_audio_meaning"}:
                        # Generated at selection. No stored prompt to match against.
                        for field in ("words", "grammar", "kana"):
                            for ref in row.get(field, ()):
                                _require(cid, kind, sha, field, ref, catalogue, complete, lambda *_: None)
                    elif review is not None:
                        review.append(dict(source=name, target=cid, kind=kind, fingerprint=sha,
                                           reason="unmatched_source", field="", detail=""))

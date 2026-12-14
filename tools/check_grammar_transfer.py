"""Check reviewed transfer forms against one isolated teaching database.

Run python -m tools.check_grammar_transfer --content-root DIR [--candidate FILE].
The count is an upper bound with all ordinary prerequisites met. Unknown
surfaces, retired slots and multiple spellings of one word cannot fill it.
No learner database is read. Exit 1 for an unusable binding or a thin group.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile


def audit(document):
    from kanamemory import grammar_transfer as transfer, learning_questions as questions
    from kanamemory.learning_content import get_learning_item
    from kanamemory.learning_practice_policy import question_scaffold
    from kanamemory.material_review import item_fingerprint

    entries = transfer.validate_namespace(document)["items"]
    groups = {}
    problems = []
    bindings = forms = 0
    for cid, entry in entries.items():
        item = get_learning_item(cid)
        bound = bool(item and item.get("family") == "grammar" and not item.get("ai_generated")
                     and item_fingerprint(item) == entry["item_fingerprint"])
        table = (questions.practice_templates(item) or {}) if bound else {}
        retired = questions.retired_practice_variants(item, table) if bound else set()
        for kind, rows in entry["templates"].items():
            active = {questions.template_fingerprint(t): (i, t)
                      for i, t in enumerate(table.get(kind, ())) if (kind, i) not in retired}
            for digest, row in rows.items():
                bindings += 1
                word = row["word"]
                info = dict(content_id=cid, kind=kind, sha256=digest, word=word)
                for error in set(row["errors"].values()):
                    groups.setdefault((cid, row["rule"], error), set())
                if digest not in active:
                    problems.append(dict(info, issue="missing_or_retired_template" if bound else "lesson_mismatch"))
                    continue
                index, raw = active[digest]
                info["variant"] = index
                required = questions.template_requires(item, kind, raw) or set()
                oov = sorted(x.removeprefix(questions.OOV_TOKEN_PREFIX) for x in required
                             if x.startswith(questions.OOV_TOKEN_PREFIX))
                if oov:
                    problems.append(dict(info, issue="unresolved_vocabulary", surfaces=oov))
                    continue
                target = get_learning_item(word)
                if (not target or target.get("family") != "word" or word not in required
                        or "understanding" not in target["abilities"]
                        or ("reading" not in target["abilities"] and not transfer.kana_listening_identity(target))):
                    problems.append(dict(info, issue="unavailable_word_evidence"))
                    continue
                question = questions.build_learning_question(item, kind, variant=index, templates=table)
                source = question.get("practice_source") or {}
                if (source.get("template_sha256") != digest or question["ability"] != "application"
                        or question_scaffold(question) != "retrieval"
                        or questions.grade_learning_answer(question, question["answer"])["status"] != "correct"):
                    problems.append(dict(info, issue="unconfirmed_task"))
                    continue
                for text, error in row["errors"].items():
                    if questions.grade_learning_answer(question, text)["status"] != "incorrect":
                        problems.append(dict(info, issue="not_incorrect", form=text))
                        continue
                    groups[cid, row["rule"], error].add(word)
                    forms += 1
    counts = [dict(content_id=cid, rule=rule, error=error, distinct_words=len(words))
              for (cid, rule, error), words in sorted(groups.items())]
    thin = sum(row["distinct_words"] < 3 for row in counts)
    return dict(lessons=len(entries), templates=bindings, usable_forms=forms, groups=counts,
                thin_groups=thin, problems=problems, passed=bool(counts) and not problems and not thin)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--content-root", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, help="optional grammar_transfer v1 JSON")
    args = parser.parse_args()
    root = args.content_root.resolve()
    db = root / "teaching_content.sqlite3"
    if not db.is_file():
        parser.error("No teaching_content.sqlite3 in the selected content root")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src"))
    with tempfile.TemporaryDirectory() as empty:
        os.environ["KANAMEMORY_TEACHING_PACK"] = str(db)
        os.environ["KANAMEMORY_LIBRARY_ROOT"] = empty
        from kanamemory import content_pack, grammar_transfer
        with content_pack.bundled_resources(root), content_pack.shard_reads():
            try:
                document = (json.loads(args.candidate.read_text(encoding="utf-8-sig")) if args.candidate
                            else content_pack.load_core_namespace(grammar_transfer.NAMESPACE, {}))
                report = audit(document)
            except (ValueError, OSError) as error:
                parser.error(str(error))
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

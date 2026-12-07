"""Public corpus collection must never introduce hidden/transformed text."""
from sentence_annotation_corpus import public_prompt_parts


def test_collector_uses_only_public_prompt_and_skips_audio_and_answers():
    question = {"kind": "grammar_meaning", "prompt": "私は学生です。",
                "answer": "秘密の答え", "audio_text": "隠れた音声", "feedback": "非公開の解説"}
    assert public_prompt_parts(question) == ("私は学生です。",)
    for field in ("audio_only", "requires_audio", "has_hidden_transcript"):
        assert public_prompt_parts({**question, field: True}) == ()
    assert public_prompt_parts({**question, "prompt_visible": False}) == ()
    assert public_prompt_parts({**question, "kind": "listening_comprehension"}) == ()


def test_collector_separates_chinese_instructions_and_preserves_exact_japanese():
    assert public_prompt_parts({"kind": "grammar_cloze",
        "prompt": "变化已发生，状态仍持续：窓が（　）。"}) == ("窓が（　）。",)
    assert public_prompt_parts({"kind": "grammar_reorder", "prompt": "我是学生。"}) == ()
    assert public_prompt_parts({"kind": "grammar_meaning", "prompt": "　私は\n学生です。 "}) == ("　私は\n学生です。 ",)


def test_reading_prompt_can_be_precomputed_but_collecting_is_not_display_permission():
    assert public_prompt_parts({"kind": "vocab_reading", "prompt": "手紙", "answer": "てがみ"}) == ("手紙",)
    assert public_prompt_parts({"kind": "pronunciation_rule", "prompt": "橋",
        "text_roles": {"prompt": "ui", "answer": "study"}}) == ()


def test_lesson_text_records_fast_path_matches_build_learning_question():
    from kanamemory import content_pack
    from kanamemory.learning_content import learning_items
    from kanamemory.learning_questions import (
        DERIVED_KINDS, build_learning_question, practice_templates, question_kinds,
    )
    from sentence_annotation_corpus import lesson_text_records

    with content_pack.shard_reads():
        all_items = learning_items()
        sample = []
        seen_families = {}
        for item in all_items:
            bucket = (item.get("family"), item.get("domain"))
            if seen_families.get(bucket, 0) < 4:
                sample.append(item)
                seen_families[bucket] = seen_families.get(bucket, 0) + 1
            if len(sample) >= 16:
                break
        actual = list(lesson_text_records(sample))
        expected = []
        for item in sample:
            identity = item["id"]
            instruction = item.get("instruction", {})
            example = instruction.get("example")
            if isinstance(example, str) and example.strip():
                expected.append((example, {"category": "instruction_example", "id": identity}))
            for origin, examples in (("item_examples", item.get("examples", [])),
                                     ("instruction_examples", instruction.get("examples", [])),
                                     ("instruction_audio_examples", instruction.get("audio_examples", []))):
                for index, row in enumerate(examples):
                    if not isinstance(row, dict) or row.get("text_role", "study") != "study":
                        continue
                    text = row.get("text")
                    if isinstance(text, str) and text.strip():
                        expected.append((text, {"category": origin, "id": identity, "index": index}))
            if item.get("instruction_status") == "instruction_missing":
                continue
            templates = practice_templates(item)
            for kind in question_kinds(item):
                if kind in DERIVED_KINDS:
                    continue
                count = len(templates[kind]) if templates is not None else 2
                for variant in range(count):
                    q = build_learning_question(item, kind, variant=variant)
                    for text in public_prompt_parts(q):
                        expected.append((text, {"category": "public_question_prompt", "id": identity,
                                                "question_kind": kind, "variant": variant}))
        assert actual == expected

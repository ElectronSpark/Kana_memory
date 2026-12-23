"""Sound-first lessons. Exercise the installed pack when one is available."""
from collections import Counter
from datetime import timedelta

import pytest

from kanamemory import learning_questions as questions, sound_lessons
from kanamemory.learning_content import get_learning_item, learning_item_views
from kanamemory.learning_practice_policy import select_practice_plan
from kanamemory.pronunciation_curriculum import SOUND_LESSONS
from support import course_support
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.learning_fixtures import learning_app  # noqa: F401
from support.native_answer_screen import native_course_screen  # noqa: F401

installed = pytest.mark.skipif(not SOUND_LESSONS, reason="requires sound lessons in the core pack")
LISTEN = sound_lessons.LISTEN


@pytest.fixture
def app(learning_app):
    return learning_app


def test_written_questions_still_cannot_supply_a_voice():
    from kanamemory.question_kinds.pronunciation import finish
    result = {"kind": "pronunciation_rule"}
    finish(result, {"text_roles": {"prompt": "study", "answer": "study"}, "audio_text": "きって"}, {})
    assert not result["requires_audio"] and not result["audio_text"]
    with pytest.raises(ValueError):
        finish({"kind": LISTEN}, {}, {})


def test_existing_mute_or_no_rules_is_respected():
    def saved(*kinds):
        return questions.stored_enabled_kinds({"enabled": list(kinds), questions.SOUND_PREFERENCE_VERSION: 3})
    assert LISTEN not in saved("pronunciation_application")
    assert LISTEN not in saved("vocab_audio_word")
    assert LISTEN in saved("pronunciation_application", "vocab_audio_word")
    assert LISTEN not in questions.audio_ready_kinds(questions.DEFAULT_KINDS, False)
    assert LISTEN in questions.audio_ready_kinds(questions.DEFAULT_KINDS, True)


@installed
def test_sound_program_is_bound_and_old_slots_are_reconstructible():
    assert Counter(s["mode"] for s in SOUND_LESSONS.values()) == {
        "demo": 9, "practice": 9, "context": 19, "optional": 13}
    catalogue = {x["id"]: x for x in learning_item_views()}
    for cid, row in SOUND_LESSONS.items():
        item = get_learning_item(cid)
        assert sound_lessons.lesson(item) == row
        assert sound_lessons.lesson(dict(item, revision="unrelated")) is None
        if row["mode"] == "optional":
            assert item["optional"]  # Older packs also put two context lessons in the optional supplement.
        if row["mode"] == "context":
            assert row["links"]
            for key in row["links"]:
                assert row in sound_lessons.linked(catalogue[key])
        if row["mode"] != "practice":
            assert item["abilities"] == []
            assert not questions.question_kinds(item)
            continue
        table = questions.practice_templates(item)
        retired = questions.retired_practice_variants(item, table)
        for kind, hashes in row["original"].items():
            assert all((kind, j) in retired for j in range(len(hashes)))
            assert questions.build_learning_question(item, kind, variant=0)["answer"] == table[kind][0]["answer"]
        for kind, variants in table.items():
            for j, raw in enumerate(variants):
                if (kind, j) in retired:
                    continue
                q = questions.build_learning_question(item, kind, variant=j)
                assert len(q["choices"]) == 2 and max(map(len, q["choices"])) <= 12
                assert bool(q["audio_text"]) == bool(q["requires_audio"]) == (kind == LISTEN)
                if kind == LISTEN:
                    assert q["audio_text"] == q["answer"]
                    assert all(c not in q["task"] + q["prompt"] for c in q["choices"])
                for c in q["choices"]:
                    verdict = questions.grade_learning_answer(q, c)
                    assert verdict["correct"] == (c == q["answer"])
        for audio in (True, False):
            enabled = questions.audio_ready_kinds(questions.DEFAULT_KINDS, audio)
            plan = select_practice_plan(item, "application", enabled, {"non_typing_only": True}, [])
            assert plan["kind"] == (LISTEN if audio else "pronunciation_application")
            assert (plan["kind"], plan["variant"]) not in retired


@installed
def test_hear_before_seeing_options(app, native_course_screen, monkeypatch):
    course_support.disable_prompt_autoplay(monkeypatch)
    item = get_learning_item("pronunciation:coronal_contrasts")
    q = questions.build_learning_question(item, LISTEN, variant=0)
    learning = app.learning_store
    start = app._test_clock[0] - timedelta(days=2)
    learning.enroll(item, now=start)
    learning.acknowledge_prerequisites(item["id"], now=start)
    learning.advance_instruction(item["id"], "intro_done", now=start)
    learning.advance_instruction(item["id"], "guide_correct", now=start)
    learning.append_questions(q, now=start + timedelta(days=1))
    app.show_learning_question({"question": learning.get_question(q["id"]), "draft": {}})
    port = native_course_screen

    def labels():
        port.bridge.refresh()
        return {n.get("text") for n in port.controls()}

    assert not set(q["choices"]) & labels()
    port.press("播放题目")
    assert course_support.audio_heard(app)
    assert set(q["choices"]) <= labels()
    port.press(q["answer"])
    assert app.page == "learning_feedback"

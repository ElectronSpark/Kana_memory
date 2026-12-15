"""Question bank list, detail and filtering share the effective inventory."""
from __future__ import annotations

import asyncio
from threading import Event, get_ident
from types import SimpleNamespace

import pytest

from kanamemory import browse_bank_runtime, content_caches, learning_questions as questions
from kanamemory import word_sound_questions
from kanamemory.browse_bank.service import QuestionBankQuestionUnavailable, QuestionBankService
from kanamemory.material_review import item_fingerprint
from support.demo_runtime import demo_if_unbundled  # noqa: F401


def _word(content_id, title, **extra):
    return {
        "id": content_id, "title": title, "family": "word", "revision": "1",
        "reading": "いぬ", "meaning": "狗", "abilities": ["understanding"],
        "instruction": {"rule": "犬", "example": "犬"},
        **extra,
    }


def _choice(prompt):
    return {"prompt": prompt, "answer": "狗", "choices": ["狗", "兔"], "feedback": "犬"}


def _lesson(content_id, title, *prompts):
    return _word(content_id, title, question_templates={"vocab_meaning": [_choice(p) for p in prompts]})


@pytest.mark.parametrize("size", [0, 1, 2, 3, 4, 6, 7, 9, 12, 20])
def test_reading_inventory_skips_ranking_but_counts_exact_rotations(monkeypatch, size):
    sound = word_sound_questions
    target = _word("word:test:dog", "犬", abilities=["reading"], question_templates={})
    others = [_word(f"other:{i}", str(i), reading="ね" + chr(0x3042 + i)) for i in range(size)]
    pool = sound.word_pool([target, *others, *others, _word("same", "狗")])
    monkeypatch.setattr(sound, "near_miss_readings", lambda text: [])
    sound._reading_options_of.cache_clear()
    expected = len(sound.reading_choice_templates(target, pool))
    monkeypatch.setattr(sound, "_sound_rows", lambda *_: pytest.fail("unexpected catalogue ranking"))
    assert sound.reading_choice_template_count(target, pool) == expected
    sound._reading_options_of.cache_clear()


def test_reading_count_respects_ambiguous_spelling_and_old_overrides(monkeypatch):
    sound = word_sound_questions
    kind = questions.READING_CHOICE_KIND
    item = _word("word:dog", "犬", abilities=["reading"], question_templates={})
    pool = sound.word_pool([item, _word("alt", "犬", reading="けん"),
                            _word("sword", "剣", reading="けん"), _word("cat", "猫", reading="ねこ")])
    raw = sound.reading_choice_templates(item, pool)
    expected = sum(not sound.ambiguous_sound_choices(kind, row, pool) for row in raw)
    assert sound.reading_choice_template_count(item, pool) == expected
    monkeypatch.setattr(questions, "_word_pool", lambda: pool)
    entry = {"history": {"old": {"templates": {kind: []}}}}
    monkeypatch.setattr(questions, "_PRACTICE", {"schema_version": 1, "items": {item["id"]: entry}})
    monkeypatch.setattr(sound, "reading_choice_template_count", lambda *_: pytest.fail("history skipped"))
    assert questions.active_practice_counts(item, kind=kind).get(kind, 0) == expected


def test_inventory_reuses_counts_across_filter_and_page_changes(monkeypatch):
    past = [_lesson("local:dog-1", "犬", "犬"), _lesson("local:dog-2", "子犬", "子犬", "犬")]
    bank = QuestionBankService(items_provider=lambda: past)
    calls = []
    count = questions.active_practice_counts

    def counted(item, *, kind=None):
        calls.append(item["id"])
        return count(item, kind=kind)

    def full_table_forbidden(_item):
        raise AssertionError("a lesson list constructed a complete question table")

    monkeypatch.setattr(questions, "active_practice_counts", counted)
    monkeypatch.setattr(questions, "_built_templates", full_table_forbidden)
    label = questions.KIND_LABELS["vocab_meaning"]
    first = bank.list_lessons(selected_kind=label, limit=1)
    assert first.matched_ids == ("local:dog-1", "local:dog-2")
    assert first.rows[0].content_id == "local:dog-1"
    assert first.has_next
    second = bank.list_lessons(selected_kind=label, limit=1, offset=1)
    assert second.rows[0].content_id == "local:dog-2"
    assert len(calls) == 2
    bank.list_lessons(selected_kind=label, query="子犬")
    assert len(calls) == 2

    # A personal edit can preserve the content ID and the source revision.
    past[1]["question_templates"]["vocab_meaning"].clear()
    assert bank.list_lessons(selected_kind=label).matched_ids == ("local:dog-1",)
    assert calls == ["local:dog-1", "local:dog-2", "local:dog-2"]
    content_caches.clear_all()
    assert bank.list_lessons(selected_kind=label).matched_ids == ("local:dog-1",)
    assert len(calls) == 5


@pytest.mark.usefixtures("demo_if_unbundled")
def test_legacy_no_table_falls_back_but_retired_template_stays_retired(monkeypatch):
    legacy = _word("local:dog-legacy", "犬", dictionary_only=True)
    retired = _lesson("local:dog-retired", "犬", "犬")
    raw = retired["question_templates"]["vocab_meaning"][0]
    monkeypatch.setattr(questions, "_PRACTICE", {
        "template_retirements": {
            retired["id"]: {item_fingerprint(retired): {"vocab_meaning": [questions.template_fingerprint(raw)]}}
        }
    })
    bank = QuestionBankService(items_provider=lambda: [legacy, retired])
    label = questions.KIND_LABELS["vocab_meaning"]
    assert bank.list_lessons(selected_kind=label).matched_ids == (legacy["id"],)
    _, entries = bank.list_item_questions(legacy["id"], selected_kind=label)
    assert len(entries) == 1
    assert bank.question_detail(legacy["id"], entries, 0).answer_text == "狗"
    assert bank.lesson_question_count(retired) == 0
    assert bank.list_item_questions(retired["id"])[1] == ()


def test_inventory_and_details_exclude_incompatible_kinds_and_incomplete_instruction():
    kana_word = _word("local:kana-bank", "いぬ", abilities=["understanding", "reading"], question_templates={
        "vocab_meaning": [_choice("いぬ")],
        "grammar_meaning": [_choice("いぬです")],
        "vocab_reading": [{"prompt": "いぬ", "answer": "いぬ", "feedback": "犬", "input_mode": "text"}],
    })
    incomplete = _lesson("local:incomplete-bank", "成犬", "成犬")
    incomplete["instruction_status"] = "instruction_missing"
    bank = QuestionBankService(items_provider=lambda: [kana_word, incomplete])
    assert [row.question_count for row in bank.list_lessons().rows] == [1, 0]
    for kind in ("grammar_meaning", "vocab_reading"):
        assert not bank.list_lessons(selected_kind=questions.KIND_LABELS[kind]).rows
    _, entries = bank.list_item_questions(kana_word["id"])
    assert [(entry["kind"], entry["variant"]) for entry in entries] == [("vocab_meaning", 0)]
    assert bank.question_detail(kana_word["id"], entries, 0).prompt_text == "いぬ"
    missing_model, missing_entries = bank.list_item_questions(incomplete["id"])
    assert missing_model.empty_text == "本课暂无可浏览的题目。"
    assert missing_entries == ()
    # Losing the lesson's teaching material vetoes even an unchanged template.
    kana_word["instruction_status"] = "instruction_missing"
    with pytest.raises(QuestionBankQuestionUnavailable, match="重新选择"):
        bank.question_detail(kana_word["id"], entries, 0)
    kana_word.pop("instruction_status")
    kana_word["family"] = "grammar"
    with pytest.raises(QuestionBankQuestionUnavailable, match="重新选择"):
        bank.question_detail(kana_word["id"], entries, 0)


@pytest.mark.usefixtures("demo_if_unbundled")
def test_bank_edits_and_replacement_do_not_reinterpret_a_listed_slot_or_a_saved_attempt(tmp_path):
    from kanamemory.domain import StudyStore
    from kanamemory.learning_practice_policy import practice_candidates
    from kanamemory.learning_store import LearningStore
    from kanamemory.personal_question import bundle, scope
    from support.learning_store_fixtures import START, ready

    initial = _lesson("local:bank-replaced", "犬", "第一道犬题", "第二道犬题")
    cid = initial["id"]
    catalogue = [initial]
    bank = QuestionBankService(items_provider=lambda: catalogue)
    _, initial_entries = bank.list_item_questions(cid)
    question = questions.build_learning_question(initial, "vocab_meaning", variant=1)
    with StudyStore(tmp_path / "bank-replaced", time_zone="UTC") as store:
        learning = LearningStore(store)
        learning.enroll(initial, now=START)
        ready(learning, cid, START)
        learning.append_questions(question, now=START)
        learning.save_draft(question["id"], {"answer": "狗", "presented": True})
        store.set_setting("learning_preferences_v1", {"enabled": []})
        saved = learning.get_question(question["id"])
        before = store.read_revision()

        enabled = questions.stored_enabled_kinds(store.get_setting("learning_preferences_v1", {}))
        assert list(practice_candidates(initial, enabled)) == []
        assert learning.current(enabled, now=START)["type"] == "disabled"
        assert bank.list_lessons().rows[0].question_count == 2
        assert bank.question_detail(cid, initial_entries, 1).prompt_text == "第二道犬题"

        first_question = questions.build_learning_question(initial, "vocab_meaning", variant=0)
        edited_bundle = {**bundle(first_question), "prompt": "个人改过的第一题"}
        personal = {**initial, "personal_question_versions": [{
            "row": {"id": first_question["id"], "question_scope": scope(first_question), "question_bundle": edited_bundle},
            "event": {"id": "edited", "generation": 1}, "pending": False,
        }]}
        catalogue[:] = [personal]
        with pytest.raises(QuestionBankQuestionUnavailable, match="重新选择"):
            bank.question_detail(cid, initial_entries, 0)
        _, personal_entries = bank.list_item_questions(cid)
        personal_detail = bank.question_detail(cid, personal_entries, 0)
        assert personal_detail.prompt_text == "个人改过的第一题"
        assert "个人修订" in personal_detail.meta_line
        _, searched = bank.list_item_questions(cid, query="个人改过")
        assert [row["prompt_preview"] for row in searched] == ["个人改过的第一题"]
        assert not bank.list_item_questions(cid, query="第一道犬题")[1]

        installed = _lesson(cid, "犬", "替换库的第一题")
        installed["revision"] = "2"
        catalogue[:] = [installed]
        assert bank.list_lessons().rows[0].question_count == 1
        with pytest.raises(QuestionBankQuestionUnavailable, match="重新选择"):
            bank.question_detail(cid, personal_entries, 1)
        assert learning.get_question(question["id"]) == saved
        assert store.read_revision() == before


@pytest.mark.parametrize(("distractors", "variants"), [(0, 0), (1, 1), (2, 1), (4, 1), (6, 2)])
def test_heard_word_inventory_counts_distinct_eligible_titles_without_sorting(monkeypatch, distractors, variants):
    item = _word("word:test:dog", "犬", abilities=["listening"], question_templates={})
    # Same sound, same title and alternate readings are ineligible.
    pool = (
        ("word:other:dog", "狗", "イヌ", frozenset({"イヌ"})),
        ("word:test:dog", "狗", "わん", frozenset({"わん"})),
        ("word:other:form", "犬", "けん", frozenset({"けん"})),
        ("word:other:attested", "戌", "い", frozenset({"い", "いぬ"})),
        *(("word:other:" + str(i), "品" + str(i), "しな", frozenset({"しな"})) for i in range(distractors)),
    )
    if distractors:
        pool += (("word:duplicate", "品0", "しな", frozenset({"しな"})),)
    assert len(word_sound_questions.audio_word_templates(item, pool)) == variants
    monkeypatch.setattr(questions, "_word_pool", lambda: pool)

    def reject_sort(*_args):
        raise AssertionError("inventory sorted sound distractors")

    monkeypatch.setattr(word_sound_questions, "_ranked_order", reject_sort)
    counts = questions.active_practice_counts(item, kind=questions.AUDIO_WORD_KIND)
    assert counts.get(questions.AUDIO_WORD_KIND, 0) == variants


@pytest.mark.parametrize("override", [
    "unrelated", "current", "history", "retired", "older_retirement", "explicit", "personal", "unknown",
])
def test_heard_word_fast_inventory_keeps_current_history_and_exact_retirements(monkeypatch, override):
    kind = questions.AUDIO_WORD_KIND
    item = _word("word:test:dog", "犬", abilities=["listening"], question_templates={})
    pool = tuple(("word:other:" + str(i), "品" + str(i), "しな", frozenset({"しな"})) for i in range(6))
    monkeypatch.setattr(questions, "_word_pool", lambda: pool)
    stock = word_sound_questions.audio_word_templates(item, pool)
    current_fingerprint = item_fingerprint(item)
    current = {"item_fingerprint": current_fingerprint, "templates": {}}
    former = {"item_fingerprint": "a" * 64, "templates": {}}
    current["history"] = {former["item_fingerprint"]: former}
    pack = {"schema_version": 1, "items": {item["id"]: current}, "template_retirements": {}}
    retired = {"vocab_meaning": ["b" * 64]}
    if override == "current":
        current["templates"][kind] = []
    elif override == "history":
        former["templates"][kind] = []
    elif override in {"retired", "older_retirement"}:
        retired = {kind: [questions.template_fingerprint(stock[0])]}
    elif override == "explicit":
        item["question_templates"][kind] = stock
    elif override == "personal":
        item["personal_revision"] = "local-revision"
    elif override == "unknown":
        current["history"] = "unrecognized"
    target = former["item_fingerprint"] if override == "older_retirement" else current_fingerprint
    pack["template_retirements"][item["id"]] = {target: retired}
    monkeypatch.setattr(questions, "_PRACTICE", pack)

    templates = questions.practice_templates(item)
    retirements = questions.retired_practice_variants(item, templates)
    expected = sum((kind, i) not in retirements for i, _ in enumerate(templates[kind]))
    fallback_calls = []
    reviewed = questions._reviewed_templates

    def counted(*args, **kwargs):
        fallback_calls.append(True)
        return reviewed(*args, **kwargs)

    monkeypatch.setattr(questions, "_reviewed_templates", counted)
    assert questions.active_practice_counts(item, kind=kind)[kind] == expected
    assert bool(fallback_calls) is (override != "unrelated")
    assert expected == (1 if override == "retired" else 2)


@pytest.mark.usefixtures("demo_if_unbundled")
def test_heard_word_bank_after_catalogue_change_keeps_the_queued_snapshot(tmp_path, monkeypatch):
    from kanamemory.domain import StudyStore
    from kanamemory.learning_practice_policy import practice_candidates
    from kanamemory.learning_store import LearningStore
    from support.learning_store_fixtures import START, ready

    target = _word("word:test:dog", "犬", abilities=["listening"], question_templates={})
    other_words = [_word(f"word:test:{i}", f"品{i}", reading="しな") for i in range(6)]
    other_words += [_word("word:test:echo", "異犬", reading="わん", accepted_readings=["いぬ"]),
                    _word("word:test:extra-form", "品0", reading="ひん")]
    pool = word_sound_questions.word_pool([target, *other_words])
    monkeypatch.setattr(questions, "_word_pool", lambda: pool)
    monkeypatch.setattr(questions, "_PRACTICE", {"schema_version": 1})
    kind = questions.AUDIO_WORD_KIND
    label = questions.KIND_LABELS[kind]
    bank = QuestionBankService(items_provider=lambda: [target])
    assert bank.list_lessons(selected_kind=label).rows[0].question_count == 2
    original = questions.build_learning_question(target, kind, variant=0)
    assert "異犬" not in original["choices"]
    assert len(set(original["choices"])) == 4
    planned = list(practice_candidates(target, [kind]))
    assert len(planned) == 2

    with StudyStore(tmp_path / "before", time_zone="UTC") as store:
        learning = LearningStore(store)
        learning.enroll(target, now=START)
        ready(learning, target["id"], START)
        assert learning.append_questions(original, now=START) == [original["id"]]
        learning.save_draft(original["id"], {"presented": True, "audio_ok": True, "answer": "犬"})
        frozen = learning.get_question(original["id"])

        # Reloading the catalogue can retire every current template of a kind.
        # The already queued question still has its own sound, options and answer draft.
        retirement = {kind: [questions.template_fingerprint(raw)
                             for raw in word_sound_questions.audio_word_templates(target, pool)]}
        monkeypatch.setattr(questions, "_PRACTICE", {"schema_version": 1, "template_retirements": {
            target["id"]: {item_fingerprint(target): retirement},
        }})
        content_caches.clear_all()
        assert bank.list_lessons(selected_kind=label).matched_ids == ()
        assert bank.list_item_questions(target["id"], selected_kind=label)[1] == ()
        assert list(practice_candidates(target, [kind])) == []
        assert learning.get_question(original["id"]) == frozen
        backup = store.export_backup()

    with StudyStore(tmp_path / "restored", time_zone="UTC") as store:
        learning = LearningStore(store)
        store.import_backup(backup)
        snapshot = learning.get_question(original["id"])
        for key in ("status", "answer", "audio_text", "choices", "variant", "draft"):
            assert snapshot[key] == frozen[key]


def test_filter_worker_reads_provider_on_app_thread_and_drops_old_page_result(monkeypatch):
    async def scenario():
        main_id = get_ident()
        worker_calls = []
        read_items = []
        render = []
        label = questions.KIND_LABELS["vocab_meaning"]
        from kanamemory.browse_bank import service as bank_service

        real = bank_service._question_counts

        def counted(item, *, kind=None):
            worker_calls.append(get_ident())
            return real(item, kind=kind)

        def provider(*, views=False):
            read_items.append((get_ident(), views))
            return [_lesson("local:dog-worker", "犬", "犬")]

        def render_model(_app, model):
            render.append(model.matched_ids)

        monkeypatch.setattr(bank_service, "_question_counts", counted)
        monkeypatch.setattr(browse_bank_runtime, "_render_question_bank_lessons", render_model)
        app = SimpleNamespace(loop=asyncio.get_running_loop(), _background_assembly=True,
                              page="question_bank_lessons", _page_token=1, learning_items_available=provider)
        assert browse_bank_runtime.question_bank_service(app) is browse_bank_runtime.question_bank_service(app)
        status = SimpleNamespace(text="")
        browse_bank_runtime._filter_question_bank_lessons(app, status, selected_kind=label)
        app._page_token += 1
        await asyncio.sleep(0)
        assert render == []
        assert read_items == []

        browse_bank_runtime._filter_question_bank_lessons(app, status, selected_kind=label)
        while app._question_bank_request is not None:
            await asyncio.sleep(0.001)
        assert read_items == [(main_id, True)]
        assert worker_calls and all(thread_id != main_id for thread_id in worker_calls)
        assert render == [("local:dog-worker",)]

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


@pytest.mark.parametrize("leave", [False, True, "cancel"])
def test_replacing_a_filter_stops_the_running_scan_before_the_next_lesson(monkeypatch, leave):
    async def scenario():
        began, resume = Event(), Event()
        calls, rendered = [], []
        catalogue = [_lesson(f"local:dog-{n}", f"犬{n}", "犬") for n in range(6)]
        app = SimpleNamespace(loop=asyncio.get_running_loop(), _background_assembly=True, _page_token=1,
                              page="question_bank_lessons", learning_items_available=lambda **kw: catalogue)
        bank = browse_bank_runtime.question_bank_service(app)
        actual = bank._counts

        def held(item, kind=None):
            calls.append(item["id"])
            if len(calls) == 1:
                began.set()
                assert resume.wait(3)
            return actual(item, kind)

        monkeypatch.setattr(bank, "_counts", held)
        monkeypatch.setattr(browse_bank_runtime, "_render_question_bank_lessons", lambda _, m: rendered.append(m))
        status = SimpleNamespace(text="上次结果")
        label = questions.KIND_LABELS["vocab_meaning"]
        callbacks = []
        browse_bank_runtime._filter_question_bank_lessons(
            app, status, selected_kind=label, set_cancel=callbacks.append)
        try:
            while not began.is_set():
                await asyncio.sleep(0.001)
            first_cancel = callbacks[-1]
            if leave == "cancel":
                first_cancel()
            elif leave:
                browse_bank_runtime._stop_bank_filter(app)
                app.page = "question_bank_item"
            else:
                browse_bank_runtime._filter_question_bank_lessons(app, status, query="犬5", set_cancel=callbacks.append)
                first_cancel()
                assert callbacks[-1] is not None
        finally:
            resume.set()
        async with app._question_bank_worker_lock:
            pass
        while app._question_bank_request is not None:
            await asyncio.sleep(0.001)
        assert callbacks[-1] is None
        if leave:
            assert not rendered and calls == ["local:dog-0"]
            assert status.text == ("已停止筛选，仍显示上次结果。" if leave == "cancel" else "上次结果")
        else:
            assert calls == ["local:dog-0", "local:dog-5"]
            assert len(rendered) == 1 and rendered[0].matched_ids == ("local:dog-5",)
            assert rendered[0].selected_kind == label

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


@pytest.mark.parametrize("change", ["edit", "library", "repeated", "superseded", "error", "back"])
def test_bank_filter_rechecks_its_inputs_and_keeps_last_good_page(monkeypatch, change):
    runtime = browse_bank_runtime

    async def scenario():
        revision, rendered, calls = [0], [], []
        items = [_lesson("local:old", "犬", "犬")]
        app = SimpleNamespace(loop=asyncio.get_running_loop(), _background_assembly=True, _page_token=1,
                              page="question_bank_lessons", store=SimpleNamespace(read_revision=lambda: tuple(revision)),
                              learning_items_available=lambda **kw: items)
        state = runtime.bank_state(app)
        state.query = "原列表"
        status = SimpleNamespace(text="原有统计")
        monkeypatch.setattr(runtime, "_render_question_bank_lessons", lambda _, model: rendered.append(model))

        async def run_worker(function, **options):
            calls.append(options["query"])
            model = function(**options)
            if len(calls) == 1 or (change == "repeated" and len(calls) == 2):
                items[:] = [_lesson("local:new", "犬", "新")]
                if change == "library":
                    content_caches.clear_all()
                elif change == "superseded":
                    runtime._filter_question_bank_lessons(app, status, query="犬")
                elif change == "error":
                    raise OSError("synthetic filter failure")
                elif change == "back":
                    app._page_token += 2
                else:
                    revision[0] += 1
            return model

        monkeypatch.setattr(runtime.asyncio, "to_thread", run_worker)

        async def search(query):
            runtime._filter_question_bank_lessons(app, status, query=query)
            while app._question_bank_request is not None:
                await asyncio.sleep(0)

        await search("")
        if change in ("repeated", "error", "back"):
            assert not rendered and state.query == "原列表"
            assert len(calls) == (2 if change == "repeated" else 1)
            assert status.text == {"repeated": "题库已变化，请重新筛选。", "error": "筛选未完成，请重试。",
                                   "back": "原有统计"}[change]
            await search("犬")
        assert len(rendered) == 1 and rendered[0].matched_ids == ("local:new",)
        assert rendered[0].query == ("" if change in ("edit", "library") else "犬")
        assert len(calls) == (3 if change == "repeated" else 2)

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


@pytest.mark.usefixtures("demo_if_unbundled")
def test_bundled_index_reuses_only_identical_catalogue_rows(monkeypatch, tmp_path):
    from kanamemory import content_pack
    from kanamemory.browse_bank import service

    lesson = _lesson("word:dog", "犬", "犬")
    changed = _lesson("word:dog", "犬", "犬", "いぬ")
    extra = _lesson("local:extra", "狗", "犬")
    path = tmp_path / "questions.idx"
    payload = service.inventory_payload({lesson["id"]: [service.inventory_signature(lesson), {"vocab_meaning": 1}]},
                                        "current")
    path.write_bytes(payload)
    monkeypatch.setattr(content_pack, "bundled_inventory_source", lambda: (path, "current"))
    label = questions.KIND_LABELS["vocab_meaning"]
    bank = QuestionBankService(items_provider=lambda: [lesson, extra])
    calls = []
    count = bank._counts

    def compute(item, kind=None):
        calls.append(item["id"])
        return count(item, kind)

    monkeypatch.setattr(bank, "_counts", compute)
    service._bundled_inventory.cache_clear()
    try:
        assert bank.list_lessons(selected_kind=label).matched_ids == ("word:dog", "local:extra")
        assert calls == ["local:extra"]
        assert service._indexed_counts(service._bundled_inventory(), changed) is None
        assert service._indexed_counts(service._bundled_inventory(), dict(lesson, personal_revision=1)) is None
        bank.list_lessons(items=[changed], selected_kind=label)
        assert calls == ["local:extra", "word:dog"]
        for bad in (payload[:-4], b"invalid", service.inventory_payload({"x": ["k", {}]}, "old"),
                    service.inventory_payload({"word:dog": ["k", {"vocab_meaning": -1}]}, "current")):
            path.write_bytes(bad)
            service._bundled_inventory.cache_clear()
            assert not service._bundled_inventory()
            assert bank.list_lessons(items=[lesson], selected_kind=label).matched_ids == ("word:dog",)
        path.write_bytes(payload)
        monkeypatch.setattr(content_pack, "bundled_inventory_source", lambda: (path, "installed"))
        content_caches.clear_all()
        assert not service._bundled_inventory()
    finally:
        service._bundled_inventory.cache_clear()


def test_bundled_index_checks_effective_extensions_per_lesson_and_kind(monkeypatch):
    from kanamemory import content_pack
    from kanamemory.browse_bank import service
    from kanamemory.content_library_merge import EffectiveCatalogue

    lib = "test.extension"
    edited = _lesson("word:bank:edited", "犬", "犬")
    kept = _lesson("word:bank:kept", "猫", "猫")
    added = _lesson("word:bank:added", "鳥", "鳥")
    base = {"schema_version": 1, "items": {edited["id"]: {"templates": {}}}}
    extra = {"schema_version": 1, "items": {edited["id"]: {"templates": {"changed": True}}}}
    payloads = {lib: {"varied_practice": extra, "vocabulary_catalog": {"WORD_LESSONS": [added]},
                      "unrelated": {"rows": ["value"]}}}
    catalogue = EffectiveCatalogue(library_ids=("kanamemory.core", lib), payloads=payloads,
                                   owners={added["id"]: lib}, core_ids=frozenset((edited["id"], kept["id"])))
    monkeypatch.setattr(content_pack, "effective_catalogue", lambda: catalogue)
    monkeypatch.setattr(content_pack, "library_layers", lambda: (SimpleNamespace(library_id=lib, damaged=False),))
    monkeypatch.setattr(content_pack, "_core_namespace",
                        lambda name, default: (name == "varied_practice", base if name == "varied_practice" else default))
    rows = {row["id"]: [service.inventory_signature(row), {"vocab_meaning": 1}]
            for row in (edited, kept)}
    service._bundled_inventory_changes.cache_clear()
    try:
        changes = service._bundled_inventory_changes()
        assert changes == (False, frozenset(), True)
        assert service._indexed_counts(rows, edited, changes, "vocab_meaning") == {"vocab_meaning": 1}
        assert service._indexed_counts(rows, kept, changes, questions.READING_CHOICE_KIND) is None

        catalogue.accepted_overrides = {(lib, edited["id"])}
        service._bundled_inventory_changes.cache_clear()
        changes = service._bundled_inventory_changes()
        assert changes == (False, frozenset((edited["id"],)), True)
        assert service._indexed_counts(rows, edited, changes, "vocab_meaning") is None
        assert service._indexed_counts(rows, kept, changes, "vocab_meaning") == {"vocab_meaning": 1}
        assert service._indexed_counts(rows, added, changes, "vocab_meaning") is None
    finally:
        service._bundled_inventory_changes.cache_clear()


def test_layered_inventory_scans_core_without_pinning_and_reads_the_accepted_override(monkeypatch):
    from kanamemory import content_pack

    base_items = {content_pack.ITEM_PREFIX + cid: {"templates": {"vocab_meaning": [cid]}}
                  for cid in ("word:kept", "word:edited")}
    monkeypatch.setattr(content_pack, "_read_shard", lambda path, name, key, *digest: base_items[key])
    core = content_pack.ShardedNamespace("unused", "varied_practice", {"top": ["items"], "items_key": "items"},
                                         dict.fromkeys(base_items, ("checksum", 1)), ("word:kept", "word:edited"))
    replacement = {"templates": {"vocab_meaning": ["accepted"]}}
    merged = content_pack.LayeredNamespace(core, [("author.extension", {"items": {"word:edited": replacement}})],
                                           lambda report: None, accepted={("author.extension", "word:edited")})
    assert merged.read_item_once("word:kept") == base_items[content_pack.ITEM_PREFIX + "word:kept"]
    assert merged.read_item_once("word:edited") == replacement
    assert merged.read_item_once("word:missing") is None
    assert "items/word:kept" not in core.loaded_keys()

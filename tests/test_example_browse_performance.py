"""Bounded display copies without caching learner ranking or pending writes."""
import asyncio
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import pytest


from kanamemory.example_store import ExampleStore, SETTING, empty_pack, example_id_for
from kanamemory.example_ui import ExampleUIMixin
from support.example_store_support import pack
from support.example_store_support import reference
from support.example_store_support import targets
from support.example_store_support import snapshot
from support.learning_store_fixtures import stores, question, ready, START


def many_examples():
    value = empty_pack()
    for index in range(31):
        example = {'id': example_id_for(f'私は学生です。{index}'), 'revision': '1',
                   'text': f'私は学生です。{index}', 'translation': f'我是学生。{index}', 'source_ids': []}
        value['examples'].append(example)
        value['references'].append(reference(example, 'grammar:topic', 'は'))
    return value


def test_page_materializes_only_visible_rows_and_keeps_detached_shared_refs(stores, monkeypatch):
    store, learning = stores
    value = many_examples()
    value['references'].append(reference(value['examples'][0], 'grammar:polite', 'は'))
    resources = ExampleStore(store, learning, targets(), value)
    expected = resources.all_examples()
    before = snapshot(store)
    original_get = resources._get
    calls = []
    def tracked(identity):
        calls.append(identity)
        return original_get(identity)
    monkeypatch.setattr(resources, '_get', tracked)
    page = resources.examples_page(offset=10, limit=10)
    assert page == {'total': 31, 'examples': expected[10:20]}
    assert calls == [row['id'] for row in expected[10:20]]
    page['examples'][0]['reference']['spans'].clear()
    assert resources.examples_page(offset=10, limit=10)['examples'] == expected[10:20]
    shared = value['examples'][0]['id']
    assert len(resources.overlapping_references(shared, 1, 2)) == 2
    assert snapshot(store) == before
    assert resources.examples_page('不存在')['total'] == 0
    assert resources.examples_page(offset=100)['examples'] == []


def test_page_reorders_immediately_after_actual_review(stores):
    store, learning = stores
    value = many_examples()
    # Pick a row below the first page in the initial equal-score ordering.
    chosen = sorted(value['examples'], key=lambda row: row['id'])[-1]
    value['references'].append(reference(chosen, 'grammar:polite', 'です'))
    resources = ExampleStore(store, learning, targets(), value)
    before = resources.examples_page()
    assert chosen['id'] not in {row['id'] for row in before['examples']}
    learning.enroll(targets()[1], now=START)
    learning.append_questions(question(cid='grammar:polite'), now=START)
    when = ready(learning, 'grammar:polite')
    learning.submit('q1', '正在读书', True, now=when)
    learning.finalize('q1', 3, now=when)
    page = resources.examples_page()
    assert page['total'] == before['total']
    assert page['examples'][0]['id'] == chosen['id']
    assert page['examples'][0]['score'] > 0


class Harness(ExampleUIMixin):
    def example_targets_available(self, **kwargs):
        self.catalogue_reads += 1
        result = {item['id']: item for item in targets()}
        for item in self.learning_store.list_items():
            result.setdefault(item['id'], item)
        return list(result.values())


def harness(stores, monkeypatch):
    from kanamemory import example_catalogue
    monkeypatch.setattr(example_catalogue, 'bundled_example_pack', lambda items: empty_pack())
    app = Harness()
    app.store, app.learning_store = stores
    app.repo = SimpleNamespace(lexical_review=None)
    app.catalogue_reads = 0
    return app


def test_accessor_reuses_catalogue_and_observes_external_and_own_writes(stores, monkeypatch):
    app = harness(stores, monkeypatch)
    resources = app.example_store()
    assert app.example_store() is resources
    assert app.catalogue_reads == 1
    path = app.store._db.execute('PRAGMA database_list').fetchone()[2]
    # A restore/import may commit from a different connection: total_changes on
    # the original connection alone would not notice it.
    with closing(sqlite3.connect(path)) as other:
        with other:
            other.execute('INSERT INTO app_setting VALUES (?, ?)', (SETTING, json.dumps(pack())))
    fresh = app.example_store()
    assert fresh.examples_page()['total'] == 1
    assert app.catalogue_reads == 2
    app.store.set_setting(SETTING, empty_pack())
    assert app.example_store().examples_page()['total'] == 0
    new = {**targets()[0], 'id': 'grammar:added', 'revision': 'v2'}
    app.learning_store.enroll(new, now=START)
    assert new['id'] in app.example_store().items


def test_transaction_reads_and_rollback_do_not_publish_stale_resources(stores, monkeypatch):
    app = harness(stores, monkeypatch)
    old = app.example_store()
    before = snapshot(app.store)
    db = app.store._db
    db.execute('BEGIN')
    db.execute('INSERT INTO app_setting VALUES (?, ?)', (SETTING, json.dumps(pack())))
    temporary = app.example_store()
    assert temporary is not old
    assert temporary.examples_page()['total'] == 1
    # Also exercise an already-held service during the transaction.
    assert old.examples_page()['total'] == 1
    assert old._token is None
    db.rollback()
    assert app.example_store() is old
    assert old.examples_page() == {'total': 0, 'examples': []}
    assert temporary.examples_page() == {'total': 0, 'examples': []}
    assert snapshot(app.store) == before


@pytest.mark.parametrize('kwargs', [{'offset': -1}, {'limit': True}, {'limit': -1}])
def test_invalid_page_bounds(stores, kwargs):
    resources = ExampleStore(*stores, targets(), empty_pack())
    with pytest.raises(ValueError):
        resources.examples_page(**kwargs)


def test_reviewed_index_reuses_only_the_same_validated_example_catalogue(stores, monkeypatch):
    from kanamemory import example_catalogue, example_store

    items = targets()
    calls = []

    def build(source):
        calls.append(source[0]["title"])
        return empty_pack()

    monkeypatch.setattr(example_catalogue, "bundled_example_pack", build)
    example_store.clear_catalogue_cache()
    try:
        service = ExampleStore(*stores, items)
        assert example_store._bundled_catalogue(items, validate=False) is service.bundled
        assert calls == [items[0]["title"]]
        different = [dict(items[0], title="另一课"), *items[1:]]
        assert example_store._bundled_catalogue(different, validate=False) is not service.bundled
        assert example_store._bundled_catalogue(items, validate=False) is service.bundled
        assert calls == [items[0]["title"], "另一课"]
    finally:
        example_store.clear_catalogue_cache()


def test_question_outside_reviewed_targets_skips_the_large_index(monkeypatch):
    from kanamemory import learning_conditions, material_review

    monkeypatch.setattr(material_review, "has_reviewed_targets", lambda _: False)
    monkeypatch.setattr(learning_conditions, "_reviewed_index", lambda: pytest.fail("read full reviewed index"))
    assert learning_conditions.for_question({"target_id": "word:unknown", "requires_audio": True,
                                             "audio_text": "私は学生です。"}) == {}


def test_reviewed_sentence_index_hashes_only_the_requested_proof(monkeypatch):
    from kanamemory import learning_conditions as conditions

    refs = (("grammar:a", "v1"), ("word:b", "v1"))
    first = ("example:first", "1", refs, ({"id": "reference:first"},))
    second = ("example:second", "1", refs, ({"id": "reference:second"},))
    expected = conditions._condition(*first)
    proof = conditions._proof
    called = []

    def record(ref):
        called.append(ref["id"])
        return proof(ref)

    monkeypatch.setattr(conditions, "_proof", record)
    index = conditions._ReviewedIndex({"一。": first, "二。": second})
    assert list(index) == ["一。", "二。"] and not called
    assert index.get("一。") == index.get("一。") == expected
    assert index.get("三。") is None
    assert called == ["reference:first"]


def test_repeated_warmup_does_not_start_another_worker_or_adopt_after_store_reopen(monkeypatch):
    from kanamemory import example_runtime, practice_worker
    from kanamemory.content import ContentRepository

    class App:
        def learning_items_available(self):
            pytest.fail("the worker fixture has no targets to read")

        def example_targets_available(self):
            pytest.fail("the worker fixture has no targets to read")

        def _adopt_example_service(self, *_):
            pytest.fail("adopted a service for the previous store")

        def _fill_example_placeholders(self):
            pytest.fail("redrew a placeholder owned by the previous store")

    app = App()
    app.repo = ContentRepository.__new__(ContentRepository)
    app.store = SimpleNamespace(get_setting=lambda _, default: default)

    async def exercise():
        started, resume = asyncio.Event(), asyncio.Event()

        async def worker(*_):
            started.set()
            await resume.wait()
            return (), object()

        monkeypatch.setattr(practice_worker, "run_in_background", worker)
        task = asyncio.create_task(example_runtime.prewarm_examples(app))
        await started.wait()
        assert not await example_runtime.prewarm_examples(app)
        example_runtime.enqueue_placeholder(app, object())
        app.store = object()
        resume.set()
        assert not await task
        assert not example_runtime.prewarm_running(app) and not example_runtime.waiting_placeholders(app)

    asyncio.run(asyncio.wait_for(exercise(), timeout=5))


def test_cold_lesson_uses_one_read_only_warmup_without_blocking_backup(monkeypatch):
    from kanamemory import backup_runtime, example_runtime, native_ui, practice_worker, ui_components as u
    from kanamemory.content import ContentRepository
    from support.fake_ui import View

    monkeypatch.setattr(u, "col", lambda *children: View(*children))
    monkeypatch.setattr(u, "label", lambda text, **kwargs: View(text=text, **kwargs))
    monkeypatch.setattr(u, "button", lambda text, handler, **kwargs: View(text=text, on_press=handler, **kwargs))
    refreshes = []
    monkeypatch.setattr(native_ui, "request_refresh", lambda app: refreshes.append(app))

    class App(ExampleUIMixin):
        def learning_items_available(self):
            pytest.fail("catalogue reads belong to the worker")

        def example_targets_available(self):
            pytest.fail("catalogue reads belong to the worker")

        def _adopt_example_service(self, repo, state, built):
            example_runtime.runtime(self).cache_key = ("ready",)
            return True

        def _example_cards_now(self, item, **kwargs):
            assert example_runtime.cache_key(self) == ("ready",)
            return View(text=item["id"])

    app = App()
    app.repo = ContentRepository.__new__(ContentRepository)
    app.store = SimpleNamespace(get_setting=lambda _, default: default)

    async def exercise():
        started, resume = asyncio.Event(), asyncio.Event()
        another_page = False

        async def worker(*args):
            assert not started.is_set()
            started.set()
            await resume.wait()
            return (), object()

        monkeypatch.setattr(practice_worker, "run_in_background", worker)
        first = app.example_cards({"id": "first"}, defer_until=lambda: not another_page)
        other = app.example_cards({"id": "other"}, defer_until=lambda: another_page)
        task = example_runtime.runtime(app).prewarm_task
        assert first.children[0].text == other.children[0].text == "例句准备中…"
        await started.wait()
        assert not backup_runtime.other_app_work()
        resume.set()
        await task
        assert first.children[0].text == "first"
        assert other.children[0].text == "返回后可加载例句。"
        assert refreshes == [app]
        another_page = True
        retry = other.children[1]
        retry.on_press(retry)
        assert other.children[0].text == "other"
        assert refreshes == [app, app]

    asyncio.run(asyncio.wait_for(exercise(), timeout=5))

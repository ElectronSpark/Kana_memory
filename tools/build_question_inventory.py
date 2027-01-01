"""Build the optional read-only bank and route indexes in the generated Android copy only."""
from pathlib import Path
import os
import hashlib
import json
import sys
import tempfile


def retirement_index(resources):
    from kanamemory import content_pack
    practice = content_pack.load_namespace("varied_practice", {})
    values = practice.get("template_retirements", {})
    target = resources / "retirements.idx"
    target.write_bytes(content_pack.object_index(values))
    fresh = content_pack.load_namespace("varied_practice", {})
    if isinstance(fresh, content_pack.ShardedNamespace):
        view = fresh.indexed_object("template_retirements", target.name)
        if dict(view) != values:
            raise ValueError("Retired templates differ from authored data")


def opening_indexes(resources, items):
    """Derive both products from authored data alone. Never use a previous index."""
    from kanamemory import learning_conditions as conditions, study_path_cache as routes
    from kanamemory.content import ContentRepository
    from kanamemory.study_path_catalog import build_study_path
    from kanamemory import material_review

    review = resources / material_review.REVIEW_FILE
    (resources / material_review.COURSE_INDEX).write_bytes(material_review.course_index(review.read_bytes()))
    expected = {k: v for k, v in material_review.review_data().items()
                if k not in {"added_examples", "added_references"}}
    if material_review._read_course_index(review) != expected:
        raise ValueError("Course review differs from authored changes")

    with ContentRepository(resources / "content.sqlite3") as lexicon:
        kana = lexicon.kana_list()
    key = conditions._index_key()
    from kanamemory import learning_content, word_sound_questions as sound
    if key is None:
        raise ValueError("Cannot identify the reviewed content")
    pool = sound.word_pool(learning_content.word_sound_sources())
    sounds = resources / "word_sounds.idx"
    sounds.write_bytes(sound.encode_pool(pool, key))
    if sound.read_pool(sounds, key) != pool:
        raise ValueError("Sound pool differs from authored readings")
    route_key = routes.bundled_route_key(key, kana, items)
    if route_key is None:
        raise ValueError("Cannot identify the bundled route")
    tree = build_study_path(kana, list(items.values()), library_of=lambda _: None)
    payload = json.dumps(tree, ensure_ascii=False, separators=(",", ":")).encode()
    if len(payload) + 32 > routes.MAX_BYTES or json.loads(payload) != tree:
        raise ValueError("Cannot round-trip the initial route")
    (resources / routes.BUNDLED_INDEX).write_bytes(hashlib.sha256(route_key + payload).digest() + payload)
    if routes.bundled_route(kana, items.values()) != tree:
        raise ValueError("Initial route did not match its runtime projection")
    index = conditions._build_reviewed_index(copies=False)
    target = resources / conditions.BUNDLED_INDEX
    conditions._save_index(target, key, index)
    if conditions._read_index(target, key) != index:
        raise ValueError("Reviewed examples did not match the authored index")
    print(f"Opening indexes: {len(items)} lessons, {len(index)} reviewed contexts")


def main(resources):
    teaching = resources / "teaching_content.sqlite3"
    if not teaching.is_file():
        raise ValueError("Missing teaching database")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src"))
    os.environ["KANAMEMORY_TEACHING_PACK"] = str(teaching)
    with tempfile.TemporaryDirectory() as empty:
        os.environ["KANAMEMORY_LIBRARY_ROOT"] = empty
        from kanamemory import content_pack, learning_content
        from kanamemory.kana_rule_evidence import teaching_overlay
        from kanamemory.browse_bank.service import _question_counts, inventory_payload
        from kanamemory.content_library_index import inventory_signature
        from kanamemory.route_mix import index, sources
        with content_pack.bundled_resources(resources), content_pack.shard_reads():
            target, digest = content_pack.bundled_inventory_source()
            rows = {}
            # Match the reviewed pronunciation lessons shown by the native library.
            # Personal edits still have to pass the exact per-item signature check.
            items = {item["id"]: item for item in learning_content.learning_item_views()}
            retirement_index(resources)
            opening_indexes(resources, items)
            for source in items.values():
                item = teaching_overlay(source)
                signature = inventory_signature(item)
                if signature:
                    rows[item["id"]] = [signature, _question_counts(item)]
            payload = inventory_payload(rows, digest)
            target.write_bytes(payload)
            print(f"Question inventory: {len(rows)} lessons, {len(payload)} bytes")
            # Always derive from teaching data, even on an incremental build with an old index.
            readiness = sources.read_readiness(items, items, load=content_pack.load_namespace, by_kind=True)
            route = resources / index.NAME
            index.write_index(route, digest, items, readiness)
            print(f"Route readiness: {len(readiness)} lessons, {route.stat().st_size} bytes")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())

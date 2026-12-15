"""Build the optional read-only bank and route indexes in the generated Android copy only."""
from pathlib import Path
import os
import sys
import tempfile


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

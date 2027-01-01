"""Read a reviewed private package without replacing the saved local manuscript."""
from dataclasses import dataclass

from .local_pack import decode_local, reading_page, validate_pack
from .model import ReaderFragment, ReaderPage, ReaderSupport


@dataclass(frozen=True)
class PrivatePackReader:
    title: str
    page: ReaderPage
    pack: dict

    def support(self, sentence):
        matches = [e["draft"] for e in self.pack["payload"]["entries"] if e["segment"]["quote"] == sentence]
        if not matches:
            return None
        # The existing reader looks up hints by exact sentence. Do not guess
        # which occurrence is meant when equal text has different reviewed senses.
        first = matches[0]
        if any((r["translation"], r["mappings"]) != (first["translation"], first["mappings"]) for r in matches):
            return None
        titles = {r["id"]: r["title"] for r in self.pack["payload"]["catalog"]}
        hints, locations, readings = [], [], []
        for m in first["mappings"]:
            a, b = m["start"], m["end"]
            hints.append((titles[m["target_id"]], (m["hint"],)))
            locations.append(ReaderFragment(m["quote"], sentence[:a] + "【" + sentence[a:b] + "】" + sentence[b:]))
            if m["reading"]:
                readings.append((m["quote"], m["reading"]))
        return ReaderSupport(tuple(hints), "", first["translation"], "", tuple(readings), tuple(locations))


def open_private_pack(data, lookup=None):
    """Exact current IDs only; do not follow aliases into a different meaning."""
    pack = decode_local(data, validator=validate_pack)
    from .catalog_snapshot import current_catalog
    catalog = current_catalog([row["id"] for row in pack["payload"]["catalog"]], lookup=lookup)
    page = reading_page(pack, catalog=catalog)
    return PrivatePackReader(pack["payload"]["title"], page, pack)

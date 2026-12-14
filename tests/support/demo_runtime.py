"""Opt-in demo resources for tests that also run on a fresh public checkout."""
import pytest

from kanamemory import content_pack
from tools.build_demo_content import build_demo


@pytest.fixture
def demo_if_unbundled(tmp_path, monkeypatch):
    resources = content_pack.lexicon_path().parent
    if (resources / "content.sqlite3").is_file() and (resources / "teaching_content.sqlite3").is_file():
        yield
        return
    demo = tmp_path / "isolated_demo"
    build_demo(demo)
    monkeypatch.setattr(content_pack, "_resources", lambda: demo)
    monkeypatch.setenv("KANAMEMORY_TEACHING_PACK", str(demo / "teaching_content.sqlite3"))
    monkeypatch.setenv("KANAMEMORY_LIBRARY_ROOT", str(tmp_path / "empty_registry"))
    content_pack.clear_cache()
    try:
        yield
    finally:
        content_pack.clear_cache()

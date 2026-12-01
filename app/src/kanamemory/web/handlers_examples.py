"""Web handlers for Shared Examples and Lexical Examples (M3).

Directly reuses ExampleAppService and ExampleStore.
"""
from __future__ import annotations

from typing import Any

from ..example_store import ExampleStore
from ..learning_content import get_learning_item, learning_items
from .actor import WebRuntime
from .serialize import to_jsonable
from .shell import WebShellController


def register_examples_handlers(shell: WebShellController) -> None:
    def _example_store(runtime: WebRuntime) -> ExampleStore:
        return ExampleStore(
            runtime.store,
            runtime.learning_store,
            list(learning_items()),
            lexical_review=getattr(runtime.repo, "lexical_review", None),
        )

    def open_library(runtime: WebRuntime, params: dict[str, Any]) -> None:
        query = str(params.get("query") or "").strip().lower()
        store = _example_store(runtime)
        rows = list(store.list_examples()) if hasattr(store, "list_examples") else []
        if query:
            rows = [
                r for r in rows
                if query in str(r.get("japanese") or r.get("text") or "").lower()
                or query in str(r.get("chinese") or r.get("translation") or "").lower()
            ]
        shell.navigate(
            runtime,
            "example_library",
            "共享例句库",
            {"query": query, "total": len(rows), "items": to_jsonable(rows[:50])},
            view_key=("example_library", query),
            replace=bool(params.get("in_place", False)),
        )

    def open_for_item(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("id") or "")
        item = runtime.learning_store.get_item(cid) or get_learning_item(cid) or {}
        store = _example_store(runtime)
        examples = list(store.examples_for_target(cid)) if hasattr(store, "examples_for_target") else []
        shell.navigate(
            runtime,
            "item_examples",
            f"例句 · {item.get('title', cid)}",
            {"content_id": cid, "title": item.get("title", cid), "items": to_jsonable(examples)},
            view_key=("item_examples", cid),
            replace=bool(params.get("in_place", False)),
        )

    def open_detail(runtime: WebRuntime, params: dict[str, Any]) -> None:
        eid = str(params.get("id") or "")
        store = _example_store(runtime)
        rec = store.get_example(eid) if hasattr(store, "get_example") else None
        if not rec:
            shell.toast("未找到该例句。")
            return
        shell.navigate(
            runtime,
            "example_detail",
            "例句详情",
            {"example": to_jsonable(rec)},
            view_key=("example_detail", eid),
        )

    def open_editor(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("content_id") or "")
        eid = params.get("id")
        existing = _example_store(runtime).get_example(str(eid)) if eid and hasattr(_example_store(runtime), "get_example") else None
        shell.navigate(
            runtime,
            "example_editor",
            "编辑例句" if existing else "新增例句",
            {"content_id": cid, "example": to_jsonable(existing)},
            view_key=("example_editor", eid or cid or "new"),
        )

    def save_example(runtime: WebRuntime, params: dict[str, Any]) -> None:
        japanese = str(params.get("japanese") or "").strip()
        chinese = str(params.get("chinese") or "").strip()
        cid = str(params.get("content_id") or "").strip()
        if not japanese:
            shell.toast("请先输入日语例句。")
            return
        store = _example_store(runtime)
        if hasattr(store, "save_example"):
            store.save_example(
                japanese=japanese,
                chinese=chinese,
                target_ids=[cid] if cid else [],
            )
            shell.toast("例句已保存。")
        if cid:
            open_for_item(runtime, {"id": cid, "in_place": True})
        else:
            open_library(runtime, {"in_place": True})

    def open_lexical_library(runtime: WebRuntime, params: dict[str, Any]) -> None:
        query = str(params.get("query") or "").strip().lower()
        rows = runtime.repo.examples(limit=50) if hasattr(runtime.repo, "examples") else []
        if query:
            rows = [r for r in rows if query in str(r.get("text") or "").lower()]
        shell.navigate(
            runtime,
            "lexical_example_library",
            "词典例句库",
            {"query": query, "items": to_jsonable(rows[:50])},
            view_key=("lexical_example_library", query),
            replace=bool(params.get("in_place", False)),
        )

    shell.register_action("examples.library", open_library)
    shell.register_action("examples.for_item", open_for_item)
    shell.register_action("examples.detail", open_detail)
    shell.register_action("examples.editor_open", open_editor)
    shell.register_action("examples.editor_save", save_example)
    shell.register_action("examples.lexical_library", open_lexical_library)

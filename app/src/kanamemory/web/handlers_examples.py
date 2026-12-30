"""Web handlers for Shared Examples and Lexical Examples.

Directly reuses ExampleAppService and ExampleStore.
"""
from __future__ import annotations

from typing import Any

from ..ai_materials import ai_reference_targets
from ..examples.model import ExampleRuntimeState, LEXICAL_STATES
from ..examples.service import ExampleAppService
from ..learning.service import LearningViewService
from ..learning_content import learning_item_views, learning_items
from .actor import WebRuntime
from .serialize import to_jsonable
from .shell import WebShellController


def register_examples_handlers(shell: WebShellController) -> None:
    state = ExampleRuntimeState()

    def services(runtime: WebRuntime):
        examples = ExampleAppService(runtime.store, runtime.learning_store, repo=runtime.repo)

        def targets(*, reference_ids, views):
            learning = LearningViewService(runtime.store, runtime.learning_store)
            items = {item["id"]: item for item in learning.items_available(
                family=None, list_catalogue=learning_item_views if views else learning_items)}
            for item in ai_reference_targets(runtime.repo, target_ids=reference_ids):
                items.setdefault(item["id"], item)
            return list(items.values())

        return examples, examples.get_or_build_example_store(state, targets)

    def page_range(params):
        return max(0, int(params.get("offset", 0))), max(1, min(50, int(params.get("limit", 10))))

    def page_payload(page, offset, limit, *, rows="examples"):
        items = page[rows]
        return {"offset": offset, "limit": limit, "total": page["total"], "items": to_jsonable(items),
                "has_previous": offset > 0, "has_next": offset + len(items) < page["total"]}

    def open_library(runtime: WebRuntime, params: dict[str, Any]) -> None:
        query = str(params.get("query") or "").strip()
        offset, limit = page_range(params)
        _, store = services(runtime)
        page = store.examples_page(query, offset=offset, limit=limit)
        if offset and offset >= page["total"]:
            offset = max(0, (page["total"] - 1) // limit * limit)
            page = store.examples_page(query, offset=offset, limit=limit)
        shell.navigate(
            runtime,
            "example_library",
            "共享例句库",
            {"query": query, **page_payload(page, offset, limit)},
            view_key=("example_library", (query, offset, limit)),
            replace=bool(params.get("in_place", False)),
        )

    def open_for_item(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("id") or "")
        offset, limit = page_range(params)
        _, store = services(runtime)
        item = store.items.get(cid)
        if item is None:
            raise ValueError("找不到关联学习项。")
        page = store.for_item_page(cid, offset=offset, limit=limit)
        if offset and offset >= page["total"]:
            offset = max(0, (page["total"] - 1) // limit * limit)
            page = store.for_item_page(cid, offset=offset, limit=limit)
        shell.navigate(
            runtime,
            "item_examples",
            f"例句 · {item.get('title', cid)}",
            {"content_id": cid, "title": item.get("title", cid), **page_payload(page, offset, limit)},
            view_key=("item_examples", (cid, offset, limit)),
            replace=bool(params.get("in_place", False)),
        )

    def open_detail(runtime: WebRuntime, params: dict[str, Any]) -> None:
        eid = str(params.get("id") or "")
        service, store = services(runtime)
        lexical = params.get("lexical") is True
        rec = service.resolve_lexical_example(runtime.repo.get_example(eid)) if lexical else store.get(eid)
        if not rec:
            raise ValueError("未找到该例句。")
        shell.navigate(
            runtime,
            "example_detail",
            "例句详情",
            {"example": to_jsonable(rec)},
            view_key=("example_detail", (eid, lexical)),
            replace=bool(params.get("in_place", False)),
        )

    def open_editor(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("content_id") or "")
        eid = params.get("id")
        _, store = services(runtime)
        existing = store.get(str(eid)) if eid else None
        if eid and existing is None:
            raise ValueError("未找到待编辑的例句。")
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
            raise ValueError("请先输入日语例句。")
        spans, hint = params.get("spans"), params.get("hint")
        if not cid or not isinstance(spans, list) or not isinstance(hint, dict):
            raise ValueError("请指定关联学习项、强调片段与提示。")
        _, store = services(runtime)
        store.add_example(japanese, chinese, cid, spans, hint, example_id=params.get("id") or None)
        shell.bump_content_generation()
        shell.toast("例句已保存。")
        open_for_item(runtime, {"id": cid, "in_place": True})

    def open_lexical_library(runtime: WebRuntime, params: dict[str, Any]) -> None:
        query = str(params.get("query") or "").strip()
        offset = max(0, int(params.get("offset", 0)))
        selected_state = str(params.get("state") or "all")
        if selected_state not in LEXICAL_STATES.values():
            raise ValueError("词典例句筛选条件无效。")
        service = ExampleAppService(runtime.store, runtime.learning_store, repo=runtime.repo)
        page = service.load_lexical_library_page(query, selected_state, offset)
        available = runtime.repo.lexical_review is not None
        shell.navigate(
            runtime,
            "lexical_example_library",
            "词典例句库",
            {"query": query, "state": selected_state, "available": available,
             "message": "" if available else "当前资料包没有词典例句审核索引。",
             **page_payload(page, offset, 10, rows="rows")},
            view_key=("lexical_example_library", (query, selected_state, offset)),
            replace=bool(params.get("in_place", False)),
        )

    def rebuild_library(runtime: WebRuntime, identity: tuple[str, int, int]) -> None:
        query, offset, limit = identity
        open_library(runtime, {"query": query, "offset": offset, "limit": limit, "in_place": True})

    def rebuild_linked(runtime: WebRuntime, identity: tuple[str, int, int]) -> None:
        cid, offset, limit = identity
        open_for_item(runtime, {"id": cid, "offset": offset, "limit": limit, "in_place": True})

    def rebuild_detail(runtime: WebRuntime, identity: tuple[str, bool]) -> None:
        eid, lexical = identity
        open_detail(runtime, {"id": eid, "lexical": lexical, "in_place": True})

    shell.register_rebuilder("example_library", rebuild_library)
    shell.register_rebuilder("item_examples", rebuild_linked)
    shell.register_rebuilder("example_detail", rebuild_detail)
    shell.register_action("examples.library", open_library)
    shell.register_action("examples.for_item", open_for_item)
    shell.register_action("examples.detail", open_detail)
    shell.register_action("examples.editor_open", open_editor)
    shell.register_action("examples.editor_save", save_example)
    shell.register_action("examples.lexical_library", open_lexical_library)

"""Web handlers for Browse, Library, Dictionary, Question Bank & Records.

Covers: practice_hub, romaji_tool, learning_library, learning_detail (+swipe),
learning_sources, learning_dependencies, kana, kana_detail (+origin images & audio),
kana_readings, words, word_detail (+pitch), word_references, character_catalog,
character_readings, source, question_bank_lessons/item/detail (strictly read-only +swipe),
records_browse/item_detail/kana_detail (strictly read-only +swipe),
learning_data, learning_records, progress, cards, card_detail.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ..app_views.display import CARD_STATES, WORD_COLLECTION_MAP, build_kanji_detail_model
from ..app_views.service import BrowseService, CardsViewService, PitchSettingsService, ProgressResetService
from ..audio_overview import kana_audio_choices
from ..browse_bank.model import ALL_FAMILIES, ALL_KINDS
from ..browse_bank.service import QuestionBankService, ReadOnlyRecordsService
from ..detail_content import dialect_entry, sense_entries
from ..detail_enrichment import history_entries, japanese_entries, reference_entries, source_cards
from ..enrichment_presentation import external_word_blocks, historical_blocks, word_enrichment_blocks
from ..kana_audio import kana_audio_plan
from ..kanji_profiles import (
    CATEGORY_ALL,
    COMPARISON_CATEGORIES,
    SCOPE_ALL,
    SCOPE_COURSE,
    SCOPE_HISTORICAL,
    get_kanji_profile,
    has_kanji_profiles,
    kanji_catalog_caption,
    kanji_profiles_metadata,
    search_kanji_catalog,
    word_form_variants,
)
from ..learning.service import LearningViewService
from ..learning_content import get_learning_item, learning_items
from ..practice_round import restart as restart_main_round
from ..presentation import CATEGORY_LABELS, origin_source_ids, payload
from ..records.service import RecordsService
from ..romaji_input import convert_romaji
from ..swipe_navigation import adjacent_ids
from .actor import WebRuntime
from .serialize import serialize_lesson_diagram, serialize_pitch_block, to_jsonable
from .shell import WebShellController


@dataclass
class _BrowseState:
    library_ids: list[str] = field(default_factory=list)
    kanji_ids: tuple[str, ...] = ()
    kanji_filter: tuple[str, str, str, bool] | None = None
    bank_lesson_ids: list[str] = field(default_factory=list)
    bank_item_entries: tuple[dict[str, Any], ...] = ()
    bank_item_cid: str = ""


def _page_integer(value: Any) -> int:
    """Accept only integer values or signed decimal text, never lossy coercion."""
    if type(value) is int:
        n = value
    elif isinstance(value, str):
        text = value.strip()
        digits = text[1:] if text.startswith(("+", "-")) else text
        if not digits.isascii() or not digits.isdecimal():
            raise ValueError("invalid page argument")
        n = int(text, 10)
    else:
        raise ValueError("invalid page argument")
    if not -(1 << 63) <= n < (1 << 63):
        raise ValueError("page argument out of range")
    return n


def _swipe_meta(sequence: Sequence[str], current_id: str, action: str,
                extra: dict[str, Any] | None = None) -> dict[str, Any] | None:
    idx, total, prev_id, next_id = adjacent_ids(sequence, current_id)
    if idx < 0 or total < 2:
        return None
    return {
        "index": idx,
        "total": total,
        "prev_id": prev_id,
        "next_id": next_id,
        "action": action,
        "params": dict(extra or {}),
    }


def register_browse_handlers(shell: WebShellController) -> None:
    state = _BrowseState()

    # --- Practice Hub & Romaji Tool ---

    def show_practice_hub(runtime: WebRuntime, _identity: Any = None) -> None:
        pending_main = runtime.store.load_session_progress(lane="main", lazy_questions=True)
        pending_word = runtime.store.load_session_progress(lane="word_romaji", lazy_questions=True)
        shell.navigate(
            runtime,
            "practice_hub",
            "练习",
            {
                "has_main_pending": bool(pending_main and not pending_main.get("completed")),
                "word_remaining": runtime.word_drill_remaining(pending_word),
                "tts_ready": bool(runtime.platform.tts_ready),
            },
            view_key=("show_practice_hub", None),
            replace=True,
        )

    def show_romaji_tool(runtime: WebRuntime, params: dict[str, Any]) -> None:
        source = str(params.get("source") or "")
        script = str(params.get("script") or "hiragana")
        convention = str(params.get("convention") or "keyboard")
        if script not in {"hiragana", "katakana"}:
            script = "hiragana"
        if convention not in {"keyboard", "reading"}:
            convention = "keyboard"
        final = params.get("final", False)
        if type(final) is not bool:
            shell.toast("输入结束标志无效，请重新确认。")
            return
        converted = convert_romaji(source, script=script, convention=convention, final=final) if source else {"text": "", "pending": "", "complete": True}
        shell.navigate(
            runtime,
            "romaji_tool",
            "罗马音转假名",
            {
                "source": source,
                "script": script,
                "convention": convention,
                "result": converted,
            },
            view_key=("romaji_tool", None),
            replace=bool(params.get("in_place", False)),
        )

    # --- Learning Library & Detail ---

    def show_learning_library(runtime: WebRuntime, params: dict[str, Any] | None = None) -> None:
        opts = params if isinstance(params, dict) else {}
        family = str(opts.get("family") or "全部")
        query = str(opts.get("query") or "")
        category = str(opts.get("category") or "全部分类")
        library = str(opts.get("library") or "全部库")
        try:
            offset = max(0, _page_integer(opts.get("offset", 0)))
        except ValueError:
            shell.toast("分页参数无效，请重新翻页。")
            return
        lsvc = LearningViewService(runtime.store, runtime.learning_store, repo=runtime.repo)
        loaded = lsvc.items_available(family=None if family == "全部" else family, list_catalogue=learning_items)
        model = lsvc.build_library_page_model(
            loaded,
            family=family,
            offset=offset,
            query=query,
            category=category,
            library=library,
        )
        # The model has already normalized the filters and clamped the page.
        filters = {
            "family": model.family, "query": model.query,
            "category": model.category, "library": model.library,
            "offset": model.page_feedback_fragment["offset"],
        }
        state.library_ids = [str(row.item["id"]) for row in model.entries]
        shell.navigate(
            runtime,
            "learning_library",
            "学习库",
            {
                "model": to_jsonable(model),
                "filters": filters,
            },
            view_key=("show_learning_library", filters.copy()),
            replace=True,
        )

    def show_learning_detail(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("id") or "")
        in_place = params.get("in_place", False)
        if type(in_place) is not bool:
            shell.toast("详情打开方式无效，请重新选择。")
            return
        item = runtime.learning_store.get_item(cid) or get_learning_item(cid)
        if not item:
            shell.toast("未找到该学习条目。")
            return
        enrolled = runtime.learning_store.get_item(cid) is not None
        dep_status = runtime.learning_store.prerequisite_status(cid) if enrolled else None
        diagram = serialize_lesson_diagram(
            item.get("diagram"),
            width=min(560, runtime.platform.capabilities.viewport_width - 32),
            font_scale=runtime.platform.capabilities.font_scale,
        )
        swipe = _swipe_meta(state.library_ids, cid, "browse.learning_detail")
        kanji_variants = (
            word_form_variants(str(item.get("title") or ""))
            if item.get("family") == "word"
            else None
        )
        shell.navigate(
            runtime,
            "learning_detail",
            str(item.get("title") or cid),
            {
                "item": to_jsonable(item),
                "enrolled": enrolled,
                "dependency_status": to_jsonable(dep_status),
                "diagram": diagram,
                "kanji_supplement": kanji_variants.to_dict() if kanji_variants is not None else None,
            },
            view_key=("learning_detail", cid),
            replace=in_place,
            swipe=swipe,
        )

    def enroll_learning_item(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("id") or "")
        if not cid:
            return
        svc = runtime.study_path_service()
        entry_id = next((eid for eid, e in svc.entries.items() if e.get("content_id") == cid), None)
        if entry_id:
            svc.add_entries([entry_id], start_learning=True)
            restart_main_round(runtime.store)
            shell.bump_content_generation()
            shell.toast("已加入学习。")
            show_learning_detail(runtime, {"id": cid, "in_place": True})
        else:
            shell.toast("该条目不在当前学习路线中。")

    def show_learning_sources(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("id") or "")
        item = runtime.learning_store.get_item(cid) or get_learning_item(cid) or {}
        src_ids = list(item.get("source_ids") or ())
        sources = [runtime.source_map[sid] for sid in src_ids if sid in runtime.source_map]
        shell.navigate(
            runtime,
            "learning_sources",
            f"资料来源 · {item.get('title', cid)}",
            {"content_id": cid, "sources": to_jsonable(sources)},
            view_key=("learning_sources", cid),
        )

    def show_learning_dependencies(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("id") or "")
        item = runtime.learning_store.get_item(cid) or get_learning_item(cid) or {}
        status = runtime.learning_store.prerequisite_status(cid)
        shell.navigate(
            runtime,
            "learning_dependencies",
            f"前置依赖 · {item.get('title', cid)}",
            {"content_id": cid, "title": item.get("title", cid), "status": to_jsonable(status)},
            view_key=("learning_dependencies", cid),
        )

    # --- Kana Table & Detail ---

    def show_kana_list(runtime: WebRuntime, params: dict[str, Any]) -> None:
        filter_val = str(params.get("filter") or "基础假名（含浊音、半浊音）")
        items = BrowseService(runtime.repo).kana_items(filter_val)
        filters = ["基础假名（含浊音、半浊音）", "全部假名", *CATEGORY_LABELS.values()]
        shell.navigate(
            runtime,
            "kana",
            "假名表",
            {
                "filter": filter_val,
                "filters": list(dict.fromkeys(filters)),
                "items": [
                    {
                        "id": it["id"],
                        "hiragana": it.get("hiragana") or "",
                        "katakana": it.get("katakana") or "",
                        "romaji": it.get("romaji") or "",
                        "category": it.get("category") or "",
                        "category_label": CATEGORY_LABELS.get(it.get("category", ""), it.get("category", "")),
                    }
                    for it in items
                ],
            },
            view_key=("kana", filter_val),
            replace=bool(params.get("in_place", False)),
        )

    def _visible_ids(list_page: str, detail_page: str) -> list[str]:
        # Back restores the page payload without re-running the list handler.
        if shell.page == list_page:
            listing = shell.payload
        elif shell.page == detail_page:
            for frame in reversed(shell.back_stack.pages):
                if frame.name == detail_page:
                    continue
                if frame.name != list_page or not isinstance(frame.content, dict):
                    return []
                listing = frame.content.get("payload") or {}
                break
            else:
                return []
        else:
            return []
        return [str(item["id"]) for item in listing.get("items", ())]

    def show_kana_detail(runtime: WebRuntime, params: dict[str, Any]) -> None:
        kana_id = str(params.get("id") or "")
        in_place = bool(params.get("in_place", False))
        kana_ids = _visible_ids("kana", "kana_detail")
        if shell.page == "kana" and kana_id not in kana_ids:
            return
        item = runtime.repo.get_kana(kana_id)
        if not item:
            shell.toast("未找到该假名。")
            return
        data = {**(payload(item) or {}), **item}
        plan = kana_audio_plan(item)
        choices = kana_audio_choices(item, (), (), available=lambda _a: False)
        origins = [
            {
                "script": img.script,
                "han_character": img.han_character,
                "label": img.label,
                "url": f"/api/origin-image/{img.path.name}",
                "review_note": img.review_note,
                "width": img.width,
                "height": img.height,
            }
            for img in runtime.origin_images.for_kana(item)
        ] if hasattr(runtime.origin_images, "for_kana") else []
        words = runtime.repo.kana_words(kana_id, limit=12)
        src_ids = origin_source_ids(data)
        sources = [runtime.source_map[sid] for sid in src_ids if sid in runtime.source_map]
        swipe = _swipe_meta(kana_ids, kana_id, "browse.kana_detail")
        shell.navigate(
            runtime,
            "kana_detail",
            f"{item.get('hiragana') or ''} {item.get('katakana') or ''} · {item.get('romaji') or ''}".strip(),
            {
                "item": to_jsonable(data),
                "audio_text": plan.text if plan.playable else "",
                "audio_label": plan.label,
                "audio_choices": to_jsonable(choices),
                "origin_images": origins,
                "words": [
                    {"id": w["id"], "form": w.get("form", ""), "reading": w.get("reading", ""), "gloss": w.get("gloss", "")}
                    for w in words
                ],
                "sources": to_jsonable(sources),
            },
            view_key=("kana_detail", kana_id),
            replace=in_place,
            swipe=swipe,
        )

    def show_kana_readings(runtime: WebRuntime, params: dict[str, Any]) -> None:
        kana_id = str(params.get("id") or "")
        item = runtime.repo.get_kana(kana_id)
        if not item:
            shell.toast("未找到该假名。")
            return
        data = {**(payload(item) or {}), **item}
        blocks = [{"title": title, "lines": [str(part) for part in parts]} for title, parts in historical_blocks(data)]
        dialects = [to_jsonable(dialect_entry(d)) for d in data.get("dialect_readings", ())]
        shell.navigate(
            runtime,
            "kana_readings",
            f"历史与方言读音 · {item.get('hiragana') or item.get('katakana') or kana_id}",
            {"kana_id": kana_id, "historical": blocks, "dialects": dialects},
            view_key=("kana_readings", kana_id),
        )

    # --- Words Dictionary & Detail ---

    def show_words_list(runtime: WebRuntime, params: dict[str, Any]) -> None:
        query = str(params.get("query") or "")
        collection = str(params.get("collection") or next(iter(WORD_COLLECTION_MAP)))
        try:
            offset = max(0, _page_integer(params.get("offset", 0)))
        except ValueError:
            shell.toast("分页参数无效，请重新翻页。")
            return
        page = BrowseService(runtime.repo).word_page(query=query, collection_label=collection, offset=offset, limit=30)
        items = page["words"]
        has_next = page["has_next"]
        shell.navigate(
            runtime,
            "words",
            "词典浏览",
            {
                "query": query,
                "collection": collection,
                "collections": list(WORD_COLLECTION_MAP.keys()),
                "offset": offset,
                "total": None if has_next or (offset and not items) else offset + len(items),
                "has_previous": offset > 0,
                "has_next": has_next,
                "items": [
                    {"id": w["id"], "form": w.get("form", ""), "reading": w.get("reading", ""), "gloss": w.get("gloss", "")}
                    for w in items
                ],
            },
            view_key=("words", f"{collection}:{query}:{offset}"),
            replace=bool(params.get("in_place", False)),
        )

    def show_word_detail(runtime: WebRuntime, params: dict[str, Any]) -> None:
        word_id = str(params.get("id") or "")
        in_place = bool(params.get("in_place", False))
        word = runtime.repo.get_word(word_id)
        if not word:
            shell.toast("未找到该词条。")
            return
        data = {**(payload(word) or {}), **word}
        pitch_prefs = PitchSettingsService(runtime.store).preferences()
        pitch = serialize_pitch_block(data, pitch_prefs)
        senses = to_jsonable(sense_entries(data))
        enrichment = [{"title": t, "text": "".join(str(x) for x in parts)} for t, parts in word_enrichment_blocks(data)]
        external = [{"title": t, "text": "".join(str(x) for x in parts)} for t, parts in external_word_blocks(data)]
        examples = data["examples"]  # ContentRepository.get_word uses the reviewed word_examples service.
        kanji_variants = word_form_variants(str(word.get("form") or ""))
        swipe = _swipe_meta(_visible_ids("words", "word_detail"), word_id, "browse.word_detail")
        shell.navigate(
            runtime,
            "word_detail",
            str(word.get("form") or word.get("reading") or word_id),
            {
                "word": to_jsonable(data),
                "pitch": pitch,
                "senses": senses,
                "enrichment": enrichment,
                "external": external,
                "examples": to_jsonable(examples),
                "kanji_supplement": kanji_variants.to_dict() if kanji_variants is not None else None,
            },
            view_key=("word_detail", word_id),
            replace=in_place,
            swipe=swipe,
        )

    def show_word_references(runtime: WebRuntime, params: dict[str, Any]) -> None:
        word_id = str(params.get("id") or "")
        word = runtime.repo.get_word(word_id) or {}
        data = {**(payload(word) or {}), **word}
        shell.navigate(
            runtime,
            "word_references",
            f"词源与参考 · {word.get('form', word_id)}",
            {
                "word_id": word_id,
                "references": to_jsonable(reference_entries(data)),
                "japanese": to_jsonable(japanese_entries(data)),
                "history": to_jsonable(history_entries(data)),
                "sources": to_jsonable(source_cards(data, runtime.source_map)),
            },
            view_key=("word_references", word_id),
        )

    def show_source(runtime: WebRuntime, params: dict[str, Any]) -> None:
        sid = str(params.get("id") or "")
        src = runtime.source_map.get(sid)
        if not src:
            shell.toast("未找到该资料来源。")
            return
        shell.navigate(
            runtime,
            "source",
            str(src.get("title") or "资料来源"),
            {"source": to_jsonable(src)},
            view_key=("source", sid),
        )

    # --- Kanji Catalog & Detail ---

    def show_character_catalog(runtime: WebRuntime, params: dict[str, Any] | None = None) -> None:
        opts = params if isinstance(params, dict) else {}
        scope = str(opts.get("scope") or (SCOPE_COURSE if has_kanji_profiles() else SCOPE_HISTORICAL))
        category = str(opts.get("category") or CATEGORY_ALL)
        query = str(opts.get("query") or "")
        try:
            offset = max(0, _page_integer(opts.get("offset", 0)))
            limit = max(1, min(100, _page_integer(opts.get("limit", 30))))
        except ValueError:
            shell.toast("分页参数无效，请重新翻页。")
            return
        include_notes = opts.get("include_notes") is True
        historical = runtime.repo.historical_character_ids()
        result = search_kanji_catalog(
            scope=scope,
            category=category,
            query=query,
            historical_chars=historical,
            include_notes=include_notes,
        )
        state.kanji_ids = result.identities
        state.kanji_filter = (scope, category, query, include_notes)
        page_items = result.entries(offset, limit)
        meta = kanji_profiles_metadata()
        scopes = [
            {"key": SCOPE_COURSE, "label": "当前学习包汉字", "count": meta["course_characters"]},
            {"key": SCOPE_ALL, "label": "全部词典汉字", "count": meta["total_characters"]},
            {"key": SCOPE_HISTORICAL, "label": "历史字音汉字", "count": len(historical)},
        ]
        categories = [
            {"key": key, "label": label, "count": result.counts.get(key, 0)}
            for key, label in COMPARISON_CATEGORIES
        ]
        shell.navigate(
            runtime,
            "character_catalog",
            "汉字详解目录" if has_kanji_profiles() else "历史字音目录",
            {
                "scope": scope,
                "scopes": scopes,
                "category": category,
                "categories": categories,
                "query": query,
                "offset": offset,
                "total": len(result.identities),
                "include_notes": include_notes,
                "note_matches": result.note_matches,
                "has_previous": offset > 0,
                "has_next": offset + len(page_items) < len(result.identities),
                "items": [
                    {
                        "character": str(p.get("character") or ""),
                        "caption": kanji_catalog_caption(p),
                        "profile": to_jsonable(p),
                    }
                    for p in page_items
                ],
            },
            view_key=("character_catalog", (scope, category, query, offset, include_notes)),
            replace=bool(opts.get("in_place", False)),
        )

    def _catalog_ids(runtime: WebRuntime) -> Sequence[str]:
        if shell.page == "character_catalog":
            opts = shell.payload
        elif shell.page == "character_readings":
            for frame in reversed(shell.back_stack.pages):
                if frame.name == "character_readings":
                    continue
                if frame.name != "character_catalog" or not isinstance(frame.content, dict):
                    return ()
                opts = frame.content.get("payload") or {}
                break
            else:
                return ()
        else:
            return ()
        if not opts:
            return ()
        # Rebuild the full sequence when Back restores another search.
        # Page offsets limit the display only, never the swipe range.
        key = (opts["scope"], opts["category"], opts["query"], opts["include_notes"])
        if key != state.kanji_filter:
            result = search_kanji_catalog(
                scope=key[0], category=key[1], query=key[2],
                historical_chars=runtime.repo.historical_character_ids(),
                include_notes=key[3],
            )
            state.kanji_ids = result.identities
            state.kanji_filter = key
        return state.kanji_ids

    def show_character_readings(runtime: WebRuntime, params: dict[str, Any]) -> None:
        character = str(params.get("character") or params.get("id") or "").strip()
        if not character:
            shell.toast("未指定汉字。")
            return
        in_place = bool(params.get("in_place", False))
        profile = get_kanji_profile(character)
        detail_model = build_kanji_detail_model(character)
        dialects = [to_jsonable(dialect_entry(d)) for d in runtime.repo.dialects_for_hanzi(character)]
        historical = to_jsonable(runtime.repo.historical_for_hanzi(character))
        variants_raw = runtime.repo.variants_for_hanzi(character)
        related: set[str] = set()
        source_ids: list[str] = []
        for rel in variants_raw:
            related.update([rel["character"], rel["related_character"]])
            source_ids.extend(rel.get("source_ids", ()))
        related.discard(character)
        sources = [runtime.source_map[sid] for sid in dict.fromkeys(source_ids) if sid in runtime.source_map]
        swipe = _swipe_meta(_catalog_ids(runtime), character, "browse.character_readings")
        shell.navigate(
            runtime,
            "character_readings",
            f"汉字详情 · {character}" if profile is not None else f"汉字读音参照 · {character}",
            {
                "character": character,
                "profile": to_jsonable(profile),
                "detail": to_jsonable(detail_model),
                "dialects": dialects,
                "historical": historical,
                "related_characters": sorted(related),
                "sources": to_jsonable(sources),
            },
            view_key=("character_readings", character),
            replace=in_place,
            swipe=swipe,
        )

    # --- Strictly Read-Only Question Bank Browser (zero DB writes!) ---

    def show_bank_lessons(runtime: WebRuntime, params: dict[str, Any]) -> None:
        family = str(params.get("family") or ALL_FAMILIES)
        query = str(params.get("query") or "")
        selected_kind = str(params.get("selected_kind") or ALL_KINDS)
        offset = max(0, int(params.get("offset") or 0))
        svc = QuestionBankService()
        model = svc.list_lessons(family=family, query=query, selected_kind=selected_kind, offset=offset)
        state.bank_lesson_ids = list(model.matched_ids)
        shell.navigate(
            runtime,
            "question_bank_lessons",
            "题库浏览（只读）",
            {"model": to_jsonable(model)},
            view_key=("question_bank_lessons", f"{family}:{selected_kind}:{query}:{offset}"),
            replace=bool(params.get("in_place", False)),
        )

    def show_bank_item(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("id") or "")
        in_place = bool(params.get("in_place", False))
        query = str(params.get("query") or "")
        selected_kind = str(params.get("selected_kind") or ALL_KINDS)
        offset = max(0, int(params.get("offset") or 0))
        svc = QuestionBankService()
        lesson_ids = state.bank_lesson_ids or list(svc.all_lesson_ids())
        model, entries = svc.list_item_questions(
            cid, query=query, selected_kind=selected_kind, offset=offset, lesson_ids=lesson_ids
        )
        state.bank_item_cid = cid
        state.bank_item_entries = entries
        swipe = _swipe_meta(lesson_ids, cid, "bank.open_item")
        title_str = str(getattr(model, "item_title", getattr(model, "title", cid)))
        shell.navigate(
            runtime,
            "question_bank_item",
            f"题库 · {title_str}",
            {"model": to_jsonable(model)},
            view_key=("question_bank_item", cid),
            replace=in_place,
            swipe=swipe,
        )

    def show_bank_detail(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("content_id") or state.bank_item_cid)
        index = int(params.get("index") if "index" in params else params.get("id", 0))
        in_place = bool(params.get("in_place", False))
        svc = QuestionBankService()
        entries = state.bank_item_entries
        if not entries or state.bank_item_cid != cid:
            _, entries = svc.list_item_questions(cid)
            state.bank_item_cid = cid
            state.bank_item_entries = entries
        model = svc.question_detail(cid, entries, index)
        total = len(entries)
        clamped = max(0, min(index, total - 1))
        swipe = (
            {
                "index": clamped,
                "total": total,
                "prev_id": str(clamped - 1) if clamped > 0 else None,
                "next_id": str(clamped + 1) if clamped + 1 < total else None,
                "action": "bank.open_detail",
                "params": {"content_id": cid},
                "prev_label": "上一题",
                "next_label": "下一题",
            }
            if total > 1
            else None
        )
        shell.navigate(
            runtime,
            "question_bank_detail",
            f"题目详情 ({clamped + 1}/{total})",
            {"model": to_jsonable(model), "content_id": cid, "index": clamped},
            view_key=("question_bank_detail", f"{cid}:{clamped}"),
            replace=in_place,
            swipe=swipe,
        )

    # --- Strictly Read-Only Records Browser (zero DB writes!) ---

    def show_records_browse(runtime: WebRuntime, params: dict[str, Any]) -> None:
        tab = str(params.get("tab") or "course")
        query = str(params.get("query") or "")
        status_filter = str(params.get("status_filter") or "")
        offset = max(0, int(params.get("offset") or 0))
        svc = ReadOnlyRecordsService(runtime.store, runtime.learning_store, runtime.repo)
        model = svc.load_page(active_tab=tab, query=query, status_filter=status_filter, offset=offset)
        shell.navigate(
            runtime,
            "records_browse",
            "学习记录浏览（只读）",
            {"model": to_jsonable(model)},
            view_key=("records_browse", f"{tab}:{status_filter}:{query}:{offset}"),
            replace=bool(params.get("in_place", False)),
        )

    def _record_origin() -> dict[str, Any] | None:
        # A restored model holds the full filtered ordering, including zero results.
        if shell.page == "records_browse":
            return shell.payload["model"]
        details = {"records_browse_item_detail", "records_browse_kana_detail"}
        if shell.page in details:
            for frame in reversed(shell.back_stack.pages):
                if frame.name in details:
                    continue
                if frame.name == "records_browse" and isinstance(frame.content, dict):
                    return frame.content["payload"]["model"]
                break
        return None

    def show_records_item_detail(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("id") or "")
        in_place = bool(params.get("in_place", False))
        svc = ReadOnlyRecordsService(runtime.store, runtime.learning_store, runtime.repo)
        origin = _record_origin()
        ids = list(svc.all_course_ids()) if origin is None else origin["matched_course_ids"]
        if origin is not None and cid not in ids:
            return
        model = svc.course_item_detail(
            cid, browse_ids=ids, status_filter=origin["status_filter"] if origin is not None else ""
        )
        swipe = _swipe_meta(ids, cid, "records_browse.open_item")
        shell.navigate(
            runtime,
            "records_browse_item_detail",
            f"记录详情 · {model.title}",
            {"model": to_jsonable(model)},
            view_key=("records_browse_item_detail", cid),
            replace=in_place,
            swipe=swipe,
        )

    def show_records_kana_detail(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("id") or "")
        in_place = bool(params.get("in_place", False))
        svc = ReadOnlyRecordsService(runtime.store, runtime.learning_store, runtime.repo)
        origin = _record_origin()
        ids = list(svc.all_kana_ids()) if origin is None else origin["matched_kana_ids"]
        if origin is not None and cid not in ids:
            return
        model = svc.kana_detail(cid, browse_ids=ids)
        swipe = _swipe_meta(ids, cid, "records_browse.open_kana")
        shell.navigate(
            runtime,
            "records_browse_kana_detail",
            f"假名记录 · {model.title}",
            {"model": to_jsonable(model)},
            view_key=("records_browse_kana_detail", cid),
            replace=in_place,
            swipe=swipe,
        )

    # --- Mutable Records, Progress & Cards Management ---

    def show_learning_records(runtime: WebRuntime, params: dict[str, Any]) -> None:
        offset = max(0, int(params.get("offset") or 0))
        actual_offset, model = RecordsService(runtime.store, runtime.learning_store).load_page(offset=offset)
        shell.navigate(
            runtime,
            "learning_records",
            "课程学习记录",
            {"offset": actual_offset, "model": to_jsonable(model)},
            view_key=("learning_records", actual_offset),
            replace=bool(params.get("in_place", False)),
        )

    def toggle_ability_suspended(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params["content_id"])
        ability = str(params["ability"])
        paused = params.get("paused")
        if type(paused) is not bool:
            shell.toast("请明确选择暂停或恢复，当前记录未更改。")
            return
        offset = max(0, int(params.get("offset") or 0))
        RecordsService(runtime.store, runtime.learning_store).set_suspended(cid, ability, paused)
        shell.toast("已更新能力状态。")
        show_learning_records(runtime, {"offset": offset, "in_place": True})

    def show_progress(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        svc = ProgressResetService(runtime.store, runtime.repo)
        shell.navigate(
            runtime,
            "progress",
            "学习统计与数据",
            {
                "stats": to_jsonable(svc.stats()),
                "recent": [
                    {"title": t, "skill": sk, "rating": r, "when": w}
                    for t, sk, r, w in svc.recent_kana_events(limit=20)
                ],
            },
            view_key=("progress", None),
        )

    def request_clear_data(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        del runtime
        shell.open_dialog(
            dialog_id="confirm_clear_learning_data",
            title="清空学习记录",
            message="将清空当前学习库中的所有复习记录与队列进度，此操作不可撤销。确定继续吗？",
            confirm_label="确定清空",
            cancel_label="取消",
            destructive=True,
            on_response=_on_clear_data_confirm,
        )

    def _on_clear_data_confirm(runtime: WebRuntime, choice: str) -> None:
        if choice == "confirm":
            ProgressResetService(runtime.store, runtime.repo).clear_learning_data()
            shell.bump_content_generation()
            shell.toast("学习记录已清空。")
            show_progress(runtime, {})

    def show_cards(runtime: WebRuntime, params: dict[str, Any]) -> None:
        query = str(params.get("query") or "")
        status_label = str(params.get("status") or next(iter(CARD_STATES)))
        if status_label not in CARD_STATES:
            status_label = next(iter(CARD_STATES))
        offset = max(0, int(params.get("offset") or 0))
        service = CardsViewService(runtime.store, runtime.repo)
        limit = 20
        data = service.list_items(query=query, status_label=status_label, offset=offset, limit=limit)
        if offset and offset >= data["total"]:
            offset = max(0, (data["total"] - 1) // limit * limit)
            data = service.list_items(query=query, status_label=status_label, offset=offset, limit=limit)
        shell.navigate(
            runtime,
            "cards",
            "卡片管理",
            {
                "query": query,
                "status": status_label,
                "statuses": list(CARD_STATES.keys()),
                "offset": offset,
                "data": to_jsonable(data),
            },
            view_key=("cards", (status_label, query, offset)),
            replace=bool(params.get("in_place", False)),
        )

    def show_card_detail(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params.get("id") or "")
        detail = CardsViewService(runtime.store, runtime.repo).detail(cid)
        if not detail:
            shell.toast("未找到该卡片。")
            return
        shell.navigate(
            runtime,
            "card_detail",
            str(detail.get("title") or cid),
            {"content_id": cid, "detail": to_jsonable(detail)},
            view_key=("card_detail", cid),
            replace=bool(params.get("in_place", False)),
        )

    def set_card_status(runtime: WebRuntime, params: dict[str, Any]) -> None:
        cid = str(params["id"])
        action = str(params["action"])
        CardsViewService(runtime.store, runtime.repo).set_status(cid, action)
        shell.bump_content_generation()
        shell.toast("卡片状态已更新。")
        show_card_detail(runtime, {"id": cid, "in_place": True})

    def rebuild_cards(runtime: WebRuntime, identity: tuple[str, str, int]) -> None:
        status, query, offset = identity
        show_cards(runtime, {"status": status, "query": query, "offset": offset, "in_place": True})

    shell.register_rebuilder("cards", rebuild_cards)
    shell.register_rebuilder("show_practice_hub", show_practice_hub)
    shell.register_rebuilder("show_learning_library", show_learning_library)
    shell.register_action("browse.practice_hub", show_practice_hub)
    shell.register_action("browse.romaji_tool", show_romaji_tool)
    shell.register_action("browse.learning_library", show_learning_library)
    shell.register_action("browse.learning_detail", show_learning_detail)
    shell.register_action("browse.learning_enroll", enroll_learning_item)
    shell.register_action("browse.learning_sources", show_learning_sources)
    shell.register_action("browse.learning_dependencies", show_learning_dependencies)
    shell.register_action("browse.kana", show_kana_list)
    shell.register_action("browse.kana_detail", show_kana_detail)
    shell.register_action("browse.kana_readings", show_kana_readings)
    shell.register_action("browse.words", show_words_list)
    shell.register_action("browse.word_detail", show_word_detail)
    shell.register_action("browse.word_references", show_word_references)
    shell.register_action("browse.character_catalog", show_character_catalog)
    shell.register_action("browse.character_readings", show_character_readings)
    shell.register_action("browse.source", show_source)
    shell.register_action("bank.open", show_bank_lessons)
    shell.register_action("bank.open_item", show_bank_item)
    shell.register_action("bank.open_detail", show_bank_detail)
    shell.register_action("records_browse.open", show_records_browse)
    shell.register_action("records_browse.open_item", show_records_item_detail)
    shell.register_action("records_browse.open_kana", show_records_kana_detail)
    shell.register_action("records.open", show_learning_records)
    shell.register_action("records.toggle_suspended", toggle_ability_suspended)
    shell.register_action("progress.open", show_progress)
    shell.register_action("progress.clear_request", request_clear_data)
    shell.register_action("cards.open", show_cards)
    shell.register_action("cards.detail", show_card_detail)
    shell.register_action("cards.set_status", set_card_status)

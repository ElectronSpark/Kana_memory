"""Headless application service for shared & lexical examples.

Owns store/repo queries, session ExampleStore caching via public StudyStore
read_revision/in_transaction (zero _db access), target filtering, lexical review
override assembly and import validation. Imports neither Toga, ui_components nor app.
"""
from __future__ import annotations

from .. import example_store as _example_store
from .. import learning_content as _learning_content
from .. import personal_content_versions as _personal_versions
from .. import personal_graph as _personal_graph
from .. import sentence_annotations as _sentence_annotations
from ..library_search import LessonQuery, PICKER_FIELDS
from ..presentation import payload
from ..previews import _sense_preview
from .display import (
    build_example_sources_model,
    build_sentence_source_items,
    format_lexical_association_caption,
)
from .model import (
    ExampleRuntimeState,
    ExampleSourcesModel,
    LexicalAssociationRow,
    TargetPickerItem,
    TargetPickerPageModel,
)


def _selected_meanings(word: dict, link: dict) -> str:
    data = {**(payload(word) or {}), **word}
    selected = set(link.get("sense_ids", []))
    chinese = {s["sense_id"]: s for s in data.get("chinese_senses", [])}
    return "；".join(
        _sense_preview(sense, number, chinese.get(sense.get("sense_id")))
        for number, sense in enumerate(data.get("senses", []), 1)
        if sense.get("sense_id") in selected
    )


class ExampleAppService:
    """Headless coordinator over StudyStore, LearningStore and ContentRepository."""

    def __init__(self, store, learning_store=None, *, repo=None):
        self.store = store
        self.learning_store = learning_store
        self.repo = repo

    def service_key(self, items: list[dict]) -> tuple:
        return (
            id(self.store),
            tuple((x["id"], x.get("revision")) for x in items),
            self.store.get_setting("personal_content_version_generation_v1", 0),
        )

    def _access_token(self) -> tuple[bool, tuple | None]:
        in_tx = bool(getattr(self.store, "in_transaction", False))
        read_rev = getattr(self.store, "read_revision", None)
        if callable(read_rev) and not in_tx:
            return False, (id(self.store), read_rev(), id(self.learning_store), id(self.repo))
        return in_tx, None

    def get_or_build_example_store(self, rt: ExampleRuntimeState, targets_fn):
        """Return the session's cached ExampleStore, rebuilding only when targets change."""
        transaction, token = self._access_token()
        if token is not None and token == rt.access_token and rt.cache_key is not None:
            return rt.service
        state = (
            id(self.store),
            id(self.learning_store),
            id(self.repo),
            _example_store.targets_state(self.store, self.learning_store),
        )
        if rt.cache_key is not None and state == rt.targets_state:
            if not transaction:
                rt.access_token = token
            return rt.service
        value = self.store.get_setting(_example_store.SETTING, None)
        reference_ids = {reference["target_id"] for reference in (value or {}).get("references", [])}
        items = targets_fn(reference_ids=reference_ids, views=True)
        lexical_review = getattr(self.repo, "lexical_review", None)
        if transaction:
            # Never publish a catalogue containing uncommitted lessons or custom references.
            rt.access_token = None
            return _example_store.ExampleStore(self.store, self.learning_store, items, lexical_review=lexical_review)
        key = self.service_key(items)
        if rt.cache_key != key:
            rt.service = _example_store.ExampleStore(
                self.store, self.learning_store, items, lexical_review=lexical_review
            )
            rt.cache_key = key
        rt.targets_state = state
        rt.access_token = token
        return rt.service

    def prewarm_reference_ids(self) -> set[str]:
        value = self.store.get_setting(_example_store.SETTING, None)
        return {reference["target_id"] for reference in (value or {}).get("references", [])}

    def adopt_prewarmed_service(self, rt: ExampleRuntimeState, repo, state, service) -> bool:
        in_tx = bool(getattr(self.store, "in_transaction", False))
        current = (
            id(self.store),
            id(self.learning_store),
            id(repo),
            _example_store.targets_state(self.store, self.learning_store),
        )
        if rt.cache_key is not None or in_tx or current[3] != state or self.repo is not repo:
            return False
        service.attach(self.store, self.learning_store, lexical_review=getattr(repo, "lexical_review", None))
        rt.service = service
        rt.cache_key = self.service_key(list(service.items.values()))
        rt.targets_state = current
        rt.access_token = None
        return True

    def prompt_display_preferences_raw(self) -> dict:
        return self.store.get_setting("prompt_display_v1", {})

    def filter_picker_targets(
        self,
        query: str,
        available_items: list[dict],
        *,
        offset: int = 0,
        page_size: int = 12,
    ) -> TargetPickerPageModel:
        unavailable = self.store.library_unavailable_ids()  # no new links to them
        search = LessonQuery(query, fields=PICKER_FIELDS)
        matched = [x for x in available_items if x["id"] not in unavailable and search.matches(x)]
        # Filtering can remove the last page while the picker is open.
        offset = max(0, offset)
        if offset >= len(matched):
            offset = ((len(matched) - 1) // page_size) * page_size if matched and page_size > 0 else 0
        slice_items = tuple(
            TargetPickerItem(target_id=item["id"], title=item["title"])
            for item in matched[offset : offset + page_size]
        )
        return TargetPickerPageModel(
            query=query,
            items=slice_items,
            total=len(matched),
            offset=offset,
            has_prev=bool(offset),
            has_next=offset + page_size < len(matched),
        )

    def sentence_source_items(self, text: str):
        return build_sentence_source_items(
            _sentence_annotations.annotation_pending(text),
            _sentence_annotations.annotation_sources(text),
        )

    def load_example_sources(self, example_id: str, example_store) -> ExampleSourcesModel:
        example = example_store.get(example_id)
        sources = {x["id"]: x for x in _learning_content.learning_sources()}
        snapshots = example.get("lexical_provenance", [])
        snapshot_ids = {snapshot["review_id"] for snapshot in snapshots}
        local_review_ids: set[str] = set()
        if self.repo and getattr(self.repo, "lexical_review", None):
            for key in dict.fromkeys([*example.get("lexical_review_ids", []), *snapshot_ids]):
                local = self.repo.get_example(key)
                if local and local.get("review"):
                    local_review_ids.add(key)
        return build_example_sources_model(
            example,
            sentence_items=self.sentence_source_items(example["text"]),
            learning_sources_map=sources,
            local_review_ids=local_review_ids,
        )

    def prepare_import_preview(self, raw_text: str, known_targets: set[str]) -> dict:
        candidate = _example_store.parse_pack(raw_text, known_targets=known_targets, require_status=True)
        # LLM/external proposals remain inert until this visible preview is explicitly accepted.
        if candidate["status"] == "draft":
            candidate["status"] = "reviewed"
            _example_store.validate_pack(candidate)
        return candidate

    def resolve_lexical_example(self, example: dict | None) -> dict | None:
        return _personal_versions.resolve(self.store, example, kind="lexical_example")

    def load_lexical_detail(self, identity: str, example_store) -> dict | None:
        example = self.resolve_lexical_example(self.repo.get_example(identity))
        if not example or not example.get("review"):
            return None
        review = example["review"]
        associations: list[LexicalAssociationRow] = []
        grouped: dict[str, list[dict]] = {}
        for link in review["associations"]:
            if link["status"] != "rejected":
                grouped.setdefault(link["entry_id"], []).append(link)
        for links in grouped.values():
            confirmed = [a for a in links if a["status"] in {"confirmed", "corrected"}]
            visible = confirmed or links
            link = dict(visible[0], sense_ids=list(dict.fromkeys(
                sense for association in visible for sense in association.get("sense_ids", [])
            )))
            if len({a.get("resolved_reading") for a in visible}) > 1:
                link["resolved_reading"] = ""
            word = self.repo.get_word(link["entry_id"])
            if not word:
                continue
            meaning = _selected_meanings(word, link)
            caption = format_lexical_association_caption(
                word["form"], meaning, link["status"], link.get("resolved_reading")
            )
            associations.append(
                LexicalAssociationRow(caption=caption, study_end=len(word["form"]), word_id=word["id"])
            )
        shared_id = example.get("personal_shared_example_id") or _example_store.example_id_for(example["text"])
        has_shared = bool(example_store.get(shared_id))
        return {
            "example": example,
            "associations": associations,
            "shared_id": shared_id if has_shared else None,
        }

    def load_lexical_library_page(self, query: str, state: str, offset: int) -> dict:
        overrides: dict[str, dict] = {}
        changed = set(_personal_versions.changed_resources(self.store)) | {
            ("lexical_example", identity) for identity in _personal_graph.affected_lexical_ids(self.store)
        }
        for kind, identity in changed:
            if kind != "lexical_example":
                continue
            current = self.resolve_lexical_example(self.repo.get_example(identity))
            if current:
                overrides[identity] = {
                    "search_text": "\n".join(
                        [current["text"], current.get("chinese_translation", ""), current.get("reading", "")]
                    ),
                    "readings": [current.get("reading", "")],
                    "state": "uncertain" if current.get("personal_content_unavailable") else current["review_state"],
                }
        page = self.repo.reviewed_example_page(query, state, offset, display_overrides=overrides)
        resolved_rows = [self.resolve_lexical_example(row) for row in page["rows"]]
        return {"total": page["total"], "rows": resolved_rows}

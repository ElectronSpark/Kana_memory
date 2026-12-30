"""Headless application service for material study, references and share inbox.

Imports neither Toga nor ui_components nor app. Store-backed workflows live here
so UI mixins hold zero store access and zero direct app state.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import re
from typing import Any

from .. import (
    material_eligibility,
    material_input,
    material_pretest,
    material_qualification,
    material_reference,
    material_senses,
)
from ..ai_ui_state import AI_FORM_SETTING
from ..diagnostic_events import record_error
from ..draft_debounce import is_database_locked, persist_with_lock_notice
from ..material_admission import MaterialAdmissionStore
from ..material_share import MaterialShareStore
from ..material_study import MaterialStudyStore
from . import display
from .model import EnrollmentActionModel, MaterialActionsModel


def classify_selection_lock(error: Exception) -> bool:
    """A lock timeout on an explicit material selection/admission save."""
    if not is_database_locked(error):
        return False
    record_error("material_selection", "save", error)
    return True


def classify_reference_commit_lock(error: Exception) -> bool:
    """A lock timeout on a reference source or claim commit."""
    if not is_database_locked(error):
        return False
    record_error("material_reference_draft", "commit", error)
    return True


def record_material_input_error(phase: str, error: Exception) -> None:
    record_error("material_input", phase, error)


@dataclass(frozen=True)
class ActionsSummary:
    model: MaterialActionsModel
    extension: dict[str, Any] | None


@dataclass(frozen=True)
class ReferencesOverview:
    proposal: dict[str, Any]
    latest: dict[str, Any]
    sources: list[dict[str, Any]]
    claim_rows: list[dict[str, Any]]
    has_sense_options: bool


@dataclass(frozen=True)
class ReferenceClaimLoaded:
    expected: dict[str, Any]
    claim: dict[str, Any]
    draft_key: str
    draft: dict[str, Any]
    sources: list[dict[str, Any]]
    old: dict[str, Any] | None
    check_items: dict[str, str]
    model_note: str | None


def _reader_fragment(text, spans):
    """Locate exactly the reviewed ranges, including repeated and discontinuous forms."""
    from .model import ReaderFragment

    cursor = 0
    pieces = []
    fixed = []
    quotes = []
    for span in spans:
        if not isinstance(span, dict):
            return None
        start, end = span.get("start"), span.get("end")
        if (type(start) is not int or type(end) is not int or not cursor <= start < end <= len(text)
                or text[start:end] != span.get("quote")):
            return None
        quotes.append(text[start:end])
        fixed.append(text[cursor:start])
        pieces.extend((text[cursor:start], "【", text[start:end], "】"))
        cursor = end
    if not quotes:
        return None
    fixed.append(text[cursor:])
    masked = ""
    if (not any(mark in text for mark in ("【", "】", "＿", "__"))
            and any(c.isalnum() for part in fixed for c in part)
            and all(any(c.isalnum() for c in quote) for quote in quotes)):
        masked = "＿＿".join(fixed)
    return ReaderFragment("…".join(quotes), "".join(pieces) + text[cursor:], masked)


class MaterialAppService:
    """Coordinates store operations for material study, references and share inbox."""

    def __init__(self, store, learning_store=None, *, repo=None, example_store_getter=None):
        self.store = store
        self.learning_store = learning_store
        self.repo = repo
        self._example_store_getter = example_store_getter

    def _examples(self):
        return self._example_store_getter() if callable(self._example_store_getter) else self._example_store_getter

    def study_store(self) -> MaterialStudyStore:
        return MaterialStudyStore(self.store, self.learning_store, repo=self.repo, examples=self._examples())

    def share_store(self) -> MaterialShareStore:
        return MaterialShareStore(self.store)

    def reference_store(self) -> material_reference.MaterialReferenceStore:
        return material_reference.MaterialReferenceStore(self.store)

    def sense_store(self) -> material_senses.MaterialSenseStore:
        return material_senses.MaterialSenseStore(self.store, repo=self.repo)

    def admission_store(self) -> MaterialAdmissionStore:
        return MaterialAdmissionStore(self.study_store())

    # --- Share inbox -------------------------------------------------------------------------------------

    def ingest_shared_materials(self, incoming) -> list[str]:
        return self.share_store().ingest(incoming)

    def list_active_shared_materials(self) -> list[dict[str, Any]]:
        return [row for row in self.share_store().list() if row["status"] != "discarded"]

    def discard_shared_material(self, identity: str) -> None:
        self.share_store().discard(identity)

    # --- Input selection & UTF-8 file import -------------------------------------------------------------

    def selection_scope_caption(self, text: str, *, draft_key: str) -> str:
        try:
            selection = material_input.current_selection(self.store, text, draft_key=draft_key)
            return display.selection_scope_caption(text, selection, material_input.selected_text(selection))
        except ValueError as exc:
            return str(exc)

    def validate_full_selection(self, text: str) -> dict[str, Any]:
        return material_input.select_ranges(text, [(0, len(text))])

    def current_selection_or_empty(self, text: str, *, draft_key: str) -> dict[str, Any]:
        try:
            return material_input.current_selection(self.store, text, draft_key=draft_key)
        except ValueError:
            return {"spans": []}

    def paragraph_ranges(self, text: str) -> list[tuple[int, int]]:
        return material_input.paragraph_ranges(text)

    def clip_deck(self):
        from .clips import ClipDeck
        return ClipDeck(self.store)

    def recommend_private_material(self, job, *, limit=4, max_new_targets=2):
        from .production import validate_job
        from .selection import recommend
        from .selection_state import selection_snapshot
        value = validate_job(job)
        ids = [row["id"] for row in value["request"]["catalog"]]
        if self.private_material_catalog(ids) != value["request"]["catalog"]:
            raise ValueError("课程修订已变化，请先重新审校材料。")
        learning = self.learning_store
        if learning is not None and learning.store is not self.store:
            raise ValueError("学习证据不属于当前档案。")
        snapshot = selection_snapshot(ids, learning)
        rows = recommend(value, snapshot["familiarity"], limit=limit, max_new_targets=max_new_targets,
                         prerequisites=snapshot["prerequisites"], available_ids=snapshot["available_ids"])
        return {"recommendations": rows, "evidence": snapshot}

    def private_material_offer(self, job, data, *, limit=4, max_new_targets=2, required_entry_ids=None):
        from .private_session import make_offer
        if required_entry_ids is not None:
            if not isinstance(required_entry_ids, (list, tuple)):
                raise ValueError("请选择当前材料中的不同片段。")
            required_entry_ids = tuple(required_entry_ids)
            if (not 1 <= len(required_entry_ids) <= 8 or any(not isinstance(x, str) for x in required_entry_ids)
                    or len(set(required_entry_ids)) != len(required_entry_ids)):
                raise ValueError("请选择当前材料中的不同片段。")
        recommendation = self.recommend_private_material(job, limit=limit, max_new_targets=max_new_targets)
        offer = make_offer(job, data, recommendation)
        if required_entry_ids is not None and not set(required_entry_ids).issubset({r["entry_id"] for r in offer["choices"]}):
            raise ValueError("所选片段尚不符合当前先修要求。")
        self._private_material_offer = deepcopy(offer)
        return offer

    def open_private_material_session(self, read_bytes, offer, selected_ids, *, active, checkpoint=None, lookup=None):
        from .private_session import PrivateMaterialSession
        from .selection_state import selection_snapshot
        if offer != getattr(self, "_private_material_offer", None):
            raise ValueError("选材建议已变化，请重新取得建议。")
        expected_offer = deepcopy(offer)
        learning = self.learning_store
        if learning is not None and learning.store is not self.store:
            raise ValueError("学习证据不属于当前档案。")
        def eligible(ids):
            if expected_offer != getattr(self, "_private_material_offer", None):
                return False
            snapshot = selection_snapshot(ids, learning, lookup=lookup)
            return all(snapshot["checks"][cid]["ready"] for cid in ids)
        return PrivateMaterialSession(read_bytes, offer, selected_ids, active=active, eligibility=eligible,
                                      lookup=lookup, checkpoint=checkpoint)

    def private_material_catalog(self, target_ids, *, lookup=None):
        from .catalog_snapshot import current_catalog
        return current_catalog(target_ids, lookup=lookup)

    def private_pack_reader(self, data, *, lookup=None):
        from .pack_reader import open_private_pack
        if lookup is None:
            from ..learning_content import learning_item_view
            lookup = learning_item_view
        return open_private_pack(data, lookup)

    def preview_private_material_import(self, read_job, read_bytes, entry_ids, *, active, lookup=None):
        """Transient selected-excerpt/course preview; never enroll or stage a workflow."""
        from .import_preview import preview_import
        return preview_import(self, read_job, read_bytes, entry_ids, active=active, lookup=lookup)

    def local_source(self):
        return material_input.reader_source(self.store, material_input.LOCAL_READER)

    def save_local_source(self, previous, text):
        if previous != self.local_source():
            raise ValueError("本地原稿已变化，请重新打开。")
        text = material_input.validate_local_source(text)
        # Only the explicit clear action writes the empty string.
        if text and not text.strip():
            raise ValueError("请先粘贴日文。")
        self.store.set_setting(material_input.LOCAL_READER, text)

    def local_reader(self, text: str, draft_key: str):
        from .guides import passage
        from .model import ReaderPage
        lines = passage(text, subtitles=draft_key == material_input.LOCAL_READER)
        initial = 0
        saved = self.store.get_setting(material_input.READER_SETTING, None)
        if saved is not None:
            mark = material_input.validate_reader_mark(saved)
            if mark["anchor"] == material_input.reader_anchor(draft_key, text):
                offset = mark["offset"]
                initial = next((i for i, line in enumerate(lines) if line.start == offset), 0)
                if (lines and lines[0].timestamp and lines[initial].start != offset
                        and any(start == offset for start, _ in material_input.reader_ranges(text))):
                    # A pre-subtitle bookmark could point at the sequence number or timestamp.
                    initial = next((i for i, line in enumerate(lines) if line.start > offset), 0)
        return ReaderPage(lines, initial)

    def bookmark_line(self, draft_key: str, text: str, start: int) -> None:
        if (material_input.reader_source(self.store, draft_key) != text
                or not any(start == a for a, _, _ in material_input.reader_passages(
                    text, subtitles=draft_key == material_input.LOCAL_READER))):
            raise ValueError("原文已修改，请返回重新打开。")
        mark = {"version": 1, "anchor": material_input.reader_anchor(draft_key, text), "offset": start}
        self.store.set_setting(material_input.READER_SETTING, material_input.validate_reader_mark(mark))

    def reader_support(self, text: str):
        """Only reuse this exact example's own aids. No nearby translations or inferred senses."""
        from ..examples.display import build_hint_rows
        from ..natural_translations import natural_translation_for
        from ..order_translations import order_translation_for
        from ..personal_reading import annotation_exclusions
        from ..sentence_annotations import sentence_annotation_plan
        from .model import ReaderSupport

        examples = self._examples()
        if examples is None:
            return None
        example = examples.bundled_for_text(text)
        if (not example or example.get("text") != text or example.get("personal_content_unavailable")
                or example.get("personal_withdrawal_id")):
            return None
        original = example.get("translation") or ""
        personal = example.get("personal_revision")
        translation = original if personal else natural_translation_for(text, original)
        order = None if personal else order_translation_for(text, original, explicit=example.get("order_translation"))
        refs = examples.references(example["id"])
        parts = []
        order_text = (order or {}).get("text", "")
        translations = tuple("".join(t.split()).rstrip("。！？!?") for t in (original, translation, order_text) if t)
        for ref in sorted(refs, key=lambda r: r.get("familiarity", 0)):
            target = ref.get("target") or {}
            if ref.get("personal_withdrawal_id") or target.get("unavailable") or not target.get("title"):
                continue
            spans = ref.get("spans") or ()
            location = _reader_fragment(text, spans)
            if spans and not location:
                continue
            captions = tuple(h.caption for h in build_hint_rows(ref.get("hints") or [])
                             if not any(t and t in "".join(h.caption.split()) for t in translations))
            part = (target["title"], captions[:2])
            candidate = (spans[0]["start"] if location else len(text), part, location)
            if captions and candidate not in parts:
                parts.append(candidate)
            if len(parts) >= 3:
                break
        parts.sort(key=lambda row: row[0])
        hints = tuple(part for _, part, _ in parts)
        locations = tuple(location for _, _, location in parts)
        readings, reading_locations = [], []
        if not personal and not example.get("personal_reading"):
            skip = annotation_exclusions(refs)
            for seg in sentence_annotation_plan(text)["segments"]:
                if (not isinstance(seg, dict) or not isinstance(seg.get("reading"), str)
                        or not seg["reading"].strip() or seg["reading"] == seg.get("surface")):
                    continue
                location = _reader_fragment(text, [dict(start=seg.get("start"), end=seg.get("end"),
                                                        quote=seg.get("surface"))])
                if not location:
                    continue
                if any(seg["start"] < span["end"] and span["start"] < seg["end"] for span in skip):
                    continue
                pair = (seg["surface"], seg["reading"])
                if pair not in readings:
                    readings.append(pair)
                    reading_locations.append(location)
                if len(readings) == 4:
                    break
        reading = "" if (example.get("personal_reading") or {}).get("pending") else example.get("reading") or ""
        result = ReaderSupport(hints, reading, translation, order_text, tuple(readings), locations,
                               tuple(reading_locations))
        return result if hints or readings or reading or translation or result.order else None

    def reader_grammar_hints(self, text: str):
        """Literal matches to named course forms, never a parse or a translation of private text."""
        from ..learning_content import learning_item_views
        if not text.strip() or "【" in text or "】" in text:
            return ()
        matches = {}
        for lesson in learning_item_views("grammar", shared=True):
            if (not str(lesson.get("id", "")).startswith("grammar:") or lesson.get("domain") == "pronunciation"
                    or lesson.get("unavailable") or lesson.get("personal_withdrawal_id")
                    or lesson.get("ai_generated") or not isinstance(lesson.get("title"), str)):
                continue
            head, _, description = lesson["title"].partition("：")
            if not description.strip():
                continue
            for candidate in head.split("／"):
                form = candidate.strip().lstrip("～〜")
                if (not re.fullmatch(r"[ぁ-ゖ一-鿿々]{3,24}", form)
                        or not re.search(r"[ぁ-ゖ]", form) or text.count(form) != 1):
                    continue
                start = text.index(form)
                matches.setdefault((start, start + len(form)), {})[lesson["title"]] = None
        # Prefer the longest marked fragment when titles overlap, keeping all
        # matching senses together instead of picking one on the reader's behalf.
        selected = {}
        for start, end in sorted(matches, key=lambda span: (span[0] - span[1], span[0])):
            if any(start < b and a < end for a, b in selected):
                continue
            location = _reader_fragment(text, [dict(start=start, end=end, quote=text[start:end])])
            if location:
                selected[start, end] = location, tuple(matches[start, end])
            if len(selected) == 3:
                break
        return tuple(selected[k] for k in sorted(selected))

    def reader_word_hints(self, text: str) -> tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...]:
        """Offer dictionary candidates only. A matching spelling cannot establish a sense."""
        if self.repo is None:
            return ()
        groups = []
        for term in material_input.reader_terms(text):
            hits = tuple(dict.fromkeys(word for word in self.reader_dictionary(term) if word[0] == term))
            if hits:
                groups.append((term, hits))
            if len(groups) == 3:
                break
        return tuple(groups)

    def reader_dictionary(self, term: str) -> tuple[tuple[str, str, str], ...]:
        term = term.strip()
        if not term or len(term) > 48 or "\x00" in term:
            raise ValueError("请填写要查的词，最多 48 字。")
        if self.repo is None:
            raise ValueError("本地词库暂不可用。")
        hits = self.repo.word_list_page(term, limit=4)["words"]
        return tuple((row["form"], row.get("display_reading") or row["reading"],
                      row.get("chinese_gloss") or row.get("gloss") or "") for row in hits)

    def save_selection(
        self,
        draft_key: str,
        *,
        expected_text: str,
        full_selection: dict[str, Any],
        chosen_ranges: list[tuple[int, int]] | None,
    ) -> None:
        current = (
            self.store.get_setting(AI_FORM_SETTING, {})
            .get("drafts", {})
            .get(draft_key, {})
            .get("source_text")
        )
        if current != expected_text:
            raise ValueError("原文已修改，请返回重新选择。")
        selected = (
            full_selection
            if chosen_ranges is None
            else material_input.select_ranges(expected_text, chosen_ranges)
        )
        self.store.set_setting(material_input.selection_key(draft_key), selected)

    def decode_material_text(self, data: bytes) -> str:
        return material_input.decode_text(data)

    def save_material_origin(self, text: str, origin: str) -> None:
        material_input.save_origin(self.store, text, origin)

    # --- Material study, pretest & enrollment ------------------------------------------------------------

    def actions_summary(self, identity: str, *, diagnostics) -> ActionsSummary | None:
        study = self.study_store()
        try:
            targets = study.teaching_targets(identity)
            checks = material_eligibility.pretest_targets(
                self.store, identity, repo=self.repo, examples=self._examples()
            )
        except ValueError:
            return None
        has_sense_options = bool(self.sense_store().options(identity))
        if not targets and not checks:
            return ActionsSummary(
                model=display.build_material_actions_model(
                    has_sense_options=has_sense_options,
                    has_targets=False,
                    check_count=0,
                    has_state=False,
                    episode=None,
                    extension_count=0,
                    extra_check_count=0,
                ),
                extension=None,
            )
        state = study.get(identity)
        receipt = material_pretest.get(self.store, identity) or state
        episode = diagnostics.get(receipt["diagnostic_id"]) if receipt and receipt.get("diagnostic_id") else None
        extension = study.extension_preview(identity) if (targets and state) else None
        extra_count = len(material_pretest.added_targets(study, identity)) if receipt else 0
        model = display.build_material_actions_model(
            has_sense_options=has_sense_options,
            has_targets=bool(targets),
            check_count=len(checks),
            has_state=bool(state),
            episode=episode,
            extension_count=len(extension["added_target_ids"]) if extension else 0,
            extra_check_count=extra_count,
        )
        return ActionsSummary(model=model, extension=extension)

    def extend_study(self, identity: str, extension: dict[str, Any]) -> None:
        self.study_store().extend(identity, extension)

    def candidate_fact(self, identity: str, target_id: str) -> dict[str, Any] | None:
        items = material_qualification.targets(
            self.store, identity, repo=self.repo, examples=self._examples()
        )
        return next((item for item in items if item["id"] == target_id), None)

    def verify_candidate_reading(self, identity: str, target_id: str, expected_reading: str) -> str | None:
        items = material_qualification.targets(
            self.store, identity, repo=self.repo, examples=self._examples()
        )
        current = next(
            (row for row in items if row["id"] == target_id and row["reading"] == expected_reading),
            None,
        )
        return current["reading"] if current else None

    def enrollment_action(self, identity: str, *, workflow) -> EnrollmentActionModel:
        study = self.study_store()
        ready = study.enrollment_readiness(identity)
        state = study.get(identity)
        same_targets = state is None or set(ready["target_ids"]) <= set(state["target_ids"])
        if ready["ready"] and same_targets:
            return display.classify_enrollment_action(ready, state)
        if any(row.get("reason") == "not_retained" for row in ready["blocked"]):
            job = workflow.get(identity)
            return display.classify_enrollment_action(ready, state, proposal_id=job["proposal_id"])
        has_admission = any(row["abilities"] for row in MaterialAdmissionStore(study).options(identity))
        return display.classify_enrollment_action(ready, state, has_admission_options=has_admission)

    def admission_options(self, identity: str) -> list[dict[str, Any]]:
        return self.admission_store().options(identity)

    def preview_ability_admission(self, identity: str, selected: dict[str, list[str]]) -> dict[str, Any]:
        return self.admission_store().preview(identity, selected)

    def enroll_ability_admission(self, preview: dict[str, Any]) -> None:
        self.admission_store().enroll(preview)

    def start_pretest(self, identity: str, enabled_kinds, *, append: bool = False) -> dict[str, Any]:
        return self.study_store().start_pretest(identity, enabled_kinds, append=append)

    def present_or_revision(self, identity: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None]:
        study = self.study_store()
        try:
            return study.present(identity), None, None
        except ValueError as exc:
            try:
                revised = study.lesson_revision_preview(identity)
            except ValueError:
                revised = None
            return None, revised, str(exc)

    def refresh_lesson(self, identity: str, revised: dict[str, Any]) -> None:
        self.study_store().refresh_lesson(identity, revised)

    def is_current_lesson(self, identity: str, item_id: str) -> bool:
        current = self.study_store().get(identity)
        pending = (
            next((row for row in current["lessons"] if row["completed_at"] is None), None)
            if current
            else None
        )
        return pending is not None and pending["item"]["id"] == item_id

    def record_lesson_tts(self, identity: str) -> None:
        self.study_store().present(identity, surface="tts")

    def advance_lesson(self, identity: str, item_id: str) -> None:
        self.study_store().advance(identity, item_id)

    def load_enrollment_form(self, identity: str) -> tuple[dict[str, Any], list[tuple[dict[str, Any], bool, frozenset[str]]]]:
        study = self.study_store()
        preview = study.enrollment_preview(identity)
        targets_with_admitted = []
        for item in study.available_targets(identity):
            if item["id"] not in preview["target_ids"]:
                continue
            existing = self.learning_store.get_item(item["id"])
            admitted = frozenset(existing["enrolled_abilities"]) if existing else frozenset()
            targets_with_admitted.append((item, existing is not None, admitted))
        return preview, targets_with_admitted

    def enroll_material(self, identity: str, payload: dict[str, Any]) -> None:
        self.study_store().enroll(identity, payload)

    # --- Senses & secondary reference workspace ----------------------------------------------------------

    def sense_options(self, identity: str) -> list[dict[str, Any]]:
        return self.sense_store().options(identity)

    def choose_sense(self, row: dict[str, Any], source_id: str) -> None:
        self.sense_store().choose(row, source_id)

    def references_overview(self, identity: str, proposal_id: str) -> ReferencesOverview:
        refs = self.reference_store()
        proposal = refs.proposal(proposal_id)
        latest = refs.latest(proposal["id"])
        sources = refs.sources(proposal["id"])
        has_sense_options = bool(self.sense_store().options(identity))
        claim_rows = material_reference.claims(proposal)
        return ReferencesOverview(
            proposal=proposal,
            latest=latest,
            sources=sources,
            claim_rows=claim_rows,
            has_sense_options=has_sense_options,
        )

    def load_reference_source_draft(self, proposal_id: str) -> tuple[str, dict[str, Any]]:
        key = "material_reference_form_v1:" + proposal_id
        return key, self.store.get_setting(key, {})

    def commit_reference_source(
        self,
        proposal_id: str,
        draft_key: str,
        *,
        label: str,
        locator: str,
        text: str,
    ) -> None:
        self.reference_store().add_source(proposal_id, label or "", locator or "", text or "")
        self.store.set_setting(draft_key, {})

    def load_reference_claim_form(
        self,
        proposal_id: str,
        claim_id: str,
        *,
        report: dict[str, Any] | None = None,
    ) -> ReferenceClaimLoaded:
        refs = self.reference_store()
        expected = refs.preview(proposal_id, claim_id)
        claim = expected["claim"]
        draft_key = "material_reference_claim_form_v1:" + claim_id
        draft = self.store.get_setting(draft_key, {})
        if draft.get("expected", {}).get("proposal_id") != proposal_id:
            draft = {}
        sources = refs.sources(proposal_id)
        old = refs.latest(proposal_id).get(claim_id)
        check_items = material_reference.checks(claim)
        model_entry = next((r for r in (report or {}).get("claims", []) if r["id"] == claim_id), None)
        model_note = model_entry.get("model_note") if model_entry else None
        return ReferenceClaimLoaded(
            expected=expected,
            claim=claim,
            draft_key=draft_key,
            draft=draft,
            sources=sources,
            old=old,
            check_items=check_items,
            model_note=model_note,
        )

    def record_reference_claim(
        self,
        expected: dict[str, Any],
        *,
        citations: list[dict[str, Any]],
        status: str,
        reason: str,
        check_notes: dict[str, str],
        model_comparison: str,
        request_id: str,
    ) -> None:
        self.reference_store().record(
            expected,
            citations=citations,
            status=status,
            reason=reason,
            check_notes=check_notes,
            model_comparison=model_comparison,
            request_id=request_id,
        )

    def clear_reference_draft(self, draft_key: str) -> None:
        self.store.set_setting(draft_key, {})

    def persist_reference_draft(
        self,
        key: str,
        value: dict[str, Any],
        *,
        debouncer=None,
        on_busy=None,
    ) -> bool:
        def write():
            if self.store.get_setting(key, {}) != value:
                self.store.set_setting(key, value)

        result = persist_with_lock_notice(
            write,
            record=lambda exc: record_error("material_reference_draft", "save", exc),
            debouncer=debouncer,
            key=key,
            value=deepcopy(value),
            notice=on_busy,
        )
        return result is not False

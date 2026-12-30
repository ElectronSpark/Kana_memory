"""Shared examples are teaching material, never automatic quiz hints or ratings."""
from __future__ import annotations

from copy import deepcopy
from functools import wraps
import weakref

from .native_widget_controls import form_args as native_form_args
from . import example_runtime as _example_rt
from . import ui_components as u
from .example_highlight import overlap_regions
from .examples.display import (
    build_background_hints,
    build_editor_form,
    build_hint_rows,
    filter_redundant_explanation,
    resolve_detail_selection,
    select_intro_card_examples,
    title_highlight,
    validate_editor_preview,
)
from .examples.ui.pages import (
    build_background_hint_widgets,
    build_example_sources_page,
    build_hint_widgets,
    build_sentence_source_widgets,
    build_target_picker_page,
)
from .lexical_example_ui import LexicalExampleUIMixin
from .navigation import page_view
from .typography import configure_text_role


def with_example_progress(render):
    """Keep ranking, inline links and background hints in one read operation."""

    @wraps(render)
    def wrapped(self, *args, **kwargs):
        with self.example_store().read_operation():
            return render(self, *args, **kwargs)

    return wrapped


class ExampleUIMixin(LexicalExampleUIMixin):
    def natural_translation_text(self, text, translation=""):
        from .natural_translations import natural_translation_for

        return natural_translation_for(text, translation)

    def translation_display_values(self, text, translation="", *, resource=None):
        # Deduplicate hints against both the immutable source and its display.
        from .natural_translations import natural_translation_note

        if resource and resource.get("personal_revision"):
            return (translation,)
        return (
            translation,
            self.natural_translation_text(text, translation),
            natural_translation_note(text, translation),
        )

    def natural_translation_label(self, text, translation="", *, prefix="", resource=None, **style):
        from .natural_translations import natural_translation_note, natural_translation_pending

        personal = (resource or {}).get("personal_revision")
        if (resource or {}).get("personal_withdrawal_id"):
            result = u.label(prefix + "译文待重新核对", **style)
            result._feedback_fragment = {
                "kind": "personal_content_hold",
                "resource_id": resource["id"],
                "withdrawal_id": resource["personal_withdrawal_id"],
            }
            return result
        displayed = translation if personal else self.natural_translation_text(text, translation)
        note = natural_translation_note(text, translation) if displayed != translation else ""
        pending = natural_translation_pending(text, translation) if displayed == translation and not personal else None
        style.setdefault("wrap", False)
        style.setdefault("text_role", "ui")
        if note or pending:
            # Keep the pure translation prominent. The old teaching detail is
            # a separate, naturally wrapping line, never an answer/audio input.
            main_style = {**style, "margin_bottom": 2}
            result = u.col(
                u.label(prefix + displayed, **main_style),
                u.label(note or "原译·待核", size=12, color=u.MUTED, wrap=False, text_role="ui", margin_bottom=0),
                margin_bottom=style.get("margin_bottom", 8),
            )
        else:
            result = u.label(prefix + displayed, **style)
        result._feedback_fragment = {
            "kind": "natural_translation",
            "source_text": text,
            "source_translation": translation,
            "display_translation": displayed,
            "teaching_note": note,
            "overlaid": displayed != translation,
            "prefix": prefix,
            "status": "pending" if pending else "overlaid" if displayed != translation else "original",
            "reason": pending["reason"] if pending else "",
            "retained_original": displayed == translation,
        }
        if personal:
            result._feedback_fragment.update(status="personal", personal_revision=personal, resource_id=resource["id"])
        return result

    def natural_translation_review_rows(self, text, translation=""):
        """Secondary source pages only; no review reasons in the main example."""
        from .natural_translations import natural_translation_pending

        pending = natural_translation_pending(text, translation)
        if not pending:
            return []
        result = u.col(
            u.label("自然译文待核，暂用原译", size=13, color=u.MUTED),
            u.label(pending["reason"], size=13, color=u.MUTED, wrap=False),
        )
        result._feedback_fragment = {
            "kind": "natural_translation_review",
            "source_text": text,
            "source_translation": translation,
            **pending,
        }
        return [result]

    def order_translation_rows(self, text, translation="", *, explicit=None, **presentation):
        from .order_translation_ui import order_translation_rows

        return order_translation_rows(self, text, translation, explicit=explicit, **presentation)

    def annotated_sentence(
        self,
        text,
        *,
        size=20,
        highlight_spans=(),
        links=(),
        on_select=None,
        available_width=None,
        audio=False,
        audio_text=None,
        speak=None,
        reading_override=None,
        reading_pending=False,
        annotation_exclusions=(),
    ):
        """Teaching-only view; questions must use their separate support gate."""
        from .question_support import clean_prompt_preferences
        from .sentence_annotation_ui import build_sentence_block

        slot = u.col()
        ref = weakref.ref(slot)
        corrected = reading_override is not None or reading_pending
        spoken = reading_override if corrected else audio_text if isinstance(audio_text, str) and audio_text.strip() else text

        def render():
            view = ref()
            if view is None:
                return
            width = available_width
            if width is None:
                try:
                    width = max(80, float(self.main_window.size.width) - 64)
                except (AttributeError, TypeError, ValueError):
                    width = 296
            # The speaker shares the first row with the sentence. Reserve its
            # fixed native width before wrapping furigana/highlighted segments.
            playable = audio and bool(text.strip()) and not reading_pending
            if playable:
                width = max(80, width - 58)
            prefs = clean_prompt_preferences(_example_rt.service(self).prompt_display_preferences_raw())
            annotated = prefs if not corrected else {**prefs, "furigana": False, "number": False, "line": False}
            block = build_sentence_block(
                self,
                text,
                size=size,
                highlight_spans=highlight_spans,
                links=links,
                on_select=on_select,
                available_width=width,
                preferences=annotated,
                annotation_exclusions=annotation_exclusions,
            )
            view.clear()
            if playable:
                play = self.speak_text if speak is None else speak
                voice = (getattr(block, "_example_speech", text)
                         if not corrected and spoken == text else spoken)
                speaker = u.speaker_button(lambda w: play(voice), description="朗读例句：" + text)
                speaker._example_audio_text = voice
                view.add(u.speaker_row(u.col(block, flex=1), speaker))
            else:
                view.add(block)
            if reading_pending:
                view.add(u.label("读法待核", size=12, color=u.MUTED))
            elif corrected and prefs["furigana"] and reading_override:
                # A sentence reading has no validated token alignment or pitch.
                view.add(u.label(reading_override, size=max(12, size * 0.7), text_role="study"))
            for name in (
                "_sentence_original_text",
                "_sentence_annotation_plan",
                "_example_highlights",
                "_example_link_regions",
                "_example_select",
            ):
                if hasattr(block, name):
                    setattr(view, name, getattr(block, name))
            fragment = dict(getattr(view, "_feedback_fragment", {}))
            fragment["sentence_annotation"] = deepcopy(block._feedback_fragment)
            if corrected:
                fragment["reading_revision"] = {
                    "reading": reading_override,
                    "pending": reading_pending,
                    "alignment": "sentence_only",
                }
            if playable:
                fragment["audio_text"] = spoken
            view._feedback_fragment = fragment

        slot._render_sentence = render
        _example_rt.register_sentence_view(self, ref)
        render()
        return slot

    def refresh_sentence_annotations(self):
        for ref in tuple(_example_rt.sentence_views(self)):
            view = ref()
            if view is not None:
                view._render_sentence()

    def sentence_source_rows(self, text):
        return build_sentence_source_widgets(_example_rt.service(self).sentence_source_items(text))

    def example_targets_available(self, *, source_text=None, reference_ids=None, views=False):
        """Read-only dictionary/kana references do not become enrolled lessons.

        ``views``: catalogue lessons as read-only views (learning_items_available); for the example
        service, which keeps its targets for the session and only reads them.
        """
        from .ai_materials import ai_reference_targets
        from .content import ContentRepository

        items = {item["id"]: item for item in self.learning_items_available(views=views)}
        repo = getattr(self, "repo", None)
        if isinstance(repo, ContentRepository):
            for item in ai_reference_targets(repo, source_text=source_text, target_ids=reference_ids):
                items.setdefault(item["id"], item)
        return list(items.values())

    def open_example_target(self, item):
        if item.get("family") == "kana":
            self.show_kana_detail(item.get("kana_id", item["id"]))
        else:
            self.show_learning_detail(item)

    def _example_service_key(self, items):
        return _example_rt.service(self).service_key(items)

    def example_store(self):
        """The session's one ExampleStore; every call runs on the UI thread."""
        return _example_rt.example_store(self)

    async def prewarm_examples(self):
        """Startup: build the session's ExampleStore on a worker's own connections."""
        return await _example_rt.prewarm_examples(self)

    def _adopt_example_service(self, repo, state, service):
        return _example_rt.adopt_example_service(self, repo, state, service)

    def example_text(self, example, reference=None, *, interactive=False, speak=None):
        from .personal_reading import annotation_exclusions, presentation

        all_refs = self.example_store().references(example["id"])
        refs = all_refs if interactive else []
        regions = overlap_regions(refs)
        # Only the example-level reading describes the complete sentence;
        # reference hints may describe one word and must never replace it.
        exclusions = annotation_exclusions(all_refs + ([reference] if reference else []))
        widget = self.annotated_sentence(
            example["text"],
            audio=not exclusions or bool(example.get("personal_reading")),
            audio_text=example.get("reading"),
            speak=speak,
            **presentation(example),
            annotation_exclusions=exclusions,
            highlight_spans=(reference or {}).get("spans", []),
            links=regions,
            on_select=lambda ids: self._render_example_detail(
                example["id"], (reference or {}).get("id"), choices=ids
            ),
        )
        widget._feedback_fragment = {
            **widget._feedback_fragment,
            "kind": "example_text",
            "example_id": example.get("id"),
            "example_snapshot": deepcopy(example),
            "reference": deepcopy(reference),
            "linked_references": deepcopy(refs),
            "overlap_regions": deepcopy(regions),
            "interactive": interactive,
        }
        return widget

    def example_hint_rows(self, hints, *, already_shown=()):
        return build_hint_widgets(build_hint_rows(hints, already_shown=already_shown))

    def example_background_hints(self, example_id, reference):
        """Only weak lexical support needed to read the current example."""
        refs = self.example_store().references(example_id, current_target_id=reference["target_id"])
        return build_background_hint_widgets(build_background_hints(example_id, reference, refs))

    def example_background_known(self, example_id, target_id, known_ids):
        """+1 context (四之二 item 5): every other referenced item is known."""
        return all(
            target == target_id or target in known_ids
            for target in self.example_store().reference_targets(example_id)
        )

    @staticmethod
    def _title_highlight(item, text):
        return title_highlight(item, text)

    def example_cards(self, item, *, limit=2, known_ids=None, authored_only=False, defer_until=None, speak=None):
        """Ranked shared examples, else the lesson's own example."""
        return self._example_content(
            item, lambda: self._example_cards_now(item, limit=limit, known_ids=known_ids,
                                                  authored_only=authored_only, speak=speak),
            active=defer_until, optional=authored_only and item.get("family") == "word")

    def _example_content(self, item, render, *, active=None, pending_text="例句准备中…", optional=False):
        """Mount a page-owned holder while the shared read-only catalogue is prepared."""
        from .course_candidates import pending as pending_courses
        defer = (optional and active is not None and (pending_courses(getattr(self, "store", None)) is not None
                 or getattr(self, "_native_ui", None) is not None))
        pending = (_example_rt.prewarm_running(self) if active is None else
                   _example_rt.request_prewarm(self, while_visible=active) if defer else
                   _example_rt.request_prewarm(self))
        if not pending or _example_rt.cache_key(self) is not None:
            return render()
        status = u.label(pending_text, size=13, color=u.MUTED)
        u.announce_changes(status)
        holder = u.col(status)
        holder._feedback_fragment = {"kind": "example_pending", "target_id": item["id"]}
        entry = (holder, render, active, status)
        _example_rt.enqueue_placeholder(self, entry)
        return holder

    def _fill_example_placeholders(self):
        """Replace waiting placeholders still on screen; runs on the UI thread."""
        from .native_ui import request_refresh

        waiting = _example_rt.take_waiting_placeholders(self)
        refreshed = False
        for holder, render, active, status in waiting:
            def still_active(holder=holder, active=active):
                return active() if active is not None else getattr(holder, "window", True) is not None

            current = still_active()
            if not current and active is None:
                continue
            try:
                cards = render() if current and _example_rt.cache_key(self) is not None else None
            except Exception as exc:
                _example_rt.set_prewarm_error(self, type(exc).__name__)
                cards = None
            if cards is None:
                status.text = "例句暂未加载。" if current else "返回后可加载例句。"

                def retry(widget, holder=holder, render=render, active=active, status=status, still_active=still_active):
                    if not still_active() or widget not in holder.children:
                        return
                    if _example_rt.cache_key(self) is None and not _example_rt.request_prewarm(self):
                        return
                    holder.remove(widget)
                    status.text = "例句准备中…"
                    _example_rt.enqueue_placeholder(self, (holder, render, active, status))
                    if _example_rt.cache_key(self) is not None:
                        self._fill_example_placeholders()

                holder.add(u.button("重试加载", retry, compact=True))
                refreshed = refreshed or current
                continue
            holder.clear()
            holder.add(cards)
            holder._feedback_fragment = getattr(cards, "_feedback_fragment", None)
            refreshed = True
        if refreshed:
            request_refresh(self)

    @with_example_progress
    def _example_cards_now(self, item, *, limit=2, known_ids=None, authored_only=False, speak=None):
        page = self.example_store().for_item_page(item["id"], limit=limit if known_ids is None else None)
        entries = page["examples"]
        instruction = item.get("instruction", {})
        if known_ids is not None:
            known = {item["id"], *known_ids}
            fallback = instruction.get("example", "")
            store = self.example_store()
            entries, excluded = select_intro_card_examples(
                item,
                entries,
                limit=limit,
                is_background_known=lambda entry: self.example_background_known(entry["id"], item["id"], known),
                other_targets=lambda entry: store.reference_targets(entry["id"]) - {item["id"]},
                authored_only=authored_only,
            )
            if not entries and any(e["text"] == fallback for e in excluded) or not entries and not fallback.strip():
                result = u.col()
                result._feedback_fragment = {
                    "kind": "example_withheld",
                    "target_id": item["id"],
                    "excluded_example_ids": [e["id"] for e in excluded],
                }
                return result
        if (not page["total"]) if known_ids is None else not entries:
            highlight = self._title_highlight(item, instruction.get("example", "")) if known_ids is not None else []
            result = u.col(
                self.annotated_sentence(
                    instruction.get("example", ""),
                    size=20,
                    audio=instruction.get("example_text_role", "study") == "study",
                    speak=speak,
                    highlight_spans=highlight,
                ),
                self.natural_translation_label(
                    instruction.get("example", ""), instruction.get("translation", ""), color=u.MUTED
                ),
                *self.order_translation_rows(
                    instruction.get("example", ""),
                    instruction.get("translation", ""),
                    explicit=instruction.get("order_translation"),
                ),
                u.button("添加例句", lambda w: self.show_example_editor(item["id"]), compact=True),
            )
            result._feedback_fragment = {
                "kind": "example_fallback",
                "target_id": item["id"],
                "content_revision": item.get("revision"),
                "instruction": deepcopy(instruction),
            }
            return result
        children = []
        for index, example in enumerate(entries):
            ref = example["reference"]
            children.append(
                u.col(
                    self.example_text(example, ref, speak=speak),
                    self.natural_translation_label(
                        example["text"], example.get("translation", ""), resource=example, size=14, color=u.MUTED
                    ),
                    *self.order_translation_rows(
                        example["text"],
                        example.get("translation", ""),
                        explicit=example.get("order_translation"),
                    ),
                    *self.example_hint_rows(
                        example["hints"],
                        already_shown=self.translation_display_values(
                            example["text"], example.get("translation", ""), resource=example
                        ),
                    ),
                    *self.example_background_hints(example["id"], ref),
                    u.button(
                        "例句详情",
                        lambda w, eid=example["id"], rid=ref["id"]: self.show_example_detail(eid, reference_id=rid),
                        compact=True,
                    ),
                    padding=10,
                    margin_bottom=10,
                    background_color=u.ENTRY_BACKGROUNDS[index % 3],
                )
            )
        children.append(
            u.row(
                u.button(f"全部例句（{page['total']}）", lambda w: self.show_item_examples(item["id"]), flex=1, compact=True),
                u.button("添加例句", lambda w: self.show_example_editor(item["id"]), flex=1, compact=True),
            )
        )
        result = u.col(*children)
        result._feedback_fragment = {
            "kind": "example_collection",
            "target_id": item["id"],
            "ordered_example_ids": [e["id"] for e in entries],
            "total": page["total"],
            "offset": 0,
            "sort": "learner_progress_weighted",
            "limit": limit,
        }
        return result

    def _item_examples_known_ids(self):
        """Read-only known set for all-examples dependency ranking and folding."""
        if callable(getattr(self, "_intro_batch_known_ids", None)):
            return self._intro_batch_known_ids()
        queries = getattr(getattr(self, "store", None), "queries", None)
        if queries is None:
            return None
        from .course_planning import known_ids

        return known_ids(queries)

    @page_view(detail=True)
    def show_item_examples(self, target_id, *, offset=0, show_unlearned=False):
        self._render_item_examples(target_id, offset, show_unlearned)

    @with_example_progress
    def _render_item_examples(self, target_id, offset=0, show_unlearned=False, *, folded_offset=0):
        service = self.example_store()
        # The service already holds the current targets; list the catalogue
        # again only for a target it does not know (a dictionary reference).
        target = service.items.get(target_id) or next(
            x for x in self.example_targets_available(reference_ids={target_id}) if x["id"] == target_id
        )
        known = self._item_examples_known_ids()
        page = service.for_item_page(
            target_id,
            offset=offset,
            limit=8,
            known_ids=known,
            include_unlearned=bool(show_unlearned),
        )
        # Keep the return page local to this expansion and its page controls.
        if offset and offset >= page["total"]:
            offset = max(0, (page["total"] - 1) // 8 * 8)
            page = service.for_item_page(
                target_id, offset=offset, limit=8, known_ids=known,
                include_unlearned=bool(show_unlearned),
            )
        _example_rt.set_item_examples_state(self, (target_id, offset, bool(show_unlearned)))
        entries = page["examples"]
        ready_total = page.get("ready_total", page["total"])
        unlearned_total = page.get("unlearned_total", 0)
        showing_unlearned = bool(page.get("showing_unlearned", show_unlearned))
        children = [u.label(target["title"], size=21, bold=True)]
        children[0]._feedback_fragment = {
            "kind": "example_collection",
            "target_id": target_id,
            "ordered_example_ids": [e["id"] for e in entries],
            "total": page["total"],
            "offset": offset,
            "sort": "learner_dependency_then_progress" if known is not None else "learner_progress_weighted",
            "limit": 8,
            "ready_total": ready_total,
            "unlearned_total": unlearned_total,
            "show_unlearned": showing_unlearned,
        }
        position = f"例句 {offset + 1}–{offset + len(entries)} / {page['total']}" if entries else "例句 0 / 0"
        children.append(u.label(position, size=13, color=u.MUTED))
        if ready_total == 0 and unlearned_total > 0:
            children.append(
                u.label(
                    "暂无仅含已学内容的例句，以下按未学词或语法从少到多排序",
                    size=12,
                    color=u.MUTED,
                )
            )
        unlearned_section_shown = False
        for index, entry in enumerate(entries):
            ref = entry["reference"]
            unlearned_count = entry.get("unlearned_count", 0)
            if ready_total > 0 and showing_unlearned and unlearned_count > 0 and not unlearned_section_shown:
                unlearned_section_shown = True
                children.append(
                    u.label(
                        f"以下例句含未学词或语法（共 {unlearned_total} 条，按生词从少到多排序）",
                        size=12,
                        color=u.MUTED,
                    )
                )
            card_rows = [
                self.example_text(entry, ref),
                self.natural_translation_label(
                    entry["text"], entry.get("translation", ""), resource=entry, color=u.MUTED
                ),
                *self.order_translation_rows(
                    entry["text"], entry.get("translation", ""), explicit=entry.get("order_translation")
                ),
                *self.example_hint_rows(
                    entry["hints"],
                    already_shown=self.translation_display_values(
                        entry["text"], entry.get("translation", ""), resource=entry
                    ),
                ),
                *self.example_background_hints(entry["id"], ref),
            ]
            if unlearned_count > 0:
                card_rows.append(u.label(f"含 {unlearned_count} 项未学词或语法", size=12, color=u.MUTED))
            card_rows.append(
                u.button(
                    "例句详情",
                    lambda w, eid=entry["id"], rid=ref["id"]: self.show_example_detail(eid, reference_id=rid),
                    compact=True,
                )
            )
            children.append(
                u.col(
                    *card_rows,
                    padding=10,
                    margin_bottom=10,
                    background_color=u.ENTRY_BACKGROUNDS[index % 3],
                )
            )
        if offset:
            children.append(
                u.button("上一页", lambda w: self._render_item_examples(target_id, max(0, offset - 8), showing_unlearned, folded_offset=folded_offset))
            )
        if offset + 8 < page["total"]:
            children.append(
                u.button("下一页", lambda w: self._render_item_examples(target_id, offset + 8, showing_unlearned, folded_offset=folded_offset))
            )
        if ready_total > 0 and unlearned_total > 0:
            if not showing_unlearned:
                expand_offset = (ready_total // 8) * 8
                children.append(
                    u.button(
                        f"展开含未学词的例句（{unlearned_total}）",
                        lambda w: self._render_item_examples(target_id, expand_offset, True, folded_offset=offset),
                        compact=True,
                    )
                )
            else:
                children.append(
                    u.button(
                        "收起含未学词的例句",
                        lambda w: self._render_item_examples(target_id, folded_offset, False),
                        compact=True,
                    )
                )
        children.append(u.button("添加例句", lambda w: self.show_example_editor(target_id)))
        self.screen("item_examples", "例句", *children,
                    **native_form_args("item_examples", children))

    @page_view(detail=True)
    def show_example_detail(self, example_id, *, reference_id=None):
        self._render_example_detail(example_id, reference_id)

    @with_example_progress
    def _render_example_detail(self, example_id, reference_id=None, *, choices=None):
        service = self.example_store()
        example = service.get(example_id)
        if not example:
            self.alert("这条例句暂不可用。")
            return
        refs = service.references(example_id)
        selected, linked, resolved_choices, candidates = resolve_detail_selection(refs, reference_id, choices)
        if choices:
            available = [ref for ref in linked if not ref.get("library_unavailable")]
            if available:
                selected = next((ref for ref in available if ref["id"] == reference_id), available[0])
                resolved_choices = [ref["id"] for ref in available]
                candidates = [ref for ref in available if ref["id"] != selected["id"]]
            else:
                selected, _, resolved_choices, candidates = resolve_detail_selection(
                    [ref for ref in refs if not ref.get("library_unavailable")], None, None
                )
        _example_rt.set_detail_state(self, (example_id, selected["id"] if selected else None))
        children = [self.example_text(example, selected, interactive=True)]
        children[0]._feedback_fragment.update(
            selected_reference_id=selected["id"] if selected else None,
            choice_reference_ids=deepcopy(resolved_choices),
            display_mode="overlap_choices" if resolved_choices else "all_references",
        )
        if example.get("personal_replacement_id"):
            replacement = example["personal_replacement_id"]
            children.extend([
                u.label("此处保留原句记录，当前教学使用修订版。", size=12, color=u.MUTED),
                u.button("查看修订后的例句", lambda w: self.show_example_detail(replacement), compact=True),
            ])
        if example.get("translation"):
            children.append(
                self.natural_translation_label(example["text"], example["translation"], resource=example, size=16)
            )
        children.extend(
            self.order_translation_rows(
                example["text"], example.get("translation", ""), explicit=example.get("order_translation")
            )
        )
        if not example.get("personal_reading") and example.get("reading") and example["reading"] != example["text"]:
            children.append(u.label(example["reading"], text_role="study"))
        if selected:
            hints = service.display_hints(selected, current_target_id=selected["target_id"])
            translation_vals = self.translation_display_values(
                example["text"], example.get("translation", ""), resource=example
            )
            explanation = filter_redundant_explanation(example, selected, hints, translation_vals)
            children.extend([
                u.label(selected["target"]["title"], bold=True),
                *self.example_hint_rows(
                    hints, already_shown=self.translation_display_values(example["text"], example.get("translation", ""))
                ),
            ])
            children.extend(self.example_background_hints(example_id, selected))
            if explanation:
                children.append(u.label(explanation, size=15))
                children[-1]._feedback_fragment = {
                    "kind": "example_explanation",
                    "example_id": example_id,
                    "reference_id": selected["id"],
                    "target_id": selected["target_id"],
                    "displayed_explanation": explanation,
                }
            children.append(u.label(selected["status"]["label"], size=13, color=u.MUTED))
            if not selected["target"].get("unavailable"):
                children.append(u.button("详细", lambda w: self.open_example_target(selected["target"]), compact=True))
        if resolved_choices:
            prompt = "这个片段关联多项内容，请选择：" if candidates else "这个片段仅有一项可用关联。"
            children.append(u.label(prompt, size=14))
        elif candidates:
            children.append(u.label("关联学习项", size=16, bold=True))
        for ref in candidates:
            children.append(
                u.button(
                    ref["target"]["title"] + " · " + ref["status"]["label"],
                    lambda w, rid=ref["id"]: self._render_example_detail(example_id, rid, choices=resolved_choices),
                    multiline=True,
                )
            )
        # Explicit fragment buttons also work with screen readers and desktop
        # backends that cannot invoke Android inline spans.
        if not resolved_choices:
            for region in overlap_regions(refs):
                if len(region["reference_ids"]) > 1:
                    text = example["text"][region["start"] : region["end"]]
                    children.append(
                        u.button(
                            "「" + text + "」的关联用法",
                            lambda w, ids=region["reference_ids"]: self._render_example_detail(
                                example_id, selected["id"] if selected else None, choices=ids
                            ),
                            compact=True,
                        )
                    )
        else:
            children.append(u.button("显示全部关联", lambda w: self._render_example_detail(example_id, selected["id"])))
        from .personal_content_notes_ui import append_notes

        append_notes(self, u, children, "example", example, page="example_detail")
        if selected:
            append_notes(self, u, children, "reference", selected, page="example_detail")
        children.extend([
            u.button("关联其他学习项", lambda w: self.show_example_target_picker(example_id)),
            u.button("资料", lambda w: self.show_example_sources(example_id), compact=True),
        ])
        self.screen("example_detail", "例句", *children,
                    **native_form_args("example_detail", children))

    @page_view(detail=True)
    def show_example_sources(self, example_id):
        store_svc = self.example_store()
        example = store_svc.get(example_id)
        model = _example_rt.service(self).load_example_sources(example_id, store_svc)
        children = build_example_sources_page(
            model,
            review_rows=self.natural_translation_review_rows(example["text"], example.get("translation", "")),
            provenance_builder=lambda snap, pair: self._lexical_provenance_children(snap, shown_review_pair=pair),
            on_open_lexical_sources=self.show_lexical_example_sources,
        )
        self.screen("example_sources", "资料", *children,
                    **native_form_args("example_sources", children))

    @page_view(detail=True)
    def show_example_target_picker(self, example_id=None, *, query="", offset=0):
        self._render_example_target_picker(example_id, query, offset)

    def _render_example_target_picker(self, example_id=None, query="", offset=0):
        query_input = u.toga.TextInput(
            value=query,
            placeholder="搜索要关联的词义、语法、读音规则或罗马音",
            style=u.Pack(margin_bottom=6),
        )
        _example_rt.set_target_query_control(self, query_input)
        search = lambda w: self._render_example_target_picker(example_id, query_input.value or "")
        query_input.on_confirm = search
        model = _example_rt.service(self).filter_picker_targets(
            query, self.learning_items_available(views=True), offset=offset
        )
        children = build_target_picker_page(
            model,
            query_input=query_input,
            on_search=search,
            on_pick_target=lambda target: self.show_example_editor(target, example_id=example_id),
            on_prev=lambda w: self._render_example_target_picker(example_id, query, model.offset - 12),
            on_next=lambda w: self._render_example_target_picker(example_id, query, model.offset + 12),
        )
        self.screen("example_picker", "选择学习项", *children,
                    **native_form_args("example_picker", children))

    @page_view(detail=True)
    def show_example_editor(self, target_id, *, example_id=None):
        item = next(x for x in self.learning_items_available() if x["id"] == target_id)
        example = self.example_store().get(example_id) if example_id else None
        form = build_editor_form(item, example)
        fields_map = {}
        children = [u.label(form.title, size=20, bold=True)]
        for spec in form.fields:
            if spec.readonly:
                if spec.key == "text":
                    children.append(self.annotated_sentence(spec.value, size=18))
                else:
                    children.append(self.natural_translation_label(example["text"], spec.value, size=14))
                    children.extend(
                        self.order_translation_rows(
                            example["text"], spec.value, explicit=example.get("order_translation")
                        )
                    )
                continue
            control = u.toga.TextInput(value=spec.value, placeholder=spec.caption, style=u.Pack(margin_bottom=8))
            if spec.study_role:
                configure_text_role(control, "study")
            fields_map[spec.key] = control
            children.extend([u.label(spec.caption, size=13, color=u.MUTED), control])
        preview = u.col()
        _example_rt.set_editor_state(
            self, target=target_id, existing=example, fields=fields_map, preview=preview
        )
        children.extend([u.button("预览强调和提示", self.preview_example_edit, primary=True), preview])
        self.screen("example_editor", form.screen_title, *children,
                    **native_form_args("example_editor", children))

    def preview_example_edit(self, widget=None):
        fields_map = _example_rt.editor_fields(self) or {}
        existing = _example_rt.editor_existing(self)
        preview = _example_rt.editor_preview(self)
        values = {key: control.value or "" for key, control in fields_map.items()}
        generation = object()
        preview._example_generation = generation
        preview.clear()
        check = validate_editor_preview(values, existing)
        if not check.ok:
            self.alert(check.error)
            return
        text, translation, focus, starts = check.text, check.translation, check.focus, check.starts
        occurrence = u.selection(
            items=[f"第 {n + 1} 处" for n in range(len(starts))], style=u.Pack(margin_bottom=8)
        )
        preview.add(u.label("选择要强调的位置：", size=14), occurrence)
        rendered = u.col()
        preview.add(rendered)

        def draw(w=None):
            index = int(occurrence.value.split()[1]) - 1
            span = {"start": starts[index], "end": starts[index] + len(focus), "quote": focus}
            rendered.clear()
            example = {"id": existing["id"] if existing else "", "text": text}
            rendered.add(
                self.example_text(example, {"spans": [span]}),
                self.natural_translation_label(text, translation),
                *self.order_translation_rows(text, translation, explicit=(existing or {}).get("order_translation")),
                *self.example_hint_rows(
                    [{"kind": k, "text": values.get(k, "")} for k in ("meaning", "reading", "rule")],
                    already_shown=self.translation_display_values(text, translation),
                ),
            )

            explanation = values.get("explanation", "")
            if explanation.strip():
                rendered.add(u.label("本例的解释：" + explanation, size=14))

        occurrence.on_change = draw
        draw()
        target_id = _example_rt.editor_target(self)

        def save(w):
            current = _example_rt.editor_fields(self) or {}
            if (_example_rt.editor_preview(self) is not preview
                    or preview._example_generation is not generation
                    or _example_rt.editor_target(self) != target_id
                    or _example_rt.editor_existing(self) is not existing
                    or {k: control.value or "" for k, control in current.items()} != values):
                self.alert("内容或预览已变化，请重新预览后再保存。")
                return
            index = int(occurrence.value.split()[1]) - 1
            span = {"start": starts[index], "end": starts[index] + len(focus), "quote": focus}
            try:
                result = self.example_store().add_example(
                    text,
                    translation,
                    target_id,
                    [span],
                    {k: values.get(k, "") for k in ("meaning", "reading", "rule")},
                    explanation=values.get("explanation", ""),
                    example_id=existing["id"] if existing else None,
                )
                _example_rt.invalidate_cache(self)
                reference = next(
                    r
                    for r in self.example_store().references(result["id"])
                    if r["target_id"] == target_id
                    and r["spans"] == [span]
                    and r["hint"] == {k: values.get(k, "") for k in ("meaning", "reading", "rule")}
                )
                self.show_example_detail(result["id"], reference_id=reference["id"])
            except ValueError as exc:
                self.alert("未能保存：" + str(exc))

        preview.add(u.button("保存例句" if not existing else "保存关联", save, primary=True))

    @page_view()
    def show_example_library(self, widget=None, *, query="", offset=0):
        self._render_example_library(query, offset)

    @with_example_progress
    def _render_example_library(self, query="", offset=0):
        service = self.example_store()
        query_input = u.toga.TextInput(value=query, placeholder="搜索日文、罗马音或中文", style=u.Pack(margin_bottom=6))
        search = lambda w: self._render_example_library(query_input.value or "")
        query_input.on_confirm = search
        page = service.examples_page(query, offset=offset, limit=10)
        if offset and offset >= page["total"]:
            offset = max(0, (page["total"] - 1) // 10 * 10)
            if page["total"]:
                page = service.examples_page(query, offset=offset, limit=10)
        _example_rt.set_library_state(self, (query, offset), query_input)
        ordered, total = page["examples"], page["total"]
        children = [
            query_input,
            u.button("搜索", search, compact=True),
            u.row(
                u.button("添加例句", lambda w: self.show_example_target_picker(), flex=1),
                u.button("导入／导出", self.show_example_exchange, flex=1),
            ),
            u.button("解析日文并添加", lambda w: self.show_ai_form("analyze"), compact=True),
            u.label(f"共 {total} 条", size=13, color=u.MUTED),
        ]
        children[-1]._feedback_fragment = {
            "kind": "example_library",
            "query": query,
            "offset": offset,
            "ordered_example_ids": [e["id"] for e in ordered],
            "total": total,
        }
        if query:
            children.append(u.button("清除搜索", lambda w: self._render_example_library("", 0), compact=True))
        if not total:
            empty = not query.strip() or not service.examples_page("", offset=0, limit=1)["total"]
            message = ("例句库还是空的，点击「添加例句」开始。" if empty
                       else "没有匹配的例句。清除搜索可查看全部例句。")
            children.append(u.label(message, size=14))
        for entry in ordered:
            card = u.col(
                self.example_text(entry),
                self.natural_translation_label(
                    entry["text"], entry.get("translation", ""), resource=entry, size=14
                ),
                *self.order_translation_rows(
                    entry["text"], entry.get("translation", ""), explicit=entry.get("order_translation")
                ),
                u.button("例句详情", lambda w, eid=entry["id"]: self.show_example_detail(eid), compact=True),
                padding=10,
                margin_bottom=10,
                background_color=u.ENTRY_BACKGROUNDS[len(children) % 3],
            )
            card._feedback_fragment = {
                "kind": "example_library_entry",
                "example_id": entry["id"],
                "example_snapshot": deepcopy(entry),
            }
            children.append(card)
        if offset:
            children.append(u.button("上一页", lambda w: self._render_example_library(query, offset - 10)))
        if offset + 10 < total:
            children.append(u.button("下一页", lambda w: self._render_example_library(query, offset + 10)))
        if getattr(getattr(self, "repo", None), "lexical_review", None):
            children.append(u.button("词库例句与审校", self.show_lexical_example_library, compact=True))
        self.screen("example_library", "例句库", *children,
                    **native_form_args("example_library", children))

    @page_view()
    def show_example_exchange(self, widget=None):
        json_input = u.toga.MultilineTextInput(
            placeholder="粘贴例句 JSON 数据", style=u.Pack(height=220, margin_bottom=8)
        )
        import_preview = u.col()
        _example_rt.set_exchange_controls(self, json_input, import_preview)
        children = (
            u.button("导出我的例句与关联", self.export_examples),
            u.button("读取 JSON 文件", self.read_examples),
            json_input,
            u.button("检查并预览", self.preview_example_import, primary=True),
            import_preview,
        )
        self.screen("example_exchange", "导入／导出例句", *children,
                    **native_form_args("example_exchange", children))

    async def export_examples(self, widget=None):
        from .example_store import serialize_pack

        try:
            pack = self.example_store().export_pack()
            data = serialize_pack(pack)
            counts = f"{len(pack['examples'])} 条例句、{len(pack['references'])} 项关联"
            if await self.platform.export_backup(data, "KanaMemory-examples-v1.json"):
                self.alert(f"已导出{counts}。")
            else:
                self.alert(f"未保存{counts}，可重新导出。")
        except Exception as exc:
            self.alert("导出失败：" + str(exc))

    async def read_examples(self, widget=None):
        from .example_store import MAX_IMPORT_BYTES

        token = self._page_token
        request = self._example_import_request = object()
        field = _example_rt.json_input_control(self)
        if field is None:
            return
        original = field.value

        def current():
            return (
                token == self._page_token
                and request is self._example_import_request
                and field is _example_rt.json_input_control(self)
                and field.value == original
            )

        try:
            data = await self.platform.import_backup()
            if data is None or not current():
                return
            if len(data) > MAX_IMPORT_BYTES:
                raise ValueError("单次导入文本不能超过 32 MiB。")
            original = data.decode("utf-8-sig")
            field.value = original
            self.preview_example_import()
        except Exception as exc:
            if current():
                from .diagnostic_events import record_error

                record_error("example_import", "read", exc)
                self.alert("读取失败：" + str(exc))

    def preview_example_import(self, widget=None):
        json_input = _example_rt.json_input_control(self)
        import_preview = _example_rt.import_preview_control(self)
        try:
            raw = (json_input.value or "") if json_input is not None else ""
            candidate = _example_rt.service(self).prepare_import_preview(
                raw, known_targets={x["id"] for x in self.learning_items_available(views=True)}
            )
        except (ValueError, TypeError, AttributeError) as exc:
            self.alert("例句格式有误：" + str(exc))
            return
        import_preview.clear()
        import_preview.add(
            u.label(f"{len(candidate['examples'])} 条例句 · {len(candidate['references'])} 个关联", bold=True)
        )
        preview_rows = u.col()
        import_preview.add(preview_rows)

        required = {ref["target_id"] for ref in candidate["references"]}
        changed = "关联学习项已变化，请核对输入并重新预览。"
        stale = False

        def current_targets():
            nonlocal stale
            try:
                return {item["id"]: item for item in self.learning_items_available(views=True)}
            except OSError:
                stale = True
                self.alert("暂时无法读取学习项，请稍后重新预览。")
                return None

        def render(offset=0):
            nonlocal stale
            preview_rows.clear()
            targets = current_targets()
            if targets is None:
                preview_rows.add(u.label("暂时无法读取学习项，请稍后重新预览。"))
                if offset:
                    preview_rows.add(u.button("上一页", lambda w: render(offset - 5)))
                return
            examples = candidate["examples"]
            page = examples[offset : offset + 5]
            links = {ex["id"]: [] for ex in page}
            for ref in candidate["references"]:
                if ref["example_id"] in links:
                    links[ref["example_id"]].append(ref)
            total_links = sum(len(group) for group in links.values())
            span = f"第 {offset + 1}–{offset + len(page)} 条" if page else "0 条"
            preview_rows.add(u.label(f"例句 {span} / 共 {len(examples)} 条 · 本页 {total_links} 个关联", bold=True))
            for number, ex in enumerate(page, offset + 1):
                refs = links[ex["id"]]
                for ref in refs:
                    target = targets.get(ref["target_id"])
                    if target is None:
                        stale = True
                        preview_rows.add(u.label(changed))
                        continue
                    preview_rows.add(
                        u.label(f"第 {number} 条 · {target['title']}", bold=True),
                        self.example_text(ex, ref),
                        self.natural_translation_label(ex["text"], ex.get("translation", ""), color=u.MUTED),
                        *self.order_translation_rows(
                            ex["text"], ex.get("translation", ""), explicit=ex.get("order_translation")
                        ),
                        *self.example_hint_rows(
                            [{"kind": k, "text": t} for k, t in ref["hint"].items()],
                            already_shown=self.translation_display_values(ex["text"], ex.get("translation", "")),
                        ),
                        u.label(ref.get("explanation", ""), size=13),
                    )
            if offset:
                preview_rows.add(u.button("上一页", lambda w: render(offset - 5)))
            if offset + 5 < len(candidate["examples"]):
                preview_rows.add(u.button("下一页", lambda w: render(offset + 5)))

        render()

        def save(w):
            nonlocal stale
            targets = current_targets()
            if targets is None:
                return
            if json_input is None or json_input.value != raw:
                stale = True
                self.alert("输入已变化，请重新预览。")
                return
            if stale or not required.issubset(targets):
                stale = True
                self.alert(changed)
                return
            try:
                self.example_store().import_pack(candidate)
                _example_rt.invalidate_cache(self)
                self.show_example_library()
            except ValueError as exc:
                self.alert("未能导入：" + str(exc))

        import_preview.add(u.button("确认添加", save, primary=True))

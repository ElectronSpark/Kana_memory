"""Sentence review status is visible; provenance stays on a secondary page."""
from __future__ import annotations

from copy import deepcopy

from .native_widget_controls import form_args as native_form_args
from . import example_runtime as _example_rt
from . import ui_components as u
from .examples.display import (
    build_lexical_provenance_model,
    build_lexical_source_credit,
    build_lexical_sources_model,
)
from .examples.model import LEXICAL_STATES as STATES
from .examples.model import LEXICAL_STATUS_LABELS as STATUS_LABELS
from .examples.ui.pages import (
    build_lexical_provenance_widgets,
    build_lexical_source_credit_widgets,
    build_lexical_sources_page,
)
from .navigation import page_view
from .typography import configure_study_ranges

__all__ = ["LexicalExampleUIMixin", "STATES", "STATUS_LABELS"]


class LexicalExampleUIMixin:
    def lexical_example_card(self, example, word_id, index=0):
        example = _example_rt.service(self).resolve_lexical_example(example)
        review = example["review"]
        links = review.get("matched_associations", [])
        spans = [s for a in links if a["status"] != "rejected" for s in a["spans"]]
        from .personal_reading import presentation, spoken_text

        text = self.annotated_sentence(
            example["text"],
            size=19,
            highlight_spans=spans,
            available_width=self._lexical_sentence_width(),
            **presentation(example),
        )
        text.style.flex = 1
        text._feedback_fragment = {
            **text._feedback_fragment,
            "kind": "lexical_example",
            "example_id": example["id"],
            "example_snapshot": deepcopy(example),
            "word_id": word_id,
            "spans": spans,
        }
        children = [
            u.row(
                text,
                *(
                    []
                    if example.get("personal_reading", {}).get("pending")
                    else [
                        u.speaker_button(
                            lambda w: self.speak_text(spoken_text(example)),
                            description="播放日语：" + example["text"],
                        )
                    ]
                ),
            ),
            self.natural_translation_label(
                example["text"], example["chinese_translation"], resource=example, size=15
            ),
            *self.order_translation_rows(
                example["text"], example["chinese_translation"], explicit=example.get("order_translation")
            ),
        ]
        if review["state"] == "uncertain":
            children.append(u.label("有待核内容", size=12, color=u.MUTED))
        children.append(
            u.button("例句详情", lambda w: self.show_lexical_example_detail(example["id"]), compact=True)
        )
        return self.entry_card(*children, index=index)

    @page_view(detail=True)
    def show_lexical_example_detail(self, identity):
        loaded = _example_rt.service(self).load_lexical_detail(identity, self.example_store())
        if loaded is None:
            self.alert("这条例句的审校资料暂不可用。")
            return
        example = loaded["example"]
        review = example["review"]
        spans = [s for a in review["associations"] if a["status"] in {"confirmed", "corrected"} for s in a["spans"]]
        from .personal_reading import presentation, spoken_text

        text = self.annotated_sentence(
            example["text"],
            size=22,
            highlight_spans=spans,
            available_width=self._lexical_sentence_width(),
            **presentation(example),
        )
        text.style.flex = 1
        text._feedback_fragment = {
            **text._feedback_fragment,
            "kind": "lexical_example",
            "example_id": identity,
            "example_snapshot": deepcopy(example),
            "spans": spans,
        }
        children = [
            u.row(
                text,
                *(
                    []
                    if example.get("personal_reading", {}).get("pending")
                    else [
                        u.speaker_button(
                            lambda w: self.speak_text(spoken_text(example)),
                            description="播放日语：" + example["text"],
                        )
                    ]
                ),
            ),
            self.natural_translation_label(
                example["text"], example["chinese_translation"], resource=example, size=16
            ),
            *self.order_translation_rows(
                example["text"], example["chinese_translation"], explicit=example.get("order_translation")
            ),
        ]
        for field, caption in (("japanese", "日语待核"), ("chinese_translation", "中文译文待核")):
            decision = review[field]
            if decision["status"] == "uncertain" and not (
                field == "chinese_translation" and example.get("personal_revision")
            ):
                children.append(u.label(caption, size=14, color=u.MUTED))
        for assoc in loaded["associations"]:
            block = u.label(assoc.caption, size=15)
            configure_study_ranges(block, [(0, assoc.study_end)])
            children.extend([
                block,
                u.button("词条", lambda w, wid=assoc.word_id: self.open_content_word(wid), compact=True),
            ])
        if loaded["shared_id"]:
            shared_id = loaded["shared_id"]
            children.append(u.button("关联学习项", lambda w: self.show_example_detail(shared_id)))
        from .personal_content_notes_ui import append_notes

        append_notes(self, u, children, "lexical_example", example, page="lexical_example_detail")
        children.append(u.button("审校与来源", lambda w: self.show_lexical_example_sources(identity), compact=True))
        self.screen("lexical_example_detail", "例句", *children,
                    **native_form_args("lexical_example_detail", children))

    @page_view(detail=True)
    def show_lexical_example_sources(self, identity):
        example = self.repo.get_example(identity)
        if not example or not example.get("review"):
            self.alert("这条例句的审校资料暂不可用。")
            return
        model = build_lexical_sources_model(identity, example)
        children = build_lexical_sources_page(
            model,
            sentence_source_widgets=self.sentence_source_rows(example["text"]),
            natural_label=self.natural_translation_label(
                model.reviewed_zh_source_jp, model.reviewed_zh_text, prefix="随包审校中文：", size=15
            ),
            natural_review_rows=self.natural_translation_review_rows(
                model.reviewed_zh_source_jp, model.reviewed_zh_text
            ),
            order_rows=self.order_translation_rows(
                model.reviewed_zh_source_jp,
                model.reviewed_zh_text,
                explicit=model.order_translation_explicit,
            ),
            on_open_url=lambda address, caption, summary: self.open_url(address, title=caption, summary=summary),
        )
        self.screen("lexical_example_sources", "审校与来源", *children,
                    **native_form_args("lexical_example_sources", children))

    def _lexical_source_credit(self, source):
        return build_lexical_source_credit_widgets(
            build_lexical_source_credit(source),
            on_open_url=lambda address, caption, summary: self.open_url(address, title=caption, summary=summary),
        )

    def _lexical_provenance_children(self, snapshot, *, shown_review_pair=None):
        """Render portable source credits only on the shared example's source page."""
        model = build_lexical_provenance_model(snapshot, shown_review_pair=shown_review_pair)
        reviewed = snapshot.get("reviewed_text")
        zh = model.chinese_translation
        natural_label = (
            self.natural_translation_label(reviewed, zh, prefix="审校后中文：", size=15)
            if zh and reviewed
            else None
        )
        natural_review_rows = (
            self.natural_translation_review_rows(reviewed, zh) if model.show_review_rows and reviewed and zh else []
        )
        order_rows = self.order_translation_rows(reviewed, zh) if zh and reviewed else []
        return build_lexical_provenance_widgets(
            model,
            natural_label=natural_label,
            natural_review_rows=natural_review_rows,
            order_rows=order_rows,
            on_open_url=lambda address, caption, summary: self.open_url(address, title=caption, summary=summary),
        )

    @page_view()
    def show_lexical_example_library(self, widget=None, *, query="", state="all", offset=0):
        self._render_lexical_example_library(query, state, offset)

    def _render_lexical_example_library(self, query="", state="all", offset=0):
        query_input = u.toga.TextInput(
            value=query, placeholder="搜索词库例句、罗马音或中文", style=u.Pack(margin_bottom=6)
        )
        state_picker = u.selection(items=list(STATES), style=u.Pack(margin_bottom=6))
        state_picker.value = next(k for k, v in STATES.items() if v == state)
        search = lambda w: self._render_lexical_example_library(query_input.value or "", STATES[state_picker.value])
        query_input.on_confirm = search
        state_picker.on_change = search
        _example_rt.set_lexical_library_state(self, (query, state, offset), query_input, state_picker)
        page = _example_rt.service(self).load_lexical_library_page(query, state, offset)
        children = [
            query_input,
            state_picker,
            u.button("搜索", search, compact=True),
            u.label(f"共 {page['total']} 条", size=13, color=u.MUTED),
        ]
        children[-1]._feedback_fragment = {
            "kind": "lexical_example_library",
            "query": query,
            "state": state,
            "offset": offset,
            "total": page["total"],
            "ordered_example_ids": [e["id"] for e in page["rows"]],
        }
        from .personal_reading import presentation

        for index, example in enumerate(page["rows"]):
            rows = [
                self.annotated_sentence(example["text"], audio=True, **presentation(example)),
                self.natural_translation_label(
                    example["text"], example["chinese_translation"], resource=example, size=14
                ),
                *self.order_translation_rows(
                    example["text"], example["chinese_translation"], explicit=example.get("order_translation")
                ),
            ]
            if example["review_state"] == "uncertain":
                rows.append(u.label("待核", size=12, color=u.MUTED))
            rows.append(
                u.button(
                    "例句详情",
                    lambda w, eid=example["id"]: self.show_lexical_example_detail(eid),
                    compact=True,
                )
            )
            children.append(self.entry_card(*rows, index=index))
        if offset:
            children.append(
                u.button("上一页", lambda w: self._render_lexical_example_library(query, state, max(0, offset - 10)))
            )
        if offset + 10 < page["total"]:
            children.append(
                u.button("下一页", lambda w: self._render_lexical_example_library(query, state, offset + 10))
            )
        self.screen("lexical_example_library", "词库例句", *children,
                    **native_form_args("lexical_example_library", children))

    def _lexical_sentence_width(self):
        try:
            return max(80, float(self.main_window.size.width) - 112)
        except (AttributeError, TypeError, ValueError):
            return 248

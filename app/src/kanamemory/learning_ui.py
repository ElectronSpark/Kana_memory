"""Native, resumable teaching and review screens for word senses and grammar.

The original kana and word-tool queues remain owned by StudyStore.  This mixin
never replaces them, and uses the additional LearningStore for explicit study.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from . import app_clock
from copy import deepcopy
import asyncio
import random
import re

from .navigation import page_view
from .draft_notice_runtime import notices
from .answer_autoplay import autoplay_answer, autoplay_prompt
from .answer_result_ui import answer_furigana_block, answer_text, shown_answer, shown_explanation
from .learning_content import learning_items, learning_item_views, get_learning_item, learning_item_from_word
from .learning_questions import (build_learning_question, question_kinds, grade_learning_answer, TEXT_KINDS,
                                 PRONUNCIATION_KINDS, KIND_ABILITIES, LISTENING_KINDS, OPT_IN_LISTENING_KINDS,
                                 AUDIO_WORD_KIND, READING_CHOICE_KIND, CONTEXT_CHOICE_KIND,
                                 PREFERENCE_VERSION, SOUND_PREFERENCE_VERSION,
                                 audio_ready_kinds, stored_enabled_kinds)
from .question_instruction_ui import instruction_widgets, listening_choice_cue
from .question_support import (clean_prompt_preferences, build_prompt_block, prompt_audio_text, accent_caption,
                               learning_text_role, option_labels, lesson_title_role, course_answer_audio_text)
from .typography import configure_text_role, configure_study_ranges
from .example_ui import ExampleUIMixin
from .structured_lesson_ui import teaching_block, original_notes, block_widget, grammar_introduction
from .card_reading_options import course_page as card_page
from .card_quote_readings import drop_kana_echo
from .study_path_ui import StudyPathUIMixin
from .ai_ui import AIUIMixin
from .learning_pitch_ui import LearningPitchUIMixin, answer_diagram
from .pitch_practice import is_pitch_question
from .new_dispatch import study_path_available
from .intro_batch_ui import IntroBatchUIMixin, INTRO_BATCH_PAGES, origin_labels
from .content_library_ui import ContentLibraryUIMixin
from . import course_answer_runtime
from . import course_teaching_runtime as teaching
from . import browse_bank_runtime as _browse_bank_rt
from . import app_views_runtime as _views_rt
from . import learning_runtime as _learning_rt
from . import swipe_runtime as _swipe_rt
from .swipe_navigation import SWIPE_NEXT, SWIPE_PREVIOUS, adjacent_ids
from .learning import display as _learning_display
from .learning.ui import detail_pages as _detail_pages
from .learning.ui import kana_intro_pages as _kana_intro_pages
from .learning.ui import library_pages as _library_pages
from .learning.ui import settings_pages as _settings_pages
from .course_answer_runtime import answer_session
from .course_line.answer_display import ANSWER_COMPARISON, ANSWER_PITCH, ANSWER_SEQUENCE, detail_model
from .course_line.answer_model import EditFailed, EditKept, EditLeft
from .course_line.teaching_model import GuideEmpty, GuideNext, GuideSaveFailed
from . import ui_components as u

LEARNING_BUSY_STATUS = "草稿暂未保存（数据库正忙），继续输入或提交时会重试。"
LEARNING_AUDIO_PLAY_FAILED = "播放失败，请检查日语语音后重试；本题尚未评分。"
LEARNING_AUDIO_SAVE_FAILED = "语音已播放，但播放状态未保存。请重试；本题尚未评分。"
LEARNING_AUDIO_OPTIONS_BUSY = "数据库正忙，暂未显示选项。请再试一次。"
# Design 12 N11: the page of a wait shorter than the exposure guard (RETRIEVAL_DELAY_SECONDS).
from .course_line.display import SHORT_WAIT_TEXT, SHORT_WAIT_TITLE
from .course_runtime import short_wait

LEARNING_ACTIVE = {"learning_familiarity", "learning_intro", "learning_prerequisite", "learning_guide", "learning_question", "learning_feedback", "study_reference"} | INTRO_BATCH_PAGES
LEARNING_PAGES = LEARNING_ACTIVE | {"learning_wait", "learning_done"}
LEARNING_PREFS = "learning_preferences_v1"
PROMPT_PREFS = "prompt_display_v1"
# The orientation screen (design 12 UI1) and the settings button that opens it.
STUDY_ORIENTATION_TITLE = "学习方式"   # one learner-facing name with the home card (2026-11-18)
# A lesson that is only read (brief J6 R1): the line above its one button, and the button.
READ_ONLY_LINE, READ_ONLY_DONE = "这一项只需了解，不出题。", "知道了"
# One queue pass spends at most this long exchanging withdrawn tasks (always at least one): a learner may
# have dozens queued, each exchange plans a task for its lesson, and the pass runs on the main thread when a
# round starts. The rest follow at later passes, the soonest answerable first, and one that is reached before
# its turn is exchanged when it would be shown (LearningUIMixin._replace_withdrawn_questions).
WITHDRAWN_PASS_SECONDS = 0.5
EXAM_COMMON_CATEGORY = "考试与常用补充"
EXAM_COMMON_TRACK = "exam-common-20261025"
KIND_LABELS = {
    "vocab_meaning": "词义理解", "vocab_audio_meaning": "听词辨义", "vocab_reading": "单词读法",
    "vocab_recall": "按意义提取单词", "vocab_orthography": "单词写法", "vocab_usage": "语境与搭配",
    "vocab_zh_ja_contrast": "中日表达辨析", "grammar_meaning": "语法含义", "grammar_cloze": "接续与填空",
    "grammar_transform": "活用与转换", "grammar_reorder": "句子重组", "targeted_correction": "找错并修正",
    "reading_comprehension": "短篇理解", "listening_comprehension": "短句听力", "controlled_sentence_production": "受控造句",
    "pronunciation_rule": "读音规则辨析", "pronunciation_application": "读音规则应用",
    AUDIO_WORD_KIND: "听词选词", READING_CHOICE_KIND: "看词选读音", CONTEXT_CHOICE_KIND: "读句选词",
    "grammar_audio_meaning": "听句辨义",
}
KIND_GROUPS = {
    "理解与辨析": {"vocab_meaning", "vocab_zh_ja_contrast", "grammar_meaning", "reading_comprehension"},
    "点选读音与写法": {READING_CHOICE_KIND, "vocab_orthography"},
    "输入读音与单词": {"vocab_reading", "vocab_recall"},
    "语境填词（部分需键入）": {"vocab_usage"},
    "听词选词": {AUDIO_WORD_KIND},
    "读句选词（无中文）": {CONTEXT_CHOICE_KIND},
    "句子重组": {"grammar_reorder"},
    "语法填空（部分需键入）": {"grammar_cloze"},
    "语法改写与造句": {"grammar_transform", "targeted_correction", "controlled_sentence_production"},
    "听力理解": OPT_IN_LISTENING_KINDS,
    "读音规则": set(PRONUNCIATION_KINDS),
}


ALL_LIBRARIES = "全部库"


class LearningUIMixin(IntroBatchUIMixin, LearningPitchUIMixin, AIUIMixin, StudyPathUIMixin, ExampleUIMixin,
                      ContentLibraryUIMixin):
    def _learning_prompt_block(self, question, preferences=None, *, size=20, known_ids=None):
        return build_prompt_block(self, question, preferences, size=size, known_ids=known_ids)

    def _learning_context_support(self, question, known=None, *, probe=False):
        """Show only locally reviewed background help, never raw hint fields.

        known: the page's one course_planning.known_ids read; read here when the caller has none.
        probe: a probe page (J6 R6) shows no gloss of the question's own target (a word gloss or an unmet
        requirement naming the target would carry its meaning).
        """
        data = _learning_rt.context_support_data(self, question, known=known, probe=probe)
        children = []
        if data.context_hint:
            children.append(u.label(data.context_hint, size=13, color=u.MUTED))
        if data.gloss_text:
            note = u.label(data.gloss_text, size=13, color=u.MUTED)
            configure_study_ranges(note, list(data.gloss_study_ranges))
            children.append(note)
        if len(data.rule_hints) >= 3:
            children.append(self._unmet_rule_hint_group(data.rule_hints))
        else:
            children.extend(self._unmet_rule_hint_row(hint) for hint in data.rule_hints)
        return children

    def _unmet_rule_hint_rows(self, question, known, requires=None):
        """One collapsed row per rule (or one compact group row when >= 3) the question shows before its lesson (D8).

        Opening a row shows the rule lesson's short text in place; nothing is saved
        and it is not counted as help on the target.
        """
        from .question_support import unmet_rule_hints
        from .question_kinds.grammar_audio_meaning import shown_before_answer
        hints = [hint for hint in unmet_rule_hints(question, known, requires=requires)
                 if shown_before_answer(question, hint.get("title"), *hint.get("lines", ()))]
        if len(hints) >= 3:
            return [self._unmet_rule_hint_group(hints)]
        return [self._unmet_rule_hint_row(hint) for hint in hints]

    @staticmethod
    def _unmet_rule_hint_group(hints):
        title = f"还没学的规则（{len(hints)} 项）"
        body = u.col()
        opened = False

        def toggle(widget=None, **kwargs):
            nonlocal opened
            opened = not opened
            body.clear()
            if opened:
                for hint in hints:
                    body.add(u.label("• " + hint["title"], size=12, bold=True, color=u.MUTED, margin_bottom=2))
                    body.add(*(u.label(line, size=13, color=u.MUTED) for line in hint["lines"]))
            trigger.text = title + (" ▾" if opened else " ▸")

        trigger = u.button(title + " ▸", toggle, compact=True, multiline=True,
                           font_size=12, color=u.MUTED, margin_bottom=2)
        row = u.col(trigger, body, margin_bottom=4)
        row._unmet_rule_hints = [hint["id"] for hint in hints]
        return row

    @staticmethod
    def _unmet_rule_hint_row(hint):
        title = "还没学的规则：" + hint["title"]
        body = u.col()
        opened = False

        def toggle(widget=None, **kwargs):
            nonlocal opened
            opened = not opened
            body.clear()
            if opened:
                body.add(*(u.label(line, size=13, color=u.MUTED) for line in hint["lines"]))
            trigger.text = title + (" ▾" if opened else " ▸")

        trigger = u.button(title + " ▸", toggle, compact=True, multiline=True,
                           font_size=12, color=u.MUTED, margin_bottom=2)
        row = u.col(trigger, body, margin_bottom=4)
        row._unmet_rule_hint = hint["id"]
        return row

    def _ensure_kana_introduction_checkpoint(self, question):
        """Persist a just-created queue before teaching can return from show_question.

        A normal question screen creates this checkpoint through _checkpoint;
        teaching returns before that screen exists. Never use the current UI's
        input bindings here: they may still contain a previous question's draft.
        """
        from .kana_practice_runtime import kana_session, session_assisted
        session = kana_session(self)
        assisted = session_assisted(self, session.session_id)
        _learning_rt.service(self).ensure_kana_intro_checkpoint(session, question, assisted)

    def show_kana_introduction(self, question):
        from .kana_practice_runtime import kana_session
        try:
            self._ensure_kana_introduction_checkpoint(question)
        except ValueError as exc:
            self.alert("无法开始介绍，已保存的练习保持不变：" + str(exc))
            return
        data, familiarity, diagram, rule_deps = _learning_rt.service(self).kana_intro_context(question)
        _learning_rt.set_kana_intro_question(self, question)
        session = kana_session(self)
        context = (session.session_id, session.question_index, question)
        if familiarity is None:
            model = _learning_display.build_kana_familiarity_model(
                script_label=data["script_label"],
                prompt=question.prompt,
                handwriting_audio_text=question.audio_text if question.kind == "kana_handwriting" else None,
            )
            children = _kana_intro_pages.build_kana_familiarity_page(
                model,
                on_speak=self.speak_text,
                on_select=lambda level, expected=context: self.select_kana_familiarity(level, expected=expected),
            )
            self.screen("kana_introduction", "开始前", *children)
            return
        from .kana_rule_ui import rule_help_widgets
        rule_widgets = rule_help_widgets(self, rule_deps)
        model = _learning_display.build_kana_intro_model(data, familiarity_level=familiarity["level"], diagram=diagram)
        children = _kana_intro_pages.build_kana_intro_page(
            model,
            rule_widgets=rule_widgets,
            on_speak=self.speak_text,
            on_finish=lambda _w, expected=context: self.finish_kana_introduction(expected=expected),
        )
        self.screen("kana_introduction", model.title, *children)

    def select_kana_familiarity(self, level, *, expected=None):
        from .kana_practice_runtime import kana_session
        session = kana_session(self)
        current = (session.session_id, session.question_index, _learning_rt.kana_intro_question(self))
        if self.page != "kana_introduction" or (expected is not None and expected != current):
            return
        try:
            from .new_dispatch import enabled
            _learning_rt.service(self).select_kana_familiarity(*current, level, fair_new=enabled(self))
        except ValueError as exc:
            self.alert("熟悉程度未更改：" + str(exc))
            return
        if level == "familiar" and study_path_available(self):
            self.continue_study_path(_checkpoint_saved=True)
        elif study_path_available(self):
            # A selected teaching depth must open this introduction, not let
            # ordinary due work replace the page before its content is shown.
            question = current[2]
            self.show_question(_first_teaching=True,
                _first_teaching_targets={(question.content_id,question.script)})
        else:
            self.show_question()

    def finish_kana_introduction(self, widget=None, *, expected=None, **kwargs):
        from .kana_practice_runtime import kana_session
        session = kana_session(self)
        current = (session.session_id, session.question_index, _learning_rt.kana_intro_question(self))
        if self.page != "kana_introduction" or (expected is not None and expected != current):
            return
        from .new_dispatch import enabled
        _learning_rt.service(self).finish_kana_intro(*current, fair_new=enabled(self))
        if study_path_available(self):
            self.continue_study_path(_checkpoint_saved=True)
        else:
            self.show_question()

    def show_kana_intro_wait(self, due):
        model = _learning_display.build_kana_intro_wait_model(self._learning_due_label(due))
        children = _kana_intro_pages.build_kana_intro_wait_page(
            model,
            next_content_widgets=self.learning_next_content_controls() if study_path_available(self) else (),
            on_check=self.check_learning_wait,
            on_home=self.show_home,
        )
        self.screen("kana_intro_wait", "稍后试一题", *children)
        self.arm_learning_wait(due)

    def arm_learning_wait(self, due):
        """Resume a visible wait at its real deadline, without polling the DB."""
        _learning_rt.arm_learning_wait(self, due)

    def tick_learning_wait(self, token, due):
        _learning_rt.tick_learning_wait(self, token, due)

    def continue_added_learning(self, widget=None, **kwargs):
        if study_path_available(self):
            self.continue_study_path()
        else:
            self.continue_learning()

    def check_learning_wait(self, widget=None, **kwargs):
        """A waiting screen checks all main study work, not just its old lane."""
        if (self.page not in {"kana_intro_wait", "learning_wait"}
                or getattr(self, "_leave_confirmation_active", False)):
            return
        if (study_path_available(self)
                and _learning_rt.service(self).practice_lane() == "main"):
            self.continue_study_path()
        elif self.page == "kana_intro_wait":
            self.show_question()
        else:
            self.continue_learning()

    def learning_preferences(self):
        audio_ready = bool(getattr(getattr(self, "platform", None), "tts_ready", False))
        return {"enabled": audio_ready_kinds(self._saved_learning_kinds(), audio_ready)}

    def _saved_learning_kinds(self):
        """The learner's choice, whether or not this device can speak right now."""
        return _learning_rt.service(self).saved_learning_kinds(KIND_LABELS)

    def learning_items_available(self, *, family=None, views=False):
        """Catalogue, enrolled and retained AI items, resolved; with ``family`` only that family's, in the same order.

        Catalogue rows of other families are then never copied: with a large
        library that copy, not the page, was most of a library render (N8UI).
        ``views``: for a page that only reads (the library list), catalogue
        rows are learning_item_views (their question templates are neither
        copied nor, for an extension library, decoded); deepcopy(row) is the
        plain item, which is what the list hands to its handlers.
        """
        listed = learning_item_views if views else learning_items
        return _learning_rt.service(self).items_available(family=family, list_catalogue=listed)

    def learning_reading_label(self, item):
        prefs = self._pitch_preferences()
        reading = item.get('reading', '')
        if item.get('personal_reading'):
            return '读法待核' if item['personal_reading']['pending'] else reading
        from .pitch_accent import lesson_accents
        values = lesson_accents(item) if prefs['number'] else ()
        return reading + (' ' + '／'.join(accent_caption(n) for n in values) if values else '')

    def learning_reading_rows(self, item):
        """The reading line of the 单词 page (reading, pitch mark, speaker), also under the 详细 page's headword."""
        return [u.row(u.label(self.learning_reading_label(item), size=19, flex=1, text_role="study"),
            *([] if item.get('personal_reading', {}).get('pending') else [u.speaker_button(lambda w: self.speak_text(item["reading"]))]))] if item.get("reading") else []

    def pronunciation_audio_examples(self, item, *, rendered=()):
        """Play only explicit complete teaching examples, outside quiz screens."""
        if item.get("domain") != "pronunciation":
            return None
        rows = []
        # Deduplicate only speakers actually present in this view. Compact
        # teaching omits the example cards, and alternate spoken readings of
        # the same visible sentence must remain independently playable.
        played = set()
        pending = list(rendered)
        while pending:
            node = pending.pop()
            value = getattr(node, "_example_audio_text", None)
            if isinstance(value, str):
                played.add(value)
            pending.extend(getattr(node, "children", ()))
        for example in item.get("instruction", {}).get("audio_examples", []):
            text = example.get("text", "")
            if not isinstance(text, str) or not text.strip() or text in played:
                continue
            played.add(text)
            rows.append(u.row(u.label(example.get("label") or text, size=18, flex=1,
                                      text_role=example.get("text_role", "study")),
                              u.speaker_button(lambda w, value=text: self.speak_text(value))))
        return u.col(*rows) if rows else None

    def pronunciation_pitch_examples(self, item):
        """Authored teaching diagrams only; never derive an answer hint."""
        if item.get("domain") != "pronunciation":
            return None
        from .pitch_display import _mora_lines, _available_width, clean_pitch_preferences
        # Sentence teaching is an explicit exercise illustration, independent
        # of optional lexical -/_ ruby. Never fabricate one sentence accent number.
        sentence_examples = item.get("instruction", {}).get("sentence_pitch_examples", [])
        if sentence_examples:
            from .structured_lessons import lesson_view
            from .learning_pitch_ui import _width
            from .pitch_practice_ui import fixed_pitch_diagram
            from . import pitch_practice
            taught = {block.get("pitch_practice", {}).get("review", {}).get("content_sha256")
                for block in lesson_view(item).get("blocks", []) if block.get("kind") == "pitch_sequence"}
            examples = [example for example in sentence_examples
                if example["pitch_practice"]["review"]["content_sha256"] not in taught]
            if not examples:
                return None
            def diagram(example):
                question = {"input_mode": "pitch_fill", "pitch_practice": example["pitch_practice"]}
                data = pitch_practice.fixed_view(question, reveal=True)
                if example.get("label"):
                    data["label"] = example["label"]
                return fixed_pitch_diagram(u, **data, width=_width(self), show_counts=False)
            # Legacy lessons without a structured sentence block still give
            # their first authored sentence before asking learners to try it.
            children = []
            if not taught:
                children.append(diagram(examples[0]))
                examples = examples[1:]
            if examples:
                body = u.col()
                def toggle_sentence(widget=None, **kwargs):
                    if body.children:
                        body.clear(); trigger.text = "更多句子示例"
                    else:
                        for example in examples:
                            body.add(diagram(example))
                        trigger.text = "收起句子示例"
                trigger = u.button("更多句子示例", toggle_sentence, compact=True)
                children.extend([trigger, body])
            return u.col(*children)
        prefs = clean_pitch_preferences(self._pitch_preferences())
        if not prefs["contour"] and not prefs["number"]:
            return None
        from .structured_lessons import lesson_view
        taught = [block for block in lesson_view(item).get("blocks", []) if block.get("kind") == "pitch"]
        if taught:
            from .pitch_practice_ui import pitch_diagram
            from .learning_pitch_ui import _width
            existing = {(tuple(block["morae"]), tuple(block["levels"]), block.get("number")) for block in taught}
            examples = [example for example in item.get("instruction", {}).get("pitch_examples", [])
                if (tuple(example.get("morae", [])), tuple(example.get("levels", [])), example.get("number")) not in existing]
            if not examples:
                return None
            body = u.col()
            def toggle(widget=None, **kwargs):
                if body.children:
                    body.clear()
                    trigger.text = "更多音高示例"
                else:
                    for example in examples:
                        body.add(pitch_diagram(u, example["morae"], example["levels"],
                            word_mora_count=example.get("word_mora_count"), label=example.get("label"),
                            number=example.get("number") if prefs["number"] else None,
                            width=_width(self), show_counts=True))
                    trigger.text = "收起音高示例"
            trigger = u.button("更多音高示例", toggle, compact=True)
            return u.col(trigger, body)
        blocks = []
        for example in item.get("instruction", {}).get("pitch_examples", []):
            morae, levels = example.get("morae", []), example.get("levels", [])
            position = example.get("number")
            if (not morae or len(morae) != len(levels) or not all(level in {"H", "L"} for level in levels)
                    or not all(isinstance(mora, str) and mora for mora in morae)
                    or type(position) is not int or not 0 <= position <= len(morae)):
                continue
            caption = example.get("label", "音高示意")
            if prefs["number"]:
                caption += f" · 调号 [{position}]"
            children = [u.label(caption, size=13, color=u.MUTED)]
            if prefs["contour"]:
                offset = 0
                for line in _mora_lines(morae, _available_width(self), 20, max(0.5, u.font_scale())):
                    cells = []
                    for mora, width, size in line:
                        mark = "-" if levels[offset] == "H" else "_"
                        offset += 1
                        cells.append(u.col(
                            u.label(mark, size=size, font_family="monospace", color=u.GREEN, bold=True,
                                    text_align="center", width=width, margin_bottom=0, wrap=False),
                            u.label(mora, size=size, text_role="study", text_align="center", width=width,
                                    margin_bottom=0), width=width))
                    children.append(u.row(*cells, margin_bottom=4))
            blocks.append(u.col(*children, margin_bottom=8))
        return u.col(*blocks) if blocks else None

    @page_view()
    def show_practice_hub(self, widget=None, **kwargs):
        children = _settings_pages.build_practice_hub_page(
            on_kana_setup=self.show_practice_setup,
            on_word_drill=self.show_word_drill_setup,
            on_romaji_tool=self.show_romaji_input_tool,
            on_continue_learning=self.continue_learning,
            on_ai_center=self.show_ai_center,
            on_learning_settings=self.show_learning_settings,
        )
        self.screen("practice_hub", "练习", *children)

    @page_view()
    def show_romaji_input_tool(self, widget=None, **kwargs):
        from .romaji_input_ui import show_romaji_tool
        show_romaji_tool(self, u)

    @page_view()
    def show_learning_library(self, widget=None, *, family="grammar", offset=0, query="", category="全部主题",
                              library=ALL_LIBRARIES, **kwargs):
        from .library_search import LessonQuery
        from .material_runtime import saved_listening_action
        search = LessonQuery(query)
        loaded = self.learning_items_available(family=None if family == "pronunciation" or search else family,
                                               views=True)
        model = _learning_rt.service(self).build_library_page_model(
            loaded,
            family=family,
            offset=offset,
            query=query,
            category=category,
            library=library,
        )
        handles = _library_pages.build_learning_library_page(
            model,
            on_open_kana=self.show_kana,
            on_select_tab=lambda tab_family: self.show_learning_library(family=tab_family),
            on_filter=lambda q, cat, lib: self.show_learning_library(family=family, query=q, category=cat, library=lib),
            on_open_words=self.show_words,
            on_open_examples=self.show_example_library,
            on_open_reader=getattr(self, "show_local_reading", None),
            on_listen_saved=saved_listening_action(self, lambda: handles.query_control),
            on_open_ai=self.show_ai_center,
            on_open_other_tab=lambda other: self.show_learning_library(
                family=other, query=query, category=model.category, library=model.library
            ),
            on_enroll_next=self.enroll_learning,
            on_open_detail=self.show_learning_detail,
            on_page_move=lambda new_offset: self.show_learning_library(
                family=family, offset=new_offset, query=query, category=model.category, library=model.library
            ),
            on_open_question_bank=self.show_question_bank,
            on_open_records_browse=self.show_records_browse,
            on_open_kanji_catalog=getattr(self, "show_character_catalog", None),
        )
        _learning_rt.bind_library_page(
            self,
            family=family,
            query_control=handles.query_control,
            category_control=handles.category_control,
            owner_control=handles.owner_control,
        )
        _learning_rt.set_detail_browse_ids(self, model.matched_ids)
        self.screen("learning_library", "学习库", *handles.children)
        self.retention_checks().expose_many(list(model.exposed_summary_items), "summary")

    @page_view(detail=True)
    def show_learning_detail(self, item, *, answer_context=None):
        self._render_learning_detail(item, answer_context=answer_context)

    def _render_learning_detail(self, item, *, answer_context=None):
        svc = _learning_rt.service(self)
        item = svc.resolve_detail_item(
            item,
            available_views_fn=lambda: self.learning_items_available(views=True),
            get_catalogue_item=get_learning_item,
        )
        if item is None:
            return False
        _learning_rt.set_detail_item(self, item)
        verified_teaching, enrolled = svc.prepare_detail(item)
        card = {}  # a verdict on the page: every card reading (design 02, teaching cards)
        fb_nodes = []
        if answer_context and answer_context[0].get("target_id") == item["id"]:
            from .semantic_errors import feedback_nodes
            fb_nodes = list(feedback_nodes(u, *answer_context))
        else:
            card = card_page(self)
        reading_widgets = self.learning_reading_rows(item)
        origin_widgets = origin_labels(item)
        teaching_widget = teaching_block(u, item, speak=self.speak_text, **card)
        kanji_supplement_widgets = (
            _views_rt.build_word_script_supplement_widgets(self, item.get("title"))
            if item.get("family") == "word"
            else ()
        )
        example_widget = self.example_cards(item, known_ids=self._intro_batch_known_ids(known=card.get("known_ids")))
        pitch_widget = self.pronunciation_pitch_examples(item)
        rendered_so_far = [
            *fb_nodes,
            *reading_widgets,
            *origin_widgets,
            teaching_widget,
            example_widget,
            *([pitch_widget] if pitch_widget is not None else []),
        ]
        audio_widget = self.pronunciation_audio_examples(item, rendered=rendered_so_far)
        orig_notes = original_notes(u, item, **card)
        personal_notes: list = []
        from .personal_content_notes_ui import append_notes
        append_notes(self, u, personal_notes, "lesson", item, page="learning_detail")
        pos_line, prev_id, next_id = None, None, None
        if answer_context is None:
            idx, total, prev_id, next_id = adjacent_ids(_learning_rt.detail_browse_ids(self), item["id"])
            if idx >= 0:
                pos_line = f"第 {idx + 1} / {total} 项 · 可左右滑动切换"
        model = _learning_display.build_detail_page_model(
            item,
            title_role=lesson_title_role(item),
            verified_teaching=verified_teaching,
            enrolled=bool(enrolled),
            position_line=pos_line,
            previous_content_id=prev_id,
            next_content_id=next_id,
        )

        def move_item(cid: str) -> None:
            self._render_learning_detail(cid)

        children = _detail_pages.build_detail_page(
            model,
            feedback_nodes=fb_nodes,
            reading_widgets=reading_widgets,
            origin_widgets=origin_widgets,
            teaching_widget=teaching_widget,
            example_widget=example_widget,
            pitch_widget=pitch_widget,
            audio_widget=audio_widget,
            original_notes_widget=orig_notes,
            personal_note_widgets=personal_notes,
            on_generate_examples=lambda _w: self.show_ai_form("examples", target_id=item["id"]),
            on_open_dependencies=lambda _w: self.show_learning_dependencies(item),
            on_enroll=lambda _w: self.enroll_learning(item),
            on_open_diagnostic=lambda _w: self.show_diagnostic_scope(scope_ids=[item["id"]]),
            on_open_references=lambda _w: self.show_learning_sources(item),
            on_open_question_bank=lambda _w: self.show_question_bank_item(item["id"]),
            on_open_records=(lambda _w: self.show_records_browse_item_detail(item["id"]))
            if answer_context is None else None,
            on_move_item=move_item if (prev_id is not None or next_id is not None) else None,
            kanji_supplement_widgets=kanji_supplement_widgets,
        )
        self.screen("learning_detail", model.page_title, *children)
        _swipe_rt.sync_inplace_view_key(self, "show_learning_detail", item["id"])
        if prev_id is not None or next_id is not None:
            def on_step(direction: int) -> bool:
                target = next_id if direction == SWIPE_NEXT else (prev_id if direction == SWIPE_PREVIOUS else None)
                if target is None:
                    return False
                return bool(self._render_learning_detail(target))

            _swipe_rt.bind(self, on_step)
        else:
            _swipe_rt.bind(self, None)
        self.retention_checks().expose_many([{"id": item["id"], "abilities": item.get("abilities", [])}], "instruction")
        return True

    @page_view()
    def show_question_bank(self, widget=None, *, family=None, query=None, selected_kind=None, offset=None, **kwargs):
        _browse_bank_rt.show_question_bank_lessons(
            self, family=family, query=query, selected_kind=selected_kind, offset=offset
        )

    @page_view(detail=True)
    def show_question_bank_item(self, content_id, *, query=None, selected_kind=None, offset=None, **kwargs):
        _browse_bank_rt.show_question_bank_item(
            self, content_id, query=query, selected_kind=selected_kind, offset=offset
        )

    @page_view(detail=True)
    def show_question_bank_detail(self, content_id, index=0, **kwargs):
        _browse_bank_rt.show_question_bank_detail(self, content_id, index)

    @page_view()
    def show_records_browse(self, widget=None, *, active_tab=None, query=None, status_filter=None, offset=None, **kwargs):
        _browse_bank_rt.show_records_browse(
            self, active_tab=active_tab, query=query, status_filter=status_filter, offset=offset
        )

    @page_view(detail=True)
    def show_records_browse_item_detail(self, content_id, **kwargs):
        _browse_bank_rt.show_records_browse_item_detail(self, content_id)

    @page_view(detail=True)
    def show_records_browse_kana_detail(self, content_id, **kwargs):
        _browse_bank_rt.show_records_browse_kana_detail(self, content_id)

    @page_view(detail=True)
    def show_learning_sources(self, item):
        from .learning_content import learning_sources
        known = {source["id"]: source for source in learning_sources()}
        instruction = item.get("instruction", {})
        review_sections, reviewed_pairs = [], set()
        for text, translation in [
            (instruction.get("example", ""), instruction.get("translation", "")),
            *[(ex.get("text", ""), ex.get("translation", "")) for ex in instruction.get("examples", [])],
        ]:
            if (text, translation) not in reviewed_pairs:
                rows = self.natural_translation_review_rows(text, translation)
                if rows:
                    review_sections.append((text, rows))
                reviewed_pairs.add((text, translation))
        model = _learning_display.build_references_page_model(item, known)
        children = _detail_pages.build_references_page(model, review_sections=review_sections)
        self.screen("learning_sources", "资料", *children)

    @page_view(detail=True)
    def show_learning_dependencies(self, item):
        plan = _learning_rt.service(self).dependency_plan(item["id"], self.learning_items_available(views=True))
        model = _learning_display.build_dependencies_page_model(item, plan)
        children = _detail_pages.build_dependencies_page(
            model,
            on_open_prerequisite=self.show_learning_detail,
            on_start=lambda _w: self.enroll_learning(item),
        )
        self.screen("learning_dependencies", "前置知识", *children)

    def enroll_learning(self, item):
        svc = _learning_rt.service(self)
        refusal = svc.availability_refusal(item)
        if refusal:
            self.alert(refusal)
            return
        if not svc.teaching_allowed(item) and item.get("instruction_status") != "instruction_missing":
            self.alert("材料仍待内容核验；已保留的内容和原有进度不会删除。")
            return
        if item.get("instruction_status") == "instruction_missing":
            self.alert("这个读法与义项的材料尚不完整，暂不加入学习。")
            return
        if item.get("domain") == "pronunciation" and not set(PRONUNCIATION_KINDS) & set(self.learning_preferences()["enabled"]):
            # Existing explicit settings stay authoritative. Enrollment offers
            # a targeted opt-in instead of silently enabling unrelated kinds.
            children = _detail_pages.build_pronunciation_opt_in_page(
                on_enable=lambda _w: self.enable_pronunciation_learning(item),
                on_settings=self.show_learning_settings,
                on_leave=self.leave_learning,
            )
            self.screen("learning_wait", "读音规则题型尚未开启", *children)
            return
        detail_item = _learning_rt.detail_item(self) or {}
        stamp_exposure = self.page == "learning_detail" and detail_item.get("id") == item["id"]
        enrolled_items = svc.enroll_with_prerequisites(
            item,
            self.learning_items_available(views=True),
            stamp_detail_exposure=stamp_exposure,
        )
        for saved in enrolled_items:
            self._queue_learning_questions(saved)
        self.continue_added_learning()

    def enable_pronunciation_learning(self, item):
        _learning_rt.service(self).enable_pronunciation_kinds(self._saved_learning_kinds())
        self.enroll_learning(item)

    @page_view(detail=True)
    def open_word_learning(self, word):
        senses = word.get("senses") or word.get("payload", {}).get("senses") or [{}]
        sense_items = [learning_item_from_word(word, index) for index in range(len(senses))]
        model = _learning_display.build_word_sense_picker_model(word, sense_items)
        children = _detail_pages.build_word_sense_picker_page(model, on_open_sense=self.show_learning_detail)
        self.screen("learning_detail", "选择词义", *children)

    def _learning_question_plans(self, item, facts=None):
        return _learning_rt.queue_service(self).question_plans(
            item,
            enabled_kinds=self.learning_preferences()["enabled"],
            facts=facts,
        )

    def _queue_learning_questions(self, item, exposure_tables=None, *, early_ability=None, facts=None):
        """Queue missing questions for ``item``; respects sealed rounds and early-practice admission."""
        _learning_rt.queue_service(self).queue_questions(
            item,
            plans_fn=self._learning_question_plans,
            build_question=build_learning_question,
            exposure_tables=exposure_tables,
            early_ability=early_ability,
            facts=facts,
        )

    def _replace_withdrawn_questions(self, question_id=None):
        """Exchange queued tasks of a form the app no longer asks for current tasks; returns how many were exchanged."""
        return _learning_rt.queue_service(self).replace_withdrawn_questions(
            question_id,
            pass_seconds=WITHDRAWN_PASS_SECONDS,
        )

    def _queue_missing_learning_questions(self):
        """Queue a question for every lesson direction that has none; the exposure records are read once."""
        _learning_rt.queue_service(self).queue_missing_questions(
            replace_withdrawn_fn=self._replace_withdrawn_questions,
            queue_item_fn=self._queue_learning_questions,
        )

    @page_view()
    def show_learning_settings(self, widget=None, **kwargs):
        from . import learning_questions
        from .intro_batch import SIZE_RANGES
        svc = _learning_rt.service(self)
        model = _learning_display.build_learning_settings_model(
            KIND_GROUPS,
            KIND_LABELS,
            learning_questions.KIND_LABELS,
            set(self._saved_learning_kinds()),
            system_japanese=svc.system_japanese(),
            batch_sizes=svc.intro_batch_sizes(),
            size_ranges=SIZE_RANGES,
            learning_steps_preset=svc.learning_steps_preset(),
            group_course_operations=svc.group_course_operations(),
            operation_counts=svc.operation_counts(),
            operation_responses=svc.operation_responses(),
            operation_instructions=svc.operation_instructions(),
            word_intake_mode=svc.word_intake_mode(),
            grammar_first=svc.grammar_first(),
            non_typing_only=svc.non_typing_only(),
        )
        handles = None
        active = _learning_rt.settings_guard(self)

        def while_bound(callback):
            # A native change event can arrive after a redraw. The original
            # controls may also be restored by Back with a new page token.
            def dispatch(*args, **kwargs):
                if active(handles):
                    return callback(*args, **kwargs)
            return dispatch

        handles = _settings_pages.build_learning_settings_page(
            model,
            heading_builder=self.heading,
            on_change_kinds=while_bound(self.change_learning_kinds),
            on_toggle_system_input=while_bound(svc.set_system_japanese),
            on_change_batch_sizes=while_bound(lambda _w: self.change_intro_batch_sizes()),
            on_change_learning_steps=while_bound(lambda _w: self.change_learning_steps()),
            on_toggle_operation_groups=while_bound(svc.set_group_course_operations),
            on_toggle_grammar_first=while_bound(svc.set_grammar_first),
            on_toggle_non_typing=while_bound(svc.set_non_typing_only),
            on_change_word_intake=while_bound(lambda label: svc.set_word_intake_mode(
                _learning_display.word_intake_code(label))),
            on_continue=while_bound(self.continue_added_learning),
            on_add_content=while_bound(self.show_study_path_add),
            on_kana_setup=while_bound(self.show_practice_setup),
            on_orientation=while_bound(lambda w: self.show_study_orientation(w)),
        )
        _learning_rt.bind_settings_controls(
            self,
            group_switches=handles.group_switches,
            system_input=handles.system_input,
            word_size_picker=handles.word_size_picker,
            grammar_size_picker=handles.grammar_size_picker,
            learning_steps_picker=handles.learning_steps_picker,
        )
        self.screen("learning_settings", "学习安排", *handles.children)

    @page_view()
    def show_study_orientation(self, widget=None, *, then=None, changed=None, **kwargs):
        """The 学习方式 screen (design 12 UI1, D1, D2); ``then``: what to do after 确定 (default: back).

        Models from the presenter (with the focus part, UI6), page from
        arrangement/ui; this method only hands the widgets to screen().
        Going back writes nothing.
        """
        from .arrangement.ui.orientation_page import orientation_page
        from .domain import _utc
        from .study_path_runtime import StudyPathRuntimeMixin
        presenter = StudyPathRuntimeMixin.study_arrangement(self).presenter
        model = presenter.orientation_model(_utc(None), changed=changed)
        self.screen("study_orientation", STUDY_ORIENTATION_TITLE, *orientation_page(
            model, focus=presenter.focus_model(),
            on_confirm=lambda orientation, depth, focus: self._confirm_study_orientation(
                orientation, depth, then, focus=focus),
            on_choose=lambda mode: self._choose_study_orientation(mode, then),
            on_only=lambda on: self._review_filter_action(lambda service: service.set_only(on), then),
            on_restore=lambda scope: self._review_filter_action(lambda service: service.restore(scope), then),
            on_pause_add=lambda: self.show_pause_chooser(then=then),
            on_restore_members=lambda: self._review_filter_action(lambda service: service.restore_all_members(), then)))

    def _review_filter_action(self, change, then):
        """只做范围内 / 恢复 on the 学习重点 part (design 12 H8, H9): stored at once through the review filter
        service (one rearrangement of the round), then the screen again, so its state and choices agree."""
        if self.page not in {"study_orientation", "study_pause_chooser"}:
            return
        from .study_path_runtime import StudyPathRuntimeMixin
        change(StudyPathRuntimeMixin.study_arrangement(self).review_filter)
        self.show_study_orientation(then=then)

    @page_view()
    def show_pause_chooser(self, widget=None, *, then=None, **kwargs):
        """添加… under 暂不复习 (design 12 H9): the focus scope's choices not yet paused; a pick is stored at once."""
        from .arrangement.ui.pause_chooser import pause_chooser_page
        from .study_path_runtime import StudyPathRuntimeMixin
        model = StudyPathRuntimeMixin.study_arrangement(self).presenter.pause_chooser()
        self.screen("study_pause_chooser", model.header, *pause_chooser_page(
            model, on_pick=lambda scope: self._review_filter_action(lambda service: service.pause(scope), then),
            on_back=lambda: self.show_study_orientation(then=then)))

    def _choose_study_orientation(self, mode, then):
        """A card's button on the 学习方式 screen: store ``mode`` at once (one re-arrangement), show the screen again.

        The same service as the home's never-chosen card (StoreArrangement.choose_orientation); the screen
        then says 已改为…，从下一题起生效 and the card says 当前使用.
        """
        if self.page != "study_orientation":
            return
        from .study_path_runtime import StudyPathRuntimeMixin
        StudyPathRuntimeMixin.study_arrangement(self).choose_orientation(mode)
        self.show_study_orientation(then=then, changed=mode)

    def _confirm_study_orientation(self, orientation, depth, then, *, focus=None):
        """确定 on the orientation screen: the depth (unless kept), the focus, the orientation, then ``then`` or back."""
        _learning_rt.confirm_study_orientation(self, orientation, depth, then, focus=focus)

    def change_intro_batch_sizes(self):
        word_picker = _learning_rt.word_size_picker(self)
        grammar_picker = _learning_rt.grammar_size_picker(self)
        word = word_picker.value if word_picker is not None else None
        grammar = grammar_picker.value if grammar_picker is not None else None
        if word is None or grammar is None:
            return
        _learning_rt.service(self).set_intro_batch_sizes(int(word), int(grammar))

    def change_learning_steps(self):
        picker = _learning_rt.learning_steps_picker(self)
        if picker is None or picker.value is None:
            return
        code = _learning_display.learning_steps_code(picker.value)
        _learning_rt.service(self).set_learning_steps_preset(code)

    def change_learning_kinds(self, widget):
        """Change only the requested group. A restored subset in another group stays a subset."""
        if self.page != "learning_settings":
            return
        switches = _learning_rt.group_switches(self)
        group = next((kinds for title, kinds in KIND_GROUPS.items() if switches.get(title) is widget), None)
        if group is None or widget is None or type(widget.value) is not bool:
            return
        current = set(self._saved_learning_kinds())
        enabled = current | group if widget.value else current - group
        if current != enabled:
            _learning_rt.service(self).set_learning_kinds([kind for kind in KIND_LABELS if kind in enabled])

    @page_view()
    def show_settings_hub(self, widget=None, **kwargs):
        from .build_info import VERSION, BUILD_NUMBER
        model = _learning_display.build_settings_hub_model(VERSION, BUILD_NUMBER)
        children = _settings_pages.build_settings_hub_page(
            model,
            on_learning_settings=self.show_learning_settings,
            on_prompt_settings=self.show_prompt_settings,
            on_voice_settings=self.show_settings,
            on_learning_data=self.show_learning_data,
            on_content_libraries=self.show_content_libraries,
            on_feedback_manager=self.show_feedback_manager,
            on_ai_service=self.show_ai_service_settings,
            on_notices=self.show_notices,
        )
        self.screen("settings_hub", "设置", *children)

    @page_view()
    def show_learning_data(self, widget=None, **kwargs):
        children = _settings_pages.build_learning_data_page(
            on_learning_records=self.show_learning_records,
            on_progress=self.show_progress,
            on_export_backup=self.export_learning_backup,
            on_import_backup=self.import_learning_backup,
            on_convert_legacy=self.convert_legacy_learning_records,
            on_export_previous=self.export_previous_backup,
            on_delete_data=self.delete_learning_data,
            on_manage_records=getattr(self, "show_record_manager", None),
        )
        self.screen("learning_data", "学习数据", *children)

    @page_view()
    def show_record_manager(self, widget=None, **kwargs):
        from . import backup_runtime as _backup_rt
        from .backup import display as _backup_display
        from .backup.ui import manage_pages as _manage_pages
        from .record_management import CleanupOptions, ScopedExportOptions

        today = app_clock.local_now().date()
        default_start = (today - timedelta(days=6)).isoformat()
        default_end = today.isoformat()
        default_cutoff = (today - timedelta(days=7)).isoformat()
        overview = _backup_rt.record_management_overview(self)
        initial_preview = _backup_rt.preview_record_cleanup(self, CleanupOptions(preset="keep_7d"))
        model = _backup_display.record_manager_model(
            overview,
            initial_preview,
            default_start=default_start,
            default_end=default_end,
            default_cutoff=default_cutoff,
        )
        holder: list = [None]

        def current_export_options() -> ScopedExportOptions:
            handles = holder[0]
            preset = _backup_display.export_preset_code(handles.export_preset_picker.value)
            include_progress = True if preset in {"all", "progress_only"} else bool(handles.export_include_progress.value)
            return ScopedExportOptions(
                preset=preset,
                start_date=(handles.export_start_input.value or "").strip() or None,
                end_date=(handles.export_end_input.value or "").strip() or None,
                include_progress=include_progress,
            )

        def current_cleanup_options() -> CleanupOptions:
            handles = holder[0]
            preset = _backup_display.cleanup_preset_code(handles.cleanup_preset_picker.value)
            return CleanupOptions(
                preset=preset,
                cutoff_date=(handles.cleanup_cutoff_input.value or "").strip() or None,
                archived_practice=bool(handles.cleanup_archived_switch.value),
                evidence_history=bool(handles.cleanup_evidence_switch.value),
                course_history=bool(handles.cleanup_course_switch.value),
                kana_and_diagnostics=bool(handles.cleanup_kana_switch.value),
            )

        def on_export_change(_w=None, **_kw):
            handles = holder[0]
            if handles is None or getattr(self, "page", None) != "record_manager":
                return
            options = current_export_options()
            _manage_pages.sync_export_controls(
                handles,
                show_custom=options.preset == "custom",
                show_progress_toggle=options.preset not in {"all", "progress_only"},
                hint_text=_backup_display.export_scope_hint(
                    options.preset, include_progress=options.include_progress
                ),
            )

        def on_cleanup_change(_w=None, **_kw):
            handles = holder[0]
            if handles is None or getattr(self, "page", None) != "record_manager":
                return
            options = current_cleanup_options()
            try:
                preview = _backup_rt.preview_record_cleanup(self, options)
                preview_text = _backup_display.cleanup_preview_text(preview)
                can_clean = int(preview.get("total_items", 0)) > 0
            except ValueError as exc:
                preview_text = str(exc)
                can_clean = False
            _manage_pages.sync_cleanup_controls(
                handles,
                show_custom=options.preset == "before_date",
                preview_text=preview_text,
                can_clean=can_clean,
            )

        async def on_export_scoped(_w=None, **_kw):
            if holder[0] is None or getattr(self, "page", None) != "record_manager":
                return
            await self.export_scoped_learning_records(current_export_options())

        async def on_cleanup_run(_w=None, **_kw):
            if holder[0] is None or getattr(self, "page", None) != "record_manager":
                return
            await self.clean_learning_history_records(current_cleanup_options())

        handles = _manage_pages.build_record_manager_page(
            model,
            heading_builder=self.heading,
            note_builder=self.note,
            entry_card_builder=self.entry_card,
            on_export_change=on_export_change,
            on_export_scoped=on_export_scoped,
            on_cleanup_change=on_cleanup_change,
            on_cleanup_run=on_cleanup_run,
            on_export_full=self.export_learning_backup,
            on_import_backup=self.import_learning_backup,
            on_export_previous=self.export_previous_backup,
            on_convert_legacy=self.convert_legacy_learning_records,
        )
        holder[0] = handles
        self.screen("record_manager", "管理学习记录", *handles.children)

    @page_view()
    def show_learning_records(self, widget=None, **kwargs):
        from .learning_records import build_learning_records
        self.screen("learning_records", "课程学习记录", build_learning_records(self))

    @page_view()
    def show_prompt_settings(self, widget=None, **kwargs):
        model = _learning_display.build_prompt_settings_model(_learning_rt.service(self).prompt_preferences())
        handles = _settings_pages.build_prompt_settings_page(
            model,
            on_change=lambda _w: self.change_prompt_settings(),
            on_open_pitch_settings=self.show_settings,
        )
        _learning_rt.bind_prompt_controls(self, kana_switch=handles.kana_switch, number_switch=handles.number_switch)
        self.screen("prompt_settings", "显示", *handles.children)

    def change_prompt_settings(self):
        kana_switch = _learning_rt.prompt_kana_switch(self)
        number_switch = _learning_rt.prompt_number_switch(self)
        _learning_rt.service(self).set_prompt_preferences(
            furigana=bool(kana_switch.value),
            number=bool(number_switch.value),
        )
        self.refresh_sentence_annotations()

    def _learning_archive_control(self, question, draft):
        """Old stimulus and own input only; do not expose a hidden answer."""
        body = u.col()
        def open_archive(widget=None):
            body.clear()
            body.add(u.label(question.get('prompt', ''), size=17, text_role=learning_text_role(question, 'prompt')),
                u.label(draft.get('answer') or ''.join(draft.get('parts', [])) or '尚未输入', size=14, color=u.MUTED))
        return u.col(u.button('原题与草稿', open_archive, compact=True, font_size=12), body)

    def _learning_replacement_controls(self, question_ids=(), item=None):
        svc = _learning_rt.queue_service(self)
        candidate = svc.prepare_replacement(question_ids=question_ids, item=item)
        if candidate is None:
            return []

        def apply(widget=None, target=candidate):
            try:
                guided_item = _learning_rt.queue_service(self).commit_replacement(target)
            except (ValueError, KeyError) as exc:
                self.alert(str(exc))
                self.continue_learning()
                return
            teaching.set_head(self, None)
            teaching.set_guide_context(self, {})
            if guided_item is not None:
                self.show_learning_instruction(guided_item)
            else:
                self.continue_learning()

        return [u.button("使用更新后的练习继续", apply, primary=True)]

    @page_view(replace=True)
    def continue_learning(self, widget=None, **kwargs):
        from .course_runtime import decide_course, perform_course
        step = decide_course(self, restart_finished=widget is not None,
                             selected_current=kwargs.get("_selected_current"),
                             projection=kwargs.get("_projection"))
        return perform_course(self, step)

    @page_view(detail=True)
    def show_course_recovery_reference(self, content_id):
        """Read an explanation without advancing the introduction checkpoint."""
        item = teaching.service(self).recovery_lesson(content_id)
        if item is None:
            self.alert("这门课的讲解暂时无法打开，可以先浏览其他课程。")
            return
        card = card_page(self)
        self.screen("course_recovery_reference", item["title"],
                    *self.learning_reading_rows(item),
                    teaching_block(u, item, speak=self.speak_text, **card),
                    original_notes(u, item, **card),
                    u.button("返回练习选项", self.go_back),
                    u.button("回到今日", self.leave_learning))

    def learning_next_content_controls(self):
        # Standalone course controllers can still be embedded without the
        # route service; the native app always supplies this service.
        if not study_path_available(self) or not callable(getattr(self, "study_path_service", None)):
            return [u.button("加入新内容", self.show_learning_library, primary=True)]
        # Design 10 section 8.2: the current route's next section, as on the
        # continue finished page; the core route keeps its pre-route call.
        from .study_path_runtime import current_route_next
        from .study_path_display import other_route_rows, route_kwargs
        service = self.study_path_service()
        overview, *current = current_route_next(service)
        route = route_kwargs(current[0] if current else None)
        controls = list(self.intro_batch_review_hint())
        available = getattr(self, "study_path_can_continue", None)
        can_continue = callable(available) and available()
        if can_continue:
            controls.append(u.button("继续已加入的学习", self.continue_study_path, primary=True))
        recommend = getattr(service, "recommend_new", None)
        if callable(recommend):
            from .study_path_runtime import StudyPathRuntimeMixin
            arrangement = StudyPathRuntimeMixin.study_arrangement(self)
            proposal = recommend(overview, route_id=route.get("route_id"),
                                 kinds=lambda: self.learning_preferences()["enabled"],
                                 paused_members=arrangement.review_filter.paused_members)
            if proposal is not None:
                from .study_path_views.ui.pages import recommendation_button
                controls.append(recommendation_button(proposal, lambda widget: self.show_study_path_add(
                    widget, recommendation_id=proposal.entry_id, **route)))
        # Design 12 H12: during a "继续学习" under the learner's filter, only a section it allows is offered.
        offered = getattr(self, "offered_section", lambda route_id, section: section)
        next_section = offered(route.get("route_id"), overview.get("next_section"))
        if next_section:
            controls.append(u.button("继续下一节",
                lambda w, identity=next_section["id"]: self._add_study_sections((identity,), **route),
                primary=not can_continue))
            controls.append(u.label(next_section["title"], size=13, color=u.MUTED))
        else:
            others = [row for row in other_route_rows(service, route.get("route_id"))
                      if offered(row["route_id"], row.get("next_section"))][:3]
            if others:
                controls.append(u.label("其他路线的下一小节", size=13, bold=True))
            for row in others:
                controls.append(u.button(row["title"] + " · " + row["next_section"]["title"],
                    lambda w, sid=row["next_section"]["id"], rid=row["route_id"]:
                        self._add_study_sections((sid,), **route_kwargs(rid)), multiline=True))
        controls.append(u.button("学习路线", self.show_study_path))
        return controls

    @staticmethod
    def _learning_due_label(due):
        if not due:
            return "暂时没有到期题目。"
        if isinstance(due, str):
            due = datetime.fromisoformat(due)
        local = app_clock.localize(due)
        return f"下次复习：{local.month:02d}月{local.day:02d}日 {local:%H:%M:%S}"

    def open_new_learning_scope(self, item):
        """Probe first (design 02 section 4, 2026-11-21): start a scope that has no profile, without a page of its own."""
        teaching.open_new_scope(self, item)

    def _learning_guide_controls(self, question, draft, known_ids=None):
        """Use the independent task's controls while keeping all work exposure-only.

        The question and each edit are checkpointed before UI state changes.
        Rebuilding or revisiting a guide must not select another demonstration.
        known_ids adds display-only kana to the options (option_labels: all of
        them or none); drafts and answers keep the raw options.
        """
        context = {"question": question, "draft": deepcopy(draft or {}),
                   "introduction_id": teaching.item(self).get("introduction_id"),
                   "buttons": [], "locked": False}
        teaching.set_guide_context(self, context)
        mode = question.get("input_mode", "choice")
        labels = option_labels(question, known_ids) if mode in {"choice", "reorder"} else {}
        status = u.label("", size=12, color=u.MUTED)
        context["status"] = status
        if mode == "reorder":
            from .word_blocks import proposed_blocks, reorder_blanks_left, reorder_cue_index, reorder_filled_prompt, reorder_labels
            labels = reorder_labels(question.get("choices", ()), labels)
            cue_index = reorder_cue_index(question)
            context["cue_index"] = cue_index

        def active():
            return (self.page == "learning_guide" and not context["locked"]
                    and getattr(self, "_learning_guide_context", None) is context
                    and teaching.guide(self) is question
                    and teaching.item(self).get("introduction_id") == context["introduction_id"])

        def render():
            value = context["draft"]
            if mode == "reorder":
                parts, used = value.get("parts", []), value.get("used", [])
                text = (reorder_filled_prompt(question, parts, labels=labels, used=used) if cue_index is not None
                        else "".join(labels.get(part, part) for part in parts))
                context["composition"].text = text or "点击词块组成句子"
                configure_text_role(context["composition"], text_role="study" if text else "ui")
                for index, control in zip(context["indices"], context["choices"]):
                    control.enabled = index not in used and not context["locked"]
                context["undo"].enabled = bool(used) and not context["locked"]
                if cue_index is not None:
                    self._show_reorder_remaining(context["submit"], reorder_blanks_left(question, value.get("used", [])))
                    if context["locked"]:
                        context["submit"].enabled = False
                    return
            if "submit" in context:
                current = context.get("pending_input", value)
                context["submit"].enabled = bool(str(current.get("answer", "")).strip()) and not context["locked"]

        def save(value):
            if not active():
                return False
            value = {**context["draft"], **value}
            try:
                teaching.service(self).checkpoint_guide(teaching.item(self), {
                    "guide_question": deepcopy(question), "guide_draft": deepcopy(value),
                    "guide_answer": None, "guide_correct": False})
            except (ValueError, KeyError) as exc:
                status.text = "暂未保存：" + str(exc)
                return False
            except Exception as exc:
                from .draft_debounce import is_database_locked
                if not is_database_locked(exc):
                    raise
                status.text = "数据库正忙，这一步尚未保存。请重试。"
                return False
            context["draft"] = deepcopy(value)
            self._learning_guide_result.clear()
            status.text = ""
            render()
            return True

        def submit(widget=None):
            if active() and (mode != "reorder" or context["submit"].enabled):
                pending = context.get("pending_input")
                if pending is not None:
                    if not save(pending):
                        return
                    context.pop("pending_input", None)
                self.answer_learning_guide(context["draft"].get("answer", ""),
                    draft=context["draft"], question_id=question["id"])

        if mode == 'multi_cloze':
            from .multi_cloze_ui import controls as cloze_controls, prompt_view
            context['prompt'] = prompt_view(self, u, question, context['draft'],
                course_answer_runtime.service(self).prompt_preferences(), known_ids=known_ids)

            def submit_cloze_guide(answer):
                self.answer_learning_guide(answer, draft=context['draft'], question_id=question['id'])
                return True if context['locked'] else False if context['status'].text else None

            controls = [cloze_controls(self, u, question, context['draft'], save,
                submit_cloze_guide, active, prompt=context['prompt'], known_ids=known_ids)]
        elif mode == "choice":
            controls = []
            for choice in question.get("choices", []):
                def choose(widget=None, answer=choice):
                    if active():
                        self.answer_learning_guide(answer, draft={**context["draft"], "answer": answer}, question_id=question["id"])
                controls.append(u.button(labels.get(choice, choice), choose, multiline=True,
                    text_role=learning_text_role(question, "choice")))
            context["buttons"] = controls
        elif mode == "reorder":
            context["composition"] = u.label("", size=20, text_role="study")
            specs = []
            context["indices"] = []
            def edit(index):
                if active():
                    proposed = proposed_blocks(question["choices"], context["draft"], index)
                    if proposed is not None:
                        save(proposed)
            for index, choice in enumerate(question.get("choices", [])):
                if index == cue_index:
                    continue
                context["indices"].append(index)
                specs.append((labels.get(choice, choice), lambda w, i=index: edit(i), True))
            chip_buttons, chip_rows = self._reorder_chip_rows(specs)
            context["choices"] = chip_buttons

            context["undo"] = u.button("撤回末项", lambda w: edit(None))
            context["submit"] = u.button("提交", submit, primary=True)
            controls = [context["composition"], *chip_rows, context["undo"], context["submit"]]
            context["buttons"] = [*context["choices"], context["undo"], context["submit"]]
        else:
            def changed(widget=None, *, script_changed=False, **kwargs):
                if active() and "input" in context:
                    field = context["input"]
                    value = {"answer": field.value or ""}
                    if (script_changed or "kana_script" in context["draft"]
                            or "kana_script" in context.get("pending_input", {})):
                        value["kana_script"] = field.kana_script
                    # A failed checkpoint must never submit the previous text.
                    context["pending_input"] = value
                    if save(value):
                        context.pop("pending_input", None)
                    else:
                        render()
            from .answer_input_ui import answer_controls
            from .answer_input import available
            system_input = course_answer_runtime.service(self).system_japanese()
            can_submit = available(question, system_japanese=system_input)
            context["input"], controls = answer_controls(u, question,
                context["draft"].get("answer", ""), changed, active,
                saved_script=context["draft"].get("kana_script"),
                on_script_change=lambda field: changed(field, script_changed=True),
                system_japanese=system_input, on_submit=submit if can_submit else None)
            context["submit"] = u.button("提交", submit, primary=True)
            controls.append(context["submit"])
            context["buttons"] = [context["input"], context["submit"]]
            if not can_submit:
                def demonstrate(widget=None):
                    if active():
                        original = context["draft"].get("input_unavailable_draft", deepcopy(context["draft"]))
                        if save({"answer": question["answer"], "demonstration_open": True,
                                 "input_unavailable_draft": original}):
                            submit()
                model = u.button("跟随示范完成", demonstrate, primary=True)
                controls = [u.label("这道旧引导缺少输入控件，可跟随示范完成；不计入掌握程度。", size=13, color=u.MUTED), model]
                context["buttons"].append(model)
        render()
        return [*controls, status]

    def _learning_guide_demonstration(self, question, checkpoint):
        """Fade the second example's model without turning teaching into SRS."""
        box = u.col()
        second = bool(checkpoint.get("guide_sequence") and checkpoint.get("guide_index") == 1)
        context = getattr(self, "_learning_guide_context", {})

        def model():
            box.clear()
            box.add(u.col(u.label("本题示范" if second else "示范", size=12, color=u.MUTED),
                u.label(answer_text(question), size=18, bold=True,
                        text_role=learning_text_role(question, "answer")),
                padding=10, background_color=u.ENTRY_BACKGROUNDS[0]))

        def reveal(widget=None):
            if (self.page != "learning_guide" or context.get("locked")
                    or getattr(self, "_learning_guide_context", None) is not context
                    or teaching.guide(self) is not question):
                return
            value = {**context.get("draft", {}), "demonstration_open": True}
            try:
                teaching.service(self).checkpoint_guide(teaching.item(self), {
                    "guide_question": deepcopy(question), "guide_draft": value})
            except (ValueError, KeyError) as exc:
                context["status"].text = "暂未保存：" + str(exc)
                return
            context["draft"] = value
            model()

        if not second or checkpoint.get("guide_draft", {}).get("demonstration_open") is True:
            model()
        else:
            # Android may report zero intrinsic width for a compact button.
            # Give this short secondary action a bounded explicit width and
            # keep it directly in the column, away from horizontal flex.
            box.add(u.button("看示范", reveal, compact=True, font_size=12,
                             width=120, height=40))
        return box

    def show_learning_instruction(self, item):
        teaching.perform_teaching(self, teaching.decide_teaching(self, item))

    def _new_guide_result(self):
        """A new, empty column for the result of a guide answer."""
        return u.col()

    def _draw_learning_guide(self, step):
        """The guide page (跟着做) of a teaching step: the frozen question with its controls, the demonstration
        of a practice guide and the result column; the saved result when the question was already answered."""
        item, q, checkpoint, known, shared_intro = step.item, step.question, step.checkpoint, step.known, step.shared_intro
        practice = q.get("practice")
        # known (read above for the guided sequence) also decides the kana of unlearned words.
        labels = option_labels(q, known)
        choices = ([self.learning_pitch_controls(q, checkpoint.get("guide_draft") or {}, guided=True)]
            if is_pitch_question(q) else
            self._learning_guide_controls(q, checkpoint.get("guide_draft") or {}, known) if practice or q.get('input_mode') == 'multi_cloze' else
            [u.button(labels.get(choice, choice), lambda w, answer=choice, expected=q: self.answer_learning_guide(answer, expected_question=expected),
                      multiline=True, text_role=learning_text_role(q, "choice")) for choice in q.get("choices", [])])
        task = instruction_widgets(u, q, known)
        if is_pitch_question(q):
            task = [u.label(q["task"].replace("并分开助词", ""), size=17)]
        stimulus = []
        if q.get('audio_text'):
            def play_guide(widget=None):
                if self.page == 'learning_guide' and teaching.guide(self) is q:
                    self.speak_text(q['audio_text'])
            speaker = u.speaker_button(play_guide, '播放引导题目')
            speaker._feedback_fragment = {'kind': 'guide_audio', 'question_id': q['id']}
            stimulus.append(speaker)
        card = card_page(self, known)  # the prompt's known set decides the card's readings too
        reference = self._shared_learning_guide_reference(item, q, card) if shared_intro else []
        if practice and q.get("input_mode") == "reorder" and self._learning_guide_context.get("cue_index") is not None:
            # The live composition already shows the fixed block and all remaining blanks.
            guide_prompt = None
        else:
            guide_prompt = (self._learning_guide_context['prompt'] if q.get('input_mode') == 'multi_cloze'
                            else self._learning_prompt_block(q, size=20, known_ids=known))
        from .home_runtime import practice_progress_subtitle
        progress = practice_progress_subtitle(self)
        if practice:
            demonstration = self._learning_guide_demonstration(q, checkpoint)
            self.screen("learning_guide", "跟着做", *stimulus, *([guide_prompt] if guide_prompt is not None else []),
                *task,
                *self._learning_context_support(q, known),
                demonstration, *choices, self._learning_guide_result, *reference, *self._learning_guide_archive(checkpoint),
                subtitle=progress)
        else:
            self.screen("learning_guide", "跟着做",
                *([] if shared_intro else [teaching_block(u, item, compact=True, question=q, **card)]), *task,
                *stimulus,
                *([] if is_pitch_question(q) else [guide_prompt]),
                *reference, *choices, self._learning_guide_result, *self._learning_guide_archive(checkpoint),
                subtitle=progress)
        if checkpoint.get("guide_answer") is not None:
            self.render_learning_guide_result(bool(checkpoint.get("guide_correct")),
                                              picked=checkpoint.get("guide_answer"))

    def _draw_learning_intro(self, step):
        """The introduction page (初次学习 / 快速回顾) of a teaching step."""
        item, familiarity, enrolled = step.item, step.familiarity, step.enrolled
        active = teaching.teaching_page_active(self, "learning_intro")
        handed_off = False

        def on_page(callback):
            def run(*args, **kwargs):
                if active() and not handed_off:
                    return callback(*args, **kwargs)
            return run

        def begin(widget=None):
            nonlocal handed_off
            handed_off = True
            try:
                if self.start_learning_guide(widget) is False:
                    handed_off = False
            except Exception:
                handed_off = False
                raise

        speak = on_page(self.speak_text)
        instruction = item.get("instruction", {})
        compact = bool(familiarity and familiarity.get("route") == "compact"
                       and familiarity.get("diagnostic_state") != "needs_teaching")
        children = [u.label(item["title"], size=25, bold=True, color=u.GREEN,
                            text_role=lesson_title_role(item))]
        if item.get("reading"):
            children.append(u.row(u.label(self.learning_reading_label(item), size=18, flex=1, text_role="study"),
                *([] if item.get('personal_reading', {}).get('pending') else [u.speaker_button(lambda w: speak(item["reading"]))])))
        children.extend(origin_labels(item))
        admitted = item.get('enrolled_abilities', [])
        focused_reading = item['family'] == 'word' and admitted == ['reading']
        conceptual = teaching.service(self).understanding_unit(item) if enrolled else None
        practiced_explanation = bool(conceptual and conceptual.get('instruction_ready'))
        focused_application = admitted in (['use'], ['application'], ['listening']) and practiced_explanation
        focused = focused_reading or focused_application
        card = card_page(self)  # before any answer: the switch and the known lessons decide card readings
        from .study_lines import GRAMMAR, line_of

        grammar_first_view = (u.current_platform == "android" and not compact and not focused
                              and not item.get("ai_generated") and line_of(item.get("family"), item.get("domain")) == GRAMMAR)
        if grammar_first_view:
            def intro_example_rows(example):
                text, translation = example["example"], example.get("translation")
                translation = translation if isinstance(translation, str) else ""
                return [self._learning_instruction_example(example),
                        *([self.natural_translation_label(text, translation, size=14, color=u.MUTED)] if translation else []),
                        *self.order_translation_rows(text, translation, explicit=example.get("order_translation"))]

            children.append(grammar_introduction(u, item, example_rows=intro_example_rows,
                reference_targets=lambda eid, text: self.example_store().teaching_reference_targets(eid, text),
                reviewed_identity=lambda text: self.example_store().reviewed_teaching_identity(text, item["id"]),
                speak=speak, active=active,
                **card))
        elif not focused:
            children.append(teaching_block(u, item, compact=compact, speak=speak, **card))
        if item.get("introduction_id") and item.get("read_only"):
            # J6 R1: a lesson that is only read: no guide, no question; 「知道了」 completes it.
            children.append(u.label(READ_ONLY_LINE, size=14, color=u.MUTED))
            children.append(u.button(READ_ONLY_DONE, on_page(lambda w: self.finish_read_only_lesson(item)),
                                     primary=True))
        else:
            children.append(u.button("开始练习", on_page(begin), primary=True))
        if not grammar_first_view and (not compact or focused):
            children.append(
                self.example_cards(
                    item,
                    known_ids=self._intro_batch_known_ids(known=card["known_ids"]),
                    authored_only=True,
                )
            )
        if focused:
            explanation = u.col()
            def toggle_explanation(widget):
                if explanation.children:
                    explanation.clear()
                    widget.text = '展开讲解'
                else:
                    explanation.add(teaching_block(u, item, speak=speak, **card))
                    widget.text = '收起讲解'
            children.extend([u.button('展开讲解', on_page(toggle_explanation), compact=True), explanation])
        pitch = self.pronunciation_pitch_examples(item)
        if pitch is not None:
            children.append(pitch)
        audio = self.pronunciation_audio_examples(item, rendered=children)
        if audio is not None:
            children.append(audio)
        if not grammar_first_view and instruction.get("prerequisite"):
            children.append(u.button("还不熟悉接续？", on_page(self.show_learning_prerequisite), compact=True))
        children.append(u.button("稍后再学", on_page(self.leave_learning)))
        if not grammar_first_view:
            children.append(original_notes(u, item, **card))
        from .home_runtime import practice_progress_subtitle
        title = "快速回顾" if compact else "初次学习"
        self.screen("learning_intro", title, *children, subtitle=practice_progress_subtitle(self))

    def finish_read_only_lesson(self, item):
        """「知道了」 on a lesson that is only read (J6 R1): complete it once, then go on; reading it again
        changes nothing and returns where the learner came from."""
        if self.page != "learning_intro" or (teaching.item(self) or {}).get("id") != item["id"]:
            return
        from .new_dispatch import enabled as fair_enabled
        from .read_only_lessons import for_app as read_only_service
        try:
            changed = read_only_service(self).complete(item, fair_new=fair_enabled(self))
        except (ValueError, KeyError) as exc:
            self.alert("暂时不能完成这一项，原有进度已保存：" + str(exc))
            return
        except Exception as exc:
            from .draft_debounce import is_database_locked
            if not is_database_locked(exc):
                raise
            self.alert("数据库正忙，尚未完成本课。请重试。")
            return
        if not changed and self.back_stack.pages:
            self.go_back()
            return
        self.continue_added_learning()

    def show_read_only_lesson(self, content_id):
        """Open a lesson that is only read at its explanation page (the dependant's way to its prerequisite)."""
        from .read_only_lessons import for_app as read_only_service
        item = read_only_service(self).lesson(content_id)
        if item is not None:
            self.show_learning_instruction(item)

    def _shared_learning_guide_reference(self, item, question, card=None):
        """Optional explanation stays beside this ability's live guided work; card: the guide page's
        card_reading_options.course_page."""
        body = u.col()
        def toggle(widget):
            if self.page != 'learning_guide' or teaching.guide(self) is not question:
                return
            if body.children:
                body.clear()
                widget.text = '讲解'
            else:
                body.add(teaching_block(u, item, speak=self.speak_text, question=question, **(card or {})))
                widget.text = '收起讲解'
        # Current practice guides already show an ability-specific demonstration.
        # Old simple word guides still need this small first-use explanation.
        primer = []
        if not question.get('practice') and item['family'] == 'word':
            ability = question.get('ability')
            if ability == 'reading' and item.get('reading'):
                primer.append(u.row(u.label(self.learning_reading_label(item), size=18, text_role='study', flex=1),
                    *([] if item.get('personal_reading', {}).get('pending') else
                      [u.speaker_button(lambda w: self.speak_text(item['reading']))])))
            elif ability == 'understanding' and item.get('meaning'):
                primer.append(u.label(item['meaning'], size=16))
        return [*primer, u.button('讲解', toggle, compact=True, width=100, font_size=12), body]

    def _learning_guide_archive(self, checkpoint):
        event = teaching.service(self).guide_archive(checkpoint)
        if not event:
            return []
        old = event['before']
        return [self._learning_archive_control(old['guide_question'], old.get('guide_draft', {}))]

    def show_learning_prerequisite(self, widget=None, **kwargs):
        active = teaching.teaching_page_active(self, "learning_prerequisite")
        value = teaching.item(self)["instruction"].get("prerequisite", "")
        text = "\n".join(str(v) for v in value.values()) if isinstance(value, dict) else str(value)
        self.screen("learning_prerequisite", "接续说明",
            block_widget(u, {"kind": "points", "label": "先掌握", "items": [part for part in text.split("\n") if part]}),
            u.button("返回讲解", lambda w: self.show_learning_instruction(teaching.item(self)) if active() else None,
                     primary=True))

    def start_learning_guide(self, widget=None, **kwargs):
        # Guided/demonstrated questions are retired: move straight from the explanation into normal practice.
        # For a probe-Again explanation (stage already "done"), leave stage intact and continue directly.
        item = teaching.item(self)
        if item is None:
            return
        if item.get("introduction_id") and item.get("units"):
            if item.get("stage") != "done":
                try:
                    teaching.service(self).start_guide(item)
                except (ValueError, KeyError) as exc:
                    self.alert("暂时不能开始练习，请重新打开本课。" if isinstance(exc, KeyError) else str(exc))
                    return False
                except Exception as exc:
                    from .draft_debounce import is_database_locked
                    if not is_database_locked(exc):
                        raise
                    self.alert("数据库正忙，尚未开始练习。请重试。")
                    return False
            self.continue_added_learning()
        else:
            self.leave_learning()

    def answer_learning_guide(self, answer, *, draft=None, question_id=None, expected_question=None):
        guide = teaching.guide(self)
        if (self.page != "learning_guide" or (question_id is not None and guide["id"] != question_id)
                or expected_question is not None and guide is not expected_question):
            return
        from .answer_input_ui import prepare_submission
        ready, answer = prepare_submission(guide, answer,
            getattr(self, "_learning_guide_context", {}).get("status"),
            field=getattr(self, "_learning_guide_context", {}).get("input"))
        if not ready:
            return
        answered = teaching.service(self).answer_guide(teaching.item(self), guide, answer, draft)
        context = getattr(self, "_learning_guide_context", {})
        if isinstance(answered, GuideEmpty):
            if context.get("question") is guide:
                context["status"].text = answered.message
            return
        if isinstance(answered, GuideSaveFailed):
            if context.get("question") is guide:
                context["status"].text = "未能保存本次作答，请重试。"
            return
        if context.get("question") is guide and answered.draft is not None:
            context["draft"] = deepcopy(answered.draft)
        self.render_learning_guide_result(answered.correct, picked=answer)

    def render_learning_guide_result(self, correct, *, picked=None):
        """``picked``: the learner's own answer (the scope's guide_answer), shown for a wrong choice (J6 R7)."""
        from .answer_feedback import build_answer_feedback
        guide = teaching.guide(self)
        self._learning_guide_result.clear()
        self._learning_guide_result.add(build_answer_feedback({"correct": correct}))
        if is_pitch_question(guide):
            context = _learning_rt.pitch_context(self) or {}
            if not correct:
                self._learning_guide_result.add(answer_diagram(self, guide, reveal=True))
                entered = context.get("draft", {}).get("answer")
                if not entered:
                    entered = teaching.service(self).saved_guide_answer(teaching.item(self))
                diagnosis = grade_learning_answer(guide, entered).get("message", "")
                if diagnosis and diagnosis != guide.get("feedback", ""):
                    self._learning_guide_result.add(u.label(diagnosis, size=13, color=u.MUTED))
            self._learning_guide_result.add(u.label(guide.get("feedback", "")))
            if correct:
                if context.get("question") is guide:
                    context["locked"] = True
                    for control in [*context["buttons"].values(), context["submit"]]:
                        control.enabled = False
                self._learning_guide_result.add(u.button("继续",
                    lambda w, expected=guide: self.finish_learning_guide(expected_question=expected), primary=True))
            else:
                self._learning_guide_result.add(*self._learning_guide_pass_controls())
            self._reveal_learning_guide_result()
            return
        speaker = self._learning_answer_speaker(guide, guided=True)
        if correct:
            context = getattr(self, "_learning_guide_context", {})
            if context.get("question") is guide:
                context["locked"] = True
                for control in context["buttons"]:
                    control.enabled = False
            # Result of a guided question: its Japanese carries kana like every result (design 11 §7 rule 9).
            answer = u.label(shown_explanation(guide, drop_kana_echo(guide.get("feedback", ""))),
                             flex=1 if speaker else 0)
            self._learning_guide_result.add(u.row(answer, speaker) if speaker else answer,
                u.button("继续", lambda w, expected=guide:
                    self.finish_learning_guide(expected_question=expected), primary=True))
        else:
            answer = answer_furigana_block(self, guide, size=14, bold=True, flex=1 if speaker else 0,
                reserved_width=60 if speaker else 0,
                text_role=learning_text_role(guide, "answer"))
            # J6 R7: a choice guide shows the learner's own pick as the formal result page does (我的回答：).
            mine = []
            if (guide.get("input_mode", "choice") == "choice" and isinstance(picked, str) and picked
                    and picked != guide.get("answer")):
                from .answer_result_ui import entered_answer_row
                mine.append(entered_answer_row(u, shown_answer(guide, picked),
                    text_role=learning_text_role(guide, "answer")))
            self._learning_guide_result.add(u.row(answer, speaker) if speaker else answer, *mine,
                u.label(shown_explanation(guide, drop_kana_echo(guide.get("feedback", "")))),
                *self._learning_guide_pass_controls())
        # The result is already attached to the visible guide. Its introduction
        # identity survives rebuilding this page, so returning cannot replay it.
        if self.page == "learning_guide":
            autoplay_answer(self, self._learning_answer_audio_text(guide),
                ("learning-guide", teaching.item(self).get("introduction_id") or teaching.item(self)["id"],
                 guide["id"]))
        if guide.get("practice"):
            self._reveal_learning_guide_result()

    def _learning_guide_pass_caption(self):
        """Design 12 Q1: the "seen, go on" caption after a recorded wrong answer, or None."""
        return teaching.service(self).pass_caption(teaching.item(self), teaching.guide(self))

    def _learning_guide_pass_controls(self):
        caption = self._learning_guide_pass_caption()
        if caption is None:
            return []
        return [u.button(caption, lambda w, expected=teaching.guide(self): self.pass_learning_guide(expected_question=expected))]

    def pass_learning_guide(self, widget=None, *, expected_question=None, **kwargs):
        """Go on after a wrong guide answer, as a correct one does, with the 'bridge' checkpoint."""
        if (self.page != "learning_guide"
                or expected_question is not None and teaching.guide(self) is not expected_question):
            return
        if self._learning_guide_pass_caption() is None:
            # The answer or the orientation changed since the result was drawn.
            self.show_learning_instruction(teaching.service(self).lesson(teaching.item(self)))
            return
        self.finish_learning_guide(expected_question=expected_question, passed=True)

    def finish_learning_guide(self, widget=None, *, question_id=None, expected_question=None, passed=False, **kwargs):
        guide = teaching.guide(self)
        if (self.page != "learning_guide" or (question_id is not None and guide["id"] != question_id)
                or expected_question is not None and guide is not expected_question):
            return
        finished = teaching.service(self).finish_guide(teaching.item(self), guide, passed)
        if isinstance(finished, GuideNext):
            self.show_learning_instruction(finished.item)
            return
        if study_path_available(self):
            self.continue_study_path(_checkpoint_saved=True)
        else:
            self.continue_learning()

    def show_learning_question(self, current):
        if not course_answer_runtime.open_question(self, current):
            return
        answering = course_answer_runtime.service(self)
        q, state = answer_session(self).question, answer_session(self).state
        course_answer_runtime.set_listening_options(self, None)
        parts = state.get("parts", [])
        from .question_presentation import has_public_prompt, typed_gap_instruction, typed_gap_parts
        public_prompt = has_public_prompt(q)
        mode = q.get("input_mode", "choice")
        gap_parts = typed_gap_parts(q)
        status_label = u.label("", size=12, color=u.MUTED)

        def current_page():
            return (self.page == "learning_question" and answer_session(self).question is q
                    and course_answer_runtime.status_label(self) is status_label)

        def while_current(callback):
            # The same question ID may be drawn again after returning from
            # settings. A delayed tap must never act on that newer draft.
            def guarded(widget=None):
                if current_page():
                    return callback(widget)
            return guarded

        # Secondary help follows the answering area: hint, card, AI, and
        # "show answer" last, so active recall starts from the task itself.
        shown = q
        actions = [u.button("再看讲解", while_current(self.learning_hint), compact=True, font_size=12, flex=1)]
        batch_hints, batch_actions = self.intro_batch_question_help(current, active=current_page)
        actions.extend(batch_actions)
        actions.append(u.button("问 AI", while_current(lambda w: self.open_tutor_question(
            source="learning", question_id=q["id"])), compact=True, font_size=12, flex=1))
        actions.append(u.button("显示答案", while_current(self.reveal_learning_answer), compact=True, font_size=12, flex=1))
        play_here = while_current(self.play_learning_audio)

        prompt_speaker = ([u.speaker_button(play_here, "朗读题干")]
                          if public_prompt and prompt_audio_text(shown) else [])
        # One read per question: unmet-word glosses and the kana of unlearned words share it.
        known = answering.known_ids()
        audio_choice = mode == "choice" and bool(q.get("audio_text"))
        # Display only: buttons may carry kana (all options or none), callbacks and drafts keep the raw option.
        labels = option_labels(q, known) if mode in {"choice", "reorder"} and not is_pitch_question(q) else {}
        from .word_blocks import reorder_blanks_left, reorder_cue_index, reorder_filled_prompt, reorder_labels
        if mode == "reorder":
            labels = reorder_labels(q.get("choices", ()), labels)
        used = list(state.get("used", [])) if mode == "reorder" else []
        cue_idx = reorder_cue_index(q) if mode == "reorder" and not is_pitch_question(q) else None
        def open_translation():
            from .draft_debounce import is_database_locked
            busy = "数据库正忙，中文提示尚未展开。请重试。"
            try:
                if answering.open_translation(answer_session(self)):
                    if status_label.text == busy:
                        status_label.text = ""
                    return True
            except (KeyError, ValueError):
                pass
            except Exception as exc:
                if not is_database_locked(exc):
                    raise
                status_label.text = busy
                return False
            status_label.text = "这题已变化，请返回后继续。"
            return False

        # A probe's cue and its inline kana come from the bare view (no meaning of the item itself, J6 R6).
        script = state.get("kana_script")
        if gap_parts is not None:
            from .question_instruction_ui import instruction_layout, instruction_view
            gap_view = typed_gap_instruction(q, instruction_view(shown, known))
            task = instruction_layout(u, gap_view, active=current_page, on_hint=open_translation)
            # Only use the public instruction for a new answer. Older Latin
            # drafts without a saved choice used hiragana by default.
            if (not script and "answer" not in state and gap_view[0] == "补一处 · 片假名"
                    and not answering.system_japanese()):
                script = "katakana"
        elif is_pitch_question(q):
            task = [u.label(q["task"].replace("并分开助词", ""), size=13, color=u.MUTED)]
        else:
            task = instruction_widgets(u, shown, known, active=current_page, on_hint=open_translation,
                                       on_instruction=course_answer_runtime.instruction_tracker(self, q["id"]))
        children = []
        prompt = None
        if q.get("audio_text"):
            children.append(u.speaker_button(play_here, "播放题目"))
        elif public_prompt and not is_pitch_question(q):
            if q.get('input_mode') == 'multi_cloze':
                from .multi_cloze_ui import prompt_view
                prompt = prompt_view(self, u, q, state, answering.prompt_preferences(), known_ids=known)
            elif cue_idx is not None:
                prompt = u.label(reorder_filled_prompt(q, parts, labels=labels, used=used), size=20, text_role="study")
                prompt._feedback_fragment = {"kind": "question_prompt", "question_id": q.get("id"),
                                             "target_id": q.get("target_id"), "font_size": 20}
            else:
                prompt = self._learning_prompt_block(shown, answering.prompt_preferences(), size=20, known_ids=known)
            if gap_parts is None:
                children.append(prompt)
        # The submit path records the plan of the prompt this page drew (none: the plain plan as before).
        course_answer_runtime.assign(self, prompt_known=(q, known if prompt is not None else None))
        # The Japanese utterance or listening stimulus owns the first position.
        # Keep indispensable context and one short response cue above the
        # answer controls; the help row is appended after them (see below).
        children.append(u.col(*batch_hints, *task, *([u.row(*prompt_speaker)] if prompt_speaker else [])))
        if public_prompt and shown.get("gloss"):
            children.append(u.label(shown["gloss"], size=12, color=u.MUTED))
        if public_prompt:
            children.extend(self._learning_context_support(q, known, probe=False))
        if is_pitch_question(q):
            children.append(self.learning_pitch_controls(q, state))
        elif mode == 'multi_cloze':
            from .multi_cloze_ui import controls as cloze_controls

            def save_cloze(updated):
                course_answer_runtime.service(self).save_draft(q['id'], updated)
                answer_session(self).state.update(deepcopy(updated))

            def submit_cloze(answer):
                self.submit_learning_answer(answer, question_id=q['id'])
                return self.page != 'learning_question' or answer_session(self).question is not q

            children.append(cloze_controls(self, u, q, state, save_cloze,
                submit_cloze,
                current_page, prompt=prompt,
                known_ids=known))
        elif mode == "choice":
            choices = q.get("choices", [])
            if audio_choice:
                children.append(status_label)
                children.extend(self._learning_listening_choices(q, choices, labels, status_label))
            else:
                children.extend(u.button(labels.get(choice, choice), while_current(
                                         lambda w, answer=choice: self.submit_learning_answer(answer, question_id=q["id"])), multiline=True,
                                         text_role=learning_text_role(q, "choice")) for choice in choices)
        elif mode == "reorder":
            if cue_idx is not None and prompt is not None:
                course_answer_runtime.set_composition(self, prompt)
            else:
                composition = u.label("".join(labels.get(part, part) for part in parts) or "点击词块组成句子", size=20,
                                      text_role="study" if parts else "ui")
                course_answer_runtime.set_composition(self, composition)
                children.append(composition)
            # Duplicate blocks are identified by position, not just text.
            course_answer_runtime.assign(self, used=used)
            context = {"question": q, "buttons": [], "button_indices": [], "labels": labels, "cue_index": cue_idx}
            course_answer_runtime.set_blocks_context(self, context)
            specs = []
            for index, choice in enumerate(q.get("choices", [])):
                if index == cue_idx:
                    continue
                specs.append((labels.get(choice, choice),
                              while_current(lambda w, i=index: self.add_learning_part(i, expected_question=q)),
                              index not in used))
                context["button_indices"].append(index)
            chip_buttons, chip_rows = self._reorder_chip_rows(specs)
            context["buttons"].extend(chip_buttons)
            children.extend(chip_rows)
            context["undo"] = u.button("撤回末项", while_current(lambda w: self.delete_learning_part(expected_question=q)))
            context["undo"].enabled = bool(used)
            def submit_blocks(widget):
                if cue_idx is None or context["submit"].enabled:
                    self.submit_learning_answer("".join(answer_session(self).parts), question_id=q["id"])
            context["submit"] = u.button("提交", while_current(submit_blocks), primary=True)
            if cue_idx is not None:
                self._show_reorder_remaining(context["submit"], reorder_blanks_left(q, used))
            children.extend([context["undo"], context["submit"]])
        else:
            from .answer_input_ui import answer_controls
            from .answer_input import available
            system_input = answering.system_japanese()
            can_submit = available(q, system_japanese=system_input)
            submit_text = while_current(lambda w: self.submit_learning_answer(answer_input.value, question_id=q["id"]))
            def save_script(field):
                answer_session(self).state["kana_script"] = field.kana_script
                self.save_learning_input(field)
            answer_input, controls = answer_controls(u, q, answer_session(self).answer,
                self.save_learning_input, current_page, system_japanese=system_input,
                saved_script=script, on_script_change=save_script,
                gap=(gap_parts, prompt) if gap_parts is not None and prompt is not None else None,
                on_submit=submit_text if can_submit else None)
            course_answer_runtime.set_input_control(self, answer_input)
            children.extend(controls)
            if can_submit:
                children.append(u.button("提交", submit_text, primary=True))
            else:
                children.extend([u.label("这道旧题需要额外的日文输入。可换题，草稿保留且不计错。", size=13, color=u.MUTED),
                    u.button("换一道题", while_current(lambda w: self.skip_unavailable_learning_input(q["id"])), primary=True),
                    u.button("作答设置", while_current(self.show_learning_settings), compact=True)])
        course_answer_runtime.set_status_label(self, status_label)
        if not audio_choice:
            children.append(status_label)
        # Its own row below Submit and the status line, never beside Submit,
        # so "show answer" cannot be mistaken for submitting a draft.
        children.append(u.row(*actions))
        old = answering.replaced(q)
        if old:
            children.append(self._learning_archive_control(old, old['draft']))
        from .extra_practice_runtime import course_header, early_submit
        from .day0_practice import is_day0_question
        from .course_line.answer_display import TRANSFER_DISPUTED, TRANSFER_REASON, practice_reason
        from .learning_dependencies import has_started_answer
        reason = practice_reason(current, day0=is_day0_question(q), early=bool(early_submit(self, q["id"])),
                                 started=has_started_answer(current.get("draft")))
        if reason:
            explanation = u.col()

            def dispute(widget):
                if not current_page() or widget not in explanation.children:
                    return
                from .draft_debounce import is_database_locked
                try:
                    saved = answering.dispute_transfer(answer_session(self))
                except Exception as error:
                    if not is_database_locked(error):
                        raise
                    widget.text = "数据库忙，点此重试更正"
                    return
                if not saved:
                    widget.text = "未保存，请重新打开这道题"
                    return
                explanation.clear()
                explanation.add(u.label(TRANSFER_DISPUTED, size=13, color=u.MUTED))

            def toggle_reason(widget):
                if not current_page():
                    return
                if explanation.children:
                    explanation.clear()
                    widget.text = "为什么练这题"
                else:
                    disputed = reason == TRANSFER_REASON and answer_session(self).state.get("transfer_disputed")
                    explanation.add(u.label(TRANSFER_DISPUTED if disputed else reason, size=13, color=u.MUTED))
                    if reason == TRANSFER_REASON and not disputed:
                        explanation.add(u.button("这两次错因不同", dispute, compact=True, multiline=True, height=48))
                    widget.text = "收起排题说明"

            children.extend((u.button("为什么练这题", toggle_reason, compact=True, font_size=12), explanation))
        from .home_runtime import practice_progress_subtitle
        # A question extra practice asks before its due says 加练 in its header; a due check keeps the kind's name.
        self.screen("learning_question", course_header(self, q, KIND_LABELS.get(q["kind"], "练习")), *children,
                    subtitle=practice_progress_subtitle(self))
        # The learner has seen the question once its page is drawn (never before).
        answering.presented(answer_session(self))
        LearningUIMixin._autoplay_learning_prompt(self, q)

    def _learning_listening_choices(self, question, choices, labels, status_label):
        """Keep untouched options out of the native tree until audio or an explicit request."""
        from .day0_practice import is_day0_question
        from .diagnostic_events import record_error
        from .draft_debounce import is_database_locked

        day0 = is_day0_question(question)
        panel = u.col()
        session = answer_session(self)
        fresh = not session.audio_ok and "options_before_audio" not in session.state
        replying = False
        controls = [u.button(labels.get(value, value), lambda _w, answer=value: submit(answer),
                             multiline=True, text_role=learning_text_role(question, "choice"))
                    for value in choices]

        def active():
            return (self.page == "learning_question" and answer_session(self).question is question
                    and course_answer_runtime.status_label(self) is status_label)

        def submit(answer):
            if active() and not replying and answer_session(self).audio_ok:
                self.submit_learning_answer(answer, question_id=question["id"])

        def show(heard):
            nonlocal fresh, replying
            state = answer_session(self).state
            after_reply = replying or state.get("reply_prompt_seen") is True or "reply_before_choices" in state
            fresh = replying = False
            for control in controls:
                control.enabled = heard
            if heard and list(panel.children) == controls:
                return
            panel.clear()
            if not heard:
                panel.add(u.label("播放成功后可作答。", size=13, color=u.MUTED))
            elif after_reply:
                panel.add(u.label(listening_choice_cue(question), size=14))
            panel.add(*controls)

        def choose_early(_widget):
            if not active():
                return
            try:
                updated = course_answer_runtime.service(self).show_options_before_audio(answer_session(self))
            except (KeyError, ValueError):
                self._learning_status.text = "这题暂时无法显示选项，可返回后继续。"
                return
            except Exception as exc:
                if not is_database_locked(exc):
                    raise
                record_error("learning_audio", "save", exc)
                self._learning_status.text = LEARNING_AUDIO_OPTIONS_BUSY
                return
            if updated is not None:
                course_answer_runtime.set_session(self, updated)
                show(False)

        def skip(_widget):
            if not active():
                return
            if day0:
                self.request_learning_exit()
                return
            try:
                done = course_answer_runtime.service(self).skip_audio(answer_session(self))
            except (KeyError, ValueError):
                self._learning_status.text = "这题已变化，可返回后继续。"
                return
            except Exception as exc:
                if not is_database_locked(exc):
                    raise
                record_error("learning_audio", "save", exc)
                self._learning_status.text = "数据库正忙，暂未跳过。请再试一次。"
                return
            if done:
                course_answer_runtime.advance_audio_serial(self)
                self.platform.stop()
                self.continue_added_learning()

        def short_reply(row):
            nonlocal replying
            replying = True
            field = u.toga.TextInput(placeholder="中文或日文均可", style=u.Pack(flex=1))
            note = u.label("可跳过。只有接下来的选择题计分。", size=13, color=u.MUTED)

            def accepting_reply():
                return active() and replying and answer_session(self).audio_ok

            def open_choices(_widget, *, save=False, confirmed=False):
                if not accepting_reply():
                    return
                if save:
                    try:
                        course_answer_runtime.service(self).save_reply(answer_session(self), row, field.value or "")
                    except KeyError:
                        note.text = "这题已变化，请返回后继续。"
                        return
                    except ValueError as exc:
                        note.text = str(exc)
                        u.keep_above_keyboard(field)
                        return
                    except Exception as exc:
                        if not is_database_locked(exc):
                            raise
                        record_error("learning_audio", "save", exc)
                        note.text = "数据库正忙，短答未保存，请重试。"
                        u.keep_above_keyboard(field)
                        return
                if not confirmed:
                    u.dismiss_keyboard(field)
                show(True)

            # If we cannot remember seeing the cue, do not expose it. The
            # already-heard formal choice remains answerable without typing.
            try:
                course_answer_runtime.service(self).reply_presented(answer_session(self))
            except (ValueError, KeyError) as exc:
                record_error("learning_audio", "reply", exc)
                replying = False
                show(True)
                return
            except Exception as exc:
                if not is_database_locked(exc):
                    raise
                record_error("learning_audio", "save", exc)
                replying = False
                show(True)
                return
            buttons = u.row(u.button("记下短答", lambda w: open_choices(w, save=True), flex=1),
                            u.button("直接看选项", open_choices, flex=1, compact=True))
            panel.clear()
            panel.add(u.label(row["question"], size=17), u.row(field), note, buttons)
            u.bind_keyboard_companion(field, note, buttons)
            u.bind_enter_submit(field, lambda w: open_choices(w, save=True, confirmed=True),
                                active=accepting_reply)

        def after_playback(played_question):
            nonlocal fresh
            if played_question is not question or not active() or replying:
                return
            if fresh:
                fresh = False
                try:
                    row = course_answer_runtime.service(self).reply_prompt(answer_session(self))
                except (ValueError, KeyError) as exc:
                    record_error("learning_audio", "reply", exc)
                    row = None
                if row:
                    short_reply(row)
                    return
            show(True)

        course_answer_runtime.set_listening_options(self, after_playback)
        if session.audio_ok or session.state.get("options_before_audio"):
            show(bool(session.audio_ok))
        else:
            panel.add(u.button("显示选项", choose_early, compact=True))
        return panel, u.button("稍后再听" if day0 else "跳过听力", skip, compact=True)

    def decline_learning_probe(self, widget=None, *, question_id=None, **kwargs):
        """「还不会」: the probe's failed-diagnostic record without an answer; the lesson is taught next."""
        question = answer_session(self).question
        if self.page != "learning_question" or (question or {}).get("id") != question_id:
            return
        try:
            course_answer_runtime.service(self).decline_probe(question_id)
        except (ValueError, KeyError) as exc:
            self._learning_status.text = "暂未保存：" + str(exc)
            return
        course_answer_runtime.admit_urgent_followup(self, question)
        self.continue_added_learning()

    def save_learning_input(self, widget=None, **kwargs):
        """Keep the in-memory draft current; persist it at most 0.25 s later.

        The same draft is written as before (save_draft), only coalesced.
        flush_learning_draft forces it before submit/reveal/hint, navigation,
        exit and backgrounding.
        """
        if self.page != "learning_question":
            return
        session = answer_session(self)
        session.state["answer"] = self._learning_input.value
        if getattr(self._learning_input, "kana_script", None) == "katakana":
            session.state["kana_script"] = "katakana"
        draft = self._learning_draft_debouncer()
        if draft is None:
            return self._persist_learning_draft(session.question["id"], session.state)
        key = session.question["id"]
        if draft.accept(key, deepcopy(session.state)):
            notices(self).labels[key] = KIND_LABELS.get(session.question.get("kind"), "课程题")
            status = course_answer_runtime.status_label(self)
            if getattr(status, "_course_draft_line", None):
                LearningUIMixin._course_draft_notice(self, busy=True)

    def _course_draft_notice(self, *, busy):
        """Keep the lock message separate from audio, validation and grading notices."""
        status = course_answer_runtime.status_label(self)
        if status is None or self.page != "learning_question":
            return
        previous = getattr(status, "_course_draft_line", "")
        text = getattr(status, "text", "") or ""
        if previous:
            text = text.removesuffix(previous).rstrip("\n")
        line = ""
        if busy:
            draft = course_answer_runtime.peek_draft_debouncer(self)
            current = (answer_session(self).question or {}).get("id")
            if draft is None or (draft.pending_count == 1 and draft.pending_for(current) is not None):
                line = LEARNING_BUSY_STATUS
            else:
                scope = course_answer_runtime.pending_course_scope(self)
                line = f"{scope}的草稿暂未保存（数据库正忙）。请先别关闭应用，继续操作时会重试。"
        if line or previous:
            status._course_draft_line = line
            status.text = "\n".join(part for part in (text, line) if part)

    def _learning_draft_debouncer(self):
        return course_answer_runtime.draft_debouncer(self, self.flush_learning_draft)

    def flush_learning_draft(self):
        """Synchronously persist a pending course-input draft.

        None: nothing pending; False: the write failed and a status says so.
        """
        draft = course_answer_runtime.peek_draft_debouncer(self)
        if draft is None:
            return None
        result = None
        while (pending := draft.flush_now()) is not None:
            question_id, snapshot = pending
            current = answer_session(self).question or {}
            if self.page == "learning_question" and current.get("id") == question_id:
                # Live state carries flags saved by other paths (audio_ok...).
                state = answer_session(self).state
            else:
                state = snapshot  # The last on-screen draft of a page already left.
            result = self._persist_learning_draft(question_id, state)
            if result is False:
                break  # It has been requeued. Retry after the lock clears.
        refresh = getattr(self, "_refresh_course_banner", None)
        if callable(refresh):
            refresh()
        return result

    def _persist_learning_draft(self, question_id, state):
        from .draft_debounce import persist_with_lock_notice
        from .diagnostic_events import record_error

        def busy():
            LearningUIMixin._course_draft_notice(self, busy=True)
        # A lock timeout requeues this draft, so a later forced flush (leave,
        # background, exit) still writes it even without another keystroke.
        saved = persist_with_lock_notice(lambda: course_answer_runtime.service(self).save_draft(question_id, state),
            record=lambda exc: record_error("learning_draft", "save", exc),
            debouncer=getattr(self, "_learning_draft", None), key=question_id, value=deepcopy(state),
            notice=busy)
        if saved is False:
            return False
        notices(self).labels.pop(question_id, None)
        LearningUIMixin._course_draft_notice(self, busy=False)
        return saved

    def skip_unavailable_learning_input(self, question_id):
        session = answer_session(self)
        if self.page != "learning_question" or session.question["id"] != question_id:
            return
        # Explicitly release the old pending slot without revealing its answer,
        # rewriting the snapshot/draft, or awarding a success/failure rating
        # (nothing happens when this device can take the answer after all).
        if course_answer_runtime.service(self).skip(session):
            self.continue_added_learning()

    @staticmethod
    def _show_reorder_remaining(button, remaining):
        button.enabled = not remaining
        button.text = f"提交（还差 {remaining} 块）" if remaining else "提交"

    def _reorder_chip_rows(self, specs):
        """Lay out reorder word-block buttons in wrapped horizontal rows instead of one full line each."""
        from .word_blocks import pack_block_rows
        from .text_layout import font_scale
        try:
            avail = max(160.0, float(self.main_window.size.width) - 32.0)
        except (AttributeError, TypeError, ValueError):
            avail = 328.0
        try:
            scale = float(font_scale())
        except (TypeError, ValueError):
            scale = 1.0
        packed = pack_block_rows([caption for caption, _, _ in specs], available_width=avail, font_scale=scale)
        buttons = [None] * len(specs)
        rows = []
        for row_items in packed:
            row_widgets = []
            row_used = sum(w for _, w in row_items) + 6.0 * max(0, len(row_items) - 1)
            for pos, (idx, est_width) in enumerate(row_items):
                caption, handler, enabled = specs[idx]
                style = {"flex": max(1, round(est_width)), "compact": True, "multiline": True, "text_role": "study"}
                if pos < len(row_items) - 1:
                    style["margin_right"] = 6
                b = u.button(caption, handler, **style)
                b.enabled = enabled
                buttons[idx] = b
                row_widgets.append(b)
            slack = avail - row_used
            if slack > avail * 0.35:
                row_widgets.append(u.col(flex=max(1, round(slack))))
            rows.append(u.row(*row_widgets))
        return buttons, rows

    def _edit_learning_parts(self, index, expected_question=None):
        session = answer_session(self)
        question = session.question
        if (self.page != "learning_question" or question.get("input_mode") != "reorder"
                or expected_question is not None and question is not expected_question):
            return
        context = getattr(self, "_learning_blocks_context", {})
        if context.get("question") is not question:
            return
        edited = course_answer_runtime.service(self).edit_parts(session, index)
        if isinstance(edited, EditKept):
            return
        if isinstance(edited, EditFailed):
            self._learning_status.text = "输入未保存，请重试。"
            return
        if isinstance(edited, EditLeft):
            self.continue_learning()
            return
        parts, used = list(edited.draft.get("parts", [])), list(edited.draft.get("used", []))
        course_answer_runtime.assign(self, state=edited.draft, parts=parts, used=used)
        labels = context.get("labels", {})
        if context.get("cue_index") is not None:
            from .word_blocks import reorder_blanks_left, reorder_filled_prompt
            self._learning_composition.text = reorder_filled_prompt(question, parts, labels=labels, used=used)
            self._show_reorder_remaining(context["submit"], reorder_blanks_left(question, used))
            configure_text_role(self._learning_composition, "study")
        else:
            self._learning_composition.text = "".join(labels.get(part, part) for part in parts) or "点击词块组成句子"
            configure_text_role(self._learning_composition, "study" if parts else "ui")
        indices = context.get("button_indices", list(range(len(context["buttons"]))))
        for position, control in zip(indices, context["buttons"]):
            control.enabled = position not in used
        context["undo"].enabled = bool(used)
        self._learning_status.text = ""

    def add_learning_part(self, index, *, expected_question=None):
        self._edit_learning_parts(index, expected_question)

    def delete_learning_part(self, widget=None, *, expected_question=None, **kwargs):
        self._edit_learning_parts(None, expected_question)

    def play_learning_audio(self, widget=None, **kwargs):
        play = LearningUIMixin._learning_prompt_play(self)
        if play is None:
            return
        from .draft_debounce import create_task_awake
        create_task_awake(self.loop, play())  # Started from a native button callback.

    def _autoplay_learning_prompt(self, q):
        """A listening question's sound is its prompt: start it once when shown.

        Only the kinds whose page shows 播放题目 in place of the prompt; 朗读题干
        of a visible prompt stays an aid. The button's own path runs quietly.
        """
        if not q.get("audio_text") or q.get("kind") not in LISTENING_KINDS:
            return False

        async def play():
            run = LearningUIMixin._learning_prompt_play(self, automatic=True)
            if run is not None:
                await run()
        return autoplay_prompt(self, ("learning", q["id"]), play, heard=lambda: bool(answer_session(self).audio_ok)
                               or (answer_session(self).question or {}).get("id") != q["id"])

    def _learning_prompt_play(self, *, automatic=False):
        """The prompt's play path: the speaker buttons and the automatic start.

        A listening failure stays inline with the retry control. An optional
        failed read of a public prompt stays quiet on automatic playback.
        """
        q = answer_session(self).question
        if self.page != "learning_question":
            return None
        from .question_presentation import has_public_prompt
        text = (q.get("audio_text") if q.get("kind") in LISTENING_KINDS else None)
        if not text and has_public_prompt(q):
            text = prompt_audio_text(q)
        if not text:
            return None
        token = self._page_token
        serial = course_answer_runtime.advance_audio_serial(self)

        def active():
            return (token == self._page_token and serial == self._audio_serial
                    and self.page == "learning_question" and answer_session(self).question is q)

        async def play():
            from .diagnostic_events import record_error
            if not active():
                return
            try:
                await self.platform.play(text)
            except Exception as exc:
                if active():
                    record_error("learning_audio", "play", exc)
                    if q.get("audio_text") or not automatic:
                        self._learning_status.text = LEARNING_AUDIO_PLAY_FAILED
                return
            if active():
                try:
                    course_answer_runtime.audio_played(self, q)
                except Exception as exc:
                    record_error("learning_audio", "save", exc)
                    self._learning_status.text = LEARNING_AUDIO_SAVE_FAILED
                    return
                if self._learning_status.text in {
                    LEARNING_AUDIO_PLAY_FAILED, LEARNING_AUDIO_SAVE_FAILED, LEARNING_AUDIO_OPTIONS_BUSY,
                }:
                    self._learning_status.text = ""
        return play

    def _learning_instruction_example(self, instruction):
        text = instruction.get("example", "")
        role = instruction.get("example_text_role", "study")
        if role == "study":
            return self.annotated_sentence(text, size=20, audio=True)
        return u.label(text, size=20, text_role=role)

    def learning_hint(self, widget=None, *, card=False, **kwargs):
        """Teaching reference during a question; opening it marks the draft assisted.

        card=True shows the batch 说明卡 body instead (四之二 item 6); the
        assisted rule is the same.
        """
        session = answer_session(self)
        q = session.question
        item = course_answer_runtime.service(self).hint_item(session)
        if self._unverified_learning_reference(item, "返回题目"):
            return
        if not course_answer_runtime.assist(self):
            return
        active_session = answer_session(self)

        def return_to_question(widget=None):
            if self.page == "learning_prerequisite" and answer_session(self) is active_session:
                self.continue_learning(widget)

        if card:
            self.screen("learning_prerequisite", "说明卡", *self._intro_card_body(item, card=card_page(self)),
                u.button("返回题目", return_to_question, primary=True))
            return
        instruction = item["instruction"]
        self.screen("learning_prerequisite", "回看讲解", teaching_block(u, item, speak=self.speak_text, question=q,
                                                                      **card_page(self)),
            self._learning_instruction_example(instruction),
            self.natural_translation_label(instruction.get('example', ''), instruction.get('translation', '')),
            *self.order_translation_rows(instruction.get('example', ''), instruction.get('translation', ''),
                explicit=instruction.get('order_translation')),
            u.button("返回题目", return_to_question, primary=True))

    def _unverified_learning_reference(self, item, return_caption, *, page="learning_prerequisite", on_return=None):
        if _learning_rt.service(self).teaching_allowed(item):
            return False
        model = _learning_display.build_unverified_reference_model(item, return_caption, page=page)
        children = _detail_pages.build_unverified_reference_page(
            model,
            on_preview=lambda _w: self.show_learning_detail(item),
            on_return=on_return or self.continue_learning,
        )
        self.screen(model.page, model.title, *children)
        return True

    def reveal_learning_answer(self, widget=None, **kwargs):
        if not course_answer_runtime.assist(self):
            return
        self.submit_learning_answer(answer_session(self).state.get("answer", ""), revealed=True)

    def submit_learning_answer(self, answer, *, revealed=False, question_id=None):
        if self.page != "learning_question" or (question_id is not None and question_id != answer_session(self).question["id"]):
            return
        q = answer_session(self).question
        # The typed draft reaches storage before the answer is graded.
        if LearningUIMixin.flush_learning_draft(self) is False:
            return
        from .answer_input_ui import prepare_submission
        ready, answer = prepare_submission(q, answer, self._learning_status, revealed=revealed,
            field=getattr(self, "_learning_input", None))
        if not ready:
            return
        refusal = course_answer_runtime.submit(self, answer, revealed=revealed)
        if refusal is not None:
            self._learning_status.text = refusal

    def _reveal_learning_guide_result(self):
        """Bring new inline feedback into view after native layout settles."""
        scroll = getattr(self, "_page_scroll", None)
        result = self._learning_guide_result
        question = teaching.guide(self)
        if scroll is None or not hasattr(result, "layout"):
            return

        async def reveal():
            await asyncio.sleep(.05)
            if (self.page != "learning_guide" or teaching.guide(self) is not question
                    or self._learning_guide_result is not result
                    or getattr(self, "_page_scroll", None) is not scroll):
                return
            # Use content coordinates, not a saved pixel offset: large fonts
            # and wrapping change the result's position. The scroll container
            # clamps the requested position to its current native bounds.
            top = result.layout.absolute_content_top - scroll.content.layout.absolute_content_top
            scroll.vertical_position = max(0, int(top) - 8)

        from .draft_debounce import create_task_awake
        create_task_awake(self.loop, reveal())  # Started from a native button callback.

    def show_learning_feedback(self, result):
        course_answer_runtime.show_feedback(self, result)

    @page_view()
    def show_learning_reading_recheck(self, question_id, *, on_checked=None):
        course_answer_runtime.show_reading_recheck(self, question_id, on_checked=on_checked)

    def _reading_recheck_composer(self, question, status, active, submit, *, system_japanese):
        """Use the normal keyboard and validation without touching the course draft."""
        from .answer_input_ui import answer_controls, prepare_submission

        def changed(_widget):
            status.text = ""

        def confirm(_widget=None):
            if active():
                ready, answer = prepare_submission(question, field.value, status, field=field)
                if ready:
                    submit(answer)

        field, keys = answer_controls(u, question, "", changed, active,
                                      system_japanese=system_japanese, on_submit=confirm)
        return field, keys, confirm

    def _learning_answer_control(self, model, speaker):
        """The answer of a result page as a control: the right spelling against the entered one, the learner's
        accepted pitch contour, the pitch diagram revealed, or the answer furigana block (which makes room
        for the speaker beside it)."""
        q = model.question
        if model.answer_kind == ANSWER_COMPARISON:
            from .spelling_display import build_spelling_comparison
            return build_spelling_comparison(self, q["answer"], model.entered,
                text_role=model.answer_role, size=20, reserved_width=48 if speaker else 0)
        if model.answer_kind == ANSWER_SEQUENCE:
            return answer_diagram(self, q, answer=model.entered)
        if model.answer_kind == ANSWER_PITCH:
            return answer_diagram(self, q, reveal=True)
        return answer_furigana_block(self, q, size=20, flex=1 if speaker else 0,
                                     reserved_width=60 if speaker else 0,
                                     text_role=learning_text_role(q, "answer"))

    def _learning_near_miss_block(self, model):
        """A wrong typed kana answer one or two kana from an accepted answer, or None."""
        from .spelling_display import near_miss_block
        return near_miss_block(self, model.question, model.result, text_role=model.answer_role,
                               comparison=model.answer_kind != ANSWER_COMPARISON)

    def _learning_feedback_notes(self, question):
        """The learner's own notes on this question, as rows of its result page."""
        from .personal_content_notes_ui import append_notes
        rows = []
        append_notes(self, u, rows, 'question', question, page='learning_feedback')
        return rows

    def _learning_answer_speaker(self, question, *, guided=False, visible=None):
        """One post-answer control; never changes attempts or listening credit."""
        text = self._learning_answer_audio_text(question)
        if not text:
            return None
        page = "learning_guide" if guided else "learning_feedback"

        def play(widget=None, **kwargs):
            if (self.page == page and course_answer_runtime.shown_question(self, guided) is question
                    and (visible is None or visible())):
                self.speak_text(text)

        return u.speaker_button(play, "朗读答案对应的日语")

    def _learning_entered_reading_speaker(self, play, compare, *, selected=False, lesson_reading=False):
        caption = "连听所选和标准" if selected else "连听输入和本课读音" if lesson_reading else "连听输入和标准"
        return u.row(u.button("听所选读音" if selected else "听我的读音", play, compact=True, font_size=13, flex=1),
                     u.button(caption, compare, compact=True, font_size=13, flex=1, multiline=lesson_reading))

    def _learning_answer_audio_text(self, question):
        """Speak the Japanese content, not a Chinese meaning or a pitch chart.

        Delegates to the shared rule in answer_speech.course_answer_audio_text so
        course result pages and practice-deck result pages stay identical.
        """
        return course_answer_audio_text(question, lookup_item=course_answer_runtime.service(self).item)

    @page_view()
    def learning_feedback_detail(self):
        # Do not navigate to enrollment from a submitted question.
        # Retain the actual result view: Back must not ask the scheduler for a
        # different question or leave an already graded result in history.
        from .learning_questions import learning_order_translation_source
        from .extra_practice_runtime import practice_page_guard
        from .semantic_errors import feedback_nodes
        q = answer_session(self).question
        identity, result = answer_session(self).feedback_view
        error_details = feedback_nodes(u, q, result) if identity == q['id'] else []
        item = course_answer_runtime.service(self).item(q["target_id"])
        if self._unverified_learning_reference(item, "返回结果",
                page="learning_feedback_detail", on_return=self.go_back):
            return
        instruction = item["instruction"]
        teaching_reference = self.order_translation_rows(instruction.get('example', ''),
            instruction.get('translation', ''), explicit=instruction.get('order_translation'))
        question_reference = []
        reference = q.get('order_translation')
        # Old local prompts have no ordinary translation to bind. Only new
        # authored metadata may add an answer-only question reference; the
        # teaching example remains available without inventing a translation.
        source = learning_order_translation_source(q) if isinstance(reference, dict) else None
        if source and (source != instruction.get('example') or not teaching_reference):
            question_reference = self.order_translation_rows(source, '',
                explicit=reference,
                title='本题语序参考译文（实验）', show_source=True)
        from .course_line.ui import answer_pages
        question_items, prerequisite_items = _learning_rt.feedback_related_items(
            self, q, item, get_catalogue_item=get_learning_item
        )
        open_related = getattr(self, "learning_feedback_related_detail", None)
        mounted = None
        related_rows = (
            _detail_pages.build_feedback_related_rows(
                question_items,
                prerequisite_items,
                caption_fn=_learning_display.related_item_caption,
                on_open=lambda entry: open_related(entry) if mounted and mounted() else None,
            )
            if callable(open_related)
            else []
        )
        model = detail_model(item)
        history_rows = []
        lookup = course_answer_runtime.sentence_history_lookup(self, q)
        if lookup is not None:
            panel = u.col()
            status = u.label("", size=13, color=u.MUTED)

            def check_history(_widget):
                if not mounted or not mounted() or not panel.children:
                    return
                try:
                    lines = lookup()
                except ValueError as exc:
                    status.text = str(exc)
                    return
                if lines is not None:
                    panel.clear()
                    status.text = " ".join(lines)

            panel.add(u.button("查同句记录", check_history, compact=True, font_size=13))
            history_rows.extend((panel, status))
        rows = answer_pages.feedback_detail_page(model, rows=[
            *self.learning_reading_rows(item),
            *origin_labels(item),
            *error_details,
            *history_rows,
            *question_reference,
            teaching_block(u, item, speak=self.speak_text),
            self._learning_instruction_example(instruction),
            self.natural_translation_label(instruction.get('example', ''), instruction.get('translation', '')),
            *teaching_reference,
            *related_rows],
            on_action=lambda action, widget=None: course_answer_runtime.run_answer_action(
                self, action, widget) if mounted and mounted() else None)
        body = self.screen(model.page, model.title, *rows)
        mounted = practice_page_guard(self, model.page, body)

    @page_view(detail=True)
    def learning_feedback_related_detail(self, item):
        """Read-only reference card for another knowledge point opened from 详细; never enrolls or leaves result."""
        from dataclasses import replace
        from .extra_practice_runtime import practice_page_guard
        from .course_line.answer_display import AnswerButton
        from .course_line.answer_model import AnswerAction, AnswerActionKind
        from .course_line.ui import answer_pages

        if self._unverified_learning_reference(item, "返回上一页",
                page="learning_feedback_detail", on_return=self.go_back):
            return
        instruction = item["instruction"]
        teaching_reference = self.order_translation_rows(instruction.get('example', ''),
            instruction.get('translation', ''), explicit=instruction.get('order_translation'))
        _, prerequisite_items = _learning_rt.feedback_related_items(
            self, None, item, get_catalogue_item=get_learning_item
        )
        mounted = None
        related_rows = _detail_pages.build_feedback_related_rows(
            (),
            prerequisite_items,
            caption_fn=_learning_display.related_item_caption,
            on_open=lambda entry: self.learning_feedback_related_detail(entry) if mounted and mounted() else None,
        )
        model = replace(
            detail_model(item),
            back=AnswerButton("返回上一页", AnswerAction(AnswerActionKind.BACK)),
        )
        rows = answer_pages.feedback_detail_page(model, rows=[
            *self.learning_reading_rows(item),
            *origin_labels(item),
            teaching_block(u, item, speak=self.speak_text),
            self._learning_instruction_example(instruction),
            self.natural_translation_label(instruction.get('example', ''), instruction.get('translation', '')),
            *teaching_reference,
            *related_rows],
            on_action=lambda action, widget=None: course_answer_runtime.run_answer_action(
                self, action, widget) if mounted and mounted() else None)
        body = self.screen(model.page, model.title, *rows)
        mounted = practice_page_guard(self, model.page, body)

    def finish_learning_question(self, rating, *, question_id=None):
        q = answer_session(self).question
        if self.page != "learning_feedback" or (question_id is not None and question_id != q["id"]):
            return
        course_answer_runtime.rate(self, rating)

    def leave_learning(self, widget=None, **kwargs):
        _learning_rt.leave_learning(self)

    def request_learning_exit(self):
        _learning_rt.request_learning_exit(
            self,
            dialog_builder=lambda: u.toga.ConfirmDialog("返回今日？", "已作答的题与草稿都会保留。"),
        )

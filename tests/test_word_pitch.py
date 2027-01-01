"""Headless word-spelling pages with synthetic pitch data and saved attempts."""
import sys
import unittest
from functools import partial
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import app, kana_practice_runtime as practice, text_layout
from kanamemory.domain import Question
from kanamemory.pitch_display import PITCH_DISPLAY_SETTING


class Box:
    def __init__(self, *children, **style):
        self.children = list(children)
        self.style = style

    def add(self, *children):
        self.children.extend(children)

    def clear(self):
        self.children.clear()


def label(text, *args, **style):
    return SimpleNamespace(text=text, style=style)


def walk(node):
    yield node
    for child in getattr(node, "children", ()):
        yield from walk(child)


class WordPitchTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(app.ui, label=label, button=label, col=Box, row=Box,
                                         speaker_button=label))
        self.enterContext(patch("kanamemory.romaji_input_ui.word_converter", return_value=[]))
        self.enterContext(patch("kanamemory.home_runtime.practice_progress_subtitle", return_value=None))
        self.enterContext(patch.object(app.KanaMemory, "flush_drafts"))
        self.enterContext(patch.object(app, "autoplay_answer"))
        self.autoplay = self.enterContext(patch.object(app, "autoplay_prompt"))
        self.scale = self.enterContext(patch.object(text_layout, "font_scale", return_value=1.0))

    def page(self, kind, contour, number, *, drill=False, reading="きゃく"):
        item = dict(reading=reading, pitch_accent=[dict(reading=reading, positions=[2])])
        meta = dict(word_romaji_drill=drill)
        if kind != "word_kana":
            meta.update(kana_answer=reading, romaji="kyaku")
        q = Question("synthetic", kind, "hiragana", "", "kyaku" if kind == "word_romaji" else reading,
                     ["き", "ゃ", "く", "た"], reading, metadata=meta)
        settings = {PITCH_DISPLAY_SETTING: dict(contour=contour, number=number)}
        view = SimpleNamespace(
            main_window=SimpleNamespace(size=SimpleNamespace(width=240, height=570)),
            store=SimpleNamespace(get_setting=settings.get, set_setting=settings.__setitem__),
            repo=SimpleNamespace(get_word=lambda _: item, kana_list=list),
            platform=SimpleNamespace(tts_ready=True), page="", _navigating=True,
            mixed_label=label, content_label=label, play_question_audio=Mock(), alert=Mock(),
            _checkpoint=Mock(), back_stack=Mock(), _attempt_key=lambda: practice.attempt_key(view),
        )
        practice.replace_session(view, session_id="test", questions=[q], question=q)

        def screen(name, title, *children, **kwargs):
            view.page = name
            view.practice_preview_slot = Box()
            view.root = Box(*children, view.practice_preview_slot)

        def show():
            practice.begin_question_evidence(view, view._attempt_key(), audio_ok=kind != "word_kana")
            practice.bind_question_page(view, question_notice=label(""))
            if kind == "word_romaji":
                app.KanaMemory.show_reverse_word_question(view, "")
            else:
                app.KanaMemory.show_word_question(view, "")

        view.screen = screen
        view.show_question = show
        view.check_answer = partial(app.KanaMemory.check_answer, view)
        view.preview_practice_answer = partial(app.KanaMemory.preview_practice_answer, view)
        return view

    def resume(self, view, **state):
        with patch.object(practice, "begin_resume", return_value=({"state": state}, None, False)):
            app.KanaMemory.resume_practice(view)

    def assert_pitch(self, view, contour, number):
        nodes = list(walk(view.root))
        marks = [n.text for n in nodes if getattr(n, "text", None) in ("_", "-", "□")]
        self.assertEqual(marks, ["_", "-"] if contour else [])
        cells = [c for n in nodes for c in getattr(n, "_native_answer", {}).get("annotation_cells", ())]
        self.assertEqual(len(cells), 2 if contour else 0)
        self.assertEqual(any(getattr(n, "text", None) == "调号 [2]" for n in nodes), number)
        if view.page == "word_question":
            self.assertFalse(any(hasattr(n, "_render_pitch") for n in nodes))

    def test_unsubmitted_spelling_has_no_pitch_slot_even_after_restore(self):
        for kind, drill in (("word_kana", False), ("word_meaning_kana", False), ("word_meaning_kana", True)):
            for contour, number in product((True, False), repeat=2):
                with self.subTest(kind=kind, drill=drill, contour=contour, number=number):
                    view = self.page(kind, contour, number, drill=drill)
                    view.show_question()
                    self.assert_pitch(view, False, False)
                    self.scale.return_value = 2.0
                    self.resume(view, word_answer="き")
                    self.assertEqual(practice.word_answer_label(view).text, "き")
                    self.assert_pitch(view, False, False)
                    self.resume(view, word_answer="き", spelling_position_v1=["test", 0, "stale", "answer", 1, 1])
                    self.assertEqual(practice.word_answer_label(view).text, "＿")
                    self.assert_pitch(view, False, False)
                    self.scale.return_value = 1.0

    def test_audio_gate_and_unrated_feedback_reopen(self):
        for contour, number in product((True, False), repeat=2):
            with self.subTest(contour=contour, number=number):
                view = self.page("word_kana", contour, number)
                self.autoplay.reset_mock()
                view.show_question()
                self.autoplay.assert_called_once()
                self.assertIn("播放词语", [getattr(n, "text", None) for n in walk(view.root)])
                view.check_answer("きゃく")
                view.alert.assert_called_once()
                self.assertEqual(view.page, "word_question")
                self.assert_pitch(view, False, False)
                practice.mark_audio_played(view)
                view.check_answer("きゃく")
                self.assertEqual(view.page, "feedback")
                self.assert_pitch(view, contour, number)
                submitted = practice.kana_evidence(view).submitted_at
                self.assertTrue(submitted)
                reopened = self.page("word_kana", contour, number)
                self.resume(reopened, answered_text="きゃく", question_audio_ok=True,
                            feedback_pending=True, submitted_at_utc=submitted)
                self.assertEqual(reopened.page, "feedback")
                self.assertEqual(practice.kana_evidence(reopened).submitted_at, submitted)
                self.assert_pitch(reopened, contour, number)
                self.change_settings(reopened, not contour, not number)
                self.assert_pitch(reopened, not contour, not number)

    def test_settings_change_cannot_reveal_length_in_retained_prompt(self):
        layouts = []
        for reading in ("きゃく", "きゃくきゃく"):
            view = self.page("word_kana", False, False, reading=reading)
            view.show_question()
            self.change_settings(view, True, True)
            self.assert_pitch(view, False, False)
            layouts.append([(getattr(n, "text", None), n.style, len(getattr(n, "children", ())))
                            for n in walk(view.root)])
        self.assertEqual(layouts[0], layouts[1])

    def change_settings(self, view, contour, number):
        page, view.page = view.page, "settings"
        view.pitch_contour_switch = SimpleNamespace(value=contour)
        view.pitch_number_switch = SimpleNamespace(value=number)
        app.KanaMemory.change_pitch_display(view, view.pitch_contour_switch)
        view.page = page

    def test_supplied_kana_still_follow_settings(self):
        view = self.page("word_romaji", True, True, drill=True)
        view.show_question()
        self.assert_pitch(view, True, True)
        self.change_settings(view, False, True)
        self.assert_pitch(view, False, True)


if __name__ == "__main__":
    unittest.main()

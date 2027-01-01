"""Synthetic word conversion checkpoints and projected keyboard selections."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import kana_practice_runtime as practice, word_input_ui
from kanamemory.domain import Question
from kanamemory.kana_practice.model import KanaRuntimeState
from kanamemory.kana_practice.session import KanaPracticeSession
from kanamemory.native_answer_ui import _edit
from kanamemory.progress_backup import validate_session_state
from kanamemory.romaji_input_ui import restore_word_converter, word_converter


class WordDraftPositionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(word_input_ui, "refresh"))
        self.q = Question("synthetic", "word_kana", "hiragana", "", "か", ["か"], "ka")
        self.store = Mock()
        self.store.get_setting.return_value = "keyboard"
        self.service = KanaPracticeSession(self.store)
        self.attempts = Mock()
        self.attempts.session_assisted.return_value = []

    def reopen(self, state, question=None):
        q = question or self.q
        label = SimpleNamespace()
        self.app = SimpleNamespace(page="word_question", word_answer_label=label,
                                   store=self.store, _checkpoint=self.save, _keystroke_checkpoint=self.save)
        practice.replace_session(self.app, session_id="s", question=q, questions=[q])
        state = self.service.resolve_restored_state(practice.kana_session(self.app), 0, q, state)
        self.native = Mock()
        self.native.getSelectionStart.side_effect = lambda: self.native.setSelection.call_args.args[0]
        self.native.getSelectionEnd.side_effect = lambda: self.native.setSelection.call_args.args[1]
        self.field = SimpleNamespace(value="", enabled=True, readonly=False,
                                     _impl=SimpleNamespace(native=self.native))
        ui = Mock()
        ui.button.side_effect = lambda text, *args, **kw: SimpleNamespace(text=text)
        ui.row.side_effect = lambda *args, **kw: Mock(_native_answer={})
        ui.toga.TextInput.return_value = self.field
        ui.selection.side_effect = lambda **kw: SimpleNamespace(value=kw["value"])
        ui.wrapped.side_effect = lambda text, **kw: text
        conversion = word_converter(self.app, ui, q)
        word_input_ui.word_pad(self.app, ui, q, label, Mock(), conversion)
        practice.replace_session(self.app, word_answer=state.get("word_answer", ""))
        restore_word_converter(self.app, state)
        label.restore_spelling(state)

    def save(self):
        result = self.service.save_checkpoint(
            practice.kana_session(self.app), self.attempts, KanaRuntimeState(),
            page="word_question", read_selection=self.app.word_answer_label.spelling_position)
        self.assertTrue(result.wrote, result)
        self.saved = validate_session_state(self.store.save_session_progress.call_args.args[4],
                                            practice.kana_session(self.app).question.to_dict())
        return True

    def draft(self):
        self.reopen(dict(word_answer="あ", word_conversion_source="kasa", word_used_conversion=True))
        self.native.setSelection(1, 3)
        self.save()
        return self.saved

    def test_legacy_range_keeps_text_and_discarded_draft_stays_empty(self):
        state = self.draft()
        state.pop("spelling_draft_digest_v1")
        self.reopen(state)
        self.assertEqual(self.field.value, "kasa")
        self.native.setSelection.assert_called_with(4, 4)
        self.reopen({})
        self.save()
        self.assertNotIn("spelling_position_v1", self.saved)
        self.assertEqual(self.saved["word_conversion_source"], "")
        self.assertEqual(self.saved["word_answer"], "")

    def test_same_prefix_edit_invalidates_selection_only(self):
        state = self.draft()
        for changes in (dict(word_conversion_source="kaki"), dict(word_answer="あい")):
            with self.subTest(changes=changes):
                edited = dict(state, **changes)
                self.reopen(edited)
                self.assertEqual(self.field.value, edited["word_conversion_source"])
                self.assertEqual(practice.kana_session(self.app).word_answer, edited["word_answer"])
                self.native.setSelection.assert_called_with(4, 4)

    def test_other_question_cannot_inherit_draft(self):
        other = Question("synthetic2", "word_kana", "hiragana", "", "か", ["か"], "ka")
        self.reopen(self.draft(), other)
        self.assertEqual(self.field.value, "")
        self.assertEqual(practice.kana_session(self.app).word_answer, "")

    def test_move_reopen_and_commit_once(self):
        self.reopen(self.draft())
        self.native.setSelection.assert_called_with(1, 3)
        _edit(self.field, dict(text="kasa", start=2, end=3))
        self.reopen(self.saved)
        self.native.setSelection.assert_called_with(2, 3)
        self.assertEqual(self.field._native_answer_selection, (2, 3))
        self.assertEqual(self.field.value, "kasa")
        self.app._word_converter.commit_value()
        self.app._word_converter.commit_value()
        self.reopen(self.saved)
        self.assertEqual(self.field.value, "")
        self.assertEqual(practice.kana_session(self.app).word_answer, "あかさ")

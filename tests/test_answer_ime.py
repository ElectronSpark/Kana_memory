"""Android keyboard policy through both projection paths with synthetic views."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import ui_components as ui, native_widget_controls as forms
from kanamemory.native_answer_ui import _AnswerPage


class Editor:
    input_type = 0x20001 | 0x8000 | 0x10000
    ime = 0x02000005
    autofill = changes = 0

    def getInputType(self):
        return self.input_type

    def setRawInputType(self, value):
        self.input_type = value
        self.changes += 1

    def getImeOptions(self):
        return self.ime

    def setImeOptions(self, value):
        self.ime = value

    def setImportantForAutofill(self, value):
        self.autofill = value


class TextInput:
    enabled, readonly, placeholder, id = True, False, "练习", "input"

    def __init__(self):
        self.value = "か"
        self._impl = NS(native=Editor())


class AnswerIME(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(sys.modules, {
            "android.text": NS(InputType=NS(TYPE_TEXT_FLAG_AUTO_CORRECT=0x8000,
                TYPE_TEXT_FLAG_AUTO_COMPLETE=0x10000, TYPE_TEXT_FLAG_NO_SUGGESTIONS=0x80000)),
            "android.view": NS(View=NS(IMPORTANT_FOR_AUTOFILL_NO=2)),
            "android.view.inputmethod": NS(EditorInfo=NS(IME_FLAG_NO_PERSONALIZED_LEARNING=0x01000000,
                IME_MASK_ACTION=255, IME_ACTION_DONE=6)),
        }))
        self.enterContext(patch.object(ui, "current_platform", "android"))
        self.enterContext(patch.object(forms.toga, "TextInput", TextInput))
        self.field = TextInput()

    def test_switch_rearms_without_mutating_draft_or_other_flags(self):
        f = self.field
        native = f._impl.native
        ui.mark_native_answer(f, inline=True)
        ui.use_answer_keyboard(f)
        ui.use_done_key(f)
        self.assertEqual((native.input_type, native.ime, native.autofill), (0xa0001, 0x03000006, 2))
        self.assertTrue(f._native_answer["inline"])
        ui.use_answer_keyboard(f)
        self.assertEqual(native.changes, 1)
        native.input_type &= ~0x80000  # Toga re-enables suggestions on readonly -> False
        ui.use_answer_keyboard(f)
        self.assertEqual((native.input_type, native.ime, native.changes, f.value), (0xa0001, 0x03000006, 2, "か"))

    def test_form_and_search_on_same_page(self):
        study, search = forms.StudyPage(), TextInput()
        search.id = "search"
        ui.use_answer_keyboard(self.field)
        reply, normal = forms.widget_parts(study, [self.field, search], "mixed")
        self.assertTrue(reply["answerInput"])
        self.assertFalse(reply.get("answer"))
        self.assertFalse(normal.get("answerInput"))
        self.assertEqual(search._impl.native.autofill, 0)
        study.inputs[reply["id"]]("短答")
        self.assertEqual((self.field.value, search.value), ("短答", "か"))

    def test_answer_keeps_composition_and_explicit_commit(self):
        ui.use_answer_keyboard(self.field)
        page = _AnswerPage(NS(), "question", [self.field], "synthetic")()
        node, = page.body
        self.assertTrue(node["answer"] and node["answerInput"])
        edit = page.edits[node["id"]]
        edit(dict(text="かな", composing_start=0, composing_end=2))
        self.assertTrue(ui.defer_composing_submission(self.field, None))
        edit(dict(text="仮名", composing_start=-1, composing_end=-1))
        self.assertFalse(ui.defer_composing_submission(self.field, None))
        self.assertEqual(self.field.value, "仮名")

    def test_desktop_unchanged(self):
        with patch.object(ui, "current_platform", "windows"):
            ui.use_answer_keyboard(self.field)
            self.assertEqual(self.field._impl.native.changes, 0)
            self.assertFalse(hasattr(self.field, "_native_answer"))

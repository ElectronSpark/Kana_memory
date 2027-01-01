"""Static checks for both Android editor paths, without Toga or a device."""
import ast
from pathlib import Path
import re
import unittest


APP = Path(__file__).resolve().parents[1] / "app"
SRC = APP / "src/kanamemory"
KOTLIN = APP / "native/kotlin/org/example/kanamemory/KanaNativeControls.kt"


def source(path):
    return ast.parse((SRC / path).read_text(encoding="utf-8-sig"), filename=path)


def keyboard_calls(node, scope=""):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        scope = node.name
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "use_answer_keyboard":
        yield scope, ast.unparse(node)
    for child in ast.iter_child_nodes(node):
        yield from keyboard_calls(child, scope)


class AnswerImeSources(unittest.TestCase):
    def test_only_answer_editors_opt_in(self):
        # Include shared modules so that marking the converter tool, search,
        # setup, or an entire form instead of its reply also fails this test.
        field = "u.use_answer_keyboard(field)"
        expected = [
            ("answer_input_ui.py", "answer_controls", field),
            ("app.py", "show_question", "ui.use_answer_keyboard(romaji_field)"),
            ("romaji_input_ui.py", "word_converter", "u.use_answer_keyboard(composer.source_input)"),
            ("word_input_ui.py", "word_pad", "u.use_answer_keyboard(direct)"),
            ("arrangement/ui/practice_deck_page.py", "widgets", "u.use_answer_keyboard(self.field)"),
            ("course_line/ui/listening_pages.py", "short_reply", field),
            ("browse_bank/ui/pages.py", "show", field),
            ("materials/private_panel.py", "_render", field),
            ("answer_input_ui.py", "render", field),
            ("spelling_input_ui.py", "render", field),
        ]
        paths = {path for path, _, _ in expected} | {
            "app_views/ui/browse_pages.py", "free_drill/ui.py", "number_drill/ui.py",
            "materials/ui/pages.py", "practice_setup/ui/practice_pages.py",
            "ai_settings/ui/pages.py", "scheduler_settings_ui.py", "tutor/ui/pages.py",
            "feedback/ui/pages.py", "ui_components.py",
        }
        calls = [(path, *call) for path in paths for call in keyboard_calls(source(path))]
        self.assertCountEqual(calls, expected)

    def test_reapply_after_leaving_readonly(self):
        for path in ("answer_input_ui.py", "spelling_input_ui.py"):
            with self.subTest(path=path):
                blocks = [node for node in ast.walk(source(path)) if isinstance(node, ast.If)]
                switches = [(block, i) for block in blocks for i, stmt in enumerate(block.body)
                            if isinstance(stmt, ast.Assign)
                            and any(ast.unparse(t) == "field.readonly" for t in stmt.targets)]
                self.assertEqual(len(switches), 1)
                block, i = switches[0]
                self.assertTrue(any(isinstance(stmt, ast.If)
                                    and ast.unparse(stmt.test) in {"not readonly", "not field.readonly"}
                                    and any(any(keyboard_calls(s)) for s in stmt.body)
                                    for stmt in block.body[i + 1:]))

    def test_both_native_projections_carry_the_explicit_marker(self):
        answer = source("native_answer_ui.py")
        self.assertTrue(any(isinstance(k, ast.keyword) and k.arg == "answerInput"
                            and "answer_input" in ast.unparse(k.value) for k in ast.walk(answer)))
        form = source("native_widget_controls.py")
        self.assertTrue(any(isinstance(n, ast.If) and "answer_input" in ast.unparse(n.test)
                            and any(isinstance(stmt, ast.Assign) and ast.unparse(stmt.value) == "True"
                                    and any(isinstance(t, ast.Subscript) and ast.unparse(t.slice) == "'answerInput'"
                                            for t in stmt.targets) for stmt in n.body)
                            for n in ast.walk(form)))

    def test_native_answer_ime_flags(self):
        code = re.sub(r"//[^\n]*|/\*.*?\*/", "", KOTLIN.read_text(encoding="utf-8"), flags=re.S)
        self.assertRegex(code, r'optBoolean\s*\(\s*"answerInput"')
        # Check the answer-specific connection. Password fields also use these flags.
        block = re.search(r"\bif\s*\(\s*answerInput\s*\)\s*\{([^{}]*)\}", code)
        self.assertIsNotNone(block)
        for flag in ("TYPE_TEXT_FLAG_NO_SUGGESTIONS", "IME_FLAG_NO_PERSONALIZED_LEARNING"):
            self.assertRegex(block.group(1), rf"\b{flag}\b")
        self.assertRegex(code, r"if\s*\(\s*answerInput\s*\)\s*(?:View\s*\.\s*)?IMPORTANT_FOR_AUTOFILL_NO\b")

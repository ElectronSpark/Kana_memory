"""Exercise both prompt projections without a device, installed course or profile."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.furigana_ui import _prompt_lines, _text_width, furigana_block
from kanamemory.native_answer_ui import ruby_nodes
from kanamemory.verb_drill.forms import ruby


def render(segments, width, scale=1):
    def container(*children, **style):
        return SimpleNamespace(children=children, style=style)

    ui = SimpleNamespace(
        INK="ink", MUTED="muted", row=container, col=container,
        label=lambda text, **style: SimpleNamespace(text=text, style=style),
        mark_native_answer=lambda widget, **meta: setattr(widget, "_native_answer", meta),
    )
    with patch.dict(sys.modules, {"kanamemory.ui_components": ui,
                                  "kanamemory.text_layout": SimpleNamespace(font_scale=lambda: scale)}):
        block, lines, _, _ = furigana_block(None, segments, size=39, bold=True, available_width=width)
    meta = block._native_answer
    nodes = ruby_nodes(meta["ruby"], size=meta["ruby_size"], bold=meta["ruby_bold"])
    return block, lines, nodes


class InlineLayoutTests(unittest.TestCase):
    def setUp(self):
        self.goal = {"surface": " -> ます", "size": 31, "keep_together": True}
        self.prompt = ruby("食べる", "たべる") + [self.goal]

    def test_one_line_preserves_reading_and_mixed_sizes(self):
        block, lines, nodes = render(self.prompt, 328)
        self.assertEqual(len(lines), 1)
        labels = [cell.children[-1] for cell in block.children[0].children]
        self.assertEqual(block.children[0].children[0].children[0].text, "た")
        self.assertEqual([label.text for label in labels], ["食", "べ", "る", " -> ます"])
        self.assertEqual([label.style["size"] for label in labels], [39, 39, 39, 31])
        self.assertFalse(labels[-1].style["wrap"])
        self.assertEqual([node["text"] for node in nodes], [label.text for label in labels])
        self.assertEqual([node["size"] for node in nodes], [39, 39, 39, 31])
        self.assertEqual([node["reading"] for node in nodes], ["た", "", "", ""])
        self.assertFalse(any(node["breakBefore"] for node in nodes))

    def test_whole_target_moves_to_fresh_line_without_shrinking_to_residual_space(self):
        block, lines, nodes = render(self.prompt, 240)
        self.assertEqual([[cell["surface"] for cell in line] for line in lines],
                         [["食", "べ", "る"], [" -> ます"]])
        self.assertEqual(block.children[1].children[0].children[0].style["size"], 31)
        # Android independently measures its actual width and moves one TextCell.
        self.assertEqual(nodes[-1]["text"], " -> ます")
        self.assertEqual(nodes[-1]["size"], 31)
        self.assertFalse(nodes[-1]["breakBefore"])

    def test_long_target_scales_only_on_its_own_full_width_and_never_truncates(self):
        target = {**self.goal, "surface": " -> ませんでした"}
        for width, scale in ((240, 1.3), (110, 2)):
            with self.subTest(width=width, scale=scale):
                block, lines, nodes = render(self.prompt[:-1] + [target], width, scale)
                label = block.children[-1].children[-1].children[-1]
                self.assertEqual(label.text.replace("\n", ""), target["surface"])
                self.assertEqual(label.style["wrap"], width == 110)
                if width == 110:
                    self.assertEqual(len(lines[-1]), 1)
                    self.assertIn("\n", label.text)
                    self.assertTrue(label.text.startswith(" -> ま"))
                for line in label.text.splitlines():
                    self.assertLessEqual(_text_width(line, label.style["size"], scale, grouped=True) + 2, width)
                self.assertEqual(nodes[-1]["text"], target["surface"])
                for size in (label.style["size"], nodes[-1]["size"]):
                    self.assertTrue(11 <= size < 31)
                self.assertTrue(all(sum(c["width"] for c in row) <= width for row in lines))
                self.assertEqual(nodes[0]["size"], 39)
                self.assertEqual(target["size"], 31)

    def test_ordinary_slots_newlines_and_utf16_ranges(self):
        segments = [{"surface": "あ（　）\nい"}, {**self.goal, "surface": " → 𠮷ます"}]
        self.assertEqual([[cell["surface"] for cell in line]
                          for line in _prompt_lines(segments, 500, 20, 1)],
                         [["あ", "（　）"], ["い", " → 𠮷ます"]])
        nodes = ruby_nodes(segments, highlights=[{"start": 9, "end": 10}])
        self.assertEqual([node["breakBefore"] for node in nodes], [False, False, True, False])
        self.assertNotIn("size", nodes[0])
        self.assertEqual(nodes[-1]["highlight"], [[3, 5]])


if __name__ == "__main__":
    unittest.main()

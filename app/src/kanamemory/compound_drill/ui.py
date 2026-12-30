"""Compound boundaries and alternatives are disclosed only after submission."""
from .. import ui_components as u
from ..verb_drill.transform_ui import TransformDrill
from ..verb_drill.ui import word
from . import bank
from .forms import TOPICS


class CompoundDrill(TransformDrill):
    title = "复合词音变"
    section = "compound"
    module = bank
    records_title = "音变示例与记录"
    play_label = "播放读音"

    def setup(self):
        self.paired_setup("合读填整个词，还原只填指定部分变化前的读音。只写假名，多解任选一种。", self.records_title)

    def examples(self):
        return [
            u.label("手紙　て＋かみ → てがみ", size=19, bold=True, text_role="study"),
            u.label("合读填「てがみ」。还原后项填「かみ」。"),
            u.label("学校　がく＋こう → がっこう", size=19, bold=True, text_role="study"),
            u.label("还原前项填「がく」。对照「学生（がくせい）」，后者保留「く」。"),
            u.label("出発　しゅつ＋はつ → しゅっぱつ", size=19, bold=True, text_role="study"),
            u.label("前项变促音，后项变半浊音。"),
            u.label("年々　ねんねん／としどし", size=19, bold=True, text_role="study"),
            u.label("看整词时两种都可。若给出「とし＋とし」，保留这组读法。"),
        ]

    def explanation(self, card, row):
        if card.source == "restore":
            yield u.label(card.label + "　" + card.steps(row)[-1].kana, size=21, bold=True)
        yield word(self.app, row.item, row.kana)
        if row.parts:
            yield u.label(" ＋ ".join(row.before) + " → " + row.kana, size=19, text_role="study")
            for i in row.changes():
                yield u.label(("前项" if i == 0 else "后项") + f"　{row.before[i]} → {row.after[i]}", bold=True)
            if not row.changes():
                yield u.label("这组读音直接相连。")
        else:
            yield u.label("整词读音　" + row.kana, size=19)
        if row.topic != "variants":
            yield u.label(TOPICS[row.topic], size=15)
        if row.item == "雨傘":
            yield u.label("「雨」在这个组合里用あま，单独说雨时通常读あめ。")
        if "ぢ" in row.kana or "づ" in row.kana:
            yield u.label("保留原来「ち／つ」的来源，写「ぢ／づ」。罗马音用 di／du。")
        if row.kana in ("だいどこ", "かっこ"):
            yield u.label("这是口语中的短读法。")

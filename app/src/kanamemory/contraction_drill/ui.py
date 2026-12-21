"""Use the same blank, audio gate and retry controls as other word-only drills."""
from .. import ui_components as u
from ..verb_drill.transform_ui import TransformDrill
from . import bank


class ContractionDrill(TransformDrill):
    title = "口语缩约与还原"
    section = "contraction"
    module = bank
    records_title = "缩约示例与记录"

    def setup(self):
        self.paired_setup("保留时态、肯否和礼貌程度。连续缩约要做完每一步。随意音变只练还原。", self.records_title)

    def examples(self):
        return [
            u.label("読んでいます → 読んでます", bold=True, size=20, text_role="study"),
            u.label("省去「い」，仍然用礼貌体。"),
            u.label("食べてしまったのだ → 食べちゃったのだ → 食べちゃったんだ", size=20, text_role="study"),
            u.label("先缩短「てしまう」，再把说明语气的「の」变成「ん」。"),
            u.label("行かなきゃ → 行かなければいけない／行かなければならない", size=20, text_role="study"),
            u.label("只在题目要求补全义务时补句尾。多种答案任选一种。"),
        ]

    def notes(self, chosen):
        path = chosen.path
        body = []
        if len(path) == 2:
            body.append(u.label("缩约规则　" + chosen.rule, size=15))
        if chosen.omitted:
            body.append(u.label("这里按义务理解，口语中可省去句尾。"))
        if chosen.topic == "rough":
            body.append(u.label("很随意的说法，正式场合不宜用。"))
        return body

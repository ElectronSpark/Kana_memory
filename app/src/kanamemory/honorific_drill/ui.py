"""Honorifics are practised as word forms with an explicit target, never an inferred role."""
from .. import ui_components as u
from ..verb_drill.transform_ui import TransformDrill
from . import bank

_NOTES = {
    "respect": "尊敬语抬高动作主体。这里练专用说法。",
    "humble": "谦让语Ⅰ抬高动作所指向的人。这里练专用说法。",
    "formal": "郑重语向听者郑重陈述己方的动作。",
    "polite": "只把句尾改成礼貌体，不改变动作主体的地位。",
    "naru": "尊敬　お＋ます前的词干／ご＋动作名词，再接になる。",
    "suru": "谦让　お／ご＋词干＋する。也接受更郑重的いたす。",
    "reru": "这里指定尊敬用法。孤立的れる／られる也可能表示被动或可能。",
    "benefit": "くれる对应くださる，もらう对应いただく。保留授受方向。",
}


class HonorificDrill(TransformDrill):
    title = "敬语转换"
    section = "honorific"
    module = bank
    records_title = "敬语示例与记录"

    def setup(self):
        self.paired_setup("保留时态和肯否，按指定的敬语类型变换。还原时填普通体，多解任选一种。", self.records_title)

    def examples(self):
        return [
            u.label("言う → おっしゃいます", bold=True, size=20, text_role="study"),
            u.label("尊敬对方的动作。自己的「说」对受话人用申し上げます，郑重陈述用申します。"),
            u.label("読む → お読みになります／読まれます", size=19, text_role="study"),
            u.label("两种尊敬构形分开练。只改成礼貌体时填読みます。"),
            u.label("いらっしゃいました → 行った／来た／いた", size=19, text_role="study"),
            u.label("没有上下文，填其中一个即可。还原时保留过去时。"),
        ]

    def notes(self, chosen):
        yield u.label(_NOTES[chosen.topic], size=15)
        target = chosen.path[-1]
        if target.kana.startswith(("いらっしゃい", "おっしゃい", "なさい", "ください", "ござい")):
            yield u.label("特殊接续　接ます系列时，末尾的る变い。", size=15)
        if "伺" in target.written:
            yield u.label("按拜访、请教或听取来理解。只郑重陈述去或来时用参る。", size=15)
            if target.written.startswith("お伺い"):
                yield u.label("「お伺い」是约定俗成的说法，不能照此给所有敬语再加一层。", size=15)
        if chosen.item.word == "知る":
            yield u.label("这里练「知道」的状态。普通体肯定用知っている，否定通常用知らない。", size=15)

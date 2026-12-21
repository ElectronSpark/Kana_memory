"""Short, sense-specific feedback for isolated word formation."""
from .. import ui_components as u
from ..verb_drill.forms import Verb
from ..verb_drill.transform_ui import TransformDrill
from . import bank

_NOTES = {
    "sa": "さ表示程度。い形容词去掉词尾い，な形词干直接接さ。",
    "mi": "み常表示具体的感受、特质或部位。只在有这种用法的词上练。",
    "noun": "这个动词去掉ます后的形式，也能独立作名词。",
    "kata": "用ます前的词干接方，表示做法。",
    "maru": "まる表示自身发生变化，练自动词。",
    "meru": "める表示使某个对象发生变化，练他动词。",
    "garu": "がる把感受、愿望变成外在的表现。",
    "rashii": "这里的らしい表示具有典型特点，和表示推测的らしい分开练。",
    "ppoi": "っぽい表示带有某种色彩、感觉或倾向。",
    "teki": "的读てき，这里只写构成的词干，修饰名词时常接な。",
    "sei": "性读せい，表示某种属性。",
    "easy": "ます前的词干接やすい，表示容易做。",
    "hard": "ます前的词干接にくい，表示难做。",
    "zurai": "ます前的词干接づらい，常带有做起来吃力的感觉。用づ，罗马音输入 du。",
    "ease": "先构成やすい，再去い接さ，表示容易程度。",
    "difficulty": "先构成にくい，再去い接さ，表示困难程度。",
}


class DerivationDrill(TransformDrill):
    title = "派生构词"
    section = "derivation"
    module = bank
    records_title = "构词示例与记录"

    def setup(self):
        self.paired_setup("按指定词尾写完整的词。还原时按提示填原形或词干，多解任选一种。", self.records_title)

    def examples(self):
        return [
            u.label("強い → 強さ／強み", size=20, bold=True, text_role="study"),
            u.label("強さ表示强弱程度，強み常指优势。按题目指定的词尾回答。"),
            u.label("深い → 深まる／深める", size=20, text_role="study"),
            u.label("深まる是自身加深，深める是使某事加深。"),
            u.label("読む → 読みやすい → 読みやすさ", size=20, text_role="study"),
            u.label("还原时回到原动词「読む」。只听声音时，符合题目要求的一种答案即可。"),
        ]

    def notes(self, chosen):
        item, topic = chosen.item, chosen.topic
        if topic == "kata" and item.kind == "suru":
            note = "する变成仕方。名词＋する用「名词＋の＋仕方」。"
        elif item.word == "いい":
            note = "いい和よい都对应良さ（よさ）。"
        elif item.word == "きれい":
            note = "きれい是な形词干，保留末尾的い。"
        elif topic == "mi" and item.word == "高い":
            note = "高み指高处。价格高低用高さ。"
        elif topic == "mi" and item.word in ("強い", "弱い"):
            note = "強み、弱み常指优势和弱点，强弱程度用強さ、弱さ。"
        elif topic == "mi" and item.word == "辛い":
            note = "这里的辛い读からい，辛み表示辣味。"
        elif topic == "ppoi" and isinstance(item, Verb):
            note = "这里用ます前的词干接っぽい，表示容易出现的倾向。"
        else:
            note = _NOTES[topic]
        yield u.label(note, size=15)

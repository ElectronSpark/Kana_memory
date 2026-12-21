"""Reviewed roles, productive endings and spelling alternatives. No page or learner state."""
from dataclasses import dataclass
from functools import lru_cache

from ..verb_drill.forms import Form

GROUPS = {"i": "い形容词", "na": "な形容词", "n": "名词"}
CHAPTERS = dict(zip((f"{i:02d}" for i in range(1, 20)), (
    "还原句末形式", "普通否定", "过去与过去否定", "礼貌肯定与过去", "礼貌否定", "肯定与否定连接",
    "名词前的形式", "修饰动作", "条件 · ば", "条件 · たら", "条件 · なら与と", "让步 · ても",
    "推量", "变得与使成", "程度 · すぎる", "样态与传闻", "推断与可能", "理由、转折与说明", "书面体",
), strict=True))

# Lesson, learner label, i ending, na ending, noun override (otherwise same as na).
RULES = {
    "plain": ("01", "普通肯定·句末", "い", "だ", "だ"),
    "neg": ("02", "普通否定", "くない", "じゃない/ではない"),
    "past": ("03", "普通过去", "かった", "だった"),
    "past_neg": ("03", "普通过去否定", "くなかった", "じゃなかった/ではなかった"),
    "pol": ("04", "礼貌肯定", "いです", "です"),
    "pol_neg": ("05", "礼貌否定", "くないです/くありません", "じゃないです/ではないです/じゃありません/ではありません"),
    "pol_past": ("04", "礼貌过去", "かったです", "でした"),
    "pol_past_neg": ("05", "礼貌过去否定", "くなかったです/くありませんでした", "じゃなかったです/ではなかったです/じゃありませんでした/ではありませんでした"),
    "join": ("06", "肯定连接·て形", "くて", "で"),
    "join_neg": ("06", "否定连接·て形", "くなくて", "じゃなくて/ではなくて"),
    "before": ("07", "名词前·基本", "い", "な", "の"),
    "adv": ("08", "修饰动作", "く", "に", "-"),
    "ba": ("09", "条件·假定形（保留ば）", "ければ", "ならば/であれば"),
    "ba_neg": ("09", "否定条件·なければ", "くなければ", "じゃなければ/ではなければ"),
    "tara": ("10", "条件·たら", "かったら", "だったら"),
    "tara_neg": ("10", "否定条件·たら", "くなかったら", "じゃなかったら/ではなかったら"),
    "nara": ("11", "条件·なら", "いなら", "なら"),
    "nara_neg": ("11", "否定条件·なら", "くないなら", "じゃないなら/ではないなら"),
    "to": ("11", "条件·と", "いと", "だと"),
    "to_neg": ("11", "否定条件·と", "くないと", "じゃないと/ではないと"),
    "temo": ("12", "让步·くても／でも", "くても", "でも"),
    "temo_neg": ("12", "否定让步·ても系列", "くなくても", "じゃなくても/ではなくても"),
    "darou": ("13", "推量·だろう", "いだろう", "だろう"),
    "deshou": ("13", "推量·でしょう", "いでしょう", "でしょう"),
    "naru": ("14", "变得·なる", "くなる", "になる"),
    "suru": ("14", "使成·する", "くする", "にする", "-"),
    "sugiru": ("15", "程度·すぎる", "すぎる", "すぎる", "-"),
    "look": ("16", "样态·そうだ", "そうだ", "そうだ", "-"),
    "report": ("16", "传闻·そうだ", "いそうだ", "だそうだ"),
    "you": ("17", "推断·ようだ", "いようだ", "なようだ", "のようだ"),
    "rashii": ("17", "推断·らしい", "いらしい", "らしい"),
    "kamo": ("17", "可能·かもしれない", "いかもしれない", "かもしれない"),
    "node": ("18", "原因·ので", "いので", "なので"),
    "kara": ("18", "原因·から", "いから", "だから"),
    "noni": ("18", "转折·のに", "いのに", "なのに"),
    "ndesu": ("18", "说明·んです", "いんです", "なんです"),
    "formal": ("19", "书面肯定·である", "-", "である"),
}
LABELS = {"base": "词条", **{k: v[1] for k, v in RULES.items()}}
SOURCES = {"auto": "自动对照", **LABELS}
_WORDS = {
    "i": """
        広い/ひろい 新しい/あたらしい 古い/ふるい 高い/たかい 低い/ひくい 長い/ながい 短い/みじかい 重い/おもい
        軽い/かるい 暑い/あつい 寒い/さむい 熱い/あつい 冷たい/つめたい 涼しい/すずしい 早い/はやい 速い/はやい
        遅い/おそい 楽しい/たのしい 難しい/むずかしい おいしい/おいしい いい/いい 危ない/あぶない かわいい/かわいい 厚い/あつい
    """,
    "na": """
        元気/げんき 安全/あんぜん 危険/きけん 必要/ひつよう 大切/たいせつ 簡単/かんたん 静か/しずか 好き/すき
        嫌い/きらい 便利/べんり 不便/ふべん きれい/きれい 有名/ゆうめい 大好き/だいすき 変/へん 苦手/にがて
        派手/はで 立派/りっぱ 正直/しょうじき 上手/じょうず 幸せ/しあわせ 得意/とくい 自由/じゆう 下手/へた
    """,
    "n": """
        学校/がっこう 大学/だいがく 学生/がくせい 先生/せんせい 友達/ともだち 家族/かぞく 子供/こども 母/はは
        父/ちち 兄/あに 弟/おとうと 会社/かいしゃ 駅/えき 電車/でんしゃ 車/くるま 部屋/へや
        新聞/しんぶん 医者/いしゃ 雨/あめ 雪/ゆき 公園/こうえん 図書館/としょかん 店員/てんいん 医師/いし
    """,
}
DUAL = frozenset("元気 安全 危険 幸せ 得意 自由".split())
# Written alternates share the same sound and blank boundaries. Never replace a
# substring globally or treat another word with the same reading as a spelling.
ALTERNATE_STEMS = {"きれい": "綺麗", "かわいい": "可愛", "おいしい": "美味し", "子供": "子ども"}
# These constructions need a suitable sense. Absence means no standalone question.
_LIMIT = {
    "adv": "高い 低い 広い 長い 短い 重い 軽い 早い 速い 遅い 楽しい おいしい かわいい いい 元気 安全 大切 簡単 静か きれい 派手 立派 正直 上手 自由 下手",
    "naru": ("高い 低い 広い 長い 短い 新しい 古い 重い 軽い 暑い 熱い 厚い 寒い 冷たい 涼しい 早い 速い 遅い 楽しい 難しい おいしい かわいい 危ない いい "
             "元気 安全 危険 必要 簡単 静か 好き 嫌い 便利 不便 きれい 有名 上手 下手 幸せ 学生 先生 医者 店員 医師 友達"),
    "suru": "高い 低い 広い 長い 短い 新しい 軽い 熱い 厚い 冷たい 涼しい 早い 速い 遅い 楽しい おいしい かわいい いい 安全 簡単 静か 便利 きれい 派手 幸せ",
    "look": ("高い 低い 広い 長い 短い 新しい 古い 重い 軽い 暑い 熱い 厚い 寒い 冷たい 涼しい 早い 速い 遅い 楽しい 難しい おいしい 危ない いい "
             "元気 安全 危険 簡単 静か 便利 不便 きれい 上手 下手 幸せ"),
    "sugiru": "高い 低い 広い 長い 短い 新しい 古い 重い 軽い 暑い 熱い 厚い 寒い 冷たい 涼しい 早い 速い 遅い 楽しい 難しい おいしい かわいい 危ない 簡単 静か 便利 不便 きれい 有名 派手 正直",
}
LIMIT = {k: frozenset(v.split()) for k, v in _LIMIT.items()}


@dataclass(frozen=True)
class Term:
    word: str
    kana: str
    group: str

    @property
    def family(self):
        return "いい" if self.word == "いい" else self.group


TERMS = tuple(Term(*pair.split("/"), group) for group, entries in _WORDS.items() for pair in entries.split())
# A witness informs grading even when it isn't in the practice selection.
WITNESSES = (Term("石", "いし", "n"),)


def bind(lessons):
    available = {(w["title"], w["reading"]) for w in lessons
                 if not w.get("dictionary_only") and w.get("instruction_status") == "ready"}
    return tuple(t for t in TERMS if (t.word, t.kana) in available)


def endings(group, key):
    if key == "base":
        return "い" if group == "i" else ""
    rule = RULES[key]
    return rule[2] if group == "i" else rule[3] if group == "na" else rule[-1]


def targets(groups):
    return {k: label for k, label in LABELS.items() if any(endings(g, k) != "-" for g in groups)}


@lru_cache(maxsize=4096)
def variants(t, key):
    pattern = endings(t.group, key)
    if pattern == "-" or (key in LIMIT and t.word not in LIMIT[key]):
        return ()
    if t.word == "いい":
        # The stem alternates. Never freeze the first い or imply a single reading of 良い.
        answers = []
        for s in pattern.split("/"):
            if s.startswith("い"):
                answers.append(Form("", "", "い" + s, "", "い" + s))
            y = "よさ" if key == "look" else "よ"
            answers.extend((Form("", "", y + s, "", y + s),
                            Form("", "", y + s, "", "良" + y[1:] + s, "汉字写法")))
        return tuple(answers)
    stem, sound = (t.word[:-1], t.kana[:-1]) if t.group == "i" else (t.word, t.kana)
    return tuple(Form(stem, sound, s, "", stem + s) for s in pattern.split("/"))

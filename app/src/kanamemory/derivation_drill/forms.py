"""Derive only reviewed combinations. The installed sense gates play, never grading."""
from dataclasses import dataclass

from ..predicate_drill.forms import TERMS, WITNESSES, Term, variants
from ..verb_drill.forms import Form, Verb, inflect
from ..verb_drill.lexicon import paradigms

TOPICS = {
    "sa": "程度 · さ", "mi": "特质 · み",
    "noun": "连用形名词", "kata": "方法 · 方",
    "maru": "自变 · まる", "meru": "使变 · める",
    "garu": "表现 · がる", "rashii": "典型 · らしい",
    "ppoi": "倾向 · っぽい", "teki": "性质 · 的",
    "sei": "属性 · 性", "zurai": "吃力 · づらい",
    "easy": "容易 · やすい", "hard": "困难 · にくい",
    "ease": "容易程度 · やすさ", "difficulty": "困难程度 · にくさ",
}

# み, まる and める are not freely productive. The lexical lists are deliberately
# independent of さ. Only the height sense of 高い licenses 高み.
_SA = """高い 低い 長い 短い 重い 軽い 広い 狭い 大きい 小さい 深い 厚い 薄い 強い 弱い 早い 速い 遅い
暑い 熱い 寒い 暖かい 温かい 冷たい 甘い 辛い 優しい 易しい 楽しい 忙しい おいしい 美しい 明るい 暗い
難しい 正しい 面白い いい かわいい 白い 赤い 青い 黒い 丸い 固い 硬い 堅い きれい 静か 便利 不便
自由 重要 大切 簡単 正確 新しい 若い 悪い 多い 少ない 痛い 怖い"""
_CHANGE = "強い 弱い 深い 広い 狭い 早い 速い 丸い"
_ADJECTIVES = {
    "sa": (_SA, "さ"),
    "mi": ("強い 弱い 深い 高い 重い 厚い 甘い 辛い 赤い 青い 丸い 暖かい 温かい", "み"),
    "maru": (_CHANGE, "まる"),
    "meru": (_CHANGE, "める"),
    "garu": ("暑い 寒い 熱い 痛い 怖い 欲しい 恥ずかしい うれしい 嫌", "がる"),
    "ppoi": ("白い 黒い 赤い 青い", "っぽい"),
    "sei": ("安全 必要 危険 重要 正確", "性"),
}
_EASE = """読む 書く 描く 話す 聞く 見る 食べる 飲む 使う 持つ 歩く 走る 着る 切る 取る 撮る 選ぶ 覚える
言う 置く 起きる 寝る 乗る 降りる 入る 出る 開ける 閉める 締める 借りる 返す 教える 作る 送る 贈る 忘れる 効く 生きる
分かる 来る 行く 止める する 勉強する 練習する 説明する 質問する 操作する 利用する 理解する"""
_VERBS = {
    "noun": ("読む 遊ぶ 休む 考える 学ぶ 教える 帰る 笑う 眠る 始まる 終わる 集まる 悩む", ""),
    "kata": ("""読む 書く 描く 話す 聞く 見る 食べる 飲む 使う 作る 歩く 走る 持つ 着る 切る 取る 撮る 選ぶ
覚える 言う 置く 乗る 降りる 入る 出る 開ける 閉める 締める 返す 教える 送る 贈る 止める する 行く 生きる
勉強する 練習する 予約する 説明する 質問する 連絡する 注文する 運動する 操作する 確認する""", "方"),
    "easy": (_EASE, "やすい"),
    "hard": (_EASE, "にくい"),
    "zurai": ("読む 書く 描く 言う 話す 聞く 見る 歩く 飲む 食べる 使う 持つ 着る 切る 頼む 断る 来る 行く 生きる 質問する", "づらい"),
    "ease": ("読む 書く 描く 分かる 使う 見る 聞く 持つ 食べる 飲む 歩く 着る 切る 操作する", "やすさ"),
    "difficulty": ("読む 書く 描く 分かる 使う 見る 聞く 持つ 食べる 飲む 歩く 着る 切る 操作する", "にくさ"),
    "ppoi": ("忘れる 怒る", "っぽい"),
}
_NOUNS = {
    "rashii": ("子供 自分 学生 先生 春 秋 冬 日本人 大人", "らしい"),
    "ppoi": ("子供 大人 男 女", "っぽい"),
    "teki": ("社会 文化 歴史 世界 経済 教育 技術 効果 計画", "的"),
}
# Extend the shared inventory only where a reviewed noun is absent there.
_EXTRA = "自分/じぶん 春/はる 秋/あき 冬/ふゆ 大人/おとな 男/おとこ 女/おんな 社会/しゃかい 文化/ぶんか 歴史/れきし 世界/せかい 経済/けいざい 教育/きょういく 技術/ぎじゅつ 効果/こうか 計画/けいかく"


@dataclass(frozen=True, slots=True)
class Pair:
    item: Verb | Term
    topic: str
    path: tuple[Form, ...]


def _append(word, kana, suffix):
    sound = {"性": "せい", "的": "てき", "方": "かた"}.get(suffix, suffix)
    return Form(word, kana, "", sound, word + suffix)


def _from_term(t, topic, suffix):
    if t.word == "いい":
        for base in variants(t, "base"):
            yield Pair(t, topic, (base, _append("良", "よ", "さ")))
        return
    base = variants(t, "base")[0]
    yield Pair(t, topic, (base, _append(base.fixed, base.sound, suffix)))


def _from_verb(v, topic, suffix):
    base = inflect(v, "base")
    stem = inflect(v, "masu")
    word, kana = stem.written[:-2], stem.kana[:-2]
    middle = ()
    if topic == "kata" and v.kind == "suru":
        link = "" if v.word == "する" else "の"
        word, kana = v.word[:-2] + link + "仕", v.kana[:-2] + link + "し"
    elif topic in ("ease", "difficulty"):
        middle = (_append(word, kana, suffix[:-1] + "い"),)
    return Pair(v, topic, (base, *middle, _append(word, kana, suffix)))


def pairs():
    # Use the taught 辛い (からい, taste), not the homograph つらい.
    terms = {t.word: t for t in TERMS}
    for t in WITNESSES:
        terms.setdefault(t.word, t)
    for part in _EXTRA.split():
        t = Term(*part.split("/"), "n")
        terms.setdefault(t.word, t)
    for table in (_ADJECTIVES, _NOUNS):
        for topic, (words, suffix) in table.items():
            for name in words.split():
                yield from _from_term(terms[name], topic, suffix)
    verbs = (*paradigms(), Verb("描く", "かく", "godan"))
    for topic, (words, suffix) in _VERBS.items():
        allowed = set(words.split())
        for v in verbs:
            if v.word in allowed:
                yield _from_verb(v, topic, suffix)

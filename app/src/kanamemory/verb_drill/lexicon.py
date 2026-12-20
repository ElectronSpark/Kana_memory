"""Small reviewed paradigms, joined to the installed lessons by spelling AND reading."""
from functools import lru_cache

from .forms import Verb

# The part before the slash is a complete dictionary form, never a phrase.
# Excluded compound classes (e.g. 愛する, 信ずる) must not inherit a suffix rule.
_GROUPS = {
    "godan": """
        読む/よむ 飲む/のむ 休む/やすむ 頼む/たのむ 住む/すむ 包む/つつむ
        呼ぶ/よぶ 飛ぶ/とぶ 遊ぶ/あそぶ 運ぶ/はこぶ 選ぶ/えらぶ 学ぶ/まなぶ 死ぬ/しぬ
        書く/かく 聞く/きく 歩く/あるく 置く/おく 働く/はたらく 着く/つく
        泣く/なく 咲く/さく 焼く/やく 届く/とどく 磨く/みがく 動く/うごく
        泳ぐ/およぐ 急ぐ/いそぐ 脱ぐ/ぬぐ 騒ぐ/さわぐ
        話す/はなす 出す/だす 貸す/かす 返す/かえす 起こす/おこす 消す/けす 探す/さがす 渡す/わたす
        買う/かう 使う/つかう 言う/いう 会う/あう 合う/あう 歌う/うたう
        習う/ならう 洗う/あらう 思う/おもう 払う/はらう 笑う/わらう
        待つ/まつ 持つ/もつ 立つ/たつ 勝つ/かつ 打つ/うつ 育つ/そだつ
        帰る/かえる 入る/はいる 走る/はしる 切る/きる 知る/しる
        取る/とる 撮る/とる 乗る/のる 座る/すわる 作る/つくる 売る/うる
        始まる/はじまる 終わる/おわる 分かる/わかる 降る/ふる 戻る/もどる
        曲がる/まがる 送る/おくる もらう/もらう やる/やる なる/なる
    """,
    "ichidan": """
        食べる/たべる 見る/みる 寝る/ねる 起きる/おきる 着る/きる 降りる/おりる
        借りる/かりる 教える/おしえる 入れる/いれる 出る/でる 消える/きえる
        始める/はじめる 続ける/つづける 覚える/おぼえる 忘れる/わすれる
        考える/かんがえる 見える/みえる 浴びる/あびる 決める/きめる
        調べる/しらべる 落ちる/おちる 生きる/いきる
        信じる/しんじる 建てる/たてる 助ける/たすける 負ける/まける
        分かれる/わかれる 育てる/そだてる 見せる/みせる 答える/こたえる
        変える/かえる あげる/あげる いる/いる できる/できる くれる/くれる
    """,
    "iku": "行く/いく",
    "aru": "ある/ある",
    "kuru": "来る/くる",
    "suru": "する/する 勉強する/べんきょうする 旅行する/りょこうする 練習する/れんしゅうする "
            "運動する/うんどうする 料理する/りょうりする 電話する/でんわする",
}

# A single kanji often names several verbs (e.g. 開, 上, 見, 食).
# A missing competing lesson is not proof of uniqueness.
HEADS = frozenset("読 飲 泳 急 歩 休 待 貸 返 話 飛 遊 呼 磨 習 歌 洗 笑 座 勉強 旅行 練習 運動 料理 電話".split())

# Competitors only, never extra drills. Include lexical verbs identical to a
# potential/causative form, even if that sense is absent from this installation.
def ambiguity_witnesses():
    for kind, pairs in (
        ("ichidan", "焼ける/やける 休める/やすめる 立てる/たてる 着ける/つける 切れる/きれる "
         "取れる/とれる 届ける/とどける 遅れる/おくれる 疲れる/つかれる 合わせる/あわせる "
         "現れる/あらわれる 暮れる/くれる 別れる/わかれる"),
        ("godan", "動かす/うごかす 練る/ねる 飼う/かう 付く/つく 効く/きく 建つ/たつ 鳴る/なる"),
    ):
        for pair in pairs.split():
            yield Verb(*pair.split("/"), kind)

# Without a sentence these senses don't give a reliable agent or interpretation.
# They still participate in collision checks even if excluded from practice.
_CONTEXTUAL = frozenset("ある できる 分かる 見える 降る 始まる 消える 落ちる 咲く 届く 合う 育つ なる 分かれる".split())
_VOICE = frozenset(("passive", "causative", "causative_passive"))


def suitable(v, target, *, legacy=False):
    if not legacy and target == "imperative" and v.word in {"知る", "死ぬ"}:
        return False
    if target in _VOICE or target in {"potential", "imperative", "prohibition"}:
        if v.word in _CONTEXTUAL:
            return False
        if target in _VOICE and v.word in {"いる", "くれる", "死ぬ", "知る", "もらう"}:
            return False
        if target == "potential" and v.word in {"くれる", "知る", "死ぬ"}:
            return False
    return True


def paradigms():
    for kind, entries in _GROUPS.items():
        for pair in entries.split():
            yield Verb(*pair.split("/"), kind)


def bind(lessons):
    available = {(item["title"], item["reading"]) for item in lessons
                 if item.get("instruction_status") == "ready" and not item.get("dictionary_only")}
    for v in paradigms():
        key = v.word, v.kana
        if v.kind == "suru" and v.word != "する":
            key = v.word[:-2], v.kana[:-2]
        if key in available:
            yield v


@lru_cache(maxsize=1)
def installed():
    from .._vocabulary_catalog import WORD_LESSONS
    return tuple(bind(WORD_LESSONS))

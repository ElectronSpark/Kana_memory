"""Reviewed paradigms, joined to the installed lessons by spelling AND reading."""
from functools import lru_cache

from ..content_caches import content_cache
from .forms import Verb, ready_words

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

# Only bound title/reading pairs are playable. Include optional lessons in collision checks.
_MORE = {
    "godan": """
        誘う/さそう 叫ぶ/さけぶ 黙る/だまる 戻す/もどす 押す/おす
        放つ/はなつ 外す/はずす 貼る/はる 囲む/かこむ 積む/つむ
        結ぶ/むすぶ 冷やす/ひやす 預かる/あずかる 配る/くばる 落とす/おとす
        楽しむ/たのしむ 守る/まもる 救う/すくう 倒す/たおす 戦う/たたかう
        狙う/ねらう 壊す/こわす 扱う/あつかう 流す/ながす 向かう/むかう
        上る/のぼる 進む/すすむ 通る/とおる 組む/くむ 回す/まわす
        握る/にぎる 動かす/うごかす 下る/くだる 通う/かよう 回る/まわる
        飾る/かざる 断る/ことわる 謝る/あやまる 試す/ためす 移す/うつす
        語る/かたる 争う/あらそう 保つ/たもつ 願う/ねがう 絞る/しぼる
        破る/やぶる 刈る/かる 操る/あやつる 望む/のぞむ 隠す/かくす
        並ぶ/ならぶ 履く/はく 暮らす/くらす 直す/なおす 触る/さわる
        描く/えがく 手伝う/てつだう 行う/おこなう 引く/ひく 拾う/ひろう
        塗る/ぬる 弾く/ひく 飼う/かう 割る/わる 治す/なおす
        渡る/わたる 眠る/ねむる 吹く/ふく 許す/ゆるす 残す/のこす
        示す/しめす 贈る/おくる 追う/おう 止まる/とまる 開く/あく
        閉まる/しまる 決まる/きまる 残る/のこる 済む/すむ 怒る/おこる
        集まる/あつまる 建つ/たつ 下がる/さがる 余る/あまる 減る/へる
        上がる/あがる 違う/ちがう 悩む/なやむ 効く/きく 喜ぶ/よろこぶ
        起こる/おこる 伝わる/つたわる 変わる/かわる 限る/かぎる 混む/こむ
        治る/なおる 迷う/まよう 代わる/かわる 乾く/かわく 困る/こまる
        驚く/おどろく 鳴る/なる 付く/つく 続く/つづく 要る/いる
        空く/あく
        滑る/すべる 蹴る/ける 焦る/あせる 目立つ/めだつ 転ぶ/ころぶ 防ぐ/ふせぐ
    """,
    "ichidan": """
        開ける/あける 閉める/しめる 出かける/でかける 確かめる/たしかめる 訪ねる/たずねる
        連れる/つれる 乗せる/のせる 広げる/ひろげる 重ねる/かさねる 埋める/うめる
        止める/とめる 止める/やめる 煮る/にる 閉じる/とじる 任せる/まかせる
        迎える/むかえる 見つめる/みつめる 耐える/たえる 逃げる/にげる 合わせる/あわせる
        立てる/たてる 抱える/かかえる 下げる/さげる 当てる/あてる 見つける/みつける
        数える/かぞえる 加える/くわえる 預ける/あずける 別れる/わかれる 受ける/うける
        伝える/つたえる 集める/あつめる 告げる/つげる 早める/はやめる 片づける/かたづける
        諦める/あきらめる 届ける/とどける 褒める/ほめる 捨てる/すてる 並べる/ならべる
        締める/しめる 投げる/なげる 比べる/くらべる 分ける/わける 離れる/はなれる
        努める/つとめる 控える/ひかえる 終える/おえる 遅れる/おくれる 疲れる/つかれる
        外れる/はずれる 燃える/もえる 聞こえる/きこえる 倒れる/たおれる 現れる/あらわれる
        暮れる/くれる 壊れる/こわれる 過ぎる/すぎる 増える/ふえる 慣れる/なれる
        生まれる/うまれる 似る/にる 感じる/かんじる 足りる/たりる 間違える/まちがえる
        生える/はえる 晴れる/はれる 延びる/のびる 焼ける/やける 割れる/われる
        飽きる/あきる 着せる/きせる
    """,
    "suru": """
        質問する/しつもんする 説明する/せつめいする 約束する/やくそくする 計画する/けいかくする 連絡する/れんらくする
        注文する/ちゅうもんする 理解する/りかいする 参加する/さんかする 利用する/りようする 確認する/かくにんする
        調査する/ちょうさする 研究する/けんきゅうする 協力する/きょうりょくする 比較する/ひかくする 選択する/せんたくする
        予約する/よやくする 相談する/そうだんする 変更する/へんこうする 準備する/じゅんびする 用意する/よういする
        出発する/しゅっぱつする 食事する/しょくじする 散歩する/さんぽする 観光する/かんこうする 外出する/がいしゅつする
        移動する/いどうする 掃除する/そうじする 洗濯する/せんたくする 入場する/にゅうじょうする 返事する/へんじする
        応募する/おうぼする 操作する/そうさする 印刷する/いんさつする 保存する/ほぞんする 記録する/きろくする
        署名する/しょめいする 反対する/はんたいする 修理する/しゅうりする 発表する/はっぴょうする 案内する/あんないする
        報告する/ほうこくする 注意する/ちゅういする 紹介する/しょうかいする 挨拶する/あいさつする 賛成する/さんせいする
        会話する/かいわする 返信する/へんしんする 開発する/かいはつする 管理する/かんりする 交流する/こうりゅうする
        訪問する/ほうもんする 運転する/うんてんする 回答する/かいとうする 検査する/けんさする 交換する/こうかんする
        購入する/こうにゅうする 使用する/しようする 実験する/じっけんする 受験する/じゅけんする 修正する/しゅうせいする
        提案する/ていあんする 応援する/おうえんする 学習する/がくしゅうする 帰国する/きこくする
        欠席する/けっせきする 到着する/とうちゃくする
    """,
}

# A single kanji often names several verbs (e.g. 開, 上, 見, 食).
# A missing competing lesson is not proof of uniqueness.
HEADS = frozenset(("読 飲 泳 急 歩 休 待 貸 返 話 飛 遊 呼 磨 習 歌 洗 笑 座 勉強 旅行 練習 運動 料理 電話 "
                   "質問 説明 予約 連絡 準備 掃除 洗濯 参加 比較 運転 選択 相談 注文 修理 訪問 返信").split())

ALTERNATE_STEMS = {"片づける": "片付け", "出かける": "出掛け", "行う": "行な"}

# Other readings of the same bare spelling are not necessarily taught.
READINGS = (Verb("開く", "ひらく", "godan"), Verb("空く", "すく", "godan"),
            Verb("描く", "かく", "godan"), Verb("弾く", "はじく", "godan"),
            Verb("埋める", "うずめる", "ichidan"), Verb("開ける", "ひらける", "ichidan"),
            Verb("尋ねる", "たずねる", "ichidan"), Verb("辞める", "やめる", "ichidan"),
            Verb("換える", "かえる", "ichidan"), Verb("張る", "はる", "godan"))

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
_AGENTIVE = _VOICE | {"vol", "potential", "imperative", "prohibition"}
_STATE = frozenset((
    "止まる 開く 閉まる 決まる 残る 済む 怒る 集まる 建つ 下がる 余る 減る 上がる 違う 悩む 効く 喜ぶ 起こる "
    "伝わる 変わる 限る 混む 治る 迷う 代わる 乾く 困る 驚く 鳴る 付く 続く 要る 空く 遅れる 疲れる 外れる 燃える "
    "聞こえる 倒れる 現れる 暮れる 壊れる 過ぎる 増える 慣れる 生まれる 似る 感じる 足りる 間違える 生える 晴れる 延びる 焼ける 割れる "
    "滑る 焦る 目立つ 転ぶ 飽きる"
).split())


def suitable(v, target, *, legacy=False, expanded=True):
    if expanded and v.word in _STATE and target in _AGENTIVE:
        return False
    if v.word in {"到着する", "欠席する"} and target in _VOICE:
        return False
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


def paradigms(*, expanded=True):
    for groups in ((_GROUPS, _MORE) if expanded else (_GROUPS,)):
        for kind, entries in groups.items():
            for pair in entries.split():
                yield Verb(*pair.split("/"), kind)


def bind(lessons):
    available = ready_words(lessons)
    for v in paradigms():
        key = v.word, v.kana
        if v.kind == "suru" and v.word != "する":
            key = v.word[:-2], v.kana[:-2]
        if key in available:
            yield v


@content_cache
@lru_cache(maxsize=1)
def installed():
    from .._vocabulary_catalog import WORD_LESSONS
    return tuple(bind(WORD_LESSONS))

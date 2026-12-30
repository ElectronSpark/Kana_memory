"""Reviewed compound boundaries, not rules for guessing the sound of a new word."""
from dataclasses import dataclass

from ..verb_drill.forms import Form, normalize, ready_words

TOPICS = {"rendaku": "连浊", "stop": "促音", "semi": "半浊", "both": "促音＋半浊",
          "steady": "保持原音", "variants": "一词多读"}

# Word, teaching split, component readings, readings in this word.
# Separate rows for different readings. A bare spelling need not have a defensible split.
_ROWS = {
    "rendaku": """
        入口 入り/口 いり/くち いり/ぐち
        出口 出/口 で/くち で/ぐち
        手紙 手/紙 て/かみ て/がみ
        花火 花/火 はな/ひ はな/び
        雨傘 雨/傘 あま/かさ あま/がさ
        折り紙 折り/紙 おり/かみ おり/がみ
        本棚 本/棚 ほん/たな ほん/だな
        上着 上/着 うわ/き うわ/ぎ
        友達 友/達 とも/たち とも/だち
        夕方 夕/方 ゆう/かた ゆう/がた
        明け方 明け/方 あけ/かた あけ/がた
        日頃 日/頃 ひ/ころ ひ/ごろ
        時々 時/時 とき/とき とき/どき
        様々 様/様 さま/さま さま/ざま
        旅立つ 旅/立つ たび/たつ たび/だつ
        番組 番/組 ばん/くみ ばん/ぐみ
        物語る 物/語る もの/かたる もの/がたる
        鼻血 鼻/血 はな/ち はな/ぢ
        三日月 三日/月 みか/つき みか/づき
    """,
    "stop": """
        学校 学/校 がく/こう がっ/こう
        日記 日/記 にち/き にっ/き
        日程 日/程 にち/てい にっ/てい
        結果 結/果 けつ/か けっ/か
        結婚 結/婚 けつ/こん けっ/こん
        結構 結/構 けつ/こう けっ/こう
        絶対 絶/対 ぜつ/たい ぜっ/たい
        絶好 絶/好 ぜつ/こう ぜっ/こう
        実際 実/際 じつ/さい じっ/さい
        雑誌 雑/誌 ざつ/し ざっ/し
        一生 一/生 いち/しょう いっ/しょう
        一緒 一/緒 いち/しょ いっ/しょ
        切手 切り/手 きり/て きっ/て
        引っ越す 引き/越す ひき/こす ひっ/こす
        引っ越し 引き/越し ひき/こし ひっ/こし
    """,
    "semi": """
        散歩 散/歩 さん/ほ さん/ぽ
        心配 心/配 しん/はい しん/ぱい
        先輩 先/輩 せん/はい せん/ぱい
        鉛筆 鉛/筆 えん/ひつ えん/ぴつ
    """,
    "both": """
        出発 出/発 しゅつ/はつ しゅっ/ぱつ
        発表 発/表 はつ/ひょう はっ/ぴょう
        失敗 失/敗 しつ/はい しっ/ぱい
        立派 立/派 りつ/は りっ/ぱ
        一杯 一/杯 いち/はい いっ/ぱい
        引っ張る 引き/張る ひき/はる ひっ/ぱる
    """,
    "steady": """
        学生 学/生 がく/せい がく/せい
        特別 特/別 とく/べつ とく/べつ
        目的 目/的 もく/てき もく/てき
        約束 約/束 やく/そく やく/そく
        作品 作/品 さく/ひん さく/ひん
        日常 日/常 にち/じょう にち/じょう
        仕方 仕/方 し/かた し/かた
        使い方 使い/方 つかい/かた つかい/かた
        味噌汁 味噌/汁 みそ/しる みそ/しる
        別々 別/別 べつ/べつ べつ/べつ
        少々 少/少 しょう/しょう しょう/しょう
        弱気 弱/気 よわ/き よわ/き
    """,
    "variants": """
        年々 年/年 ねん/ねん ねん/ねん
        年々 年/年 とし/とし とし/どし
        毎年 毎/年 まい/ねん まい/ねん
        毎年 毎/年 まい/とし まい/とし
        毎月 毎/月 まい/げつ まい/げつ
        毎月 毎/月 まい/つき まい/つき
        夕飯 夕/飯 ゆう/はん ゆう/はん
        夕飯 夕/飯 ゆう/めし ゆう/めし
        台所 台/所 だい/ところ だい/どころ
        台所 台/所 だい/ところ だい/どこ
        格好 格/好 かく/こう かっ/こう
        格好 格/好 かく/こう かっ/こ
    """,
}
# No invented intermediate readings for variants learned as whole words.
_WHOLE = {"日本": ("にほん", "にっぽん"), "日本人": ("にほんじん", "にっぽんじん"),
          "日本語": ("にほんご", "にっぽんご")}


@dataclass(frozen=True, slots=True)
class Reading:
    item: str
    topic: str
    parts: tuple[str, ...]
    before: tuple[str, ...]
    after: tuple[str, ...]

    @property
    def kana(self):
        return "".join(self.after)

    def cue(self, direction):
        if direction == "read":
            return Form("", "", "", "", self.item)
        if direction == "join":
            return Form("", "", "＋".join(self.before), "", "＋".join(self.parts))
        return Form("", "", self.kana, "", self.item)

    def changes(self):
        return tuple(i for i, (a, b) in enumerate(zip(self.before, self.after)) if a != b)


def readings():
    for topic, block in _ROWS.items():
        for line in block.strip().splitlines():
            word, parts, before, after = line.split()
            yield Reading(word, topic, tuple(parts.split("/")), tuple(before.split("/")), tuple(after.split("/")))
    for word, values in _WHOLE.items():
        for kana in values:
            yield Reading(word, "variants", (), (), (kana,))


def bind(words, pronunciation):
    """Enable by an exact installed title/reading, or by a reviewed pronunciation lesson example."""
    ready = {(w, normalize(k)) for w, k in ready_words(words)}
    lessons = {p["id"]: p for p in pronunciation}
    templates = lessons.get("pronunciation:rendaku", {}).get("question_templates", {})
    examples = {(q["prompt"], q["answer"]) for group in templates.values() for q in group
                if q.get("prompt") in ("花火", "手紙", "雨傘", "折り紙") and isinstance(q.get("answer"), str)}
    # The spelling lesson cites these as kana in the rule, without a word card.
    rule = lessons.get("pronunciation:yotsugana", {}).get("instruction", {}).get("rule", "")
    for entry in readings():
        key = entry.item, entry.kana
        if key in ready or key in examples:
            yield entry.item
        elif entry.item in ("鼻血", "三日月") and entry.kana in rule:
            yield entry.item

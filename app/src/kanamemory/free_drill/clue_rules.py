"""Choose explanations from known rule IDs, never by parsing the learner's answer."""
from ..verb_drill.forms import Verb
from . import clue_cards as c, clue_patterns as p, extensions
from .clue_cards import Clue
from .curriculum import SOUNDS

COMMAND = Clue("一个换段，一个只加な", "五段命令形换到え段。禁止形保留辞书形，在最外面加な。",
               ("よ|む| → よ|め|/yom|u| → yom|e|", "よむ → よむ|な|"), "禁止的な和否定的ない不同。")
E_ROW = Clue("同一格能接出三种形式", "五段换到え段，接ば表示条件，接る表示可能，停在这里则可表示命令。",
             ("よ|む| → よ|め|/yom|u| → yom|e|", "よめ|ば| ／ よめ|る|"))
VOL = Clue("普通和礼貌意向从哪里分开？", "普通意向五段取お段再加う，一段去る接よう。礼貌意向从ます前出发。",
           ("よ|む| → よ|も|う/yom|u| → yom|o|u", "よみ|ます| → よみ|ましょう|"))
STEM = Clue("为什么常从ます形出发？", "去掉ます能看见一段可重复使用的部分，叫连用形。换后面的接法，前面可以保持不变。",
            ("よみ|ます| → よみ|たい|", "よみ|ます| → よみ|かた|"), "て形和た形还要检查音便，不能直接接在这个形式后。")
SPECIAL = {
    "aru": Clue("ある的否定到哪里去了？", "普通否定换成整个词ない。接着按ない的方式变过去。礼貌否定另有ありません。",
                ("|ある| → |ない|", "な|い| → な|かった|")),
    "kureru": Clue("去る后还要加ろ吗？", "くれる的命令形到くれ就结束了。对照普通一段命令形，差别只在最后。",
                   ("み|る| → み|ろ|", "くれ|る| → |くれ|")),
    "kuru": Clue("同一个来，读音藏在哪里？", "来る的汉字没有换，读音会换。先听后缀，再选く、き或こ。",
                 ("|く|る → |き|ます", "|く|る → |こ|ない", "|く|る → |く|れば"),
                 "来られる读こられる。命令形来い读こい。"),
    "suru": Clue("只看する这一块", "复合词前半保留。常用接续能听见し，但可能、被动和使役要分开记。",
                 ("れんしゅう|する| → れんしゅう|し|ます", "|する| → |できる|", "|する| → |さ|れる ／ |さ|せる"),
                 "命令形既有しろ也有书面的せよ。"),
    "exception": Clue("先看特殊发生在哪一步", "問う保留う。愛する有两种普通否定。信ずる和信じる能得到同一个礼貌形。",
                      ("と|う| → と|うて| ／ と|うた|", "あい|さ|ない ／ あい|し|ない", "しん|ずる| ／ しん|じる| → しん|じます|")),
    "honorific": c.HONOR, "iku": c.SOUND["iku"],
}
CONNECT = {
    "stem": STEM, "mashou": VOL, "nakereba": c.NEG, "tara": c.PAST, "tari": c.PAST,
    "naide": Clue("で接在什么后面？", "ないで保留整个ない，なくて则把い换成くて。先认清要保留的是哪一块。",
                  ("ない → ない|で|", "な|い| → な|くて|"), "两种形式用法有别，不能随意互换。"),
}
ASPECT = Clue("接上第二个动词之后", "前面的て或で是接缝，后面才是继续变化的部分。先固定前半，再改最后一个词。",
              ("よんでい|る| → よんでい|た|", "かいてお|く| → かいてお|いた|"),
              "两个例子的后半分别是一段和五段，过去形也就不同。")
SOUND_DETAIL = {
    "う": Clue("这里还要换成わ吗？", "わ用在ない前。换成て或た时，和つ、る结尾一样，用小っ占一拍。",
               ("か|い| ＋ て → か|って|", "か|って| → か|った|"), "問う等少数词保留う。"),
    "る": Clue("る都能直接换成て吗？", "五段的り在这里变成小っ。一段去る就能接て或た。先辨别词类。",
               ("かえ|り| ＋ て → かえ|って|", "かえ|って| → かえ|った|", "み|る| → み|て| ／ み|た|")),
    "ぶ": Clue("び和み怎么都成了ん？", "ぶ和む同属拨音便。て、た在这里还要浊化成で、だ。",
               ("あそ|び| ＋ て → あそ|んで|", "あそ|んで| → あそ|んだ|"), "单听んで还不能倒推出是哪一个词尾。"),
    "ぬ": Clue("に也能变成ん吗？", "死ぬ的连用形是死に。在て、た前，和む、ぶ一样用んで、んだ。",
               ("し|に| ＋ て → し|んで|", "し|んで| → し|んだ|")),
}
IRREGULAR_TE = Clue("し和き是从哪里来的？", "对照します和来ます。去掉ます，保留し或き，再接て或た。",
                     ("|し|ます → |し|て ／ |し|た", "|き|ます → |き|て ／ |き|た"),
                     "来た读きた，来ない却读こない。只看汉字看不出差别。")


def verb(target, kind, end):
    if kind in ("suru", "kuru") and target in ("te", "ta"):
        return IRREGULAR_TE
    if kind in ("suru", "kuru") and target in ("vol", "ba"):
        return Clue("意向和条件各取哪个音？", "意向接よう时看し、こ。条件形对照すれば、くれば，保留原来的す、く。",
                    ("|す|る → |し|よう ／ |す|れば", "|く|る → |こ|よう ／ |く|れば"))
    if (kind == "iku" and target not in ("te", "ta")) or (kind == "aru" and target not in ("nai", "nakatta")):
        kind = "godan"
    if kind in SPECIAL:
        return SPECIAL[kind]
    if target in extensions.ASPECT:
        return ASPECT
    if target in extensions.DIRECT:
        return CONNECT["naide" if target == "nakute" else target]
    if target in ("te", "ta"):
        if kind == "ichidan":
            return Clue("这一组为什么没有音便？", "一段去る后直接接て或た，前面的音完整保留。",
                        ("たべ|る| → たべ|て|", "たべ|て| → たべ|た|"), "帰る是五段，不能照搬。")
        family = next((s for s in SOUNDS if end in s), kind)
        return SOUND_DETAIL.get(end, c.SOUND.get(family, c.TE))
    if target == "prohibition":
        return COMMAND
    if kind == "godan":
        if end == "う":
            return c.WA
        if end in ("つ", "す") and target in ("base", "masu", "nai", "masen", "mashita", "masendeshita"):
            return c.TA if end == "つ" else c.SA
    if target in ("causative", "causative_passive"):
        return c.CAUSE
    if target in ("potential", "passive"):
        return c.VOICE
    if target == "vol":
        return VOL
    if target in ("masen", "mashita", "masendeshita"):
        return c.POLITE
    if target == "nakatta":
        return c.NEG
    if kind == "ichidan" and target in ("imperative", "ba"):
        return Clue("同样去る，接什么？", "一段去る后，命令接ろ或书面的よ，条件则接れば。不要把条件里的れ单独当作命令。",
                    ("み|る| → み|ろ| ／ み|よ|", "み|る| → み|れば|"))
    if kind == "ichidan" or end == "る" and target in ("masu", "base", "nai"):
        return c.ICHIDAN
    return E_ROW if target in ("ba", "imperative") else c.row_shift(end)


def predicate(t, v):
    if v == "いい":
        return c.GOOD
    if t.startswith(("noun_", "adjective_")) or t == "formal":
        return p.FORMAL
    if t in ("look", "report"):
        return p.LOOK
    if t in ("node", "kara", "noni", "ndesu"):
        return p.BEFORE_NO
    if t in ("before", "you"):
        return p.NOMINAL
    if t == "adv" and v == "i":
        return c.GREETING
    if t in ("adv", "naru", "suru"):
        return p.LINK
    if t in ("join", "temo"):
        return p.JOIN
    if t in ("pol_neg", "pol_past_neg"):
        return p.POL_NEG
    if t in ("tara", "nara", "tara_neg", "nara_neg"):
        return p.IF
    if t in ("neg", "past_neg", "join_neg", "ba_neg", "temo_neg"):
        return c.NEG
    if t in ("darou", "deshou"):
        return p.GUESS
    if t in ("rashii", "kamo", "to", "to_neg"):
        return Clue("句末的だ要留下吗？", "对照名词和な形容词的普通肯定。接と时留下だ，接らしい或かもしれない时去掉だ。",
                    ("しずか|だ|と ／ しずか|らしい|", "がくせい|だ|と ／ がくせい|かもしれない|"),
                    "否定的ない和い形容词能直接接这些形式。")
    if t == "sugiru":
        return Clue("程度高到过了头", "把すぎる接在词干后。加完以后，最后的すぎる像一段动词一样变化。",
                    ("たか|い| → たか|すぎる|", "すぎ|る| → すぎ|た|"))
    if t == "ba":
        return Clue("哪一块能换成ければ？", "い形容词和否定的ない都能换最后的い。名词和な形容词另用ならば或であれば。",
                    ("たか|い| → たか|ければ|", "な|い| → な|ければ|"))
    return p.PREDICATE


def counter(unit):
    if unit in ("long", "animal", "cup"):
        base, stop, voiced = {"long": ("ほん", "ぽん", "ぼん"), "animal": ("ひき", "ぴき", "びき"),
                              "cup": ("はい", "ぱい", "ばい")}[unit]
        return Clue("听第二部分的开头", "用二作基准。数到一，促音后接半浊音。数到三，ん后接浊音。本、匹、杯都能这样对照。",
                    (f"に|{base}| → いっ|{stop}|", f"に|{base}| → さん|{voiced}|"),
                    "不能推广到分。三分读さんぷん。")
    if unit in ("date", "days"):
        return Clue("同一个日，日期还是时长？", "一号和一天要分开记。到了二日，日期和时长就又同读了。",
                    ("|ついたち| ／ |いちにち|", "ふつか ／ ふつか|かん|"), "表示两天时还可以加上間。")
    if unit in ("month", "months"):
        return Clue("月份和月数看哪个字？", "月份的月读がつ。数时长时，か月作为整体读かげつ。", ("し|がつ| ／ よん|かげつ|",))
    if unit in ("hour", "hours", "time", "years"):
        return Clue("先看四后面的单位", "四時和四年都从よ开始。区分时刻与时长，听末尾有没有間。",
                    ("よ|じ| → よじ|かん|", "よ|ねん| ／ よん|かげつ|"))
    if unit == "minute":
        return Clue("分前面没有小っ也读ぷん吗？", "一分的促音后用ぷん，三分的ん后也用ぷん。二分保留ふん。",
                    ("に|ふん| ／ さん|ぷん|", "い|っぷん| ／ は|っぷん|"), "八分还可读はちふん。")
    if unit in ("floor", "times"):
        return Clue("階和回都读かい吗？", "一階和一回都读いっかい。三階可以浊化，三回通常仍用清音。",
                    ("さん|がい| ／ さん|かい|",), "三階也可读さんかい，不能单靠读音反推汉字。")
    if unit == "age":
        return Clue("年龄的さい前要停一拍吗？", "一、八、十后有小っ。二十岁另有整词读法はたち。",
                    ("い|ち| → い|っさい|", "は|ち| → は|っさい|", "じゅ|っさい| ／ じ|っさい|"))
    if unit in ("people", "native"):
        return Clue("先找和语的数词", "把一つ和一人、二つ和二人放在一起，留意开头相同的部分。",
                    ("|ひと|つ ／ |ひと|り", "|ふた|つ ／ |ふた|り"), "二十歳的はたち也要整词记，不能按这两组类推。")
    if unit == "weeks":
        return Clue("小っ和小ゅ都要占一拍吗？", "っ自己占一拍，しゅ合起来才是一拍。先停住，再读しゅう。",
                    ("い|ち| → い|っしゅ|うかん", "は|ち| → は|っしゅ|うかん"))
    if unit in ("piece", "volume"):
        sound = {"piece": "こ", "volume": "さつ"}[unit]
        return Clue("接上单位，ち去哪了？", "数到一时，いち的末拍变成小っ。十也能这样读，对照八的两种读法。",
                    (f"い|ち| → い|っ{sound}|", f"は|ち|{sound} ／ は|っ{sound}|"))
    if unit in ("sheet", "machine"):
        return Clue("一后面一定有小っ吗？", "接枚和台时，いち的ち保留。对照一個的小っ。", ("い|ち|まい ／ い|ち|だい", "い|ち| → い|っこ|"))
    return Clue("先听百的开头", "百通常读ひゃく。三后变浊音，六和八出现促音，后面接半浊音。",
                ("に|ひゃく| ／ さん|びゃく|", "ろ|っぴゃく| ／ は|っぴゃく|"))


def lesson(g, item):
    t, v = g.target, g.variant
    if g.section == "verb":
        return verb(t, item.kind if v == "irregular" else v, item.kana[-1])
    if g.section in ("adjective", "noun"):
        return predicate(t, v)
    if g.section == "contraction":
        if t == "rough" and v in ("finish", "negative"):
            return p.SHRINK["rough_" + v]
        return p.SHRINK["double" if v == "triple" else v or t]
    if g.section == "auxiliary":
        tags = v.split(".")
        if "guess" in tags:
            return p.GUESS
        if "want" in tags:
            return c.WANT
        if "cause" in tags:
            return c.CAUSE
        if "can" in tags or "passive" in tags:
            return c.VOICE
        if isinstance(item, Verb):
            if "polite" in tags:
                return c.POLITE
            if "neg" in tags:
                return c.NEG
            return verb("ta", item.kind, item.kana[-1])
        if "neg" in tags:
            return p.POL_NEG if "polite" in tags else c.NEG
        return p.PREDICATE
    if g.section == "compound":
        return p.COMPOUND[t]
    if g.section == "number":
        return counter(v)
    if g.section == "derivation":
        family = {"mi": "sa", "hard": "easy", "zurai": "easy", "ease": "easy", "difficulty": "easy",
                  "meru": "maru", "ppoi": "rashii", "sei": "teki"}
        return p.DERIVE[family.get(t, t)]
    if g.section == "honorific":
        if t == "polite":
            return c.POLITE
        if t == "reru":
            return c.VOICE
        if t in ("naru", "suru"):
            return Clue("最后一个动词决定形式", "同一个连用形，后接になる表示尊敬，接する表示自谦。敬意的方向不同。",
                        ("およみ|になる| ／ およみ|する|", "およみ|になった| ／ およみ|した|"),
                        "只在适合这种构造的词上使用。")
        if t == "benefit":
            return Clue("谁给，谁接受？", "くださる从给予一方出发，いただく从接受一方出发。前面的て形不动。",
                        ("て|くださる| ／ て|いただく|",))
        return Clue("同样表示去，敬意朝哪里？", "いらっしゃる抬高动作主体。伺う表示向对方处去，参る是郑重地说己方去。",
                    ("いく → |いらっしゃる|", "いく → |うかがう| ／ |まいる|"), "先辨敬语类别，再在新动词上处理时态。")


# The existing guide already has a short check on every page. Attach only
# deeper contrasts here, using the same examples as the guided route.
GUIDES = {
    "ワ行活用": (c.WA, c.WA),
    "た行与さ行": (c.TA, c.SA),
    "て・た形": (c.ICHIDAN, c.TE, c.SOUND["iku"]),
    "口语缩约": (p.SHRINK["double"], c.JA, None),
    "いい与よい": (c.GOOD, c.GOOD),
    "敬语的ます形": (c.HONOR, c.HONOR),
    "问候语音变": (c.GREETING, c.GREETING),
    "动词分类": (None, STEM),
    "特殊动词": (SPECIAL["suru"], SPECIAL["kuru"]),
    "肯否与时态": (None, c.NEG),
    "谓语接续": (p.POL_NEG, p.BEFORE_NO),
    "条件与意向": (E_ROW, c.WA, None),
    "可能与语态": (None, None),
    "叠加与还原": (c.WANT, c.NEG),
}

"""Short rule cards. Highlight spans are authored, not inferred from romanized spelling."""
from os.path import commonprefix

from .. import ui_components as u
from ..romanization import romanize_kana
from ..verb_drill.ui import button, pinned, row_buttons

# title, two panels (principle, contrast rows, optional explanation, annotated contrast)
# Bars mark the focus. Historical kana are never sent to the speech service.
LESSONS = (
    ("五段换段", (
        ("先看词尾，再选段", "ま行换段，辅音 m 保留。否定取あ段，礼貌取い段。",
         ("よ|む|　→　よ|ま|ない/yom|u|　→　yom|a|nai", "よ|む|　→　よ|み|ます/yom|u|　→　yom|i|masu"),
         "去掉ます就得到这组连用形。", "よ|み|ます　→　よ|み|/yom|i|masu　→　yom|i|"),
        ("条件与意向", "条件取え段接ば，普通意向取お段接う。礼貌意向从ます形出发。",
         ("よ|む|　→　よ|め|ば/yom|u|　→　yom|e|ba", "よ|む|　→　よ|も|う/yom|u|　→　yom|o|u"),
         "礼貌意向用い段，随后接ましょう。", "よ|み|ます　→　よ|み|ましょう/yom|i|masu　→　yom|i|mashou"),
    )),
    ("ワ行活用", (
        ("う结尾，否定取わ", "五段的う结尾变成わ再接ない。不要直接换成あ。",
         ("か|う|　→　か|わ|ない/ka|u|　→　kaw|a|nai", "あ|う|　→　あ|わ|ない/a|u|　→　aw|a|nai"),
         "可借旧假名看出联系。下行只作历史对照，现代读写用右侧。", "買|は|ない　→　買|わ|ない"),
        ("其余各段怎么读", "现代按わ・い・う・え・お记。い、え、お前不用再拼 w。",
         ("か|い|ます　　か|え|ば/ka|i|masu　　ka|e|ba", "か|う|　→　か|お|う/ka|u|　→　ka|o|u"),
         "ワ行是活用分类。旧写法不等于现代要读 wi、we、wo，也不用造出一个 wu。",
         "買|ひ|ます　→　買|い|ます"),
    )),
    ("て・た形", (
        ("先分三组", "う・つ・る用促音，む・ぶ・ぬ用拨音并浊化。す接して。",
         ("まつ　→　ま|って|/matsu　→　ma|tte|", "よむ　→　よ|んで|/yomu　→　yo|nde|",
          "はなす　→　はな|して|/hanasu　→　hana|shite|"),
         "た形保留同样的音变。条件和列举分别再接ら、り。", "よ|んだ|ら　　よ|んだ|り/yo|nda|ra　　yo|nda|ri"),
        ("く・ぐ变成い", "く接いて，ぐ接いで。行く单独记，不能照搬書く。",
         ("かく　→　か|いて|/kaku　→　ka|ite|", "およぐ　→　およ|いで|/oyogu　→　oyo|ide|"),
         "行く用促音。另有問う保留う。", "い|って|　　と|うて|/i|tte|　　to|ute|"),
    )),
    ("た行与さ行", (
        ("つ、ち和た同一行", "罗马音拼法随发音改变。换段时认假名行，不能硬拼 ts 加元音。",
         ("ま|つ|　→　ま|ち|ます/mats|u|　→　mach|i|masu", "ま|つ|　→　ま|た|ない/mats|u|　→　mat|a|nai"),
         "条件同样取え段。", "ま|つ|　→　ま|て|ば/mats|u|　→　mat|e|ba"),
        ("す的い段是し", "写成 shi 时仍是さ行的い段。读音对照里只标元音。",
         ("はな|す|　→　はな|し|ます/hanas|u|　→　hanash|i|masu", "はな|す|　→　はな|さ|ない/hanas|u|　→　hanas|a|nai"),
         "する独立变化，不能套用普通す结尾动词。", "|し|ない　　|すれ|ば/|shi|nai　　|sure|ba"),
    )),
    ("口语缩约", (
        ("ている省去い", "先生成て形，再接いる。原来是で就保留浊音。",
         ("みて|い|る　→　み|てる|/mite|i|ru　→　mi|teru|", "よんで|い|る　→　よん|でる|/yonde|i|ru　→　yon|deru|"),
         "过去形也能省略这一个い。", "よんで|い|た　→　よん|でた|/yonde|i|ta　→　yon|deta|"),
        ("看清后面接什么", "てしまう缩成ちゃう，ておく缩成とく。不要把两个来源混在一起。",
         ("み|てしまう|　→　み|ちゃう|/mi|teshimau|　→　mi|chau|",
          "み|ておく|　→　み|とく|/mi|teoku|　→　mi|toku|"),
         "接在で后时对应じゃう和どく。", "よん|じゃう|　　よん|どく|/yon|jau|　　yon|doku|"),
    )),
    ("いい与よい", (
        ("先找よい的词干", "现代常用いい。变为否定和过去时，从よい去掉い开始。",
         ("いい　→　|よ|くない/ii　→　|yo|kunai", "いい　→　|よ|かった/ii　→　|yo|katta"),
         "还原时两种原形都成立。", "|よ|かった　→　|いい|／|よい|/|yo|katta　→　|ii|／|yoi|"),
        ("接续仍用よ", "变化集中在后部，和高い的接法相同。",
         ("たか|くて|　　よ|くて|/taka|kute|　　yo|kute|", "たか|ければ|　　よ|ければ|/taka|kereba|　　yo|kereba|"),
         "过去否定再把ない换成なかった。", "よく|なかった|/yoku|nakatta|"),
    )),
    ("敬语的ます形", (
        ("四个词在ます前用い", "仅记这四个词，不能推广到所有る结尾的敬语。",
         ("くださ|い|ます　　なさ|い|ます/kudasa|i|masu　 nasa|i|masu",
          "おっしゃ|い|ます/ossha|i|masu", "いらっしゃ|い|ます/irassha|i|masu"),
         "普通五段る结尾在ます前用り。", "かえ|り|ます　　くださ|い|ます/kaer|i|masu　 kudasa|i|masu"),
        ("否定和过去回到ら、った", "不要把ます前的い带到其他形式。",
         ("なさ|ら|ない/nasar|a|nai", "なさ|った|/nasa|tta|"),
         "て形也出现促音。", "おっしゃ|って|/ossha|tte|"),
    )),
    ("问候语音变", (
        ("く变成长音", "这些固定礼貌说法里能看到ウ音便的痕迹。只作识别。",
         ("はや|く|　→　おは|よう|/haya|ku|　→　oha|you|", "ありがた|く|　→　ありが|とう|/arigata|ku|　→　ariga|tou|"),
         "旧写法帮助理解长音来源，不能据此改写普通副词。", "ありがた|う|　→　ありが|とう|"),
        ("普通活用仍用く", "固定说法整词记。形容词的常规否定、连接沿用普通规则。",
         ("はや|く|ない/haya|ku|nai", "ありがた|くて|/arigata|kute|"),
         "还有しゅう这样的固定音形，不要求自由造词。", "よろし|く|　→　よろ|しゅう|/yoroshi|ku|　→　yoro|shuu|"),
    )),
)


def marked(raw, size):
    parts = raw.strip().split("|")
    text = "".join(parts)
    label = u.label(text, size=size, bold=size > 16, text_role="study")
    spans = []
    pos = 0
    for i, token in enumerate(parts):
        if i % 2:
            spans.append(dict(start=pos, end=pos + len(token), quote=token))
        pos += len(token)
    label._example_highlights = spans
    return label


def contrast(a, b):
    first, last = map(romanize_kana, (a, b))
    cut = len(commonprefix((first, last)))
    return marked(first + " → " + last[:cut] + "|" + last[cut:] + "|", 16)


def menu(drill):
    controls = [button(title, lambda i=i: panel(drill, i)) for i, (title, _) in enumerate(LESSONS)]
    drill.screen("verb_options", *row_buttons(controls, 2), pinned(button("返回练习", drill.setup)),
                 title="规则讲解", subtitle="每组两页 · 点展开看例外")


def panel(drill, i, page=0, expanded=False):
    title, pages = LESSONS[i]
    heading, rule, rows, detail, example = pages[page]
    body = [u.label(heading, bold=True, size=22), u.label(rule, size=17)]

    def show(row):
        jp, _, ro = row.partition("/")
        body.append(marked(jp, 21))
        if ro:
            body.append(marked(ro, 16))

    for row in rows:
        show(row)
    audio = "。".join(row.split("/")[0].replace("|", "").replace("→", "。").replace("　", " ") for row in rows)
    body += [button("听读对照", lambda: drill.app.speak_text(audio)),
             button("收起补充" if expanded else "＋ 展开看规律与例外", lambda: panel(drill, i, page, not expanded),
                    selected=expanded)]
    if expanded:
        body.append(u.label(detail))
        show(example)
    body.append(pinned(u.row(button("全部讲解" if not page else "上一页",
                                    lambda: panel(drill, i) if page else menu(drill)),
                             button("回到练习" if page else "下一页",
                                    drill.setup if page else lambda: panel(drill, i, 1), primary=True))))
    drill.screen("verb_options", *body, title=title, subtitle=f"{page+1} / {len(pages)}")

"""Short rule cards. Highlight spans are authored, not inferred from romanized spelling."""
from os.path import commonprefix

from .. import ui_components as u
from ..romanization import romanize_kana
from ..verb_drill.ui import button, row_buttons
from ..verb_drill.surface import box, footer, link, note, style, roman_switch, tile
from ..verb_drill.forms import ROWS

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


def menu(drill, back=None, practice=None):
    close = back or drill.setup
    controls = [button(title, lambda i=i: panel(drill, i, back=close, practice=practice))
                for i, (title, _) in enumerate(LESSONS)]
    drill.screen("verb_options", *row_buttons(controls, 2), footer("返回练习", close),
                 title="规则讲解", on_back=close)


def annotated(raw, size=20):
    text = ""
    marks = []
    for i, token in enumerate(raw.split("|")):
        if i % 2:
            kind = "source" if "→" in raw and "→" not in text else "target"
            marks.append([len(text), len(text)+len(token), kind])
        text += token
    return note(text, size, "ink", marks=marks, center=True)


def panel(drill, i, page=0, expanded=False, *, example_index=0, vowel=0,
          practice=None, back=None):
    title, pages = LESSONS[i]
    close = back or drill.setup
    start = practice or close
    count = len(pages) + int(i == 0)

    def move(p=page, extra=False, index=example_index, v=vowel):
        panel(drill, i, p, extra, example_index=index, vowel=v, practice=practice, back=close)

    def contrast_rows(row):
        jp, _, ro = row.partition("/")
        return [annotated(jp)] + ([annotated(ro, 16)] if roman and ro else [])

    roman, toggle = roman_switch(drill, lambda: move(extra=expanded))
    body = [u.row(link("全部讲解", lambda: menu(drill, close, practice)), note(f"{page+1} / {count}  " + "●" * (page+1) + "○" * (count-page-1), 14, "accent", center=True),
                  toggle)]
    heading, rule, rows, detail, example = pages[max(0, page - int(i == 0))]
    more = "＋ 展开看规律与例外"
    if not i and not page:
        words = ("読む", "書く", "泳ぐ", "遊ぶ")
        verb = words[example_index]
        stem, end = verb[:-1], verb[-1]
        row = ROWS[end]
        syllables = row[:2] + end + row[2:4]
        suffix = ("ない", "ます", "", "ば", "う")[vowel]
        goal = ("否定", "礼貌", "辞书形", "条件", "意向")[vowel]
        kana = ("よ", "か", "およ", "あそ")[example_index]
        to = syllables[vowel]
        base = romanize_kana(kana)
        def sound(ch):
            ro = romanize_kana(ch)
            return base + ro[:-1] + "|" + ro[-1] + "|"
        body += [note("行不变，换到目标段", 21, "ink", bold=True),
                 note("五段动词的辞书形以う段音结尾。先看最后一个假名，再按目标形式换段。"),
                 u.row(*(tile(w, lambda j=j: move(index=j), j == example_index) for j, w in enumerate(words)))]
        keys = []
        for j, ch in enumerate(syllables):
            ro = romanize_kana(ch)
            caption = "あいうえお"[j] + "段\n" + ch
            if roman:
                caption += "\n" + ro
            role = "target" if j == vowel else "source" if j == 2 else "neutral"
            marks = [[len(caption)-1, len(caption), role]] if roman and role != "neutral" else []
            keys.append(link(caption, lambda j=j: move(v=j), role, marks=marks))
        from ..verb_drill.contrast import reading_ranges
        equal = "  →  "
        text = verb + equal + stem + to + suffix
        pos = len(verb) + len(equal)
        marks = [[len(stem), len(verb), "source"], [pos+len(stem), pos+len(verb), "target"]]
        example_rows = [note(text, 25, "ink", center=True, marks=marks,
                             readings=reading_ranges(text, kana + end + equal + kana + to + suffix))]
        if roman:
            example_rows.append(annotated(sound(end) + equal + sound(to) + romanize_kana(suffix), 18))
        speech = kana + end + "。" + kana + to + suffix
        body.append(box(note(row[0] + "行 · " + goal + "　　点选下方假名", 14, "ink", bold=True),
                        u.row(*keys), u.row(box(*example_rows, role="plain", weight=5),
                                            link("听读", lambda: drill.app.speak_text(speech), "ear"))))
        body += [box(note("あいうえお"[vowel] + "段" + (" ＋ " + suffix if suffix else " · 原形"),
                          16, "accent", bold=True), note(goal + "用「" + to + suffix + "」。", 16), role="mint"),
                 note("橙色是原词尾，绿色是换段后的假名。罗马音只标元音。", 14)]
        more = "为什么叫「五段」？      展开"
        detail = "同一行的五个段对应不同用法。う结尾的动词另看ワ行。"
        example = "買|う| → 買|わ|ない/ka|u| → kaw|a|nai"
    else:
        body += [note(heading, 21, "ink", bold=True), note(rule, 16)]
        for row in rows:
            jp = row.split("/")[0].replace("|", "").replace("→", "。").replace("　", " ")
            body.append(box(u.row(box(*contrast_rows(row), role="plain", weight=5),
                                  link("听读", lambda jp=jp: drill.app.speak_text(jp), "ear"))))
    body.append(link("收起补充" if expanded else more, lambda: move(extra=not expanded), "expand"))
    if expanded:
        body.append(box(note(detail), *contrast_rows(example), role="mint"))
    if page:
        body.append(link("上一页", lambda: move(page-1)))
    last = page+1 == count
    body.append(footer(("开始练习" if practice else "返回原课" if back and back != drill.setup else "回到练习") if last else "下一页",
                       start if last else lambda: move(page+1), button("返回原课" if back and back != drill.setup and not practice else "直接练习", start) if not last else None))
    drill.screen("verb_options", *body, title=title, on_back=close)
    drill.bind_pages(page, count, move)

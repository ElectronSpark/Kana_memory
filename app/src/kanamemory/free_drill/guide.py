"""Short rule cards. Highlight spans are authored, not inferred from romanized spelling."""
from os.path import commonprefix

from .. import ui_components as u
from ..romanization import romanize_kana
from ..verb_drill.ui import button, row_buttons
from ..verb_drill.surface import box, footer, link, note, roman_switch, tile
from ..verb_drill.forms import ROWS

from . import te_ta
from .rule_cards import LESSONS, RECALL

ORDER = ("动词分类", "五段换段", "た行与さ行", "特殊动词", "肯否与时态", "ワ行活用",
         "谓语接续", "いい与よい", "て・た形", "口语缩约", "条件与意向", "可能与语态",
         "叠加与还原", "敬语的ます形", "问候语音变")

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
    controls = [button(title, lambda key=title: panel(drill, key, back=close, practice=practice))
                for title in ORDER]
    drill.screen("verb_options", *row_buttons(controls, 2), footer("返回练习", close),
                 title="规则讲解", on_back=close)


def annotated(raw, size=20):
    text = ""
    marks = []
    for i, token in enumerate(raw.split("|")):
        if i % 2:
            kind = "source" if ("→" in raw and "→" not in text) or ("・" in raw and "・" not in text) else "target"
            marks.append([len(text), len(text)+len(token), kind])
        text += token
    return note(text, size, "ink", marks=marks, center=True)


def panel(drill, title, page=0, expanded=False, *, example_index=0, vowel=0,
          practice=None, back=None, verb=None, reverse=False, revealed=False):
    pages = LESSONS[title]
    chart = title == "五段换段"
    parallel = title == "て・た形"
    close = back or drill.setup
    start = practice or close
    count = 3 if parallel else len(pages) + int(chart)

    def move(p=page, extra=False, index=example_index, v=vowel, reveal=False):
        panel(drill, title, p, extra, example_index=index, vowel=v, practice=practice, back=close, verb=verb, reverse=reverse, revealed=reveal)

    def contrast_rows(row):
        jp, _, ro = row.partition("/")
        return [annotated(jp)] + ([annotated(ro, 16)] if roman and ro else [])

    roman, toggle = roman_switch(drill, lambda: move(extra=expanded, reveal=revealed))
    body = [u.row(link("全部讲解", lambda: menu(drill, close, practice)), note(f"{page+1} / {count}  " + "●" * (page+1) + "○" * (count-page-1), 14, "accent", center=True),
                  toggle)]
    if parallel:
        body.extend(te_ta.table(drill, page, roman, move, verb))
        more, detail, extra = te_ta.MORE[page]
    elif chart and not page:
        words = ("読む", "書く", "泳ぐ", "遊ぶ")
        current = verb if verb and verb.kind == "godan" else None
        if current:
            words = tuple(dict.fromkeys((current.word, *words)))[:4]
        selected = words[example_index]
        stem, end = selected[:-1], selected[-1]
        row = ROWS[end]
        syllables = row[:2] + end + row[2:4]
        suffix = ("ない", "ます", "", "ば", "う")[vowel]
        goal = ("否定", "礼貌", "辞书形", "条件", "意向")[vowel]
        kana = current.kana[:-1] if current and selected == current.word else {
            "読む": "よ", "書く": "か", "泳ぐ": "およ", "遊ぶ": "あそ"}[selected]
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
            role = "target" if j == vowel else "source" if j == (1 if reverse and vowel == 2 else 2) else "neutral"
            marks = [[len(caption)-1, len(caption), role]] if roman and role != "neutral" else []
            keys.append(link(caption, lambda j=j: move(v=j), role, marks=marks))
        from ..verb_drill.contrast import reading_ranges
        equal = "  →  "
        text = selected + equal + stem + to + suffix
        pos = len(selected) + len(equal)
        marks = [[len(stem), len(selected), "source"], [pos+len(stem), pos+len(selected), "target"]]
        example_rows = [note(text, 25, "ink", center=True, marks=marks,
                             readings=reading_ranges(text, kana + end + equal + kana + to + suffix))]
        if roman:
            example_rows.append(annotated(sound(end) + equal + sound(to) + romanize_kana(suffix), 18))
        speech = kana + end + "。" + kana + to + suffix
        if reverse and vowel == 2 and current:
            from ..verb_drill.forms import Verb, inflect
            v = current if selected == current.word else Verb(selected, kana + end, "godan")
            a, b = inflect(v, "masu"), inflect(v, "base")
            body.append(note("去掉ます，从い段还原到う段。点其他段可从辞书形试变。"))
            example_rows = [note(a.written + equal + b.written, 23, "ink", center=True,
                                 marks=[[len(stem), len(stem)+1, "source"],
                                        [len(a.written)+len(equal)+len(stem), len(a.written)+len(equal)+len(selected), "target"]],
                                 readings=reading_ranges(a.written + equal + b.written, a.kana + equal + b.kana))]
            if roman:
                example_rows.append(annotated(sound(syllables[1]) + "masu" + equal + sound(end), 18))
            speech = a.kana + "。" + b.kana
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
        heading, rule, rows, more, detail, example = pages[page - int(chart)]
        body += [note(heading, 21, "ink", bold=True), note(rule, 16)]
        line = {"ワ行活用": ("わいうえお", 0 if not page else 1),
                "た行与さ行": ("さしすせそ" if page else "たちつてと", 1)}.get(title)
        if line:
            body.append(u.row(*(note(ch, 21, "source" if j == 2 else "target" if j == line[1] else "ink",
                                     center=True, weight=1) for j, ch in enumerate(line[0]))))
        for row in rows:
            jp = row.split("/")[0].replace("|", "").replace("→", "。").replace("　", " ")
            body.append(box(u.row(box(*contrast_rows(row), role="plain", weight=5),
                                  link("听读", lambda jp=jp: drill.app.speak_text(jp), "ear"))))
    body.append(link("收起补充" if expanded else "＋ " + more, lambda: move(extra=not expanded)))
    if expanded:
        examples = [te_ta.triple(extra, roman)] if parallel else contrast_rows(example)
        body.append(box(note(detail, 16, "ink"), *examples, role="mint"))
    if parallel or page + 1 == count:
        if parallel:
            test = te_ta.RECALL[page]
            cue = test.word + " → て形与た形"
        else:
            cue, answer = RECALL[title]
        check = [note("试一试", 14, "accent"), note(cue, 18, "ink", bold=True)]
        if revealed:
            check.extend([te_ta.triple(test, roman)] if parallel else contrast_rows(answer))
        check.append(link("收起答案" if revealed else "核对答案",
                          lambda: move(extra=expanded, reveal=not revealed)))
        body.append(box(*check))
    if page:
        body.append(link("上一页", lambda: move(page-1)))
    last = page+1 == count
    body.append(footer(("开始练习" if practice else "返回原课" if back and back != drill.setup else "回到练习") if last else "下一页",
                       start if last else lambda: move(page+1), button("返回原课" if back and back != drill.setup and not practice else "直接练习", start) if not last else None))
    drill.screen("verb_options", *body, title=title, on_back=close)
    drill.bind_pages(page, count, move)


def for_step(drill, step, back):
    from . import topic_ui
    if step.topic or step.focus:
        specific = {("contraction", "ongoing"): ("口语缩约", 0),
                    ("contraction", "finish"): ("口语缩约", 1),
                    ("contraction", "prepare"): ("口语缩约", 2),
                    ("auxiliary", "want"): ("叠加与还原", 0),
                    ("auxiliary", "layers"): ("叠加与还原", 1),
                    ("auxiliary", "voice"): ("可能与语态", 0)}
        if (step.section, step.topic) in specific:
            title, index = specific[step.section, step.topic]
            return panel(drill, title, index, back=back)
        return topic_ui.show(drill, step, back)
    menu(drill, back=back)

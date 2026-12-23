"""Explanations use the same generated forms and alternatives as the answer editor."""
from .. import ui_components as u
from ..predicate_drill import forms as pred
from ..verb_drill import contrast, forms, lesson_ui
from ..verb_drill.surface import box, note
from . import extensions, te_ta, teaching
from .curriculum import SOUNDS

SPECIAL = {
    "iku": "行く虽然以く结尾，却用小っ。对比普通的く结尾，它们用い。",
    "aru": "ある的普通否定直接用ない，过去否定用なかった。不要套用ら。",
    "kureru": "くれる的命令形只去る，不再加ろ。",
    "irregular": "する和来る各有自己的词形。复合词只改末尾的する，留住前面的部分。",
    "いい": "いい在否定和过去形式中从よ开始。良的汉字写法也可以用。",
    "honorific": "这四个尊敬语在ます前用い。否定和て・た形仍按る结尾的五段变化。",
    "exception": "問う的て・た形保留う。愛する有两种普通否定。信ずる和信じる有共用词形。",
}
COUNTERS = {
    "native": "一到九的和语计数以つ结尾。十只读とお，不加つ。逐个记住读法。",
    "days": "一天读いちにち。二到十天多与日期同读，别把一天读成每月一号的ついたち。",
    "number": "先读数位，再读余数。三百、六百、八百等要单独记音变。",
    "weeks": "週間读しゅうかん。一週間用小っ，读いっしゅうかん。",
    "months": "か月读かげつ，表示时长。一个月读いっかげつ。",
    "years": "年读ねん。四年用よ，读よねん。",
    "piece": "個读こ。一、六、八、十和こ相接时注意小っ。",
    "volume": "冊读さつ。一冊读いっさつ，十冊读じゅっさつ或じっさつ。",
    "floor": "階通常读かい。三階常读さんがい，一階读いっかい。",
    "times": "回读かい。一回和六回用小っ，读いっかい、ろっかい。",
    "month": "月份用がつ。四月读しがつ，七月读しちがつ，九月读くがつ。",
    "date": "每月一号读ついたち。二至十号的读法需逐个记，二十号读はつか。",
    "people": "一人、二人读ひとり、ふたり。四人读よにん，其他人数通常接にん。",
    "age": "一岁、八岁、十岁的さ前有小っ。二十岁另读はたち。",
    "hour": "四点读よじ，七点读しちじ，九点读くじ。",
    "minute": "分可读ふん或ぷん。先对照二分にふん和三分さんぷん。",
    "long": "本的起音会变。对照いっぽん、にほん、さんぼん。",
    "animal": "匹有三种起音。对照いっぴき、にひき、さんびき。",
    "cup": "杯有三种起音。对照いっぱい、にはい、さんばい。",
}
COMPOUNDS = {
    "steady": "两部分的读音直接相连。",
    "stop": "前一部分的末拍变成小っ，读时留出一拍。",
    "rendaku": "注意后一部分开头的清音变成浊音。连浊要按词确认。",
    "semi": "注意后一部分开头变成ぱ行。",
    "both": "前一部分变小っ，后一部分变ぱ行。",
    "variants": "整词可能有几种读法。例如年々可读ねんねん或としどし，选一种即可。",
}


DERIVATIONS = {
    "noun": "去掉ます后，有些连用形可以直接作名词。只记实际存在的词。",
    "kata": "取ます前的部分，加方（かた）。する的做法写作仕方。",
    "sa": "い形容词去い、な形容词取词干，加さ表示程度。いい变为よさ。",
    "mi": "部分形容词可加み，表示某种具体感受或特征。和さ不能随意互换。",
    "easy": "取ます前的部分，加やすい表示容易做。",
    "hard": "取ます前的部分，加にくい表示不容易做。",
    "zurai": "取ます前的部分，加づらい。注意这里写づ。",
    "ease": "先得到やすい，再把末尾い换成さ，表示容易程度。",
    "difficulty": "先得到にくい，再把末尾い换成さ，表示困难程度。",
    "maru": "这组形容词去い后接まる，表示状态发生变化。",
    "meru": "这组形容词去い后接める，表示使某物发生变化。",
    "garu": "表示感情或感觉的词干加がる，描述外显的反应。",
    "rashii": "名词后接らしい，表示具有典型特征。",
    "ppoi": "词干接っぽい，表示带有某种倾向。别漏掉小っ。",
    "teki": "名词后接的，读てき。这里只写词本身。",
    "sei": "性读せい，放在词后表示某种属性。",
}
HONORIFICS = {
    "polite": "保持原意与时态，换成礼貌体。",
    "respect": "表示受尊敬一方的动作。用对应的尊敬语专用词，再按要求变化。",
    "humble": "表示自己一方对他人的动作。先换成相应的谦让语专用词。",
    "formal": "向听者郑重地叙述己方动作。先换专用词，再保留原来的时态。",
    "naru": "把ます前的部分放在お与になる之间，按题目变化なる。",
    "suru": "用お或ご引出动作，再按题目变化する。",
    "reru": "用れる或られる表示尊敬。这里按尊敬用法变形。",
    "benefit": "保留前面的て或で，转换后面的授受动词。先确认给予或接受的方向。",
}


def overview(g):
    t, v = g.target, g.variant
    if g.section == "verb" and t == "base" and v == "irregular":
        return "します还原成する，来ます还原成来る。单听きます也可能是着ます，要看写法和动词类别。"
    if g.section in ("verb", "adjective") and v in SPECIAL:
        return SPECIAL[v]
    if g.section == "verb" and t in forms.LABELS:
        if v in SOUNDS:
            return "・".join(v) + "结尾共用「" + SOUNDS[v] + "」。て与た成对学，で对应だ。"
        if v == "ichidan":
            if t == "masu":
                return "一段动词去る接ます。反过来，去掉ます再补る。比如見る ↔ 見ます。"
            if t == "base":
                return "一段动词去掉ます，加回る。只凭る不能判断类别，注意题目标出的词类。"
            if t == "te":
                return "一段动词去掉る，分别接て和た。"
            if t == "prohibition":
                return lesson_ui.RULES[t]
            tail = forms.inflect(lesson_ui.MODELS[1], t).tail
            return f"一段动词去掉最后的る，接「{tail}」。前面的音不变。"
        if t == "masu":
            return "辞书形是词典里的原形。五段动词把最后一个假名换到同行い段，再加ます。反过来，去掉ます，换回同行う段。"
        if t == "base":
            return "去掉ます，把它前面的い段音换回同行的う段音。这里先练五段动词。"
        if t in forms.POLITE:
            return "五段动词换到同一行的い段，接「" + forms.POLITE[t] + "」。"
        if t in forms.NEGATIVE:
            return "五段动词换到同一行的あ段，接「" + forms.NEGATIVE[t] + "」。う要换成わ。"
        if t == "prohibition":
            return lesson_ui.RULES[t]
        column = "え" if t in ("potential", "imperative", "ba") else "お" if t == "vol" else "あ"
        tail = forms.inflect(lesson_ui.MODELS[0], t).tail[1:]
        return f"五段动词沿同一行换到{column}段" + (f"，接「{tail}」。" if tail else "。")
    if v in pred.GROUPS:
        suffix = pred.endings(v, t).replace("/", "、")
        remove = ("いです" if v == "i" else "です") if t in ("plain", "before") else ("い" if v == "i" else "だ")
        return f"把末尾的「{remove}」换成「{suffix}」。" + ("多种写法任选一种。" if "、" in suffix else "")
    if t in extensions.DIRECT:
        pivot, trim, tail, _ = extensions.DIRECT[t]
        cut = "去掉" + ("ます" if trim == 2 else "最后的い") if trim else "保留完整词形"
        return "先变成" + forms.LABELS[pivot] + "，" + cut + ("，再接" + tail if tail else "") + "。"
    if t in extensions.ASPECT:
        return "先变て形，保留最后的て或で，再接" + extensions.ASPECT[t][0] + "。"
    if g.section == "number":
        return COUNTERS.get(v, "看清「" + g.title + "」的单位，把数字与单位连起来读。")
    if g.section == "compound":
        return COMPOUNDS[t]
    if g.section == "auxiliary":
        return teaching.layers(g)
    if g.section == "derivation":
        return DERIVATIONS[t]
    if g.section == "honorific":
        return HONORIFICS[t]
    if g.section == "contraction":
        return ("从口语短形还原完整说法，保留肯否和时态。" if t == "rough" else
                "只缩短标出的部分。注意て和で的区别，原来的肯否和时态要保留。")
    if t.startswith(("adjective_", "noun_")):
        return "在词干后接「" + "、".join(extensions.FORMAL[t.split("_", 1)[1]][1]) + "」。"
    return ""


def sample_rows(drill, ticket, roman):
    c = ticket.card
    if ticket.section == "number":
        from ..romanization import romanize_kana
        rows = [note(teaching.memory_line(ticket), 20, "ink")]
        if roman:
            rows.append(note(" ／ ".join(map(romanize_kana, c.item.readings)), 15, "accent"))
        return rows
    if ticket.section == "compound":
        from ..compound_drill.ui import CompoundDrill
        rows = list(CompoundDrill.explanation(drill, c, c.solutions[0]))
        if len(c.slots) > 1:
            rows.append(note("整词可读　" + " ／ ".join(c.slots), 16, "accent"))
        return rows
    if hasattr(c, "result"):
        if ticket.section == "verb" and c.target in ("te", "ta"):
            return [u.row(*(note(t, 14, "accent", center=True) for t in ("辞书形", "て形", "た形"))),
                    te_ta.triple(c.item, roman)]
        row = c.item.family in forms.ROWS and c.target != "prohibition" and ticket.section == "verb"
        a, b = c.given, c.result
        rows = [contrast.comparison(a.written, b.written, (a.kana, b.kana), roman,
                                    lambda: drill.app.speak_text(a.kana + "。" + b.kana),
                                    row=(a, b) if row else None)]
        others = list(dict.fromkeys(f.written for f in c.alternatives if f.written != b.written))
        if others:
            rows.append(note("也可写　" + " ／ ".join(others)))
        return rows
    chosen = c.solutions[0]
    if ticket.section == "auxiliary":
        from ..auxiliary_drill.forms import stages
        from ..romanization import romanize_kana
        rows = []
        text = c.item.word
        for tags, form in stages(c.item, chosen.tags, chosen.form):
            marks = contrast.differences(text, form.written)[1]
            rows.append(note(teaching.layer_hint(tags), 14, "muted"))
            rows.append(note(form.written, 20, "ink", marks=marks,
                             readings=contrast.reading_ranges(form.written, form.kana)))
            text = form.written
        if roman:
            rows.append(note(romanize_kana(chosen.form.kana), 16, "accent"))
        return [note(c.item.word, 19, "ink"), *rows]
    path = c.steps(chosen)
    rows = [contrast.comparison(a.written, b.written, (a.kana, b.kana), roman)
            for a, b in zip(path, path[1:])]
    if getattr(chosen, "rule", ""):
        rows.append(note(chosen.rule, 16, "accent"))
    return rows


def focus(g, trial):
    c = trial.card
    if g.variant in ("kureru", "aru"):
        return c.given.kana + " → " + c.result.kana
    if g.variant == "いい":
        return pred.LABELS[c.target] + "　いい → " + c.result.kana
    if g.section != "verb" or g.target not in forms.LABELS:
        return ""
    if g.target == "te":
        ends = [forms.inflect(c.item, t).tail for t in te_ta.STEPS]
        return ends[0] + " → " + " ／ ".join(ends[1:])
    return c.given.tail + " → " + c.result.tail


def detail(drill, g, trial, sample, roman):
    title = focus(g, trial)
    if title:
        yield note(title, 24, "ink", bold=True, center=True)
    item = trial.item
    if g.variant == "godan" and g.target != "prohibition":
        end = item.kana[-1]
        row = forms.ROWS[end]
        src, dst = trial.given.change, trial.result.change
        yield box(u.row(*(note(k, 21, "source" if k == src else "target" if k == dst else "ink",
                               center=True) for k in row[:2] + end + row[2:4])))
        if end == "う" and dst == "わ":
            yield note("う换到あ段时用わ，不用あ。")
        if end == "る":
            yield note("帰る是五段，見る是一段。不能只看る判断词类。")
    if not sample and (g.variant == "irregular" or g.variant == "godan" or g.target == "te"):
        yield box(*sample_rows(drill, trial, roman))
        yield note("这个词单独记。收起示范后自己变一次。")
    elif sample:
        yield box(*sample_rows(drill, sample, roman))
    else:
        yield note("进入试做后，凭记忆写出完整词形。")

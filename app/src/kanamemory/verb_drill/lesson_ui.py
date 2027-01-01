"""Chapter-specific mini lessons. Use the same forms, readings and voice as the questions."""
from .. import ui_components as u
from . import contrast, mastery, route
from .forms import LABELS, POLITE, NEGATIVE, variants, Verb
from .surface import box, footer, heading, link, note, roman_switch
from .ui import button

RULES = {
    "base": "先辨动词类别。五段去掉ます，い段换回う段。一段去掉ます，再接る。",
    **{k: f"五段换到い段，一段去掉る，再接{ending}。" for k, ending in POLITE.items()},
    **{k: f"五段换到あ段，一段去掉る，再接{ending}。う结尾用わ，ある另记。" for k, ending in NEGATIVE.items()},
    "te": "一段去る接て。五段按词尾音变，行く用って。",
    "ta": "沿用て形音变，て换た，で换だ。一段去掉る接た。",
    "vol": "五段换到お段再接う。一段去掉る接よう。",
    "ba": "五段换到え段接ば。一段去掉る接れば。",
    "potential": "五段换到え段接る。一段去掉る接られる。注意する的特殊变化。",
    "imperative": "五段换到え段。一段通常去掉る接ろ，也有书面形式。",
    "prohibition": "在辞书形后直接接な，原词尾保留。",
    "passive": "五段换到あ段接れる，う结尾用わ。一段去掉る接られる。",
    "causative": "五段换到あ段接せる。一段去掉る接させる。",
    "causative_passive": "五段换到あ段接せられる。一段去掉る接させられる。注意缩约形式。",
}
MODELS = (Verb("読む", "よむ", "godan"), Verb("食べる", "たべる", "ichidan"),
          Verb("する", "する", "suru"), Verb("来る", "くる", "kuru"))


def pair(drill, src, dst, roman, *, row=False):
    return contrast.comparison(src.written, dst.written, (src.kana, dst.kana), roman,
                               lambda: drill.app.speak_text(src.kana + "。" + dst.kana),
                               row=(src, dst) if row else None,
                               tails=(src, dst) if drill.section == "verb" and dst.ending != "な" else None)


def verb_examples(drill, key, roman):
    if key in ("te", "ta"):
        from ..free_drill import te_ta
        yield u.row(*(note(h, 14, "accent", center=True) for h in ("辞书形", "て形", "た形")))
        for v in (*MODELS, te_ta.IKU):
            yield te_ta.triple(v, roman)
        return
    for v in MODELS:
        src = variants(v, "masu" if key == "base" else "base")[0]
        result, *others = variants(v, key)
        yield pair(drill, src, result, roman, row=v.kind == "godan" and
                   key not in mastery.SOUND_CHANGES and key != "prohibition")
        if others:
            yield note("也可用 " + "、".join(f.written for f in others), 14)


def topic(key, verb=None):
    from ..free_drill.te_ta import category
    if key in ("te", "ta"):
        return "て・た形", category(verb) if verb else 0
    if key in ("potential", "passive", "causative", "causative_passive"):
        return "可能与语态", int(key.startswith("causative"))
    if key in ("ba", "vol", "imperative", "prohibition"):
        return "条件与意向", {"ba": 0, "vol": 1}.get(key, 2)
    if verb and verb.kind in ("suru", "kuru", "aru"):
        return "特殊动词", int(key in NEGATIVE or verb.kind == "aru")
    if key in NEGATIVE and verb and verb.kana.endswith("う"):
        return "ワ行活用", 0
    if key in NEGATIVE or key in POLITE and key != "masu":
        return "肯否与时态", int(key in NEGATIVE)
    if verb and verb.kind == "ichidan":
        return "动词分类", 1
    if key == "masu" and verb and verb.kana.endswith(("つ", "す")):
        return "た行与さ行", int(verb.kana.endswith("す"))
    return ("五段换段", 0) if verb else ("动词分类", 0)


def short(drill, key, start, close, *, resume=False, returning=False, card=None, answer=None, level=0):
    from ..free_drill import clue_rules, clue_ui, guide, te_ta

    def refresh(depth=level):
        short(drill, key, start, close, resume=resume, returning=returning, card=card, answer=answer, level=depth)
    roman, switch = roman_switch(drill, refresh)
    verb = card.item if card else None
    title, page = topic(key, verb)
    items = [u.row(link("全部讲解", lambda: guide.menu(drill, refresh)), switch)]
    if verb:
        kind = {"godan": "五段", "ichidan": "一段", "suru": "する类", "kuru": "来る",
                "iku": "五段 · 行く", "aru": "五段 · ある"}[verb.kind]
        items.append(note(kind + " · " + LABELS[card.source] + " → " + LABELS[key], 16, "accent", bold=True))
        if key in ("te", "ta"):
            items += [note(te_ta.TITLES[page] if verb.kind != "iku" else "行く两种形式都用小っ", 20, "ink", bold=True),
                      u.row(*(note(h, 14, "accent", center=True) for h in ("辞书形", "て形", "た形"))),
                      box(te_ta.triple(verb, roman))]
        else:
            row = verb.kind == "godan" and key not in mastery.SOUND_CHANGES and key != "prohibition"
            items.append(box(pair(drill, card.given, answer, roman, row=row)))
            if key == "base" and verb.kind == "godan":
                text = f"去掉ます，沿同一行把「{card.given.change}」换回「{verb.kana[-1]}」。"
            elif verb.kind in ("suru", "kuru", "aru", "iku") or verb.word == "くれる" and key == "imperative":
                text = verb.kana + " → " + answer.kana
            else:
                text = RULES[key]
            items.append(note(text, 17, "ink"))
            others = [f.written + ("（" + f.note + "）" if f.note else "")
                      for f in (card.result, *card.alternatives) if f.written != answer.written]
            if others:
                items.append(note("其他词形　" + "、".join(others)))
    else:
        items += [note(RULES[key], 18, "ink", bold=True), box(*verb_examples(drill, key, roman))]
    if verb:
        kind = "kureru" if verb.word == "くれる" and key == "imperative" else verb.kind
        items.extend(clue_ui.disclosure(clue_rules.verb(key, kind, verb.kana[-1]), roman, level, refresh))
    items.append(link("展开 · " + title, lambda: guide.panel(
        drill, title, page, back=refresh, verb=verb, vowel={"masu": 1, "base": 2}.get(key, 0), reverse=key == "base")))
    if title == "动词分类":
        items.append(link("展开 · 五段换段", lambda: guide.panel(drill, "五段换段", back=refresh, vowel=1)))
    action = "返回作答结果" if returning else ("继续" if resume else "直接练习") + " · " + LABELS[key]
    items.append(footer(action, start))
    drill.screen("verb_options", *items, title=LABELS[key], on_back=close)


def chapter(branch, title, examples, stats, passed, *, guidance="", again=False):
    """Keep the original tutorial cursor, credits, supplementary work and pending round."""
    item = branch.item
    controls = [heading("词形速查", "支线目录", branch.menu)]
    roman, switch = roman_switch(branch, branch.setup)
    if guidance:
        controls.append(note(guidance, 17, "ink", bold=True))
    controls.extend([u.row(note("读音与变化", 16, "accent", weight=2), switch),
                     box(*examples(roman))])
    if branch.section == "verb":
        from ..free_drill import guide
        group, page = topic(branch.key)
        controls.append(link("图解 · " + group, lambda: guide.panel(
            branch, group, page, back=branch.setup)))
    if branch.key in branch.lessons:
        label = "重读" if item["read"] else "继续阅读" if item["section"] else "阅读教程"
        controls.append(link(f"{label} · {branch.lessons[branch.key]['title']}", branch.read, "expand"))
    controls.append(box(*stats, role="mint"))
    r = item["practice"]["round"]
    pending = route.pending(item["practice"])
    branch.add_checks(controls, pending, passed)
    keys = route.chapters(branch.section)
    if passed:
        controls.append(button("按路线继续", branch.next_lesson))
    label = "再练 5 题" if again else "开始练习 · 5 题"
    if pending:
        label = f"继续练习 · {r['pos']+1}/{len(r['keys'])}"
    controls.append(footer(label, branch.resume if pending else branch.practice))
    branch.screen("verb_chapter", *controls, title=title,
                  subtitle=f"{branch.title} · 第 {keys.index(branch.key)+1} 课 · 填整个词")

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
    "te": "む・ぶ・ぬ → んで，う・つ・る → って。く → いて，ぐ → いで，す → して。行く例外。",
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
    for v in MODELS:
        src = variants(v, "masu" if key == "base" else "base")[0]
        result, *others = variants(v, key)
        yield pair(drill, src, result, roman, row=v.kind == "godan" and
                   key not in mastery.SOUND_CHANGES and key != "prohibition")
        if others:
            yield note("也可用 " + "、".join(f.written for f in others), 14)


def short(drill, key, start, close, *, resume=False, returning=False):
    from ..free_drill import guide

    def refresh():
        short(drill, key, start, close, resume=resume, returning=returning)
    roman, switch = roman_switch(drill, refresh)
    items = [u.row(link("全部讲解", lambda: guide.menu(drill, refresh)), switch),
             note(RULES[key], 18, "ink", bold=True),
             box(*verb_examples(drill, key, roman))]
    if key != "prohibition":
        more = 2 if key in ("te", "ta") else 0
        items.append(link("展开 · " + guide.LESSONS[more][0],
                          lambda: guide.panel(drill, more, back=refresh), "expand"))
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
    if branch.key in branch.lessons:
        label = "重读" if item["read"] else "继续阅读" if item["section"] else "阅读教程"
        controls.append(link(f"{label} · {branch.lessons[branch.key]['title']}", branch.read, "expand"))
    controls.append(box(*stats, role="mint"))
    r = item["practice"]["round"]
    pending = route.pending(item["practice"])
    branch.add_checks(controls, pending, passed)
    keys = tuple(LABELS if branch.section == "verb" else branch.units)
    if passed and branch.key != keys[-1]:
        controls.append(button("下一课", branch.next_lesson))
    label = "再练 5 题" if again else "开始练习 · 5 题"
    if pending:
        label = f"继续练习 · {r['pos']+1}/{len(r['keys'])}"
    controls.append(footer(label, branch.resume if pending else branch.practice))
    branch.screen("verb_chapter", *controls, title=title,
                  subtitle=f"{branch.title} · 第 {keys.index(branch.key)+1} 课 · 填整个词")

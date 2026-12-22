"""Number practice uses the shared drill lifecycle and the ordinary kana editor."""
from .. import ui_components as u
from ..answer_feedback import build_answer_feedback
from ..spelling_display import build_spelling_comparison
from ..ui_components import mark_native_answer as mark
from ..verb_drill import runtime, session
from ..verb_drill.forms import normalize
from ..verb_drill.ui import Drill, button, pinned, row_buttons, word
from . import bank
from .readings import GROUPS, UNITS


def numeric_display(card, digits):
    if card.rule == "time":
        text = digits.rjust(4, "＿")
        return text[:2] + " : " + text[2:]
    if card.rule == "native":
        return digits or "＿"
    return (digits or "＿") + UNITS[card.rule][1]


class NumberDrill(Drill):
    title = "数字与助数词"
    section = "number"
    settings_key = bank.KEY
    play_label = "播放数字"

    def __init__(self, app, mode):
        state = runtime.load_setting(app, bank.KEY, bank.empty(), bank.validate)
        super().__init__(app, state, mode, bank=bank.Bank(), option_type=bank.Options)

    def setup(self):
        o = self.options
        pool = list(self.bank.cards(o))
        count = min(o.count, len({c.item for c in pool}))
        r = self.state["round"]
        pending = r and r["pos"] < len(r["keys"])
        controls = [self.tabs()]
        if pending:
            controls.append(button(f"继续上次练习 · {r['pos']+1}/{len(r['keys'])}", self.resume, primary=True))
        controls.append(u.row(*(button(text, lambda k=k: self.choose("direction", k), selected=k == o.direction)
                                for k, text in bank.DIRECTIONS.items())))
        controls.append(u.label("范围 · 可多选", bold=True))
        controls.extend(row_buttons([button(("✓ " if k in o.groups else "") + label,
                                            lambda k=k: self.toggle(k), selected=k in o.groups)
                                     for k, label in GROUPS.items()], 2))
        if len(o.groups) == len(GROUPS):
            controls.append(u.label("已全选 · 点任一项可单练", size=14))
        else:
            controls.append(button("全选", lambda: self.choose("groups", tuple(GROUPS)), quiet=True))
        controls.append(u.row(*(button(f"{n} 题", lambda n=n: self.choose("count", n), selected=n == o.count)
                                for n in bank.COUNTS)))
        controls.append(button("分项记录与读音要点", self.records, quiet=True))
        start = "重新开始" if pending else "开始练习"
        controls.append(pinned(button(f"{start} · {count} 题", lambda: self.begin(pool, pending), primary=True)))
        self.screen("verb_options", *controls, on_back=self.home)

    def toggle(self, key):
        groups = self.options.groups
        if len(groups) == len(GROUPS):
            return self.choose("groups", (key,))
        if key not in groups:
            return self.choose("groups", (*groups, key))
        if len(groups) == 1:
            return self.app.alert("至少保留一项。")
        self.choose("groups", tuple(k for k in groups if k != key))

    def records(self):
        tips = {"number": "三百 さんびゃく · 六百 ろっぴゃく · 八百 はっぴゃく",
                "calendar": "1日 ついたち · 14日 じゅうよっか · 20日 はつか",
                "clock": "4時 よじ · 9時 くじ · 8分 はっぷん／はちふん",
                "length": "1日 いちにち · 4時間 よじかん · 1か月 いっかげつ",
                "people": "1人 ひとり · 2人 ふたり · 4人 よにん",
                "age": "1歳 いっさい · 8歳 はっさい · 20歳 はたち",
                "objects": "1個 いっこ · 1枚 いちまい · 1冊 いっさつ",
                "sound": "1本 いっぽん · 2本 にほん · 3本 さんぼん"}
        controls = [u.label("独立答对 / 作答 · 跳过和改看假名不计入", size=14)]
        for k, (correct, total) in bank.totals(self.state["counts"]).items():
            controls.extend((u.label(f"{GROUPS[k]}　{correct} / {total}", bold=True),
                             u.label(tips[k], text_role="study")))
        self.screen("verb_options", *controls, pinned(button("返回", self.setup)), title="分项记录")

    def ask(self, card, identity, subtitle):
        if card.script != "audio":
            return super().ask(card, identity, subtitle)
        r = self.state["round"]
        view = None

        def active():
            return (self.view is view and self.app.page == "verb_question"
                    and self.app._verb_drill is self)

        def edit(value):
            if active() and len(value) <= card.width and value != r["draft"] and self.update(draft=value):
                self.show(autoplay=False)

        def submit(reveal=False):
            if not active() or (not reveal and not card.can_submit_digits(r["draft"])):
                return
            if self.save(session.submit(self.state, self.index, r["draft"], reveal=reveal)):
                self.show()

        actions = [button("重播", self.listen)]
        if not r["text"]:
            actions.append(button("改看假名", self.as_text, quiet=True))
        actions.append(button("跳过", self.skip, quiet=True))
        body = [u.label(card.label, size=19, bold=True), u.row(*actions)]
        if r["text"]:
            body.append(word(self.app, card.given.kana))
        if card.rule == "time":
            body.append(u.label("按 12 小时制连续输入，分钟占两位。", size=14))
        draft = r["draft"]
        body.append(u.label(numeric_display(card, draft), size=30, bold=True, text_role="study"))
        keys = [button(d, lambda d=d: edit(draft + d)) for d in "1234567890"]
        body.extend(pinned(row) for row in row_buttons(
            [*keys[:-1], button("清空", lambda: edit(""), quiet=True), keys[-1],
             button("退格", lambda: edit(draft[:-1]))]))
        body.append(pinned(u.row(mark(button("不知道", lambda: submit(True)), advance="reveal"),
                                 mark(button("提交", submit, primary=True, enabled=card.can_submit_digits(draft)),
                                      advance="submit", weight=2))))
        self.screen("verb_question", *body, identity=identity, subtitle=subtitle)
        view = self.view

    def result(self, card, identity, subtitle):
        r = self.state["round"]
        outcome = r["results"][-1]
        signal = {"correct": "correct", "unknown": "revealed"}.get(outcome, "incorrect")
        sound = card.given.kana
        if card.script != "audio" and outcome == "correct":
            sound = normalize(r["entered"]).replace(" ", "")
        body = [build_answer_feedback({"outcome": signal, "revealed": signal == "revealed"},
                                      distinguish_reveal=True),
                u.label(f"{UNITS[card.rule][2]} · {card.item.written}", size=24, bold=True),
                word(self.app, sound)]
        others = [s for s in card.item.readings if s != sound]
        if others:
            body.append(u.label("也可读作 " + "、".join(others), text_role="study"))
        if outcome == "wrong":
            expected = card.answer
            if card.rule == "time" and card.script == "audio":
                expected = numeric_display(card, expected)
                entered = numeric_display(card, r["entered"])
            else:
                entered = r["entered"]
            body.append(build_spelling_comparison(self.app, expected, entered, size=21))
        if card.rule in ("date", "days") and card.item.value == 1:
            body.append(u.label("1日　日期读 ついたち，时长读 いちにち。"))
        if r["text"]:
            body.append(u.label("已改看假名，本题不计入独立答题记录。", size=14))
        body.append(button("听读音", lambda: self.app.speak_text(sound)))
        last = r["pos"] + 1 == len(r["keys"])
        body.append(pinned(button("查看结果" if last else "下一题", self.next_card, primary=True)))
        self.screen("verb_result", *body, identity=identity, subtitle=subtitle)

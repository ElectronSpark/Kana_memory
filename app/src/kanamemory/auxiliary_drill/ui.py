"""Bidirectional word-only drills. Session state and playback belong to the shared controller."""
from .. import ui_components as u
from ..answer_feedback import build_answer_feedback
from ..spelling_display import build_spelling_comparison
from ..ui_components import mark_native_answer as mark
from ..verb_drill import runtime, session
from ..verb_drill.ui import Drill, button, pinned, row_buttons, word
from . import bank, progress
from .forms import TAGS, TOPICS, labels, steps


class AuxiliaryDrill(Drill):
    title = "助动词叠加与拆解"
    section = "auxiliary"
    settings_key = progress.KEY
    play_label = "播放词形"

    def __init__(self, app, mode):
        state = runtime.load_setting(app, progress.KEY, progress.empty(), progress.validate)
        super().__init__(app, state, mode, bank=bank.installed_bank(), option_type=bank.Options)

    def setup(self):
        self.paired_setup("只标变化。未标时按肯定、非过去、普通体处理。", "拆解示例与记录")

    def records(self):
        stats = progress.totals(self.state["counts"])
        controls = [
            word(self.app, "食べさせられなかった", "たべさせられなかった", 22),
            u.label("一种拆法　食べる ＋ 使役 ＋ 被动 ＋ 否定 ＋ 过去"),
            u.label("食べる → 食べさせる → 食べさせられる → 食べさせられない → 食べさせられなかった",
                    text_role="study"),
            u.label("拆解时先选原形，再点变化成分。顺序不限，符合题面的一种拆法即可。"),
            u.label("「礼貌」指ます／です系列。「尊敬」指れる／られる的敬语用法。推测用だろう，礼貌推测用でしょう。"),
            u.label("独立答对 / 作答 · 跳过和改看文字不计入", bold=True),
        ]
        for topic, name in TOPICS.items():
            a, b = stats[topic, "build"]
            c, d = stats[topic, "split"]
            controls.append(u.label(f"{name}　构形 {a}/{b}　拆解 {c}/{d}"))
        self.screen("verb_options", *controls, pinned(button("返回", self.setup)), title="拆解示例与记录")

    def ask(self, card, identity, subtitle):
        if card.source == "build":
            return super().ask(card, identity, subtitle)
        r = self.state["round"]
        root, tags = bank.decode(r["draft"])
        view = None

        def active():
            return self.view is view and self.app.page == "verb_question" and self.app._verb_drill is self

        def edit(base, parts):
            if active() and self.update(draft=bank.encode(base, parts)):
                self.show(autoplay=False)

        def toggle(k):
            edit(root, set(tags) ^ {k})

        def submit(reveal=False):
            if not active() or (not reveal and not (root and tags)):
                return
            if self.save(session.submit(self.state, self.index, r["draft"], reveal=reveal)):
                self.show()

        body = []
        if card.script == "audio" and not r["text"]:
            body.append(u.row(button("重播", self.listen), button("改看假名", self.as_text, quiet=True)))
        else:
            cue = card.given.kana if r["text"] else card.prompt
            body.append(word(self.app, cue, "" if r["text"] else card.given.kana))
        body.append(u.label("原形 ＋ 变化 · 选一种拆法", size=15))
        body.append(u.label((root or "＿") + " ＋ " + (labels(tags) or "＿"), size=19, bold=True))
        body.append(u.row(button("重置", lambda: edit("", ()), quiet=True), button("跳过", self.skip, quiet=True)))
        roots = [button(w, lambda w=w: edit(w, tags), selected=w == root) for w in card.roots()]
        body.extend(pinned(row) for row in row_buttons(roots))
        changes = [button(text, lambda k=k: toggle(k), selected=k in tags) for k, text in TAGS.items()]
        body.extend(pinned(row) for row in row_buttons(changes))
        body.append(pinned(u.row(mark(button("不知道", lambda: submit(True)), advance="reveal"),
                                 mark(button("提交", submit, primary=True, enabled=bool(root and tags)),
                                      advance="submit", weight=2))))
        self.screen("verb_question", *body, identity=identity, subtitle=subtitle)
        view = self.view

    def result(self, card, identity, subtitle):
        r = self.state["round"]
        outcome = r["results"][-1]
        signal = {"correct": "correct", "unknown": "revealed"}.get(outcome, "incorrect")
        answer = card.match(r["entered"]) if outcome == "correct" else None
        if not answer and card.source == "split" and outcome == "wrong":
            chosen, tags = bank.decode(r["entered"])
            answer = min(card.solutions, key=lambda s: (s.item.word != chosen, len(set(s.tags) ^ set(tags))))
        answer = answer or card.solutions[0]
        f = answer.form
        body = [build_answer_feedback({"outcome": signal, "revealed": signal == "revealed"},
                                      distinguish_reveal=True),
                word(self.app, f.written, f.kana), u.label(answer.description, bold=True, size=18)]
        if f.note:
            body.append(u.label(f.note, size=14))
        if outcome == "wrong":
            if card.source == "build":
                expected = f.written if any("一" <= c <= "龯" for c in r["entered"]) else f.kana
                body.append(build_spelling_comparison(self.app, expected, r["entered"], size=21))
            else:
                if chosen != answer.item.word:
                    body.append(u.label(f"原形　{chosen} → {answer.item.word}"))
                for title, diff in (("漏选", set(answer.tags) - set(tags)), ("多选", set(tags) - set(answer.tags))):
                    if diff:
                        body.append(u.label(title + "　" + labels(k for k in TAGS if k in diff)))
        body.append(u.label(steps(answer.item, answer.tags, f), text_role="study", size=18))
        if card.source == "split":
            others = [s.description for s in card.solutions if s.code != answer.code]
            if others:
                body.append(u.label("无上下文时还可拆为", size=14))
                body.extend(u.label(option) for option in others)
        else:
            for other in card.solutions:
                if other != answer:
                    body.append(word(self.app, other.form.written, other.form.kana, 19,
                                     target=other.form.note or "也可用"))
        body.append(button("听完整词形", lambda: self.app.speak_text(f.kana)))
        last = r["pos"] + 1 == len(r["keys"])
        body.append(pinned(button("查看结果" if last else "下一题", self.next_card, primary=True)))
        self.screen("verb_result", *body, identity=identity, subtitle=subtitle)

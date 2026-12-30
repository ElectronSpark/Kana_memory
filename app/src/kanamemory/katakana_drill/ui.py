"""Opt-in host for reviewed tasks. Shared native routes provide Back, feedback and input."""
from dataclasses import replace

from .. import answer_input, ui_components as u
from ..answer_feedback import drill_feedback
from ..answer_input_ui import answer_controls, prepare_submission
from ..answer_autoplay import schedule_manual_audio
from ..spelling_input import TAP
from ..ui_components import mark_native_answer as mark
from ..verb_drill.contrast import differences
from ..verb_drill.surface import bar, box, footer, note, tile
from ..verb_drill.ui import button, pinned, row_buttons
from .grading import inputs
from .lesson_reviews import full_forms
from .catalog import Catalog
from .practice import current, direction
from .runtime import DrillHost

LABELS = {"rule": "规律", "spelling": "惯用拼写", "restore": "原词还原"}


def open_drill(app, cards, *, guides=(), back=None, pending=None):
    """Integration hook. The caller supplies a reviewed bank, not a new installed word list."""
    if not cards:
        return None
    if isinstance(cards, Catalog):
        guides = cards.guides
    host = DrillHost(app)
    practice = host.practice(cards, pending=pending)
    drill = Screen(host, practice, guides, back or app.show_practice_hub)
    if not drill.practice.index:
        return None
    host.mount(drill)
    drill.home()
    return drill


class Screen:
    def __init__(self, host, practice, guides, back):
        self.host = host
        self.app = host.app
        self.practice = practice
        self.guides = tuple(guides)
        self.back = back
        self.on_back = back
        self.view = None

    def attached(self):
        return self.host.attached(self)

    def page(self, route, *widgets, title="片假名专项", token=None, back=None):
        self._review_observation = None
        self._guide_confirmed = False
        self.view = object()
        self.on_back = lambda: (back or self.home)() if self.attached() else None
        self.app.screen(route, title, *widgets, answer_id=token)

    def settings(self):
        return self.host.settings()

    def home(self):
        if not self.attached():
            return
        try:
            state = self.practice.load()
        except ValueError as exc:
            return self.app.alert(str(exc))
        r = state["round"]
        body = []
        if r and r["pos"] < len(r["keys"]):
            body.append(button(f'继续练习 · {r["pos"] + 1}/{len(r["keys"])}', self.show, primary=True))
        progress = state["progress"]
        active = {direction(c) for c in self.practice.index.values()}
        for axis, name in LABELS.items():
            data = [v for k, v in progress.items() if k in active and k.startswith(axis + "/")]
            if data:
                attempts = sum(v["attempts"] for v in data)
                correct = sum(v["correct"] for v in data)
                solo = sum(v["independent"] for v in data)
                body.append(note(f"{name}　答对 {correct}/{attempts}　独答 {solo}　待巩固 {sum(v['pending'] for v in data)}"))
        def open_guide(guide):
            if self.attached() and self.app.page == "verb_track" and self.view is home_frame:
                self.guide(guide)

        for guide in self.guides:
            if not full_forms(self.practice, guide.title):
                body.append(button(guide.title, lambda g=guide: open_guide(g)))
        if getattr(self.app, "_katakana_reviews", None) is not None:
            from .selfcheck_ui import lesson_button
            if review := lesson_button(self):
                body.append(review)
        if self.practice.shown_examples:
            body.append(note("下一轮会避开刚自查过的例词。"))
        body.append(note("原词还原可选，单独记录。", 14))
        body.append(pinned(u.row(button("针对性纠错", lambda: self.setup(replace(self.settings(), practice="repair"))),
                                 button("自由合练", lambda: self.setup(self.settings()), primary=True))))
        self.page("verb_track", *body, back=self.back)
        home_frame = self.view

    def guide(self, guide, reveal=False, *, observation=None, confirmed=False):
        if not self.attached():
            return
        if not self.practice.guide_available(guide):
            return self.app.alert("示例词已暂停或不可用")
        fields = [guide.title, guide.example, "".join(guide.beats), guide.summary, guide.question]
        if reveal:
            fields.extend((guide.transfer, guide.answer))
        protected = full_forms(self.practice, *fields)
        if not self.practice.isolated(protected):
            return self.app.alert("请先完成两轮不含对应还原题的练习，再查看这段讲解。")
        self.practice.shown_examples.update(protected)
        body = [beat_line(guide.beats, guide.focus)]
        if guide.example != "".join(guide.beats):
            body.insert(0, note(guide.example, 24, "ink", center=True))
        body.extend([note(guide.summary, 18, "ink"), note(guide.question, 17, "ink")])
        if reveal:
            body.append(note(f"{guide.transfer}　·　{guide.answer}", 20, "chip"))
            if observation and not observation():
                observation = None
            if observation and not confirmed:
                def confirm():
                    if self.attached() and self.view is guide_frame and self.app.page == "verb_chapter":
                        if observation():
                            self.guide(guide, True, observation=observation, confirmed=True)
                        else:
                            self.home()

                body.append(button("确认已看完讲解", confirm))
            elif observation and confirmed:
                body.append(note("已确认 · 仅本页有效", 14))
        else:
            from .review_signals import guide_reader
            reader = guide_reader(self, guide)

            def compare():
                if self.attached() and self.app.page == "verb_chapter" and self.view is guide_frame:
                    self.guide(guide, True, observation=reader)

            body.append(button("看对照 · 不计分", compare))
        options = replace(self.settings(), axes=("rule",), rules=(guide.rule_id,), practice="guided")
        excluded = {c.entry.course_id for c in self.practice.index.values()
                    if c.entry.reading in (guide.example, "".join(guide.beats))
                    or reveal and c.entry.reading == guide.transfer}
        if self.practice.plan(options, exclude=excluded):
            body.append(footer("换个词试试", lambda: self.begin(options, exclude=excluded)))
        else:
            body.extend([note("当前没有其他可练的词"), footer("回到专项", self.home)])
        self.page("verb_chapter", *body, title=guide.title)
        self.practice.protect(protected)
        guide_frame = self.view
        self._review_observation = observation if reveal else reader
        self._guide_confirmed = confirmed

    def setup(self, options):
        if not self.attached():
            return
        available = {c.axis for c in self.practice.index.values() if inputs(c, no_text=options.no_text)}
        selected = tuple(a for a in options.axes if a in available)
        if selected:
            options = replace(options, axes=selected)

        def toggle(axis):
            axes = set(selected)
            axes.symmetric_difference_update({axis})
            if axes:
                self.setup(replace(options, axes=tuple(a for a in LABELS if a in axes)))

        fields = [tile(name, lambda a=axis: toggle(a), axis in options.axes)
                  for axis, name in LABELS.items() if axis in available]
        sizes = [tile(str(n), lambda n=n: self.setup(replace(options, count=n)), options.count == n)
                 for n in (12, 24, 48)]
        n = len(self.practice.plan(options))
        label = "针对性纠错" if options.practice == "repair" else "自由合练"
        no_tasks = "暂时没有需要纠错的题目" if options.practice == "repair" else "当前条件下暂无可用题"
        if not fields:
            return self.page("verb_options", note("当前没有免键入题目"), footer("回到专项", self.home), title=label)
        body = [note("练习方向 · 可多选"), u.row(*fields), note("本轮题量上限"), u.row(*sizes)]
        if not n:
            body.append(note("请选择练习方向" if not selected else no_tasks + (" · 免键入" if options.no_text else "")))
        body.append(footer(f"开始 · {n} 题", lambda: self.begin(options), enabled=bool(n)))
        self.page("verb_options", *body, title=label)

    def begin(self, options, *, exclude=None, replace_round=False):
        if not self.attached():
            return
        r = self.practice.load()["round"]
        if not replace_round and r and r["pos"] < len(r["keys"]):
            return self.page("verb_options", note("重开将替换这一轮的草稿，已记录的作答保留。"),
                             button("继续原练习", self.show, primary=True),
                             button("重新开始", lambda: self.begin(options, exclude=exclude, replace_round=True)))
        try:
            self.practice.begin(options, replace=replace_round, exclude=exclude)
        except ValueError as exc:
            return self.app.alert(str(exc))
        self.show()

    def show(self):
        if not self.attached():
            return
        try:
            view = self.practice.current()
        except ValueError as exc:
            self.app.alert(str(exc))
            return self.home()
        if not view:
            r = self.practice.load()["round"]
            results = r["results"]
            return self.page("verb_done", note(f"答对 {results.count('correct')}　跳过 {results.count('skip')}"),
                             button("针对性纠错", lambda: self.setup(replace(self.settings(), practice="repair"))),
                             footer("回到专项", self.home), title="本轮结束")
        token = view["token"]

        def advance():
            if not self.attached():
                return
            if view["answered"]:
                self.practice.advance(token)
            else:
                self.practice.answer(token, skip=True)
            self.show()

        if view.get("paused"):
            return self.page("verb_options", note("本词已暂停或不可用"), footer("继续", advance))
        card = current(self.practice.load(), self.practice.index)[0]
        if view["answered"]:
            self.result(card, view, advance)
        elif self.host.no_text() and not card.choices:
            self.page("verb_options", note("此题需要键入，已保留草稿。关闭免键入后可以继续。"),
                      button("跳过此题", advance), footer("回到专项", self.home))
        elif view.get("listen"):
            self.page("verb_question", bar(view["pos"] + 1, view["count"]), note(view["prompt"], 18, "ink"),
                      button("跳过", advance, quiet=True),
                      footer("播放读音", lambda: self.listen(card, token, True)), token=token)
        else:
            self.ask(card, view, advance)

    def listen(self, card, token, first):
        if not self.attached() or self.practice.blocked(card):
            return
        from ..course_answer_runtime import advance_audio_serial

        app, frame = self.app, self.view
        serial = advance_audio_serial(app)

        def active():
            return (frame is self.view and app.page == "verb_question"
                    and app._audio_serial == serial and self.attached())

        async def play():
            if not active():
                return
            try:
                await app.platform.play(card.entry.reading)
            except Exception:
                if active():
                    app.alert("播放失败，可重试或跳过。本题未计错。")
                return
            if active() and self.practice.played(token) and first:
                self.show()

        schedule_manual_audio(app, play())

    def result(self, card, view, advance):
        entered = view["entered"]
        inference = view["result"] == "inference"
        body = [box(note(view["message"], 18), role="mint") if inference else drill_feedback(view["result"])]
        correct = view["result"] == "correct"
        expected = view["answers"][0]
        if entered and not correct:
            left, right = differences(entered, expected, error=not inference)
            body.extend([note("你的答案"), note(entered, 23, "ink", marks=left),
                         note("惯用写法" if inference else "参考答案"), note(expected, 25, "ink", marks=right)])
        else:
            body.append(note(entered or expected, 25, "ink", bold=True))
        if len(view["answers"]) > 1:
            body.append(note("可接受　" + " / ".join(view["answers"])))
        if card.axis == "rule":
            body.append(beat_line(card.entry.mora, card.span))
        if card.explanation:
            body.append(note(card.explanation, 17, "ink"))
        body.append(footer("下一题" if view["pos"] + 1 < view["count"] else "查看结果", advance))
        self.page("verb_result", *body, token=view["token"], title="作答结果")

    def ask(self, card, view, skip):
        token = view["token"]
        body = [bar(view["pos"] + 1, view["count"]), note(view["prompt"], 27, "ink", bold=True, center=True),
                note(view["instruction"], 16, "chip", center=True)]
        if card.listening:
            body = [body[0], note(view["prompt"], 17, "ink", center=True),
                    button("重播", lambda: self.listen(card, token, False))]
            if card.axis == "rule":
                body.append(beat_line(card.entry.mora, card.span, hide=True))
        status = u.label("", size=13, color=u.MUTED)
        field = None
        frame = None

        def active():
            return (frame is not None and self.view is frame and self.attached()
                    and self.app.page == "verb_question")

        def save(widget, **kwargs):
            if active():
                value = widget.value or ""
                if len(value) > 256:
                    status.text = "输入过长，请缩短后再提交"
                    return
                self.practice.draft(token, value, getattr(widget, "spelling_mode", view["method"]))

        def submit(*args, reveal=False, **kwargs):
            if not active():
                return
            value = (field.value if field is not None else view["draft"]) or ""
            if not reveal and field is not None:
                ok, value = prepare_submission(question, value, status, field=field)
                if not ok:
                    return
                if not card.foreign and answer_input.has_latin(value):
                    status.text = "请补全罗马音"
                    return
                save(field)
            try:
                event = self.practice.answer(token, value, reveal=reveal)
            except ValueError as exc:
                status.text = str(exc)
                return
            if event:
                if field is not None:
                    u.dismiss_keyboard(field)
                self.show()

        actions = u.row(mark(button("跳过", skip, quiet=True), advance="more"),
                        mark(button("不知道", lambda: submit(reveal=True)), advance="reveal"),
                        mark(button("提交", submit, primary=True), advance="submit", weight=2))
        if card.choices:
            def pick(value):
                if active():
                    self.practice.draft(token, "" if view["draft"] == value else value, "choice")
                    self.show()
            keys = [button(k, lambda k=k: pick(k), selected=k == view["draft"]) for k in card.choices]
            body.append(status)
            body.extend(pinned(row) for row in row_buttons(keys, cols=2))
            body.append(pinned(actions))
        else:
            if card.foreign:
                question = dict(id=token, prompt=card.prompt, input_mode="text")
            else:
                question = answer_input.JapaneseBlank(token, card.prompt, (list(card.answers), []))
            spelling = (view["method"], view["method"]) if TAP in inputs(card) else None
            field, controls = answer_controls(u, question, view["draft"], save, active,
                                              system_japanese=card.foreign, on_submit=submit,
                                              saved_script="katakana", spelling=spelling, submit_control=actions,
                                              native_rows=u.current_platform == "android")
            body.extend((*controls, status))
        self.page("verb_question", *body, token=token)
        frame = self.view
        if field is not None:
            u.focus_answer(field, active)


def beat_line(beats, span, *, hide=False):
    text, marks = "", []
    for i, beat in enumerate(beats):
        if text:
            text += " · "
        start = len(text)
        highlight = span[0] <= i < span[1]
        text += "［　］" if highlight and hide else beat
        if highlight:
            marks.append([start, len(text), "target"])
    return note(text, 24, "ink", marks=marks, center=True)

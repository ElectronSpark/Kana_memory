"""Optional tutorial and per-lesson rounds, sharing the free drill's answer flow."""
from dataclasses import asdict

from .. import ui_components as u
from ..furigana_ui import furigana_block
from . import coverage, mastery, runtime, session, track, tutorial
from .forms import LABELS, inflect, ruby
from .ui import Drill, button, pinned

ORDER = tuple(LABELS)


def open_track(owner):
    try:
        progress = runtime.load_track(owner.app)
    except ValueError:
        owner.app.alert("无法读取支线进度，原记录已保留。")
        return
    try:
        lessons = tutorial.installed()
    except ValueError:
        lessons = {}
        owner.app.alert("教程数据不完整，仍可查看速查和练习。")
    runtime.enter_track(Branch(owner, progress, lessons))


def pair(app, source, source_kana, target, target_kana, note=""):
    segments = ruby(source, source_kana) + [{"surface": " → "}] + ruby(target, target_kana)
    result = [furigana_block(app, segments, size=20, bold=True)[0]]
    if note:
        result.append(u.label(note, size=14))
    return result


class Branch(Drill):
    def __init__(self, owner, progress, lessons):
        super().__init__(owner.app, owner.state, owner.mode, bank=owner.bank, option_type=type(owner.options))
        self.owner = owner
        self.title = owner.title
        self.play_label = owner.play_label
        self.progress = progress
        self.lessons = lessons

    @property
    def key(self):
        return self.progress["current"]

    @property
    def item(self):
        return track.entry(self.progress, self.key)

    def store_item(self, key, item):
        if self.app._verb_drill is not self:
            return False
        progress = track.put(self.progress, key, item)
        try:
            runtime.persist(self, progress, self.track_key, item["practice"])
        except Exception:
            self.app.alert("支线进度未保存，请重试。")
            return False
        self.progress = progress
        self.state = item["practice"]
        return True

    track_key = track.KEY

    def save(self, state):
        return self.store_item(self.key, track.record(self.item, state, self.index))

    def back(self):
        if self.app.page == "verb_track":
            self.app._verb_drill = self.owner
            self.owner.setup()
        elif self.app.page == "verb_chapter":
            self.menu()
        else:
            self.setup()

    def menu(self):
        read, done = track.status(self.progress, self.lessons)
        summary = f"起步达标 {done}/{len(ORDER)}"
        if self.lessons:
            summary = f"已读 {read}/{len(ORDER)} · " + summary
        controls = [u.label("每课答对 5 个不同动词即起步达标。规则复核与自由练习共用，不影响主线。", size=15)]
        for n, key in enumerate(ORDER, 1):
            item = track.reading(track.entry(self.progress, key), self.lessons.get(key))
            mark = ""
            if key in self.lessons:
                mark = "已读 · " if item["read"] else "阅读中 · " if item["section"] else ""
            count = len(item["words"])
            text = f"{n:02d}   {LABELS[key]}　{mark}{count}/{track.GOAL}"
            controls.append(button(text, lambda k=key: self.enter(k), selected=key == self.key))
        action = "继续" if self.progress["lessons"] else "开始"
        controls.append(pinned(button(f"{action} · {LABELS[self.key]}", lambda: self.enter(self.key), primary=True)))
        self.screen("verb_track", *controls, title="活用支线", subtitle=summary)

    def enter(self, key):
        item = track.reading(track.entry(self.progress, key), self.lessons.get(key))
        if self.store_item(key, item):
            self.setup()

    def setup(self):
        key, item = self.key, self.item
        lesson = self.lessons.get(key)
        controls = []
        if lesson:
            label = "重读" if item["read"] else "继续阅读" if item["section"] else "阅读教程"
            controls.append(button(f"{label} · {lesson['title']}", self.read))
        controls.append(u.label("词形速查", bold=True))
        for v in self.bank.verbs:
            if v.word in ("読む", "食べる", "する", "来る"):
                src = inflect(v, "masu" if key == "base" else "base")
                dst = inflect(v, key)
                controls.extend(pair(self.app, src.written, src.kana, dst.written, dst.kana))
        count = len(item["words"])
        stats = self.state["counts"]
        attempts = sum(stats.values())
        correct = sum(n for k, n in stats.items() if k.endswith("|correct"))
        controls.append(u.label(f"已答对 {count}/{track.GOAL} 个不同动词 · 累计正确 {correct}/{attempts}", size=16))
        controls.append(u.label("填整个词。查看原形或听音后改看文字不计入达标数。", size=14))
        current = self.state["round"]
        pending = current and current["pos"] < len(current["keys"])
        if pending:
            label = f"继续练习 · {current['pos']+1}/{len(current['keys'])}"
        else:
            label = "再练 5 题" if attempts else "开始练习 · 5 题"
        controls.append(button("支线目录", self.menu, quiet=True))
        self.add_checks(controls, pending, count == track.GOAL)
        if count == track.GOAL and ORDER[-1] != key:
            controls.append(button("下一课", self.next_lesson))
        controls.append(pinned(button(label, self.resume if pending else self.practice, primary=True)))
        self.screen("verb_chapter", *controls, title=LABELS[key],
                    subtitle=f"活用支线 · 第 {ORDER.index(key)+1} 课")

    def chapter_options(self):
        return track.options(self.key, self.owner.options)

    def add_checks(self, controls, pending, passed):
        opts = self.chapter_options()
        pool = list(self.bank.cards(opts))
        plan = runtime.plan(self)
        total, done, verified, weak, missing = coverage.checks(pool, plan)
        if not total:
            return
        status = "起步达标" if passed else "起步中"
        controls.append(u.label(f"{status} · 规则独答 {done}/{total} · 隔日换词 {verified}", size=15))
        if weak:
            controls.append(u.label(f"{weak} 项待巩固，原达标进度保留。", size=14))
        if pending or not passed:
            return
        cards = coverage.supplement(missing, plan, self.rng)
        if cards:
            labels = []
            for card in cards:
                row = mastery.family(card)
                labels.append(coverage.NAMES.get(row, row) + " " + card.label)
            controls.append(button(f"补练 {len(cards)} 题 · " + "、".join(labels),
                                   lambda: self.supplement(opts, cards, pool)))
        controls.append(u.label("按当前出题方式统计。用键盘独答，隔日换词再确认。补练可跳过。", size=14))

    def supplement(self, opts, cards, pool):
        state = dict(self.state, options=asdict(opts))
        if self.save(session.start(state, cards, self.mode, opts)):
            self.index = {c.key: c for c in pool}
            self.show()

    def practice(self):
        try:
            state, index = track.start(self.item, self.key, self.owner.options, self.bank, self.rng, self.mode, runtime.plan(self))
        except ValueError:
            self.app.alert("当前词库没有可用的练习。")
            return
        if self.save(state):
            self.index = index
            self.show()

    def next_lesson(self):
        self.enter(ORDER[ORDER.index(self.key)+1])

    def finish_button(self):
        if len(self.item["words"]) == track.GOAL and self.key != ORDER[-1]:
            return button("下一课", self.next_lesson, primary=True)
        return button("查看本课进度", self.setup, primary=True)

    def read(self):
        item = self.item
        lesson = self.lessons[self.key]
        sections, pos = lesson["sections"], item["section"]
        section = sections[pos]
        controls = [u.label(section["heading"], size=21, bold=True), u.label(section["body"], size=17)]
        for example in section["examples"]:
            controls.extend(pair(self.app, **example))

        def move(to):
            if self.app.page != "verb_read" or self.item is not item:
                return
            done = to == len(sections)
            updated = dict(item, section=0 if done else to, read=done or item["read"])
            if self.store_item(self.key, updated):
                self.setup() if done else self.read()

        actions = [button("上一节", lambda: move(pos-1))] if pos else []
        actions.append(button("读完本课" if pos+1 == len(sections) else "下一节",
                              lambda: move(pos+1), primary=True))
        controls.append(pinned(u.row(*actions)))
        self.screen("verb_read", *controls, title=lesson["title"], subtitle=f"第 {pos+1}/{len(sections)} 节")

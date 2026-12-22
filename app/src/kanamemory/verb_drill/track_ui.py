"""Optional tutorial and per-lesson rounds, sharing the free drill's answer flow."""
from dataclasses import asdict

from .. import ui_components as u
from . import contrast, coverage, mastery, route, runtime, session, track, tutorial
from .forms import LABELS
from .ui import Drill, button, pinned


def open_track(owner, *, render=True):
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
    branch = Branch(owner, progress, lessons)
    if render:
        runtime.enter_track(branch)
    return branch


def pair(app, source, source_kana, target, target_kana, note=""):
    from .surface import note as label
    left, right = contrast.differences(source, target)
    text = source + " → " + target
    offset = len(source) + 3
    marks = left + [[a + offset, b + offset, role] for a, b, role in right]
    readings = contrast.reading_ranges(source, source_kana)
    readings.extend([a + offset, b + offset, base, sound]
                    for a, b, base, sound in contrast.reading_ranges(target, target_kana))
    result = [label(text, 20, "ink", bold=True, marks=marks, readings=readings)]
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
        from ..verb_drill.route_ui import timeline
        timeline(self)

    def enter(self, key, *, render=True):
        item = track.reading(track.entry(self.progress, key), self.lessons.get(key))
        saved = self.store_item(key, item)
        if saved and render:
            self.setup()
        return saved

    def setup(self):
        from . import lesson_ui
        from .surface import note
        count = len(self.item["words"])
        stats = self.state["counts"]
        attempts = sum(stats.values())
        correct = sum(n for k, n in stats.items() if k.endswith("|correct"))
        details = [note(f"已答对 {count}/{track.GOAL} 个不同动词 · 累计正确 {correct}/{attempts}", 16, "ink"),
                   note("查看原形或听音后改看文字不计入达标数。", 14)]
        lesson_ui.chapter(self, LABELS[self.key], lambda ro: lesson_ui.verb_examples(self, self.key, ro),
                          details, count == track.GOAL, guidance=lesson_ui.RULES[self.key], again=bool(attempts))

    def chapter_options(self, key=None):
        return track.options(key or self.key, self.owner.options)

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
        else:
            self.setup()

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
        from .route_ui import open_step
        pending, step, _, _ = runtime.recommendations(self, runtime.plan(self))
        open_step(self, pending[0] if pending else step, inspect=True)

    def finish_button(self):
        if len(self.item["words"]) == track.GOAL:
            return button("按路线继续", self.next_lesson, primary=True)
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
        self.bind_pages(pos, len(sections), move)

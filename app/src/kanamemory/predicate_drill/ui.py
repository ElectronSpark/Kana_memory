"""Predicate-specific configuration and credit. Rendering, audio and editing use the shared drill."""
from dataclasses import asdict, replace

from .. import content_pack, ui_components as u
from ..verb_drill import runtime, session, track, tutorial
from ..verb_drill.bank import BLANKS, MEDIA, SCRIPTS
from ..verb_drill.track_ui import Branch, pair
from ..verb_drill.ui import Drill, button, pinned, row_buttons
from . import progress
from .bank import Options, installed_bank, source_for
from .forms import CHAPTERS, GROUPS, LABELS, SOURCES, targets, variants


class PredicateDrill(Drill):
    play_label = "播放原题"

    def __init__(self, app, section, mode):
        self.section = section
        self.title = runtime.SECTIONS[section]
        self.settings_key = progress.key_for(section, "drill")
        default = progress.empty(Options(groups=progress.BRANCHES[section]))
        state = runtime.load_setting(app, self.settings_key, default)
        super().__init__(app, state, mode, bank=installed_bank(), option_type=Options)

    def open_track(self):
        key = progress.key_for(self.section, "track")
        try:
            data = runtime.load_setting(self.app, key, {"current": "01", "lessons": {}})
        except ValueError:
            return self.app.alert("无法读取支线进度，原记录已保留。")
        try:
            doc = content_pack.load_core_namespace("predicate_tutorial")
            if doc is not None:
                tutorial.validate(doc, CHAPTERS)
        except ValueError:
            doc = None
            self.app.alert("教程数据不完整，仍可查看速查和练习。")
        branch = PredicateBranch(self, data, doc["lessons"] if doc else {})
        runtime.enter_track(branch)

    def select(self, pool):
        return progress.select(pool, self.options.count, self.rng, plan=runtime.plan(self))

    def options_page(self, key):
        opts = self.options
        labels = targets(opts.groups)
        source = key == "sources"
        if source:
            labels = {"auto": SOURCES["auto"], **labels}
        selected = getattr(opts, key)

        def toggle(k):
            if source:
                return self.choose(key, (k,))
            values = tuple(v for v in labels if (v in selected) != (v == k))
            if not values:
                return self.app.alert("至少保留一个目标。")
            self.set_targets(values)

        items = [button(("✓ " if k in selected else "") + v, lambda k=k: toggle(k),
                        selected=k in selected) for k, v in labels.items()]
        controls = row_buttons(items, 2)
        if not source:
            controls.append(pinned(u.row(button("只留首选", lambda: self.set_targets(selected[:1])),
                                         button("完成", self.setup, primary=True))))
        self.screen("verb_options", *controls, title="给出的形式" if source else "目标形式",
                    subtitle="自动对照会避开原样抄写" if source else "可多选")

    def set_targets(self, values):
        opts = replace(self.options, targets=values)
        if self.save({**self.state, "options": asdict(opts)}):
            self.options = opts
            self.options_page("targets")

    def scope(self, groups):
        valid = targets(groups)
        src = self.options.sources[0]
        opts = replace(self.options, groups=groups, sources=(src if src in valid else "auto",),
                       targets=tuple(k for k in self.options.targets if k in valid) or ("neg", "past"))
        if self.save({**self.state, "options": asdict(opts)}):
            self.options = opts
            self.setup()

    def setup(self):
        opts = self.options
        pool = list(self.bank.cards(opts))
        r = self.state["round"]
        pending = r and r["pos"] < len(r["keys"])
        controls = [self.tabs(), button(f"{self.title}支线 · 分课学习与进度", self.open_track)]
        if pending:
            controls.append(button(f"继续上次练习 · {r['pos']+1}/{len(r['keys'])}", self.resume, primary=True))

        def pick(name, choices):
            return u.row(*(button(str(label), lambda k=k: self.choose(name, k),
                                  selected=getattr(opts, name) == k) for k, label in choices.items()))

        scopes = {progress.BRANCHES[self.section]: self.title, tuple(GROUPS): "三类对照"}
        if self.section == "adjective":
            scopes = {("i", "na"): "两类", ("i",): "い形", ("na",): "な形", tuple(GROUPS): "三类对照"}
        controls.extend((u.label("自由练习", bold=True),
                         u.row(*(button(label, lambda g=g: self.scope(g), selected=opts.groups == g)
                                 for g, label in scopes.items())), pick("medium", MEDIA)))
        if opts.medium != "audio":
            controls.append(pick("script", SCRIPTS))
        labels = " · ".join(LABELS[t] for t in opts.targets[:2])
        if len(opts.targets) > 2:
            labels += f" 等 {len(opts.targets)} 种"
        controls.extend((button("从　" + SOURCES[opts.sources[0]] + "  ›", lambda: self.options_page("sources")),
                         button("变成　" + labels + "  ›", lambda: self.options_page("targets")),
                         pick("blank", BLANKS), pick("count", {n: f"{n} 题" for n in (5, 10, 20)}),
                         button("提示词类 · " + ("开" if opts.hints else "关"),
                                lambda: self.choose("hints", not opts.hints), quiet=True)))
        count = min(opts.count, len({session.signature(c) for c in pool}))
        missing = [LABELS[k] for k in opts.targets if not any(c.target == k for c in pool)]
        if not count:
            controls.append(u.label("没有合适的题。试试自动对照、整个词或其他目标。"))
        elif missing:
            controls.append(u.label("当前条件无法练习 " + "、".join(missing), size=14))
        action = "重新开始" if pending else "开始练习"
        controls.append(pinned(button(f"{action} · 最多 {count} 题", lambda: self.begin(pool, pending),
                                      primary=True, enabled=bool(pool))))
        self.screen("verb_setup", *controls)


class PredicateBranch(Branch):
    def __init__(self, owner, data, lessons):
        super().__init__(owner, data, lessons)
        self.section = owner.section
        self.track_key = progress.key_for(self.section, "track")
        self.units = progress.lessons(self.section)

    @property
    def item(self):
        return progress.entry(self.progress, self.key, self.section)

    def save(self, state):
        return self.store_item(self.key, progress.record(self.item, state, self.index))

    def enter(self, key):
        item = progress.entry(self.progress, key, self.section)
        if self.store_item(key, track.reading(item, self.lessons.get(key))):
            self.setup()

    def menu(self):
        controls = [u.label("每课练 5 个不同读音的词，覆盖本课各目标。两类形容词都适用时各练至少 2 个。", size=15)]
        done = read = 0
        for i, (k, required) in enumerate(self.units.items(), 1):
            raw = progress.entry(self.progress, k, self.section)
            item = track.reading(raw, self.lessons.get(k))
            count, passed = progress.summary(item, required)
            done += passed
            read += int(k in self.lessons and item["read"])
            mark = "达标" if passed else f"{min(count, 5)}/5"
            if k in self.lessons and item["read"]:
                mark += " · 已读"
            controls.append(button(f"{i:02d}  {CHAPTERS[k]}　{mark}", lambda k=k: self.enter(k), selected=k == self.key))
        action = "继续" if self.progress["lessons"] else "开始"
        controls.append(pinned(button(action + " · " + CHAPTERS[self.key], lambda: self.enter(self.key), primary=True)))
        summary = f"起步达标 {done}/{len(self.units)}"
        if self.lessons:
            summary += f" · 已读 {read}/{len(self.units)}"
        self.screen("verb_track", *controls, title=self.title + "支线", subtitle=summary)

    def setup(self):
        item = self.item
        required = self.units[self.key]
        lesson = self.lessons.get(self.key)
        controls = []
        if lesson:
            label = "重读" if item["read"] else "继续阅读" if item["section"] else "阅读教程"
            controls.append(button(f"{label} · {lesson['title']}", self.read))
        controls.append(u.label("词形速查", bold=True))
        for target in required:
            controls.append(u.label(LABELS[target], size=16, bold=True))
            for group in progress.BRANCHES[self.section]:
                terms = [t for t in self.bank.terms if t.group == group and variants(t, target)]
                if not terms:
                    continue
                term = next((t for t in terms if t.word in ("高い", "静か", "学生")), terms[0])
                src = variants(term, source_for("auto", target))[0]
                answers = variants(term, target)
                dst = answers[0]
                controls.extend(pair(self.app, src.written, src.kana, dst.written, dst.kana,
                                     "也可用 " + "、".join(f.written for f in answers[1:]) if len(answers) > 1 else ""))
        total, passed = progress.summary(item, required)
        typed = sum(bool(v & progress.TYPED) for v in item["credits"].values())
        heard = sum(bool(v & progress.HEARD) for v in item["credits"].values())
        evidence = f"{typed} 项" if typed else "未验证"
        controls.append(u.label(f"已练对 {total} 词 · 独立输入 {evidence} · 听音 {heard} 项", size=15))
        if not passed:
            covered = {k.split("|")[2] for k in item["credits"]}
            missing = [LABELS[t] for t in required if t not in covered]
            if missing:
                controls.append(u.label("待练 " + "、".join(missing), size=14))
        controls.append(button("支线目录", self.menu, quiet=True))
        r = item["practice"]["round"]
        pending = r and r["pos"] < len(r["keys"])
        self.add_checks(controls, pending, passed)
        if passed and self.key != tuple(self.units)[-1]:
            controls.append(button("下一课", self.next_lesson))
        label = f"继续练习 · {r['pos']+1}/{len(r['keys'])}" if pending else "开始练习 · 5 题"
        controls.append(pinned(button(label, self.resume if pending else self.practice, primary=True)))
        self.screen("verb_chapter", *controls, title=CHAPTERS[self.key], subtitle=self.title + " · 填整个词")

    def chapter_options(self):
        return Options(groups=progress.BRANCHES[self.section], targets=self.units[self.key], count=progress.GOAL,
                       script=self.owner.options.script, medium=self.owner.options.medium)

    def practice(self):
        opts = self.chapter_options()
        pool = list(self.bank.cards(opts))
        if not pool:
            return self.app.alert("当前词库没有合适的练习。")
        cards = progress.select(pool, progress.GOAL, self.rng, self.item["credits"], runtime.plan(self))
        state = progress.empty(opts)
        state["counts"] = self.state["counts"]
        if self.save(session.start(state, cards, self.mode, opts)):
            self.index = {c.key: c for c in pool}
            self.show()

    def next_lesson(self):
        order = tuple(self.units)
        self.enter(order[order.index(self.key)+1])

    def finish_button(self):
        if progress.summary(self.item, self.units[self.key])[1] and self.key != tuple(self.units)[-1]:
            return button("下一课", self.next_lesson, primary=True)
        return button("查看本课进度", self.setup, primary=True)

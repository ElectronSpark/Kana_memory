"""Android verb drill controller. It owns no course bindings or practice lanes."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, replace
from random import Random

from .. import ui_components as u
from ..furigana_ui import furigana_block
from ..ui_components import mark_native_answer as mark
from . import runtime, session
from .bank import FILL_MODES, CUES, MEDIA, SCRIPTS, Options, installed_bank
from .cue import target_label
from .forms import GROUPS, LABELS, ruby
from .speech import autoplay_cue, autoplay_solution


def button(text, fn, *, primary=False, selected=False, quiet=False, enabled=True):
    b = u.button(text, lambda w, **kw: fn(), primary=primary, selected=selected, flex=1, multiline=True)
    b.enabled = enabled
    style = "primary" if primary else "quiet" if quiet else "secondary"
    return mark(b, style=style, selected=selected, size=15)


def pinned(control):
    control._native_answer_dock = control._native_answer_pin = True
    return control


def word(app, text, kana="", size=25, *, target="", operation=""):
    segments = ruby(text, kana)
    if operation:
        # Only the source participates in reading alignment. Wrap the arrow with its goal.
        segments.append({"surface": " -> " + operation, "size": round(size * .8),
                         "keep_together": True})
    elif target:
        # A native ruby flow fills the entire row. Keep its target inside it.
        segments.append({"surface": "  → " + target})
    return furigana_block(app, segments, bold=True, size=size)[0]


def row_buttons(items, cols=3):
    return [u.row(*items[i:i+cols]) for i in range(0, len(items), cols)]


def _resume_label(r):
    total = len(r["keys"])
    answered = len(r["results"])
    action = "查看结果" if answered > r["pos"] else "继续作答"
    return f"{action} · {r['pos'] + 1}/{total} · 待答 {total - answered} 题"


def _restart_preview(r, options, pool):
    def names(targets):
        return "、".join(LABELS.get(key, "未知") for key in targets) or "未记录"

    remaining = len(r["keys"]) - len(r["results"])
    old = Options(**r["options"])
    distinct = len({session.signature(c) for c in pool})
    changes = []
    for key, title, labels in (
        ("groups", "组别", GROUPS), ("sources", "给出形态", LABELS),
        ("targets", "目标形态", LABELS), ("medium", "练习方式", MEDIA),
        ("script", "写法", SCRIPTS), ("cue", "题面", CUES), ("blank", "填法", FILL_MODES),
        ("hints", "含易混动词", {True: "开", False: "关"}), ("count", "题数", {}),
    ):
        before, after = getattr(old, key), getattr(options, key)
        if before == after:
            continue
        if key in ("groups", "sources", "targets"):
            before, after = ("、".join(labels[k] for k in values) for values in (before, after))
        else:
            before, after = labels.get(before, before), labels.get(after, after)
        changes.append(f"{title}：{before} → {after}")
    return "\n".join([
        f"原轮目标：{names(old.targets)} · 待答 {remaining} 题",
        f"新轮目标：{names(options.targets)} · 设置 {options.count} 题 · 可出 {min(options.count, distinct)} 题",
        f"去重后共 {distinct} 题", *(changes or ["练习选项不变"]),
    ])


def _paired_restart_preview(r, options, pool):
    old = r.get("options") or {}
    directions = options.available_directions
    topics = {"all": "综合", **options.topics}

    def describe(direction, topic):
        return (f"方向：{directions.get(direction, '未记录')} · "
                f"重点：{topics.get(topic, '未记录')}")

    total = len(r["keys"])
    count = min(options.count, len({session.signature(c) for c in pool}))
    return (f"原轮{describe(old.get('direction'), old.get('topic'))} · "
            f"共 {total} 题 · 待答 {total - len(r['results'])} 题\n"
            f"新轮{describe(options.direction, options.topic)} · "
            f"设置 {options.count} 题 · 可出 {count} 题")


class Drill:
    title = "动词活用"
    section = "verb"
    play_label = "播放动词"
    settings_key = session.KEY

    def __init__(self, app, state, mode, *, bank=None, option_type=Options):
        self.app = app
        self.bank = installed_bank() if bank is None else bank
        self.state = state
        self.mode = mode
        self.index = {}
        self.options = option_type(**self.state["options"])
        self.view = None
        self.round_back = None
        self.rng = Random()

    def save(self, state):
        try:
            runtime.persist(self, state, self.settings_key)
        except Exception:
            self.app.alert("专项进度未保存，请重试。")
            return False
        self.state = state
        return True

    def back(self):
        self.setup()

    def home(self):
        runtime.open_drill(self.app)

    def bind_pages(self, position, count, move):
        """Only browse real pages. Starting practice and finishing a lesson require a tap."""
        from .. import swipe_runtime
        view = self.view

        def step(direction):
            target = position + direction
            if self.view is not view or self.app._verb_drill is not self or not 0 <= target < count:
                return False
            move(target)
            return self.view is not view

        swipe_runtime.bind(self.app, step if count > 1 else None)

    def open_track(self, *, render=True):
        from .track_ui import open_track
        return open_track(self, render=render)

    def update(self, **values):
        return self.save({**self.state, "round": {**self.state["round"], **values}})

    def question_span(self, r):
        return 0, len(r["keys"])

    def next_label(self, r):
        return "查看结果" if r["pos"] + 1 == len(r["keys"]) else "下一题"

    def screen(self, name, *widgets, subtitle="", identity=None, title=None, on_back=None, solution=None):
        if name == "verb_question":
            from .surface import note
            r = self.state["round"]
            start, total = self.question_span(r)
            from ..answer_feedback import drill_progress
            states = drill_progress(r["results"][start:])
            counter = note(subtitle, 13, center=True)
            summary = "，".join(f"{name}{states.count(key)}题" for key, name in (
                ("c", "答对"), ("x", "答错"), ("r", "查看答案"), ("s", "跳过"), ("u", "未评分"),
            ) if key in states)
            if summary:
                u.describe_android(counter, f"{subtitle}，{summary}")
            card = self.index[r["keys"][r["pos"]]]
            from .question_ui import help_text
            progress = u.row(note(subtitle, 12, "progress", total=total, states=states, weight=5,
                                  answerHelp=help_text(card, r)),
                             counter)
            widgets = (progress, *widgets)
            if card.script == "audio":
                title = "听音还原" if getattr(card, "card", card).target in ("base", "plain") else "听音练习"
            else:
                title = "局部填空" if card.blank in ("tail", "change") else self.title
            subtitle = ""
        elif name == "verb_result":
            title = "作答结果"
        if name in ("verb_question", "verb_result"):
            on_back = on_back or self.round_back
        elif name in ("verb_done", "verb_chapter", "verb_track"):
            self.round_back = None
        self.on_back = on_back
        self.view = object()
        self.app.screen(name, title or self.title, *widgets, subtitle=subtitle, answer_id=identity)
        if name == "verb_result" and solution:
            autoplay_solution(self, solution, identity)

    def tabs(self):
        from . import route_ui
        return u.row(button("切换专项", lambda: route_ui.switch(self, settings=True), quiet=True),
                     button("自由练习", self.open_free, quiet=True))

    def open_free(self):
        from ..free_drill.ui import FreeDrill
        try:
            drill = FreeDrill(self.app, self.mode)
        except ValueError:
            return self.app.alert("自由练习记录无效，已保留原记录。")
        self.app._verb_drill = drill
        drill.setup()
        return drill

    def _settings_page(self):
        """Bind actions to the page and the round shown when it was rendered."""
        state, options = self.state, self.options
        snapshot = deepcopy(state["round"])
        view = None

        def guard(action):
            def run():
                if (view is not None and self.view is view and getattr(self.app, "_verb_drill", self) is self
                        and getattr(self.app, "page", "verb_options") == "verb_options"
                        and self.state is state and self.options == options
                        and self.state["round"] == snapshot):
                    return action()
            return run

        def control(text, action, **kwargs):
            return button(text, guard(action), **kwargs)

        def render(*widgets, on_back=None, **kwargs):
            nonlocal view
            self.screen("verb_options", *widgets, on_back=guard(on_back or self.back), **kwargs)
            view = self.view

        return control, render

    def _edit_options(self, opts):
        r = self.state["round"]
        if not (r and r["pos"] < len(r["keys"])):
            if not self.save({**self.state, "options": asdict(opts)}):
                return False
        self.options = opts
        return True

    def choose(self, key, value):
        opts = replace(self.options, **{key: value})
        if type(self) is Drill:
            if self._edit_options(opts):
                self.setup()
            return
        preferences = asdict(opts)
        if self.section == "number" and key != "groups":
            # Route focus is temporary until the user changes groups.
            preferences["groups"] = self.state["options"]["groups"]
        if self.save({**self.state, "options": preferences}):
            self.options = opts
            self.setup()

    def options_page(self, key):
        button, render = self._settings_page()
        labels = GROUPS if key == "groups" else LABELS
        selected = getattr(self.options, key)
        title = dict(groups="动词组别", sources="给出的形态", targets="目标形态")[key]

        def toggle(value):
            values = tuple(k for k in labels if (k in selected) != (k == value))
            if not values:
                return self.app.alert("至少选择一项。")
            opts = replace(self.options, **{key: values})
            if self._edit_options(opts):
                self.options_page(key)

        keys = [button(("✓ " if k in selected else "") + v, lambda k=k: toggle(k),
                       selected=k in selected) for k, v in labels.items()]
        render(*row_buttons(keys, 2),
               pinned(button("完成", self.more_setup if key == "groups" else self.setup, primary=True)),
               title=title, subtitle="可多选")

    def _discard_changes(self):
        self.options = Options(**self.state["round"]["options"])
        self.setup()

    def setup(self, *, preview=False, sample_index=0):
        button, render = self._settings_page()
        opts = self.options
        pool = list(self.bank.cards(opts))
        distinct = {}
        for card in pool:
            distinct.setdefault(session.signature(card), card)
        samples = list(distinct.values())
        count = min(opts.count, len(samples))
        r = self.state["round"]
        pending = r and r["pos"] < len(r["keys"])

        def track():
            if pending:
                self.options = Options(**r["options"])
            self.open_track()

        controls = [self.tabs(), button("活用支线 · 分课学习与进度", track)]
        changed = pending and opts != Options(**r["options"])
        if pending:
            controls.append(button(_resume_label(r), self.resume, primary=True))
            if not pool:
                controls.append(u.label(_restart_preview(r, opts, pool)))
            if changed:
                controls.append(button("取消变更", self._discard_changes, quiet=True))
        if pool:
            if not 0 <= sample_index < len(samples):
                sample_index, preview = 0, False
            c = samples[sample_index]
            left = "听音" if c.script == "audio" else c.prompt
            cue = word(self.app, left, c.given.kana if c.script == "ruby" else "", 21, operation=target_label(c))
            sample = c.left + "［　］" + c.right
            if preview:
                sample = c.result.written
            controls.append(cue)
            sample_buttons = [button(sample, lambda: self.setup(preview=not preview, sample_index=sample_index))]
            if c.script == "audio":
                sample_buttons.append(button("试听", lambda: self.app.speak_text(c.given.kana), quiet=True))
            controls.append(u.row(*sample_buttons, button("隐藏答案" if preview else "看答案",
                                                         lambda: self.setup(preview=not preview, sample_index=sample_index), quiet=True)))
            if len(samples) > 1:
                controls.append(u.row(
                    button("上一例", lambda: self.setup(sample_index=sample_index - 1),
                           quiet=True, enabled=sample_index > 0),
                    u.label(f"样题 {sample_index + 1}/{len(samples)}", size=13),
                    button("下一例", lambda: self.setup(sample_index=sample_index + 1),
                           quiet=True, enabled=sample_index + 1 < len(samples)),
                ))
        else:
            controls.append(u.label("没有可练的组合。请更换来源或目标形态，或选择整个词。"))
            controls.append(button("恢复可练组合", self.defaults))

        def picker(key, labels, unavailable=()):
            return u.row(*(button(("✓ " if getattr(opts, key) == k else "") + label,
                                  lambda k=k: self.choose(key, k), selected=getattr(opts, key) == k,
                                  enabled=k not in unavailable) for k, label in labels.items()))

        def multi(title, key, labels):
            values = getattr(opts, key)
            text = " · ".join(labels[v] for v in values[:3])
            if len(values) > 3:
                text += f" 等 {len(values)} 种"
            return button(f"{title}　{text}  ›", lambda: self.options_page(key))

        head = opts.cue == "head"
        controls.append(picker("medium", MEDIA, ("audio", "mixed") if head else ()))
        if opts.medium != "audio":
            controls.append(picker("script", SCRIPTS, ("kana",) if head else ()))
        conflict = opts.medium != "text" or opts.script == "kana"
        controls.append(picker("cue", CUES, ("head",) if conflict else ()))
        if conflict or head:
            controls.append(u.label("只给汉字限文字题，需选原写法或带注音。", size=13))
        if not head:
            controls.append(multi("从", "sources", LABELS))
        controls.extend((multi("变成", "targets", LABELS), picker("blank", FILL_MODES),
                         button("更多设置 · 组别、易混动词与题数", self.more_setup, quiet=True)))
        if opts.blank == "auto":
            controls.append(u.label("优先补词尾，容易泄露答案时改填整个词。", size=13))
        missing = [GROUPS[g] for g in opts.groups if not any(c.verb.group == g for c in pool)]
        if missing:
            controls.append(u.label("当前组合不含" + "、".join(missing) + "动词", size=13))
            if not head and (not opts.hints or opts.blank != "auto"):
                controls.append(button("启用自动填法并纳入易混动词", self.auto_fill, quiet=True))
        if pool and not head:
            absent = [LABELS[key] for key in opts.sources if not any(c.source == key for c in pool)]
            if absent:
                controls.append(u.label("无题的给出形态：" + "、".join(absent), size=13))
        unavailable = [LABELS[t] for t in opts.targets if not any(c.target == t for c in pool)]
        if pool and unavailable:
            controls.append(u.label("当前条件无法练习 " + "、".join(unavailable), size=13))
        if opts.medium == "mixed" and pool and not any(c.script == "audio" for c in pool):
            controls.append(u.label("这些条件下仅有文字题。", size=13))
        if pool and count < opts.count:
            controls.append(u.label(f"设定 {opts.count} 题 · 去重后仅有 {count} 道不同的题目", size=13))
        start = "重新开始" if pending else "开始练习"
        controls.append(pinned(button(f"{start} · {count} 题", lambda: self.begin(pool, pending),
                                      enabled=bool(count), primary=True)))
        render(*controls, on_back=self._discard_changes if changed else self.home)

    def _topic_button(self, key, label):
        opts = self.options
        available = any(self.bank.cards(replace(opts, topic=key)))

        def select():
            if not available:
                return self.app.alert("当前方向和练习方式下没有这个重点的题目，请切换方向或选择其他重点。")
            self.choose("topic", key)

        status = "可练" if available else "当前方向暂无题"
        return button(f"{label} · {status}", select, selected=opts.topic == key)

    def paired_setup(self, guidance, records_title):
        from .paired import COUNTS

        opts = self.options
        pool = list(self.bank.cards(opts))
        count = min(opts.count, len({session.signature(c) for c in pool}))
        controls = [self.tabs()]
        r = self.state["round"]
        pending = r and r["pos"] < len(r["keys"])
        if pending:
            controls.append(button(_resume_label(r), self.resume, primary=True))

        def picker(key, items, cols=3):
            controls.extend(row_buttons([button(text, lambda k=k: self.choose(key, k),
                                                selected=getattr(opts, key) == k) for k, text in items.items()], cols))

        directions = opts.available_directions
        picker("direction", directions, 2 if len(directions) == 4 else 3)
        if len(opts.available_media) > 1:
            picker("medium", opts.available_media)
        topics = {"all": "综合", **opts.topics}
        if len(opts.topics) > 8:
            controls.append(button("练习重点 · " + topics[opts.topic] + " ▸", self.paired_topics))
        else:
            controls.append(u.label("练习重点", bold=True))
            controls.extend(row_buttons([self._topic_button(k, text) for k, text in topics.items()], 2))
        picker("count", {n: f"{n} 题" for n in COUNTS})
        controls.append(u.label(guidance, size=14))
        controls.append(button(records_title, self.records, quiet=True))
        if not pool:
            alternatives = []
            for direction, label in directions.items():
                if direction == opts.direction:
                    continue
                trial = replace(opts, direction=direction)
                n = len({session.signature(card) for card in self.bank.cards(trial)})
                if n:
                    alternatives.append((direction, label, n))
            if alternatives:
                def preview():
                    choices = [button(f"{label} · 可用 {n} 题 · 本轮 {min(opts.count, n)} 题",
                                      lambda key=key: self.choose("direction", key))
                               for key, label, n in alternatives]
                    self.screen("verb_options", u.label("保留当前练习重点、方式和题数设置。"),
                                *choices, pinned(button("取消", self.setup)), title="可练方向",
                                on_back=self.setup)

                controls.append(button(f"查看同一重点的可练方向（{len(alternatives)}）", preview))
            else:
                controls.append(u.label("当前重点和练习方式下所有方向均无题，请调整重点或练习方式。"))
        start = "重新开始" if pending else "开始练习"
        controls.append(pinned(button(f"{start} · {count} 题", lambda: self.begin(pool, pending),
                                      enabled=bool(count), primary=True)))
        self.screen("verb_options", *controls, on_back=self.home)

    def paired_topics(self):
        choices = [self._topic_button(k, label) for k, label in self.options.topics.items()]
        self.screen("verb_options", self._topic_button("all", "综合"),
                    *row_buttons(choices, 2), pinned(button("返回", self.setup)), title="练习重点")

    def auto_fill(self):
        opts = replace(self.options, hints=True, blank="auto")
        if self._edit_options(opts):
            self.setup()

    def defaults(self):
        current = self.options
        base = replace(session.defaults(), count=current.count, hints=current.hints)
        # Keep a usable group filter before broadening the selection.
        for groups in (current.groups, base.groups):
            for candidate in (replace(current, groups=groups, sources=base.sources),
                              replace(current, groups=groups, targets=base.targets),
                              replace(current, groups=groups),
                              replace(base, groups=groups)):
                if not any(self.bank.cards(candidate)):
                    continue
                if self._edit_options(candidate):
                    self.setup()
                return
        self.app.alert("仍没有可练的组合，请调整形态或动词组别。")

    def more_setup(self):
        button, render = self._settings_page()
        o = self.options

        def update(**changes):
            opts = replace(o, **changes)
            if self._edit_options(opts):
                self.more_setup()

        render(u.label("本组题数", bold=True),
               *row_buttons([button(str(n), lambda n=n: update(count=n), selected=o.count == n)
                             for n in (5, 10, 12, 20, 30, 60)]),
               button("动词组别 · " + " / ".join(GROUPS[g] for g in o.groups),
                      lambda: self.options_page("groups")),
               button("纳入易混动词 · " + ("开" if o.hints else "关"), lambda: update(hints=not o.hints)),
               u.label("开启后可练仅凭词尾难以分类的动词，题面不提示组别。", size=13),
               pinned(button("完成", self.setup, primary=True)), title="更多设置")

    def begin(self, pool, pending):
        if type(self) is Drill:
            r = self.state["round"]
            if not pool or bool(pending) != bool(r and r["pos"] < len(r["keys"])):
                return
            if pending:
                control, render = self._settings_page()

                render(u.label("重新开始会替换未完成的专项练习，已记录的结果会保留。"),
                       u.label(_restart_preview(r, self.options, pool)),
                       control(_resume_label(r), self.resume), control("返回设置", self._discard_changes),
                       pinned(control("确认重开", lambda: self._start_round(pool), primary=True)),
                       on_back=self._discard_changes)
                return
        if pending:
            describe = _restart_preview if isinstance(self.options, Options) else _paired_restart_preview
            preview = [u.label(describe(self.state["round"], self.options, pool))]
            self.screen("verb_options", u.label("重新开始会替换未完成的专项练习，已记录的结果会保留。"),
                        *preview,
                        button(_resume_label(self.state["round"]), self.resume), button("返回设置", self.setup),
                        pinned(button("确认重开", lambda: self.begin(pool, False), primary=True)))
            return
        self._start_round(pool)

    def _start_round(self, pool):
        cards = self.select(pool)
        if (self.section == "verb" and len(cards) > 1 and cards[0].verb == pool[0].verb
                and cards[-1].verb != cards[0].verb):
            cards.append(cards.pop(0))
        state = session.start(self.state, cards, self.mode, self.options)
        if type(self) is Drill:
            state["options"] = asdict(self.options)
        if self.save(state):
            self.index = {c.key: c for c in pool}
            self.show()

    def select(self, pool):
        return session.choices(pool, self.options.count, self.rng, runtime.plan(self))

    def resume(self):
        r = self.state["round"]
        self.index = self.bank.resume_index(r)
        try:
            session.resolve(self.state["round"], self.index)
        except ValueError as err:
            return self.app.alert(str(err))
        if type(self) is Drill:
            self.options = Options(**r["options"])
        self.show()

    def ask(self, card, identity, subtitle):
        from . import question_ui
        question_ui.ask(self, card, identity, subtitle)

    def result(self, card, identity, subtitle):
        from . import question_ui
        question_ui.result(self, card, identity, subtitle)

    def show(self, *, autoplay=True):
        r = self.state["round"]
        if r["pos"] == len(r["keys"]):
            return self.done()
        card = self.index[r["keys"][r["pos"]]]
        identity = f"{r['id']}.{r['pos']}"
        start, total = self.question_span(r)
        subtitle = f"{r['pos']-start+1} / {total}"
        if len(r["results"]) > r["pos"]:
            e = runtime.plan(self).evidence(card)
            self.compare_rule = bool(e and e.errors >= 2)
            if self.compare_rule:
                subtitle += " · 再看一次变化规律"
            self.result(card, identity, subtitle)
        elif card.script == "audio" and not r["heard"] and not r["text"]:
            from .question_ui import prompt
            self.screen("verb_question", *prompt(self, card, True), button("改看文字", self.as_text),
                        pinned(u.row(button("反馈", lambda: self.app.begin_page_feedback(), quiet=True),
                                     button("跳过", self.skip))),
                        subtitle=subtitle, identity=identity)
            if autoplay:
                self.listen()
        else:
            self.ask(card, identity, subtitle)
            if autoplay:
                autoplay_cue(self, card, identity)

    def listen(self):
        runtime.listen(self)

    def as_text(self):
        if self.update(text=True):
            self.show()

    def skip(self):
        if self.save(session.submit(self.state, self.index, "", skip=True)):
            self.show()

    def next_card(self):
        if self.save(session.advance(self.state)):
            self.show()

    def done(self):
        from .review_ui import summary
        summary(self)

    def finish_button(self):
        return button("新一组", self.setup, primary=True)

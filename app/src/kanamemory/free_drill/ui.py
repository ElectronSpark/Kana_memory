"""A mixed round owns its settings, not nine copies of the answer UI."""
import asyncio
from collections import Counter

from .. import ui_components as u
from ..draft_debounce import create_task_awake
from ..verb_drill import paired, runtime, session
from ..verb_drill import route_ui
from ..verb_drill.surface import footer, heading, link, note, tile
from ..verb_drill.transform_ui import TransformDrill
from ..verb_drill.ui import Drill, button, pinned, row_buttons, word
from . import bank, extensions, guide


class FreeDrill(Drill):
    title = "自由练习"
    section = "free"
    settings_key = bank.KEY
    play_label = "播放原题"

    def __init__(self, app, mode):
        self.room = {}
        state = runtime.load_setting(app, bank.KEY, bank.empty(), lambda s: bank.validate(s, verify_cards=False))
        super().__init__(app, state, mode, bank=bank.Bank(), option_type=bank.Options)

    def setup(self):
        self.round_back = None
        o = self.options
        r = self.state["round"]
        pending = bool(r and r["pos"] < len(r["keys"]))
        controls = []
        if pending:
            controls.append(button(f"继续上次练习 · {r['pos']+1}/{len(r['keys'])}", self.resume))
        if o.focus:
            controls += [u.label(bank.SECTIONS[extensions.section(o.focus)] + " · " +
                                 extensions.LABELS[o.focus], bold=True),
                         button("返回多选", lambda: self.choose("focus", ""))]
        else:
            def toggle(k):
                self.choose("topics", tuple(t for t in bank.SECTIONS if (t in o.topics) != (t == k)))
            all_on = len(o.topics) == len(bank.SECTIONS)
            controls.append(heading(f"专项 · 已选 {len(o.topics)} 项", "清空" if all_on else "全选",
                                    lambda: self.choose("topics", () if all_on else tuple(bank.SECTIONS))))
            controls.extend(row_buttons([tile(name, lambda k=k: toggle(k), k in o.topics, symbol)
                                         for (k, name), symbol in zip(bank.SECTIONS.items(), route_ui.SYMBOLS)]))
        controls.append(u.row(note("出题方式", 17, "ink", bold=True, gap=12),
                              note("文字与声音混合" if o.medium == "mixed" else bank.verbs.MEDIA[o.medium],
                                   13, center=True)))

        def media(k, other):
            def toggle():
                if o.medium != k:
                    self.choose("medium", other if o.medium == "mixed" else "mixed")
            return tile(bank.verbs.MEDIA[k], toggle, selected=o.medium in (k, "mixed"))

        rows, room = bank.preview(o)
        for section, size in rows:
            status = ("准备时核对" if size is None else "无题" if size == 0 else
                      "有题 · 至少 100 题" if size == max(bank.COUNTS) else f"有题 · {size} 题")
            controls.append(note(f"{bank.SECTIONS[section]} · {status}", 14))
        available = ("准备时核对" if room is None else "可选 100 题以上" if room == max(bank.COUNTS)
                     else f"可选 {room} 题")
        count = o.count if room is None else min(room, o.count)

        controls.extend([u.row(media("text", "audio"), media("audio", "text")), u.row(
                             note("每轮题量", 17, "ink", bold=True, gap=12),
                             note(available, 14, center=True)),
                         u.row(*(tile(str(n), lambda n=n: self.choose("count", n), selected=n == o.count)
                                 for n in bank.COUNTS)),
                         note("各专项交替出题，同一轮不重复。" if len(bank.topics(o)) > 1 else
                              "多种合法答案任选一种。同一轮不重复。", 15)])
        controls += [u.row(link("指定一种变形  ›", self.targets), link("更多选项", self.more))]
        label = "新开一组" if pending else "开始练习"
        if not bank.topics(o):
            label = "请选择专项"
        elif not count:
            label = "当前组合没有可用题目"
        else:
            label += f" · {'最多 ' if room is None else ''}{count} 题"
        controls.append(footer(label, lambda: self.begin(None, pending), enabled=bool(count and bank.topics(o))))
        self.screen("verb_options", *controls, on_back=self.home)

    def more(self):
        self.screen("verb_options", link("规则讲解", self.guide_menu),
                    link("专项设置", lambda: route_ui.switch(self, settings=True)),
                    link("记录", self.records), title="更多选项", on_back=self.setup)

    def targets(self, query=""):
        from unicodedata import normalize

        def normalized(value):
            return normalize("NFKC", value or "").strip().casefold()

        term = normalized(query)
        field = u.toga.TextInput(value=query, placeholder="输入变形名称", style=u.Pack(margin_bottom=8))
        controls = [field, button("查找", lambda: self.targets(field.value or "")),
                    button("清除", self.targets), button("取消", self.setup)]
        found = False
        for title, keys in (
            ("动词", extensions.DIRECT), ("特殊动词与敬语", ["exception_" + k for k in extensions.SPECIAL]),
            ("补助动词 · 构形与还原", extensions.ASPECT),
            ("な形容词", ["adjective_" + k for k in extensions.FORMAL]),
            ("名词谓语", ["noun_" + k for k in extensions.FORMAL]),
        ):
            keys = [k for k in keys if term in normalized(extensions.LABELS[k])]
            if not keys:
                continue
            found = True
            controls.append(u.label(title, bold=True))
            controls.extend(row_buttons([button(extensions.LABELS[k], lambda k=k: self.choose("focus", k),
                                                selected=self.options.focus == k) for k in keys], 2))
        if not found:
            controls.append(note("没有匹配的变形，请更换名称或清除搜索。"))
        self.screen("verb_options", *controls, title="指定一种变形", on_back=self.setup,
                    subtitle="原有目标可在「专项设置」选择")

    def guide_menu(self):
        guide.menu(self)

    def records(self, mode="all"):
        from ..spelling_input import MODES

        choices = {"all": "全部", **MODES, "unknown": "开轮模式不明"}
        totals = Counter()
        for key, n in self.state["counts"].items():
            fields = key.split("|")
            if len(fields) < 2:
                continue
            topic, result = fields[0], fields[-1]
            if result == "skip":
                continue
            recorded = fields[5] if len(fields) == 7 and fields[5] in MODES else "unknown"
            if mode != "all" and recorded != mode:
                continue
            totals[topic, "all"] += n
            if len(fields) == 7 and fields[4] == "hint":
                totals[topic, "hints"] += n
            if result == "correct":
                totals[topic, "correct"] += n
                aid = fields[4] if len(fields) == 7 else None
                totals[topic, aid if aid in ("normal", "hint") else "other"] += n
            elif result == "unknown":
                totals[topic, "revealed"] += n
        rows = [u.label("按开轮输入模式筛选，不代表逐题实际输入方式。", size=14)]
        rows.extend(row_buttons([button(label, lambda key=key: self.records(key), selected=key == mode)
                                 for key, label in choices.items()], 3))
        for k, name in bank.SECTIONS.items():
            detail = (f"普通标记答对 {totals[k, 'normal']} · 提示标记答对 {totals[k, 'hint']}"
                      f" · 提示标记作答 {totals[k, 'hints']} · 主动看答案 {totals[k, 'revealed']}")
            if totals[k, "other"]:
                detail += f" · 标记不明答对 {totals[k, 'other']}"
            rows.append(u.label(f"{name}　{totals[k, 'correct']} / {totals[k, 'all']}\n{detail}"))
        self.screen("verb_options", *rows, title="自由练习记录",
                    subtitle="答对 / 作答 · 不含跳过。提示标记也可能来自必需词类提示，不代表掌握程度。")

    def prepare(self, resume):
        cancel = self.round_back or self.setup
        self.screen("verb_options", u.label("正在核对题面和可接受的答案…"),
                    pinned(button("返回", cancel)), on_back=cancel)
        view, r, o = self.view, self.state["round"], self.options

        plan = runtime.plan(self)

        async def load():
            try:
                if resume:
                    index = await asyncio.to_thread(self.resume_cards, r)
                    cards = session.resolve(r, index)
                    bank.check_current(cards[r["pos"]], r)
                else:
                    cards, index = await asyncio.to_thread(self.new_cards, o, plan)
                    if not cards:
                        raise ValueError("当前学习包没有可用题目，请调整范围或出题方式。")
            except Exception as exc:
                if self.active(view):
                    self.setup()
                    self.app.alert(str(exc) if isinstance(exc, ValueError) else "未能准备练习，已保留原进度。")
                return
            if self.active(view):
                if resume or self.save(session.start(self.state, cards, self.mode, self.options)):
                    self.index = index
                    self.show()
                else:
                    self.setup()

        create_task_awake(self.app.loop, load())

    def active(self, view):
        return self.app._verb_drill is self and self.view is view and self.app.page == "verb_options"

    def resume_cards(self, r):
        cards = session.resolve(r, self.bank.resume_index(r))
        return bank.with_reserves(cards, self.bank.candidates(bank.Options(**r["options"]), self.rng))

    def new_cards(self, o, plan):
        pool = self.bank.candidates(o, self.rng, plan)
        cards = bank.balanced(pool, o.count, self.rng, plan)
        return cards, bank.with_reserves(cards, pool)

    def begin(self, pool, pending):
        if pending:
            r = self.state["round"]
            self.screen("verb_options",
                        u.label("重新开始会替换未完成的自由练习，已记录的结果会保留。"),
                        button(f"继续上次练习 · {r['pos']+1}/{len(r['keys'])}", self.resume),
                        button("返回设置", self.setup),
                        footer("确认重开", lambda: self.begin(None, False), enabled=True),
                        on_back=self.setup)
            return
        self.prepare(False)

    def resume(self):
        self.prepare(True)

    def ask(self, ticket, identity, subtitle):
        c = ticket.card
        if ticket.section == "auxiliary" and c.source == "split":
            from ..auxiliary_drill.ui import AuxiliaryDrill
            return AuxiliaryDrill.ask(self, c, identity, subtitle)
        if ticket.section == "number" and c.script == "audio":
            from ..number_drill.ui import NumberDrill
            return NumberDrill.ask(self, c, identity, subtitle)
        super().ask(c, identity, subtitle)

    def result(self, ticket, identity, subtitle):
        r = self.state["round"]
        c = ticket.card
        if (getattr(c.item, "word", "") == "抜け出す"
                and r["results"][-1] not in ("unknown", "skip")
                and (r["results"][-1] == "correct") != (c.grade(r["entered"]) == "correct")):
            reading = c.steps(c.solutions[0])[-1].kana if isinstance(c, paired.TransformCard) else c.result.kana
            self.screen("verb_result", u.label("旧版词类已更正，原记录保留。"),
                        u.label("请以当前的读音对照为准。", bold=True),
                        u.label(c.given.kana + " → " + reading, size=22, text_role="study"),
                        pinned(button(self.next_label(r), self.next_card, primary=True)),
                        subtitle=subtitle, identity=identity, solution=reading)
            return
        if ticket.section == "auxiliary":
            from ..auxiliary_drill.ui import AuxiliaryDrill
            return AuxiliaryDrill.result(self, ticket.card, identity, subtitle)
        if ticket.section == "number":
            from ..number_drill.ui import NumberDrill
            return NumberDrill.result(self, ticket.card, identity, subtitle)
        if isinstance(ticket.card, paired.TransformCard):
            return TransformDrill.result(self, ticket.card, identity, subtitle)
        super().result(ticket.card, identity, subtitle)

    def explanation(self, card, chosen):
        if self.index[self.state["round"]["keys"][self.state["round"]["pos"]]].section == "compound":
            from ..compound_drill.ui import CompoundDrill
            yield from CompoundDrill.explanation(self, card, chosen)
            return
        path = card.steps(chosen)
        yield word(self.app, path[-1].written, path[-1].kana)
        yield u.label(" → ".join(f.written for f in path), size=18, text_role="study")
        if isinstance(card, extensions.Card):
            yield guide.contrast(path[0].kana, path[-1].kana)
        elif getattr(chosen, "rule", ""):
            yield u.label(chosen.rule, size=15)

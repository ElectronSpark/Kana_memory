"""Rule practice uses the existing native input, grading, feedback and evidence pipeline."""
import asyncio

from .. import ui_components as u
from ..draft_debounce import create_task_awake
from ..verb_drill import runtime, session
from ..verb_drill.surface import box, footer, link, note, roman_switch
from ..verb_drill.ui import Drill
from . import bank, clue_rules, clue_ui, course, guide, rule_bank, rule_pages, teaching
from .curriculum import GROUPS, SOUNDS
from .ui import FreeDrill


def pending_retry_hint(data):
    pending = data["last"]
    if not pending or not data["done"]:
        return ""
    old, latest = pending["groups"][0], data["done"][-1]
    if old == latest:
        return ""
    return (f"先续练「{GROUPS[old].title}」。完成后，点「练习上一组」"
            f"可重试「{GROUPS[latest].title}」。")


def example_title(group):
    # The comparison directly below already shows both endings. Keep the
    # sound change together there instead of splitting it across header lines.
    if group.section == "verb" and group.target == "te" and group.variant in SOUNDS:
        return "五段 · " + "・".join(group.endings)
    return group.title


def open_group(owner, groups=None, *, slot="learn"):
    """Keep a separate draft for review. Never drop an unfinished group on a menu tap."""
    data = runtime.load_course(owner)
    review = slot != "learn"
    bundle = data[slot]
    if bundle and groups and list(groups) != bundle["groups"]:
        return owner.app.alert("请先完成当前复习。" if review else "请先完成当前规则组，已保留试做进度。")
    if not bundle and not groups:
        key = course.next_key(data)
        if not key or review:
            return owner.home()
        groups = [key]
    drill = Guided(owner, data, slot)
    owner.app._verb_drill = drill
    drill.prepare_group(groups)


class Guided(FreeDrill):
    title = "规则练习"
    settings_key = course.KEY

    def __init__(self, owner, data, slot):
        self.data, self.slot = data, slot
        state = dict(session.empty(), options={"count": 1, "guided": True})
        Drill.__init__(self, owner.app, state, owner.mode, bank=bank.Bank(), option_type=course.Options)
        self.rng = owner.rng
        self.round_back = self.home

    def setup(self):
        self.home()

    def prepare_group(self, groups):
        self.screen("verb_options", note("正在选取练习词…"), footer("返回", self.home), on_back=self.home)
        view = self.view
        plan = runtime.plan(self)

        async def load():
            bundle = self.data[self.slot]
            try:
                if bundle:
                    index = await asyncio.to_thread(course.restore, bundle)
                else:
                    bundle, index = await asyncio.to_thread(
                        course.prepare, groups, self.slot == "learn", self.mode, self.rng, plan, self.data.get("marks"))
                group = GROUPS[bundle["groups"][0]]
                if bundle["examples"]:
                    order = course.trial_keys(group, bundle["practice"]["round"], index)
            except Exception as exc:
                if self.active(view):
                    self.home()
                    self.app.alert(str(exc) if isinstance(exc, ValueError) else "选词失败，原进度已保留。")
                return
            if not self.active(view):
                return
            self.bundle, self.index = bundle, index
            self.group = group
            self.trials = len(bundle["examples"])
            if not self.data[self.slot]:
                if not self.save(bundle["practice"]):
                    return self.home()
            else:
                self.state = bundle["practice"]
            if self.trials:
                self.order = order
            self.present()

        create_task_awake(self.app.loop, load())

    def save(self, state, *, view=None):
        if self.app._verb_drill is not self:
            return False
        bundle = self.data[self.slot] or self.bundle
        base = {**self.data, self.slot: bundle}
        before, r = self.state["round"], state["round"]
        assessed = state
        if before and len(r["results"]) > len(before["results"]) and r["results"][-1] != "skip":
            card = self.index[before["keys"][before["pos"]]]
            # A previewed answer can be recalled but cannot prove independent transfer.
            shown = before["pos"] < self.trials and not bundle["examples"][before["pos"]]
            if self.trials and (teaching.recall(self.group) or shown):
                assessed = dict(state, round=dict(r, hint=True))
            base = course.record(base, card, assessed["round"])
        if before and self.trials and before["pos"] < self.trials == r["pos"]:
            r = rule_bank.adapt(self.group, r, self.trials, bundle["examples"],
                                self.index, self.rng, runtime.plan(self))
            state = dict(state, round=r)
        updated = course.advance(base, self.slot, state)
        if view:
            updated[self.slot] = dict(updated[self.slot], view=view)
        try:
            runtime.persist(self, updated, course.KEY, assessed)
        except Exception:
            self.app.alert("本次进度未保存，请重试。")
            return False
        self.state, self.data = state, updated
        return True

    def question_span(self, r):
        if not self.trials:
            return super().question_span(r)
        if r["pos"] < self.trials:
            return 0, self.trials
        return self.trials, len(r["keys"]) - self.trials

    def next_label(self, r):
        if self.trials == 1 and r["pos"] == 0:
            return f"试做结束 · 开始合练 {len(r['keys'])-1} 题"
        if r["pos"] < self.trials:
            return "完成本组试做" if r["pos"] + 1 == self.trials else "下一个例子"
        return super().next_label(r)

    def present(self):
        bundle = self.data[self.slot]
        if not bundle or not self.trials:
            return self.show()
        stage = course.stage(bundle)
        if stage == "overview":
            return self.overview()
        if stage == "example":
            return self.example()
        if stage == "complete":
            return self.complete()
        self.show()

    def enter(self, view):
        if self.save(self.state, view=view):
            self.present()

    def trial_footer(self, label, view):
        bundle = self.data[self.slot]

        def jump():
            if self.data[self.slot] is not bundle:
                return
            if self.save(course.jump_to_mix(bundle, self.index), view="question"):
                self.present()

        shortcut = link("直接合练", jump, weight=1) if course.can_jump(bundle) else None
        return footer(label, lambda: self.enter(view), shortcut)

    def overview(self, back=None):
        body = [note(self.group.title, 22, "ink", bold=True),
                box(note(rule_pages.overview(self.group), 18, "ink"), role="mint")]
        if back:
            action = footer("返回", back)
        else:
            if course.can_jump(self.data[self.slot]):
                count = len(self.state["round"]["keys"]) - self.trials
                body.append(note(f"可逐个试做 {self.trials} 个词尾，也可跳过试做，直接合练 {count} 题。"))
            elif self.trials > 1:
                body.append(note(f"共 {self.trials} 个例子，每看一个就试做一题。"))
            action = self.trial_footer("看第一个例子" if self.trials > 1 else "看例子", "example")
        body.append(link("全部讲解", lambda: guide.menu(self, lambda: self.overview(back))))
        self.screen("verb_options", *body, action, title=self.group.unit, on_back=back or self.home)

    def example(self, level=0):
        r = self.state["round"]
        pos = r["pos"]
        key = r["keys"][pos]
        sample = self.index.get(self.bundle["examples"][self.order.index(key)])
        def refresh():
            self.example(level)

        roman, toggle = roman_switch(self, refresh)
        body = [u.row(note(f"例子 {pos+1} / {self.trials}", 16, "accent", bold=True),
                      link("看规律", lambda: self.overview(refresh)), toggle)]
        if teaching.recall(self.group):
            body.append(note("先记住这几组对应，收起后再凭记忆作答。", 16, "accent"))
            cards = [self.index[k] for k in r["keys"]]
            if self.group.section == "number":
                cards.sort(key=lambda c: c.item.value)
            for ticket in cards:
                body.append(box(*rule_pages.sample_rows(self, ticket, roman)))
            action = "收起试做"
        else:
            body.extend(rule_pages.detail(self, self.group, self.index[key], sample, roman))
            action = "换个词试试" if sample else "试一试"
        clue = clue_rules.lesson(self.group, (sample or self.index[key]).item)
        # A static contrast must not supply the whole answer of a fresh trial.
        reserved = self.index[key].slots if sample and level else ()
        body.extend(clue_ui.disclosure(clue, roman, level, self.example, reserved=reserved))
        self.screen("verb_options", *body, self.trial_footer(action, "question"),
                    title=example_title(self.group), on_back=(lambda: self.example(level - 1)) if level else self.home)

    def complete(self):
        r = self.state["round"]
        count = len(r["keys"]) - self.trials
        summary = course.trial_summary(r, self.trials)
        contrast = self.group.variant in rule_bank.CONTRASTS
        text = ("接下来把特例和普通变化放在一起辨认。" if contrast else
                "接下来换一批新词，把刚才的变化混在一起练。")
        if any(result in course.SUBMITTED_ERRORS or result == "unknown"
               for result in r["results"][:self.trials]):
            text = "合练会优先巩固刚才答错或主动看过答案的变化。"
        self.screen("verb_options", note("本组试做结束", 23, "ink", bold=True),
                    box(note(self.group.title, 18, "ink"), note(summary), role="mint"),
                    note(text, 17), link("再看规律", lambda: self.overview(self.complete)),
                    footer(f"开始合练 · {count} 题", lambda: self.enter("question")),
                    title=self.group.unit, on_back=self.home)

    def skip(self):
        if self.save(session.submit(self.state, self.index, "", skip=True)):
            self.present()

    def next_card(self):
        if self.save(session.advance(self.state)):
            self.present()

    def done(self, offset=0):
        r = self.state["round"]
        n = r["results"].count("correct")
        if self.trials:
            score = r["results"][self.trials:].count("correct")
            body = [note(f"合练答对 {score} / {len(r['keys'])-self.trials} 题", 22, "ink", bold=True)]
            body.append(note(course.mix_summary(r, self.trials)))
            body.append(note(course.trial_summary(r, self.trials)))
        else:
            body = [note(f"答对 {n} / {len(r['keys'])} 题", 22, "ink", bold=True)]
            body.append(note(course.round_summary(r)))
        stages = course.missed_stages(r, self.index, self.trials)
        misses = list(stages)
        if len(misses) > 6:
            body.append(note(f"错项 {offset + 1}–{min(offset + 6, len(misses))} / {len(misses)}"))
        def revisit(ticket, group):
            def back():
                self.done(offset)
            self.screen("verb_options",
                        note(group.title, 22, "ink", bold=True),
                        note(ticket.given.written + " → " + ticket.answer, 18, "accent"),
                        box(note(rule_pages.overview(group), 18, "ink"), role="mint"),
                        link("返回本组小结", back), title="错项规则", on_back=back)

        for key in misses[offset:offset + 6]:
            c = self.index[key]
            if "试做" in stages[key]:
                stage = "试做和合练均错" if "合练" in stages[key] else "试做错"
            else:
                stage = "合练错"
            body.append(box(note(f"{c.given.written} → {c.answer} · {stage}", 18, "accent")))
            # Review sets can mix groups. Resolve this card, not the first lesson.
            match = course.classify(c.section, c.card) if getattr(c, "card", None) else None
            if match:
                body.append(link("查看规则 · " + c.given.written,
                                 lambda card=c, group=GROUPS[match[0]]: revisit(card, group)))
        if offset:
            body.append(link("上一页错项", lambda: self.done(offset - 6)))
        if offset + 6 < len(misses):
            body.append(link("下一页错项", lambda: self.done(offset + 6)))
        if self.slot == "learn":
            status = course.label(self.data, self.group.key)
            body.append(note("本组 · " + status, 17, "accent"))
            if hint := pending_retry_hint(self.data):
                body.append(note(hint))
            elif teaching.recall(self.group):
                body.append(note("本轮先看过读法。用「练习上一组」不看示范再试一次。"))
        body.append(link("返回支线主页", self.home))
        if course.next_key(self.data):
            action = "继续本组规则" if self.data["learn"] else "学习下一个规则"
            body.append(footer(action, lambda: open_group(self)))
        self.screen("verb_done", *body, title="本组小结", on_back=self.home)

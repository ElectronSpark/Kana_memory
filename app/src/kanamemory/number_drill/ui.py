"""Number practice uses the shared drill lifecycle and the ordinary kana editor."""
from .. import ui_components as u
from ..answer_feedback import drill_feedback
from ..spelling_display import build_spelling_comparison
from ..ui_components import mark_native_answer as mark
from ..verb_drill import runtime, session
from ..verb_drill.cue import target_label
from ..verb_drill.forms import normalize
from ..verb_drill.ui import Drill, button, pinned, row_buttons, word
from . import bank
from .readings import GROUPS, UNITS


def group_unit_coverage(units):
    """Count units by stable key, not by glyph or number of correct tries."""
    totals = dict.fromkeys(GROUPS, 0)
    remaining = {group: [] for group in GROUPS}
    for key, (group, glyph, meaning) in UNITS.items():
        totals[group] += 1
        correct, attempts, views = units[key]
        if correct:
            continue
        if attempts:
            status = "独答全错"
        elif views:
            status = "只查看"
        else:
            status = "无独答及查看记录"
        name = f"{glyph}（{meaning}）" if glyph else meaning
        remaining[group].append((name, status))
    return {group: (total - len(remaining[group]), total, remaining[group])
            for group, total in totals.items()}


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

    def _finish_draft(self, action):
        try:
            return action()
        finally:
            self.options = bank.Options(**self.state["options"])

    def confirm_group(self, pool, cancel):
        self.screen("verb_options", u.label("重新开始会替换未完成的专项练习，已记录的结果会保留。"),
                    button("继续上次练习", lambda: self._finish_draft(self.resume)),
                    button("返回设置", lambda: self.setup(cancel=cancel)),
                    pinned(button("确认重开", lambda: self._finish_draft(lambda: self.begin(pool, False)), primary=True)),
                    on_back=lambda: self.setup(cancel=cancel))

    def prepare_group(self, group):
        from dataclasses import replace
        previous = self.options
        self.options = replace(previous, groups=(group,))

        def cancel():
            self.options = previous
            self.records(group)

        self.setup(cancel=cancel)

    def prepare_misses(self, expanded):
        from dataclasses import replace
        totals = bank.unit_results(self.state["counts"])
        groups = tuple(dict.fromkeys(group for key, (group, _, _) in UNITS.items()
                                     if totals[key][1] > totals[key][0]))
        if not groups:
            return self.records(expanded, misses=True)
        previous = self.options
        self.options = replace(previous, groups=groups)

        def cancel():
            self.options = previous
            self.records(expanded, misses=True)

        self.setup(cancel=cancel)

    def readings_index(self, back):
        from unicodedata import normalize as canonical
        from .readings import quantities
        field = u.toga.TextInput(placeholder="输入完整写法、假名或数值，时刻用四位数字", style=u.Pack(margin_bottom=8))
        answer = u.label("写法精确查读，假名反查，或输入数值后查看单位。")
        field.on_change = lambda *_a, **_kw: setattr(answer, "text", "请选择写法查读、读音反查或数值查询。")
        def by_form():
            digits = str.maketrans("０１２３４５６７８９", "0123456789")
            form = (field.value or "").strip().translate(digits)
            if not form:
                answer.text = "请先输入完整写法。"
                return
            hits = {}
            for q in quantities():
                if q.written.translate(digits) == form:
                    hits.setdefault((q.unit, q.value), {}).update(dict.fromkeys(q.readings))
            answer.text = "\n".join(
                f"{form} · {UNITS[key][2]} · 数值 {value} · " + " / ".join(readings)
                for (key, value), readings in hits.items()
            ) or "没有匹配的完整写法。"

        def reverse():
            reading = canonical("NFKC", field.value or "").strip()
            if not reading:
                answer.text = "请先输入完整假名。"
                return
            hits = {}
            for q in quantities():
                if reading in q.readings:
                    hits.setdefault((q.unit, q.value), q.written)
            answer.text = "\n".join(
                f"{written} · {UNITS[unit][2]} · 数值 {value}"
                for (unit, value), written in hits.items()
            ) or "没有匹配的读音。"

        def lookup(unit=None):
            raw = canonical("NFKC", field.value or "").strip()
            number = int(raw) if raw.isascii() and raw.isdecimal() and len(raw) <= 5 else None
            if unit is None:
                if number is None:
                    answer.text = "请输入有效数值。"
                    return
                groups = {}
                for q in quantities():
                    if q.value == number:
                        _, readings = groups.setdefault(q.unit, (q.written, {}))
                        readings.update(dict.fromkeys(q.readings))
                answer.text = "\n".join(
                    f"{UNITS[k][2]} · {written} · " + " / ".join(readings)
                    for k, (written, readings) in groups.items()
                ) or "没有收录该数值的单位。"
                return
            rows = [q for q in quantities() if q.unit == unit and q.value == number]
            label = UNITS[unit][2]
            if not rows:
                answer.text = f"{label} · 未收录，请检查数值与单位。"
                return
            entries = dict.fromkeys(r for q in rows for r in q.readings)
            answer.text = f"{label} · {rows[0].written} · " + " / ".join(entries)
        buttons = [button(label + (" · " + suffix if suffix else ""), lambda k=k: lookup(k))
                   for k, (_, suffix, label) in UNITS.items()]
        self.screen("verb_options", field, answer, button("按完整写法查读", by_form),
                    button("同值全部单位", lambda: lookup()),
                    button("按读音反查", reverse), button("返回练习设置", back),
                    *row_buttons(buttons, 2), title="按单位查读音", on_back=back)

    def setup(self, *, cancel=None):
        def choose(key, value):
            if not cancel:
                return self.choose(key, value)
            from dataclasses import replace
            self.options = replace(self.options, **{key: value})
            self.setup(cancel=cancel)

        o = self.options
        pool = list(self.bank.cards(o))
        count = min(o.count, len({c.item for c in pool}))
        r = self.state["round"]
        pending = r and r["pos"] < len(r["keys"])
        controls = [self.tabs()]
        if cancel:
            controls.append(button("取消并返回明细", cancel, quiet=True))
        if pending:
            controls.append(button(f"继续上次练习 · {r['pos']+1}/{len(r['keys'])}", (lambda: self._finish_draft(self.resume)) if cancel else self.resume, primary=True))
        controls.append(u.row(*(button(text, lambda k=k: choose("direction", k), selected=k == o.direction)
                                for k, text in bank.DIRECTIONS.items())))
        controls.append(u.label("范围 · 可多选", bold=True))
        controls.extend(row_buttons([button(("✓ " if k in o.groups else "") + label,
                                            lambda k=k: self.toggle(k, choose), selected=k in o.groups)
                                     for k, label in GROUPS.items()], 2))
        if len(o.groups) == len(GROUPS):
            controls.append(u.label("已全选 · 点任一项可单练", size=14))
        else:
            controls.append(button("全选", lambda: choose("groups", tuple(GROUPS)), quiet=True))
        controls.append(u.row(*(button(f"{n} 题", lambda n=n: choose("count", n), selected=n == o.count)
                                for n in bank.COUNTS)))
        controls.append(button("分项记录与读音要点", cancel or self.records, quiet=True))
        controls.append(button("按单位查读音", lambda: self.readings_index(lambda: self.setup(cancel=cancel)), quiet=True))
        start = "重新开始" if pending else "开始练习"

        def start_round():
            if not cancel:
                return self.begin(pool, pending)
            if pending:
                return self.confirm_group(pool, cancel)
            return self._finish_draft(lambda: self.begin(pool, False))

        controls.append(pinned(button(f"{start} · {count} 题", start_round, primary=True)))
        self.screen("verb_options", *controls, on_back=cancel or self.home)

    def toggle(self, key, choose=None):
        choose = choose or self.choose
        groups = self.options.groups
        if len(groups) == len(GROUPS):
            return choose("groups", (key,))
        if key not in groups:
            return choose("groups", (*groups, key))
        if len(groups) == 1:
            return self.app.alert("至少保留一项。")
        choose("groups", tuple(k for k in groups if k != key))

    def unit_reading_table(self, key, expanded):
        from .readings import quantities

        _, symbol, meaning = UNITS[key]
        rows = {}
        for q in quantities():
            if q.unit == key:
                written, variants = rows.setdefault(q.value, (q.written, {}))
                variants.update(dict.fromkeys(q.readings))
        lines = [f"{written} · " + " / ".join(variants)
                 for _, (written, variants) in sorted(rows.items())]

        def back():
            self.records(expanded, misses=True)

        def show(start):
            controls = [u.label(f"{symbol} · {meaning}" if symbol else meaning),
                        u.label("单位收录表，非实际错题。")]
            if not lines:
                controls.append(u.label("此单位暂无收录读音。"))
            else:
                stop = min(start + 12, len(lines))
                controls.append(u.label(f"{start+1}–{stop} / {len(lines)}"))
                controls.extend(u.label(line) for line in lines[start:stop])
                if start:
                    controls.append(button("上一页", lambda: show(start - 12)))
                if stop < len(lines):
                    controls.append(button("下一页", lambda: show(stop)))
            self.screen("verb_options", *controls, pinned(button("返回易错单位", back)),
                        title="单位读音表", on_back=back)

        show(0)

    def records(self, expanded=None, *, viewed_only=False, misses=False, remaining=None):
        tips = {"number": "三百 さんびゃく · 六百 ろっぴゃく · 八百 はっぴゃく",
                "calendar": "1日 ついたち · 14日 じゅうよっか · 20日 はつか",
                "clock": "4時 よじ · 9時 くじ · 8分 はっぷん／はちふん",
                "length": "1日 いちにち · 4時間 よじかん · 1か月 いっかげつ",
                "people": "1人 ひとり · 2人 ふたり · 4人 よにん",
                "age": "1歳 いっさい · 8歳 はっさい · 20歳 はたち",
                "objects": "1個 いっこ · 1枚 いちまい · 1冊 いっさつ",
                "sound": "1本 いっぽん · 2本 にほん · 3本 さんぼん"}
        def summary(values):
            correct, answered, viewed = values
            return f"答对 {correct} / 作答 {answered} · 已查看 {viewed}"

        controls = [u.label("查看答案单列，跳过和改看假名不计入", size=14)]
        units = bank.unit_results(self.state["counts"])
        pending = [
            (group, symbol, kind, units[key][2])
            for key, (group, symbol, kind) in UNITS.items()
            if units[key][2] > 0 and units[key][1] == 0
        ]
        ranked = []
        for key, (group, symbol, meaning) in UNITS.items():
            correct, attempts, _ = units[key]
            errors = attempts - correct
            if errors > 0:
                ranked.append((group, symbol, meaning, key, errors))
        ranked.sort(key=lambda row: -row[-1])
        if misses:
            def back():
                self.records(expanded)

            if not ranked:
                controls.append(u.label("独立作答暂无错次。"))
            else:
                controls.append(u.label("按易错单位所属大类出题，包含同类其他单位。可在开始前调整。"))
                controls.append(button("核对易错大类并设置练习",
                                       lambda: self.prepare_misses(expanded)))
            for group, symbol, meaning, key, errors in ranked:
                name = f"{symbol}（{meaning}）" if symbol else meaning
                controls.append(button(f"{GROUPS[group]} · {name} · 错 {errors} 次",
                                       lambda group=group: self.records(group), quiet=True))
                controls.append(button(f"查看{name}读音表",
                                       lambda k=key: self.unit_reading_table(k, expanded)))
            self.screen("verb_options", *controls, pinned(button("返回分项记录", back)),
                        title="易错单位", on_back=back)
            return
        if viewed_only:
            def back():
                self.records(expanded)

            if not pending:
                controls.append(u.label("没有只查看过答案、未独立作答的单位。"))
            for group, symbol, kind, views in pending:
                name = f"{symbol}（{kind}）" if symbol else kind
                controls.append(button(f"{GROUPS[group]} · {name} · 查看 {views} 次",
                                       lambda group=group: self.records(group), quiet=True))
            self.screen("verb_options", *controls, pinned(button("返回分项记录", back)),
                        title="只查看未作答", on_back=back)
            return
        coverage = group_unit_coverage(units)
        if remaining is not None:
            def back():
                self.records(expanded)

            covered, total, rows = coverage[remaining]
            controls.append(u.label(f"{GROUPS[remaining]}　独立答对过 {covered}/{total} 个单位", bold=True))
            if not rows:
                controls.append(u.label("本组每个单位都已独立答对过。"))
            for name, status in rows:
                controls.append(u.label(f"{name}　{status}"))
            self.screen("verb_options", *controls, pinned(button("返回分项记录", back)),
                        title="尚未独立答对的单位", on_back=back)
            return
        controls.append(button(f"只查看未作答 · {len(pending)} 项",
                               lambda: self.records(expanded, viewed_only=True)))
        controls.append(button(f"易错单位 · {len(ranked)} 项",
                               lambda: self.records(expanded, misses=True)))
        for k, values in bank.group_results(units).items():
            opened = expanded == k
            controls.append(u.label(f"{GROUPS[k]}　{summary(values)}", bold=True))
            covered, total, rows = coverage[k]
            controls.append(button(f"独立答对过 {covered}/{total} 个单位 · 查看剩余 {len(rows)} 项",
                                   lambda group=k: self.records(expanded, remaining=group), quiet=True))
            controls.append(button(("收起" if opened else "展开") + GROUPS[k] + "明细",
                                   lambda target=None if opened else k: self.records(target), quiet=True))
            if opened:
                controls.append(button("设置单组练习 · " + GROUPS[k],
                                       lambda group=k: self.prepare_group(group)))
                for key, (group, symbol, kind) in UNITS.items():
                    if group == k:
                        name = f"{symbol}（{kind}）" if symbol else kind
                        controls.append(u.label(f"  {name}　{summary(units[key])}"))
            controls.append(u.label(tips[k], text_role="study"))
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
        body = [u.row(*actions)]
        if r["text"]:
            body.append(word(self.app, card.given.kana, operation=target_label(card)))
        else:
            body.insert(0, u.label(target_label(card), size=19, bold=True))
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

    def result(self, card, identity, subtitle, *, comparison=None):
        r = self.state["round"]
        outcome = r["results"][-1]
        sound = card.given.kana
        if card.script != "audio" and outcome == "correct":
            sound = normalize(r["entered"]).replace(" ", "")
        selectable = outcome == "wrong" and card.script != "audio" and len(card.item.readings) > 1
        if selectable and comparison in card.item.readings:
            sound = comparison
        body = [drill_feedback(outcome),
                u.label(f"{UNITS[card.rule][2]} · {card.item.written}", size=24, bold=True),
                word(self.app, sound)]
        others = [s for s in card.item.readings if s != sound]
        if others:
            body.append(u.label("也可读作 " + "、".join(others), text_role="study"))
        if outcome == "wrong":
            expected = sound if selectable else card.answer
            if selectable:
                def compare(text):
                    if (self.app._verb_drill is self and self.view is view
                            and self.app.page == "verb_result" and self.state.get("round") is r):
                        NumberDrill.result(self, card, identity, subtitle, comparison=text)
                for reading in card.item.readings:
                    body.append(button("对照 · " + reading, lambda text=reading: compare(text),
                                       selected=reading == expected))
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
        body.append(pinned(button(self.next_label(r), self.next_card, primary=True)))
        self.screen("verb_result", *body, identity=identity, subtitle=subtitle, solution=sound)
        view = self.view

"""Sectioned scheduler preferences. Only Save commits the shared draft."""
from __future__ import annotations

import re

from . import scheduler_profile as config
from . import scheduler_long as long

MODES = {"breadth": "广度优先", "thorough": "深度优先"}
TILTS = {"only_new": "新内容优先 · 100/0", "new": "多学新的 · 70/30", "even": "不偏 · 50/50",
         "review": "多复习 · 30/70", "only_review": "复习优先 · 0/100"}
DISCOUNTS = {0: "关闭", 1: "轻度", 2: "适中", 3: "较强"}
SPREAD = {False: "关闭", True: "随机分散"}
LEVEL = {(1, 10): "标准", (1, 10, 30): "加强", (1, 10, 30, 120): "深度"}
SECTIONS = ("学习安排", "短期间隔", "长期调度", "课程复习", "模型参数", "方案管理")
# Keep the FSRS index explicit. Formatting a section must never reorder the model.
GROUPS = (
    ("初次评分 · 起始稳定度", ((0, "再学一次"), (1, "有些困难"), (2, "记住了"), (3, "很轻松"))),
    ("难度调整", ((4, "初始难度"), (5, "首次评分影响"), (6, "难度变化幅度"), (7, "回归均值"))),
    ("记住后 · 稳定度增长", ((8, "增长幅度"), (9, "已有稳定度影响"), (10, "回忆概率影响"))),
    ("遗忘后 · 稳定度调整", ((11, "基础幅度"), (12, "难度影响"), (13, "已有稳定度影响"), (14, "回忆概率影响"))),
    ("复习评分修正", ((15, "有些困难"), (16, "很轻松"))),
    ("同日复习", ((17, "评分影响"), (18, "评分偏移"), (19, "稳定度影响"))),
    ("遗忘曲线", ((20, "衰减指数"),)),
)


def seq(values):
    return " → ".join(str(n) for n in values)


def label_for(plan):
    r = plan.rules
    active = MODES[plan.mode]
    if plan.mode == 'breadth':
        active += ' · ' + TILTS[plan.tilt] + '\n每轮新项 ' + (str(r.new_limit) if r.new_limit else '不限')
        active += ' · 连续旧题 ' + (str(r.old_limit) if r.old_limit else '自动')
        active += f' · 熟题降频 {DISCOUNTS[r.familiar]}\n同词避让 {r.same_gap} 题 · 回访提权 {r.revisit_minutes} 分钟'
    c, r = plan.course, plan.returning
    tail = f'{c.tail} 天' if c.tail else '关闭'
    schedule = (f'{c.window} 天内 · 日程 {seq(c.days) or "无"} · 末段 {tail}' if c.window else '关闭')
    model = '默认' if plan.parameters == long.DEFAULT_PARAMETERS else '自定义'
    return (active + f'\n初学 {seq(plan.learn)} 分钟（{LEVEL.get(plan.learn, "自定义")}）'
            + f'\n重学 {seq(plan.relearn)} 分钟'
            + f'\n长期保持率 {plan.retention}% · 最长 {plan.maximum_interval} 天'
            + f'\n日期分散 {SPREAD[plan.enable_fuzzing]} · FSRS 参数 {model}'
            + f'\n课程近期复习 {schedule}'
            + f'\n停学 {r.gap_days} 天提示复学 · 确认等待 {r.confirm_hours} 小时 · 有效 {r.expiry_days} 天')


def number(text, name, *, digits=4):
    raw = str(text).strip()
    if not 1 <= len(raw) <= digits or not raw.isdecimal():
        raise ValueError(name + "请填写整数")
    return int(raw)


def intervals(entries, title, *, limit=1440, required=True):
    """Empty optional rows are omitted. Preserve the user's order, including errors."""
    values = []
    for index, entry in enumerate(entries, 1):
        raw = str(entry.value or '').strip()
        if not raw:
            continue
        name = f'{title}第 {index} 项'
        n = number(raw, name)
        if not 1 <= n <= limit:
            if limit < 1:
                raise ValueError('近期窗口为 1 天时请清空复习日程')
            raise ValueError(f'{name}请填写 1 至 {limit} 的整数')
        if values and n <= values[-1]:
            raise ValueError(f'{name}必须大于上一项')
        values.append(n)
    if len(values) > 8 or (required and not values):
        raise ValueError(f'{title}请填写 1 至 8 项' if required else f'{title}最多 8 项')
    return tuple(values)


def coefficient(text, index):
    raw = str(text).strip()
    if len(raw) > 48 or not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?', raw):
        raise ValueError(f'w{index} 请单独填写一个数字')
    return float(raw)


def widgets(app, *, draft=None, message=''):
    from . import ui_components as u
    from .scheduler_explain import last_summary
    store = app.store
    initial = config.current(store)
    plan = draft if draft is not None else initial
    rules = plan.rules
    fields = {}

    def guarded(fn):
        def run(widget=None):
            if (app.page != 'scheduler_settings' or app.store is not store
                    or getattr(app, '_scheduler_controls', None) is not fields):
                return
            try:
                fn()
            except ValueError as error:
                app.alert(str(error))
        return run

    def heading(text):
        return u.label(text, bold=True, size=17, margin_top=12)

    def hint(text):
        return u.label(text, size=13, color=u.MUTED)

    def action(text, fn, **style):
        return u.button(text, guarded(fn), compact=True, **style)

    def choose(name, options, selected):
        fields[name] = picker = u.selection(items=list(options.values()), value=options[selected])
        return picker

    def chosen(name, options):
        return next(k for k, label in options.items() if fields[name].value == label)

    def numeric(name, title, n):
        fields[name] = entry = u.toga.TextInput(value=str(n), style=u.Pack(flex=1, margin_bottom=6))
        return u.row(u.label(title, flex=1, size=14, margin_top=6), entry)

    def series(name, title, unit, values, minimum):
        rows = [numeric(f'{name}_{i+1}', f'{title} {i+1} · {unit}', values[i] if i < len(values) else '')
                for i in range(8)]
        count = max(minimum, len(values))
        body = u.col(*rows[:count])

        def resize(delta):
            nonlocal count
            if not minimum <= count + delta <= 8:
                if delta > 0:
                    raise ValueError(f'{title}最多 8 项')
                raise ValueError(f'{title}至少保留 1 项' if minimum else '复习日程已清空')
            if delta < 0:
                fields[f'{name}_{count}'].value = ''
            count += delta
            u.sync_children(body, rows[:count])

        controls = u.row(action('＋ 增加' + title, lambda: resize(1), flex=1),
                         action('－ 移除末项', lambda: resize(-1), flex=1))
        return body, controls

    def quantity(name, title):
        n = number(fields[name].value, title)
        lo, hi = config.BOUNDS[name]
        if not lo <= n <= hi:
            raise ValueError(f'{title}须在 {lo} 至 {hi} 之间')
        return n

    def entries(prefix):
        return (fields[f'{prefix}_{i}'] for i in range(1, 9))

    def form():
        # If a hidden draft is invalid, bring the offending group back into view.
        section = '学习安排'
        try:
            queue = config.Rules(quantity("new_limit", '每轮新项'), quantity('old_limit', '连续旧题'),
                                 chosen("familiar", DISCOUNTS), quantity("same_gap", '同词避让'),
                                 quantity('revisit_minutes', '回访提权'))
            section = '短期间隔'
            learn = intervals(entries('learn'), '初学间隔')
            relearn = intervals(entries('relearn'), '重学间隔')
            section = '长期调度'
            retention = number(fields['retention'].value, '目标保持率')
            if not 70 <= retention <= 99:
                raise ValueError('目标保持率请填写 70 至 99 的整数百分比')
            maximum = number(fields['maximum_interval'].value, '最长间隔', digits=5)
            if not 1 <= maximum <= long.MAX_INTERVAL:
                raise ValueError(f'最长间隔请填写 1 至 {long.MAX_INTERVAL} 的整数天数')
            section = '课程复习'
            window = number(fields['window'].value, '近期窗口')
            if not 0 <= window <= 365:
                raise ValueError('近期窗口请填写 0 至 365 的整数天数')
            days = intervals(entries('days'), '复习日程', limit=(window or 365)-1, required=False)
            course = long.checked_course(dict(window=window, days=days, tail=number(fields['tail'].value, '末段阈值')))
            returning = long.checked_return(dict(gap_days=number(fields['gap_days'].value, '复学间隔'),
                                                 confirm_hours=number(fields['confirm_hours'].value, '确认等待'),
                                                 expiry_days=number(fields['expiry_days'].value, '确认有效期')))
            section = '模型参数'
            weights = long.checked_parameters([coefficient(fields[f'w{i}'].value, i)
                                               for i in range(len(long.DEFAULT_PARAMETERS))])
            return config.validate(config.Plan(
                chosen("mode", MODES), chosen("tilt", TILTS), retention, learn, relearn, queue,
                maximum_interval=maximum, enable_fuzzing=chosen('enable_fuzzing', SPREAD),
                parameters=weights, course=course, returning=returning))
        except ValueError:
            switch(section)
            raise

    def preview(p, title):
        app.show_scheduler_settings(draft=p, message=title + ' · 仅预览，点击保存后生效')

    def save():
        config.apply(store, form(), expected=initial)
        if getattr(app, "back_stack", None) is not None:
            app.back_stack.discard({"learning_settings", "study_orientation"})
        app.show_scheduler_settings(message='已保存。长期间隔从下次评分起计算，近期规则从下次选题起生效。')

    def reset_weights():
        for i, value in enumerate(long.DEFAULT_PARAMETERS):
            fields[f'w{i}'].value = str(value)
        app.alert('已在草稿中恢复全部模型系数。其他设置保持不变，保存后生效。')

    def simulate():
        active, draft_intervals = config.examples(initial), config.examples(form())
        app.alert(f'试算（当前 → 草稿）　新卡选「很轻松」 {active[0]} → {draft_intervals[0]} 天。'
                  f'隔 30 天复习，选「记住了」 {active[1]} → {draft_intervals[1]} 天。'
                  '示例复习卡稳定度 30 天，难度 5。未计随机分散或提前复习，未保存修改。')

    def weights_panel():
        items = [heading('FSRS 6 · 高级参数'), hint('每行一个系数。第二行标明可用范围。日常调整可只改「长期调度」。'),
                 action('仅重置模型系数', reset_weights)]
        for title, group in GROUPS:
            items.append(heading(title))
            for i, name in group:
                lo, hi = long.LOWER_BOUNDS_PARAMETERS[i], long.UPPER_BOUNDS_PARAMETERS[i]
                items.append(numeric(f'w{i}', f'w{i} · {name}\n{lo:g} 至 {hi:g}', plan.parameters[i]))
        items.append(action('试算长期复习间隔', simulate))
        return u.col(*items)

    def plans_panel():
        fields['plan'] = code = u.toga.MultilineTextInput(placeholder='粘贴完整调度方案', style=u.Pack(height=100))
        fields['export'] = output = u.toga.MultilineTextInput(
            value=config.encode(initial), readonly=True, style=u.Pack(height=108))
        export = u.col()

        def toggle_export():
            u.sync_children(export, [] if export.children else [hint('长按复制已保存的方案。未保存的修改和学习记录不包含在内。'), output])

        def preset(key):
            return action(key, lambda: preview(config.presets()[key], key), flex=1)

        return u.col(heading('当前生效'), u.label(label_for(initial)),
                     heading('预设方案'), hint('预设会替换全部草稿。学习记录、题型和范围保持不变。'),
                     u.row(*(preset(k) for k in ('轻量', '均衡', '巩固'))),
                     action('恢复默认值', lambda: preview(config.Plan(), '默认')),
                     heading('导出'), action('显示或收起方案文本', toggle_export), export,
                     heading('导入'), hint('可直接粘贴旧版方案。1.0.55 中没有的设置沿用当前生效值。'), code,
                     action('预览导入方案', lambda: preview(config.decode(code.value, base=initial), '已读取方案')))

    panels = {
        '学习安排': u.col(
            heading('学习方式'), choose('mode', MODES, plan.mode),
            heading('广度优先 · 选题'), hint('以下设置仅用于广度优先。切换方式或偏重会重排候选题。'),
            u.label('新内容与复习的权重'), choose('tilt', TILTS, plan.tilt),
            numeric('new_limit', '每轮新项上限\n0 至 100', rules.new_limit),
            numeric('old_limit', '连续旧题上限\n0 至 20', rules.old_limit),
            hint('新项按内容与能力分别计数。新项上限填 0 表示不限。旧题上限填 0 表示跟随偏重。正在作答的题与必要回访优先。'),
            heading('广度优先 · 复习顺序'), u.label('熟悉旧题降频'), choose('familiar', DISCOUNTS, rules.familiar),
            numeric('same_gap', '同词避让 · 题\n0 至 10', rules.same_gap),
            numeric('revisit_minutes', '回访提权 · 分钟\n0 至 60', rules.revisit_minutes),
            hint('同词避让填 0 可关闭额外避让。回访提权填 0 表示到期即提权。必要的同词间隔仍然有效。'),
            heading('最近调度'), hint(last_summary(store) or '本次打开后还没有调度记录。学习时可查看「为什么练这题」。')),
        '短期间隔': u.col(
            heading('初学间隔'), hint('每行填一个分钟数。每组保留 1 至 8 步，按递增顺序填写 1 至 1440。空行不计。'),
            *series('learn', '初学', '分钟', plan.learn, 1),
            heading('重学间隔'), hint('遗忘后重新学习时使用。实际到期时间取决于评分。'),
            *series('relearn', '重学', '分钟', plan.relearn, 1)),
        '长期调度': u.col(
            heading('记忆保持率'), numeric('retention', '目标保持率 · %\n70 至 99', plan.retention),
            hint('课程与假名共用。保持率越高通常复习越频繁。'),
            heading('复习间隔'), numeric('maximum_interval', '最长间隔 · 天\n1 至 36500', plan.maximum_interval),
            hint('从下次正式评分起生效。设为 30 天时每次复习间隔最多为 30 天。已有到期时间保持不变。'),
            heading('分散复习日期'), choose('enable_fuzzing', SPREAD, plan.enable_fuzzing),
            hint('开启后可微调 3 天及以上的间隔。结果仍受最长间隔限制。'),
            action('试算长期复习间隔', simulate),
            action('调整 21 个模型系数', lambda: switch('模型参数'))),
        '课程复习': u.col(
            heading('近期窗口'), numeric('window', '窗口长度 · 天\n0 至 365', plan.course.window),
            hint('从首次评分起计算。填 0 关闭提前复习与近期排序。单独加练的最近 14 天保持不变。'),
            heading('提前复习日程'), hint('每行填第几天。最多 8 项，逐项递增且小于窗口天数。全部留空可跳过分段。'),
            *series('days', '日程', '天', plan.course.days, 0),
            numeric('tail', '末段阈值 · 天\n0 至 365', plan.course.tail),
            hint('日程结束后仍在窗口内，原间隔不超过阈值时满 24 小时可提前复习。填 0 关闭。'),
            heading('久未学习后复学'),
            numeric('gap_days', '停学提示 · 天\n7 至 365', plan.returning.gap_days),
            numeric('confirm_hours', '确认等待 · 小时\n1 至 168', plan.returning.confirm_hours),
            numeric('expiry_days', '确认有效期 · 天\n1 至 30', plan.returning.expiry_days),
            hint('有效期必须长于等待时间。修改只影响后续复学提示和新建的确认安排。')),
        '模型参数': weights_panel(),
        '方案管理': plans_panel(),
    }
    app._scheduler_controls = fields
    host = u.col()
    active = None

    def switch(name):
        nonlocal active
        if active == name:
            return
        def tab(key):
            return action(key, lambda: switch(key), dense=True, flex=1, selected=key == name)
        tabs = [u.row(*(tab(k) for k in row)) for row in (SECTIONS[:3], SECTIONS[3:])]
        u.sync_children(host, [*tabs, panels[name]])
        active = name

    switch('学习安排')
    parts = [host, action('保存调度设置', save, primary=True)]
    if message:
        parts.insert(0, u.label(message, bold=True))
    return parts

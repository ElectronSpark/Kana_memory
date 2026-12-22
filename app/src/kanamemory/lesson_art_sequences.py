"""Lesson graphics for time, transitions and combinations."""

from collections import Counter, defaultdict
from difflib import SequenceMatcher
import re

from .lesson_art_events import _opening


INK = '#193D37'
MUTED = '#58716C'
GREEN = '#096851'
BLUE = '#3158A0'
ORANGE = '#97501D'
TRACK = '#BDCEC7'
PALE = '#EAF5EF'
PALE_BLUE = '#EDF3FB'
PAPER = '#FFFFFF'

_READING = re.compile(r'(?:这里读|读)「([ぁ-ゖァ-ヺー]+)」[。]?$')
_INLINE_READING = re.compile(r'([一-龯々]+)[：:]([ぁ-ゖァ-ヺー]+)$')
_FORM = re.compile(r'[ぁ-ゖァ-ヺー一-龯々]+$')
# Shared kana can be part of different endings. Match the whole pair on the same stem.
_WHOLE_ENDINGS = (
    ('なければならない', 'なきゃ'), ('ない', 'なければならない'),
    ('ます', 'ません'), ('ます', 'ました'), ('です', 'でした'),
    ('い', 'くない'), ('る', 'られる'), ('る', 'させる'),
)
_CONNECTORS = {'が', 'に', 'を', 'の', 'は', 'で', 'へ', 'と', 'も', 'から', 'まで', 'ながら'}
_CALENDAR_UNITS = (
    {'ある日', '次の日', '昨日', '今日', '明日', '昨天', '今天', '明天'},
    {'前一周', '今週', '来週', '后一周'},
    {'上个月', '这个月', '来月'},
    {'ある年', '次の年', '前一年', '去年', '今年', '明年', '后一年'},
)
_DAY_LIGHT = {
    'おはようございます': 'rise', '朝': 'rise', '今朝': 'rise', '明け方': 'rise',
    '次日早晨': 'rise', '朝ご飯': 'rise', '早餐': 'rise',
    'こんにちは': 'day', '昼': 'day', '白天': 'day', '正午': 'day', '昼の十二時': 'day',
    '昼ご飯': 'day', '午餐': 'day',
    '夕方': 'set', '日が暮れる': 'set',
    'こんばんは': 'night', '入夜': 'night', '夜': 'night', '夜中': 'night',
    '今夜': 'night', '晩ご飯': 'night', '晚餐': 'night',
}


def _scale(art):
    return art.w / 340


def _fit(art, detail=False):
    minimum = 10 if detail else 12
    normal = 12 if detail else 17
    return max(normal, minimum / _scale(art)) * min(1.24, art.fs / 14)


def _lines(art, value, width, size):
    if not value:
        return []
    scale = _scale(art)
    return [line for paragraph in value.splitlines()
            for line in art._wrap_text(paragraph, width*scale, size*scale, balance=True)]


def _node_text(node):
    text, detail = node['text'], node.get('detail') or ''
    ruby = node.get('ruby', '')
    if node.get('text_role') == 'study' and not ruby:
        if inline := _INLINE_READING.fullmatch(text):
            text, ruby = inline.groups()
        elif reading := _READING.fullmatch(detail):
            ruby, detail = reading[1], ''
    return text, ruby, detail


def _layout(art, node, width):
    text, ruby, detail = _node_text(node)
    size, small = _fit(art), _fit(art, True)
    rows = []
    if ruby:
        rows.extend((line, small, True) for line in _lines(art, ruby, width, small))
    rows.extend((line, size, False) for line in _lines(art, text, width, size))
    rows.extend((line, small, True) for line in _lines(art, detail, width, small))
    return rows, sum(font * 1.23 for _, font, _ in rows)


def _label(p, x, top, rows, *, focus=False, particle=False):
    for line, size, small in rows:
        if particle and not small and line in _CONNECTORS:
            p.badge(x, top + size * .66, line, size * .86, strong=focus)
        else:
            p.text(x, top + size, line, size, MUTED if small else BLUE if focus else INK, not small)
            if focus and not small:
                p.line(x-9, top+size+3, x+9, top+size+3, BLUE, 1.8)
        top += size * 1.23


def _axis_x(position):
    return 25 + 290 * position


def _columns(art, indices, nodes):
    if not indices:
        return [], 0
    width = 316 / len(indices)
    plans = []
    for column, index in enumerate(indices):
        x = _axis_x(nodes[index]['at'])
        left, right = 12+width*column, 12+width*(column+1)
        rows, height = _layout(art, nodes[index], width-13)
        longest = max((art.measure(line, size * _scale(art)) / _scale(art)
                       for line, size, _ in rows), default=0)
        half = longest / 2 + 5
        center = min(max(x, left+half), right-half)
        plans.append((index, x, center, rows, height))
    return plans, max(plan[-1] for plan in plans)


def _span_tracks(art, spans):
    lanes = defaultdict(list)
    for span in spans:
        lanes[span.get('lane', 0)].append(span)
    tracks = []
    for lane, group in sorted(lanes.items()):
        group.sort(key=lambda s: s['start'])
        if any(a['end'] > b['start'] for a, b in zip(group, group[1:])):
            tracks.extend((lane, [span]) for span in group)
        else:
            tracks.append((lane, group))
    layouts = []
    for lane, group in tracks:
        labels = []
        for i, span in enumerate(group):
            width = 310 / len(group)
            center = (_axis_x(span['start']) + _axis_x(span['end'])) / 2
            small = _fit(art, True)
            lines = _lines(art, span['text'], width-8, small)
            half = max(art.measure(line, small * _scale(art)) / _scale(art)
                       for line in lines) / 2 + 5
            center = min(max(center, 15+i*width+half), 15+(i+1)*width-half)
            labels.append((span, center, lines))
        layouts.append((lane, labels, max(len(item[2]) for item in labels)))
    return layouts


def _time(art, diagram):
    nodes = diagram['nodes']
    ordered = sorted(range(len(nodes)), key=lambda i: nodes[i]['at'])
    spans, reference = diagram.get('spans', []), diagram.get('reference')
    axis = diagram.get('axis')
    focused = diagram.get('focus')
    if not spans and not axis and any({n['text'] for n in nodes} <= unit for unit in _CALENDAR_UNITS):
        _calendar_time(art, nodes, ordered, focused, reference)
        return
    small = _fit(art, True)
    daylight = [_DAY_LIGHT.get(node['text']) for node in nodes]
    sky = 26 if sum(state is not None for state in daylight) >= 2 else 0
    crowded = len(ordered) >= 4 or any(nodes[b]['at'] - nodes[a]['at'] < .18
                                       for a, b in zip(ordered, ordered[1:]))
    upper, upper_h = _columns(art, ordered[::2] if crowded else ordered, nodes)
    lower, lower_h = _columns(art, ordered[1::2] if crowded else [], nodes)
    y = upper_h + 29 + sky
    span_top = y + (lower_h+28 if lower else 22)
    tracks = _span_tracks(art, spans)
    track_height = sum(20 + count*small*1.23 for _, _, count in tracks)
    ref_y = span_top+track_height+7
    ref_lines = _lines(art, reference['text'], 142, small) if reference else []
    bottom = (ref_y+len(ref_lines)*small*1.23+7 if reference else
              span_top+track_height)
    axis_lines = [_lines(art, label, 140, small) for label in axis] if axis else []
    panel = art.panel(bottom + (max(map(len, axis_lines))*small*1.23+6 if axis_lines else 0))

    if reference:
        rx = _axis_x(reference['at'])
        panel.line(rx, y-11, rx, y+11 if lower else ref_y-4, ORANGE, 1.5, dashed=True)
        if lower:
            panel.line(rx, span_top-8, rx, ref_y-4, ORANGE, 1.5, dashed=True)
    last_known = max((node['at'] for node in nodes if not node.get('dashed')), default=0)
    future = nodes[ordered[-1]].get('dashed', False)
    panel.line(16, y, _axis_x(last_known) if future else 324, y, TRACK, 2, arrow=not future)
    if future:
        panel.line(_axis_x(last_known), y, 324, y, TRACK, 2, dashed=True, arrow=True)

    repeat = Counter(node['text'] for node in nodes)
    for above, plans in ((True, upper), (False, lower)):
        for i, x, center, rows, height in plans:
            node = nodes[i]
            color = BLUE if i == focused else GREEN
            if reference and node['at'] == reference['at']:
                color = ORANGE
            top = y-height-19 if above else y+19
            edge = top+height+3 if above else top-3
            panel.line(x, y-5 if above else y+5, center, edge, TRACK, 1.3,
                       dashed=node.get('dashed', False))
            panel.dot(x, y, 5.4 if i == focused or color == ORANGE else 4.6, color)
            if node.get('dashed') or color == ORANGE:
                panel.dot(x, y, 2.4, PAPER)
            _label(panel, center, top, rows, focus=i == focused)
            if sky and above and daylight[i]:
                _daylight(panel, center, top-13, daylight[i])

    for lane, labels, count in tracks:
        color = BLUE if lane % 2 else GREEN
        for span, center, lines in labels:
            start, end = _axis_x(span['start']), _axis_x(span['end'])
            group = sum(repeat[nodes[i]['text']] > 1 and span['start'] <= nodes[i]['at'] <= span['end']
                        for i in ordered) >= 3
            dashed = span.get('dashed', False)
            panel.line(start, span_top, end, span_top, color, 1.8 if group else 6, dashed=dashed)
            if not dashed:
                panel.line(start, span_top-5, start, span_top+5, color, 1.8)
                panel.line(end, span_top-5, end, span_top+5, color, 1.8)
            for row, line in enumerate(lines):
                panel.text(center, span_top+small*(1.18+row*1.23), line, small, color, True)
        span_top += 20 + count*small*1.23
    if reference:
        rx = _axis_x(reference['at'])
        panel.dot(rx, y, 6, ORANGE)
        panel.dot(rx, y, 2.8, PAPER)
        ref_x = min(max(70, rx), 270)
        for i, line in enumerate(ref_lines):
            panel.text(ref_x, ref_y+small*(i*1.23+1), line, small, ORANGE, True)
        if abs(ref_x-rx) > 10:
            panel.line(rx, ref_y-4, ref_x, ref_y-4, ORANGE, 1.2, dashed=True)
    for i, lines in enumerate(axis_lines):
        for row, line in enumerate(lines):
            panel.text(79 if not i else 261, bottom+small*(row*1.23+1), line, small, MUTED)


def _daylight(p, x, y, state):
    if state == 'night':
        p.dot(x, y, 8, BLUE)
        p.dot(x+4, y-3, 6.4, PAPER)
        return
    if state == 'day':
        p.dot(x, y, 7.5, '#E9AD4D')
        for dx, dy in ((-11, 0), (11, 0), (0, -11), (0, 11)):
            p.line(x+dx*.83, y+dy*.83, x+dx, y+dy, ORANGE, 1.1)
        return
    sun_y = y-3 if state == 'rise' else y+1
    p.dot(x, sun_y, 7.2, '#E9AD4D' if state == 'rise' else '#D78642')
    p.rect(x-11, y+3, 22, 7, PAPER)
    p.line(x-12, y+3, x+12, y+3, ORANGE, 1.2)


def _calendar_time(art, nodes, ordered, focus, reference):
    positions = [_axis_x(nodes[i]['at']) for i in ordered]
    boundaries = [12]+[(a+b)/2 for a, b in zip(positions, positions[1:])]+[328]
    widths = [b-a for a, b in zip(boundaries, boundaries[1:])]
    if min(widths) < 48:
        boundaries = [12+316*i/len(nodes) for i in range(len(nodes)+1)]
    plans = [_layout(art, nodes[index], b-a-12)
             for index, a, b in zip(ordered, boundaries, boundaries[1:])]
    bottom = max(height for _, height in plans)+17
    small = _fit(art, True)
    reference_text = _lines(art, reference['text'], 155, small) if reference else []
    p = art.panel(bottom+17+len(reference_text)*small*1.23)
    for index, left, right, (rows, _) in zip(ordered, boundaries, boundaries[1:], plans):
        emphasis = index == focus
        p.rect(left+2, 5, right-left-4, bottom-5, PALE_BLUE if emphasis else PALE, r=6)
        if emphasis:
            p.line(left+8, 5, right-8, 5, BLUE, 3)
        _label(p, (left+right)/2, 12, rows, focus=emphasis)
    if reference:
        rx = _axis_x(reference['at'])
        p.line(rx, bottom-4, rx, bottom+6, ORANGE, 1.6, dashed=True)
        p.dot(rx, bottom, 3, ORANGE)
        for i, line in enumerate(reference_text):
            p.text(min(max(rx, 85), 255), bottom+10+small*(i*1.23+1), line, small, ORANGE, True)


def _flow_edges(diagram):
    return diagram.get('edges') or [{'from': index, 'to': index+1}
                                    for index in range(len(diagram['nodes'])-1)]


def _short_flow(art, diagram, *, combine=False):
    nodes = diagram['nodes']
    width = 308 / len(nodes)
    plans = [_layout(art, node, width-16) for node in nodes]
    edge_labels = [_lines(art, edge.get('text', ''), 172, _fit(art, True))
                   for edge in _flow_edges(diagram)]
    dense = max(height for _, height in plans) > 92
    if dense or len(nodes) > 3 or any(len(lines) > 1 for lines in edge_labels):
        _vertical_flow(art, diagram, combine=combine)
        return
    detail = _fit(art, True)
    x = [16+width*(i+.5) for i in range(len(nodes))]
    head = detail*1.35+10 if any(edge_labels) else 9
    height = max(h for _, h in plans)
    p = art.panel(head+height+40)
    rail = head+height+18
    for index, (rows, _) in enumerate(plans):
        focus = diagram.get('focus') == index
        _label(p, x[index], head, rows, focus=focus, particle=combine or focus)
        p.dot(x[index], rail, 5 if focus else 3.8, BLUE if focus else GREEN)
    repeats = len({node['text'] for node in nodes}) == 1
    for edge, labels in zip(_flow_edges(diagram), edge_labels):
        start, end = x[edge['from']], x[edge['to']]
        direction = 1 if start < end else -1
        if combine and not diagram.get('edges'):
            p.line(start+direction*6, rail, end-direction*6, rail, TRACK, 2)
            if not repeats:
                p.line((start+end)/2, rail-6, (start+end)/2, rail+6, GREEN, 1.6)
        else:
            p.line(start+direction*7, rail, end-direction*8, rail, GREEN, 2.2,
                   dashed=edge.get('dashed', False), arrow=True)
        if labels:
            p.text((start+end)/2, detail+4, labels[0], detail, BLUE, True)


def _vertical_flow(art, diagram, *, combine=False):
    nodes = diagram['nodes']
    edges = _flow_edges(diagram)
    reverse = len(nodes) == 2 and edges[0]['from'] == 1
    order = list(reversed(range(len(nodes)))) if reverse else list(range(len(nodes)))
    for number, index in enumerate(order):
        art.node(nodes[index], focus=diagram.get('focus') == index)
        if number == len(nodes)-1:
            break
        edge = edges[number]
        if edge.get('text'):
            art.label(edge['text'], 13, BLUE, True)
        p = art.panel(28)
        if combine and not diagram.get('edges'):
            p.line(170, 5, 170, 23, GREEN, 1.6)
            p.line(161, 14, 179, 14, GREEN, 1.6)
        else:
            p.line(170, 4, 170, 24, GREEN, 2, dashed=edge.get('dashed', False), arrow=True)


def _form_pairs(diagram):
    nodes = diagram['nodes']
    first, last = nodes[0], nodes[-1]
    if first.get('text_role') != 'study' or last.get('text_role') != 'study':
        return []
    sources, results = first['text'].split('／'), last['text'].split('／')
    if len(sources) != len(results) or not all(_FORM.fullmatch(word) for word in sources+results):
        return []
    if len(nodes) == 2 and not any(
        cue in (node.get('detail') or '') for node in nodes for cue in ('完整', '缩约', '缩略')
    ) and not any(cue in edge.get('text', '') for edge in diagram.get('edges', [])
                  for cue in ('→', '省略')):
        return []
    pairs = list(zip(sources, results))
    if not all(a[0] == b[0] and a != b for a, b in pairs):
        return []
    if len(nodes) > 2 and not any(
        (n['text'].startswith((sources[0][0], '去', '删', '不')) or
         (n['text'].startswith('把') and '换成' in n['text']) or
         any(mark in n['text'] for mark in ('→', '＋', '／'))) for n in nodes[1:-1]
    ):
        return []
    return pairs


def _segments(p, x, baseline, parts, size, limit, color, fill):
    width = sum(p.art.measure(text, size * p.scale) for text, changed in parts) / p.scale
    if width > limit:
        size *= limit / width
        width = limit
    left = x-width/2
    for text, changed in parts:
        glyph_width = p.art.measure(text, size*p.scale) / p.scale
        center = left+glyph_width/2
        if changed:
            p.rect(left-1, baseline-size*.96, glyph_width+2, size*1.17, fill, r=4)
            p.line(center-min(11, glyph_width*.35), baseline+size*.16,
                   center+min(11, glyph_width*.35), baseline+size*.16, color, 1.6)
        p.text(center, baseline, text, size, color if changed else INK, changed)
        left += glyph_width


def _segment_rows(art, parts, size):
    text = ''.join(part for part, _ in parts)
    lines = _lines(art, text, 306, size)
    if len(lines) > 1 and len(parts) == 2 and len(parts[0][0]) > 1 and not parts[0][1] and parts[1][1]:
        limit = 306 * _scale(art)
        if all(art.measure(part, size*_scale(art)) <= limit for part, _ in parts):
            return [[part] for part in parts]
    rows = []
    offset = 0
    for line in lines:
        start = 0
        runs = []
        for part, changed in parts:
            end = start+len(part)
            lo, hi = max(start, offset), min(end, offset+len(line))
            if lo < hi:
                runs.append((text[lo:hi], changed))
            start = end
        rows.append(runs)
        offset += len(line)
    return rows


def _changed_parts(before, after):
    for old, new in _WHOLE_ENDINGS:
        if before.endswith(old) and after.endswith(new):
            stem = before.removesuffix(old)
            if stem and stem == after.removesuffix(new):
                return [[(stem, False), (old, True)], [(stem, False), (new, True)]]
    groups = [[], []]
    for operation, a, b, c, d in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if a < b:
            groups[0].append((before[a:b], operation != 'equal'))
        if c < d:
            groups[1].append((after[c:d], operation != 'equal'))
    return groups


def _word_change(art, diagram, pairs):
    source, *middle, result = diagram['nodes']
    small = _fit(art, True)
    scale = _scale(art)
    size = max(23, _fit(art)*1.14, art.fs/scale)
    stacked = any(art.measure(word, size*scale) > 132*scale for pair in pairs for word in pair)
    details = [_lines(art, node.get('detail', ''), 300 if stacked else 137, small)
               for node in (source, result)]
    if not stacked:
        row_height = size+11
        p = art.panel(row_height*len(pairs)+max(map(len, details))*small*1.23+12)
    for index, (before, after) in enumerate(pairs):
        groups = _changed_parts(before, after)
        if stacked:
            first_rows, second_rows = (_segment_rows(art, group, size) for group in groups)
            step = size*1.27
            first_last = size+6+(len(first_rows)-1)*step
            first_notes, second_notes = (len(lines)*small*1.23 for lines in details)
            arrow_top = first_last+first_notes+12
            second = arrow_top+25+size
            second_last = second+(len(second_rows)-1)*step
            p = art.panel(second_last+second_notes+13)
            for row, parts in enumerate(first_rows):
                _segments(p, 170, size+6+row*step, parts, size, 306, ORANGE, '#FFF0D9')
            p.line(170, arrow_top, 170, arrow_top+18, GREEN, 2.1, arrow=True)
            for row, parts in enumerate(second_rows):
                _segments(p, 170, second+row*step, parts, size, 306, BLUE, PALE_BLUE)
            for baseline, lines in zip((first_last+5, second_last+5), details):
                for row, line in enumerate(lines):
                    p.text(170, baseline+small*(row*1.23+1), line, small, MUTED)
        else:
            baseline = size+5+index*row_height
            _segments(p, 80, baseline, groups[0], size, 132, ORANGE, '#FFF0D9')
            _segments(p, 260, baseline, groups[1], size, 132, BLUE, PALE_BLUE)
            p.line(154, baseline-size*.34, 186, baseline-size*.34, GREEN, 2.1, arrow=True)
    if not stacked:
        for x, lines in zip((80, 260), details):
            for index, line in enumerate(lines):
                p.text(x, row_height*len(pairs)+small*(index*1.23+1), line, small, MUTED)
    for step in middle:
        art.node(step, size=15)
    for edge in diagram.get('edges', []):
        if edge.get('text'):
            art.label(edge['text'], 13, BLUE, True)


_STATES = {
    '窗关着': ('window', False), '窗关了': ('window', False), '窗开着': ('window', True),
    '门关了': ('door', False), '门开着': ('door', True),
    '灯亮着': ('lamp', True), '灯熄灭了': ('lamp', False),
    '电视关着': ('tv', False), '电视开着': ('tv', True),
    '人在房间内': ('room', True), '人在房间外': ('room', False),
    '场所内': ('room', True), '场所外': ('room', False),
    '书在包里': ('bag', True), '书在包外': ('bag', False),
    '人在电车上': ('train', True), '人在站台': ('train', False), '人到站台上': ('train', False),
    '书放在桌上': ('book', True), '书在桌上': ('book', True),
    '书拿在手里': ('book', False), '书到了手中': ('book', False),
    '车在行驶': ('car', True), '車が止まる': ('car', False),
}


def _figure(p, x, y):
    p.dot(x, y-14, 5, BLUE)
    p.line(x, y-7, x, y+5, BLUE, 4)
    p.line(x-7, y-5, x+7, y-5, BLUE, 2.5)
    p.line(x, y+3, x-5, y+13, BLUE, 2.5)
    p.line(x, y+3, x+5, y+13, BLUE, 2.5)


def _little_book(p, x, y):
    p.poly([(x-13, y-7), (x+8, y-10), (x+13, y+4), (x-9, y+8)], '#D99055', ORANGE)
    p.line(x-9, y+6, x+11, y+2, PAPER, 1.4)


def _state(p, x, y, scene, active):
    if scene in {'window', 'door'}:
        _opening(p, x, y, scene, active, .84)
    elif scene == 'lamp':
        if active:
            p.dot(x, y-5, 27, '#FFF0D0')
            for dx, dy in ((-23, -4), (-16, -20), (0, -26), (16, -20), (23, -4)):
                p.line(x+dx*.76, y-4+dy*.76, x+dx, y-4+dy, '#BC711C', 1.8)
        p.dot(x, y-5, 11, '#F7C964' if active else '#CAD4CE')
        p.rect(x-5, y+3, 10, 11, TRACK, MUTED, 2)
        p.line(x-4, y+9, x+4, y+9, MUTED, 1.4)
    elif scene == 'tv':
        p.rect(x-35, y-25, 70, 46, '#273F44', INK, 6)
        p.rect(x-29, y-20, 58, 34, '#C9E7F2' if active else '#596D70', r=3)
        if active:
            p.dot(x+14, y-11, 4, '#F6C96C')
            p.poly([(x-28, y+12), (x-11, y-4), (x+1, y+6), (x+12, y-1), (x+28, y+12)], '#7FBAA0')
        p.line(x-13, y+26, x+13, y+26, INK, 2.6)
    elif scene == 'room':
        p.rect(x-34, y-25, 57, 48, PALE, MUTED, 3)
        p.line(x+23, y-25, x+23, y+23, ORANGE, 2.4)
        _figure(p, x-9 if active else x+40, y+6)
    elif scene == 'bag':
        p.poly([(x-23, y-4), (x-15, y-18), (x+13, y-18), (x+21, y-4)], PALE, GREEN)
        _little_book(p, x if active else x+38, y-8)
        p.poly([(x-23, y-4), (x+22, y-4), (x+20, y+19), (x-22, y+19)], '#6BAF98', GREEN)
        p.line(x-10, y+7, x+10, y+7, PAPER, 2)
    elif scene == 'train':
        p.rect(x-38, y-22, 74, 34, '#D4E9E1', MUTED, 7)
        p.rect(x-31, y-17, 16, 14, '#F0F6FB', MUTED, 2)
        p.rect(x-8, y-18, 21, 29, PAPER, MUTED, 2)
        p.rect(x+19, y-17, 12, 14, '#F0F6FB', MUTED, 2)
        p.line(x-41, y+18, x+49, y+18, MUTED, 2.3)
        _figure(p, x+2 if active else x+45, y+3)
    elif scene == 'book':
        _little_book(p, x, y-4)
        if active:
            p.line(x-31, y+5, x+31, y+5, ORANGE, 3)
            p.line(x-23, y+6, x-23, y+24, MUTED, 3)
            p.line(x+23, y+6, x+23, y+24, MUTED, 3)
        else:
            p.poly([(x-21, y+10), (x+1, y+8), (x+14, y+3), (x+24, y+9),
                    (x+8, y+19), (x-17, y+23)], '#F7CEA3', ORANGE)
    elif scene == 'car':
        if active:
            p.line(x-45, y-4, x-27, y-4, BLUE, 1.7)
            p.line(x-39, y+6, x-28, y+6, BLUE, 1.7)
        p.poly([(x-25, y+9), (x-23, y-2), (x-15, y-6), (x-9, y-15),
                (x+12, y-15), (x+20, y-5), (x+27, y-1), (x+29, y+9)], '#6BAF98', GREEN)
        p.poly([(x-12, y-6), (x-7, y-12), (x+10, y-12), (x+15, y-6)], '#E6F4F9')
        p.dot(x-14, y+10, 5, INK)
        p.dot(x+17, y+10, 5, INK)


def _state_change(art, diagram, before, after):
    nodes = diagram['nodes']
    first, last = nodes[0], nodes[-1]
    layouts = [_layout(art, node, 130) for node in (first, last)]
    p = art.panel(87+max(height for _, height in layouts))
    for i, (x, state, (rows, _)) in enumerate(zip((78, 262), (before, after), layouts)):
        p.rect(x-62, 5, 124, 68, PALE if not i else PALE_BLUE, r=10)
        _state(p, x, 39, *state)
        _label(p, x, 80, rows, focus=diagram.get('focus') == (0 if not i else len(nodes)-1))
    p.line(147, 39, 193, 39, GREEN, 2.7, arrow=True)
    if len(nodes) > 2:
        art.node(nodes[1], focus=True)


def _quantity_change(art, diagram, increase):
    first, step, last = diagram['nodes']
    layouts = [_layout(art, node, 115) for node in (first, last)]
    p = art.panel(91+max(height for _, height in layouts))
    first_y, last_y = (63, 25) if increase else (25, 63)
    p.line(43, 75, 299, 75, TRACK, 1.9)
    p.line(77, first_y, 263, last_y, BLUE, 3.2, arrow=True)
    for x, y, (rows, _) in zip((77, 263), (first_y, last_y), layouts):
        p.line(x, y, x, 75, TRACK, 1.4, dashed=True)
        p.dot(x, y, 4.7, BLUE)
        _label(p, x, 85, rows)
    art.node(step, focus=True)


def _season_cycle(art, nodes, focus):
    small = _fit(art, True)
    details = [_lines(art, node.get('detail', ''), 127, small) for node in nodes]
    lower = 95+max(len(lines) for lines in details[:2])*small*1.23
    p = art.panel(lower+27+max(len(lines) for lines in details[2:])*small*1.23+8)
    points = ((96, 28), (244, 28), (244, lower), (96, lower))
    p.line(122, 28, 218, 28, GREEN, 2.2, arrow=True)
    p.line(218, lower, 122, lower, GREEN, 2.2, arrow=True)
    for x, path in ((300, ((270, 28), (270, lower))), (40, ((70, lower), (70, 28)))):
        (from_x, from_y), (to_x, to_y) = path
        p.line(from_x, from_y, x, from_y, GREEN, 2.2)
        p.line(x, from_y, x, to_y, GREEN, 2.2)
        p.line(x, to_y, to_x, to_y, GREEN, 2.2, arrow=True)
    fills = (PALE, '#FFF1D9', '#FFEBDD', PALE_BLUE)
    for index, (node, (cx, cy), fill, lines) in enumerate(zip(nodes, points, fills, details)):
        if index == focus:
            p.dot(cx, cy, 24, ORANGE)
        p.dot(cx, cy, 21, fill)
        p.text(cx, cy+7, node['text'], _fit(art), ORANGE if index == focus else INK, True)
        for row, line in enumerate(lines):
            p.text(cx, cy+24+small*(row*1.23+1), line, small, MUTED)


def _flow(art, diagram):
    nodes = diagram['nodes']
    first, last = nodes[0]['text'], nodes[-1]['text']
    before, after = _STATES.get(first), _STATES.get(last)
    if before and after and before[0] == after[0]:
        _state_change(art, diagram, before, after)
    elif (first, last) in {('价格高', '降价之后'), ('人数少', '人数多')}:
        _quantity_change(art, diagram, first == '人数少')
    elif [node['text'] for node in nodes] == ['春', '夏', '秋', '冬']:
        _season_cycle(art, nodes, diagram.get('focus'))
    elif pairs := _form_pairs(diagram):
        _word_change(art, diagram, pairs)
    else:
        _short_flow(art, diagram)


def _joined(art, diagram, edges):
    nodes = diagram['nodes']
    target = edges[0]['to']
    columns = len(edges)
    width = 314/columns
    source = [_layout(art, nodes[edge['from']], width-12) for edge in edges]
    small = _fit(art, True)
    captions = [_lines(art, edge.get('text', ''), width-12, small) for edge in edges]
    start = max(height for _, height in source) + 15
    join = start+max(map(len, captions), default=0)*small*1.23+21
    panel = art.panel(join+26)
    for index, (edge, (rows, _), lines) in enumerate(zip(edges, source, captions)):
        cx = 13+(index+.5)*width
        focus = diagram.get('focus') == edge['from']
        _label(panel, cx, 4, rows, focus=focus)
        panel.dot(cx, start, 4.2, BLUE if focus else GREEN)
        label_bottom = start
        if lines:
            for row, line in enumerate(lines):
                panel.text(cx, start+small*(row*1.23+1)+6, line, small, BLUE)
            label_bottom += len(lines)*small*1.23+7
        panel.line(cx, label_bottom+3, cx, join, TRACK, 1.8, dashed=edge.get('dashed', False))
        panel.line(cx, join, 170, join, GREEN, 2, dashed=edge.get('dashed', False))
    panel.line(170, join, 170, join+17, GREEN, 2.4, arrow=True)
    art.node(nodes[target], focus=diagram.get('focus', target) == target)


def _composition(art, diagram):
    edges = diagram.get('edges', [])
    if len(edges) >= 2 and len({edge['to'] for edge in edges}) == 1:
        _joined(art, diagram, edges)
    else:
        _short_flow(art, diagram, combine=True)


_RENDERERS = {'timeline': _time, 'flow': _flow, 'composition': _composition}


def render(art, diagram):
    """Draw relationships from the catalogue and leave captions to the caller."""
    draw = _RENDERERS.get(diagram['kind'])
    if draw is None:
        return False
    draw(art, diagram)
    return True

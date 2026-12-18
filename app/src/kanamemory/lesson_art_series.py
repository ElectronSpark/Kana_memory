"""Equal mora tracks, ordinal comparisons and paired examples."""
import math

from .lesson_art import Panel
from .lesson_diagram_scene import BLUE, GREEN, INK, MUTED


_TRACK = '#BCDBD3'
_SOFT = '#EAF4EF'
_FOCUS = '#DDEFFB'
_AMBER = '#A65D28'
_LIGHT_AMBER = '#FBF1DE'


def _mora_rows(art, nodes, font_size, *, compact=False):
    scale = art.w/340
    glyph_width = max(art.measure(node['text'], font_size) for node in nodes)/scale
    needed = max(42, glyph_width+15)
    compact_fit = compact and art.w >= 320 and glyph_width*.88+7 <= 312/len(nodes)
    columns = len(nodes) if compact_fit else max(1, int(312/needed))
    rows = math.ceil(len(nodes)/columns)
    count, extra = divmod(len(nodes), rows)
    start = 0
    for row in range(rows):
        stop = start+count+(row < extra)
        yield start, stop, 312/min(columns, len(nodes))
        start = stop


def _mora_detail(art, nodes):
    for node in nodes:
        if detail := node.get('detail'):
            art.label(node['text']+' · '+detail, size=13)


def _beat_marker(p, x, y, node, focused):
    text, detail = node['text'], node.get('detail', '')
    ink = BLUE if focused else GREEN
    if text == 'ー':
        p.line(x-12, y, x+12, y, ink, 4)
        p.dot(x-12, y, 2, ink)
        p.dot(x+12, y, 2, ink)
    elif text in ('っ', 'ッ') and '摩擦' not in detail:
        p.line(x-5, y-5, x-5, y+5, ink, 2.3)
        p.line(x+5, y-5, x+5, y+5, ink, 2.3)
    elif text in ('っ', 'ッ'):
        for shift, height in zip((-9, -3, 3, 9), (3, 6, 4, 7)):
            p.line(x+shift, y-height, x+shift, y+height, ink, 2)
    elif text in ('ん', 'ン'):
        p.oval(x, y, 8, 3, ink)
    else:
        p.dot(x, y, 4, ink)


def _beats(art, diagram):
    nodes = diagram['nodes']
    font = min(27, 18*art.fs/14)
    focused = frozenset(diagram.get('highlight', []))
    rows = list(_mora_rows(art, nodes, font))
    local_size = font*340/art.w
    tile_height = local_size+12
    row_height = tile_height+45
    p = art.panel(8+row_height*len(rows))
    for row, (start, stop, step) in enumerate(rows):
        origin = 170-step*(stop-start)/2
        y = 6+row*row_height
        track = y+tile_height+10
        p.line(origin, track, 340-origin, track, _TRACK, 2.2)
        for i in range(start, stop):
            x = origin+(i-start+.5)*step
            node = nodes[i]
            focus = i in focused
            tile = p.rect(x-step/2+3, y, step-6, tile_height, _FOCUS if focus else _SOFT, r=7)
            tile['node_index'] = i
            p.word(x, y+tile_height-7, node, local_size, BLUE if focus else INK, True, max_width=step-10)
            _beat_marker(p, x, track, node, focus)
            p.text(x, track+24, str(i+1), 15, MUTED, focus, max_width=step-9)
    art.label(str(len(nodes))+' 拍', size=15, color=GREEN, bold=True)
    _mora_detail(art, nodes)


def _pitch(art, diagram):
    from .pitch_practice_ui import diagram_data, validate_pitch_data

    validate_pitch_data(**{key: value for key, value in diagram_data(diagram).items() if key != 'label'})
    nodes, values = diagram['nodes'], diagram['levels']
    boundary = diagram.get('particle_from', len(nodes))
    number = diagram.get('number')
    counts = f'词 · {boundary} 拍' if number is None else f'词 · {boundary} 拍    调号 [{number}]'
    art.label(counts, size=14, color=GREEN, bold=True)
    font = min(25, 17*art.fs/14)
    rows = list(_mora_rows(art, nodes, font, compact=True))
    local_size = font*340/art.w
    tile_height = local_size+13
    row_height = tile_height+73
    p = art.panel(8+row_height*len(rows))
    for row, (start, stop, step) in enumerate(rows):
        origin = 180-step*(stop-start)/2
        end = 2*180-origin
        high, low = 18+row*row_height, 52+row*row_height
        p.line(origin, high, end, high, _TRACK, 1.3)
        p.line(origin, low, end, low, _TRACK, 1.3)
        p.text(origin-8, high+5, '高', 13, MUTED, max_width=16)
        p.text(origin-8, low+5, '低', 13, MUTED, max_width=16)
        p.rect(origin, low+12, end-origin, tile_height, _SOFT, r=8)
        if start <= boundary < stop:
            bx = origin+step*(boundary-start)
            p.rect(bx, low+12, end-bx, tile_height, _LIGHT_AMBER, r=8)
            p.line(bx, high-8, bx, low+tile_height+14, _AMBER, 1.25, dashed=True)
        elif boundary < start:
            p.rect(origin, low+12, end-origin, tile_height, _LIGHT_AMBER, r=8)
        points = [(origin+step*(i-start+.5), high if values[i] else low) for i in range(start, stop)]
        if start:
            p.line(origin+2, points[0][1], *points[0], MUTED, 1.7, dashed=True)
        if stop < len(nodes):
            p.line(*points[-1], end-2, points[-1][1], MUTED, 1.7, dashed=True)
        for i, ((x, y), node) in enumerate(zip(points, nodes[start:stop]), start):
            if i > start:
                px, py = points[i-start-1]
                p.line(px, py, x, y, GREEN, 3)
            p.dot(x, y, 5, _AMBER if i >= boundary else GREEN)['node_index'] = i
            p.word(x, low+tile_height+6, node, local_size, _AMBER if i >= boundary else INK, True, max_width=step-7)
    _mora_detail(art, nodes)


def _scale_mode(diagram):
    axis = diagram.get('axis', [])
    label = diagram['label']
    if axis == ['年幼', '年长']:
        return 'family'
    if axis == ['左边', '右边']:
        return 'sides'
    if axis == ['后面', '前面']:
        return 'depth'
    if any(term in label for term in ('客气', '礼貌', '称呼', '郑重', '语气')):
        return 'speech'
    if axis and '更便宜' in axis[-1]:
        return 'price_reverse'
    for term, mode in (('距离', 'distance'), ('重量', 'weight'), ('长度', 'length'), ('空间', 'area'),
                       ('尺寸', 'area'), ('高度', 'height'), ('多高', 'height'), ('数量', 'count'),
                       ('速度', 'speed'), ('下雨', 'weather'), ('便宜', 'price'), ('价格', 'price')):
        if term in label:
            return mode
    return 'degree'


def _person(p, x, y, tone):
    p.dot(x, y-12, 6, tone)
    p.rect(x-9, y-4, 18, 17, tone, r=5)
    p.line(x-4, y+12, x-4, y+20, tone, 3)
    p.line(x+4, y+12, x+4, y+20, tone, 3)


def _measure_icon(p, mode, x, y, index, total, ink):
    progress = index/max(1, total-1)
    if mode == 'family':
        _person(p, x, y, ink)
    elif mode == 'speech':
        p.rect(x-20, y-13, 40, 22, _SOFT, ink, r=7)
        p.poly([(x-11, y+7), (x-2, y+7), (x-11, y+14)], ink)
        for shift in (-8, 0, 8):
            p.dot(x+shift, y-2, 1.6, ink)
    elif mode in {'distance', 'length', 'speed'}:
        end = x-20+18+24*progress
        p.line(x-20, y, end, y, ink, 3, arrow=mode == 'speed')
        p.line(x-20, y-7, x-20, y+7, ink, 1.8)
        if mode != 'speed':
            p.line(end, y-7, end, y+7, ink, 1.8)
    elif mode == 'weight':
        depth = 5+12*progress
        p.poly([(x-19, y-13), (x+19, y-13), (x+12, y+depth), (x-12, y+depth)], _SOFT, ink)
        p.line(x-11, y-5, x+11, y-5, ink, 1.6)
    elif mode in {'area', 'height'}:
        w = 15+(24*progress if mode == 'area' else 0)
        h = 15+21*progress
        p.rect(x-w/2, y+14-h, w, h, _SOFT, ink, r=3)
        p.line(x-23, y+15, x+23, y+15, ink, 1.3)
    elif mode in {'price', 'price_reverse'}:
        if mode == 'price_reverse':
            progress = 1-progress
        offsets = [(-8, 6), (8, 6)]
        if progress > .3:
            offsets = [(-16, -7), (0, -7), (16, -7), *offsets]
        for dx, dy in offsets:
            xx, yy = x+dx, y+dy
            p.dot(xx, yy, 7.5, '#B68038')
            p.dot(xx, yy, 6, '#F7D99A')
            p.rect(xx-1.4, yy-1.4, 2.8, 2.8, '#8B622C', r=.5)
    elif mode == 'count':
        count = 2+round(3*progress)
        for offset in range(count):
            xx, yy = x+(offset%3-1)*12, y+(offset//3-.5)*12
            p.dot(xx, yy, 4, ink)
    elif mode == 'weather':
        if index == 0:
            p.dot(x, y, 11, '#EFB95C')
            for step in range(8):
                angle = math.pi*step/4
                p.line(x+14*math.cos(angle), y+14*math.sin(angle),
                       x+19*math.cos(angle), y+19*math.sin(angle), _AMBER, 1.4)
        else:
            p.oval(x, y, 21, 10, _TRACK)
            p.oval(x-5, y-7, 12, 11, _TRACK)
            if index == total-1:
                for shift in (-10, 1, 12):
                    p.line(x+shift, y+11, x+shift-3, y+20, BLUE, 1.7)


def _position_scale(art, diagram, mode):
    nodes, focus = diagram['nodes'], diagram.get('focus')
    measure = Panel(art, art.y, 1)
    width = 102
    tones = [BLUE if i == focus else GREEN for i in range(3)]
    if mode == 'sides':
        top = 65
        p = art.panel(top+max(measure.card_height(width, node) for node in nodes)+7)
        _person(p, 170, 30, tones[1])
        p.line(150, 31, 60, 31, tones[0], 2.1, arrow=True)
        p.line(190, 31, 280, 31, tones[2], 2.1, arrow=True)
        anchors = ((60, 31), (170, 52), (280, 31))
        cards = [(x, top) for x, _ in anchors]
    else:
        anchors = ((170, 20), (170, 85), (170, 106))
        cards = [(68, 9), (170, 122), (272, 79)]
        p = art.panel(max(y+measure.card_height(width, node) for (_, y), node in zip(cards, nodes))+7)
        p.poly([(148, 12), (192, 12), (216, 113), (124, 113)], _SOFT)
        p.line(170, 15, 170, 111, _TRACK, 2, dashed=True)
        p.rect(150, 56, 40, 27, '#D5E6DA', GREEN, r=2)
        p.poly([(145, 57), (170, 37), (195, 57)], GREEN)
        p.rect(165, 68, 10, 15, '#FFFFFF', r=1)
        p.line(170, 20, 122, 20, tones[0], 1.8)
        p.line(170, 106, 219, 106, tones[2], 1.8)
    for i, ((x, y), (card_x, card_y), node) in enumerate(zip(anchors, cards, nodes)):
        if mode == 'sides':
            p.line(x, y+4, x, card_y, _TRACK, 1.3)
        if i != 1:
            p.dot(x, y, 5.8 if i == focus else 4.2, tones[i])['node_index'] = i
        p.card(card_x, card_y, width, node, focus=i == focus)


def _scale(art, diagram):
    nodes, mode = diagram['nodes'], _scale_mode(diagram)
    if mode in {'sides', 'depth'} and len(nodes) == 3:
        _position_scale(art, diagram, mode)
        return
    if mode in {'sides', 'depth'}:
        mode = 'degree'
    if len(nodes) > 4:
        return _scale_many(art, diagram)
    gap = 5
    width = (316-gap*(len(nodes)-1))/len(nodes)
    card_y = 77 if mode != 'degree' else 47
    measure = Panel(art, art.y, 1)
    heights = [measure.card_height(width, node) for node in nodes]
    p = art.panel(card_y+max(heights)+7)
    axis_y = card_y-15
    p.rect(15, axis_y-5, 310, 11, _SOFT, r=5)
    p.line(20, axis_y, 321, axis_y, MUTED, 1.65, arrow=True)
    for i, node in enumerate(nodes):
        x = 12+width/2+i*(width+gap)
        focus = i == diagram.get('focus')
        ink = BLUE if focus else GREEN
        if mode != 'degree':
            _measure_icon(p, mode, x, 29, i, len(nodes), ink)
        p.dot(x, axis_y, 6 if focus else 4.4, ink)['node_index'] = i
        if focus:
            p.dot(x, axis_y, 2.2, '#FFFFFF')
        p.line(x, axis_y+5, x, card_y, _TRACK, 1.4)
        p.card(x, card_y, width, node, focus=focus)
    if diagram.get('axis'):
        art.label(' → '.join(diagram['axis']), size=13, color=MUTED)


def _scale_many(art, diagram):
    nodes = diagram['nodes']
    _scale_axis(art, diagram, len(nodes))
    for i, node in enumerate(nodes):
        art.node(node, focus=i == diagram.get('focus'))


def _scale_axis(art, diagram, count):
    p = art.panel(38)
    p.line(24, 13, 316, 13, MUTED, 2, arrow=True)
    for i in range(count):
        x = 29+276*i/(count-1)
        p.dot(x, 13, 5 if i == diagram.get('focus') else 3.8,
              BLUE if i == diagram.get('focus') else GREEN)['node_index'] = i
    if diagram.get('axis'):
        art.label(' → '.join(diagram['axis']), size=13)


def _contrast_icon(diagram):
    text = ' '.join(node['text'] for node in diagram['nodes'])
    label = diagram['label']
    for cue, scene in (('窗帘', 'curtain'), ('ドアから', 'door'), ('映画館', 'film'), ('眼鏡', 'glasses'),
                       ('頭が痛い', 'person'), ('海が見える', 'sea'), ('細かい', 'objects'), ('写る', 'camera'),
                       ('勝つ', 'finish'), ('机を動かす', 'move'), ('本を閉じる', 'close'), ('片方', 'pair'),
                       ('母の料理', 'cook'), ('紙を押さえる', 'push'), ('音が聞こえる', 'sound'),
                       ('友達に出会う', 'meeting'), ('家人称呼', 'speech')):
        if cue in text or cue in label:
            return scene
    return None


def _contrast_art(p, scene, x, y, variant):
    ink = BLUE if variant else GREEN
    if scene in {'curtain', 'door', 'close'}:
        p.rect(x-21, y-21, 42, 40, '#DDF2F7' if scene == 'curtain' else _SOFT, ink, r=3)
        if scene == 'curtain':
            p.line(x-26, y-23, x+26, y-23, INK, 2)
            p.line(x, y-21, x, y+17, _TRACK, 1.4)
            p.line(x-20, y-1, x+20, y-1, _TRACK, 1.4)
            for side in (-1, 1):
                edge = 0 if variant else 12
                edge_at_bottom = 0 if variant else 14
                p.poly([(x+side*21, y-21), (x+side*edge, y-21),
                        (x+side*edge_at_bottom, y+18), (x+side*21, y+18)], '#B8D5EB', ink)
                p.line(x+side*17, y-18, x+side*17, y+15, '#759FB6', 1.5)
                if variant:
                    p.line(x+side*9, y-18, x+side*9, y+15, '#759FB6', 1.5)
        elif scene == 'close' and not variant:
            p.line(x, y-19, x, y+18, ink, 2)
            p.line(x-17, y+13, x-3, y+13, _TRACK, 2)
            p.line(x+3, y+13, x+17, y+13, _TRACK, 2)
        elif scene == 'door':
            p.line(x+23 if variant else x-25, y, x-25 if variant else x+23, y, ink, 2.3, arrow=True)
        else:
            p.line(x, y-19, x, y+18, ink, 2)
            p.line(x-20, y-1, x+20, y-1, ink, 2)
    elif scene == 'film':
        if variant:
            p.rect(x-25, y-13, 50, 33, '#D9E6F6', ink, r=2)
            p.poly([(x-29, y-13), (x-21, y-24), (x+21, y-24), (x+29, y-13)], ink)
            p.rect(x-19, y-10, 38, 8, '#FFF1C8', r=3)
            for shift in (-12, 0, 12):
                p.dot(x+shift, y-6, 1.4, _AMBER)
            p.rect(x-9, y+4, 18, 16, '#FFFFFF', ink, r=1)
            p.line(x, y+4, x, y+19, ink, 1.1)
        else:
            p.rect(x-24, y-17, 48, 34, ink, r=3)
            p.rect(x-18, y-9, 36, 18, '#ECF6EE', r=1)
            for offset in (-16, -5, 5, 16):
                p.rect(x+offset-2, y-14, 4, 3, '#FFFFFF', r=1)
                p.rect(x+offset-2, y+11, 4, 3, '#FFFFFF', r=1)
            p.poly([(x-4, y-6), (x+7, y), (x-4, y+6)], ink)
    elif scene == 'camera':
        p.rect(x-25, y-16, 50, 31, _SOFT, ink, r=5)
        p.oval(x, y, 10, 10, ink)
        p.oval(x, y, 6, 6, _FOCUS)
        p.dot(x+16, y-8, 2, ink)
        side = -1 if variant else 1
        p.line(x+side*28, y+21, x+side*8, y+21, ink, 1.7, arrow=True)
    elif scene == 'move':
        if variant:
            p.dot(x-24, y-13, 5, ink)
            p.line(x-25, y-7, x-19, y+5, ink, 5)
            p.line(x-23, y-5, x-8, y+1, ink, 2.8)
            p.line(x-19, y+5, x-28, y+16, ink, 2.8)
            p.line(x-19, y+5, x-11, y+16, ink, 2.8)
            p.rect(x-8, y+1, 33, 5, '#AD784C', r=1)
            for dx in (-5, 21):
                p.line(x+dx, y+6, x+dx, y+16, '#AD784C', 2.8)
            p.line(x+5, y-9, x+29, y-9, ink, 2.3, arrow=True)
        else:
            p.dot(x+2, y-16, 5, ink)
            p.line(x+1, y-10, x-1, y+3, ink, 4)
            p.line(x, y-7, x+10, y-1, ink, 2.9)
            p.line(x, y-7, x-9, y-2, ink, 2.9)
            p.line(x-1, y+3, x-10, y+15, ink, 3)
            p.line(x-1, y+3, x+9, y+13, ink, 3)
            p.line(x-19, y+20, x+23, y+20, ink, 2.2, arrow=True)
    elif scene == 'push':
        if variant:
            p.poly([(x+5, y-21), (x+28, y-16), (x+28, y+20), (x+5, y+15)], '#BFD6E9', ink)
            p.dot(x+20, y+2, 2, ink)
            p.rect(x-18, y-3, 24, 7, '#C38A64', r=3)
            p.line(x-29, y-12, x, y-12, ink, 2.5, arrow=True)
        else:
            p.poly([(x-28, y+5), (x+18, y+5), (x+30, y+13), (x-15, y+13)], '#D3E6DA', ink)
            p.poly([(x-15, y+6), (x+8, y+6), (x+16, y+10), (x-8, y+10)], '#FFFFFF', ink)
            p.rect(x-14, y-2, 26, 8, '#C38A64', r=4)
            p.line(x-2, y-23, x-2, y-5, ink, 2.5, arrow=True)
    elif scene in {'person', 'meeting', 'speech'}:
        _person(p, x-10, y, ink)
        if scene == 'meeting':
            _person(p, x+14, y, BLUE)
            if not variant:
                p.line(x-2, y-24, x+6, y-24, GREEN, 2)
        elif scene == 'person':
            p.dot(x-3, y-11 if not variant else y+4, 3.8, _AMBER)
        elif scene == 'speech':
            _measure_icon(p, 'speech', x+17, y-11, variant, 2, ink)
    elif scene in {'pair', 'objects', 'glasses'}:
        if scene == 'glasses':
            p.oval(x-12, y, 10, 8, ink)
            p.oval(x+12, y, 10, 8, ink)
            p.oval(x-12, y, 7.5, 5.5, _SOFT)
            p.oval(x+12, y, 7.5, 5.5, _SOFT)
            p.line(x-3, y, x+3, y, ink, 2)
            p.line(x+28 if variant else x, y-18, x+28 if variant else x, y-8, ink, 2, arrow=True)
        else:
            dots = (-15, 15) if scene == 'pair' else ((-12, 0, 12) if variant else (0,))
            for j, shift in enumerate(dots):
                p.dot(x+shift, y, 7 if scene == 'pair' else 5, _TRACK if variant and scene == 'pair' and j else ink)
    elif scene == 'sea':
        p.rect(x+3, y-6, 30, 25, '#CDEAF4', r=3)
        p.line(x+3, y-6, x+33, y-6, BLUE, 1.7)
        for shift in (2, 10):
            p.line(x+7, y+shift, x+14, y+shift, '#679DB7', 1.4)
            p.line(x+20, y+shift-2, x+29, y+shift-2, '#679DB7', 1.4)
        p.oval(x-22, y-6, 11, 6, '#FFFFFF')
        p.dot(x-20, y-6, 3.2, ink)
        p.line(x-32, y-7, x-22, y-13, ink, 1.7)
        p.line(x-22, y-13, x-12, y-7, ink, 1.7)
        if variant:
            p.line(x-10, y-18, x-10, y+17, '#786559', 2.2)
            p.line(x+1, y-7, x-7, y-7, BLUE, 1.5, dashed=True)
        else:
            p.line(x-10, y-7, x+8, y-7, ink, 1.8, arrow=True)
    elif scene == 'sound':
        heights = (2, 6, 11, 5, 8, 3)
        for index, height in enumerate(heights):
            xx = x-20+8*index
            p.line(xx, y-height, xx, y+height, ink, 2.4)
        direction = -1 if variant else 1
        p.line(x-direction*21, y+18, x+direction*23, y+18, ink, 2, arrow=True)
    elif scene == 'finish':
        p.line(x-28, y+15, x+28, y+15, ink, 1.6)
        p.line(x+13, y+15, x+13, y-15, ink, 1.8)
        p.poly([(x+13, y-15), (x+27, y-11), (x+13, y-6)], ink)
        p.dot(x+(20 if not variant else -10), y+9, 5, _AMBER)
    elif scene == 'cook':
        p.oval(x, y+7, 24, 10, ink)
        p.oval(x, y+3, 18, 6, _SOFT)
        if not variant:
            p.line(x+20, y+6, x+34, y+3, ink, 3)
        for shift in (-9, 0, 9):
            p.line(x+shift, y-5, x+shift+3, y-13, _AMBER, 2)


def _contrast(art, diagram):
    nodes = diagram['nodes']
    imagery = _contrast_icon(diagram)
    if imagery and len(nodes) == 2:
        measure = Panel(art, art.y, 1)
        p = art.panel(65+max(measure.card_height(148, node) for node in nodes))
        p.line(170, 12, 170, 57, _TRACK, 1.3)
        for index, node in enumerate(nodes):
            x = 88+164*index
            _contrast_art(p, imagery, x, 29, index)
            p.card(x, 59, 148, node, focus=diagram.get('focus') == index)
        return
    scale = art.w/340
    font = 17*min(1.28, art.fs/14)*scale
    if (len(nodes) == 2 and art.w >= 300 and
            all(art.measure(node['text'], font) <= 133*scale for node in nodes)):
        measure = Panel(art, art.y, 1)
        p = art.panel(21+max(measure.card_height(149, node) for node in nodes))
        p.line(170, 11, 170, p.height-10, _TRACK, 1.3)
        for i, node in enumerate(nodes):
            p.card(88+i*164, 9, 149, node, focus=i == diagram.get('focus'))
        return
    for i, node in enumerate(nodes):
        if i:
            p = art.panel(11)
            p.line(39, 4, 301, 4, _TRACK, 1)
        art.node(node, focus=diagram.get('focus') == i)


_RENDER = {'beats': _beats, 'pitch': _pitch, 'scale': _scale, 'contrast': _contrast}


def render(art, diagram):
    draw = _RENDER.get(diagram['kind'])
    if draw is None:
        return False
    draw(art, diagram)
    return True

"""Explicit scene illustrations for vocabulary in context."""
from .lesson_art import validate_tokens
from .lesson_diagram_scene import BLUE, GREEN, INK, MUTED, WHITE


TEMPLATES = frozenset({'word-scene'})

_SOFT = '#EAF4EF'
_SKY = '#E5F1FA'
_RAIL = '#BBCCC7'
_AMBER = '#9C4A26'
_GOLD = '#F5D68B'
_CREAM = '#FFF3DC'


def _clock(p, x, label, time, color=GREEN):
    p.text(x, 110, label, 14, MUTED, max_width=119)
    p.text(x, 137, time, 23, color, True)


def _person(p, x, y, coat, *, walking=False):
    p.dot(x, y-14, 7, '#C68A67')
    p.rect(x-7, y-5, 14, 21, coat, r=5)
    p.line(x+4, y+12, x+(13 if walking else 4), y+25, INK, 3)
    p.line(x-4, y+12, x+(-12 if walking else -4), y+25, INK, 3)
    if walking:
        p.line(x+5, y, x+13, y+7, coat, 3)


def _train(p, x, y):
    p.line(x-61, y-33, x-61, y+20, _RAIL, 2)
    p.line(x+60, y-33, x+60, y+20, _RAIL, 2)
    p.line(x-65, y-33, x+64, y-33, MUTED, 1.5)
    p.line(x-23, y-18, x-10, y-29, INK, 1.8)
    p.line(x-10, y-29, x+5, y-18, INK, 1.8)
    p.line(x-10, y-29, x-10, y-33, INK, 1.8)
    p.line(x-16, y-33, x-4, y-33, INK, 2.1)
    for offset in range(-53, 55, 12):
        p.line(x+offset, y+20, x+offset-3, y+34, '#9F9282', 2.3)
    p.line(x-61, y+23, x+58, y+23, '#58686B', 2)
    p.line(x-64, y+30, x+55, y+30, '#58686B', 2)
    for offset in (-53, 1):
        p.rect(x+offset, y-19, 51, 36, BLUE, r=6)
        p.rect(x+offset+2, y+6, 47, 4, '#AACCDD', r=1)
        p.rect(x+offset+5, y-11, 13, 12, _SKY, r=2)
        p.rect(x+offset+32, y-11, 13, 12, _SKY, r=2)
        p.rect(x+offset+21, y-12, 9, 27, '#4A91B8', r=2)
        p.rect(x+offset+23, y-9, 5, 11, _SKY, r=1)
        p.dot(x+offset+10, y+17, 4, INK)
        p.dot(x+offset+41, y+17, 4, INK)


def _school(p, x, y):
    p.rect(x-39, y-9, 78, 38, '#E8DCC9', r=3)
    p.poly([(x-43, y-8), (x, y-31), (x+43, y-8)], '#8C5156')
    p.dot(x, y-16, 6, WHITE)
    p.line(x, y-16, x, y-20, MUTED, 1.1)
    p.line(x, y-16, x+3, y-16, MUTED, 1.1)
    for offset in (-32, 21):
        p.rect(x+offset, y+1, 11, 10, _SKY, r=2)
    p.rect(x-6, y+8, 12, 21, '#8C5156', r=1)


def _time_panel(art, color=BLUE):
    p = art.panel(149)
    p.rect(10, 5, 145, 86, _SOFT, r=13)
    p.rect(185, 5, 145, 86, _SKY, r=13)
    p.line(153, 52, 184, 52, color, 2, arrow=True)
    return p


def _catch(art):
    p = _time_panel(art, GREEN)
    p.line(40, 71, 127, 71, _RAIL, 2)
    p.line(52, 66, 52, 28, MUTED, 2)
    p.rect(36, 21, 33, 13, GREEN, r=3)
    p.line(42, 27, 63, 27, '#C7E6DE', 1.5)
    _person(p, 104, 48, GREEN, walking=True)
    _train(p, 258, 48)
    _clock(p, 82, '人到站台', '7:58')
    _clock(p, 258, '发车', '8:00', BLUE)


def _delay(art):
    p = _time_panel(art, _AMBER)
    p.rect(48, 21, 70, 55, WHITE, _RAIL, r=6)
    p.rect(48, 21, 70, 15, BLUE, r=5)
    for y in (45, 56, 67):
        p.dot(58, y, 1.8, BLUE)
        p.line(65, y, 105, y, _RAIL, 1.7)
    _train(p, 258, 48)
    _clock(p, 82, '计划发车', '8:00')
    _clock(p, 258, '实际发车', '8:10', _AMBER)


def _late(art):
    p = _time_panel(art, _AMBER)
    _school(p, 82, 49)
    p.rect(265, 25, 37, 53, '#E8DCC9', r=4)
    p.rect(274, 40, 19, 38, '#9D7972', r=2)
    p.dot(279, 61, 2, _CREAM)
    _person(p, 246, 52, BLUE, walking=True)
    p.rect(233, 43, 9, 15, '#C78B4B', r=3)
    _clock(p, 82, '开始上课', '8:00')
    _clock(p, 258, '学生到校', '8:10', _AMBER)


def _enough(art):
    p = art.panel(143)
    p.rect(10, 6, 145, 122, _SOFT, r=13)
    p.rect(185, 6, 145, 122, _SKY, r=13)
    p.poly([(25, 62), (42, 52), (60, 53), (83, 62), (105, 61),
            (132, 48), (140, 56), (117, 76), (88, 80), (62, 74), (32, 75)], '#E7BD9D')
    for x in (42, 82, 122):
        p.dot(x, 49, 17, '#87969A')
        p.dot(x, 49, 14.5, '#DDE6E8')
        p.line(x-9, 41, x+7, 41, WHITE, 1.7)
        p.text(x, 54, '100', 14, '#435960', True, max_width=27)
    p.rect(238, 32, 39, 35, BLUE, r=4)
    p.line(248, 33, 248, 23, BLUE, 2.3)
    p.line(248, 23, 267, 23, BLUE, 2.3)
    p.line(267, 23, 267, 33, BLUE, 2.3)
    p.poly([(202, 77), (302, 77), (318, 93), (302, 109), (202, 109)], _CREAM, '#D0A765')
    p.dot(307, 93, 2.6, WHITE)
    p.text(170, 101, '≥', 23, GREEN, True)
    p.text(82, 101, '300 円', 24, GREEN, True)
    p.text(252, 101, '280 円', 23, '#674720', True, max_width=95)
    p.text(82, 121, '手里的钱', 14, MUTED)
    p.text(252, 121, '需要支付', 14, MUTED)


def _meal(p, x, y, *, surplus=False):
    p.oval(x, y, 20, 13, _GOLD if surplus else _RAIL)
    p.oval(x, y, 17, 10, WHITE)
    p.oval(x, y, 9, 6, '#D79C55')
    p.dot(x+5, y-3, 3, '#6D966A')


def _excess(art):
    p = art.panel(141)
    p.rect(10, 5, 145, 101, _SKY, r=13)
    p.rect(184, 5, 146, 101, _SOFT, r=13)
    for x, y, coat in ((47, 44, BLUE), (82, 44, GREEN), (117, 44, '#86668E')):
        _person(p, x, y, coat)
    p.line(155, 55, 184, 55, MUTED, 1.8, arrow=True)
    for x, y in ((220, 35), (220, 74), (272, 35), (272, 74)):
        _meal(p, x, y, surplus=(x, y) == (272, 74))
    p.text(82, 130, '3 人', 21, BLUE, True)
    p.text(258, 130, '4 份 · 多 1 份', 19, _AMBER, True, max_width=143)


def _large_plate(p, x, y):
    p.oval(x, y, 50, 37, _RAIL)
    p.oval(x, y, 46, 33, WHITE)
    p.oval(x, y, 38, 27, '#EFF5F1')


def _food(p, x, y):
    p.oval(x, y, 10, 6, '#D79C55')
    p.dot(x+5, y-3, 3, '#6D966A')


def _remain(art):
    p = art.panel(132)
    _large_plate(p, 82, 54)
    _large_plate(p, 258, 54)
    for x, y in ((65, 44), (87, 40), (97, 57), (73, 61), (88, 72)):
        _food(p, x, y)
    _food(p, 269, 61)
    p.line(136, 54, 202, 54, MUTED, 2, arrow=True)
    p.text(82, 119, '开饭前', 20, INK, True)
    p.text(258, 119, '还剩一点', 20, GREEN, True)


_LOCAL = {'catch': _catch, 'delay': _delay, 'late': _late,
          'enough': _enough, 'excess': _excess, 'remain': _remain}


def _delegated_draw(scene):
    from . import lesson_art_streets

    if scene in lesson_art_streets.SCENES:
        return lesson_art_streets.draw
    from . import lesson_art_senses

    if scene in lesson_art_senses.SCENES:
        return lesson_art_senses.draw
    return None


def validate_fields(template, fields):
    if template not in TEMPLATES or not isinstance(fields, dict) or fields.keys() != {'scene', 'sentence'}:
        raise ValueError('Word scene requires a scene and sentence')
    scene = fields['scene']
    if not isinstance(scene, str) or (scene not in _LOCAL and _delegated_draw(scene) is None):
        raise ValueError('Unknown word scene')
    validate_tokens(fields['sentence'])


def render(art, template, fields):
    if template not in TEMPLATES:
        return False
    scene = fields['scene']
    if scene in _LOCAL:
        _LOCAL[scene](art)
    else:
        draw = _delegated_draw(scene)
        if draw is None or not draw(art, scene):
            return False
    art.sentence(fields['sentence'])
    return True

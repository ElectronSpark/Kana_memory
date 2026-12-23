"""Optional illustrations for the planetary week, shared by the full and short weekday names."""
from copy import deepcopy
import math

from .lesson_diagram_scene import GREEN, INK, MUTED, WHITE

_DAYS = '日月火水木金土'
_HOURS = '日金水月土木火'  # Rotate the ancient sequence to a solar first hour.
_NIGHT = '#183753'
_GOLD = '#FFD170'
_PALE = '#E5F3ED'


def story_for(story, item):
    """Return local copies only for a matching catalogue entry. Older libraries have no supplement."""
    from .lesson_diagrams import validate_diagram

    if not isinstance(story, dict) or not isinstance(story.get('targets'), dict):
        return None
    title = story['targets'].get(item.get('id'))
    if not isinstance(title, str) or title != item.get('title'):
        return None
    diagrams = story.get('diagrams')
    if not isinstance(diagrams, list) or len(diagrams) != 3:
        return None
    day = title[:1]
    if title != '週' and (day not in tuple(_DAYS) or title not in (day+'曜', day+'曜日')):
        return None
    copies = deepcopy(diagrams)
    for diagram, scene in zip(copies, ('history', 'calendar', 'hours')):
        if not isinstance(diagram, dict) or not diagram.get('caption'):
            return None
        illustration = diagram.get('illustration')
        if not isinstance(illustration, dict) or illustration.get('template') != 'seven-lights':
            return None
        if illustration.get('fields') != {'scene': scene}:
            return None
        if scene == 'calendar' and day != '週':
            illustration['fields']['day'] = day
        try:
            validate_diagram(diagram, strict_illustration=True)
        except (ValueError, TypeError, AttributeError, KeyError):
            return None
    body = {'日': '太阳', '月': '月亮'}.get(day, day+'星')
    return ('七曜图解 · 从古巴比伦到日本' if day == '週' else f'七曜图解 · {body}与{title}', copies)


def _star(p, x, y, r, color):
    points = []
    for i in range(16):
        radius = r * (1 if i % 4 == 0 else .65 if i % 2 == 0 else .26)
        points.append((x + radius*math.cos(i*math.pi/8), y + radius*math.sin(i*math.pi/8)))
    p.poly(points, color)


def _history(art):
    p = art.panel(142)
    # Three historical examples, not a map or a reconstruction of a direct route.
    for x, label, note, sky in ((56, '古巴比伦', '仰望金星', _NIGHT),
                                (170, '古罗马', '金星值日', '#33536A'),
                                (284, '日本', '金曜日', '#205653')):
        p.rect(x-51, 2, 102, 80, sky, r=12)
        _star(p, x+20, 20, 11, _GOLD)
        for dx, y in ((-31, 21), (-4, 12), (41, 32)):
            p.dot(x+dx, y, 1.2, '#F9E7BB')
        p.text(x, 106, label, 16, MUTED)
        p.text(x, 131, note, 19, GREEN, True)
    # Stepped temple and staircase.
    for i in range(4):
        p.rect(16+10*i, 65-10*i, 80-20*i, 10, ('#C47F54', '#E3A268')[i % 2])
    p.rect(52, 38, 8, 7, '#7A4735')
    p.poly([(51, 45), (61, 45), (71, 75), (41, 75)], '#FFDA99')
    for y in range(50, 75, 5):
        dx = 5+(y-45)/3
        p.line(56-dx, y, 56+dx, y, '#B16F46', 1.3)
    # Pediment and columns.
    p.poly([(129, 45), (170, 26), (211, 45)], '#F0C797')
    p.poly([(144, 42), (170, 30), (196, 42)], '#A6634D')
    for x in range(140, 201, 15):
        p.rect(x-4, 47, 8, 22, '#FFE9BF')
        p.rect(x-6, 46, 12, 4, '#D39D71')
    p.rect(133, 69, 74, 3, '#F8D7AA')
    p.rect(128, 72, 84, 3, '#E1AC7E')
    # A Japanese desk calendar, with the weekday prominent.
    p.rect(249, 28, 70, 48, '#FFF5D9', r=5)
    p.rect(249, 28, 70, 11, '#D36648', r=3)
    for x in (263, 305):
        p.rect(x-2, 24, 4, 11, '#FBDFAC', r=2)
    p.text(284, 67, '金', 24, INK, True)


def _body(p, x, y, day):
    if day == '日':
        for i in range(12):
            c, s = math.cos(i*math.pi/6), math.sin(i*math.pi/6)
            p.line(x+14*c, y+14*s, x+17*c, y+17*s, _GOLD, 1.8)
        p.dot(x, y, 11, _GOLD)
    elif day == '月':
        p.dot(x, y, 14, '#FFF2C4')
        p.dot(x+6, y-5, 12.8, _NIGHT)
    elif day == '土':
        p.dot(x, y, 11, '#E1AC7C')
        p.oval(x, y, 20, 3.3, '#F6DEAE')
        p.oval(x, y-2, 12, 2, '#D39461')
    elif day == '木':
        p.dot(x, y, 16, '#EAB787')
        for dy, width in ((-8, 13), (1, 15), (8, 12)):
            p.oval(x, y+dy, width, 2.3, '#FDE1BD')
        p.oval(x+6, y+4, 5, 2.8, '#AB4B36')
    elif day == '金':
        p.dot(x, y, 13, '#F3BE58')
        for dy in (-5, 3):
            p.oval(x, y+dy, 10, 2.2, '#FFE2A6')
        _star(p, x+10, y-10, 7, WHITE)
    else:
        fill, shadow, r = (('#F0805B', '#B44837', 12) if day == '火'
                           else ('#B9CDD7', '#718A9F', 10))
        p.dot(x, y, r, fill)
        p.dot(x-4, y-3, 3.3, shadow)
        p.dot(x+4, y+3, 2.4, shadow)
        p.dot(x-2, y+6, 1.4, shadow)


def _calendar(art, selected):
    p = art.panel(150)
    p.rect(2, 2, 336, 56, _NIGHT, r=12)
    for i, (day, name, sound, number) in enumerate(zip(
            _DAYS, ('太阳', '月亮', '火星', '水星', '木星', '金星', '土星'),
            ('にち', 'げつ', 'か', 'すい', 'もく', 'きん', 'ど'), '日一二三四五六')):
        x = 26+48*i
        _body(p, x, 29, day)
        hot = selected == day
        if hot:
            p.rect(x-22, 61, 44, 84, GREEN, r=9)
        p.text(x, 79, name, 15, WHITE if hot else MUTED)
        p.text(x, 99, sound, 15, WHITE if hot else INK)
        p.text(x, 121, day, 20, WHITE if hot else GREEN, True)
        p.text(x, 140, '周'+number, 14, WHITE if hot else MUTED)


def _hours(art):
    p = art.panel(167)
    # One row per revolution, then the final three hours and the next day's first hour.
    for row, label in enumerate(('1–7', '8–14', '15–21', '22–24')):
        y = 18+34*row
        p.text(33, y+6, label, 15, MUTED, max_width=58)
        for col, symbol in enumerate(_HOURS):
            if row == 3 and col > 3:
                break
            x = 83+39*col
            first = (row, col) in ((0, 0), (3, 3))
            p.rect(x-16, y-14, 32, 28, GREEN if first else _PALE if row < 3 else '#FFE4B1', r=8)
            p.text(x, y+6, symbol, 17, WHITE if first else INK, True)
    p.line(250, 120, 220, 120, GREEN, 1.9, arrow=True)
    p.text(291, 126, '次日开头', 16, GREEN, True)
    p.text(170, 161, '24 = 7 × 3 + 3', 19, INK, True)


def validate_fields(template, fields):
    if (template != 'seven-lights' or fields.get('scene') not in ('history', 'calendar', 'hours')
            or fields.keys() - {'scene', 'day'}
            or 'day' in fields and (fields['scene'] != 'calendar' or fields['day'] not in tuple(_DAYS))):
        raise ValueError('Invalid planetary week diagram')


def render(art, template, fields):
    if fields['scene'] == 'calendar':
        _calendar(art, fields.get('day'))
    elif fields['scene'] == 'history':
        _history(art)
    else:
        _hours(art)
    return True

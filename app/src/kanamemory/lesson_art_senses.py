"""Everyday scenes that distinguish closely related Japanese expressions."""


INK = '#193D37'
MUTED = '#58716C'
GREEN = '#096851'
BLUE = '#3158A0'
RUST = '#A85127'
SKIN = '#F3C29A'
SKIN_EDGE = '#925E49'
HAIR = '#473B39'
PAPER = '#FFFFFF'


def _path(p, points, color, weight):
    for a, b in zip(points, points[1:]):
        p.line(*a, *b, color, weight)


def _sun(p, x, y):
    p.dot(x, y, 17, '#FFE6A2')
    p.dot(x, y, 11, '#F4B94E')
    for dx, dy in ((0, -20), (0, 20), (-20, 0), (20, 0), (-14, -14),
                   (14, -14), (-14, 14), (14, 14)):
        p.line(x+dx*.81, y+dy*.81, x+dx, y+dy, '#CC812A', 1.45)


def _face(p, x, y, *, hat=False, smile=False):
    p.oval(x, y, 10, 11, SKIN)
    p.poly([(x-10, y-2), (x-12, y-8), (x-8, y-14), (x+1, y-16),
            (x+9, y-12), (x+10, y-5), (x+5, y-7), (x-1, y-5), (x-5, y-8)], HAIR)
    if hat:
        p.oval(x-.5, y-10, 11.5, 7, '#557695')
        p.rect(x-11, y-12, 22, 5, '#2A5279', r=2)
        p.dot(x, y-17, 3, '#557695')
    p.dot(x-3, y, .9, INK)
    p.dot(x+4, y, .9, INK)
    if smile:
        _path(p, [(x-2, y+4), (x+1, y+6), (x+4, y+4)], SKIN_EDGE, 1.25)
    else:
        p.line(x-1, y+5, x+3, y+5, SKIN_EDGE, 1.25)


def _hot_day(p, x):
    p.oval(x, 91, 39, 6, '#E5D5A5')
    p.line(x-42, 82, x+43, 82, '#DBCB9F', 1.2)
    _sun(p, x+21, 37)
    y = 59
    p.poly([(x-31, y+27), (x-28, y+13), (x-21, y+8), (x-10, y+8),
            (x-3, y+12), (x+3, y+23), (x-5, y+26), (x-8, y+20),
            (x-7, y+32), (x-27, y+32), (x-27, y+25)], '#D47B54', '#975037')
    p.line(x-32, y+27, x-34, y+33, SKIN, 4)
    p.line(x+1, y+25, x+4, y+29, SKIN, 4)
    _face(p, x-16, y)
    p.oval(x-8, y+5, 2.1, 1.3, '#E68469')
    p.poly([(x, y-4), (x+3, y+1), (x+2, y+4), (x-1, y+4), (x-2, y+1)], '#5FA7BC')
    p.poly([(x+7, y+5), (x+9, y+9), (x+8, y+11), (x+5, y+11), (x+4, y+9)], '#5FA7BC')


def _hot_tea(p, x):
    p.oval(x, 91, 41, 7, '#E9D3B1')
    p.oval(x+3, 88, 38, 6, '#FDF9EB')
    p.oval(x+25, 68, 12, 12, '#A85127')
    p.oval(x+25, 68, 7, 7, '#FFF0DD')
    p.poly([(x-28, 56), (x+22, 56), (x+17, 80), (x+12, 86), (x-16, 86),
            (x-22, 81)], '#C87445', '#884628')
    p.oval(x-3, 55, 26, 8, '#FFF4DE')
    p.oval(x-3, 55, 21, 5, '#A35A36')
    p.line(x-23, 64, x-19, 77, '#EEAE82', 2.5)
    for dx, dy in ((-13, 1), (0, -4), (13, 2)):
        _path(p, [(x+dx, 46+dy), (x+dx-3, 42+dy), (x+dx-3, 38+dy),
                  (x+dx+2, 33+dy), (x+dx+2, 29+dy), (x+dx-1, 25+dy)], RUST, 1.7)


def _thick(p, x):
    p.oval(x, 94, 42, 6, '#DCE3DE')
    p.poly([(x-37, 77), (x+10, 65), (x+33, 77), (x-13, 94)], '#2F638C', '#214C73')
    p.poly([(x-34, 55), (x-10, 68), (x+30, 55), (x+30, 75), (x-11, 91),
            (x-34, 77)], '#FFF8E9', '#B19775')
    p.poly([(x-11, 66), (x+30, 54), (x+31, 76), (x-11, 91)], '#E6DBC0', '#B19775')
    for dy in (5, 9, 13, 17):
        _path(p, [(x-32, 55+dy), (x-11, 67+dy), (x+28, 54+dy)], '#B69C7B', .9)
    p.poly([(x-39, 55), (x+5, 39), (x+33, 53), (x-11, 69)], '#699DBC', '#214C73')
    p.poly([(x-28, 54), (x+6, 42), (x+23, 51), (x-12, 63)], '#A4CBD7')
    p.line(x-15, 54, x+3, 48, '#2B6588', 1.4)
    p.poly([(x-39, 55), (x-33, 57), (x-33, 77), (x-37, 80)], '#356B8C', '#214C73')
    _path(p, [(x+35, 55), (x+40, 55), (x+40, 75), (x+35, 75)], BLUE, 1.45)


def _cold_day(p, x):
    p.oval(x, 94, 43, 6, '#D2E3F4')
    p.poly([(x-36, 92), (x-30, 78), (x-20, 65), (x-8, 63), (x+8, 65),
            (x+20, 76), (x+24, 92)], '#7E9EBA', '#355B7D')
    _face(p, x-5, 56, hat=True)
    p.oval(x+1, 62, 2, 1.25, '#D77975')
    p.rect(x-17, 67, 26, 8, '#71829E', '#3D577C', 3)
    p.poly([(x+3, 72), (x+11, 72), (x+16, 86), (x+9, 89)], '#71829E', '#3D577C')
    _path(p, [(x-25, 80), (x-13, 86), (x+4, 79)], '#355B7D', 2.4)
    _path(p, [(x+17, 81), (x+7, 89), (x-5, 81)], '#355B7D', 2.4)
    for local, flip in ((-32, 1), (28, -1)):
        _path(p, [(x+local, 53), (x+local+flip*4, 58), (x+local, 63),
                  (x+local+flip*4, 68)], '#557695', 1.7)
    for dx, dy in ((26, 33), (-25, 35)):
        p.line(x+dx-4, dy, x+dx+4, dy, '#7398B9', 1.2)
        p.line(x+dx, dy-4, x+dx, dy+4, '#7398B9', 1.2)
        p.line(x+dx-3, dy-3, x+dx+3, dy+3, '#7398B9', 1.2)


def _cold_water(p, x):
    p.oval(x-1, 93, 40, 6, '#D5E5EB')
    p.poly([(x-30, 43), (x+9, 43), (x+2, 87), (x-22, 87)], '#E7F3F8', '#447C9D')
    p.poly([(x-27, 57), (x+6, 57), (x+1, 85), (x-21, 85)], '#A7DAEC')
    p.oval(x-10.5, 43, 19.5, 5.5, '#F2FBFD')
    for dx, dy in ((-16, 52), (-1, 59), (-15, 68)):
        p.poly([(x+dx-6, dy-3), (x+dx+3, dy-5), (x+dx+6, dy),
                (x+dx+3, dy+6), (x+dx-5, dy+5)], '#EFFAFF', '#73AFCD')
    p.line(x-27, 49, x-22, 79, '#FFFFFF', 1.5)
    p.poly([(x+45, 64), (x+31, 61), (x+22, 61), (x+16, 55), (x+8, 54),
            (x+6, 58), (x+10, 61), (x+18, 63), (x+17, 68), (x+23, 75),
            (x+32, 78), (x+45, 78)], SKIN, SKIN_EDGE)
    p.rect(x+40, 64, 7, 15, '#537695', r=2)
    p.dot(x+2, 67, 1.6, '#F4FDFF')
    p.dot(x-24, 71, 1.4, '#F4FDFF')


def _cool(p, x):
    p.oval(x, 93, 42, 7, '#CFDFBF')
    p.poly([(x-31, 94), (x-27, 75), (x-16, 67), (x-4, 68), (x+6, 78),
            (x+10, 93)], '#689E84', '#3B765F')
    p.line(x-25, 81, x-31, 91, SKIN, 4.5)
    p.line(x+4, 80, x+16, 76, SKIN, 4.5)
    _face(p, x-11, 55, smile=True)
    _path(p, [(x-16, 35), (x-5, 34), (x+9, 36), (x+21, 35), (x+31, 31),
              (x+35, 28), (x+34, 24), (x+30, 23)], '#69A59C', 1.8)
    _path(p, [(x+4, 55), (x+14, 53), (x+26, 55), (x+38, 53), (x+43, 49)], '#69A59C', 1.8)
    _path(p, [(x+17, 66), (x+29, 65), (x+40, 62)], '#69A59C', 1.5)
    for dx, dy in ((22, 43), (37, 73)):
        p.poly([(x+dx-5, dy+3), (x+dx+1, dy-4), (x+dx+6, dy-4),
                (x+dx+3, dy+2)], '#7CA76C', '#557C55')


def _shoe(p, x, y, fill, edge):
    p.poly([(x-16, y-2), (x-14, y-11), (x-7, y-12), (x+1, y-5),
            (x+8, y-3), (x+16, y+1), (x+17, y+6), (x-16, y+6)], fill, edge)
    p.line(x-15, y+4, x+16, y+4, '#F8F6EC', 1.7)


def _wear(p, x):
    p.oval(x, 105, 44, 6, '#D5E4D8')
    p.poly([(x-24, 103), (x-18, 72), (x+18, 72), (x+24, 103)], '#476887', '#334F63')
    p.rect(x-17, 54, 34, 32, '#F4EFE1', r=5)
    p.poly([(x-12, 57), (x-26, 62), (x-41, 81), (x-32, 88), (x-23, 79),
            (x-18, 93), (x-3, 93), (x-5, 63)], '#74AC9D', '#3D7E72')
    p.poly([(x+11, 57), (x+25, 62), (x+42, 79), (x+32, 87), (x+21, 77),
            (x+18, 93), (x+4, 93), (x+5, 63)], '#74AC9D', '#3D7E72')
    p.line(x-13, 55, x-5, 68, '#326C62', 1.7)
    p.line(x+12, 55, x+5, 68, '#326C62', 1.7)
    p.line(x+30, 85, x+18, 73, SKIN, 5.0)
    p.oval(x+16, 70, 4.6, 5.2, SKIN)
    p.line(x-35, 85, x-42, 90, SKIN, 4.5)
    _face(p, x, 43, smile=True)
    p.line(x+46, 72, x+34, 61, GREEN, 1.8, arrow=True)


def _shoes(p, x):
    p.oval(x, 106, 48, 5, '#D7E1E5')
    p.rect(x-42, 79, 35, 5, '#AA7953', r=2)
    p.line(x-37, 84, x-37, 104, '#825C43', 2.4)
    p.line(x-12, 84, x-12, 103, '#825C43', 2.4)
    p.poly([(x-23, 79), (x-19, 63), (x-3, 52), (x+7, 57), (x+10, 64),
            (x-8, 78), (x-9, 84)], '#7EAD9E', '#3D7E72')
    p.poly([(x-17, 79), (x-4, 77), (x+16, 85), (x+21, 103), (x+10, 104),
            (x+7, 93), (x-13, 90)], '#58799B', '#3A5775')
    p.line(x+4, 62, x+15, 75, SKIN, 5)
    p.line(x+15, 75, x+16, 90, SKIN, 5)
    p.oval(x+17, 92, 4.2, 3.4, SKIN)
    _face(p, x+3, 48, smile=True)
    _shoe(p, x+23, 100, '#697F9D', '#354D70')
    p.line(x+43, 79, x+34, 95, BLUE, 1.7, arrow=True)


def _entry(p, x, removed):
    p.rect(x-62, 58, 124, 50, '#E4ECEE', r=4)
    p.poly([(x+3, 39), (x+62, 39), (x+62, 94), (x+9, 94), (x-5, 81)], '#E5C49F')
    p.line(x-5, 81, x+9, 94, '#97704E', 2.1)
    p.line(x+9, 94, x+61, 94, '#97704E', 2.1)
    p.line(x+27, 39, x+27, 92, '#C7A17F', 1.2)
    p.line(x+45, 39, x+45, 92, '#C7A17F', 1.2)
    p.line(x-54, 47, x+56, 47, '#9CB5BA', 1.2)
    legs = x+31 if removed else x-32
    top = 28 if removed else 36
    p.rect(legs-14, top, 11, 40, '#7795B5', '#4D6B8B', 2)
    p.rect(legs+2, top-3, 12, 42, '#58799B', '#3A5775', 2)
    if removed:
        for dx, dy in ((-12, 42), (4, 39)):
            p.rect(legs+dx-2, top+dy-3, 18, 10, PAPER, '#8C97A0', 4)
        _shoe(p, x-40, 94, '#697F9D', '#354D70')
        _shoe(p, x-28, 105, '#60768E', '#354D70')
    else:
        _shoe(p, legs-8, 80, '#697F9D', '#354D70')
        _shoe(p, legs+8, 91, '#60768E', '#354D70')


_HOT = (
    ('hot_day', '暑い', 'あつい', '天气热', RUST, '#FFF0D4', _hot_day),
    ('hot_tea', '熱い', 'あつい', '茶水烫', RUST, '#FFF0DD', _hot_tea),
    ('thick', '厚い', 'あつい', '书很厚', BLUE, '#EEF4F3', _thick),
)
_COLD = (
    ('cold_day', '寒い', 'さむい', '天冷发抖', BLUE, '#EAF3FA', _cold_day),
    ('cold_water', '冷たい', 'つめたい', '水冰凉', BLUE, '#EAF5F8', _cold_water),
    ('cool', '涼しい', 'すずしい', '清风凉爽', GREEN, '#EEF5E7', _cool),
)
_DRESS = (
    ('wear', '着る', 'きる', '穿上衣', GREEN, '#EAF5EE', _wear),
    ('shoes', '履く', 'はく', '穿鞋', BLUE, '#EBF3F8', _shoes),
)
_GROUPS = {item[0]: group for group in (_HOT, _COLD, _DRESS) for item in group}
SCENES = frozenset({*_GROUPS, 'remove'})


def _comparison(art, scene, group):
    panel = art.panel(190)
    width = 104 if len(group) == 3 else 154
    for index, (name, label, ruby, hint, accent, fill, draw_scene) in enumerate(group):
        x = (58+112*index) if len(group) == 3 else (87+166*index)
        focus = name == scene
        panel.rect(x-width/2, 5, width, 178, fill, accent if focus else '#D2E1DA', 10)
        draw_scene(panel, x)
        panel.text(x, 125, ruby, 12, MUTED, max_width=width-16)
        panel.text(x, 151, label, 20, accent if focus else INK, focus,
                   max_width=width-16, family='serif')
        panel.text(x, 173, hint, 13, accent if focus else MUTED, focus)


def _removal(art):
    p = art.panel(154)
    for x, removed, label in ((81, False, '脱鞋前'), (259, True, '脱鞋后')):
        p.rect(x-71, 4, 142, 143, '#F0F5F3' if not removed else '#ECF5F1',
               '#D4E1D9' if not removed else GREEN, 10)
        _entry(p, x, removed)
        p.text(x, 135, label, 17, GREEN if removed else MUTED, True)
    p.line(157, 76, 183, 76, GREEN, 2.5, arrow=True)


def draw(art, scene):
    """Draw a scene panel and leave example sentences to the caller."""
    if scene == 'remove':
        _removal(art)
    elif scene in _GROUPS:
        _comparison(art, scene, _GROUPS[scene])
    else:
        return False
    return True

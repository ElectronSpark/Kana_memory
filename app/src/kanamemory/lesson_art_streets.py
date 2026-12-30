"""Street and placement scenes for the examples accompanying lesson diagrams."""

from .lesson_art_places import (
    BLUE, GREEN, INK, MUTED, ORANGE, SKIN, WHITE, _building, _path, _tree,
)


ROAD = "#9DA8AC"
KERB = "#71858A"
PAVING = "#E9DFCF"
PALE_SLAB = "#F1E8DA"
HAIR = "#3D3936"
GLASS = "#C1E0E3"


def _store(p, x, y, scale, *, bright=True):
    """Draw the front, side, glass entry and awning of a shop in perspective."""
    def poly(points, fill, stroke=None):
        p.poly([(x + dx*scale, y + dy*scale) for dx, dy in points], fill, stroke)

    def rect(dx, dy, w, h, fill, stroke=None, r=0):
        p.rect(x + dx*scale, y + dy*scale, w*scale, h*scale, fill, stroke, r*scale)

    def line(x1, y1, x2, y2, color, weight=1.6):
        p.line(x + x1*scale, y + y1*scale, x + x2*scale, y + y2*scale, color, weight*scale)

    trim = "#6C6459"
    facade = "#FAEDCF" if bright else "#EBE7DA"
    stripe = "#B86446" if bright else "#829789"
    light_stripe = "#FFF1D9" if bright else "#F2EFDE"
    poly([(-7, -2), (102, -2), (123, -14), (123, -65), (102, -54), (-7, -54)],
         "#C5AC90" if bright else "#BBC0B0", trim)
    rect(-7, -60, 109, 60, facade, trim, 2)
    poly([(-9, -60), (10, -74), (124, -74), (102, -60)], "#CFB399" if bright else "#C7D0BE", trim)
    poly([(102, -60), (124, -74), (124, -65), (102, -52)], "#A88B74", trim)
    rect(0, -49, 94, 11, "#CEAA86" if bright else "#BDC8B8", r=2)
    rect(2, -34, 45, 26, GLASS, "#5F7774", 2)
    rect(54, -34, 34, 34, "#7BA4A3", "#536D69", 2)
    rect(57, -31, 28, 24, "#AFD0D0", r=1)
    line(24, -33, 24, -9, WHITE)
    line(70, -32, 70, -2, WHITE)
    line(66, -14, 66, -8, "#486463")
    line(75, -14, 75, -8, "#486463")
    line(7, -17, 19, -28, WHITE, 1.25)
    line(28, -20, 38, -30, WHITE, 1.25)
    poly([(0, -42), (90, -42), (99, -32), (-7, -32)], light_stripe, trim)
    for i in range(5):
        start = i*18
        poly([(start, -42), (start + 9, -42), (start*1.14 + 3, -32),
              (start*1.14 - 7, -32)], stripe)
    line(-6, -31, 98, -31, stripe, 2)
    poly([(50, 0), (94, 0), (98, 4), (47, 4)], "#A49586", trim)


def _intersection(p, *, corner):
    p.rect(4, 5, 332, 188, "#E5ECD8", r=14)
    p.rect(5, 51, 330, 56, ROAD)
    p.rect(117, 5, 103, 188, ROAD)
    p.poly([(5, 5), (110, 5), (110, 39), (101, 46), (5, 46)], "#E0E8D1")
    p.poly([(228, 5), (335, 5), (335, 46), (236, 46), (228, 39)], "#E6ECD6")
    p.poly([(5, 113), (103, 113), (111, 121), (111, 193), (18, 193), (5, 181)], PALE_SLAB)
    p.poly([(226, 121), (234, 113), (335, 113), (335, 181), (322, 193), (226, 193)], PALE_SLAB)
    for points in [
        [(110, 5), (110, 39), (101, 46), (5, 46)],
        [(228, 5), (228, 39), (236, 46), (335, 46)],
        [(5, 113), (103, 113), (111, 121), (111, 193)],
        [(226, 193), (226, 121), (234, 113), (335, 113)],
    ]:
        _path(p, points, "#FEFAE9", 6)
        _path(p, points, KERB, 1.45)
    for x in range(12, 100, 21):
        p.line(x, 80, x + 10, 80, WHITE, 1.65)
    for x in range(239, 324, 21):
        p.line(x, 80, x + 9, 80, WHITE, 1.65)
    for y in (19, 35, 127, 149, 171):
        p.line(173, y, 173, y + 9, WHITE, 1.6)

    _building(p, 46, 39, "house", .64)
    _tree(p, 88, 39, .53)
    _tree(p, 250, 39, .58)
    _building(p, 295, 39, "house", .59)
    for x, y, scale in [(24, 152, .58), (55, 176, .66), (86, 153, .52)]:
        _tree(p, x, y, scale)
    p.line(9, 182, 106, 182, "#CEBFAE", 1.25)
    p.poly([(233, 166), (318, 166), (326, 179), (239, 179)], "#DDCEBD")
    # The entrance faces the sidewalk and sits in the lot nearest the junction.
    _store(p, 242, 161, .67, bright=corner)


def _corner(art):
    p = art.panel(201)
    _intersection(p, corner=True)
    p.line(166, 179, 166, 104, WHITE, 7)
    p.line(166, 179, 166, 104, GREEN, 3.2, arrow=True)
    p.dot(166, 179, 4, GREEN)
    connector = [(226, 113), (236, 113), (245, 122)]
    _path(p, connector, WHITE, 5.2)
    _path(p, connector, ORANGE, 2.3)
    p.dot(226, 113, 8.6, WHITE)
    p.dot(226, 113, 6.5, ORANGE)
    p.dot(226, 113, 3.2, WHITE)
    p.dot(245, 122, 2.9, WHITE)
    p.dot(245, 122, 1.7, ORANGE)
    p.rect(251, 169, 71, 21, "#FFFBF1", r=6)
    p.text(286.5, 184, "街角的店", 13, ORANGE, True)


def _turn(art):
    p = art.panel(201)
    _intersection(p, corner=False)
    route = [(151, 178), (151, 109), (153, 98), (159, 89), (170, 84),
             (181, 82), (207, 82), (313, 82)]
    _path(p, route, WHITE, 9)
    _path(p, route, GREEN, 4.3, arrow=True)
    p.oval(151, 178, 6, 6, WHITE)
    p.oval(151, 178, 4, 4, GREEN)


def _street_car(p, x, y, color, *, reverse=False):
    def px(dx):
        return x - dx if reverse else x + dx

    p.oval(x, y + 9, 26, 6, "#7F8E93")
    for dx in (-15, 15):
        p.dot(px(dx), y + 7, 5.1, "#48585D")
    p.poly([(px(dx), y + dy) for dx, dy in [
        (-26, 6), (-25, -2), (-17, -5), (-11, -13), (7, -13), (16, -6),
        (25, -4), (26, 5), (19, 8), (-22, 8)]], color, "#556B71")
    p.poly([(px(dx), y + dy) for dx, dy in [
        (-14, -5), (-9, -10), (6, -10), (12, -5)]], "#CEDFE3", "#6F878E")
    p.line(px(1), y - 10, px(1), y - 5, "#6F878E", 1.4)
    p.line(px(20), y - 2, px(24), y - 1, "#FFE5AF", 2)


def _cross(art):
    p = art.panel(214)
    p.rect(4, 5, 332, 202, "#DFE9D6", r=15)
    p.rect(5, 58, 330, 104, ROAD)
    p.rect(5, 47, 330, 12, PAVING)
    p.poly([(5, 163), (335, 163), (335, 195), (324, 207), (16, 207), (5, 195)], PAVING)
    for y in (57, 163):
        p.line(5, y, 335, y, "#F8F4E9", 4.3)
        p.line(5, y + 2, 335, y + 2, KERB, 1.3)
    for x in (*range(12, 112, 24), *range(228, 327, 24)):
        p.line(x, 109, x + 13, 109, WHITE, 1.6)
    for y in range(65, 157, 13):
        p.rect(131, y, 79, 7, WHITE, r=1)
    for y in (49, 163):
        p.rect(137, y, 67, 7, "#D8BB79", r=1)
        for x in range(143, 202, 10):
            p.dot(x, y + 3.5, 1, "#AA8A55")
    _tree(p, 77, 47, .82)
    _tree(p, 263, 43, .7)
    _street_car(p, 63, 133, "#BB805D", reverse=True)
    _street_car(p, 272, 85, "#6D9CAE")
    p.line(170, 159, 170, 34, WHITE, 8, arrow=True)
    p.line(170, 159, 170, 34, GREEN, 4.1, arrow=True)
    p.dot(170, 159, 4.9, GREEN)
    _crossing_pedestrian(p)
    p.line(150, 176, 111, 176, ORANGE, 2, arrow=True)
    p.line(190, 176, 229, 176, ORANGE, 2, arrow=True)
    p.text(91, 180, "左", 13, ORANGE, True)
    p.text(249, 180, "右", 13, ORANGE, True)


def _crossing_pedestrian(p):
    # The visible back of the head and backpack establish the pedestrian's
    # viewpoint, so their left and right agree with the two look arrows.
    p.oval(170, 202, 12, 3, "#C2B9A8")
    p.line(167, 189, 165, 201, "#3F5363", 3.5)
    p.line(173, 189, 175, 201, "#3F5363", 3.5)
    p.poly([(165, 177), (175, 177), (180, 181), (178, 191), (162, 191), (160, 181)], BLUE)
    p.rect(167, 175, 6, 4, SKIN, r=1.5)
    for x in (164, 176):
        p.dot(x, 174, 1.7, SKIN)
    p.oval(170, 172, 6.3, 6.2, HAIR)
    p.rect(165, 180, 10, 9, "#7795BA", "#29486D", 2)
    p.line(167, 184, 173, 184, "#B0C4D7", 1.1)


def _profile(p, x, ground, scale, shirt, hair=HAIR, *, left=False, reaching=False):
    """A standing side view, with the feet and gaze anchored to the scene."""
    def px(dx):
        return x + (-dx if left else dx)*scale

    def py(dy):
        return ground + dy*scale

    def poly(points, fill):
        p.poly([(px(dx), py(dy)) for dx, dy in points], fill)

    def line(x1, y1, x2, y2, color, weight):
        p.line(px(x1), py(y1), px(x2), py(y2), color, weight*scale)

    p.oval(x, ground, 18*scale, 3.9*scale, "#B9B6A6")
    line(-5, -22, -6, -2, "#435360", 6)
    line(5, -22, 6, -2, "#435360", 6)
    line(-6, -1, 0, -1, "#33434C", 4.5)
    line(6, -1, 12, -1, "#33434C", 4.5)
    poly([(-8, -43), (4, -43), (11, -35), (11, -21), (-12, -21), (-12, -36)], shirt)
    p.dot(px(1), py(-51), 9.5*scale, SKIN)
    poly([(7, -54), (13, -49), (8, -47), (7, -43), (0, -42), (-3, -47)], SKIN)
    poly([(-9, -48), (-10, -56), (-6, -62), (5, -62), (10, -58),
          (8, -54), (3, -56), (1, -50), (-4, -48), (-4, -45)], hair)
    p.dot(px(6), py(-51), 1.15*scale, INK)
    if reaching:
        line(5, -38, 15, -31, shirt, 5.6)
        line(15, -31, 25, -36, shirt, 5.2)
        p.dot(px(27), py(-37), 3.6*scale, SKIN)
    else:
        line(6, -37, 10, -25, shirt, 5.4)
        p.dot(px(10), py(-24), 3.1*scale, SKIN)


def _queue(art):
    p = art.panel(214)
    p.rect(4, 5, 332, 203, "#E8EFDF", r=15)
    p.poly([(5, 113), (335, 84), (335, 195), (324, 208), (16, 208), (5, 196)], PALE_SLAB)
    p.poly([(5, 167), (335, 146), (335, 195), (324, 208), (16, 208), (5, 195)], "#E6D8C5")
    for x in (38, 93, 151, 218, 284):
        p.line(x + 35, 108, x, 207, "#D5C4AF", 1.25)
    for x, y, s in [(34, 109, 1.05), (105, 97, .72)]:
        _tree(p, x, y, s)
    p.poly([(146, 132), (276, 132), (319, 109), (337, 124), (296, 146), (151, 150)], "#D9C7B0")
    _store(p, 155, 131, 1.34)
    p.rect(235, 64, 45, 14, "#FFF4DD", r=2)
    p.text(257.5, 75, "入口", 10, INK, True)
    # The line ends at the door; the people are progressively larger toward the viewer.
    for x, y, s, color, hair in [
        (239, 150, .58, "#6A7EA5", "#4D3E37"), (195, 161, .7, "#A66E52", "#443632"),
        (145, 174, .82, "#4F8675", "#3B3436"), (89, 189, .91, "#675C84", "#343844"),
        (37, 201, .98, "#8B7458", "#53453A"),
    ]:
        _profile(p, x, y, s, color, hair)


def _chair(p, x, y, scale, active=False):
    wood = "#BF8B58" if not active else "#608E75"
    lit = "#E0BB8D" if not active else "#A5C5AC"
    edge = "#805E48" if not active else GREEN
    for dx, dy in [(-13, -9), (11, -9), (-9, 0), (17, 0)]:
        p.line(x + dx*scale, y + dy*scale, x + dx*scale, y + (dy - 20)*scale, wood, 2.9*scale)
    p.poly([(x - 14*scale, y - 27*scale), (x + 7*scale, y - 30*scale),
            (x + 18*scale, y - 19*scale), (x - 8*scale, y - 16*scale)], lit, edge)
    p.line(x - 13*scale, y - 27*scale, x - 15*scale, y - 44*scale, wood, 3.2*scale)
    p.line(x + 7*scale, y - 30*scale, x + 5*scale, y - 48*scale, wood, 3.2*scale)
    p.poly([(x - 16*scale, y - 46*scale), (x + 6*scale, y - 50*scale),
            (x + 7*scale, y - 39*scale), (x - 15*scale, y - 35*scale)], lit, edge)


def _arrange(art):
    p = art.panel(216)
    p.rect(4, 5, 332, 205, "#F5ECDE", r=15)
    p.poly([(5, 133), (94, 103), (250, 103), (335, 131), (335, 197),
            (324, 209), (16, 209), (5, 198)], "#EADBC7")
    p.line(94, 103, 250, 103, "#C4A98E", 2)
    for x, back in [(48, 111), (130, 143), (214, 193), (293, 229)]:
        p.line(back, 104, x, 207, "#D1B79B", 1.3)
    p.line(31, 148, 313, 148, "#D1B79B", 1.1)
    p.rect(25, 28, 60, 54, GLASS, "#98ADA9", 3)
    p.line(55, 29, 55, 81, WHITE, 2.2)
    p.line(26, 53, 84, 53, WHITE, 2.2)
    p.rect(106, 25, 147, 56, "#608679", "#486C5F", 4)
    p.line(113, 82, 246, 82, "#A1876D", 3.2)
    p.line(125, 53, 173, 53, "#A8C6B4", 1.7)
    p.line(125, 63, 155, 63, "#A8C6B4", 1.7)
    p.rect(272, 30, 39, 77, "#D2B394", "#A48771", 3)
    p.rect(280, 37, 23, 26, GLASS, "#93ACA8", 2)
    p.dot(302, 78, 2.5, "#866251")
    for x in (140, 187, 234):
        _chair(p, x, 129, .8)
    for x in (190, 249):
        _chair(p, x, 186, 1.03)
    _path(p, [(120, 181), (149, 178), (159, 187), (130, 192), (120, 181)], GREEN, 1.8, dashed=True)
    _profile(p, 57, 180, 1.01, "#5B799E", reaching=True)
    _chair(p, 93, 157, .93, active=True)
    _path(p, [(105, 161), (112, 167), (121, 177), (134, 181)], WHITE, 6)
    _path(p, [(105, 161), (112, 167), (121, 177), (134, 181)], GREEN, 2.8, arrow=True)


def _suitcase(p, x, ground):
    p.oval(x, ground, 26, 5, "#AE9D86")
    p.rect(x - 9, ground - 40, 18, 13, "#385F61", r=5)
    p.rect(x - 5, ground - 37, 10, 8, "#F4E5CB", r=3)
    p.poly([(x + 19, ground - 31), (x + 25, ground - 34), (x + 25, ground - 7),
            (x + 19, ground - 2)], "#316C66", "#365A55")
    p.rect(x - 22, ground - 31, 43, 28, "#64A295", "#365A55", 5)
    p.line(x - 14, ground - 26, x - 14, ground - 8, "#8FC3B7", 1.7)
    p.line(x + 13, ground - 26, x + 13, ground - 8, "#8FC3B7", 1.7)
    p.rect(x - 5, ground - 22, 11, 7, "#F3DC9B", r=2)


def _deposit(art):
    p = art.panel(215)
    p.rect(4, 5, 332, 203, "#F4ECD9", r=15)
    p.poly([(5, 152), (104, 123), (243, 123), (335, 148), (335, 195),
            (324, 208), (15, 208), (5, 197)], "#E8D9C1")
    p.rect(24, 30, 63, 88, "#E9D7BD", "#C1A583", 5)
    p.rect(34, 39, 43, 76, "#DCE8DB", "#A3B5A0", 3)
    p.line(55, 39, 55, 114, "#BDCFBA", 2)
    p.line(35, 67, 76, 67, "#F3F2E7", 2)
    p.rect(263, 33, 52, 66, "#D9BF9F", "#B19272", 4)
    for y in (52, 70, 89):
        p.line(267, y, 311, y, "#9D7D5C", 1.8)
        for x in (276, 289, 302):
            p.dot(x, y - 6, 2.4, "#A37C52")
    p.rect(160, 19, 75, 26, "#FFFAEF", "#BCA186", 6)
    p.text(197.5, 37, "前台", 15, INK, True)
    _profile(p, 239, 128, 1.03, "#527F73", hair="#454339", left=True, reaching=True)
    p.poly([(132, 121), (159, 101), (318, 101), (332, 118), (303, 133), (164, 133)],
           "#EDD0A9", "#9A795D")
    p.poly([(132, 121), (164, 133), (303, 133), (332, 118), (332, 161),
            (303, 176), (164, 176), (132, 162)], "#BC9373", "#896E57")
    p.poly([(164, 141), (303, 141), (303, 171), (164, 171)], "#CAA384", "#A78A6E")
    p.line(174, 147, 294, 147, "#E6BD99", 2.1)
    _profile(p, 82, 173, 1.04, "#596E9A", reaching=True)
    _suitcase(p, 180, 118)
    p.line(112, 130, 152, 108, WHITE, 7)
    p.line(112, 130, 152, 108, GREEN, 3.3, arrow=True)
    p.line(201, 184, 94, 184, MUTED, 1.6, dashed=True, arrow=True)
    p.text(152, 205, "稍后取回", 12, MUTED)


_SCENES = {
    "corner": _corner,
    "turn": _turn,
    "cross": _cross,
    "queue": _queue,
    "arrange": _arrange,
    "deposit": _deposit,
}
SCENES = frozenset(_SCENES)


def draw(art, scene):
    """Draw the selected scene without adding the corresponding example text."""
    renderer = _SCENES.get(scene)
    if renderer is None:
        return False
    renderer(art)
    return True

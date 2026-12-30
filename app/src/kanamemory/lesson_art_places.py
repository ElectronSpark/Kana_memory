"""Vector scenes for the reviewed place, reference, and route diagrams."""

INK = "#193D37"
GREEN = "#096851"
BLUE = "#365CA0"
ORANGE = "#A04519"
MUTED = "#58716C"
WHITE = "#FFFFFF"
MINT = "#E1F3E9"
LAVENDER = "#EDF2FC"
SKY = "#E7F4F9"
WARM = "#FFF1DE"
GROUND = "#C6D8CB"
SAND = "#FFF4DA"
SKIN = "#FFD5AA"


def _words(p, x, baseline, word, size=16, color=INK, bold=True):
    if isinstance(word, dict):
        if ruby := word.get("ruby"):
            p.text(x, baseline - size - 2, ruby, 10, color)
        word = word["text"]
    p.text(x, baseline, word, size, color, bold)


def _bubble(p, x, y, width, height, color, label, ink=WHITE, stroke=None):
    p.rect(x, y, width, height, color, stroke, 10)
    p.text(x + width / 2, y + height / 2 + 5, label, 15, ink, True)


def _path(p, points, color, weight, *, dashed=False, arrow=False):
    for index, (start, end) in enumerate(zip(points, points[1:])):
        p.line(*start, *end, color, weight, dashed=dashed, arrow=arrow and index == len(points) - 2)


def _tree(p, x, y, s=1):
    p.rect(x - 2 * s, y - 27 * s, 4 * s, 27 * s, "#866344", r=1)
    p.dot(x, y - 31 * s, 13 * s, "#71A883")
    p.dot(x - 4 * s, y - 34 * s, 8 * s, "#A3C78C")


def _pine(p, x, y, s=1):
    p.rect(x - s, y - 12 * s, 2 * s, 12 * s, "#866344")
    p.poly([(x - 9*s, y - 6*s), (x - 5*s, y - 16*s), (x - 7*s, y - 16*s),
            (x, y - 30*s), (x + 7*s, y - 16*s), (x + 5*s, y - 16*s),
            (x + 9*s, y - 6*s)], "#336F5C")


def _book(p, x, y, s=1, color=GREEN):
    p.poly([(x - 17*s, y - 10*s), (x - 8*s, y - 11*s), (x, y - 7*s),
            (x + 8*s, y - 11*s), (x + 17*s, y - 10*s), (x + 17*s, y + 9*s),
            (x + 8*s, y + 8*s), (x, y + 12*s), (x - 8*s, y + 8*s),
            (x - 17*s, y + 9*s)], WHITE, color)
    p.line(x, y - 7*s, x, y + 12*s, color, 1.3)


def _building(p, x, ground, kind, s=1):
    if kind == "marker":
        p.oval(x, ground, 14*s, 4*s, GROUND)
        p.poly([(x - 11*s, ground - 20*s), (x + 11*s, ground - 20*s), (x, ground - 3*s)], BLUE)
        p.dot(x, ground - 21*s, 11*s, BLUE)
        p.dot(x, ground - 21*s, 4*s, WHITE)
        return
    width, height, front, outline = {
        "house": (54, 34, "#FFF7DA", "#85553A"),
        "school": (67, 49, "#E7ECFA", BLUE),
        "office": (58, 60, "#E4EBEE", "#55747C"),
        "store": (66, 35, "#FFE7C7", ORANGE),
        "hospital": (62, 43, WHITE, BLUE),
        "other": (35, 23, "#DCE5DF", "#859F93"),
    }[kind]
    left, top = x - width*s/2, ground - height*s
    p.rect(left, top, width*s, height*s, front, outline, 1)
    if kind in {"house", "other"}:
        roof = "#BC6136" if kind == "house" else "#D1DED4"
        p.poly([(left - 4*s, top), (x, top - 19*s), (left + (width + 4)*s, top)], roof, outline)
    if kind == "store":
        p.poly([(left - 3*s, top + 5*s), (left + 3*s, top - 8*s),
                (left + (width - 3)*s, top - 8*s), (left + (width + 3)*s, top + 5*s)],
               "#FFD1A1", outline)
    if kind == "school":
        p.line(left - 3*s, top, left + (width + 3)*s, top, outline, 2)
        p.line(x, top - 19*s, x, top, outline, 1.4)
        p.poly([(x, top - 19*s), (x + 16*s, top - 14*s), (x, top - 9*s)], ORANGE)
    if kind == "hospital":
        p.rect(x - 10*s, top + 14*s, 20*s, 5*s, outline)
        p.rect(x - 2.5*s, top + 7*s, 5*s, 19*s, outline)
    if kind in {"house", "store", "school", "office"}:
        p.rect(x - 6*s, ground - 15*s, 12*s, 15*s, outline)
        for side in (-1, 1):
            p.rect(x + (side*16 - 4)*s, top + 10*s, 8*s, 9*s, WHITE, outline, 1)
            if kind == "office":
                p.rect(x + (side*16 - 4)*s, top + 26*s, 8*s, 9*s, WHITE, outline, 1)


def _station(p, left, top, label, scale=1):
    def rect(x, y, w, h, fill, stroke=None, radius=0):
        p.rect(left + x*scale, top + y*scale, w*scale, h*scale, fill, stroke, radius*scale)

    def poly(points, fill, stroke=None):
        p.poly([(left + x*scale, top + y*scale) for x, y in points], fill, stroke)

    def line(x1, y1, x2, y2, color, weight):
        p.line(left + x1*scale, top + y1*scale, left + x2*scale, top + y2*scale, color, weight*scale)

    structure, dark, glass, stripe = "#55747B", "#253D4B", "#90B9C6", "#2C8267"
    poly([(116, 86), (153, 86), (187, 152), (111, 152)], "#AFB7BB")
    for y, x1, x2 in [(102, 118, 163), (118, 116, 172), (134, 113, 181), (147, 111, 188)]:
        line(x1, y, x2, y, "#7F766D", 4)
    line(124, 85, 120, 151, dark, 3.4)
    line(147, 85, 178, 151, dark, 3.4)
    line(125, 86, 121, 151, "#DDE6E6", 1.25)
    line(147, 86, 177, 151, "#DDE6E6", 1.25)

    rect(4, 39, 106, 59, "#F2F0E6", structure, 1)
    rect(12, 59, 25, 32, glass, structure, 1)
    rect(43, 59, 40, 39, "#406475", structure, 1)
    rect(90, 59, 13, 32, glass, structure, 1)
    for x in (24, 62):
        line(x, 60, x, 91, "#DEEBEA", 1.7)
    line(13, 75, 36, 75, "#DEEBEA", 1.5)
    line(46, 62, 57, 73, "#A4CBD1", 1.3)
    line(65, 63, 77, 75, "#A4CBD1", 1.3)
    poly([(0, 97), (91, 97), (119, 82), (148, 82), (118, 109), (0, 109)], "#CAD1D1", structure)
    line(97, 102, 126, 85, "#D5A533", 3.8)
    rect(4, 43, 4, 55, structure)
    rect(104, 43, 5, 49, structure)
    line(158, 37, 158, 85, structure, 4)
    poly([(0, 34), (40, 15), (163, 15), (185, 33), (154, 43), (0, 43)], "#789FA5", structure)
    poly([(0, 35), (155, 35), (185, 33), (154, 47), (0, 47)], "#43646E", dark)
    line(4, 36, 152, 36, "#ADC7CC", 1.7)
    rect(23, 26, 57, 30, "#245E55", WHITE, 4)
    p.text(left + 51.5*scale, top + 50*scale, label, 25*scale, WHITE, True)

    # The train's silver side recedes under the canopy. The wide, near end
    # reads as a commuter train even when the artwork is shown at phone width.
    poly([(92, 60), (104, 53), (144, 53), (168, 67), (134, 72), (126, 89),
          (122, 119), (92, 102)], "#C4D3D4", structure)
    poly([(93, 64), (102, 64), (102, 81), (93, 77)], dark)
    poly([(106, 65), (117, 69), (117, 87), (106, 82)], dark)
    poly([(93, 87), (121, 99), (121, 106), (93, 93)], stripe)
    poly([(118, 78), (122, 68), (132, 62), (158, 62), (171, 68), (177, 79),
          (177, 114), (171, 123), (124, 123), (118, 114)], "#E8EFEE", structure)
    rect(123, 73, 49, 22, dark, radius=5)
    rect(127, 77, 41, 13, "#618B9E", radius=3)
    line(149, 77, 149, 90, dark, 2)
    line(132, 87, 142, 79, "#C7E1E5", 1.6)
    rect(119, 96, 57, 8, stripe, radius=1)
    for center in (130, 165):
        p.oval(left + center*scale, top + 111*scale, 4.8*scale, 3.9*scale, dark)
        p.oval(left + center*scale, top + 111*scale, 3.2*scale, 2.5*scale, "#FFE3A0")
    rect(125, 119, 46, 6, dark, radius=2)


def _person(p, x, y, s, shirt, hair, *, reading=False, walking=False):
    p.oval(x, y + 43*s, 23*s, 4*s, "#AFCAA9")
    foot = 15 if walking else 8
    p.line(x - 5*s, y + 21*s, x - foot*s, y + 41*s, "#34485A", 6*s)
    p.line(x + 5*s, y + 21*s, x + foot*s, y + 41*s, "#34485A", 6*s)
    p.line(x - foot*s, y + 42*s, x - (foot + 5)*s, y + 42*s, "#283B50", 4*s)
    p.line(x + foot*s, y + 42*s, x + (foot + 5)*s, y + 42*s, "#283B50", 4*s)
    p.line(x - 9*s, y + 10*s, x - 16*s, y + 23*s, shirt, 5*s)
    p.line(x + 9*s, y + 10*s, x + 16*s, y + 23*s, shirt, 5*s)
    p.poly([(x - 8*s, y + 8*s), (x + 8*s, y + 8*s), (x + 12*s, y + 24*s),
            (x - 12*s, y + 24*s)], shirt)
    _path(p, [(x - 5*s, y + 9*s), (x, y + 14*s), (x + 5*s, y + 9*s)], WHITE, 1.5*s)
    p.dot(x, y - 3*s, 10*s, SKIN)
    p.poly([(x - 10*s, y), (x - 11*s, y - 9*s), (x - 6*s, y - 14*s),
            (x + 4*s, y - 15*s), (x + 11*s, y - 10*s), (x + 10*s, y),
            (x + 4*s, y - 5*s), (x + 2*s, y - 9*s), (x - 3*s, y - 4*s)], hair)
    p.dot(x - 3*s, y - s, 1*s, INK)
    p.dot(x + 3*s, y - s, 1*s, INK)
    if reading:
        _book(p, x, y + 19*s, s*.8)


def _parcel(p, x, y):
    # x and y identify the front left corner of the lid.
    p.oval(x + 35, y + 36, 41, 7, "#B6CABE")
    p.poly([(x, y), (x + 26, y - 13), (x + 73, y - 7), (x + 48, y + 6)],
           "#AFDEC5", GREEN)
    p.poly([(x, y), (x + 48, y + 6), (x + 48, y + 36), (x, y + 30)], "#68BCA1", GREEN)
    p.poly([(x + 48, y + 6), (x + 73, y - 7), (x + 73, y + 23),
            (x + 48, y + 36)], "#2F8C74", GREEN)
    p.poly([(x + 18, y + 2), (x + 43, y - 11), (x + 53, y - 10),
            (x + 27, y + 4), (x + 27, y + 13), (x + 18, y + 12)], "#F4DAA5")
    _path(p, [(x, y + 8), (x + 48, y + 14), (x + 73, y + 1)], GREEN, 1.2)
    p.poly([(x + 11, y + 13), (x + 26, y + 15), (x + 26, y + 23), (x + 11, y + 21)], WHITE)
    p.line(x + 14, y + 17, x + 23, y + 18, GREEN, 1)
    return x + 61, y + 14


def _place_label(p, x, y, word, hint, color, active=True, width=66):
    p.rect(x - width / 2, y, width, 40 if hint else 31, WHITE, color if active else None, 9)
    _words(p, x, y + 19, word, 17, color, active)
    if hint:
        p.text(x, y + 34, hint, 12, color, active)


def _mountain(p, f):
    p.rect(4, 8, 332, 148, SKY, r=15)
    p.dot(285, 40, 15, "#FFD688")
    p.poly([(5, 139), (57, 78), (91, 105), (121, 79), (170, 121), (228, 70),
            (272, 106), (302, 89), (335, 137), (335, 151), (5, 151)], "#BCD9D6")
    p.poly([(5, 152), (62, 131), (110, 87), (167, 28), (221, 87), (277, 126),
            (335, 152)], "#A1CEAA", "#537F78")
    p.poly([(167, 28), (221, 87), (277, 126), (335, 152), (205, 152), (165, 90),
            (149, 84)], "#77AD8B")
    p.poly([(114, 83), (167, 28), (220, 86), (200, 73), (184, 83), (160, 65),
            (143, 80), (134, 73)], WHITE, "#69928A")
    p.line(167, 28, 167, 9, "#8D441E", 1.6)
    p.poly([(167, 9), (187, 14), (167, 21)], "#F18B47", "#8D441E")
    for x, y, s in [(20, 145, .73), (37, 136, .56), (294, 142, .62), (318, 147, .85)]:
        _pine(p, x, y, s)
    down = f["direction"] == "down"
    path_up = [(53, 145), (104, 122), (89, 116), (134, 95), (130, 86), (162, 45)]
    path_down = [(173, 45), (208, 91), (201, 100), (252, 118), (235, 125), (286, 145)]
    primary, other, color = (path_down, path_up, ORANGE) if down else (path_up, path_down, GREEN)
    if "slopes" in f:
        _path(p, other, WHITE, 2.5, dashed=True)
        for index, label in enumerate(f["slopes"]):
            _words(p, (58, 244)[index], 58, label, 16, color if index == down else MUTED)
    _path(p, primary, WHITE, 8)
    _path(p, primary, color, 4, arrow=True)
    p.dot(*primary[0], 4, color)


def _escalator(p):
    p.rect(4, 8, 332, 148, SKY, r=15)
    p.rect(12, 134, 102, 10, "#C0D0D8")
    p.rect(221, 44, 105, 10, "#C0D0D8")
    p.poly([(71, 135), (107, 135), (225, 51), (266, 51), (266, 66),
            (230, 66), (111, 151), (71, 151)], "#66828B")
    x, y = 106, 135
    p.line(71, y, x, y, "#466674", 3)
    for _ in range(8):
        p.line(x, y, x, y - 10.5, "#466674", 2)
        p.line(x, y - 10.5, x + 15, y - 10.5, "#466674", 2)
        x, y = x + 15, y - 10.5
    p.line(x, y, 266, y, "#466674", 3)
    _path(p, [(70, 116), (105, 116), (225, 30), (266, 30)], "#77ACAA", 3)
    _person(p, 163, 61, .76, BLUE, "#263D52")
    p.line(111, 76, 194, 14, WHITE, 7)
    p.line(111, 76, 194, 14, GREEN, 3.6, arrow=True)
    p.dot(111, 76, 3.5, GREEN)


def _bucket(p, x, y, ghost=False):
    body, edge, rim = ("#A6CDDF", "#4F8A9D", "#C1DFE9") if ghost else ("#E6A35C", "#76492D", "#F8CD94")
    handle = [(x - 16, y + 1), (x - 13, y - 8), (x - 7, y - 14), (x, y - 16),
              (x + 7, y - 14), (x + 13, y - 8), (x + 16, y + 1)]
    _path(p, handle, edge, 2, dashed=ghost)
    outline = [(x - 17, y), (x - 13, y + 20), (x - 7, y + 23), (x + 7, y + 23),
               (x + 13, y + 20), (x + 17, y)]
    p.poly(outline, body, None if ghost else edge)
    if ghost:
        _path(p, outline, edge, 1.6, dashed=True)
    p.oval(x, y, 17, 4.5, edge)
    p.oval(x, y, 15.5, 3, rim)
    p.line(x - 10, y + 6, x - 8, y + 18, rim, 2)


def _anchor_label(p, center, top, width, word, particle, color):
    name = word["text"] if isinstance(word, dict) else word
    word_width, badge_width = len(name)*16, (len(particle) + .44)*15
    start = center - (word_width + badge_width + 5)/2
    p.rect(center - width/2, top, width, 44, WHITE, color, 9)
    _words(p, start + word_width/2, top + 33, word, 16, color)
    p.badge(start + word_width + 5 + badge_width/2, top + 27, particle, 15, strong=True)


def _well(a, f):
    p = a.panel(208)
    p.rect(4, 8, 332, 194, SKY, r=14)
    p.poly([(5, 96), (92, 96), (105, 104), (233, 104), (246, 96), (335, 96),
            (335, 189), (326, 201), (15, 201), (5, 190)], "#E2CCAD")
    p.rect(5, 94, 94, 5, "#99B891")
    p.rect(239, 94, 96, 5, "#99B891")
    for x, y in [(17, 128), (80, 166), (38, 182), (257, 126), (284, 168), (307, 188)]:
        p.line(x, y, x + 17, y - 5, "#B69771", 1.2)
    p.rect(113, 84, 114, 109, "#C3D5D8")
    p.rect(113, 134, 114, 59, "#76B7CE")
    p.oval(170, 134, 55, 6, "#9BCFE0")
    for x, y in [(121, 143), (186, 146), (125, 184), (191, 183)]:
        _path(p, [(x, y), (x + 7, y - 2), (x + 14, y), (x + 21, y - 2)], "#D5EDF3", 1.4)
    p.oval(170, 89, 74, 15, "#8D8C83")
    p.oval(170, 90, 51, 10, "#526C73")
    p.poly([(121, 94), (145, 99), (195, 99), (219, 94), (219, 133), (121, 133)], "#C3D5D8")

    stone, stone_edge = "#C4B7A4", "#786E60"
    p.rect(97, 90, 24, 103, stone, stone_edge, 2)
    p.rect(219, 90, 24, 103, stone, stone_edge, 2)
    p.rect(121, 191, 98, 7, stone, stone_edge, 1)
    for left in (97, 219):
        for index, y in enumerate(range(111, 190, 16)):
            p.line(left, y, left + 24, y, stone_edge, 1.15)
            p.line(left + 8 + index%2*7, y, left + 8 + index%2*7, y + 16, stone_edge, 1)
        p.rect(left - 3, 86, 30, 9, "#DBD3C4", stone_edge, 2)

    p.line(170, 12, 170, 36, "#795B40", 3)
    p.line(170, 79, 170, 144, "#668894", 1.8, dashed=True)
    _bucket(p, 170, 160, ghost=True)
    _bucket(p, 170, 52)
    p.line(135, 159, 135, 47, WHITE, 8)
    p.line(135, 159, 135, 47, GREEN, 3.7, arrow=True)
    p.dot(135, 159, 3.5, GREEN)
    _bracket(p, [(108, 116), (91, 116)], BLUE)
    _bracket(p, [(180, 59), (242, 59)], ORANGE)
    for x, y, color in [(108, 116, BLUE), (180, 59, ORANGE)]:
        p.dot(x, y, 4.5, WHITE)
        p.dot(x, y, 2.8, color)
    _anchor_label(p, 52, 98, 88, f["source"], f["source_particle"], BLUE)
    _anchor_label(p, 282, 34, 96, f["object"], f["object_particle"], ORANGE)


def _elevation(a, f):
    setting = f["setting"]
    if setting == "well":
        _well(a, f)
        return
    p = a.panel(163)
    if setting == "mountain":
        _mountain(p, f)
    else:
        _escalator(p)
    if labels := f.get("labels"):
        x1, y1, x2, y2 = {"escalator": (52, 84, 285, 8), "mountain": (53, 103, 240, 47)}[setting]
        _place_label(p, x1, y1, labels[0], None, MUTED, False, 80)
        _place_label(p, x2, y2, labels[1], None, GREEN, True, 80)


def _garment(p, x, y, s, fill, trim, collar):
    outline = [(-6, 0), (-15, 3), (-22, 13), (-15, 18), (-11, 14), (-11, 29)]
    whole = [*outline, *((-dx, dy) for dx, dy in reversed(outline))]
    p.poly([(x + dx*s, y + dy*s) for dx, dy in whole], fill, trim)
    _path(p, [(x - 6*s, y), (x, y + 6*s), (x + 6*s, y)], collar, 1.6*s)
    p.line(x - 10*s, y + 22*s, x + 10*s, y + 22*s, trim, 1.3*s)


def _clothing_rack(p, x, y, scale, active):
    metal = "#786D61"
    left, right = x - 56*scale, x + 56*scale
    foot = y + 69*scale
    p.oval(x, foot + 1, 62*scale, 7*scale, "#DCCABA")
    p.poly([(left - 6*scale, foot), (right + 5*scale, foot),
            (right + 10*scale, foot + 5*scale), (left, foot + 5*scale)], "#D1AB84")
    if active:
        p.rect(left + 3*scale, y + 6*scale, 106*scale, 49*scale, "#E6F5EB", GREEN, 7*scale)
    for pole in (left, right):
        p.line(pole, y, pole, foot, metal, 3*scale)
        p.line(pole - 5*scale, foot, pole + 9*scale, foot, metal, 2.3*scale)
    p.line(left, y, right, y, metal, 4*scale)
    for offset, color, collar in [(-28, "#75B397", WHITE), (23, "#EEE4D1", GREEN)]:
        cx = x + offset*scale
        _path(p, [(cx + 3*scale, y + scale), (cx, y), (cx - 2*scale, y + 2*scale),
                  (cx, y + 6*scale), (cx, y + 9*scale)], metal, 1.6*scale)
        p.poly([(cx, y + 8*scale), (cx - 14*scale, y + 17*scale),
                (cx + 14*scale, y + 17*scale)], "#B58D66", metal)
        _garment(p, cx, y + 15*scale, scale, color, GREEN, collar)


def _shop_interior(p):
    p.rect(4, 4, 332, 218, "#F7EBD8", r=14)
    p.poly([(4, 4), (336, 4), (336, 31), (242, 43), (104, 43), (4, 33)], "#EEE1CE")
    p.rect(104, 43, 138, 81, "#FFF7EA")
    p.poly([(4, 33), (104, 43), (104, 124), (4, 164)], "#F1DFCA")
    p.poly([(242, 43), (336, 31), (336, 165), (242, 124)], "#E8D4C7")
    p.poly([(4, 164), (104, 124), (242, 124), (336, 165), (336, 208),
            (326, 222), (15, 222), (4, 208)], "#F0DECB")
    for line in [(4, 157, 104, 119), (104, 119, 242, 119), (242, 119, 336, 158)]:
        p.line(*line, "#BA9C87", 2)
    for x, back in [(44, 124), (115, 146), (223, 199), (303, 225)]:
        p.line(back, 125, x, 221, "#D7BFA7", 1.25)
    for x, width, y in [(171, 202, 150), (170, 321, 185)]:
        p.line(x - width/2, y, x + width/2, y, "#DEC6AE", 1.25)
    p.poly([(14, 57), (81, 65), (81, 105), (14, 123)], "#D8EAF0", "#B1A28E")
    p.line(47, 61, 47, 114, WHITE, 2.4)
    p.line(14, 90, 81, 85, WHITE, 2)
    p.poly([(103, 46), (107, 46), (107, 118), (103, 118)], "#D6C0A9")
    p.poly([(239, 46), (243, 46), (243, 118), (239, 118)], "#D6C0A9")
    for x, y, radius in [(66, 25, 18), (173, 34, 11), (277, 24, 18)]:
        p.oval(x, y, radius, 5, "#C7AF88")
        p.oval(x, y + 1, radius - 3, 4, "#FFF9E7")


def _types(a, f):
    p = a.panel(227)
    _shop_interior(p)
    racks = [(105, 130, .91), (252, 99, .76), (174, 72, .56)]
    focus = f["focus"]
    for index in (2, 1, 0):
        _clothing_rack(p, *racks[index], active=index == focus)
    _person(p, 310, 123, .92, "#59639B", "#263D52")
    _person(p, 31, 153, 1.13, "#226854", "#49352E")
    p.text(31, 216, f["people"][0], 15, GREEN, True)
    p.text(311, 179, f["people"][1], 14, BLUE, True)
    if focus == 0:
        _path(p, [(42, 165), (52, 159), (63, 151)], "#226854", 5)
        p.dot(64, 150, 3.5, SKIN)
    elif focus == 1:
        _path(p, [(302, 132), (293, 128), (283, 121)], "#59639B", 4)
        p.dot(282, 121, 3.2, SKIN)
    x, rail_y, _ = racks[focus]
    label_y = (78, 47, 8)[focus]
    # One label follows the selected rack. The others stay in the shared scene.
    p.line(x, label_y + 40, x, rail_y - 1, GREEN, 1.7)
    _place_label(p, x, label_y, f["labels"][focus], f["hints"][focus], GREEN, width=106)
    a.label(f["hint"], 14, MUTED)


def _reference(a, f):
    kind = f["kind"]
    if kind == "response":
        p = a.panel(40)
        p.poly([(47, 32), (48, 39), (59, 32)], LAVENDER)
        _bubble(p, 18, 4, 135, 30, LAVENDER, f["source"], BLUE)
        a.sentence(f["prompt"], 17)
        p = a.panel(41)
        _path(p, [(38, 6), (38, 21), (190, 21)], ORANGE, 2.4, arrow=True)
        p.poly([(284, 33), (291, 40), (293, 33)], MINT)
        _bubble(p, 200, 5, 122, 30, MINT, f["reply"], GREEN)
        a.sentence(f["sentence"], 20)
        return
    p = a.panel(103)
    p.rect(34, 6, 272, 87, SKY if kind == "writing" else MINT, r=13)
    if kind == "writing":
        p.poly([(114, 22), (198, 22), (213, 72), (125, 72)], WHITE, "#76939E")
        _path(p, [(132, 37), (160, 37), (145, 50), (169, 50), (165, 60)], BLUE, 2.5)
        p.poly([(178, 53), (220, 30), (224, 37), (181, 62), (173, 63)], "#E8A655", "#9C6330")
        p.poly([(178, 53), (181, 62), (173, 63)], "#EAD9B9", "#9C6330")
        p.line(128, 76, 215, 76, "#AFC5BD", 2)
    else:
        _person(p, 87, 51, .62, BLUE, "#263D52")
        _person(p, 251, 51, .62, GREEN, "#49352E")
        p.line(109, 58, 134, 40, BLUE, 2.1, arrow=True)
        p.line(227, 58, 202, 40, GREEN, 2.1, arrow=True)
        p.oval(169, 35, 27, 23, WHITE)
        _person(p, 169, 26, .53, ORANGE, "#49352E")
    p.text(170, 89 if kind == "writing" else 81, f["source"], 14, MUTED, True)


def _portrait(p, x, mirror, second):
    def px(v):
        return x - v if mirror else x + v

    def shape(points, fill, stroke=None):
        p.poly([(px(dx), y) for dx, y in points], fill, stroke)

    shirt = "#475F91" if second else "#226854"
    hair = "#273D51" if second else "#49352E"
    p.oval(x, 225, 62, 8, "#A6CCA1")
    shape([(-52, 223), (-43, 204), (-29, 190), (-14, 182), (12, 182), (32, 191),
           (47, 205), (53, 223), (22, 228), (-24, 228)], shirt)
    p.rect(x - 10, 169, 20, 20, SKIN, r=4)
    _path(p, [(px(-16), 183), (x, 198), (px(16), 183)], WHITE, 3)
    shape([(-22, 146), (-17, 127), (2, 123), (24, 128), (31, 146), (38, 157),
           (30, 160), (30, 169), (19, 179), (-2, 179), (-18, 171)], SKIN, "#A76441")
    if second:
        shape([(-40, 181), (-40, 135), (-33, 121), (-16, 114), (9, 115), (26, 125),
               (31, 140), (20, 142), (8, 134), (7, 148), (-3, 156), (1, 182),
               (-18, 186)], hair)
    else:
        shape([(-31, 146), (-37, 132), (-24, 126), (-18, 118), (1, 114), (19, 118),
               (30, 127), (34, 139), (24, 143), (10, 136), (6, 147), (-9, 155),
               (-13, 176), (-26, 168)], hair)
    p.dot(px(-7), 154, 6.5, SKIN)
    p.dot(px(22), 147, 2.2, INK)
    p.line(px(23), 164, px(30), 166, "#9E3D28", 2)
    for dx, y, span in [(44, 154, 10), (51, 149, 20), (59, 143, 32)]:
        _path(p, [(px(dx), y), (px(dx + 4), y + span/3), (px(dx + 4), y + 2*span/3),
                  (px(dx), y + span)], GREEN, 2.3)


def _deixis_scene(a, f, swap=False):
    def px(x):
        return 340 - x if swap else x

    p = a.panel(237)
    p.rect(4, 4, 332, 228, "#E2F2FC", r=16)
    p.poly([(4, 63), (44, 34), (93, 64), (120, 50), (144, 64), (195, 39),
            (228, 58), (269, 26), (336, 65), (336, 87), (4, 87)], "#B5D5D9")
    p.poly([(4, 76), (57, 63), (107, 61), (168, 66), (236, 60), (294, 64), (336, 77),
            (336, 216), (328, 228), (316, 232), (24, 232), (11, 228), (4, 216)], "#DFEFD8")
    p.poly([(4, 147), (69, 134), (125, 133), (191, 143), (264, 149), (336, 150), (336, 216),
            (328, 228), (316, 232), (24, 232), (11, 228), (4, 216)], "#C9E7C8")
    p.poly([(px(x), y) for x, y in [
        (164, 65), (152, 73), (161, 79), (218, 94), (243, 110), (243, 130),
        (216, 152), (191, 179), (203, 232), (29, 232), (87, 196), (140, 160),
        (189, 127), (206, 108), (195, 97), (157, 81), (145, 72), (158, 65)]], SAND)
    for x, y, s in [(19, 107, 1.13), (59, 76, .61), (78, 74, .37), (117, 94, .72),
                    (147, 69, .35), (191, 69, .36), (308, 92, .96), (321, 108, .71),
                    (290, 206, 1.02), (317, 199, 1.49)]:
        _tree(p, px(x), y, s)
    focus = f.get("focus")
    is_book = f["object"] == "book"
    if is_book:
        for x, y, s, color in [(149, 171, .88, GREEN), (205, 107, .66, BLUE), (170, 58, .46, ORANGE)]:
            _book(p, px(x), y, s, color)
    else:
        _building(p, 170, 69, "house", .36)
    _person(p, px(246), 105, .88, "#497D83" if swap else "#59639B",
            "#49352E" if swap else "#273D51")
    _portrait(p, px(74), swap, swap)
    speaker_left = px(73) - 53
    p.poly([(px(86), 110), (px(100), 121), (px(98), 110)], GREEN)
    _bubble(p, speaker_left, 81, 106, 31, GREEN, f["speaker"])
    for index, (x, y, color) in enumerate(((176, 187, GREEN), (179, 113, BLUE), (170, 7, ORANGE))):
        _place_label(p, px(x), y, f["labels"][index], f["hints"][index],
                     color if focus in (None, index) else MUTED,
                     focus in (None, index), 104 if index == 2 else 80)


def _deixis(a, f):
    _deixis_scene(a, f)
    if f.get("swap"):
        a.label(f["swap_label"], 14, GREEN, True)
        _deixis_scene(a, f, swap=True)


def _room(p, setting):
    p.rect(13, 11, 314, 110, "#EAF1F4", "#95B1B4", 11)
    p.poly([(14, 91), (326, 91), (326, 110), (317, 121), (23, 121), (14, 110)], "#DCE6DC")
    p.rect(31, 34, 73, 43, "#B1CFC2", "#63897D", 3)
    p.line(67, 35, 67, 76, WHITE, 2)
    p.line(31, 56, 104, 56, WHITE, 2)
    if setting == "library":
        for x in (230, 271):
            p.rect(x, 36, 38, 65, "#E9CFAC", "#A78057", 2)
            for y in (55, 75, 96):
                p.line(x, y, x + 38, y, "#A78057", 2)
                for dx, color in [(5, BLUE), (13, "#C99362"), (21, GREEN), (29, "#BA825D")]:
                    p.rect(x + dx, y - 13, 5, 12, color, r=1)
    else:
        p.rect(237, 38, 73, 40, "#547F72", "#436758", 3)
        p.line(249, 65, 274, 65, "#B5D8C8", 1.3)
        for x in (82, 239):
            p.poly([(x, 94), (x + 19, 84), (x + 47, 84), (x + 30, 94)], "#ECCA9E", "#956D46")
            p.rect(x + 3, 94, 3, 12, "#956D46")
            p.rect(x + 26, 94, 3, 12, "#956D46")


def _place_name(p, word, particle):
    p.rect(113, 16, 114, 31, WHITE, r=8)
    offset = 12 if particle else 0
    length = len(word["text"] if isinstance(word, dict) else word)
    _words(p, 170 - offset, 41, word, 15, INK)
    if particle:
        p.badge(170 - offset + length * 7.5 + 11, 35, particle, 15)


def _enclosure(a, f):
    p = a.panel(149 if "subject" in f else 127)
    setting = f["setting"]
    if setting == "garden":
        p.rect(13, 11, 314, 110, "#E6EFDB", "#95B1A6", 11)
        p.oval(170, 107, 98, 11, "#C7D9B8")
        p.line(27, 90, 313, 90, "#A87E53", 3)
        p.line(27, 77, 313, 77, "#A87E53", 3)
        for x in range(28, 316, 18):
            p.rect(x, 69, 6, 27, "#D1A77A", r=2)
        _tree(p, 170, 106, 1.44)
    else:
        _room(p, setting)
        _person(p, 170, 74, .86, BLUE, "#283E52", reading=setting == "library")
    _place_name(p, f["place"], f["particle"])
    if setting != "library":
        p.dot(170, 112, 4, GREEN)
        p.line(170, 112, 170, 124, GREEN, 1.7)
    if "subject" in f:
        _words(p, 170, 142, f["subject"], 15, GREEN)


def _neighborhood(a, f):
    p = a.panel(183)
    focus = f["focus"]
    p.rect(8, 9, 324, 165, LAVENDER, BLUE if focus == "area" else "#B7C9E1", 17)
    p.line(19, 128, 321, 128, "#A5B5BC", 1.5)
    _building(p, 52, 122, "store")
    _building(p, 242, 122, "other", .65)
    _building(p, 291, 122, "hospital", .88)
    store, station, hospital = f["labels"]
    _station(p, 85, 46, station, .76)
    for x, label, color in ((52, store, INK), (291, hospital, BLUE)):
        p.rect(x - 22, 102, 44, 18, WHITE, r=4)
        p.text(x, 116, label, 14, color, True)
    bracket = [(19, 48), (19, 39), (225, 39), (225, 48)]
    _path(p, bracket, ORANGE if focus == "adjacent" else MUTED, 2.6 if focus == "adjacent" else 1.3)
    _words(p, 122, 31, f["adjacent"], 17, ORANGE if focus == "adjacent" else MUTED,
           focus == "adjacent")
    _words(p, 291, 31, f["area"], 17, BLUE if focus == "area" else MUTED, focus == "area")


def _leg(p, x, y, length):
    p.poly([(x - 6, y), (x + 3, y), (x + 1, y + length),
            (x - 5, y + length - 1)], "#EEAD6B", "#754228")
    p.poly([(x + 3, y), (x + 9, y - 3), (x + 6, y + length - 3),
            (x + 1, y + length)], "#AC663A", "#754228")
    p.line(x - 3, y + 6, x - 2, y + length - 6, "#FFD08F", 1.4)


def _desk(p, has_parcel):
    edge = "#754228"
    p.oval(171, 181, 137, 23, "#EEF0E7")
    p.poly([(56, 183), (127, 150), (277, 168), (212, 204)], "#DFE3D9")
    _leg(p, 119, 61, 93)
    _leg(p, 280, 67, 101)
    box_point = _parcel(p, 114, 137) if has_parcel else None
    _leg(p, 60, 86, 104)
    _leg(p, 220, 103, 99)
    p.poly([(43, 74), (219, 96), (219, 112), (43, 91)], "#AC663A", edge)
    p.poly([(219, 96), (298, 59), (298, 76), (219, 112)], "#834626", edge)
    p.poly([(28, 69), (115, 27), (311, 51), (222, 93)], "#F9CF92", edge)
    p.poly([(28, 69), (222, 93), (222, 102), (28, 78)], "#EEAD6B", edge)
    p.poly([(222, 93), (311, 51), (311, 60), (222, 102)], "#AC663A", edge)
    p.line(33, 71, 220, 94, "#FFE4B4", 1.7)
    p.oval(97, 59, 19, 5, "#2C615C")
    _path(p, [(95, 55), (79, 23), (109, 12)], "#274A4A", 3.5)
    p.dot(79, 23, 3.5, "#274A4A")
    p.dot(123, 24, 7, "#FFE48C")
    p.poly([(105, 9), (117, 4), (130, 9), (141, 20), (110, 33)], "#3A7975", "#214A49")
    p.poly([(118, 73), (150, 54), (224, 63), (193, 82)], "#455880", "#38435B")
    p.poly([(121, 71), (150, 54), (165, 54), (185, 61), (155, 79), (138, 73)],
           "#FFFDF5", "#97744F")
    p.poly([(155, 79), (185, 61), (202, 59), (222, 62), (191, 80), (174, 77)],
           "#FFFDF5", "#97744F")
    for dx, dy in [(0, 0), (-4, 2.5), (-8, 5), (-12, 7.5)]:
        _path(p, [(154 + dx, 57 + dy), (166 + dx, 57 + dy), (175 + dx, 60 + dy)], "#A8B6B1", 1)
        _path(p, [(190 + dx, 64 + dy), (198 + dx, 62 + dy), (211 + dx, 63 + dy)], "#A8B6B1", 1)
    p.oval(250, 54, 16, 4, "#CB965A")
    p.line(241, 40, 235, 13, "#A4502B", 3.5)
    p.line(247, 41, 251, 11, "#47659C", 4)
    p.line(253, 40, 264, 18, "#DC9632", 3.6)
    p.poly([(235, 33), (248, 36), (260, 33), (256, 53), (247, 56), (239, 53)],
           "#E9F2F4", "#48697E")
    p.line(240, 37, 242, 50, WHITE, 2.2)
    return box_point


def _bracket(p, points, color):
    _path(p, points, WHITE, 5.5)
    _path(p, points, color, 2.2)


def _relative(a, f):
    p = a.panel(215)
    setting = f["setting"]
    if setting == "tree":
        p.oval(171, 180, 141, 21, "#DFECD5")
        p.line(29, 180, 309, 180, GROUND, 1.5)
        _tree(p, 153, 178, 4.0)
        box_point = _parcel(p, 174, 151)
        _bracket(p, [(123, 119), (111, 119), (111, 180), (123, 180)], GREEN)
        _bracket(p, [(111, 149), (70, 149)], GREEN)
        _place_label(p, 44, 129, f["location"], f["hint"], GREEN, True, 57)
    elif setting == "above":
        _desk(p, False)
        _bracket(p, [(163, 36), (162, 49), (202, 55), (204, 42)], GREEN)
        _bracket(p, [(181, 45), (180, 25), (210, 25)], GREEN)
        _place_label(p, 225, 8, f["location"], f["hint"], GREEN, True, 50)
        return
    else:
        box_point = _desk(p, True)
        _bracket(p, [(99, 106), (89, 106), (89, 179), (99, 179)], GREEN)
        _bracket(p, [(89, 143), (51, 143)], GREEN)
        _place_label(p, 30, 123, f["location"], f["hint"], GREEN, True, 56)
    if "object" in f:
        x, y = box_point
        _bracket(p, [(x, y), (287, y)], BLUE)
        p.dot(x, y, 5, WHITE)
        p.dot(x, y, 3.2, BLUE)
        _place_label(p, 307, y - 19, f["object"], f["object_hint"], BLUE, True, 56)


def _round_trip(a, f):
    p = a.panel(171)
    start, end = 50, 290
    _building(p, start, 125, f["places"][0], .95)
    _building(p, end, 125, f["places"][1], .95)
    focus = f["focus"]
    out_color = GREEN if focus in {"out", "both"} else MUTED
    back_color = ORANGE if focus == "back" else (GREEN if focus == "both" else MUTED)
    p.line(94, 56, 246, 56, out_color, 3.5 if out_color == GREEN else 2, arrow=True)
    p.line(246, 100, 94, 100, back_color, 3.5 if back_color != MUTED else 2, arrow=True)
    for y, word, color in [(45, f["directions"][0], out_color), (89, f["directions"][1], back_color)]:
        _words(p, 170, y, word, 15, color)
    if f.get("repeat"):
        _path(p, [(155, 128), (157, 122), (164, 118), (173, 118), (180, 122)],
              GREEN, 2, arrow=True)
        _path(p, [(185, 130), (182, 136), (175, 140), (166, 140), (159, 136)],
              GREEN, 2, arrow=True)
    for x, word in zip((start, end), f["labels"]):
        _words(p, x, 159, word, 15)


def _journey(a, f):
    p = a.panel(175)
    path_focus = f["focus"] == "path"
    p.rect(7, 9, 326, 137, "#E8F2E0", r=15)
    p.poly([(8, 38), (76, 27), (125, 28), (178, 47), (225, 32), (332, 28),
            (332, 15), (322, 9), (17, 9), (8, 17)], SKY)
    road = [(29, 122), (67, 120), (111, 100), (145, 114), (176, 100), (211, 100)]
    for x, y, s in [(43, 99, .65), (101, 81, .54), (139, 91, .65), (170, 78, .53)]:
        _tree(p, x, y, s)
    _path(p, road, "#8B99A0", 18)
    _path(p, road, "#C1CBCD", 14)
    _path(p, road, WHITE, 2, dashed=True)
    destination = f["destination"]
    _station(p, 183, 15, destination["text"] if isinstance(destination, dict) else destination, .78)
    _path(p, road, ORANGE if path_focus else GREEN, 3.6, arrow=True)
    p.dot(29, 122, 5, GREEN)
    _person(p, 72, 90, .72, BLUE, "#253D51", walking=True)
    _place_label(p, 44, 143, f["origin"], None, MUTED, False, 80)
    destination_anchor = 230
    _words(p, destination_anchor, 163, destination, 16, BLUE if not path_focus else MUTED)
    if not path_focus:
        p.badge(destination_anchor + 20, 158, f["particle"], 15)
    else:
        _bracket(p, [(143, 113), (143, 137), (133, 137), (133, 157)], ORANGE)
        p.dot(143, 113, 3.2, ORANGE)
        _words(p, 156, 163, f["path"], 16, ORANGE)
        p.badge(178, 159, f["particle"], 15)


_RENDERERS = {
    "places_elevation": _elevation,
    "places_types": _types,
    "places_reference": _reference,
    "places_deixis": _deixis,
    "places_enclosure": _enclosure,
    "places_neighborhood": _neighborhood,
    "places_relative": _relative,
    "places_round_trip": _round_trip,
    "places_journey": _journey,
}
TEMPLATES = frozenset(_RENDERERS)


def render(a, template, fields):
    renderer = _RENDERERS.get(template)
    if renderer is None:
        return False
    renderer(a, fields)
    if fields.get("sentence") and fields.get("kind") != "response":
        a.sentence(fields["sentence"])
    return True


def _text(value, length=16):
    return isinstance(value, str) and 0 < len(value) <= length and value.strip() == value and value.isprintable()


def _word(value):
    if isinstance(value, str):
        return _text(value, 8)
    return (isinstance(value, dict) and set(value) == {"text", "ruby"}
            and _text(value["text"], 8) and _text(value["ruby"], 10))


def _list_of(value, length, validator):
    return isinstance(value, list) and len(value) == length and all(map(validator, value))


def _schema(template, f):
    # Each template declares its visual inputs and validates any conditional fields.
    if template == "places_elevation":
        setting = f.get("setting")
        result = {"setting": setting in ("mountain", "well", "escalator"),
                  "direction": f.get("direction") in (("up", "down") if setting == "mountain" else ("up",))}
        if setting == "well":
            result.update({"source": _word(f.get("source")),
                           "source_particle": f.get("source_particle") == "から",
                           "object": _word(f.get("object")),
                           "object_particle": f.get("object_particle") == "を"})
            return result
        key = "slopes" if setting == "mountain" and "slopes" in f else "labels"
        result[key] = _list_of(f.get(key), 2, _word)
        return result
    if template == "places_types":
        focus = f.get("focus")
        return {"labels": _list_of(f.get("labels"), 3, _word),
                "hints": _list_of(f.get("hints"), 3, lambda v: _text(v, 7)),
                "people": _list_of(f.get("people"), 2, lambda v: _text(v, 2)),
                "focus": type(focus) is int and 0 <= focus <= 2, "hint": _text(f.get("hint"), 20)}
    if template == "places_reference":
        result = {"kind": f.get("kind") in ("writing", "response", "model"), "source": _text(f.get("source"), 13)}
        if f.get("kind") == "response":
            result.update({"reply": _text(f.get("reply"), 6), "prompt": bool(f.get("prompt")),
                           "sentence": bool(f.get("sentence"))})
        return result
    if template == "places_deixis":
        result = {"object": f.get("object") in ("book", "place"), "speaker": _text(f.get("speaker"), 6),
                  "labels": _list_of(f.get("labels"), 3, lambda v: _text(v, 6)),
                  "hints": _list_of(f.get("hints"), 3, lambda v: _text(v, 7))}
        if "focus" in f:
            result["focus"] = type(f["focus"]) is int and 0 <= f["focus"] <= 2
        if "swap" in f:
            result["swap"] = f["swap"] is True
            result["swap_label"] = _text(f.get("swap_label"), 12)
        return result
    if template == "places_enclosure":
        result = {"setting": f.get("setting") in ("garden", "classroom", "library"),
                  "place": _word(f.get("place")), "particle": f.get("particle") in ("で", "に")}
        if "subject" in f:
            result["subject"] = _word(f["subject"])
        return result
    if template == "places_neighborhood":
        return {"labels": _list_of(f.get("labels"), 3, lambda v: _text(v, 3)),
                "focus": f.get("focus") in ("adjacent", "area"),
                "adjacent": _word(f.get("adjacent")), "area": _word(f.get("area"))}
    if template == "places_relative":
        result = {"setting": f.get("setting") in ("tree", "above", "below"),
                  "location": _word(f.get("location")), "hint": _text(f.get("hint"), 4)}
        if "object" in f and f.get("setting") != "above":
            result.update({"object": _word(f["object"]), "object_hint": _text(f.get("object_hint"), 4)})
        return result
    if template == "places_round_trip":
        result = {"focus": f.get("focus") in ("out", "back", "both"),
                  "labels": _list_of(f.get("labels"), 2, _word),
                  "directions": _list_of(f.get("directions"), 2, _word),
                  "places": _list_of(f.get("places"), 2, lambda v: v in ("office", "house", "school", "marker"))}
        if "repeat" in f:
            result["repeat"] = type(f["repeat"]) is bool
        return result
    result = {"focus": f.get("focus") in ("path", "destination"),
              "origin": _text(f.get("origin"), 5), "destination": _word(f.get("destination")),
              "particle": f.get("particle") in ("を", "に", "へ")}
    if f.get("focus") == "path":
        result["path"] = _word(f.get("path"))
    return result


def validate_fields(template, fields):
    from .lesson_art import validate_tokens

    if template not in TEMPLATES or not isinstance(fields, dict):
        raise ValueError("Invalid place diagram")
    schema = _schema(template, fields)
    unknown = fields.keys() - schema.keys() - {"sentence"}
    invalid = {key for key, valid in schema.items() if not valid}
    if template != "places_deixis" and "sentence" not in fields:
        invalid.add("sentence")
    if unknown or invalid:
        raise ValueError(f"Invalid {template} fields: {', '.join(sorted(unknown | invalid))}")
    for key in ("sentence", "prompt"):
        if key in fields:
            validate_tokens(fields[key])

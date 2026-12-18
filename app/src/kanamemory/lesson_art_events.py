"""Illustrated event, time and participant relationships in lesson diagrams."""

from math import cos, pi, sin

from .lesson_art import _DEFAULT_STYLE, _PARTICLE_STYLE, omitted_prefix_width, safe_text, validate_tokens


INK = "#193D37"
MUTED = "#58716C"
GREEN = "#096851"
BLUE = "#3158A0"
ORANGE = "#97501D"
TRACK = "#CCDCD5"
WHITE = "#FFFFFF"
PALE_GREEN = "#EAF5EF"
PALE_BLUE = "#EEF3FC"
PALE_ORANGE = "#FFF0D9"
TONES = {"green": GREEN, "blue": BLUE, "orange": ORANGE}


def _words(p, x, y, tokens, size=16, color=INK):
    """A short annotated phrase anchored to a point in an illustration."""
    tokens = [token if isinstance(token, dict) else {"text": token} for token in tokens]
    badge_size, ruby_size = size * 0.83, size * 0.56
    cells = []
    for token in tokens:
        particle = token.get("particle")
        focus = token.get("focus") and color != WHITE
        glyph_size = badge_size if particle else size
        body = p.art.measure(token["text"], glyph_size * p.scale) / p.scale
        padded = body + (glyph_size * 0.44 if focus else 0)
        reading = p.art.measure(token.get("ruby", ""), ruby_size * p.scale) / p.scale
        cells.append((token, focus, padded, max(padded, reading) + size * 0.11))
    omitted_subject = tokens and tokens[0].get("omitted_subject") is True
    omitted_particle = tokens[0].get("omitted_particle") if omitted_subject else None
    omission_width = omitted_prefix_width(size, omitted_particle) if omitted_subject else 0
    left = x - (sum(cell[-1] for cell in cells) + omission_width) / 2
    if omission_width:
        p.omitted_subject(left + omission_width / 2, y, size, omitted_particle)
        left += omission_width
    for token, focus, padded, width in cells:
        center = left + width / 2
        left += width
        if token.get("ruby"):
            p.text(center, y - size - 2, token["ruby"], ruby_size,
                   WHITE if color == WHITE else MUTED)
        if token.get("particle"):
            if focus:
                p.badge(center, y - badge_size * 0.36, token["text"], badge_size)
            else:
                ink = _PARTICLE_STYLE.get(token["text"], _DEFAULT_STYLE)[0]
                p.text(center, y, token["text"], badge_size, ink)
        elif focus:
            cx, baseline = p._point(center, y)
            font_size = size * p.scale
            p.art._badge(cx, baseline - font_size * 0.33, token["text"], padded * p.scale,
                         font_size, False, baseline=baseline, word=True)
        else:
            p.text(center, y, token["text"], size, color, True)


def _person(p, x, y, appearance):
    shirt, hair = {
        "friend": ("#497D83", "#49352E"),
        "self": ("#59639B", "#273D51"),
        "adult": ("#99774C", "#52403A"),
    }[appearance]
    skin = "#F6CCA0"
    p.oval(x, y + 15, 26, 7, "#E1EBE4")
    p.poly([(x-21, y+13), (x-18, y+2), (x-10, y-4), (x+10, y-4),
            (x+18, y+2), (x+21, y+13), (x, y+16)], shirt)
    if appearance != "friend":
        p.oval(x, y-15, 15, 17, hair)
    p.rect(x-4, y-9, 8, 9, "#E9B68C", r=2)
    p.line(x-6, y-3, x, y+4, WHITE, 1.8)
    p.line(x, y+4, x+6, y-3, WHITE, 1.8)
    p.oval(x, y-16, 13, 14, skin)
    p.dot(x-13, y-14, 2.5, skin)
    p.dot(x+13, y-14, 2.5, skin)
    p.poly([(x-14, y-14), (x-15, y-23), (x-11, y-30), (x-4, y-31),
            (x+3, y-34), (x+13, y-29), (x+15, y-22), (x+13, y-15),
            (x+5, y-22), (x-2, y-19), (x-8, y-23)], hair)
    p.dot(x-4, y-15, 1.2, INK)
    p.dot(x+4, y-15, 1.2, INK)
    p.line(x-2, y-9, x+2, y-9, hair, 1.2)


def _open_book(p, x, y):
    p.poly([(x-15, y-9), (x-7, y-11), (x, y-8), (x+7, y-11), (x+15, y-9),
            (x+15, y+8), (x+7, y+7), (x, y+10), (x-7, y+7), (x-15, y+8)],
           WHITE, GREEN)
    p.line(x, y-8, x, y+10, GREEN, 1.7)


def _parcel(p, x, y, shape):
    if shape == "photo":
        p.rect(x-20, y-15, 40, 30, "#FFF9E9", ORANGE, 3)
        p.dot(x+11, y-6, 3.7, "#E4A04C")
        p.poly([(x-16, y+10), (x-6, y-5), (x+1, y+3), (x+7, y-1),
                (x+16, y+10)], "#77A997")
        return
    cover = "#C27C3F" if shape == "book" else "#7198B4"
    p.poly([(x-9, y-13), (x+5, y-17), (x+13, y-12), (x+13, y+12),
            (x-4, y+16), (x-9, y+12)], cover, ORANGE)
    p.poly([(x-9, y-13), (x+5, y-17), (x+13, y-12), (x-4, y-9)], "#FFF5DD", ORANGE)
    p.line(x-4, y-9, x-4, y+15, ORANGE, 1.4)
    p.line(x, y-4, x+9, y-6, "#FFF5DD", 1.1)


def _opening(p, x, y, shape, opened, scale=1):
    def point(dx, dy):
        return x + dx * scale, y + dy * scale

    def line(x1, y1, x2, y2, color, weight=1.6):
        p.line(*point(x1, y1), *point(x2, y2), color, weight * scale)

    frame = "#846B51"
    if shape == "window":
        p.rect(*point(-23, -20), 46*scale, 39*scale, "#DFF0F9", frame, 2*scale)
        p.dot(*point(11, -10), 5*scale, "#F8CB77")
        p.poly([point(*xy) for xy in [(-22, 8), (-8, -4), (7, 7), (15, 3), (22, 9),
                                      (22, 18), (-22, 18)]], "#98BE9F")
        if opened:
            for side in (-1, 1):
                p.poly([point(side*dx, dy) for dx, dy in [(23, -20), (35, -24),
                                                          (35, 23), (23, 19)]],
                       "#E8F3F8", frame)
                line(side*23, 0, side*35, 0, frame)
        else:
            line(0, -20, 0, 19, frame)
            line(-23, 0, 23, 0, frame)
        line(-27, 21, 27, 21, frame)
    else:
        p.rect(*point(-22, -32), 44*scale, 64*scale, "#C9E2D8", frame, 2*scale)
        if opened:
            p.poly([point(*xy) for xy in [(-22, -32), (10, -23), (10, 23), (-22, 32)]],
                   "#C99160", frame)
            p.dot(*point(5, 0), 2*scale, ORANGE)
        else:
            p.rect(*point(-18, -28), 36*scale, 56*scale, "#C99160", frame, scale)
            p.dot(*point(12, 0), 2*scale, ORANGE)
        line(-27, 33, 27, 33, frame)


def _transfer(a, f):
    return_trip = f.get("return_trip")
    p = a.panel(238 if return_trip else 183)
    p.rect(105, 2, 130, 52, GREEN, r=12)
    verb_has_reading = any(isinstance(token, dict) and token.get("ruby") for token in f["verb"])
    _words(p, 170, 45 if verb_has_reading else 35, f["verb"], 23, WHITE)
    p.text(170, 72, f["direction"], 13, MUTED)
    p.line(79, 95, 261, 95, MUTED, 2.6, arrow=True)
    p.rect(136, 76, 67, 39, WHITE, r=7)
    _parcel(p, 154, 95, f["object"]["shape"])
    for x, participant in zip((52, 288), f["people"]):
        _person(p, x, 50, participant["appearance"])
        _words(p, x, 150, participant["name"], 19)
        if participant["particle"]:
            p.badge(x, 95, participant["particle"], 17)
        p.text(x, 172, participant["role"], 13,
               GREEN if participant["subject"] else BLUE, participant["subject"])
    p.badge(190, 95, f["object"]["particle"], 16)
    _words(p, 170, 150, f["object"]["name"], 19)
    p.text(170, 172, f["object"]["role"], 13, ORANGE)
    if return_trip:
        p.line(269, 193, 71, 193, MUTED, 1.6, dashed=True, arrow=True)
        _words(p, 144, 228, return_trip["text"], 16, MUTED)
        p.text(224, 228, return_trip["label"], 13, MUTED)
    a.sentence(f["sentence"])


def _state_change(a, f):
    p = a.panel(116)
    p.rect(15, 5, 93, 104, "#F2F6F3", r=12)
    p.rect(232, 5, 93, 104, PALE_BLUE, r=12)
    _opening(p, 61, 48, f["shape"], False, 0.94)
    _opening(p, 278, 48, f["shape"], True, 0.94)
    p.line(120, 63, 220, 63, GREEN, 3.3, arrow=True)
    if f["actor"]:
        p.poly([(145, 44), (150, 35), (160, 30), (177, 24), (188, 22),
                (191, 26), (188, 30), (173, 35), (182, 36), (183, 42),
                (178, 47), (163, 51), (156, 55)], "#F6CCA0", "#805235")
    p.text(61, 98, f["closed"], 15, MUTED)
    p.text(278, 98, f["opened"], 15, BLUE, True)
    for view in f["views"]:
        a.sentence(view["sentence"])
        a.label(view["label"])


def _groups(a, f):
    a.sentence(f["sentence"])
    p = a.panel(120)
    for i, name in enumerate(f["groups"]):
        x = 63 + i*107
        p.rect(x-47, 4, 94, 108, PALE_GREEN, r=11)
        p.text(x, 28, name, 15, INK, True)
        for j in range(f["count"]):
            item = x + (j - (f["count"]-1)/2) * 20
            p.oval(item, 62, 8, 10, "#EC9850")
            p.line(item+1, 54, item+2, 49, "#754322", 1.4)
            p.oval(item+5, 51, 4, 2, GREEN)
        _words(p, x, 105, f["quantity"], 15, GREEN)
    a.label(f["total"], 16, GREEN, True)


def _x(position):
    return 28 + 284 * position


def _end(p, x, y, color):
    p.line(x, y-8, x, y+8, color, 2.1)


def _clock(p, x, hour, minute, label):
    y = 31

    def point(angle, radius):
        return x + radius*sin(angle), y - radius*cos(angle)

    p.dot(x, y, 26, GREEN)
    p.dot(x, y, 24, PALE_GREEN)
    for tick in range(12):
        angle = pi*tick/6
        p.line(*point(angle, 18 if tick % 3 == 0 else 20), *point(angle, 22), MUTED, 1.25)
    p.line(x, y, *point(pi*minute/30, 18), BLUE, 1.8)
    p.line(x, y, *point(pi*(hour+minute/60)/6, 12), INK, 3)
    p.dot(x, y, 2.3, INK)
    p.text(x, 74, label, 13, MUTED)


def _interval(a, f):
    rows = f["tracks"]
    clocks = f.get("clocks", [])
    shift = 78 if clocks else 0
    p = a.panel(50 + 65*len(rows) + shift)
    for mark, clock in zip(f["guides"], clocks):
        _clock(p, _x(mark["at"]), clock["hour"], clock["minute"], clock["label"])
    for mark in f["guides"]:
        x = _x(mark["at"])
        for index in range(len(rows)):
            y = 57 + index*65 + shift
            p.line(x, y-23, x, y+7, ORANGE if mark["focus"] else TRACK, 1.5, dashed=True)
        _words(p, x, 27+shift, mark["text"], 15, ORANGE if mark["focus"] else MUTED)
    for index, row in enumerate(rows):
        y = 57 + index*65 + shift
        color = TONES[row["tone"]]
        start, end = map(_x, row["span"])
        p.line(28, y, 312, y, TRACK, 2.2)
        duration_weight = 4.6 if clocks else (7.5 if index == 0 else 5)
        p.line(start, y, end, y, color, duration_weight, arrow=bool(clocks))
        if row["future"]:
            p.line(end, y, 311, y, color, 3.3, dashed=True)
        if row["bounded"]:
            _end(p, start, y, color)
            if not clocks:
                _end(p, end, y, color)
        if row["text"]:
            _words(p, (start+end)/2, y+36, row["text"], 16, color)
        for event in row["events"]:
            x = _x(event["at"])
            p.dot(x, y, 6, ORANGE if event["focus"] else color)
            if event["focus"]:
                p.dot(x, y, 2.5, WHITE)
            p.text(x, y+23, event["label"], 13, ORANGE if event["focus"] else MUTED,
                   event["focus"])
    a.sentence(f["sentence"], 19)


def _interval_points(a, f):
    p = a.panel(153)
    start, end = 98, 296
    for x, label in zip((start, end), f["bounds"]):
        p.text(x, 20, label, 13, MUTED)
        p.line(x, 28, x, 135, MUTED, 1.4, dashed=True)
    _words(p, 49, 63, f["continuous"]["target"], 19, GREEN)
    _words(p, 49, 116, f["events"]["target"], 19, BLUE)
    p.line(start, 57, end, 57, GREEN, 9)
    p.line(start, 110, end, 110, TRACK, 3)
    for at in f["events"]["points"]:
        p.dot(start+(end-start)*at, 110, 6, BLUE)
    p.text(197, 83, f["continuous"]["label"], 14, GREEN, True)
    p.text(197, 138, f["events"]["label"], 14, BLUE, True)
    a.sentence(f["continuous"]["sentence"], 17)
    a.sentence(f["events"]["sentence"], 17)


def _aspect(a, f):
    p = a.panel(247)
    now = _x(f["observation"]["at"])
    p.text(38, 23, f["observation"]["past"], 13, MUTED)
    p.line(67, 18, now-35, 18, TRACK, 2, arrow=True)
    p.rect(now-27, 3, 54, 28, PALE_ORANGE, r=10)
    p.text(now, 23, f["observation"]["label"], 15, ORANGE, True)
    p.line(now+35, 18, 280, 18, TRACK, 2, arrow=True)
    p.text(310, 23, f["observation"]["future"], 13, MUTED)
    p.line(now, 33, now, 86, ORANGE, 1.7, dashed=True)
    p.line(now, 121, now, 206, ORANGE, 1.7, dashed=True)

    progress, result = f["process"], f["result"]
    start = _x(progress["at"])
    _open_book(p, 32, 59)
    _words(p, 136, 66, progress["sentence"], 19, GREEN if f["focus"] == "process" else INK)
    p.line(20, 86, 320, 86, TRACK, 2.6)
    p.line(start, 86, now, 86, GREEN, 7 if f["focus"] == "process" else 4.5)
    p.line(now+9, 86, 319, 86, GREEN, 3.1, dashed=True)
    p.dot(start, 86, 4.5, GREEN)
    p.text(start, 112, progress["start"], 13, MUTED)
    p.text(now, 113, progress["current"], 16, GREEN, f["focus"] == "process")
    p.line(20, 128, now-16, 128, TRACK, 1.1)
    p.line(now+16, 128, 320, 128, TRACK, 1.1)

    change = _x(result["at"])
    _words(p, 108, 157, result["sentence"], 19, BLUE if f["focus"] == "result" else INK)
    _opening(p, (20+change)/2, 201, "window", False, 0.51)
    _opening(p, change+38, 180, "window", True, 0.55)
    p.line(20, 222, change, 222, MUTED, 3.5)
    p.line(change, 222, change, 206, BLUE, 3)
    p.line(change, 206, now, 206, BLUE, 7 if f["focus"] == "result" else 4.5)
    p.line(now+9, 206, 319, 206, BLUE, 3.1, dashed=True)
    p.dot(change, 206, 5.5, BLUE)
    p.dot(change, 206, 2.2, WHITE)
    p.text(42, 242, result["before"], 13, MUTED)
    p.text(change+7, 241, result["change"], 13, BLUE, True)
    p.text(now, 234, result["current"], 16, BLUE, f["focus"] == "result")
    for y in (86, 206):
        p.dot(now, y, 7, ORANGE)
        p.dot(now, y, 3.4, WHITE)


_RENDERERS = {
    "event-transfer": _transfer,
    "event-change": _state_change,
    "event-groups": _groups,
    "time-tracks": _interval,
    "time-interval-points": _interval_points,
    "time-aspect-contrast": _aspect,
}
TEMPLATES = frozenset(_RENDERERS)


def render(a, template, fields):
    draw = _RENDERERS.get(template)
    if draw is None:
        return False
    draw(a, fields)
    return True


def _record(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys.split()):
        raise ValueError(f"expected event fields {keys}")
    return value


def _list(value, minimum, maximum):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise ValueError(f"expected {minimum} to {maximum} event items")
    return value


def _text(value, limit=20):
    if (not safe_text(value) or not value.strip() or len(value) > limit or
            any(char in value for char in "\n\r\t")):
        raise ValueError("invalid event label")


def _choice(value, options):
    if value not in options:
        raise ValueError("invalid event choice")


def _flag(value):
    if type(value) is not bool:
        raise ValueError("invalid event flag")


def _at(value, low=0.0, high=1.0):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError("invalid event position")
    return value


def _short_phrase(tokens, limit, *, empty=False):
    if empty and tokens == []:
        return
    validate_tokens(tokens)
    count = sum(len(t if isinstance(t, str) else t["text"]) for t in tokens)
    if not 1 <= count <= limit:
        raise ValueError("event annotation is too wide")


def _verify_transfer(f):
    optional = " return_trip" if "return_trip" in f else ""
    _record(f, "people object verb direction sentence" + optional)
    for person in _list(f["people"], 2, 2):
        _record(person, "appearance name particle role subject")
        _choice(person["appearance"], ("friend", "self", "adult"))
        _short_phrase(person["name"], 4)
        _choice(person["particle"], ("", "が", "は", "に", "から"))
        _text(person["role"], 5)
        _flag(person["subject"])
    if sum(person["subject"] for person in f["people"]) > 1:
        raise ValueError("a transfer can mark only one subject")
    thing = _record(f["object"], "shape name particle role")
    _choice(thing["shape"], ("book", "dictionary", "photo"))
    _short_phrase(thing["name"], 4)
    _choice(thing["particle"], ("を",))
    _text(thing["role"], 6)
    _short_phrase(f["verb"], 5)
    _text(f["direction"], 10)
    validate_tokens(f["sentence"])
    if optional:
        trip = _record(f["return_trip"], "text label")
        _short_phrase(trip["text"], 7)
        _text(trip["label"], 6)


def _verify_change(f):
    _record(f, "shape actor closed opened views")
    _choice(f["shape"], ("door", "window"))
    _flag(f["actor"])
    for label in (f["closed"], f["opened"]):
        _text(label, 5)
    for view in _list(f["views"], 1, 2):
        _record(view, "sentence label")
        validate_tokens(view["sentence"])
        _text(view["label"])


def _verify_groups(f):
    _record(f, "sentence groups count quantity total")
    validate_tokens(f["sentence"])
    for name in _list(f["groups"], 3, 3):
        _text(name, 5)
    if type(f["count"]) is not int or not 1 <= f["count"] <= 4:
        raise ValueError("invalid group size")
    _short_phrase(f["quantity"], 4)
    _text(f["total"])


def _verify_interval(f):
    optional = " clocks" if "clocks" in f else ""
    _record(f, "tracks guides sentence" + optional)
    for guide in _list(f["guides"], 0, 2):
        _record(guide, "at text focus")
        _at(guide["at"], 0.07, 0.93)
        _short_phrase(guide["text"], 5, empty=True)
        _flag(guide["focus"])
    for row in _list(f["tracks"], 1, 2):
        _record(row, "tone span text bounded future events")
        _choice(row["tone"], tuple(TONES))
        _short_phrase(row["text"], 12, empty=True)
        _flag(row["bounded"])
        _flag(row["future"])
        start, end = _list(row["span"], 2, 2)
        _at(start, 0.0, 0.99)
        _at(end, start+0.01, 1.0)
        if row["future"] and (row["bounded"] or end >= 0.95):
            raise ValueError("an unknown continuation must follow an open interval")
        for event in _list(row["events"], 0, 2):
            _record(event, "at label focus")
            _at(event["at"], start, end)
            _text(event["label"], 7)
            _flag(event["focus"])
    validate_tokens(f["sentence"])
    if optional:
        _verify_interval_clocks(f)


def _verify_interval_clocks(f):
    guides = [guide["at"] for guide in f["guides"]]
    tracks = f["tracks"]
    if len(tracks) != 1 or not tracks[0]["bounded"] or guides != tracks[0]["span"]:
        raise ValueError("time range clocks must align with both ends of one bounded interval")
    times = []
    for clock in _list(f["clocks"], 2, 2):
        _record(clock, "hour minute label")
        hour, minute = clock["hour"], clock["minute"]
        if type(hour) is not int or not 0 <= hour < 24 or type(minute) is not int or not 0 <= minute < 60:
            raise ValueError("invalid clock time")
        _text(clock["label"], 5)
        times.append((hour, minute))
    if times[0] >= times[1]:
        raise ValueError("time range clocks must be in same-day chronological order")


def _verify_interval_points(f):
    _record(f, "bounds continuous events")
    for label in _list(f["bounds"], 2, 2):
        _text(label, 5)
    continuous = _record(f["continuous"], "target label sentence")
    events = _record(f["events"], "target label sentence points")
    for row in (continuous, events):
        _short_phrase(row["target"], 3)
        _text(row["label"], 12)
        validate_tokens(row["sentence"])
    previous = 0.04
    for point in _list(events["points"], 1, 4):
        previous = _at(point, previous+0.07, 0.94)


def _verify_aspect(f):
    _record(f, "observation process result focus")
    _choice(f["focus"], ("process", "result"))
    observation = _record(f["observation"], "at past label future")
    now = _at(observation["at"], 0.64, 0.74)
    for name in ("past", "label", "future"):
        _text(observation[name], 3)
    progress = _record(f["process"], "at sentence start current")
    result = _record(f["result"], "at sentence before change current")
    for track in (progress, result):
        _at(track["at"], 0.22, now-0.27)
        _short_phrase(track["sentence"], 9)
        _text(track["current"], 4)
    _text(progress["start"], 5)
    _text(result["before"], 3)
    _text(result["change"], 6)


_VALIDATORS = {
    "event-transfer": _verify_transfer,
    "event-change": _verify_change,
    "event-groups": _verify_groups,
    "time-tracks": _verify_interval,
    "time-interval-points": _verify_interval_points,
    "time-aspect-contrast": _verify_aspect,
}


def validate_fields(template, fields):
    if not isinstance(template, str) or template not in TEMPLATES:
        raise ValueError("unknown event diagram template")
    if not isinstance(fields, dict):
        raise ValueError("event diagram fields must be an object")
    _VALIDATORS[template](fields)

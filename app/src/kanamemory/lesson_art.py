"""Drawing and text primitives for curated lesson illustrations."""
from dataclasses import dataclass, replace
import math
import re

from .lesson_diagram_scene import BLUE, INK, MUTED, estimated_width

_PANEL_WIDTH = 340
_MIN_TOKEN_SCALE = .8
OMITTED_SUBJECT_WIDTH = .72
_OMITTED_PARTICLE_SIZE = .45
_OMITTED_PARTICLE_GAP = .14
_OMITTED_PARTICLES = ('は', 'が')
_HUES = (
    ('#05634f', '#dbf3e9'), ('#234fa1', '#e0ebff'), ('#95400e', '#ffead6'),
    ('#723d95', '#f2e6fa'), ('#953650', '#fbe4eb'), ('#795413', '#fff1c9'),
    ('#08677a', '#d9f3f7'), ('#4a538c', '#e8eaff'), ('#42621e', '#e8f3d7'),
    ('#824536', '#f9e8df'), ('#365667', '#e2edf3'), ('#983274', '#fae4f1'),
)
_PARTICLES = (
    'が に を の は で へ と も から まで より',
    'こそ だけ ずつ ながら しか ほど ばかり さえ くらい など や か',
    'よ ね な わ ぞ ぜ さ かな っけ もの とも かしら',
    'けど けれど ので のに ても でも つつ し ば って たり だり',
    'て だの なり とか なあ ぐらい きり なんか なんて ばっかり けれども やら',
    'について に対して にとって によって に関して として を通して において に限り をめぐって によると にかけて',
)
_CUTS = (
    (.15, .15, .15, .15), (.43, .43, .43, .43),
    (.15, .43, .15, .43), (.43, .15, .43, .15),
    (.43, .43, .15, .15), (.15, .15, .43, .43),
)
_CUT_OFFSETS = (0, 1, 2, 3, 4, 5, 1, 4, 3, 2, 5, 0)
_PARTICLE_STYLE = {
    particle: (*_HUES[column], _CUTS[(row + _CUT_OFFSETS[column]) % len(_CUTS)])
    for row, group in enumerate(_PARTICLES)
    for column, particle in enumerate(group.split())
}
_DEFAULT_STYLE = (*_HUES[10], _CUTS[0])
_WORD_FOCUS_STYLE = (BLUE, '#E7F2FA', _CUTS[0])
_CLOSING = '。、，．！？：；％!?」』）】〕〉》”’….,;:%)]}'
_HEX_COLOR = re.compile(r'#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})\Z')
_UNSAFE_XML = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')


def safe_text(value):
    return isinstance(value, str) and not _UNSAFE_XML.search(value)


def omitted_prefix_width(size, particle=None):
    return size*(OMITTED_SUBJECT_WIDTH + (_OMITTED_PARTICLE_SIZE + _OMITTED_PARTICLE_GAP if particle else 0))


def validate_tokens(value):
    """Accept bounded single-line tokens with ruby, emphasis, and a sentence marker."""
    if not isinstance(value, list) or not 1 <= len(value) <= 64:
        raise ValueError('Illustration sentence needs a bounded sequence of tokens')
    for index, token in enumerate(value):
        if isinstance(token, str):
            token = {'text': token}
        if not isinstance(token, dict) or token.keys() - {
            'text', 'ruby', 'particle', 'focus', 'omitted_subject', 'omitted_particle',
        }:
            raise ValueError('Unknown illustration sentence token')
        if 'omitted_subject' in token and (index != 0 or type(token['omitted_subject']) is not bool):
            raise ValueError('The omission marker must be a boolean on the first token')
        if 'omitted_particle' in token and (index != 0 or token.get('omitted_subject') is not True or
                                             token['omitted_particle'] not in _OMITTED_PARTICLES):
            raise ValueError('An omitted particle must be は or が on a marked first token')
        for key in ('text', 'ruby'):
            if key == 'ruby' and key not in token:
                continue
            content = token.get(key)
            if (not safe_text(content) or not 1 <= len(content) <= 120 or
                    '\n' in content or '\r' in content or '\t' in content):
                raise ValueError('Illustration tokens need short single-line text')
            if (key == 'ruby' or token.get('particle') or token.get('omitted_subject')) and not content.strip():
                raise ValueError('Illustration ruby, particle text, and the marked first word must be visible')
        if any(key in token and type(token[key]) is not bool for key in ('particle', 'focus')):
            raise ValueError('Illustration token emphasis must be boolean')


def _color(value):
    if not isinstance(value, str) or not _HEX_COLOR.fullmatch(value):
        raise ValueError('Illustration colors must be hexadecimal')
    return '#' + ''.join(c * 2 for c in value[1:]) if len(value) == 4 else value


def _clamp(value, low, high):
    if not math.isfinite(value):
        raise ValueError('Illustration coordinates must be finite')
    return max(low, min(high, value))


@dataclass
class _Cell:
    text: str
    ruby: str
    particle: bool
    focus: bool
    size: float
    ruby_size: float
    width: float
    badge_width: float
    omitted_subject: bool
    omitted_particle: str | None


class Art:
    def __init__(self, scene):
        self.scene = scene
        self.y = 8
        self.w = scene.width
        self.fs = scene.size
        self._measure = scene.measure or estimated_width
        self.has_omitted_subject = False

    def measure(self, text, size):
        # WinForms text measurement requires at least one character.
        return self._measure(text, size) if text else 0

    def panel(self, height):
        if not math.isfinite(height) or not 0 < height <= 1200:
            raise ValueError('Illustration panel height outside range')
        panel = Panel(self, self.y, height)
        self.y += height * panel.scale
        return panel

    def _text(self, x, baseline, text, size, color, bold, family='sans-serif'):
        if not safe_text(text) or '\n' in text or '\r' in text:
            raise ValueError('Illustration drawing needs single-line text')
        if not text:
            return
        width = self.measure(text, size)
        self.scene.elements.append(dict(kind='text', text=text, x=x-width/2, y=baseline-size,
                                        baseline_y=baseline, width=width, size=size,
                                        color=_color(color), bold=bold, family=family))

    def _omission_mark(self, x, baseline, size, particle=None):
        self.has_omitted_subject = True
        y = baseline-size*.35
        radius = size*.21
        if particle:
            x -= size*_OMITTED_PARTICLE_GAP/2
        center = x-size*_OMITTED_PARTICLE_SIZE/2 if particle else x
        color = '#657B75'
        self.scene.ellipse(center, y, radius, radius, '#00000000', color)
        self.scene.line(center-size*.18, y+size*.22, center+size*.18, y-size*.22, color, max(1, size*.052))
        if particle:
            self._text(x+size*OMITTED_SUBJECT_WIDTH/2, y+size*.16, particle,
                       size*_OMITTED_PARTICLE_SIZE, color, False)

    def _badge(self, x, y, text, width, size, strong, family='sans-serif', baseline=None, *, word=False):
        ink, fill, cuts = _WORD_FOCUS_STYLE if word else _PARTICLE_STYLE.get(text, _DEFAULT_STYLE)
        height = size * (1.32 if baseline is not None else 1.22)
        left, top = x-width/2, y-height/2
        if cuts.count(cuts[0]) == 4:
            self.scene.rect(left, top, width, height, ink if strong else fill, None,
                            radius=min(height*cuts[0], width/2))
        else:
            # One closed polygon supplies the same asymmetric corners to each renderer.
            points = []
            for index, (cx, cy) in enumerate(((left, top), (left+width, top),
                                               (left+width, top+height), (left, top+height))):
                radius = min(height*cuts[index], width/2)
                cx += radius if index in (0, 3) else -radius
                cy += radius if index in (0, 1) else -radius
                for step in range(5):
                    angle = math.pi * (1 + index/2 + step/8)
                    points.append((cx+radius*math.cos(angle), cy+radius*math.sin(angle)))
            self.scene.polygon(points, ink if strong else fill)
        if not strong:
            weight = max(1, size*.085)
            length = max(0, width-size*.46)
            if word:
                length = min(length, size*1.5)
            self.scene.rect(x-length/2, top+height-weight, length, weight,
                            ink, None, radius=weight/2)
        self._text(x, y+size*.36 if baseline is None else baseline, text, size,
                   '#FFFFFF' if strong else ink, True, family)

    def label(self, text, size=14, color=MUTED, bold=False):
        if not safe_text(text):
            raise ValueError('Invalid illustration label')
        text = text.replace('\r\n', '\n').replace('\r', '\n')
        size *= self.fs/14
        for paragraph in text.split('\n'):
            for line in self._wrap_text(paragraph, self.w-24, size, balance=True):
                self._text(self.w/2, self.y+size, line, size, color, bold)
                self.y += size*1.45
        self.y += 5

    def node(self, node, *, focus=False, size=17):
        start = self.y
        if node.get('ruby'):
            self.label(node['ruby'], size=size*.57)
        self.label(node['text'], size=size, color=BLUE if focus else INK, bold=True)
        if node.get('detail'):
            self.label(node['detail'], size=13)
        return self.y-start

    def sentence(self, tokens, size=20):
        validate_tokens(tokens)
        size *= self.fs/14
        available = self.w-24
        groups = []
        for token in tokens:
            if isinstance(token, str):
                token = {'text': token}
            text, ruby = token['text'], token.get('ruby', '')
            particle, focus = token.get('particle', False), token.get('focus', False)
            omitted_subject = token.get('omitted_subject', False)
            omitted_particle = token.get('omitted_particle')
            leading = omitted_prefix_width(size, omitted_particle) if omitted_subject else 0
            ruby_size = size*.52
            pad = size*.05
            badge_pad = size*.2 if focus else 0
            padding = 2*(pad+badge_pad)
            keep_word = ((focus or omitted_subject) and
                         (self.measure(text, size)+padding+leading)*_MIN_TOKEN_SCALE <= available)
            texts = ([text] if ruby or particle or keep_word else
                     self._wrap_text(text, available-padding, size, first_width=available-padding-leading))
            for part in texts:
                text_width = self.measure(part, size)
                badge_width = text_width+2*badge_pad if focus else 0
                width = max(text_width+2*badge_pad, self.measure(ruby, ruby_size))+2*pad+leading
                # Keep an intact annotated or focused token within the row.
                factor = min(1, available/width)
                cell = _Cell(part, ruby, particle, focus, size*factor, ruby_size*factor,
                             width*factor, badge_width*factor, omitted_subject, omitted_particle)
                self._append_cell(groups, cell, available, size)
                omitted_subject = False
                omitted_particle = None
                leading = 0

        row, row_width = [], 0
        for group in groups:
            width = sum(cell.width for cell in group)
            if row and row_width+width > available:
                self._sentence_row(row, row_width, size)
                row, row_width = [], 0
            row.extend(group)
            row_width += width
        if row:
            self._sentence_row(row, row_width, size)
        self.y += 6

    def _wrap_text(self, text, width, size, *, balance=False, first_width=None):
        limit = width if first_width is None else first_width
        if self.measure(text, size) <= limit:
            return [text]
        atoms = []
        for char in text:
            if atoms and (char in _CLOSING or char.isspace()):
                atoms[-1] += char
            else:
                atoms.append(char)
        rows, row, line = [], [], ''
        for atom in atoms:
            if line and self.measure(line+atom, size) > limit:
                rows.append(row)
                row = []
                line = ''
                limit = width
            row.append(atom)
            line += atom
        rows.append(row)
        if balance and len(rows) > 1 and self.measure(line, size) < min(width*.33, size*4):
            previous = rows[-2]
            target = self.measure(''.join(previous)+line, size)*.4
            while len(previous) > 1 and self.measure(line, size) < target:
                candidate = previous[-1]+line
                if self.measure(candidate, size) > width:
                    break
                row.insert(0, previous.pop())
                line = candidate
        return [''.join(row) for row in rows]

    @staticmethod
    def _append_cell(groups, cell, available, size):
        first = cell.text.lstrip()[:1]
        closes = bool(first) and first in _CLOSING
        if groups and (cell.particle or closes):
            previous = groups[-1]
            width = sum(member.width for member in previous)+cell.width
            if width <= available:
                previous.append(cell)
                return
            pair_width = previous[-1].width+cell.width
            if len(previous) > 1 and pair_width <= available:
                groups.append([previous.pop(), cell])
                return
            if not closes:
                # Preserve the particle pair only when both fitted labels can
                # retain most of the requested sentence size.
                width = pair_width
                if min(previous[-1].size, cell.size)*available/width < size*_MIN_TOKEN_SCALE:
                    groups.append([cell])
                    return
                if len(previous) > 1:
                    previous = [previous.pop()]
                    groups.append(previous)
            factor = available/width
            groups[-1] = [replace(member, width=member.width*factor,
                                  size=member.size*factor, ruby_size=member.ruby_size*factor,
                                  badge_width=member.badge_width*factor)
                          for member in [*previous, cell]]
            return
        groups.append([cell])

    def _sentence_row(self, row, width, size):
        baseline = self.y+size*(1.74 if any(cell.ruby for cell in row) else 1.05)
        left = (self.w-width)/2
        for cell in row:
            leading = omitted_prefix_width(cell.size, cell.omitted_particle) if cell.omitted_subject else 0
            if cell.omitted_subject:
                self._omission_mark(left+leading/2, baseline, cell.size, cell.omitted_particle)
            x = left+(cell.width+leading)/2
            if cell.ruby:
                self._text(x, baseline-size*1.15, cell.ruby, cell.ruby_size, MUTED, False)
            if cell.focus:
                self._badge(x, baseline-cell.size*.33, cell.text, cell.badge_width,
                            cell.size, False, 'serif', baseline, word=not cell.particle)
            else:
                ink = _PARTICLE_STYLE.get(cell.text, _DEFAULT_STYLE)[0] if cell.particle else INK
                self._text(x, baseline, cell.text, cell.size, ink, False, 'serif')
            left += cell.width
        self.y = baseline + size*.35 + 7


class Panel:
    def __init__(self, art, top, height):
        self.art = art
        self.scene = art.scene
        self.top = top
        self.height = height
        self.scale = art.w / _PANEL_WIDTH

    def _point(self, x, y, inset=0):
        scale = self.scale
        return (_clamp(x, inset, _PANEL_WIDTH-inset)*scale,
                self.top+_clamp(y, inset, self.height-inset)*scale)

    def rect(self, x, y, w, h, fill, stroke=None, r=0):
        inset = min(.75/self.scale, self.height/2) if stroke else 0
        left, top = self._point(x, y, inset)
        right, bottom = self._point(x+w, y+h, inset)
        return self.scene.rect(left, top, max(0, right-left), max(0, bottom-top),
                               _color(fill), _color(stroke) if stroke else None, radius=r*self.scale)

    def dot(self, x, y, r, fill):
        return self.oval(x, y, r, r, fill)

    def oval(self, x, y, rx, ry, fill):
        cx, cy = self._point(x, y)
        bottom = self.top+self.height*self.scale
        return self.scene.ellipse(cx, cy, _clamp(rx*self.scale, 0, min(cx, self.art.w-cx)),
                                  _clamp(ry*self.scale, 0, min(cy-self.top, bottom-cy)), _color(fill))

    def line(self, x1, y1, x2, y2, color='#096851', weight=2, dashed=False, arrow=False):
        inset = min(weight/2+(8 if arrow else 0), self.height/2, _PANEL_WIDTH/2)
        start, end = self._point(x1, y1, inset), self._point(x2, y2, inset)
        self.scene.line(*start, *end, _color(color), weight*self.scale, dashed, arrow,
                        arrow_size=min(8, inset)*self.scale)

    def poly(self, points, fill, stroke=None):
        if not 3 <= len(points) <= 96:
            raise ValueError('Illustration polygon needs a bounded sequence of points')
        inset = min(2/self.scale, self.height/2) if stroke else 0
        return self.scene.polygon([self._point(x, y, inset) for x, y in points],
                                  _color(fill), _color(stroke) if stroke else None)

    def text(self, x, y, text, size=15, color=INK, bold=False, *, max_width=None, family='sans-serif'):
        x, baseline = self._point(x, y)
        # Diagram coordinates reserve space for artwork labels and ruby together.
        size = min(size, self.height/1.25)*self.scale
        width = self.art.measure(text, size)
        limit = self.art.w-8 if max_width is None else min(self.art.w-8, max_width*self.scale)
        if width > limit:
            size *= limit/width
            width = limit
        x = _clamp(x, 4+width/2, self.art.w-4-width/2)
        baseline = _clamp(baseline, self.top+size, self.top+self.height*self.scale-size*.25)
        self.art._text(x, baseline, text, size, color, bold, family)

    def word(self, x, baseline, word, size=16, color=INK, bold=False, *, max_width=None):
        if isinstance(word, str):
            word = {'text': word}
        if ruby := word.get('ruby'):
            self.text(x, baseline-size-1, ruby, size*.57, MUTED, max_width=max_width)
        self.text(x, baseline, word['text'], size, color, bold, max_width=max_width, family='serif')

    def _card_lines(self, width, node):
        limit = max(1, width-16)*self.scale
        font_scale = min(1.28, self.art.fs/14)
        lines = []
        for key, size, line_height in (('ruby', 10, 13), ('text', 17, 23), ('detail', 13, 18)):
            if value := node.get(key):
                size *= font_scale
                line_height *= font_scale
                for paragraph in value.split('\n'):
                    for line in self.art._wrap_text(paragraph, limit, size*self.scale, balance=True):
                        lines.append((key, size, line_height, line))
        return lines

    def card_height(self, width, node):
        return 14+sum(line[2] for line in self._card_lines(width, node))

    def card(self, x, y, width, node, *, focus=False):
        """Draw a card centered on x with top y, in panel units."""
        lines = self._card_lines(width, node)
        height = 14+sum(line[2] for line in lines)
        element = self.rect(x-width/2, y, width, height, '#ECF6FD' if focus else '#F1F6F3', r=9)
        if (index := self.scene.node_indices.get(id(node))) is not None:
            element['node_index'] = index
        y += 6
        for key, size, line_height, line in lines:
            title = key == 'text'
            self.text(x, y+size, line, size, (BLUE if focus else INK) if title else MUTED, title,
                      max_width=width-16, family='serif' if title and node.get('text_role') == 'study' else 'sans-serif')
            y += line_height
        return height

    def omitted_subject(self, x, baseline, size, particle=None):
        """Draw the marker, centered on a slot of omitted_prefix_width local units."""
        x, baseline = self._point(x, baseline)
        size = min(size, self.height/1.25)*self.scale
        margin = omitted_prefix_width(size, particle)/2
        x = _clamp(x, margin, self.art.w-margin)
        baseline = _clamp(baseline, self.top+size, self.top+self.height*self.scale-size*.25)
        self.art._omission_mark(x, baseline, size, particle)

    def badge(self, x, y, particle, size=18, strong=True):
        x, y = self._point(x, y)
        size = min(size, self.height/1.22)*self.scale
        width = self.art.measure(particle, size)+size*.44
        limit = self.art.w-8
        if width > limit:
            size *= limit/width
            width = limit
        x = _clamp(x, 4+width/2, self.art.w-4-width/2)
        y = _clamp(y, self.top+size*.61, self.top+self.height*self.scale-size*.61)
        self.art._badge(x, y, particle, width, size, strong)

"""Static vector lessons drawn natively, sharing geometry with SVG exports."""
from copy import deepcopy
import re

from .lesson_diagram_scene import build_scene
from .lesson_diagrams import accessible_description, diagram_illustration


def lesson_canvas(diagram):
    import toga
    from toga.fonts import BOLD, NORMAL
    from toga.platform import current_platform
    from toga.style import Pack
    from toga.widgets.canvas import ClosePath, Ellipse, Fill, FillText, LineTo, MoveTo, Rect, RoundRect, Stroke
    from .text_layout import font_scale

    def redraw(widget, width, height=None, **kwargs):
        if width <= 0:
            return
        scale = font_scale()
        key = (round(width, 1), scale)
        if getattr(widget, '_diagram_geometry', None) == key:
            return
        widget._diagram_geometry = key
        fonts = {}

        def font(size, bold=False, family='sans-serif'):
            key = (size, bold, family)
            if key not in fonts:
                # Canvas coordinates are DIP; Toga font sizes are points and
                # Android already applies SP accessibility scaling internally.
                points = size * .75 / (scale if current_platform == 'android' else 1)
                fonts[key] = toga.Font(family=family, size=points, weight=BOLD if bold else NORMAL)
            return fonts[key]

        def measure(value, size):
            # Bold serif is the conservative choice for either content role.
            return max(widget.measure_text(value, font(size, True, family))[0]
                       for family in ('sans-serif', 'serif'))

        scene = build_scene(diagram, width=width, font_scale=scale, measure=measure)
        actions = []
        for element in scene['elements']:
            kind = element['kind']
            if kind == 'line':
                action = Stroke(stroke_style=element['color'], line_width=element['weight'],
                                line_dash=[5,4] if element['dashed'] else None)
                action.drawing_actions.extend([MoveTo(element['x1'], element['y1']), LineTo(element['x2'], element['y2'])])
                actions.append(action)
            elif kind in {'rect', 'ellipse', 'polygon'}:
                if kind == 'rect':
                    box = (element['x'], element['y'], element['w'], element['h'])
                    radius = element.get('radius', 0)
                    shapes = [RoundRect(*box, radius) if radius else Rect(*box)]
                elif kind == 'ellipse':
                    shapes = [Ellipse(element['x'], element['y'], element['rx'], element['ry'])]
                else:
                    first, *rest = element['points']
                    shapes = [MoveTo(*first), *(LineTo(*point) for point in rest), ClosePath()]
                filled = Fill(fill_style=element['fill'])
                filled.drawing_actions.extend(shapes)
                actions.append(filled)
                if stroke := element.get('stroke'):
                    border = Stroke(stroke_style=stroke, line_width=1.5,
                                    line_dash=[5,4] if element.get('dashed') else None)
                    border.drawing_actions.extend(shapes)
                    actions.append(border)
            elif kind == 'text':
                filled = Fill(fill_style=element['color'])
                baseline = element.get('baseline_y', element['y']+element['size'])
                filled.drawing_actions.append(FillText(element['text'], element['x'], baseline,
                    font=font(element['size'], element['bold'], element['family'])))
                actions.append(filled)
        widget.root_state.drawing_actions[:] = actions
        widget._diagram_scene = scene
        if current_platform == 'android':
            widget._impl.native.setContentDescription(scene['description'])
        widget._feedback_fragment = {'kind':'lesson_diagram', 'diagram':deepcopy(diagram),
                                     'width':width, 'font_scale':scale}
        if widget.style.height != scene['height']:
            widget.style.height = scene['height']
        widget.redraw()

    canvas = toga.Canvas(on_resize=redraw, style=Pack(height=240, margin_bottom=8))
    canvas._lesson_vector = True
    initial_width = 320
    if current_platform == 'android':
        canvas._impl.native.setImportantForAccessibility(1)
        from org.beeware.android import MainActivity

        # Projected native pages can consume the scene before Toga lays out
        # its canvas. Reserve the host and card insets on narrow displays.
        config = MainActivity.singletonThis.getResources().getConfiguration()
        initial_width = max(220, min(initial_width, int(config.screenWidthDp)-60))
    redraw(canvas, initial_width)
    return canvas


def diagram_widget(u, diagram, *, speak=None):
    if diagram['kind'] == 'pitch' and diagram_illustration(diagram) is None:
        from .pitch_practice_ui import diagram_data, pitch_diagram, validate_pitch_data
        try:
            pitch = diagram_data(diagram)
            validate_pitch_data(**{key: value for key, value in pitch.items() if key != 'label'})
        except ValueError:
            # Private/older teaching may still use ordinal placeholders. Keep
            # its own explanation readable without fabricating a kana example.
            result = u.col(u.label(accessible_description(diagram), size=14),
                           padding=8, margin_bottom=10, background_color=u.WHITE)
            result._pitch_legacy_description = True
        else:
            result = None
            if 'illustration' in diagram:
                result = pitch_diagram(u, **pitch, show_counts=True)
                if diagram.get('caption'):
                    result.add(u.label(diagram['caption'], size=14, color=u.MUTED))
        if result is not None:
            result._lesson_vector = True
            result._feedback_fragment = {'kind':'lesson_diagram', 'diagram':deepcopy(diagram)}
            return result
    canvas = lesson_canvas(diagram)
    label = u.label(diagram['label'], size=12, bold=True, color=u.MUTED, margin_bottom=5,
                    flex=1 if speak else 0)
    text = ''.join(node['text'] for node in diagram['nodes'])
    if speak and diagram['kind'] in {'beats', 'pitch'} and re.fullmatch(r'[ぁ-ゖァ-ヺー]+', text):
        speaker = u.speaker_button(lambda w, value=text: speak(value))
        speaker._example_audio_text = text
        label = u.row(label, speaker)
    result = u.col(label,
                   canvas, padding=8, margin_bottom=10, background_color=u.WHITE)
    result._feedback_fragment = {'kind':'lesson_diagram', 'diagram':deepcopy(diagram)}
    return result

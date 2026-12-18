"""Contract for the non-executable word illustrations used by the lesson page."""

from copy import deepcopy
from itertools import combinations
from types import SimpleNamespace

import pytest

from kanamemory.lesson_diagram_scene import build_scene
from kanamemory.lesson_diagrams import accessible_description, validate_diagram
from kanamemory.native_answer_ui import _vector


SCENES = (
    'hot_day', 'hot_tea', 'thick', 'cold_day', 'cold_water', 'cool', 'wear', 'shoes',
    'remove', 'queue', 'arrange', 'corner', 'turn', 'cross', 'deposit', 'catch',
    'delay', 'late', 'enough', 'excess', 'remain',
)


def sample(scene):
    return {
        'kind': 'contrast', 'label': 'Example', 'nodes': [{'text': 'A'}, {'text': 'B'}],
        'illustration': {
            'template': 'word-scene', 'description': 'Illustration for ' + scene,
            'fields': {
                'scene': scene,
                'sentence': [
                    {'text': '例', 'ruby': 'れい', 'omitted_subject': True, 'omitted_particle': 'は'},
                    {'text': 'を', 'particle': True}, {'text': '示す', 'ruby': 'しめす', 'focus': True}, '。',
                ],
            },
        },
    }


@pytest.mark.parametrize('width,scale', [(230, 1.5), (320, 1)])
def test_all_word_scenes_reach_native_lesson_with_example_and_no_clipped_labels(width, scale):
    panels = set()
    for key in SCENES:
        diagram = sample(key)
        original = deepcopy(diagram)
        validate_diagram(diagram, strict_illustration=True)
        scene = build_scene(diagram, width, scale)
        assert diagram == original
        assert scene['description'] == accessible_description(diagram)
        assert '省略' in scene['description']
        part = _vector(SimpleNamespace(_diagram_scene=scene))
        assert part['elements'] == scene['elements']
        panels.add(repr(scene['elements']))
        words = [e for e in scene['elements'] if e['kind'] == 'text']
        assert {'例', 'れい', 'を', '示す', 'しめす', '。'} <= {e['text'] for e in words}
        for e in words:
            assert 0 <= e['x'] <= e['x'] + e['width'] <= width + .01, key
            assert 0 <= e['y'] <= e['y'] + e['size'] <= scene['height'] + .01, key
        for a, b in combinations(words, 2):
            dx = min(a['x']+a['width'], b['x']+b['width']) - max(a['x'], b['x'])
            dy = min(a['y']+a['size'], b['y']+b['size']) - max(a['y'], b['y'])
            assert min(dx, dy) < 1.6, (key, a['text'], b['text'])
    assert len(panels) == len(SCENES)


@pytest.mark.parametrize('invalid', [
    {'scene': 'not-a-scene'}, {'scene': []}, {'sentence': []},
    {'sentence': [{'text': '例', 'omitted_particle': 'を'}]}, {'script': 'unexpected'},
])
def test_invalid_word_art_is_rejected_and_falls_back_to_plain_nodes(invalid):
    diagram = sample('queue')
    diagram['illustration']['fields'].update(invalid)
    with pytest.raises(ValueError):
        validate_diagram(diagram, strict_illustration=True)
    scene = build_scene(diagram)
    assert scene['description'] == 'Example。A。B'
    assert {e['text'] for e in scene['elements'] if e['kind'] == 'text'} == {'A', 'B'}

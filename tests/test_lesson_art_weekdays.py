"""The seven lights are an optional supplement, never a change to a question."""
from copy import deepcopy
from itertools import combinations
from types import SimpleNamespace

import pytest

from kanamemory import lesson_diagram_ui, structured_lesson_ui
from kanamemory.lesson_art_weekdays import story_for
from kanamemory.lesson_diagram_scene import build_scene
from kanamemory.native_answer_ui import _vector
from support.fake_ui import View


def story(title='月曜'):
    return {'targets': {'word:test': title}, 'diagrams': [
        {'kind': 'flow', 'label': scene, 'caption': 'illustration',
         'nodes': [{'text': 'A'}, {'text': 'B'}],
         'illustration': {'template': 'seven-lights', 'fields': {'scene': scene}, 'description': scene}}
        for scene in ('history', 'calendar', 'hours')]}


def word(title='月曜'):
    return {'id': 'word:test', 'family': 'word', 'title': title}


@pytest.mark.parametrize('width,scale', [(220, 2), (320, 1), (420, 1.5)])
def test_weekday_vector_layout_and_day_cycle(width, scale):
    data = story()
    before = deepcopy(data)
    title, diagrams = story_for(data, word())
    assert data == before and '月亮' in title
    assert diagrams[1]['illustration']['fields']['day'] == '月'
    for diagram in diagrams:
        scene = build_scene(diagram, width, scale)
        assert scene['description'].startswith(diagram['label'])
        assert _vector(SimpleNamespace(_diagram_scene=scene))['elements'] == scene['elements']
        labels = [e for e in scene['elements'] if e['kind'] == 'text']
        for label in labels:
            assert 0 <= label['x'] <= label['x'] + label['width'] <= width + .01
            assert 0 <= label['y'] <= label['y'] + label['size'] <= scene['height'] + .01
        for a, b in combinations(labels, 2):
            overlap = min(a['x']+a['width'], b['x']+b['width']) - max(a['x'], b['x'])
            assert overlap <= 0 or a['y']+a['size'] <= b['y'] or b['y']+b['size'] <= a['y']
        if diagram['label'] == 'calendar':
            assert [e['text'] for e in labels if e['text'] in tuple('日月火水木金土')] == list('日月火水木金土')
        elif diagram['label'] == 'hours':
            hours = ''.join(e['text'] for e in labels if len(e['text']) == 1)
            assert hours == '日金水月土木火'*3+'日金水月'
            assert ''.join(hours[(24*i) % 7] for i in range(8)) == '日月火水木金土日'


def test_weekday_panel_opens_on_request_and_restores_the_card(monkeypatch):
    ui = SimpleNamespace(col=View, label=lambda text, **kw: View(text=text),
                         button=lambda title, fn, **kw: View(text=title, on_press=fn))
    calls = []

    def draw(u, diagram):
        calls.append(diagram['label'])
        return View()

    monkeypatch.setattr(lesson_diagram_ui, 'diagram_widget', draw)
    panel = structured_lesson_ui._weekday_panel(ui, word('週'), story('週'))
    button, body = panel.children
    assert '古巴比伦' in button.text and not calls
    for i in (1, 2):
        button.on_press(button)
        assert calls == ['history', 'calendar', 'hours']*i and len(body.children) == 6
        button.on_press(button)
        assert not body.children and '古巴比伦' in button.text


def test_missing_stale_and_unrecognized_data_leave_the_old_card_alone():
    assert story_for({}, word()) is None
    assert story_for(story(), word('火曜')) is None
    assert story_for(story(), dict(word(), id='word:imported')) is None
    data = story()
    data['diagrams'][0]['illustration']['fields']['scene'] = 'unsupported'
    assert story_for(data, word()) is None

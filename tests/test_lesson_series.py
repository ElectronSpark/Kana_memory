import pytest

from kanamemory.lesson_art import Art, omitted_prefix_width, validate_tokens
from kanamemory.lesson_diagram_scene import Scene, build_scene, svg_for_scene
from kanamemory.lesson_diagrams import accessible_description


@pytest.mark.parametrize(('width', 'scale'), [(220, 1.5), (320, 1), (390, 1.5)])
def test_pitch_uses_one_position_per_mora_and_retains_the_particle_boundary(width, scale):
    diagram = dict(kind='pitch', label='音高', nodes=[dict(text=x) for x in ('きょ', 'う', 'が')],
                   levels=[0, 1, 0], particle_from=2, number=2, caption='后接助词不计入拍数。')
    scene = build_scene(diagram, width=width, font_scale=scale)
    points = {e['node_index']: e for e in scene['elements'] if e['kind'] == 'ellipse' and 'node_index' in e}
    assert points.keys() == {0, 1, 2}
    assert points[0]['y'] == points[2]['y'] > points[1]['y']
    assert points[0]['fill'] == points[1]['fill'] != points[2]['fill']
    assert any(e['kind'] == 'line' and e['dashed'] and points[1]['x'] < e['x1'] < points[2]['x']
               for e in scene['elements'])
    assert [e['text'] for e in scene['elements'] if e.get('text') in {'きょ', 'う', 'が'}] == ['きょ', 'う', 'が']
    assert scene['description'] == accessible_description(diagram)
    assert sum(e.get('text') == diagram['caption'] for e in scene['elements']) == 1


def test_beats_keep_combined_kana_in_one_cell_and_count_the_pause():
    diagram = dict(kind='beats', label='拍数', nodes=[dict(text=x) for x in ('きゃ', 'っ', 'と')],
                   highlight=[1])
    scene = build_scene(diagram, width=300)
    tiles = [e for e in scene['elements'] if e['kind'] == 'rect' and 'node_index' in e]
    words = [e['text'] for e in scene['elements'] if e.get('text') in ('きゃ', 'っ', 'と')]
    assert words == ['きゃ', 'っ', 'と']
    assert [e['node_index'] for e in tiles] == [0, 1, 2]
    assert [e['w'] for e in tiles] == pytest.approx([tiles[0]['w']]*3)
    assert tiles[0]['fill'] == tiles[2]['fill'] != tiles[1]['fill']


def test_scale_draws_height_against_a_shared_base_and_keeps_metadata():
    diagram = dict(kind='scale', label='比较高度', nodes=[dict(text='甲'), dict(text='乙')],
                   focus=1, axis=['低', '高'], caption='比较量示意。', edges=[{'from':0, 'to':1}])
    scene = build_scene(diagram, width=220, font_scale=1.5)
    columns = [e for e in scene['elements'] if e['kind'] == 'rect' and e.get('stroke')]
    assert len(columns) == 2
    assert columns[0]['y']+columns[0]['h'] == pytest.approx(columns[1]['y']+columns[1]['h'])
    assert columns[0]['h'] < columns[1]['h']
    assert scene['edges'] == diagram['edges']
    assert scene['kind'] == diagram['kind']


def test_malformed_explicit_art_keeps_the_legacy_presentation():
    diagram = dict(kind='contrast', label='词形对照', nodes=[dict(text='花'), dict(text='葉')],
                   illustration=dict(template='unknown', fields={}, description='不得显示'))
    scene = build_scene(diagram)
    assert scene['description'] == '词形对照。花。葉'
    assert not any('radius' in e for e in scene['elements'])


def test_omission_particle_is_small_and_does_not_move_into_the_example():
    scene = Scene(220, 3)
    art = Art(scene)
    tokens = [{'text':'読む', 'ruby':'よむ', 'omitted_subject':True, 'omitted_particle':'は'}, '。']
    art.sentence(tokens)
    labels = {e['text']: e for e in scene.elements if e['kind'] == 'text'}
    mark, = [e for e in scene.elements if e['kind'] == 'ellipse']
    assert labels['は']['size'] == pytest.approx(labels['読む']['size']*.45)
    assert mark['x'] < labels['は']['x'] < labels['読む']['x']
    assert labels['読む']['baseline_y'] == labels['。']['baseline_y']
    assert labels['よむ']['baseline_y'] < mark['y']-mark['ry']
    assert tokens[0]['text'] == '読む'
    assert '<ellipse ' in svg_for_scene(dict(width=220, height=art.y, elements=scene.elements, description='说明'))
    assert omitted_prefix_width(20, 'は') > omitted_prefix_width(20)


@pytest.mark.parametrize('tokens', [
    [{'text':'読む', 'omitted_particle':'は'}],
    [{'text':'読む', 'omitted_subject':True, 'omitted_particle':'を'}],
    ['読む', {'text':'。', 'omitted_subject':True, 'omitted_particle':'が'}],
])
def test_omission_particle_requires_a_supported_particle_on_a_marked_first_token(tokens):
    with pytest.raises(ValueError):
        validate_tokens(tokens)

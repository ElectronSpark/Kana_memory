"""Geometry contracts for the catalogue-backed lesson illustrations."""

from math import isclose

from kanamemory.lesson_art import Art
from kanamemory.lesson_art_sequences import render
from kanamemory.lesson_diagram_scene import Scene


def draw(diagram, width=320, scale=1.5):
    art = Art(Scene(width, scale))
    assert render(art, diagram)
    return art.scene.elements


def test_observation_and_continuation_share_the_source_timeline():
    diagram = {
        'kind': 'timeline', 'nodes': [
            {'text': '开始', 'at': .2},
            {'text': '观察', 'at': .35},
            {'text': '未定', 'at': .8, 'dashed': True},
        ],
        'reference': {'text': '此刻', 'at': .35},
        'spans': [{'text': '持续到观察点', 'start': .2, 'end': .35}],
    }
    for width in (220, 320, 390):
        elements = draw(diagram, width)
        reference = next(mark for mark in elements if mark.get('fill') == '#97501D')
        track = next(mark for mark in elements if isclose(mark.get('weight', 0), 6 * width / 340))
        uncertainty = next(mark for mark in elements if mark.get('arrow_tip') and mark['dashed'])
        assert isclose(reference['x'], (25 + 290 * .35) * width / 340)
        assert isclose(track['x2'], reference['x'])
        assert isclose(uncertainty['x1'], reference['x'])
        assert uncertainty['x2'] > uncertainty['x1']


def test_backward_explanatory_flow_keeps_original_direction():
    elements = draw({
        'kind': 'flow', 'nodes': [{'text': '当前情况'}, {'text': '原因'}],
        'edges': [{'from': 1, 'to': 0, 'text': '解释背景', 'dashed': True}],
    })
    arrow = next(mark for mark in elements if mark.get('arrow_tip'))
    assert arrow['dashed'] and arrow['x1'] > arrow['x2']


def test_composition_draws_shared_output_once_and_leaves_caption_to_caller():
    elements = draw({
        'kind': 'composition', 'nodes': [{'text': '材料'}, {'text': '工具'}, {'text': '成品'}],
        'edges': [{'from': 0, 'to': 2}, {'from': 1, 'to': 2}],
        'caption': '由入口负责绘制',
    }, 220)
    texts = [mark['text'] for mark in elements if mark['kind'] == 'text']
    assert texts == ['材料', '工具', '成品']
    assert sum(bool(mark.get('arrow_tip')) for mark in elements) == 1


def test_shortened_form_highlights_the_removed_character_only():
    elements = draw({
        'kind': 'flow', 'nodes': [
            {'text': '待っている', 'text_role': 'study', 'detail': '完整形式'},
            {'text': '待ってる', 'text_role': 'study', 'detail': '会话形式'},
        ],
        'edges': [{'from': 0, 'to': 1, 'text': '省略い'}],
    })
    old = [mark for mark in elements if mark['kind'] == 'text' and mark['color'] == '#97501D']
    assert [mark['text'] for mark in old] == ['い']
    assert any(mark.get('fill') == '#FFF0D9' for mark in elements)
    assert not any(mark.get('fill') == '#EDF3FB' for mark in elements)


def test_long_forms_stack_without_shrinking_below_body_size():
    elements = draw({
        'kind': 'flow', 'nodes': [
            {'text': '行かなければならない', 'text_role': 'study', 'detail': '完整表达'},
            {'text': '行かなきゃ', 'text_role': 'study', 'detail': '后半常省略'},
        ],
    }, 220)
    arrow = next(mark for mark in elements if mark.get('arrow_tip'))
    assert arrow['x1'] == arrow['x2'] and arrow['y1'] < arrow['y2']
    word_pieces = [mark for mark in elements if mark['kind'] == 'text' and
                   mark['color'] in ('#193D37', '#97501D', '#3158A0')]
    assert min(piece['size'] for piece in word_pieces) >= Scene(220, 1.5).size


def test_four_seasons_use_a_closed_cycle_and_keep_calendar_notes():
    labels = ['三月到五月', '六月到八月', '九月到十一月', '十二月到二月']
    elements = draw({
        'kind': 'flow', 'nodes': [{'text': title, 'detail': detail}
                                  for title, detail in zip('春夏秋冬', labels)],
        'focus': 2,
    })
    assert sum(bool(mark.get('arrow_tip')) for mark in elements) == 4
    assert [mark['text'] for mark in elements if mark['kind'] == 'text'] == [
        item for pair in zip('春夏秋冬', labels) for item in pair
    ]

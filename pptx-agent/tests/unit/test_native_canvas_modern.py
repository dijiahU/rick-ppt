import json

import pytest
from lxml import etree

import native_batch
import native_canvas as canvas


NS = {'a': canvas.A, 'p': canvas.P}
BOX = [0, 0, 2, 1]
STYLE = dict(fill='FFFFFF', stroke='ABCDEF', line_width=1, name='Modern')


def shape(ws, **options):
    return canvas.add_shape(ws.root, 1, BOX, **{'geometry': 'roundRect', **STYLE, **options})


def path(ws, **options):
    return canvas.add_path(ws.root, 1, BOX, [['M', 0, 0], ['L', 1, 1]], path_size=[1, 1],
                           **{**STYLE, **options})


def properties(ws):
    tree = canvas.page(ws.root, 1)[2]
    return tree.xpath('//p:sp[p:nvSpPr/p:cNvPr[@name="Modern"]]/p:spPr', namespaces=NS)[-1]


def child_names(parent):
    return [etree.QName(child).localname for child in parent]


@pytest.mark.parametrize(('options', 'fill_tag'), [
    ({'fill_opacity': 0.125}, 'solidFill'),
    ({'fill': None, 'gradient': {'from': '000000', 'to': 'FFFFFF'}}, 'gradFill'),
    ({'fill': None}, 'noFill'),
])
def test_shape_order_adjustment_stroke_and_shadow(ws, options, fill_tag):
    shape(ws, corner_radius=.235, stroke_opacity=0, dash='dot', shadow={}, **options)
    pr = properties(ws)
    assert child_names(pr) == ['xfrm', 'prstGeom', fill_tag, 'ln', 'effectLst']
    assert dict(pr.find('a:prstGeom/a:avLst/a:gd', NS).attrib) == {'name': 'adj', 'fmla': 'val 23500'}
    if fill_tag == 'solidFill':
        assert pr.find('a:solidFill/a:srgbClr/a:alpha', NS).get('val') == '12500'
    line = pr.find('a:ln', NS)
    assert child_names(line) == ['solidFill', 'prstDash', 'round']
    assert line.find('a:solidFill/a:srgbClr/a:alpha', NS).get('val') == '0'
    assert line.find('a:prstDash', NS).get('val') == 'sysDot'
    shadow = pr.find('a:effectLst/a:outerShdw', NS)
    assert dict(shadow.attrib) == {'blurRad': '177800', 'dist': '50800', 'dir': '5400000',
                                   'algn': 'ctr', 'rotWithShape': '0'}
    assert shadow[0].get('val') == '0F172A'
    assert shadow[0][0].get('val') == '8000'


@pytest.mark.parametrize('dash', ['solid', 'dash', 'dashDot', 'lgDash', 'lgDashDot'])
def test_dash_presets_and_opaque_defaults(ws, dash):
    shape(ws, dash=dash)
    pr = properties(ws)
    line = pr.find('a:ln', NS)
    assert not pr.findall('.//a:alpha', NS)
    assert pr.find('a:effectLst', NS) is None
    assert child_names(pr.find('a:prstGeom/a:avLst', NS)) == []
    if dash == 'solid':
        assert child_names(line) == ['solidFill']
    else:
        assert line.find('a:prstDash', NS).get('val') == dash


@pytest.mark.parametrize('token', ['text', 'primary'])
def test_batch_resolves_shadow_and_reusable_modern_styles(ws, tmp_path, token):
    (tmp_path / 'deck-style.json').write_text(json.dumps({'register': 'standard', 'colors': {token: 'abc123'}}))
    base = {'slide': 1, 'box': BOX, **STYLE}
    defaults = {'shape': {'corner_radius': .5, 'dash': 'dash', 'fill_opacity': 0, 'stroke_opacity': 1,
                          'shadow': {'color': '@' + token, 'angle_deg': 360, 'blur_pt': .5, 'dist_pt': 0,
                                     'opacity': .5}},
                'path': {'fill_opacity': .25, 'stroke_opacity': .75}}
    operations = [{**base, 'id': 'box', 'op': 'shape', 'geometry': 'roundRect'},
                  {**base, 'id': 'line', 'op': 'path', 'name': 'Path', 'path_size': [1, 1],
                   'commands': [['M', 0, 0], ['L', 1, 1]]}]
    native_batch.run_batch(ws.root, tmp_path, {'version': 1, 'batch_id': 'modern',
                                               'defaults': defaults, 'operations': operations})
    outer = properties(ws).find('a:effectLst/a:outerShdw', NS)
    assert (outer.get('dir'), outer.get('blurRad'), outer.get('dist')) == ('0', '6350', '0')
    assert (outer[0].get('val'), outer[0][0].get('val')) == ('ABC123', '50000')
    tree = canvas.page(ws.root, 1)[2]
    pr = tree.xpath('//p:sp[p:nvSpPr/p:cNvPr[@name="Path"]]/p:spPr', namespaces=NS)[0]
    assert pr.find('a:solidFill/a:srgbClr/a:alpha', NS).get('val') == '25000'
    assert pr.find('a:ln/a:solidFill/a:srgbClr/a:alpha', NS).get('val') == '75000'


@pytest.mark.parametrize('options', [
    {'geometry': 'rect', 'corner_radius': 0}, {'corner_radius': True}, {'corner_radius': .501},
    {'corner_radius': float('nan')}, {'corner_radius': -1}, {'dash': 'dots'}, {'dash': 'dot', 'stroke': None},
    {'fill': None, 'gradient': {'from': '000000', 'to': 'FFFFFF'}, 'fill_opacity': .5},
    {'shadow': False}, {'shadow': {'size': 1}}, {'shadow': {'color': '#123456'}},
    {'shadow': {'opacity': .009}}, {'shadow': {'opacity': .51}}, {'shadow': {'blur_pt': .49}},
    {'shadow': {'blur_pt': 49}}, {'shadow': {'dist_pt': -1}}, {'shadow': {'angle_deg': 361}},
    {'shadow': {'angle_deg': float('nan')}}, {'shadow': {'opacity': True}}, {'shadow': {'color': True}},
    {'shadow': {'blur_pt': True}}, {'shadow': {'dist_pt': True}}, {'shadow': {'angle_deg': True}},
])
def test_invalid_shape_does_not_write(ws, options):
    slide = canvas.page(ws.root, 1)[1]
    before = slide.read_bytes()
    with pytest.raises(ValueError):
        shape(ws, **options)
    assert slide.read_bytes() == before


@pytest.mark.parametrize('add', [shape, path])
@pytest.mark.parametrize('field', ['fill', 'stroke'])
def test_opacity_rejects_invalid_or_absent_paint(ws, add, field):
    slide = canvas.page(ws.root, 1)[1]
    before = slide.read_bytes()
    key = field + '_opacity'
    for invalid in (True, False, '0.5', -.01, 1.01, float('inf'), float('nan')):
        with pytest.raises(ValueError):
            add(ws, **{key: invalid})
    with pytest.raises(ValueError):
        add(ws, **{field: None, key: 0})
    assert slide.read_bytes() == before

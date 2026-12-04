import json

from lxml import etree
import pytest

import native_batch
import native_canvas as canvas


def shape(ws, gradient, fill=None):
    return canvas.add_shape(ws.root, 1, (0, 0, 2, 1), geometry='rect', fill=fill, stroke=None,
                            line_width=1, name='Photo veil', gradient=gradient)


def read_gradient(ws):
    _, _, tree, _ = canvas.page(ws.root, 1)
    ns = {'p': canvas.P, 'a': canvas.A}
    properties = tree.xpath('//p:sp[p:nvSpPr/p:cNvPr[@name="Photo veil"]]/p:spPr', namespaces=ns)[0]
    assert [etree.QName(node).localname for node in properties] == ['xfrm', 'prstGeom', 'gradFill', 'ln']
    fill = properties.find('a:gradFill', ns)
    assert fill.get('rotWithShape') == '1'
    stops = [(stop.get('pos'), stop[0].get('val'), stop[0][0].get('val')) for stop in fill.find('a:gsLst', ns)]
    return stops, dict(fill.find('a:lin', ns).attrib)


def test_two_stops_and_transparent_endpoint(ws):
    shape(ws, {'from': '012abc', 'to': 'ABCDEF', 'from_opacity': 0.9, 'to_opacity': 0, 'angle': 45})
    assert read_gradient(ws) == ([('0', '012ABC', '90000'), ('100000', 'ABCDEF', '0')],
                                 {'ang': '2700000', 'scaled': '1'})


def test_multi_stop_positions_and_defaults(ws):
    shape(ws, {'stops': [{'pos': 100, 'color': '010203'}, {'pos': 0, 'color': '000000'},
                         {'pos': 28.5, 'color': 'abcdef', 'opacity': 0.12345}]})
    assert read_gradient(ws) == ([('0', '000000', '100000'), ('28500', 'ABCDEF', '12345'),
                                  ('100000', '010203', '100000')], {'ang': '0', 'scaled': '1'})


def test_fill_conflict(ws):
    with pytest.raises(ValueError, match='Choose either fill or gradient, not both'):
        shape(ws, {'from': '111111', 'to': '222222'}, fill='000000')


@pytest.mark.parametrize('gradient', [
    [], {}, {'from': 'abcdef'}, {'from': 'xxx', 'to': '000000'}, {'from': 'ffffff', 'to': '000000', 'angle': 360},
    {'from': 'ffffff', 'to': '000000', 'from_opacity': -1}, {'from': 'ffffff', 'to': '000000', 'to_opacity': True},
    {'stops': []}, {'stops': [{'pos': 0, 'color': '000000'}] * 9},
    {'stops': [{'pos': 101, 'color': 'ffffff'}] * 2}, {'stops': [{'pos': 50, 'color': 'ffffff', 'opacity': 1.5}] * 2},
    {'stops': [None, None]}, {'stops': [{'pos': float('nan'), 'color': 'ffffff'}] * 2},
])
def test_invalid_gradient_leaves_slide_intact(ws, gradient):
    _, path, _, _ = canvas.page(ws.root, 1)
    before = path.read_bytes()
    with pytest.raises(ValueError):
        shape(ws, gradient)
    assert path.read_bytes() == before


@pytest.mark.parametrize('gradient', [
    {'from': '@text', 'to': '@background'},
    {'stops': [{'pos': 0, 'color': '@text'}, {'pos': 100, 'color': '@background'}]},
])
def test_batch_resolves_gradient_style_tokens_and_writes_ooxml(tmp_path, ws, gradient):
    style = {'register': 'standard', 'colors': {'text': '151515', 'background': 'fafafa'}}
    (tmp_path / 'deck-style.json').write_text(json.dumps(style))
    op = {'op': 'shape', 'id': 'veil', 'slide': 1, 'box': [0, 0, 2, 1], 'geometry': 'rect',
          'stroke': None, 'line_width': 1, 'name': 'Photo veil'}
    doc = {'version': 1, 'batch_id': 'veil', 'operations': [op], 'defaults': {'shape': {'gradient': gradient}}}
    native_batch.run_batch(ws.root, tmp_path, doc)
    assert read_gradient(ws)[0] == [('0', '151515', '100000'), ('100000', 'FAFAFA', '100000')]

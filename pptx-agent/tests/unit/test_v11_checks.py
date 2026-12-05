from lxml import etree
import pytest

import layout_checks as lc
from pptx_core.common import CT, PR, R
from pptx_core.relationships import rels_part
from pptx_core.validator import validate


SIZE = (12192000, 6858000)
NS = f'xmlns:p="{lc.P[1:-1]}" xmlns:a="{lc.A[1:-1]}"'


def shape(name, box, text='', *, size=17, align='l', insets='', geometry='<a:prstGeom prst="rect"/>', kind='sp'):
    x, y, w, h = (round(value * lc.EMU) for value in box)
    body = (f'<p:txBody><a:bodyPr {insets}/><a:p><a:pPr algn="{align}"/><!-- run --><?v11 test?>'
            f'<a:r><a:rPr sz="{size * 100}"/><a:t>{text}</a:t></a:r></a:p></p:txBody>') if text else ''
    return (f'<p:{kind}><p:cNvPr name="{name}"/><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/>'
            f'<a:ext cx="{w}" cy="{h}"/></a:xfrm>{geometry}</p:spPr>{body}</p:{kind}>')


def clues(kind, *shapes, number=2, background=''):
    tree = etree.fromstring(f'<p:sld {NS}><p:cSld>{background}<p:spTree><!-- shapes --><?v11 test?>'
                            f'{"".join(shapes)}</p:spTree></p:cSld></p:sld>')
    return [clue for clue in lc.layout_clues(tree, SIZE, number) if clue['kind'] == kind]


def test_bare_slide_counts_sparse_display_text_and_ignores_ground_accents_and_footer():
    ground = shape('Ground', (0, 0, 13.34, 7.5))
    short_line = shape('Short stroke', (1, 5, 0.36, 0.002), geometry='<a:custGeom/>')
    dot = shape('Dot', (1, 5.5, 0.08, 0.08))
    rule = shape('Rule', (1, 6, 10, 0.12))
    footer = shape('Footer', (1, 6.9, 10, 0.23), 'A long footer stays outside the count', size=12)
    title = shape('Title', (1, 2, 11, 2), '以前， 常有人跟你顺路。', size=68)
    page = (ground, short_line, dot, rule, footer, title)
    assert clues('bare_slide', *page, number=1) == []
    assert clues('bare_slide', *page, number=None) == [
        {'kind': 'bare_slide', 'object': 'page', 'detail': '1 body text boxes, 11 non-whitespace characters'}]
    assert '0 body text boxes, 0 non-whitespace characters' in clues('bare_slide', ground, footer)[0]['detail']
    assert len(clues('bare_slide', *page, shape('Body', (1, 4, 8, 0.4), 'Second long box'))) == 1
    assert clues('bare_slide', *page, shape('Body1', (1, 4, 8, 0.4), 'Second long box'),
                 shape('Body2', (1, 4.6, 8, 0.4), 'Third note box')) == []


@pytest.mark.parametrize('visual', [
    '<p:pic/>',
    '<p:graphicFrame><a:graphic><a:graphicData><a:tbl/></a:graphicData></a:graphic></p:graphicFrame>',
    '<p:graphicFrame/>',
    '<p:sp><p:spPr><a:blipFill/></p:spPr></p:sp>',
    shape('Custom curve', (1, 2, 2, 1), geometry='<a:custGeom/>'),
    shape('Preset area', (1, 2, 3, 1)),
])
def test_bare_slide_is_exempt_with_a_visual(visual):
    assert clues('bare_slide', visual) == []


def test_bare_slide_exempts_picture_background_but_counts_straight_connector_as_a_rule():
    picture = '<p:bg><p:bgPr><a:blipFill/></p:bgPr></p:bg>'
    assert clues('bare_slide', background=picture) == []
    for geometry in ('line', 'lineInv', 'straightConnector1'):
        connector = shape('Connector', (1, 2, 8, 2), kind='cxnSp', geometry=f'<a:prstGeom prst="{geometry}"/>')
        assert clues('bare_slide', connector)


def test_near_collision_uses_actual_insets_and_alignment():
    zero = 'lIns="0" rIns="0"'
    tick = shape('Tick', (0.84, 3.75, 0.33, 0.22), '5', size=12, align='r', insets=zero)
    reading = shape('Reading', (1.22, 3.84, 2.25, 0.30), '满意 4.34', insets=zero)
    assert clues('text_near_collision', reading, tick) == [
        {'kind': 'text_near_collision', 'object': 'Tick / Reading',
         'detail': '0.05 in box gap, 0.05 in estimated ink gap'}]
    assert clues('text_near_collision', tick, reading.replace(zero, '')) == []
    wide = shape('Wide', (0, 3.75, 1.17, 0.22), '5', size=12, insets=zero)
    assert clues('text_near_collision', wide, reading) == []
    assert clues('text_near_collision', wide.replace('algn="l"', 'algn="ctr"'), reading) == []
    assert clues('text_near_collision', tick, reading.replace('algn="l"', 'algn="r"')) == []


def test_near_collision_skips_overlaps_low_vertical_overlap_and_short_units():
    left = shape('Number', (1, 2, 1, 1), '+23', size=36, align='r', insets='rIns="0"')
    unit = shape('Unit', (2.05, 2, 1, 1), '单', size=18, insets='lIns="0"')
    label = shape('Label', (2.05, 2, 1, 1), 'Result', insets='lIns="0"')
    assert clues('text_near_collision', left, label)
    assert clues('text_near_collision', left, unit) == []
    assert clues('text_near_collision', left, shape('Overlap', (1.99, 2, 1, 1), 'Result', insets='lIns="0"')) == []
    assert clues('text_near_collision', left, shape('Below', (2.05, 2.76, 1, 1), 'Result', insets='lIns="0"')) == []


def test_near_collision_is_limited_to_five_pairs():
    shapes = []
    for number in range(6):
        y = 0.5 + number * 0.6
        shapes.extend((shape(f'Tick {number}', (1, y, 1, 0.3), str(number), align='r', insets='rIns="0"'),
                       shape(f'Reading {number}', (2.05, y, 1, 0.3), 'Result', insets='lIns="0"')))
    assert len(clues('text_near_collision', *shapes)) == 5


def test_footer_drift_reports_only_the_largest_disjoint_pair():
    source = shape('Source', (1, 6.96, 4, 0.19), 'Mark、Gudith', size=11)
    aligned = shape('Aligned', (6, 7.00, 1, 0.19), 'Part 1', size=13)
    page = shape('Page', (11, 7.04, 1, 0.19), '04', size=11)
    stacked = shape('Stacked', (1, 7.10, 5, 0.19), 'A second row', size=11)
    distant = shape('Distant', (11, 7.23, 1, 0.19), '05', size=11)
    assert clues('footer_baseline_drift', source, aligned) == []
    assert clues('footer_baseline_drift', source, stacked) == []
    assert clues('footer_baseline_drift', source, distant) == []
    assert clues('footer_baseline_drift', source, aligned, page) == [
        {'kind': 'footer_baseline_drift', 'object': 'Source / Page', 'detail': '0.08 in vertical center drift'}]


@pytest.mark.parametrize('extension, relation_kind', [
    ('bin', 'package'), ('XLSX', 'oleObject'), ('xls', 'oleObject'), ('xlsm', 'oleObject'),
])
def test_only_distinct_internal_chart_owners_share_a_workbook(ws, extension, relation_kind):
    root = ws.root
    target = f'ppt/embeddings/shared.{extension}'
    (root / target).write_bytes(b'Embedded workbook')
    first, second = ('ppt/charts/first.xml', 'ppt/charts/second.xml')
    content_types = root / '[Content_Types].xml'
    types = etree.parse(content_types)
    for part, mime in ((target, 'application/octet-stream'),
                       (first, 'application/vnd.openxmlformats-officedocument.drawingml.chart+xml'),
                       (second, 'application/vnd.openxmlformats-officedocument.drawingml.chart+xml')):
        etree.SubElement(types.getroot(), f'{{{CT}}}Override', PartName='/' + part, ContentType=mime)
    types.write(content_types)
    (root / first).write_text(
        '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'
        ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<c:externalData r:id="rId1"/><c:userShapes r:id="rId2"/></c:chartSpace>'
    )
    (root / second).write_text(
        '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'
        ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<c:externalData r:id="rId1"/></c:chartSpace>'
    )

    def write_rels(owner, *targets, external=False):
        relationships = etree.Element(f'{{{PR}}}Relationships')
        relationships.append(etree.Comment('Embedded workbook relationship'))
        for number, path in enumerate(targets, 1):
            relationship = etree.SubElement(relationships, f'{{{PR}}}Relationship', Id=f'rId{number}',
                                            Type=f'{R}/{relation_kind}', Target=path)
            if external:
                relationship.set('TargetMode', 'External')
        etree.ElementTree(relationships).write(root / rels_part(owner))

    write_rels(first, f'../embeddings/shared.{extension}', '/' + target)
    write_rels(second, '/' + target, external=True)
    assert validate(root).ok
    write_rels(second, '/' + target)
    assert validate(root, level=1).ok
    assert validate(root, level=2).errors == [f'{target}: embedded workbook shared by chart parts: {first}, {second}']


def test_text_near_collision_handles_unit_and_invalid_insets():
    from lxml import etree
    import layout_checks as lc
    ns_p = 'http://schemas.openxmlformats.org/presentationml/2006/main'
    ns_a = 'http://schemas.openxmlformats.org/drawingml/2006/main'
    size = (12192000, 6858000)

    def make_slide(l_ins_b, r_ins_a='0'):
        xml = (
            f'<p:sld xmlns:p="{ns_p}" xmlns:a="{ns_a}"><p:cSld><p:spTree>'
            f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
            f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="Tick"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            f'<p:spPr><a:xfrm><a:off x="768096" y="3429000"/><a:ext cx="301752" cy="192024"/></a:xfrm><a:prstGeom prst="rect"/></p:spPr>'
            f'<p:txBody><a:bodyPr lIns="0" rIns="{r_ins_a}"/><a:p><a:pPr algn="r"/><a:r><a:rPr sz="1200"/><a:t>5</a:t></a:r></a:p></p:txBody></p:sp>'
            f'<p:sp><p:nvSpPr><p:cNvPr id="3" name="Label"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            f'<p:spPr><a:xfrm><a:off x="1115568" y="3511296"/><a:ext cx="2057400" cy="274320"/></a:xfrm><a:prstGeom prst="rect"/></p:spPr>'
            f'<p:txBody><a:bodyPr lIns="{l_ins_b}" rIns="0"/><a:p><a:pPr algn="l"/><a:r><a:rPr sz="1600"/><a:t>满意 4.34</a:t></a:r></a:p></p:txBody></p:sp>'
            f'</p:spTree></p:cSld></p:sld>'
        )
        return etree.fromstring(xml.encode())

    # 3pt inset + 0.05in box gap = ~0.092in ink gap (< 0.14in) -> caught without ValueError.
    clues = [c for c in lc.layout_clues(make_slide('3pt'), size, number=2) if c['kind'] == 'text_near_collision']
    assert len(clues) == 1 and clues[0]['object'] == 'Tick / Label'
    # Large unit inset (0.15in) clears the ink gap threshold.
    assert not [c for c in lc.layout_clues(make_slide('0.15in'), size, number=2) if c['kind'] == 'text_near_collision']
    # Malformed inset skips cleanly instead of crashing review_packet.collect().
    assert not [c for c in lc.layout_clues(make_slide('not-a-measure'), size, number=2) if c['kind'] == 'text_near_collision']
    # Numbered check() surfaces full layout_clues (for page_design mid-authoring feedback).
    full = lc.check(make_slide('3pt'), size, number=2)
    assert any(c['kind'] == 'text_near_collision' for c in full)
    assert any(c['kind'] == 'bare_slide' for c in full)


def test_bare_slide_catches_two_split_short_sentences():
    from lxml import etree
    import layout_checks as lc
    ns_p = 'http://schemas.openxmlformats.org/presentationml/2006/main'
    ns_a = 'http://schemas.openxmlformats.org/drawingml/2006/main'
    xml = (
        f'<p:sld xmlns:p="{ns_p}" xmlns:a="{ns_a}"><p:cSld><p:spTree>'
        f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
        f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="Line1"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="914400" y="2000000"/><a:ext cx="8000000" cy="600000"/></a:xfrm><a:prstGeom prst="rect"/></p:spPr>'
        f'<p:txBody><a:bodyPr/><a:p><a:r><a:rPr sz="4000"/><a:t>那些没写进周报的事，</a:t></a:r></a:p></p:txBody></p:sp>'
        f'<p:sp><p:nvSpPr><p:cNvPr id="3" name="Line2"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="914400" y="2800000"/><a:ext cx="8000000" cy="600000"/></a:xfrm><a:prstGeom prst="rect"/></p:spPr>'
        f'<p:txBody><a:bodyPr/><a:p><a:r><a:rPr sz="4000"/><a:t>其实每天都在耗损你。</a:t></a:r></a:p></p:txBody></p:sp>'
        f'</p:spTree></p:cSld></p:sld>'
    )
    clues = lc.layout_clues(etree.fromstring(xml.encode()), (12192000, 6858000), number=3)
    assert any(c['kind'] == 'bare_slide' for c in clues)


def test_unused_chart_workbook_rel_is_not_flagged_as_shared(ws):
    root = ws.root
    (root / 'ppt/charts/_rels').mkdir(parents=True, exist_ok=True)
    (root / 'ppt/embeddings').mkdir(parents=True, exist_ok=True)
    (root / 'ppt/embeddings/book1.xlsx').write_bytes(b'PK\x05\x06' + b'\x00' * 18)
    (root / 'ppt/embeddings/book2.xlsx').write_bytes(b'PK\x05\x06' + b'\x00' * 18)
    chart_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'
        ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<c:externalData r:id="rId1"/></c:chartSpace>'
    )
    rel_pkg = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/package'
    (root / 'ppt/charts/chart1.xml').write_text(chart_xml, encoding='utf-8')
    (root / 'ppt/charts/chart2.xml').write_text(chart_xml, encoding='utf-8')
    (root / 'ppt/charts/_rels/chart1.xml.rels').write_text(
        f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{rel_pkg}" Target="../embeddings/book1.xlsx"/></Relationships>',
        encoding='utf-8',
    )
    # chart2 actively references book2.xlsx (rId1), with a leftover unused rId2 -> book1.xlsx.
    (root / 'ppt/charts/_rels/chart2.xml.rels').write_text(
        f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{rel_pkg}" Target="../embeddings/book2.xlsx"/>'
        f'<Relationship Id="rId2" Type="{rel_pkg}" Target="../embeddings/book1.xlsx"/></Relationships>',
        encoding='utf-8',
    )
    ct = (root / '[Content_Types].xml').read_text(encoding='utf-8')
    extra = (
        '<Default Extension="xlsx" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"/>'
        '<Override PartName="/ppt/charts/chart1.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/>'
        '<Override PartName="/ppt/charts/chart2.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/>'
    )
    (root / '[Content_Types].xml').write_text(ct.replace('</Types>', extra + '</Types>'), encoding='utf-8')
    report = validate(root, level=2)
    assert not any('shared by chart parts' in err for err in report.errors), report.errors


def test_coord_emu_rejects_overflow_and_fullpage_textbox_not_bare():
    from lxml import etree
    import layout_checks as lc
    assert lc._coord_emu('2147483648') is None
    assert lc._coord_emu('-2147483649') is None
    assert lc._coord_emu('9' * 400 + 'in') is None
    assert lc._coord_emu('91440') == 91440.0
    ns_p = 'http://schemas.openxmlformats.org/presentationml/2006/main'
    ns_a = 'http://schemas.openxmlformats.org/drawingml/2006/main'
    xml = (
        f'<p:sld xmlns:p="{ns_p}" xmlns:a="{ns_a}"><p:cSld><p:spTree>'
        f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
        f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="FullText"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="12192000" cy="6858000"/></a:xfrm><a:prstGeom prst="rect"/></p:spPr>'
        f'<p:txBody><a:bodyPr/><a:p><a:r><a:rPr sz="2000"/><a:t>{"这是一段覆盖整页的完整正文内容用来验证不会被误判为空页。" * 3}</a:t></a:r></a:p></p:txBody></p:sp>'
        f'</p:spTree></p:cSld></p:sld>'
    )
    assert not [c for c in lc.layout_clues(etree.fromstring(xml.encode()), (12192000, 6858000), number=2)
                if c['kind'] == 'bare_slide']

"""Read back batch output as real DrawingML, OPC relationships and worksheet cells."""
import io
import json
from pathlib import Path
import shutil
import zipfile

from lxml import etree
from PIL import Image, ImageFont
from pptx import Presentation
import pytest

import native_batch
import native_canvas as canvas
from pptx_core.package import pack, unpack
from pptx_core.relationships import relationships
from pptx_core.validator import validate


NS = {'p': canvas.P, 'a': canvas.A, 'c': canvas.C, 'r': canvas.R,
      's': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
BOX = [1, 1, 6, 3]


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path.resolve()
    ws = unpack(Path(canvas.__file__).parents[1] / 'assets/blank.pptx', base=root/'projects')
    (root/'deck-style.json').write_text(json.dumps({
        'register': 'restrained', 'colors': {'accent': 'd54328', 'dark': '133344', 'tint': 'ddeeff'}}))
    return ws.root


@pytest.fixture
def font(tmp_path):
    source = next(p for p in map(Path, [
        '/System/Library/Fonts/Supplemental/Arial.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
        'C:/Windows/Fonts/arial.ttf']) if p.is_file())
    folder = tmp_path/'fonts'
    folder.mkdir()
    return shutil.copyfile(source, folder/'body.ttf')


def batch(parts, task, *operations, defaults=None, batch_id='v10'):
    return native_batch.run_batch(parts, task, {
        'version': 1, 'batch_id': batch_id, 'defaults': defaults or {},
        'operations': [dict(slide=1, **op) for op in operations]})


def shape(parts, name):
    tree = canvas.page(parts, 1)[2]
    return tree.xpath('//p:cNvPr[@name=$name]', namespaces=NS, name=name)[0].getparent().getparent()


def names(el):
    return [etree.QName(child).localname for child in el]


def rect(ident, x, y):
    return dict(op='shape', id=ident, name=ident, box=[x,y,1,1], geometry='rect',
                fill='FFFFFF', stroke=None, line_width=1)


def connection(style='auto', **opts):
    return dict(op='connector', id='link', name='link', start='source', end='sink', start_site=3,
                end_site=1, style=style, arrow='triangle', ink='@dark', **opts)


@pytest.mark.parametrize(('style','dx','dy','geometry'), [
    ('auto', 2, 2, 'bentConnector3'), ('elbow', -2, 2, 'bentConnector3'),
    ('auto', -2, -2, 'bentConnector3'), ('elbow', 2, -2, 'bentConnector3'),
    ('elbow', 2, 0, 'bentConnector3'), ('straight', 2, -2, 'line'), ('auto', 2, 0, 'line')])
def test_connector_geometry_arrows_and_site_bindings(workspace, tmp_path, style, dx, dy, geometry):
    x, y = 4, 3
    link = connection(style, points=[x,y,x+dx,y+dy], start_arrow='diamond', arrow_size='lg', dash='dashDot')
    if geometry == 'bentConnector3':
        link['bend'] = .375
    receipt = batch(workspace, tmp_path, rect('source', x-1, y-.5), rect('sink', x+dx, y+dy-.5), link)
    obj = shape(workspace, 'link')
    geom = obj.find('p:spPr/a:prstGeom', NS)
    assert geom.get('prst') == geometry
    adj = geom.find('a:avLst/a:gd', NS)
    if geometry == 'bentConnector3':
        assert dict(adj.attrib) == {'name':'adj1', 'fmla':'val 37500'}
    else:
        assert adj is None
    xf = obj.find('p:spPr/a:xfrm', NS)
    assert (xf.get('flipH','0'), xf.get('flipV','0')) == (str(int(dx < 0)), str(int(dy < 0)))
    for tag, ident, site in [('stCxn','source',3), ('endCxn','sink',1)]:
        assert dict(obj.find('.//a:'+tag, NS).attrib) == {
            'id':str(receipt['handles'][ident]['shape_id']), 'idx':str(site)}
    line = obj.find('p:spPr/a:ln', NS)
    assert line.get('w') == '25400'
    assert names(line) == ['solidFill', 'prstDash', 'headEnd', 'tailEnd']
    assert line.find('a:prstDash', NS).get('val') == 'dashDot'
    for tag, kind in [('headEnd','diamond'), ('tailEnd','triangle')]:
        assert dict(line.find('a:'+tag, NS).attrib) == {'type':kind, 'w':'lg', 'len':'lg'}
    validate(workspace).require()


@pytest.mark.parametrize(('start','end'), [('none','triangle'),('oval','none')])
def test_thin_straight_diagonal_rejected_at_either_end(workspace, start, end):
    before = canvas.page(workspace, 1)[1].read_bytes()
    with pytest.raises(ValueError, match=r"style='elbow'.*line_width >= 2.0"):
        canvas.add_connector(workspace, 1, 2, 3, points=[1,1,2,2], start_site=3, end_site=1,
                             ink='112233', line_width=1.99, arrow=end, start_arrow=start, name='link', style='straight')
    assert canvas.page(workspace, 1)[1].read_bytes() == before


@pytest.mark.parametrize('size', ['sm','med','lg'])
def test_path_native_arrow_size(workspace, tmp_path, size):
    batch(workspace, tmp_path, dict(op='path', id='path', name='path', box=BOX, commands=[['M',0,0],['L',2,2]],
          path_size=[2,2], fill=None, stroke='@dark', line_width=3, start_arrow='oval', end_arrow='stealth',
          arrow_size=size))
    ln = shape(workspace, 'path').find('p:spPr/a:ln', NS)
    for tag, kind in [('headEnd','oval'), ('tailEnd','stealth')]:
        assert dict(ln.find('a:'+tag, NS).attrib) == {'type':kind, 'w':size, 'len':size}
    validate(workspace).require()


@pytest.mark.parametrize(('align','valign','algn','anchor'), [
    ('left','top','l','t'),('center','middle','ctr','ctr'),('right','bottom','r','b'),('justify','top','just','t')])
def test_explicit_text_alignment_height_spacing_and_rotation(workspace, font, align, valign, algn, anchor):
    obj = canvas.add_text(workspace, 1, 'First\nSecond', font, 18, '112233', x=.5,y=1,width=4,max_height=3,
                          align=align,valign=valign,line_spacing=1.5,space_after=4,rotate=15,name='words')
    text = shape(workspace, 'words')
    assert text.find('.//a:bodyPr', NS).get('anchor') == anchor
    xf = text.find('.//a:xfrm', NS)
    assert xf.get('rot') == '900000'
    assert int(xf.find('a:ext',NS).get('cy')) == round((obj['height'] if valign=='top' else 3)*canvas.EMU)
    for pp in text.findall('.//a:pPr', NS):
        assert pp.get('algn') == algn
        assert pp.find('a:spcAft/a:spcPts', NS).get('val') == '400'
        ascent, descent = ImageFont.truetype(str(font), 72).getmetrics()
        assert int(pp.find('a:lnSpc/a:spcPts', NS).get('val')) == round(max(18,(ascent+descent)/4)*150)
    validate(workspace).require()


def text_op(**options):
    return dict({'op':'text', 'id':'rt', 'name':'rich', 'font_file':'fonts/body.ttf', 'size':12,
                 'ink':'@dark', 'width':4, 'x':1, 'y':1, 'max_height':'auto'}, **options)


def test_rich_runs_preserve_style_tokens_fonts_and_explicit_newlines(workspace, tmp_path, font):
    styled = [{'text':'Lead ', 'ink':'@accent', 'size':24, 'bold':True, 'font_file':'fonts/body.ttf'},
              {'text':'2', 'italic':True, 'underline':True, 'baseline':'sup', 'tracking':-.75},
              {'text':'\nH', 'latin_font':'fonts/body.ttf', 'baseline':-15000},
              {'text':'2', 'baseline':'sub'}]
    result = batch(workspace, tmp_path, text_op(runs=styled, tracking=.5, line_spacing=1.3, space_after=3))
    text = shape(workspace, 'rich')
    lines = text.findall('p:txBody/a:p', NS)
    assert [''.join(p.itertext()) for p in lines] == ['Lead 2', 'H2']
    props = [run.find('a:rPr', NS) for p in lines for run in p.findall('a:r',NS)]
    assert [p.get('sz') for p in props] == ['2400','1200','1200','1200']
    assert [p.get('baseline') for p in props] == [None,'30000','-15000','-25000']
    assert [p.get('spc') for p in props] == ['50','-75','50','50']
    assert props[0].get('b') == '1' and props[1].get('i') == '1' and props[1].get('u') == 'sng'
    assert props[0].find('a:solidFill/a:srgbClr',NS).get('val') == 'D54328'
    assert all(names(p) == ['solidFill','latin','ea','cs'] for p in props)
    assert str(font) in result['dependencies']
    assert result['text_measurements'][0]['height'] == result['handles']['rt']['height']
    validate(workspace).require()


def test_run_font_metrics_control_where_the_line_breaks(workspace, tmp_path, font):
    small = ImageFont.truetype(str(font), 40)
    big = ImageFont.truetype(str(font), 120)
    available_pt = (small.getlength('A ') + big.getlength('Wide'))/4 - .25
    receipt = batch(workspace, tmp_path, text_op(runs=[{'text':'A ', 'size':10}, {'text':'Wide', 'size':30}],
                                                 padding=0, width=available_pt/72))
    measure = receipt['handles']['rt']
    assert measure['lines'] == ['A','Wide']
    assert measure['height'] == pytest.approx((sum(small.getmetrics())+sum(big.getmetrics()))*1.12/4/72)
    validate(workspace).require()


@pytest.mark.parametrize(('fields','error'), [
    ({'runs':[{'text':'missing \U0010ffff'}]}, 'missing glyphs'),
    ({'runs':[{'text':'Large', 'size':36}], 'max_height':.1}, 'height'),
    ({'runs':[{'text':'private', 'latin_font':'../outside.ttf'}]}, 'font'),
    ({'text':'duplicate','runs':[{'text':'duplicate'}]}, 'exactly one')])
def test_rich_text_preflight_preserves_the_slide(workspace, tmp_path, font, fields, error):
    before = canvas.page(workspace,1)[1].read_bytes()
    with pytest.raises(native_batch.BatchError, match=error):
        batch(workspace, tmp_path, text_op(**fields))
    assert canvas.page(workspace,1)[1].read_bytes() == before


@pytest.mark.parametrize('border', ['horizontal','grid','none'])
def test_table_readable_in_powerpoint_model_and_ooxml(workspace, tmp_path, font, border):
    batch(workspace, tmp_path, dict(op='table', id='t', name='Survey', box=BOX,
          headers=['Zone','Count'],rows=[['A',2],['B',3]], col_widths=[1,2], row_heights=[2,1,1],
          align=['left','right'], header_size=16, header_fill='@dark', header_ink='FFFFFF', row_fills=['@tint',None],
          border_style=border, border_ink='@dark', cell_padding=.1,
          cell_styles=[{'row':-1,'col':0,'fill':'@accent','align':'center','bold':False},
                       {'row':0,'col':1,'ink':'@accent','bold':True}]), defaults={'table':{'font_file':'fonts/body.ttf'}})
    validate(workspace).require()
    package = tmp_path/'table.pptx'
    pack(workspace, package)
    frame = next(s for s in Presentation(package).slides[0].shapes if s.name=='Survey')
    assert frame.has_table and frame.table.cell(2,1).text == '3'
    tbl = shape(workspace, 'Survey').find('.//a:tbl',NS)
    assert names(tbl) == ['tblPr','tblGrid','tr','tr','tr']
    assert [int(c.get('w')) for c in tbl.find('a:tblGrid',NS)] == [2*canvas.EMU,4*canvas.EMU]
    rows = tbl.findall('a:tr',NS)
    assert [int(r.get('h')) for r in rows] == [1.5*canvas.EMU,.75*canvas.EMU,.75*canvas.EMU]
    header = rows[0].find('a:tc',NS)
    assert header.find('.//a:pPr',NS).get('algn') == 'ctr'
    assert header.find('.//a:rPr',NS).get('b') == '0'
    assert header.find('.//a:rPr',NS).get('sz') == '1600'
    assert header.find('a:tcPr/a:solidFill/a:srgbClr',NS).get('val') == 'D54328'
    cell = rows[1].findall('a:tc', NS)[1]
    assert cell.find('.//a:pPr',NS).get('algn') == 'r'
    assert cell.find('.//a:rPr/a:solidFill/a:srgbClr',NS).get('val') == 'D54328'
    pr = cell.find('a:tcPr', NS)
    assert names(pr) == ['lnL','lnR','lnT','lnB','solidFill']
    assert pr.get('marL') == str(round(.1*canvas.EMU))
    for side in ['lnL','lnR','lnT','lnB']:
        visible = border=='grid' or (border=='horizontal' and side in ('lnT','lnB'))
        assert names(pr.find('a:'+side,NS)) == [('solidFill' if visible else 'noFill')]


@pytest.mark.parametrize(('rows','widths','error'), [
    ([['\U0010ffff','B']],None,'missing glyphs'), ([['A','B']],[float('nan'),2],'finite'),
    ([['A','B']],[0,1],'positive')])
def test_table_rejects_bad_data_without_writing(workspace, font, rows, widths, error):
    before = canvas.page(workspace,1)[1].read_bytes()
    with pytest.raises(ValueError, match=error):
        canvas.add_table(workspace,1,BOX,['One','Two'],rows,font_file=font,col_widths=widths)
    assert canvas.page(workspace,1)[1].read_bytes() == before


def test_legacy_plain_text_keeps_inherited_alignment(workspace, font):
    canvas.add_text(workspace, 1, 'Legacy', font, 12, '000000', x=0, y=0, width=2, max_height=2)
    assert shape(workspace, 'Editable text').find('.//a:pPr', NS).get('algn') is None


@pytest.mark.parametrize(('kind','tag','grouping'), [
    ('bar','barChart','clustered'),('stacked_bar','barChart','stacked'),('line','lineChart','standard'),
    ('scatter','scatterChart',None)])
def test_chart_cache_matches_workbook_and_relationships(workspace, tmp_path, kind, tag, grouping):
    is_scatter = kind == 'scatter'
    series = [{'name':'@literal', 'color':'@accent'}, {'name':'Beta', 'color':'@dark'}]
    if is_scatter:
        series[0].update(x=[1,2], y=[-2,4])
        series[1].update(x=[.5,5,7], y=[3,8,12])
    else:
        series[0]['values'] = [-2,None,4]
        series[1]['values'] = [3,8,12]
    op = dict(op='chart', name='Sales', id='chart', box=BOX, kind=kind, series=series, axis_min=-4, axis_max=20,
              unit='kg', horizontal=True, smooth=True, marker=True)
    if not is_scatter:
        op['categories'] = ['Q1','Q2','Q3']
    receipt = batch(workspace, tmp_path, op, defaults={'chart':{'font_family':'Arial','grid_ink':'@tint',
                                                               'axis_ink':'@dark','text_ink':'@accent'}})
    validate(workspace).require()
    result = receipt['handles']['chart']
    part = result['chart']
    chart = etree.parse(str(workspace/part))
    graph = chart.find('.//c:plotArea/c:'+tag,NS)
    assert graph is not None
    if grouping:
        assert graph.find('c:grouping',NS).get('val') == grouping
    if kind in ('bar','stacked_bar'):
        assert graph.find('c:barDir',NS).get('val') == 'bar'
    if kind == 'stacked_bar':
        assert graph.find('c:overlap',NS).get('val') == '100'
    if kind in ('line','scatter'):
        assert graph.xpath('c:ser/c:smooth/@val',namespaces=NS) == ['1','1']
        assert graph.xpath('c:ser/c:marker/c:symbol/@val',namespaces=NS) == ['circle','circle']
    if is_scatter:
        assert graph.find('c:scatterStyle',NS).get('val') == 'smoothMarker'
        assert len(chart.findall('.//c:valAx',NS)) == 2
    assert graph.find('c:dLbls/c:showVal',NS).get('val') == '1' and chart.find('.//c:legend',NS) is not None
    assert chart.find('.//c:majorGridlines//a:srgbClr',NS).get('val') == 'DDEEFF'
    assert names(chart.findall('.//c:valAx/c:scaling',NS)[-1]) == ['orientation','max','min']
    series_xml = graph.findall('c:ser',NS)
    assert [ser.find('c:tx//c:pt/c:v',NS).text for ser in series_xml] == ['@literal','Beta']
    assert [ser.find('c:spPr//a:srgbClr',NS).get('val') for ser in series_xml] == ['D54328','133344']
    rid = shape(workspace,'Sales').find('.//c:chart',NS).get('{'+canvas.R+'}id')
    assert next(r for r in relationships(workspace,'ppt/slides/slide1.xml') if r['id']==rid)['resolved'] == part
    book_rid = chart.find('c:externalData',NS).get('{'+canvas.R+'}id')
    link = next(r for r in relationships(workspace,part) if r['id']==book_rid)
    assert link['type'] == canvas.R+'/package' and link['resolved'] == result['workbook'] and not link['external']
    with zipfile.ZipFile(workspace/result['workbook']) as book:
        assert book.testzip() is None
        sheet = etree.fromstring(book.read('xl/worksheets/sheet1.xml'))
        cells = {c.get('r'): ''.join(c.itertext()) for c in sheet.findall('.//s:c',NS)}
        assert etree.fromstring(book.read('xl/workbook.xml')).find('.//s:sheet',NS).get('name') == 'Data'
    assert cells == ({'A1':'@literal X','B1':'@literal','C1':'Beta X','D1':'Beta',
                      'A2':'1','B2':'-2','C2':'0.5','D2':'3','A3':'2','B3':'4','C3':'5','D3':'8',
                      'C4':'7','D4':'12'} if is_scatter else
                     {'A1':'Category','B1':'@literal','C1':'Beta','A2':'Q1','B2':'-2','C2':'3',
                      'A3':'Q2','C3':'8','A4':'Q3','B4':'4','C4':'12'})
    # Check every cached value, including sparse indices, against its actual formula range.
    for ser in series_xml:
        for ref in ser.xpath('.//c:strRef|.//c:numRef',namespaces=NS):
            address = ref.find('c:f',NS).text.removeprefix('Data!').replace('$','').split(':')
            start = int(address[0][1:])
            count = int(ref.find('.//c:ptCount',NS).get('val'))
            assert int(address[-1][1:]) == start+count-1
            cache = {int(pt.get('idx')):pt.find('c:v',NS).text for pt in ref.findall('.//c:pt',NS)}
            assert cache == {i:cells[f'{address[0][0]}{start+i}'] for i in range(count)
                             if f'{address[0][0]}{start+i}' in cells}
    package = tmp_path/'chart.pptx'
    pack(workspace, package)
    chart_obj = next(s for s in Presentation(package).slides[0].shapes if s.name=='Sales').chart
    assert [s.name for s in chart_obj.series] == ['@literal','Beta']


def test_legacy_bars_axis_schema_sequence(workspace):
    result = canvas.add_bar_chart(workspace,1,['A','B'],[2,4],'kg',['CCCCCC','112233'],BOX,
                                  font_family='Arial',font_size=12)
    chart = etree.parse(str(workspace/result['chart']))
    scaling = chart.find('.//c:valAx/c:scaling',NS)
    assert names(scaling) == ['orientation','max','min']
    assert scaling.find('c:min',NS).get('val') == '0'
    validate(workspace).require()


SHAPE_XML = ('<p:sp><p:nvSpPr><p:cNvPr id="41" name="original"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
             '<p:spPr><a:ln/><a:solidFill><a:srgbClr val="112233"/></a:solidFill>'
             '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:sp>')


def test_xml_handle_can_connect_group_and_reveal_in_same_batch(workspace, tmp_path):
    xml = dict(op='xml', id='raw', name='Raw', box=[1,1,1,1], layer='back', xml=SHAPE_XML)
    ops = [xml, rect('sink',4,3), dict(connection(points=[2,1.5,4,3.5]), start='raw'),
           dict(op='group',id='pair',name='Pair',members=['raw','sink']),
           dict(op='reveal',steps=[['raw','link']])]
    receipt = batch(workspace,tmp_path,*ops)
    ids = receipt['handles']
    assert ids['raw']['workspace'] == str(workspace)
    raw = shape(workspace,'Raw')
    assert names(raw.find('p:spPr',NS)) == ['xfrm','prstGeom','solidFill','ln']
    assert raw.getparent().find('p:nvGrpSpPr/p:cNvPr',NS).get('name') == 'Pair'
    assert shape(workspace,'link').find('.//a:stCxn',NS).get('id') == str(ids['raw']['shape_id'])
    assert canvas.page(workspace,1)[2].xpath('//p:spTgt/@spid',namespaces=NS) == [
        str(ids[k]['shape_id']) for k in ('raw','link')]
    validate(workspace).require()


def test_xml_reallocates_nested_group_ids_and_preserves_connections(workspace):
    canvas.add_xml(workspace,1,SHAPE_XML,box=[0,0,1,1],name='seed')
    group = ('<p:grpSp><p:nvGrpSpPr><p:cNvPr id="1" name="G"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
             '<p:grpSpPr/>' + SHAPE_XML + SHAPE_XML.replace('41','42') +
             '<p:cxnSp><p:nvCxnSpPr><p:cNvPr id="43" name="edge"/><p:cNvCxnSpPr>'
             '<a:stCxn id="41" idx="3"/><a:endCxn id="42" idx="1"/></p:cNvCxnSpPr><p:nvPr/></p:nvCxnSpPr>'
             '<p:spPr><a:prstGeom prst="line"><a:avLst/></a:prstGeom></p:spPr></p:cxnSp></p:grpSp>')
    result = canvas.add_xml(workspace,1,group,box=[1,2,4,3],layer=2)
    _,_,tree,objects = canvas.page(workspace,1)
    all_ids = tree.xpath('//p:cNvPr/@id',namespaces=NS)
    assert len(all_ids) == len(set(all_ids)) and min(map(int,all_ids)) > 0
    obj = objects[2]
    assert obj.find('p:nvGrpSpPr/p:cNvPr',NS).get('id') == str(result['shape_id'])
    assert obj.xpath('.//a:stCxn/@id|.//a:endCxn/@id',namespaces=NS) == obj.xpath(
        'p:sp/p:nvSpPr/p:cNvPr/@id',namespaces=NS)
    assert names(obj.find('p:grpSpPr/a:xfrm',NS)) == ['off','ext','chOff','chExt']
    validate(workspace).require()


def test_xml_normalizes_run_and_picture_effect_order(workspace, tmp_path):
    png = tmp_path/'sample.png'
    Image.new('RGB',(20,20)).save(png)
    canvas.add_image(workspace,1,png,BOX,fit='cover',layer='front',task_root=tmp_path)
    picture = shape(workspace,'Selected image')
    blip = picture.find('p:blipFill/a:blip',NS)
    etree.SubElement(blip,'{'+canvas.A+'}extLst')
    etree.SubElement(blip,'{'+canvas.A+'}alphaModFix',amt='40000')
    etree.SubElement(blip,'{'+canvas.A+'}grayscl')
    canvas.add_xml(workspace,1,etree.tostring(picture,encoding='unicode'),name='Effects',box=BOX)
    assert names(shape(workspace,'Effects').find('.//a:blip',NS)) == ['alphaModFix','grayscl','extLst']
    tx = ('<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr><a:ea typeface="Arial"/>'
          '<a:latin typeface="Arial"/><a:solidFill><a:srgbClr val="AB1234"/></a:solidFill>'
          '</a:rPr><a:t>visible</a:t></a:r></a:p></p:txBody>')
    canvas.add_xml(workspace,1,SHAPE_XML.replace('</p:sp>',tx+'</p:sp>'),box=BOX,name='Text order')
    assert names(shape(workspace,'Text order').find('.//a:rPr',NS)) == ['solidFill','latin','ea']
    validate(workspace).require()


@pytest.mark.parametrize('fragment', [
    '<!DOCTYPE root>'+SHAPE_XML, ('<!DOCTYPE root [<!ENTITY marker SYSTEM "urn:test:unresolvable-marker">]>'
                                 +SHAPE_XML.replace('</p:sp>', '<p:txBody><a:bodyPr/><a:p><a:r><a:t>&marker;</a:t>'
                                                   '</a:r></a:p></p:txBody></p:sp>')),
    *[SHAPE_XML.replace('<p:nvPr/>',f'<p:nvPr><p:{tag}/></p:nvPr>') for tag in ('oleObj','control','contentPart')],
    *[SHAPE_XML.replace('<a:ln/>',f'<a:ln {attr}/>') for attr in (
        'r:link="rId1"', 'r:embed="missing"', 'r:id="missing"', 'TargetMode="External"',
        'action="ppaction://macro"', 'macro="fixture"', 'value="javascript:"', 'value="file:"', 'value="vbscript:"')],
    ' '*262145 + SHAPE_XML, '<p:sld/>'])
def test_unsafe_xml_batch_is_atomic(workspace, tmp_path, fragment):
    before = canvas.page(workspace,1)[1].read_bytes()
    with pytest.raises(native_batch.BatchError):
        batch(workspace,tmp_path,rect('before',1,1),dict(op='xml',id='inert',xml=fragment))
    assert canvas.page(workspace,1)[1].read_bytes() == before


def test_xml_refuses_an_existing_external_relationship(workspace):
    root,path,tree,_ = canvas.page(workspace,1)
    relpath,rels = canvas.relations(root,path)
    canvas.node(rels.getroot(),canvas.PKG,'Relationship',Id='fixtureLink',Type=canvas.R+'/hyperlink',
                Target='https://example.invalid/',TargetMode='External')
    canvas.write(relpath,rels)
    with pytest.raises(ValueError, match='relationship'):
        canvas.add_xml(workspace,1,SHAPE_XML.replace('<a:ln/>','<a:ln r:id="fixtureLink"/>'))


def test_xml_refuses_mismatched_relationship_type(workspace, tmp_path):
    png = tmp_path/'sample.png'
    Image.new('RGB',(20,20)).save(png)
    canvas.add_image(workspace,1,png,BOX,fit='cover',layer='front',task_root=tmp_path)
    canvas.add_chart(workspace,1,kind='bar',categories=['A'],series=[{'name':'S','values':[1],'color':'1D4ED8'}],
                     box=BOX,font_family='Arial')
    root,path,_,_ = canvas.page(workspace,1)
    _,rels = canvas.relations(root,path)
    chart_rid = next(r.get('Id') for r in rels.getroot() if r.get('Type','').endswith('/chart'))
    img_rid = next(r.get('Id') for r in rels.getroot() if r.get('Type','').endswith('/image'))
    bad_pic = (f'<p:pic><p:nvPicPr><p:cNvPr id="99" name="BadPic"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
               f'<p:blipFill><a:blip r:embed="{chart_rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
               f'<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></a:xfrm>'
               f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>')
    with pytest.raises(ValueError, match='relationship'):
        canvas.add_xml(workspace,1,bad_pic)
    bad_chart = (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="98" name="BadChart"/>'
                 f'<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
                 f'<p:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></p:xfrm>'
                 f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
                 f'<c:chart r:id="{img_rid}"/></a:graphicData></a:graphic></p:graphicFrame>')
    with pytest.raises(ValueError, match='relationship'):
        canvas.add_xml(workspace,1,bad_chart)


def test_layout_clues_tolerates_lxml_comments_before_cnvpr():
    import layout_checks
    xml = (b'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
           b' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
           b'<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
           b'<p:grpSpPr/><p:cxnSp><p:nvCxnSpPr><!-- comment before cNvPr -->'
           b'<p:cNvPr id="7" name="Diag"/><p:cNvCxnSpPr/><p:nvPr/></p:nvCxnSpPr>'
           b'<p:spPr><a:xfrm><a:off x="914400" y="914400"/><a:ext cx="1828800" cy="914400"/></a:xfrm>'
           b'<a:prstGeom prst="line"><a:avLst/></a:prstGeom>'
           b'<a:ln w="19050"><a:solidFill><a:srgbClr val="1D4ED8"/></a:solidFill>'
           b'<a:tailEnd type="triangle"/></a:ln></p:spPr></p:cxnSp></p:spTree></p:cSld></p:sld>')
    tree = etree.fromstring(xml)
    clues = layout_checks.layout_clues(tree, (12192000, 6858000), number=2)
    assert any(c['kind'] == 'diagonal_thin_connector' and c['object'] == 'Diag' for c in clues)

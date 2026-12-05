"""Editable native charts and their embedded spreadsheets."""
import io
import math
import uuid
import zipfile
from lxml import etree as E
if __package__:
    from .native_ooxml import (P, A, C, R, CT, PKG, scoped, page, next_id, handle, color, solid,
                              node, transform, write, parse, relations)
else:
    from native_ooxml import (P, A, C, R, CT, PKG, scoped, page, next_id, handle, color, solid,
                              node, transform, write, parse, relations)

def workbook(labels,values,unit):
    return _workbook([['Category', unit], *zip(labels, values)])


def _column(number):
    result = ''
    while number:
        number, digit = divmod(number-1, 26)
        result = chr(65+digit) + result
    return result


def _workbook(rows):
    ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main';sheet=E.Element('{'+ns+'}worksheet',nsmap={None:ns});data=node(sheet,ns,'sheetData')
    for i,row in enumerate(rows,1):
        record=node(data,ns,'row',r=i)
        for n,value in enumerate(row,1):
            if value is None:continue
            col=_column(n)
            cell=node(record,ns,'c',r=col+str(i),t='n' if isinstance(value,(int,float)) else 'inlineStr')
            if isinstance(value,(int,float)):node(cell,ns,'v').text=str(value)
            else:node(node(cell,ns,'is'),ns,'t').text=value
    content=E.Element('{'+CT+'}Types',nsmap={None:CT});node(content,CT,'Default',Extension='rels',ContentType='application/vnd.openxmlformats-package.relationships+xml');node(content,CT,'Default',Extension='xml',ContentType='application/xml')
    for part,kind in [('/xl/workbook.xml','sheet.main'),('/xl/worksheets/sheet1.xml','worksheet')]:node(content,CT,'Override',PartName=part,ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.'+kind+'+xml')
    book=E.Element('{'+ns+'}workbook',nsmap={None:ns,'r':R});s=node(node(book,ns,'sheets'),ns,'sheet',name='Data',sheetId=1);s.set('{'+R+'}id','rId1')
    package=E.Element('{'+PKG+'}Relationships',nsmap={None:PKG});node(package,PKG,'Relationship',Id='rId1',Type=R+'/officeDocument',Target='xl/workbook.xml')
    links=E.Element('{'+PKG+'}Relationships',nsmap={None:PKG});node(links,PKG,'Relationship',Id='rId1',Type=R+'/worksheet',Target='worksheets/sheet1.xml')
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w',zipfile.ZIP_DEFLATED) as z:
        for name,xml in [('[Content_Types].xml',content),('_rels/.rels',package),('xl/workbook.xml',book),('xl/_rels/workbook.xml.rels',links),('xl/worksheets/sheet1.xml',sheet)]:z.writestr(name,E.tostring(xml,encoding='UTF-8',xml_declaration=True))
    return stream.getvalue()

def add_bar_chart(workspace,number,labels,values,unit,colors,box,*,font_family,font_size,east_asian_font_family=None):
    if not labels or len(labels)!=len(values) or len(labels)!=len(colors) or any(not isinstance(x,str) or not x.strip() for x in labels) or not isinstance(unit,str) or not unit.strip():raise ValueError('Specify categories, one unit and matching series values/colors')
    if any(type(v) not in (int,float) or not math.isfinite(v) or v<0 for v in values) or max(values)<=0:raise ValueError('Use finite nonnegative values; negative/stacked charts require a different explicit implementation')
    if not font_family or not math.isfinite(font_size) or font_size<=0:raise ValueError('Specify chart typography')
    if east_asian_font_family is not None and (not isinstance(east_asian_font_family,str) or not east_asian_font_family.strip()):raise ValueError('Specify an actual East Asian chart font family')
    east_asian_font_family=east_asian_font_family or font_family
    def chart_text(parent):
        tx=node(parent,C,'txPr');node(tx,A,'bodyPr');node(tx,A,'lstStyle');p=node(tx,A,'p');pr=node(node(p,A,'pPr'),A,'defRPr',sz=round(font_size*100));node(pr,A,'latin',typeface=font_family);node(pr,A,'ea',typeface=east_asian_font_family);node(pr,A,'cs',typeface=font_family);node(p,A,'endParaRPr',sz=round(font_size*100))
    colors=[color(c) for c in colors]
    chart=E.Element('{'+C+'}chartSpace',nsmap={'c':C,'a':A,'r':R});node(chart,C,'lang',val='en-US')
    actual=node(chart,C,'chart');plot=node(actual,C,'plotArea');node(plot,C,'layout');bars=node(plot,C,'barChart');node(bars,C,'barDir',val='bar');node(bars,C,'grouping',val='clustered');series=node(bars,C,'ser');node(series,C,'idx',val=0);node(series,C,'order',val=0);node(node(series,C,'tx'),C,'v').text=unit
    for i,c in enumerate(colors):point=node(series,C,'dPt');node(point,C,'idx',val=i);solid(node(point,C,'spPr'),c)
    for kind,tag,formula,data in [('cat','strRef',f'Data!$A$2:$A${len(labels)+1}',labels),('val','numRef',f'Data!$B$2:$B${len(values)+1}',values)]:
        ref=node(node(series,C,kind),C,tag);node(ref,C,'f').text=formula;cache=node(ref,C,'strCache' if kind=='cat' else 'numCache')
        if kind=='val':node(cache,C,'formatCode').text='0.##'
        node(cache,C,'ptCount',val=len(data))
        for i,v in enumerate(data):node(node(cache,C,'pt',idx=i),C,'v').text=str(v)
    dl=node(bars,C,'dLbls');chart_text(dl);node(dl,C,'dLblPos',val='outEnd');node(dl,C,'showLegendKey',val=0);node(dl,C,'showVal',val=1);node(dl,C,'showCatName',val=0);node(dl,C,'showSerName',val=0)
    node(bars,C,'gapWidth',val=70);node(bars,C,'axId',val=101);node(bars,C,'axId',val=102)
    for typ,ident,cross,pos in [('catAx',101,102,'l'),('valAx',102,101,'b')]:
        axis=node(plot,C,typ);node(axis,C,'axId',val=ident);scale=node(axis,C,'scaling');node(scale,C,'orientation',val='maxMin' if typ=='catAx' else 'minMax')
        if typ=='valAx':node(scale,C,'max',val=max(values)*1.15);node(scale,C,'min',val=0)
        node(axis,C,'delete',val=0);node(axis,C,'axPos',val=pos);node(axis,C,'majorTickMark',val='none');node(axis,C,'minorTickMark',val='none');node(axis,C,'tickLblPos',val='nextTo')
        chart_text(axis)
        node(axis,C,'crossAx',val=cross);node(axis,C,'crosses',val='autoZero')
        if typ=='valAx':node(axis,C,'crossBetween',val='between')
    node(actual,C,'plotVisOnly',val=1)
    chart_text(chart)
    result = _store(workspace, number, box, 'Editable '+unit+' chart', chart, workbook(labels,values,unit))
    return {**result, 'unit': unit, 'baseline': 0}


def _store(workspace, number, box, name, chart, sheet):
    if __package__:
        from .native_tables import graphic_frame
    else:
        from native_tables import graphic_frame
    root, path, tree, shapes = page(workspace, number)
    ident = next_id(tree)
    data = graphic_frame(shapes, ident, box, name, C)
    folder=scoped(root,'ppt/charts');folder.mkdir(exist_ok=True);n=1
    while ((folder/f'chart{n}.xml').exists() or (root/f'ppt/embeddings/chart{n}.xlsx').exists() or
           (folder/f'_rels/chart{n}.xml.rels').exists()):n+=1
    stem=f'chart{n}';rid='rIdChart'+uuid.uuid4().hex
    ed=node(chart,C,'externalData');ed.set('{'+R+'}id','rIdWorkbook');node(ed,C,'autoUpdate',val=0)
    write(folder/(stem+'.xml'),chart)
    embeddings=scoped(root,'ppt/embeddings');embeddings.mkdir(exist_ok=True);(embeddings/(stem+'.xlsx')).write_bytes(sheet)
    links=E.Element('{'+PKG+'}Relationships',nsmap={None:PKG});node(links,PKG,'Relationship',Id='rIdWorkbook',Type=R+'/package',Target='../embeddings/'+stem+'.xlsx');write(folder/'_rels'/(stem+'.xml.rels'),links)
    relpath,rels=relations(root,path);node(rels.getroot(),PKG,'Relationship',Id=rid,Type=R+'/chart',Target='../charts/'+stem+'.xml')
    node(data,C,'chart').set('{'+R+'}id',rid)
    types=parse(scoped(root,'[Content_Types].xml'));node(types.getroot(),CT,'Override',PartName='/ppt/charts/'+stem+'.xml',ContentType='application/vnd.openxmlformats-officedocument.drawingml.chart+xml')
    if not any(x.get('Extension')=='xlsx' for x in types.getroot()):node(types.getroot(),CT,'Default',Extension='xlsx',ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    write(path,tree);write(relpath,rels);write(scoped(root,'[Content_Types].xml'),types)
    return {**handle(workspace,number,ident),'chart':'ppt/charts/'+stem+'.xml','workbook':'ppt/embeddings/'+stem+'.xlsx'}


def _reference(parent, kind, column, values, *, strings=False, first=2):
    ref = node(node(parent, C, kind), C, 'strRef' if strings else 'numRef')
    start = f'Data!${column}${first}'
    node(ref, C, 'f').text = start if len(values) == 1 else f'{start}:${column}${first+len(values)-1}'
    cache = node(ref, C, 'strCache' if strings else 'numCache')
    if not strings:
        node(cache, C, 'formatCode').text = 'General'
    node(cache, C, 'ptCount', val=len(values))
    for idx, value in enumerate(values):
        if value is not None:
            node(node(cache, C, 'pt', idx=idx), C, 'v').text = str(value)


def _chart_font(parent, font, east, size, ink):
    tx = node(parent, C, 'txPr')
    node(tx, A, 'bodyPr')
    node(tx, A, 'lstStyle')
    p = node(tx, A, 'p')
    pr = node(node(p, A, 'pPr'), A, 'defRPr', sz=round(size*100))
    solid(pr, ink)
    for k, family in [('latin', font), ('ea', east), ('cs', font)]:
        node(pr, A, k, typeface=family)
    node(p, A, 'endParaRPr', lang='en-US')


def _finite(value):
    return type(value) in (float, int) and math.isfinite(value)


def add_chart(workspace, number, *, kind, series, box, font_family, categories=None,
              east_asian_font_family=None, font_size=10, unit='', show_values=True, show_legend=None,
              axis_min=None, axis_max=None, grid_ink='E2E8F0', axis_ink='64748B', text_ink='1E293B',
              horizontal=False, smooth=False, marker=True, name='Native chart'):
    from itertools import zip_longest
    tags = {'bar':'barChart', 'stacked_bar':'barChart', 'line':'lineChart', 'scatter':'scatterChart'}
    if kind not in tags or not isinstance(series, list) or not series:
        raise ValueError('Specify chart kind and nonempty series')
    if any(not isinstance(v, str) or not v.strip() for v in (font_family, name)) or not isinstance(unit, str):
        raise ValueError('Invalid chart typography, unit or name')
    if east_asian_font_family is not None and (not isinstance(east_asian_font_family, str) or not east_asian_font_family.strip()):
        raise ValueError('Invalid chart East Asian typeface')
    if not _finite(font_size) or not 1 <= round(font_size*100) <= 400000:
        raise ValueError('Invalid chart font size')
    if any(type(v) is not bool for v in (show_values, horizontal, smooth, marker)) or (
            show_legend is not None and type(show_legend) is not bool):
        raise ValueError('Chart switches must be boolean')
    if any(v is not None and not _finite(v) for v in (axis_min, axis_max)) or (
            axis_min is not None and axis_max is not None and axis_min >= axis_max):
        raise ValueError('Chart axis limits must be finite and increasing')
    scatter = kind == 'scatter'
    bars = kind in ('bar', 'stacked_bar')
    if not scatter and (not isinstance(categories, list) or not categories or
                        any(not isinstance(v, str) or not v.strip() for v in categories)):
        raise ValueError('Specify nonempty chart categories')
    for ink in (grid_ink, axis_ink, text_ink):
        color(ink)
    columns = [] if scatter else [['Category', *categories]]
    chart = E.Element(f'{{{C}}}chartSpace', nsmap={'c':C, 'a':A, 'r':R})
    actual = node(chart, C, 'chart')
    plot = node(actual, C, 'plotArea')
    graph = node(plot, C, tags[kind])
    if bars:
        node(graph, C, 'barDir', val='bar' if horizontal else 'col')
    if scatter:
        node(graph, C, 'scatterStyle', val=('smoothMarker' if marker else 'smooth') if smooth else
             ('marker' if marker else 'line'))
    else:
        node(graph, C, 'grouping', val={'line':'standard', 'bar':'clustered', 'stacked_bar':'stacked'}[kind])
    for idx, spec in enumerate(series):
        if not isinstance(spec, dict) or not isinstance(spec.get('name'), str) or not spec['name'].strip():
            raise ValueError('Each chart series needs a name')
        ink = color(spec.get('color'))
        values = spec.get('y' if scatter else 'values')
        x = spec.get('x') if scatter else categories
        if (not isinstance(values, list) or not values or not isinstance(x, list) or len(x) != len(values)
                or any(not _finite(v) for v in values if scatter or v is not None)
                or (scatter and any(not _finite(v) for v in x))):
            raise ValueError('Series lengths and finite values must match')
        if scatter:
            columns.append([spec['name']+' X', *x])
        columns.append([spec['name'], *values])
        col = _column(len(columns))
        ser = node(graph, C, 'ser')
        node(ser, C, 'idx', val=idx)
        node(ser, C, 'order', val=idx)
        _reference(ser, 'tx', col, [spec['name']], strings=True, first=1)
        sp = node(ser, C, 'spPr')
        if bars:
            solid(sp, ink)
        else:
            line = node(sp, A, 'ln', w=25400)
            if scatter and marker and not smooth:
                node(line, A, 'noFill')
            else:
                solid(line, ink)
            mk = node(ser, C, 'marker')
            node(mk, C, 'symbol', val='circle' if marker else 'none')
            if marker:
                node(mk, C, 'size', val=5)
                solid(node(mk, C, 'spPr'), ink)
        _reference(ser, 'xVal' if scatter else 'cat', _column(len(columns)-1) if scatter else 'A', x,
                   strings=not scatter)
        _reference(ser, 'yVal' if scatter else 'val', col, values)
        if not bars:
            node(ser, C, 'smooth', val=int(smooth))
    if show_values:
        labels = node(graph, C, 'dLbls')
        if unit:
            node(labels, C, 'numFmt', formatCode='0.##" '+unit.replace('"','""')+'"', sourceLinked=0)
        node(labels, C, 'showVal', val=1)
    if kind == 'stacked_bar':
        node(graph, C, 'overlap', val=100)
    for ident in (101, 102):
        node(graph, C, 'axId', val=ident)
    for ident, cross, typ, pos in [(101,102,'valAx' if scatter else 'catAx','l' if bars and horizontal else 'b'),
                                   (102,101,'valAx','b' if bars and horizontal else 'l')]:
        axis = node(plot, C, typ)
        node(axis, C, 'axId', val=ident)
        scale = node(axis, C, 'scaling')
        node(scale, C, 'orientation', val='minMax')
        if ident == 102:
            for tag, limit in [('max', axis_max), ('min', axis_min)]:
                if limit is not None:
                    node(scale, C, tag, val=limit)
        node(axis, C, 'axPos', val=pos)
        if ident == 102:
            grid = node(axis, C, 'majorGridlines')
            solid(node(node(grid, C, 'spPr'), A, 'ln'), grid_ink)
            if unit:
                node(axis, C, 'numFmt', formatCode='0.##" '+unit.replace('"','""')+'"', sourceLinked=0)
        node(axis, C, 'tickLblPos', val='nextTo')
        solid(node(node(axis, C, 'spPr'), A, 'ln'), axis_ink)
        node(axis, C, 'crossAx', val=cross)
        node(axis, C, 'crosses', val='autoZero')
    if show_legend if show_legend is not None else len(series) > 1:
        node(node(actual, C, 'legend'), C, 'legendPos', val='r')
    node(actual, C, 'plotVisOnly', val=1)
    node(actual, C, 'dispBlanksAs', val='gap')
    _chart_font(chart, font_family, east_asian_font_family or font_family, font_size, text_ink)
    return _store(workspace, number, box, name, chart, _workbook(zip_longest(*columns)))

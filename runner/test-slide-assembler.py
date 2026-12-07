import hashlib
import io
import posixpath
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from lxml import etree as E
from PIL import Image

import office_policy
import slide_assembler as assembler
import user_pages
from canvas_snapshot import NS, native_pages

SKILL = Path(__file__).resolve().parents[1]/'pptx-agent/skills/pptx'
sys.path.append(str(SKILL/'scripts'))
from pptx_core.validator import validate

BLANK = (SKILL/'assets/blank.pptx').read_bytes()
P, A, R = [NS[k] for k in ('p', 'a', 'r')]
C = 'http://schemas.openxmlformats.org/drawingml/2006/chart'
S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
PR = 'http://schemas.openxmlformats.org/package/2006/relationships'
CT = user_pages.CT
MIME = 'application/vnd.openxmlformats-officedocument.'


def el(ns, tag, **attrs):
    return E.Element('{'+ns+'}'+tag, attrib=attrs)


def child(parent, ns, tag, **attrs):
    n = el(ns, tag, **attrs)
    parent.append(n)
    return n


def parts(data):
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        return {n: package.read(n) for n in package.namelist()}


def packed(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as package:
        for n, v in files.items():
            package.writestr(n, E.tostring(v) if isinstance(v, E._Element) else v)
    return out.getvalue()


def links(*rows):
    root = el(PR, 'Relationships')
    for rid, kind, target in rows:
        child(root, PR, 'Relationship', Id=rid, Type=R+'/'+kind, Target=target)
    return root


def typ(root, part, mime):
    child(root, CT, 'Override', PartName='/'+part, ContentType=mime)


def workbook():
    types = el(CT, 'Types')
    child(types, CT, 'Default', Extension='rels', ContentType='application/vnd.openxmlformats-package.relationships+xml')
    book = el(S, 'workbook')
    child(child(book, S, 'sheets'), S, 'sheet', name='Data', sheetId='1').set('{'+R+'}id', 'rId1')
    sheet = el(S, 'worksheet')
    row = child(child(sheet, S, 'sheetData'), S, 'row', r='1')
    child(child(row, S, 'c', r='A1'), S, 'v').text = '7'
    typ(types, 'xl/workbook.xml', MIME+'spreadsheetml.sheet.main+xml')
    typ(types, 'xl/worksheets/sheet1.xml', MIME+'spreadsheetml.worksheet+xml')
    return packed({'[Content_Types].xml': types, '_rels/.rels': links(('rId1', 'officeDocument', 'xl/workbook.xml')),
                   'xl/workbook.xml': book, 'xl/worksheets/sheet1.xml': sheet,
                   'xl/_rels/workbook.xml.rels': links(('rId1', 'worksheet', 'worksheets/sheet1.xml'))})


def shape(group, kind, ident):
    node = child(group, P, kind)
    label = {'sp': 'Sp', 'pic': 'Pic', 'graphicFrame': 'GraphicFrame'}[kind]
    nv = child(node, P, 'nv'+label+'Pr')
    prop = child(nv, P, 'cNvPr', id=str(ident), name=f'{kind} {ident}')
    child(nv, P, 'cNv'+label+'Pr')
    child(nv, P, 'nvPr')
    return node, prop


def text_box(node, value):
    body = child(node, P, 'txBody')
    child(body, A, 'bodyPr')
    child(body, A, 'lstStyle')
    child(child(child(body, A, 'p'), A, 'r'), A, 't').text = value


def group_in(root):
    common = child(root, P, 'cSld')
    group = child(common, P, 'spTree')
    nv = child(group, P, 'nvGrpSpPr')
    child(nv, P, 'cNvPr', id='1', name='')
    child(nv, P, 'cNvGrpSpPr')
    child(nv, P, 'nvPr')
    child(group, P, 'grpSpPr')
    return group


def rich_page(label='Original', color='navy'):
    files = parts(BLANK)
    slide = E.fromstring(files['ppt/slides/slide1.xml'])
    group = slide.find('p:cSld/p:spTree', NS)
    vector, prop = shape(group, 'sp', 2)
    child(prop, A, 'hlinkClick').set('{'+R+'}id', 'link')
    geom = child(child(vector, P, 'spPr'), A, 'custGeom')
    path = child(child(geom, A, 'pathLst'), A, 'path', w='100', h='100')
    for command, x, y in [('moveTo', '0', '0'), ('lnTo', '100', '0'), ('lnTo', '100', '100')]:
        child(child(path, A, command), A, 'pt', x=x, y=y)
    child(path, A, 'close')
    text_box(vector, label)
    pic, _ = shape(group, 'pic', 3)
    fill = child(pic, P, 'blipFill')
    child(fill, A, 'blip').set('{'+R+'}embed', 'picture')
    child(child(fill, A, 'stretch'), A, 'fillRect')
    child(child(child(pic, P, 'spPr'), A, 'prstGeom', prst='rect'), A, 'avLst')
    frame, _ = shape(group, 'graphicFrame', 4)
    trans = child(frame, P, 'xfrm')
    child(trans, A, 'off', x='100', y='100')
    child(trans, A, 'ext', cx='1000000', cy='1000000')
    graph = child(child(frame, A, 'graphic'), A, 'graphicData', uri=C)
    child(graph, C, 'chart').set('{'+R+'}id', 'chart')

    timing = child(slide, P, 'timing')
    par = child(child(timing, P, 'tnLst'), P, 'par')
    root = child(par, P, 'cTn', id='1', dur='indefinite', nodeType='tmRoot')
    effect = child(child(root, P, 'childTnLst'), P, 'animEffect', transition='in', filter='fade')
    behavior = child(effect, P, 'cBhvr')
    node = child(behavior, P, 'cTn', id='2', dur='500', nodeType='clickEffect')
    cond = child(child(node, P, 'stCondLst'), P, 'cond', evt='onClick', delay='0')
    child(child(cond, P, 'tgtEl'), P, 'spTgt', spid='2')
    child(child(behavior, P, 'tgtEl'), P, 'spTgt', spid='2')

    types = E.fromstring(files['[Content_Types].xml'])
    slide_rels = E.fromstring(files['ppt/slides/_rels/slide1.xml.rels'])
    for rid, kind, name in [('chart', 'chart', '../charts/chart1.xml'), ('notes', 'notesSlide', '../notesSlides/notesSlide1.xml'),
                            ('picture', 'image', '../media/image1.png')]:
        child(slide_rels, PR, 'Relationship', Id=rid, Type=R+'/'+kind, Target=name)
    child(slide_rels, PR, 'Relationship', Id='link', Type=R+'/hyperlink', TargetMode='External', Target='https://example.org/')
    png = io.BytesIO()
    Image.new('RGB', (24, 16), color).save(png, 'PNG')
    files['ppt/media/image1.png'] = png.getvalue()
    chart = el(C, 'chartSpace')
    plot = child(child(chart, C, 'chart'), C, 'plotArea')
    pie = child(plot, C, 'pieChart')
    series = child(pie, C, 'ser')
    child(series, C, 'idx', val='0')
    child(series, C, 'order', val='0')
    child(child(child(series, C, 'val'), C, 'numRef'), C, 'f').text = 'Data!$A$1'
    child(chart, C, 'externalData').set('{'+R+'}id', 'book')
    files['ppt/charts/chart1.xml'] = chart
    files['ppt/charts/_rels/chart1.xml.rels'] = links(('book', 'package', '../embeddings/data.xlsx'))
    for label_style, tag in [('style', 'chartStyle'), ('colors', 'colorStyle')]:
        name = label_style+'1.xml'
        cs = 'http://schemas.microsoft.com/office/drawing/2012/chartStyle'
        files['ppt/charts/'+name] = el(cs, tag, id='100')
        child(files['ppt/charts/_rels/chart1.xml.rels'], PR, 'Relationship', Id=label_style,
              Type='http://schemas.microsoft.com/office/2011/relationships/'+('chartColorStyle' if tag == 'colorStyle' else tag), Target=name)
        typ(types, 'ppt/charts/'+name, 'application/vnd.ms-office.'+('chartcolorstyle' if tag == 'colorStyle' else 'chartstyle')+'+xml')
    files['ppt/embeddings/data.xlsx'] = workbook()
    typ(types, 'ppt/charts/chart1.xml', MIME+'drawingml.chart+xml')
    child(types, CT, 'Default', Extension='xlsx', ContentType=MIME+'spreadsheetml.sheet')
    child(types, CT, 'Default', Extension='png', ContentType='image/png')
    for root_tag, directory, stem in [('notes', 'notesSlides', 'notesSlide'), ('notesMaster', 'notesMasters', 'notesMaster')]:
        root = el(P, root_tag)
        group = group_in(root)
        if root_tag == 'notes':
            note, _ = shape(group, 'sp', 2)
            child(note, P, 'spPr')
            text_box(note, 'Notes '+label)
            child(child(root, P, 'clrMapOvr'), A, 'masterClrMapping')
        else:
            root.append(E.fromstring(files['ppt/slideMasters/slideMaster1.xml']).find('p:clrMap', NS))
        part = f'ppt/{directory}/{stem}1.xml'
        files[part] = root
        typ(types, part, MIME+'presentationml.'+stem+'+xml')
    files['ppt/notesSlides/_rels/notesSlide1.xml.rels'] = links(('rId1', 'slide', '../slides/slide1.xml'),
                                                               ('rId2', 'notesMaster', '../notesMasters/notesMaster1.xml'))
    files['ppt/notesMasters/_rels/notesMaster1.xml.rels'] = links(('rId1', 'theme', '../theme/theme1.xml'))
    pres = E.fromstring(files['ppt/presentation.xml'])
    master_ids = el(P, 'notesMasterIdLst')
    child(master_ids, P, 'notesMasterId').set('{'+R+'}id', 'notesMaster')
    pres.insert(1, master_ids)
    pres_rel = E.fromstring(files['ppt/_rels/presentation.xml.rels'])
    child(pres_rel, PR, 'Relationship', Id='notesMaster', Type=R+'/notesMaster', Target='notesMasters/notesMaster1.xml')
    files.update({'ppt/slides/slide1.xml': slide, 'ppt/slides/_rels/slide1.xml.rels': slide_rels,
                  '[Content_Types].xml': types, 'ppt/presentation.xml': pres, 'ppt/_rels/presentation.xml.rels': pres_rel})
    return packed(files)


def validated(test, data):
    office_policy.validate_delivery(data, single_file=True)
    with tempfile.TemporaryDirectory() as temp:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            test.assertEqual(len(z.namelist()), len(set(z.namelist())))
            z.extractall(temp)
        test.assertEqual(validate(Path(temp), level=2).errors, [])


class AssemblerTest(unittest.TestCase):
    def test_all_counts_and_determinism(self):
        for count in range(1, 51):
            with self.subTest(count=count):
                data = assembler.init_master_skeleton(BLANK, count)
                p = parts(data)
                ids = E.fromstring(p['ppt/presentation.xml']).findall('p:sldIdLst/p:sldId', NS)
                self.assertEqual([int(i.get('id')) for i in ids], list(range(256, 256+count)))
                self.assertEqual(len({i.get('{'+R+'}id') for i in ids}), count)
                self.assertEqual(sum(n.startswith('ppt/slides/_rels/') for n in p), count)
                self.assertEqual(sum(posixpath.dirname(n) == 'ppt/slideMasters' for n in p), 1)
                validated(self, data)
        self.assertEqual(data, assembler.init_master_skeleton(bytearray(BLANK), 50))
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertTrue(all(i.date_time == (1980, 1, 1, 0, 0, 0) and i.compress_type == 8 for i in z.infolist()))

    def test_seed_and_fonts(self):
        data = assembler.init_master_skeleton(rich_page(), 4, theme_fonts=('Aptos', '思源黑体'))
        p = parts(data)
        self.assertFalse(any('/notesSlides/' in n or '/charts/' in n for n in p))
        for elname in ('majorFont', 'minorFont'):
            fonts = E.fromstring(p['ppt/theme/theme1.xml']).find('.//a:'+elname, NS)
            self.assertEqual([fonts.find(tag, NS).get('typeface') for tag in ('a:latin', 'a:ea', 'a:font[@script="Hans"]')],
                             ['Aptos', '思源黑体', '思源黑体'])
        seed = assembler.make_single_slide_seed(assembler.graft_single_slide(data, rich_page(), 4), 4)
        validated(self, seed)
        self.assertEqual(len(native_pages(seed)), 1)
        self.assertEqual(parts(seed)['ppt/theme/theme1.xml'], p['ppt/theme/theme1.xml'])
        self.assertFalse(E.fromstring(parts(seed)['ppt/slides/slide1.xml']).findall('.//p:sp', NS))
        self.assertEqual(parts(seed)['ppt/slideMasters/slideMaster1.xml'], p['ppt/slideMasters/slideMaster1.xml'])

    def test_deep_graft_and_replacement(self):
        src = rich_page()
        validated(self, src)
        data = assembler.init_master_skeleton(BLANK, 3)
        data = assembler.graft_single_slide(data, src, 1)
        before = parts(data)
        ids = [user_pages.fingerprint(data, i) for i in (1, 3)]
        result = assembler.graft_single_slide(data, rich_page('Second', 'green'), 2)
        result = assembler.graft_single_slide(result, data, 2, source_page=1, namespace_prefix='second')
        validated(self, result)
        p = parts(result)
        self.assertEqual([user_pages.fingerprint(result, i) for i in (1, 3)], ids)
        self.assertEqual(user_pages.content_fingerprint(result, 2), user_pages.content_fingerprint(src, 1))
        for name, raw in before.items():
            if name not in ('[Content_Types].xml', 'ppt/slides/slide2.xml', 'ppt/slides/_rels/slide2.xml.rels'):
                self.assertEqual(p[name], raw, name)
        self.assertEqual(p['ppt/slides/slide2.xml'], parts(src)['ppt/slides/slide1.xml'])
        for folder, count in [('media', 2), ('charts', 6), ('embeddings', 2), ('notesMasters', 1), ('notesSlides', 2)]:
            self.assertEqual(sum(posixpath.dirname(n) == 'ppt/'+folder for n in p), count, folder)
        for rel in E.fromstring(p['ppt/notesSlides/_rels/notesSlide2.xml.rels']):
            if rel.get('Type').endswith('/slide'):
                self.assertEqual(rel.get('Target'), '../slides/slide2.xml')
        more = assembler.graft_single_slide(data, result, 3, source_page=2)
        validated(self, more)
        self.assertEqual(user_pages.content_fingerprint(more, 3), user_pages.content_fingerprint(result, 2))

    def test_media_inventory_and_exclusions(self):
        data = assembler.graft_single_slide(assembler.init_master_skeleton(BLANK, 2), rich_page(), 2)
        p = parts(data)
        p['ppt/media/orphan.png'] = b'excluded'
        rels = E.fromstring(p['ppt/slides/_rels/slide2.xml.rels'])
        child(rels, PR, 'Relationship', Id='unused', Type=R+'/image', Target='../media/orphan.png')
        p['ppt/slides/_rels/slide2.xml.rels'] = rels
        rows = assembler.extract_used_media(packed(p))
        self.assertEqual(len(rows), 1)
        image = parts(rich_page())['ppt/media/image1.png']
        self.assertEqual(rows, [dict(page=2, file='ppt/media/p02-'+hashlib.sha256(image).hexdigest()[:12]+'-image1.png',
                                     sha256=hashlib.sha256(image).hexdigest(), bytes=len(image))])
        self.assertEqual(assembler.extract_used_media(data, exclude_pages={2}), [])

    def test_duplicate_shape_ids_and_safe_xml(self):
        p = parts(rich_page())
        slide = E.fromstring(p['ppt/slides/slide1.xml'])
        slide.find('.//p:pic/p:nvPicPr/p:cNvPr', NS).set('id', '2')
        p['ppt/slides/slide1.xml'] = slide
        result = assembler.graft_single_slide(BLANK, packed(p), 1)
        validated(self, result)
        tree = E.fromstring(parts(result)['ppt/slides/slide1.xml'])
        self.assertEqual(tree.xpath('.//p:spTgt/@spid', namespaces=NS), ['2', '2'])
        self.assertEqual(tree.find('.//p:sp/p:nvSpPr/p:cNvPr', NS).get('id'), '2')
        # The root group and the animated vector now share ID 1. Both
        # click condition and effect must follow the vector's repaired ID.
        slide.find('.//p:sp/p:nvSpPr/p:cNvPr', NS).set('id', '1')
        for ref in slide.iter('{'+P+'}spTgt'):
            ref.set('spid', '1')
        result = assembler.graft_single_slide(BLANK, packed(p), 1)
        validated(self, result)
        tree = E.fromstring(parts(result)['ppt/slides/slide1.xml'])
        repaired = tree.find('.//p:sp/p:nvSpPr/p:cNvPr', NS).get('id')
        self.assertNotEqual(repaired, '1')
        self.assertEqual(tree.xpath('.//p:spTgt/@spid', namespaces=NS), [repaired, repaired])
        p['ppt/slides/slide1.xml'] = b'<!DOCTYPE sld><sld/>'
        with self.assertRaises(ValueError):
            assembler.graft_single_slide(BLANK, packed(p), 1)

    def test_slide_navigation_and_logical_page_order(self):
        master = assembler.init_master_skeleton(BLANK, 3)
        src = parts(assembler.graft_single_slide(master, rich_page(), 2))
        pres = E.fromstring(src['ppt/presentation.xml'])
        listing = pres.find('p:sldIdLst', NS)
        listing.insert(0, listing[1])
        src['ppt/presentation.xml'] = pres
        rels = E.fromstring(src['ppt/slides/_rels/slide2.xml.rels'])
        child(rels, PR, 'Relationship', Id='go', Type=R+'/slide', Target='slide1.xml')
        src['ppt/slides/_rels/slide2.xml.rels'] = rels
        slide = E.fromstring(src['ppt/slides/slide2.xml'])
        click = slide.find('.//a:hlinkClick', NS)
        click.set('{'+R+'}id', 'go')
        click.set('action', 'ppaction://hlinksldjump')
        src['ppt/slides/slide2.xml'] = slide
        result = assembler.graft_single_slide(master, packed(src), 3)
        validated(self, result)
        rels = E.fromstring(parts(result)['ppt/slides/_rels/slide3.xml.rels'])
        self.assertEqual(rels.find('{*}Relationship[@Id="go"]').get('Target'), 'slide2.xml')
        with self.assertRaisesRegex(ValueError, 'navigation'):
            assembler.graft_single_slide(BLANK, packed(src), 1)

    def test_custom_layout_and_template_page_metadata(self):
        source = parts(BLANK)
        layout = 'ppt/slideLayouts/slideLayout7.xml'
        node = E.fromstring(source[layout])
        node.set('type', 'cust')
        node.find('p:cSld', NS).set('name', 'Distinct custom layout')
        source[layout] = node
        data = assembler.init_master_skeleton(packed(source), 1, theme_fonts=('Other', '其他'))
        result = assembler.graft_single_slide(assembler.init_master_skeleton(BLANK, 3), data, 2)
        validated(self, result)
        self.assertEqual(len(E.fromstring(parts(result)['ppt/presentation.xml']).findall('p:sldMasterIdLst/p:sldMasterId', NS)), 2)
        result = assembler.graft_single_slide(result, data, 3)
        self.assertEqual(sum(posixpath.dirname(n) == 'ppt/slideMasters' for n in parts(result)), 2)
        pkg = parts(result)
        app = E.fromstring(pkg['docProps/app.xml'])
        slides = app.find('{*}Slides')
        if slides is None:
            slides = child(app, E.QName(app).namespace, 'Slides')
        slides.text = '3'
        pkg['docProps/app.xml'] = app
        seed = assembler.make_single_slide_seed(packed(pkg), 2)
        validated(self, seed)
        seed_parts = parts(seed)
        self.assertEqual(sum(posixpath.dirname(n) == 'ppt/slideMasters' for n in seed_parts), 1)
        self.assertEqual(E.fromstring(seed_parts['docProps/app.xml']).find('{*}Slides').text, '1')

    def test_graphic_frames_math_and_diagram_dependencies(self):
        files = parts(BLANK)
        slide = E.fromstring(files['ppt/slides/slide1.xml'])
        group = slide.find('p:cSld/p:spTree', NS)
        def graphic(ident, uri):
            frame, _ = shape(group, 'graphicFrame', ident)
            xfrm = child(frame, P, 'xfrm')
            child(xfrm, A, 'off', x='0', y='0')
            child(xfrm, A, 'ext', cx='3000000', cy='2000000')
            return child(child(frame, A, 'graphic'), A, 'graphicData', uri=uri)

        table = child(graphic(2, 'http://schemas.openxmlformats.org/drawingml/2006/table'), A, 'tbl')
        child(table, A, 'tblPr')
        child(child(table, A, 'tblGrid'), A, 'gridCol', w='3000000')
        cell = child(child(table, A, 'tr', h='2000000'), A, 'tc')
        body = child(cell, A, 'txBody')
        child(body, A, 'bodyPr')
        child(body, A, 'lstStyle')
        math = 'http://schemas.openxmlformats.org/officeDocument/2006/math'
        wrapper = child(child(body, A, 'p'), 'http://schemas.microsoft.com/office/drawing/2010/main', 'm')
        child(child(child(wrapper, math, 'oMath'), math, 'r'), math, 't').text = 'x + y'
        child(cell, A, 'tcPr')

        dgm = 'http://schemas.openxmlformats.org/drawingml/2006/diagram'
        ids = child(graphic(3, dgm), dgm, 'relIds')
        rels = E.fromstring(files['ppt/slides/_rels/slide1.xml.rels'])
        types = E.fromstring(files['[Content_Types].xml'])
        for rid, tag, kind, stem in [('dm', 'dataModel', 'diagramData', 'data'),
                                     ('lo', 'layoutDef', 'diagramLayout', 'layout'),
                                     ('qs', 'styleDef', 'diagramQuickStyle', 'quickStyle'),
                                     ('cs', 'colorsDef', 'diagramColors', 'colors')]:
            ids.set('{'+R+'}'+rid, rid)
            root = el(dgm, tag)
            if rid == 'dm':
                child(child(root, dgm, 'ptLst'), dgm, 'pt', modelId='0', type='doc')
                child(root, dgm, 'cxnLst')
            else:
                root.set('uniqueId', 'urn:test:'+rid)
                child(root, dgm, 'title', val=stem)
                child(root, dgm, 'desc', val=stem)
                if rid == 'lo':
                    child(root, dgm, 'layoutNode', name='root')
            part = 'ppt/diagrams/'+stem+'1.xml'
            files[part] = root
            child(rels, PR, 'Relationship', Id=rid, Type=R+'/'+kind, Target='../diagrams/'+stem+'1.xml')
            typ(types, part, MIME+'drawingml.'+kind+'+xml')
        files['ppt/slides/slide1.xml'] = slide
        files['ppt/slides/_rels/slide1.xml.rels'] = rels
        files['[Content_Types].xml'] = types
        source = packed(files)
        result = assembler.graft_single_slide(assembler.init_master_skeleton(BLANK, 2), source, 2)
        validated(self, result)
        after = parts(result)
        self.assertEqual(after['ppt/slides/slide2.xml'], parts(source)['ppt/slides/slide1.xml'])
        for part in (n for n in files if n.startswith('ppt/diagrams/')):
            copied, = [n for n in after if n.startswith('ppt/diagrams/p02-') and n.endswith('-'+posixpath.basename(part))]
            self.assertEqual(after[copied], parts(source)[part])

    def test_invalid_inputs(self):
        for count in (True, 0, 51, 1.5):
            with self.assertRaises(ValueError):
                assembler.init_master_skeleton(BLANK, count)
        for fonts in ((), ('', 'A'), ('A\x7f', 'B'), ('a'*129, 'b')):
            with self.assertRaises(ValueError):
                assembler.init_master_skeleton(BLANK, 1, theme_fonts=fonts)
        for options in ({'target_page': True}, {'target_page': 1, 'source_page': 2},
                        {'target_page': 1, 'namespace_prefix': '../x'}):
            with self.assertRaises(ValueError):
                assembler.graft_single_slide(BLANK, BLANK, **options)
        p = parts(BLANK)
        pres = E.fromstring(p['ppt/presentation.xml'])
        pres.find('p:sldSz', NS).set('cx', str(int(pres.find('p:sldSz', NS).get('cx')) + 1))
        p['ppt/presentation.xml'] = pres
        validated(self, assembler.graft_single_slide(BLANK, packed(p), 1))
        # Custom background on a type="blank" layout must be preserved (never silently dropped).
        bg_src = parts(BLANK)
        lay_name = 'ppt/slideLayouts/slideLayout7.xml'
        lay_xml = E.fromstring(bg_src[lay_name])
        self.assertEqual(lay_xml.get('type'), 'blank')
        csld = lay_xml.find('p:cSld', NS)
        bg = E.Element('{' + P + '}bg')
        srgb = child(child(child(bg, P, 'bgPr'), A, 'solidFill'), A, 'srgbClr', val='123456')
        self.assertEqual(srgb.get('val'), '123456')
        csld.insert(0, bg)
        bg_src[lay_name] = lay_xml
        grafted_bg = assembler.graft_single_slide(assembler.init_master_skeleton(BLANK, 2), packed(bg_src), 1)
        validated(self, grafted_bg)
        g_parts = parts(grafted_bg)
        s1_rels = E.fromstring(g_parts['ppt/slides/_rels/slide1.xml.rels'])
        lay_target = next(r.get('Target') for r in s1_rels if (r.get('Type') or '').endswith('/slideLayout'))
        resolved_lay = posixpath.normpath(posixpath.join('ppt/slides', lay_target))
        self.assertIn(b'123456', g_parts[resolved_lay])
        p = parts(BLANK)
        pres = E.fromstring(p['ppt/presentation.xml'])
        pres.find('p:sldSz', NS).set('cy', '9000000')
        p['ppt/presentation.xml'] = pres
        with self.assertRaisesRegex(ValueError, '^Slide size mismatch$'):
            assembler.graft_single_slide(BLANK, packed(p), 1)
        p = parts(BLANK)
        rels = E.fromstring(p['ppt/slides/_rels/slide1.xml.rels'])
        child(rels, PR, 'Relationship', Id='external', Type=R+'/customXml', TargetMode='External', Target='https://example.org')
        p['ppt/slides/_rels/slide1.xml.rels'] = rels
        with self.assertRaises(ValueError):
            assembler.graft_single_slide(BLANK, packed(p), 1)

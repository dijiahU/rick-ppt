"""Real native packages; only the external renderer is replaced in unit tests."""
import json
from pathlib import Path
import re
from unittest import mock
import zipfile

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.util import Inches, Pt
import pytest

import candidate_save as tool
from deck_style import QUIET_EXAMPLE
from pptx_core.common import sha256
from pptx_core.package import unpack
from speaker_notes import set_notes

ENGLISH_SPEECH = ('Today we will look at why the process changed and how the team used the results '
                  'to make a better decision for the next round.')
CHINESE_SPEECH = ('今天我们先来看看这个变化如何影响整个团队，然后一起分析目前观察到的几个结果。'
                  '最后我会解释为什么我们决定调整原来的做法，以及下一次怎样判断调整有没有奏效。')
STYLE = {'register': 'restrained', 'colors': {'background': 'FFFFFF'}, 'quiet_system': QUIET_EXAMPLE}


@pytest.fixture
def task(tmp_path, deck):
    root = tmp_path.resolve()
    ws = unpack(deck, base=root / 'projects')
    slides = [{'id': f'p{n}', 'title': f'Page {n}', 'summary': 'Preserve the source.'} for n in range(1, 4)]
    (root / 'request.json').write_text(json.dumps({'mode': 'edit', 'pages': 3}))
    (root / 'outline.json').write_text(json.dumps({'title': 'Native source', 'purpose': 'Scoped edit', 'slides': slides}))
    (root / 'decision-plan.json').write_text(json.dumps({
        'version': 4, 'task': {'operation': 'edit', 'viewing': 'live', 'research': 'supplied_only'},
        'template_preservation': ['Preserve source parts and native objects.'],
        'design_direction': 'Preserve source.', 'references': [],
        'pages': [{'id': x['id'], 'behavior': 'static', 'assets': [{'route': 'none'}]} for x in slides]}))
    return root, ws


@pytest.fixture(autouse=True)
def conversion(monkeypatch):
    def render(source, directory, **kwargs):
        directory = Path(directory) / ('offline-' + sha256(source)[:12])
        directory.mkdir(parents=True, exist_ok=True)
        pages = []
        for n in range(1, kwargs.get('expected_pages', 3) + 1):
            path = directory / f'page-{n}.png'
            Image.new('RGB', (96, 54), 'white').save(path)
            pages.append(str(path))
        return {'ok': True, 'pages': pages, 'source_hash': sha256(source)}
    monkeypatch.setattr('pptx_core.renderer.render_package', render)


def save(task):
    root, ws = task
    return tool.save_candidate(root, ws.root, 'exports/chosen.pptx')


@pytest.fixture
def create_task(task):
    root, ws = task
    (root / 'request.json').write_text(json.dumps({'mode': 'create', 'pages': 3}))
    (root / 'deck-style.json').write_text(json.dumps(STYLE))
    path = root / 'decision-plan.json'
    plan = json.loads(path.read_text())
    plan['task']['operation'] = 'create'
    path.write_text(json.dumps(plan))
    return task


def test_create_requires_quiet_system_before_export(create_task):
    root, _ = create_task
    (root / 'deck-style.json').unlink()
    with mock.patch.object(tool, 'export') as export, pytest.raises(ValueError, match='quiet_system'):
        save(create_task)
    export.assert_not_called()
    assert not (root / 'delivery.json').exists()


@pytest.mark.parametrize('plain,mode,legacy,warning', [
    ([2, 3], 'create', False, [2, 3]),           # consecutive, exactly one quarter
    ([2, 4, 6], 'create', False, [2, 4, 6]),     # over one quarter, no consecutive pages
    ([1, 2, 4, 8], 'create', False, None),       # exact quarter, ignoring both endpoints
    ([2, 3], 'edit', False, None),
    ([2, 3], 'create', True, None),
])
def test_plain_page_warning_on_new_decks_only(tmp_path, plain, mode, legacy, warning):
    pres = Presentation()
    for number in range(1, 9):
        slide = pres.slides.add_slide(pres.slide_layouts[6])
        box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(2))
        run = box.text_frame.paragraphs[0].add_run()
        run.text = f'Page {number}'
        run.font.size = Pt(24 if number in plain else 60)
    source = tmp_path / 'source.pptx'
    pres.save(source)
    ws = unpack(source, base=tmp_path / 'projects')
    (tmp_path / 'request.json').write_text(json.dumps({'mode': mode, 'pages': 8}))
    if mode == 'create':
        for number in range(1, 9):
            set_notes(ws.root, number, ENGLISH_SPEECH)
        if not legacy:
            (tmp_path / 'deck-style.json').write_text(json.dumps(STYLE))
    result = tool.save_candidate(tmp_path, ws.root, 'exports/chosen.pptx', allow_legacy=legacy)
    assert result['ok']
    assert json.loads((tmp_path / 'delivery.json').read_text()) == result['candidate']
    if warning:
        assert result['plain_pages_warning'] == {'pages': warning, 'meaning':
            '这些页只有白底和小字。用 deck-style.json 的 quiet_system 给每页加上第二个面、展示字或标记中的至少一样。'}
    else:
        assert 'plain_pages_warning' not in result


def test_create_reports_every_missing_or_short_script(create_task):
    root, ws = create_task
    set_notes(ws.root, 2, '   ')
    set_notes(ws.root, 3, ENGLISH_SPEECH.rsplit(' ', 1)[0] + '.')
    with pytest.raises(ValueError) as failure:
        save(create_task)
    message = str(failure.value)
    assert '第 1 页（缺少讲稿备注）' in message
    assert '第 2 页（缺少讲稿备注）' in message
    assert '第 3 页（讲稿过短' in message
    assert '备注可写讲稿及简短的来源和许可' in message
    assert 'decision-plan.json 或 page-plans.json' in message
    assert not (root / 'delivery.json').exists()


@pytest.mark.parametrize(('key', 'text', 'expected'), [
    ('brief', '本套无备注', True), ('brief', '不需要演讲稿', True), ('style', '不写讲稿', True),
    ('brief', 'No speaker notes.', True), ('style', 'Minimal speaker notes', True),
    ('brief', '不用写讲稿', True), ('brief', '不能不写讲稿', False),
    ('brief', 'Do not use minimal speaker notes.', False),
    ('style', '极简风格，提供讲稿', False), ('title', '无备注', False), ('brief', None, False),
])
def test_only_explicit_notes_requests_relax_the_length(key, text, expected):
    assert tool.minimal_notes_requested({key: text}) is expected


@pytest.mark.parametrize(('extra', 'reason'), [
    ('https://example.test', '链接'), ('设计参考：图一', '行首标签'),
    ('[PPTX-MARK]', '标记'), ('TODO: check draft', '行首标签'),
])
def test_short_notes_still_block_non_speech(create_task, extra, reason):
    root, ws = create_task
    (root / 'request.json').write_text(json.dumps({'brief': '无备注', 'pages': 3}))
    set_notes(ws.root, 2, extra)
    with pytest.raises(ValueError, match=reason) as failure:
        save(create_task)
    assert '缺少讲稿备注' not in str(failure.value)
    assert '讲稿过短' not in str(failure.value)


@pytest.mark.parametrize(('background', 'panel'), [
    ('FAF5EA', None), ('FAF7EF', None), ('FAF5EA', 'FAF5EA'), ('FFFFFF', 'FFFCF5'),
])
def test_warm_backgrounds_and_large_panels_can_be_saved(tmp_path, background, panel):
    from pptx.dml.color import RGBColor
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = RGBColor.from_string(background)
    if panel:
        box = slide.shapes.add_shape(1, Inches(1), Inches(1), Inches(3), Inches(3))
        box.fill.solid()
        box.fill.fore_color.rgb = RGBColor.from_string(panel)
        box.text_frame.text = 'Sample'
    deck.slides.add_slide(deck.slide_layouts[6])
    path = tmp_path / 'source.pptx'
    deck.save(path)
    ws = unpack(path, base=tmp_path / 'projects')
    set_notes(ws.root, 2, 'One sentence.')
    (tmp_path / 'request.json').write_text(json.dumps({'mode': 'create', 'style': 'minimal speaker notes'}))
    (tmp_path / 'deck-style.json').write_text(json.dumps(STYLE))
    assert save((tmp_path, ws))['ok']


def test_malformed_or_implicit_director_ground_grants_no_exemption(tmp_path):
    path = tmp_path / 'design-brief.json'
    for direction in [None, {}, {'allow_warm_ground': 'true', 'palette_hex': {'background': 'FAF5EA'}},
                      {'allow_warm_ground': False, 'palette_hex': {'background': 'FAF5EA'}},
                      {'allow_warm_ground': True, 'palette_hex': {'background': '#FAF5EA'}},
                      {'allow_warm_ground': True, 'palette_hex': {'background': 'FAF5EG'}}]:
        path.write_text(json.dumps({'visual_direction': direction}))
        assert tool.director_warm_ground(tmp_path) == set()
    path.write_text('{bad')
    assert tool.director_warm_ground(tmp_path) == set()


def test_curated_background_requires_explicit_warm_ground_permission(tmp_path):
    folder = tmp_path / 'design-study'
    folder.mkdir()
    path = folder / 'curation.json'
    path.write_text(json.dumps({'refined_palette': {'background': 'fbeace'}}))
    for allow in (False, 'true', True):
        (tmp_path / 'design-brief.json').write_text(json.dumps({
            'visual_direction': {'allow_warm_ground': allow,
                                 'palette_hex': {'background': 'fffaaa', 'muted': 'efe8db'}}}))
        assert tool.director_warm_ground(tmp_path) == ({'FFFAAA', 'EFE8DB', 'FBEACE'} if allow is True else set())
    for body in ('invalid', '[]', '{"refined_palette":null}', '{"refined_palette":{"background":"#FFEEDD"}}'):
        path.write_text(body)
        assert tool.director_warm_ground(tmp_path) == {'FFFAAA', 'EFE8DB'}


def test_applied_url_matches_local_evidence_before_source_and_id(tmp_path):
    ref = {'id': 'R1', 'source': 'https://museum.example/art', 'evidence': './references/art.jpg',
           'applications': [{'pages': ['intro']}], 'principle': 'Scale governs reading.'}
    plan = {'references': [ref]}
    folder = tmp_path / 'design-study'
    folder.mkdir()
    reviewed = {'status': 'reviewed', 'principle': ref['principle']}
    for matching in ('R1', ref['source'], 'references/art.jpg'):
        receipts = {matching: reviewed}
        if matching != 'R1':
            receipts['R1'] = {'status': 'partial'}
        if matching == 'references/art.jpg':
            receipts[ref['source']] = {'status': 'partial'}
        (folder / 'migrate.json').write_text(json.dumps(receipts))
        assert tool.unreviewed_references(plan, tmp_path) == ([], [])
        assert tool.paraphrased_principles(plan, tmp_path) == []
    ref['principle'] = 'A different decision.'
    assert tool.paraphrased_principles(plan, tmp_path) == ['references/art.jpg (recorded principle is a paraphrase)']


@pytest.mark.parametrize('label', ['设计参考', 'Design reference', '阅读顺序', 'Reading order', '点击',
                               'Click', '备注', 'Note:', 'TODO'])
def test_create_rejects_non_speech_line_prefixes(create_task, label):
    _, ws = create_task
    set_notes(ws.root, 2, ENGLISH_SPEECH + '\n  ' + label + '：internal text')
    with pytest.raises(ValueError, match=f'第 2 页（含非讲稿行首标签「{label.rstrip(":")}」'):
        save(create_task)


@pytest.mark.parametrize('extra,reason', [
    ('http://example.test/work', '含 HTTP/HTTPS 链接'),
    ('HTTPS://example.test/work', '含 HTTP/HTTPS 链接'),
    ('[PPTX-DESIGN-REFERENCES-BEGIN]', '含 [PPTX- 标记'),
])
def test_create_rejects_non_speech_inside_a_line(create_task, extra, reason):
    _, ws = create_task
    set_notes(ws.root, 2, ENGLISH_SPEECH + ' ' + extra)
    with pytest.raises(ValueError, match=re.escape(f'第 2 页（{reason}')):
        save(create_task)


def test_create_rejects_embedded_hyperlink_and_label_after_soft_break(create_task):
    from pptx_core.common import NS
    from pptx_core.relationships import rels_part

    _, ws = create_task
    note = set_notes(ws.root, 2, ENGLISH_SPEECH)['notes_part']
    path = ws.root / note
    tree = etree.parse(path)
    run = tree.find('.//a:r', NS)
    etree.SubElement(run.find('a:rPr', NS), '{%s}hlinkClick' % NS['a'], {'{%s}id' % NS['r']: 'rIdLink'})
    run.addnext(etree.Element('{%s}br' % NS['a']))
    label = etree.SubElement(run.getparent(), '{%s}r' % NS['a'])
    etree.SubElement(label, '{%s}t' % NS['a']).text = '设计参考：附录'
    tree.write(path, encoding='UTF-8')
    path = ws.root / rels_part(note)
    tree = etree.parse(path)
    etree.SubElement(tree.getroot(), '{%s}Relationship' % NS['pr'], Id='rIdLink',
                     Type=NS['r'] + '/hyperlink', Target='https://example.test/work', TargetMode='External')
    tree.write(path, encoding='UTF-8')
    with pytest.raises(ValueError, match='第 2 页（含非讲稿行首标签「设计参考」、含 HTTP/HTTPS 链接'):
        save(create_task)

@pytest.mark.parametrize('credit', [
    '来源：Wikimedia，CC BY-SA 4.0，https://example.test/work',
    '出处：馆藏编号 101，CC0',
    'Sources: Creative Commons archive, http://example.test/work',
    'Photo credit: Unsplash / Pexels',
    '图片来源：馆藏',
])
def test_create_accepts_source_and_license_in_notes(create_task, credit):
    from native_canvas import add_shape, reveal
    from pptx_core.common import NS
    from pptx_core.relationships import rels_part

    root, ws = create_task
    for number in (1, 3):
        set_notes(ws.root, number, ENGLISH_SPEECH)
    note = set_notes(ws.root, 2, ENGLISH_SPEECH + '\n' + credit)['notes_part']
    path = ws.root / note
    tree = etree.parse(path)
    run = tree.findall('.//a:r', NS)[-1]
    etree.SubElement(run.find('a:rPr', NS), '{%s}hlinkClick' % NS['a'], {'{%s}id' % NS['r']: 'rIdCredit'})
    tree.write(path, encoding='UTF-8')
    rels = ws.root / rels_part(note)
    tree = etree.parse(rels)
    etree.SubElement(tree.getroot(), '{%s}Relationship' % NS['pr'], Id='rIdCredit',
                     Type=NS['r'] + '/hyperlink', Target='https://example.test/work', TargetMode='External')
    tree.write(rels, encoding='UTF-8')
    shape = add_shape(ws.root, 2, (1, 1, 2, 1), geometry='ellipse', fill=None,
                      stroke='202020', line_width=1, name='Result')
    reveal(ws.root, 2, [[shape]])
    plan_path = root / 'decision-plan.json'
    plan = json.loads(plan_path.read_text())
    plan['pages'][1]['behavior'] = 'click_reveal'
    plan_path.write_text(json.dumps(plan))
    assert save(create_task)['ok']


def test_create_accepts_chinese_and_english_speech(create_task):
    from native_canvas import add_shape, reveal

    root, ws = create_task
    for number, script in enumerate((ENGLISH_SPEECH, CHINESE_SPEECH, ENGLISH_SPEECH), 1):
        set_notes(ws.root, number, script)
    shape = add_shape(ws.root, 2, (1, 1, 2, 1), geometry='ellipse', fill=None,
                      stroke='202020', line_width=1, name='Result')
    reveal(ws.root, 2, [[shape]])
    path = root / 'decision-plan.json'
    plan = json.loads(path.read_text())
    plan['pages'][1]['behavior'] = 'click_reveal'
    path.write_text(json.dumps(plan))
    result = save(create_task)
    assert result['ok']
    assert json.loads((root / 'delivery.json').read_text()) == result['candidate']


def test_edit_keeps_inherited_notes_and_allows_missing_notes(task):
    _, ws = task
    note = set_notes(ws.root, 2, '来源：https://example.test/work\n[PPTX-OLD]')['notes_part']
    with zipfile.ZipFile(save(task)['candidate']['path']) as archive:
        assert archive.read(note) == (ws.root / note).read_bytes()


def test_completed_native_edit_refreshes_declaration_and_keeps_old_export(task):
    root, ws = task
    original = (ws.home / 'original.pptx').read_bytes()
    first = save(task)
    old = Path(first['candidate']['path']).read_bytes()
    part = ws.root / 'ppt/slides/slide3.xml'
    tree = etree.fromstring(part.read_bytes())
    tree.find('.//{http://schemas.openxmlformats.org/drawingml/2006/main}t').text = 'A finished scoped correction'
    part.write_bytes(etree.tostring(tree, xml_declaration=True, encoding='UTF-8', standalone=True))
    second = save(task)
    assert second['candidate']['path'] != first['candidate']['path']
    assert second['sha256'] != first['sha256']
    assert Path(first['candidate']['path']).read_bytes() == old
    assert json.loads((root / 'delivery.json').read_text()) == second['candidate']
    assert second['authored']['stage'] == 'authored'
    assert second['native_render']['source_hash'] == second['sha256']
    assert (ws.home / 'original.pptx').read_bytes() == original
    with zipfile.ZipFile(first['candidate']['path']) as before, zipfile.ZipFile(second['candidate']['path']) as after:
        assert before.read('ppt/slides/slide1.xml') == after.read('ppt/slides/slide1.xml')
        assert before.read('ppt/slides/slide2.xml') == after.read('ppt/slides/slide2.xml')
        assert before.read('ppt/slides/slide3.xml') != after.read('ppt/slides/slide3.xml')


@pytest.mark.parametrize('failure', ['render', 'authored', 'declaration', 'page_count'])
def test_failed_save_keeps_prior_declared_bytes_and_immutable_candidate(task, failure):
    root, ws = task
    first = save(task)
    declaration = (root / 'delivery.json').read_bytes()
    original = Path(first['candidate']['path']).read_bytes()
    if failure == 'authored':
        plan = json.loads((root / 'decision-plan.json').read_text())
        plan['pages'][0]['behavior'] = 'not_a_real_behavior'
        (root / 'decision-plan.json').write_text(json.dumps(plan))
    if failure == 'page_count':
        (root / 'request.json').write_text(json.dumps({'mode': 'edit', 'pages': 2}))
    patch = (mock.patch('pptx_core.renderer.render_package', side_effect=RuntimeError('conversion failed'))
             if failure == 'render' else mock.patch.object(tool, '_declare', side_effect=OSError('disk failed'))
             if failure == 'declaration' else mock.patch.object(tool, 'sha256', wraps=tool.sha256))
    with patch, pytest.raises((ValueError, RuntimeError, OSError)):
        save(task)
    assert (root / 'delivery.json').read_bytes() == declaration
    assert Path(first['candidate']['path']).read_bytes() == original
    assert not list(root.glob('.delivery-*.json'))


def picture_task(root, mode):
    image = root / 'source.png'
    Image.new('RGB', (144, 96), 'blue').save(image)
    pres = Presentation()
    for page in range(1, 4):
        slide = pres.slides.add_slide(pres.slide_layouts[6])
        if page in (1, 3):
            slide.shapes.add_picture(str(image), Inches(1), Inches(1))
    source = root / 'source.pptx'
    pres.save(source)
    ws = unpack(source, base=root / 'projects')
    (root / 'request.json').write_text(json.dumps({'mode': mode, 'pages': 3}))
    if mode == 'create':
        (root / 'deck-style.json').write_text(json.dumps(STYLE))
        for page in range(1, 4):
            set_notes(ws.root, page, ENGLISH_SPEECH)
    return ws, image.read_bytes()


@pytest.mark.parametrize('mode', ['create', 'edit'])
def test_embedded_reference_is_rejected_without_changing_prior_candidate(tmp_path, mode):
    root = tmp_path.resolve()
    workspace, image = picture_task(root, mode)
    task = root, workspace
    first = Path(save(task)['candidate']['path'])
    previous_artifact = first.read_bytes()
    declaration = (root / 'delivery.json').read_bytes()
    paths = ('references/pinterest/pin.jpg', 'references/design-web/topic/reference.png', 'references/browse/capture')
    for file in paths:
        path = root / file
        path.parent.mkdir(parents=True)
        path.write_bytes(image)
    with pytest.raises(ValueError, match=r'pages \[1, 3\], ppt/media/image1\.png') as error:
        save(task)
    assert all(path in str(error.value) for path in paths)
    assert 'pptx_open_images with embeddable=true' in str(error.value)
    assert (root / 'delivery.json').read_bytes() == declaration
    assert first.read_bytes() == previous_artifact
    assert list(first.parent.glob('*.pptx')) == [first]


def test_user_media_is_allowed_and_reference_walk_does_not_follow_symlinks(tmp_path):
    root = tmp_path.resolve()
    workspace, image = picture_task(root, 'edit')
    for file in ('references/upload.png', 'references/templates/picture.png', 'references/library/picture.png', 'assets/picture.png'):
        path = root / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(image)
    reference_tree = root / 'references/design-web'
    reference_tree.mkdir()
    (reference_tree / 'file_link.png').symlink_to(root / 'references/upload.png')
    (reference_tree / 'dir_link').symlink_to(root / 'assets', target_is_directory=True)
    (root / 'references/browse').symlink_to(root / 'assets', target_is_directory=True)
    assert save((root, workspace))['ok']
    (root / 'references').rename(root / 'original_refs')
    (root / 'references').symlink_to(root / 'original_refs', target_is_directory=True)
    (root / 'original_refs/design-web/real.png').write_bytes(image)
    assert save((root, workspace))['ok']


def test_reference_guard_reports_presentation_order_and_unreferenced_media(tmp_path):
    root = tmp_path.resolve()
    workspace, image = picture_task(root, 'edit')
    first = Path(save((root, workspace))['candidate']['path'])
    file = root / 'references/browse/original.png'
    file.parent.mkdir(parents=True)
    file.write_bytes(image)
    reordered = root / 'reordered.pptx'
    with zipfile.ZipFile(first) as original, zipfile.ZipFile(reordered, 'w') as changed:
        for name in original.namelist():
            data = original.read(name)
            if name == 'ppt/presentation.xml':
                xml = etree.fromstring(data)
                order = xml.find('p:sldIdLst', tool.NS)
                order.insert(0, order[1])
                data = etree.tostring(xml)
            if name == 'ppt/slides/_rels/slide3.xml.rels':
                data = data.replace(b'../media/image1.png', b'/ppt/media/./image1.png')
            changed.writestr(name, data)
        changed.writestr('ppt/media/orphan.png', image)
    with zipfile.ZipFile(reordered) as archive:
        assert tool.find_embedded_references(root, archive) == [
            {'media': 'ppt/media/image1.png', 'pages': [2, 3], 'references': ['references/browse/original.png']},
            {'media': 'ppt/media/orphan.png', 'pages': [], 'references': ['references/browse/original.png']},
        ]


def test_native_canvas_blocks_reference_png_before_jpeg_compression(tmp_path):
    import native_canvas, os
    root = tmp_path.resolve()
    workspace, _ = picture_task(root, 'create')
    # Create an >600 KiB noisy opaque PNG that triggers _compressed_png() -> JPEG under compress=True.
    ref_dir = root / 'references/design-web'
    ref_dir.mkdir(parents=True)
    ref_png = ref_dir / 'api-bpando-1-sample.png'
    raw = os.urandom(900 * 600 * 3)
    Image.frombytes('RGB', (900, 600), raw).save(ref_png, format='PNG', compress_level=1)
    assert ref_png.stat().st_size > 600 * 1024
    copied = root / 'assets/renamed-copy.png'
    copied.parent.mkdir(parents=True, exist_ok=True)
    copied.write_bytes(ref_png.read_bytes())
    with pytest.raises(ValueError, match='Reference-only image cannot be embedded'):
        native_canvas.add_image(workspace.root, 1, ref_png, (0, 0, 4, 3), fit='cover', layer='front', task_root=root, compress=True)
    with pytest.raises(ValueError, match='Reference-only image cannot be embedded'):
        native_canvas.add_image(workspace.root, 1, copied, (0, 0, 4, 3), fit='cover', layer='front', task_root=root, compress=True)
    # Distinct asset PNG of the same size is allowed cleanly.
    clean = root / 'assets/clean-cc0.png'
    Image.new('RGB', (900, 600), '#204060').save(clean, format='PNG')
    added = native_canvas.add_image(workspace.root, 1, clean, (0, 0, 4, 3), fit='cover', layer='front', task_root=root, compress=True)
    assert added['media'].startswith('ppt/media/canvas-')


def test_reference_guard_catches_nonstandard_zip_paths_and_supports_fallback_walk(tmp_path, monkeypatch):
    import io
    root = tmp_path.resolve()
    ref = root / 'references/design-web/ref.jpg'
    ref.parent.mkdir(parents=True)
    ref.write_bytes(b'nonstandard-dir-reference-bytes')
    # Also ensure symlink inside reference tree is ignored in fallback os.walk mode.
    outside = root / 'assets/legit.jpg'
    outside.parent.mkdir(parents=True)
    outside.write_bytes(b'legit-user-asset-bytes')
    (root / 'references/design-web/link.jpg').symlink_to(outside)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('ppt/presentation.xml', '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst></p:presentation>')
        zf.writestr('ppt/_rels/presentation.xml.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/></Relationships>')
        zf.writestr('ppt/slides/_rels/slide1.xml.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../images/hidden.jpg"/></Relationships>')
        zf.writestr('ppt/images/hidden.jpg', b'nonstandard-dir-reference-bytes')
        zf.writestr('ppt/media/ok.jpg', b'legit-user-asset-bytes')
    for posix_mode in (True, False):
        monkeypatch.setattr(tool, '_HAS_POSIX_DIR_FD', posix_mode)
        buf.seek(0)
        with zipfile.ZipFile(buf) as archive:
            assert tool.find_embedded_references(root, archive) == [
                {'media': 'ppt/images/hidden.jpg', 'pages': [1], 'references': ['references/design-web/ref.jpg']}
            ]


@pytest.mark.parametrize('where', ['output', 'workspace', 'declaration'])
def test_task_paths_cannot_follow_symlinks_or_escape(task, where):
    root, ws = task
    first = save(task)
    old = Path(first['candidate']['path']).read_bytes()
    output, workspace = 'exports/next.pptx', ws.root
    if where == 'output':
        (root / 'escape').symlink_to(root.parent, target_is_directory=True)
        output = 'escape/outside.pptx'
    elif where == 'workspace':
        (root / 'alias').symlink_to(ws.root, target_is_directory=True)
        workspace = root / 'alias'
    else:
        (root / 'delivery.json').unlink()
        (root / 'delivery.json').symlink_to(Path(first['candidate']['path']))
    with pytest.raises(ValueError, match='symlink'):
        tool.save_candidate(root, workspace, output)
    assert Path(first['candidate']['path']).read_bytes() == old


def test_concurrent_declaration_change_is_preserved(task):
    root, ws = task
    save(task)
    original_export = tool.export
    other = b'{"path":"other-author-declared.pptx"}\n'
    def changed(*args):
        result = original_export(*args)
        (root / 'delivery.json').write_bytes(other)
        return result
    with mock.patch.object(tool, 'export', side_effect=changed), pytest.raises(ValueError, match='changed while'):
        save(task)
    assert (root / 'delivery.json').read_bytes() == other


def test_unshipped_text_fonts_are_listed_and_fallback_rows_ignored(tmp_path):
    path = tmp_path / 'fonts.pptx'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('ppt/slides/slide1.xml', '<p:sld xmlns:a="a" xmlns:p="p"><a:rPr><a:latin typeface="思源黑体 CN Heavy"/>'
                         '<a:ea typeface="思源黑体 CN Heavy"/></a:rPr><a:rPr><a:latin typeface="Arial"/><a:ea typeface="+mn-ea"/>'
                         '</a:rPr></p:sld>')
        archive.writestr('ppt/theme/theme1.xml', '<a:theme xmlns:a="a"><a:latin typeface="微软雅黑"/>'
                         '<a:font script="Thai" typeface="Angsana New"/></a:theme>')
    assert tool.unshipped_fonts(path) == {'思源黑体 CN Heavy': 2}


def test_blank_fields_finds_fill_in_lines_but_not_ordinary_text(tmp_path):
    prs = Presentation()
    for body in ('袋价 ______ 元 ÷ 净重 ______ 克', '示例：一袋 180 元、1000 克，单杯 18 克', '姓名（      ）'):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1)).text_frame.text = body
    path = tmp_path / 'blanks.pptx'
    prs.save(path)
    assert tool.blank_fields(path) == [1, 3]


def test_font_report_flags_chinese_faces_on_japanese_text_only(tmp_path):
    path = tmp_path / 'ja.pptx'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('ppt/slides/slide1.xml', '<p:sld xmlns:a="a" xmlns:p="p"><a:rPr><a:latin typeface="Times New Roman"/>'
                         '<a:ea typeface="SimSun"/></a:rPr><a:rPr><a:ea typeface="Yu Mincho"/></a:rPr></p:sld>')
    japanese = tool.font_report(tmp_path, path, 'ja')
    assert japanese['wrong_script'] == ['SimSun']
    assert set(japanese['fonts_used']) == {'Times New Roman', 'SimSun', 'Yu Mincho'}
    assert tool.font_report(tmp_path, path, 'zh-CN')['wrong_script'] == []


def _layout_deck(path, pages):
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    for picture_left, title in pages:
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        image = path.parent / f'p{len(prs.slides)}.png'
        Image.new('RGB', (1600, 1200), 'gray').save(image)
        x = Inches(0) if picture_left else Inches(8.333)
        slide.shapes.add_picture(str(image), x, Inches(0), Inches(5.0), Inches(7.5))
        tx = Inches(9.0) if picture_left else Inches(1.0)
        box = slide.shapes.add_textbox(tx, Inches(1.5), Inches(3.0), Inches(1.0))
        box.text_frame.text = title
        box.text_frame.paragraphs[0].runs[0].font.size = Pt(40)
    prs.save(path)
    return path


def test_skeleton_report_finds_mirrored_runs_but_not_varied_pages(tmp_path):
    repeated = _layout_deck(tmp_path / 'repeat.pptx', [(True, '春'), (False, '夏'), (True, '秋'), (False, '冬')])
    assert tool.skeleton_report(repeated)['runs'] == [[1, 2, 3, 4]]
    varied = tmp_path / 'varied' / 'varied.pptx'
    varied.parent.mkdir()
    prs = Presentation()
    for n, (w, x) in enumerate([(10.0, 0), (5.0, 0), (3.0, 7.0), (10.0, 0)]):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        image = varied.parent / f'v{n}.png'
        Image.new('RGB', (1600, 1200), 'gray').save(image)
        slide.shapes.add_picture(str(image), Inches(x), Inches(n), Inches(w), Inches(4))
    prs.save(varied)
    assert tool.skeleton_report(varied)['runs'] == []


def test_upscaled_pictures_reports_small_sources_shown_large(tmp_path):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    small, large = tmp_path / 'small.png', tmp_path / 'large.png'
    Image.new('RGB', (250, 300), 'gray').save(small)
    Image.new('RGB', (2400, 1600), 'gray').save(large)
    slide.shapes.add_picture(str(small), Inches(0), Inches(0), Inches(4), Inches(5))
    slide.shapes.add_picture(str(large), Inches(5), Inches(0), Inches(4), Inches(3))
    path = tmp_path / 'res.pptx'
    prs.save(path)
    found = tool.upscaled_pictures(path)
    assert [f['source_px'] for f in found] == [250]


def test_generic_palette_and_library_only_references(tmp_path):
    (tmp_path / 'deck-style.json').write_text(json.dumps({'colors': {'text': '172B35', 'accent': 'C44719', 'bg': 'FFFFFF'}}))
    assert tool.generic_palette(tmp_path)['dark'] == ['172B35']
    (tmp_path / 'deck-style.json').write_text(json.dumps({'colors': {'text': '2B2B2B', 'accent': '8A6A3C', 'bg': 'F4F1EA'}}))
    assert tool.generic_palette(tmp_path) is None
    library = {'references': [{'source': 'references/library/templates-t1-01.jpg', 'kind': 'design_work', 'applications': [{'pages': ['a']}]},
                              {'source': 'references/x.jpg', 'kind': 'supplied_system', 'applications': [{'pages': ['b']}]}]}
    assert tool.outside_reference_missing(library) is True
    library['references'].append({'source': 'https://museum.example/work', 'kind': 'artwork', 'applications': [{'pages': ['c']}]})
    assert tool.outside_reference_missing(library) is False

def test_applied_references_need_an_advisor_record(tmp_path):
    plan = {'references': [{'source': 'references/a.jpg', 'kind': 'design_work', 'applications': [{'pages': ['x']}]},
                           {'source': 'references/b.jpg', 'kind': 'design_work', 'applications': [{'pages': ['y']}]},
                           {'source': 'references/c.jpg', 'kind': 'design_work', 'applications': []}]}
    assert tool.unreviewed_references(plan, tmp_path) == (['references/a.jpg', 'references/b.jpg'], [])
    folder = tmp_path / 'design-study'; folder.mkdir()
    (folder / 'migrate.json').write_text(json.dumps({
        'references/a.jpg': {'status': 'reviewed', 'principle': 'no separate text surface'},
        'references/b.jpg': {'status': 'self_work'}}))
    assert tool.unreviewed_references(plan, tmp_path) == ([], ['references/b.jpg'])
    (folder / 'migrate.json').write_text(json.dumps({'references/a.jpg': {'status': 'reviewed'},
                                                     'references/b.jpg': {'status': 'partial'}}))
    missing, fallback = tool.unreviewed_references(plan, tmp_path)
    assert missing == [] and fallback == ['references/b.jpg']
    assert tool.unreviewed_references({'references': []}, tmp_path) == ([], [])
    # Hidden dotfiles must never collapse onto non-dot filenames via lstrip.
    dot_ref = {'references': [{'source': 'references/.a.jpg', 'kind': 'design_work', 'applications': [{'pages': ['x']}]}]}
    assert tool.unreviewed_references(dot_ref, tmp_path) == (['references/.a.jpg'], [])
    # Distinct local source cannot pass using another local evidence file's receipt.
    spoof = {'references': [{'source': 'references/unreviewed.jpg', 'evidence': 'references/a.jpg',
                             'kind': 'design_work', 'applications': [{'pages': ['x']}]}]}
    assert tool.unreviewed_references(spoof, tmp_path) == (['references/unreviewed.jpg'], [])
    # HTTPS source validly matches its inspected local evidence image.
    web_ref = {'references': [{'source': 'https://museum.example/work', 'evidence': 'references/a.jpg',
                               'kind': 'design_work', 'applications': [{'pages': ['x']}]}]}
    assert tool.unreviewed_references(web_ref, tmp_path) == ([], [])


def test_minimal_notes_does_not_misclassify_keep_script_off_slide():
    assert tool.minimal_notes_requested({'brief': '不要讲稿出现在页面上，请把每页完整讲稿放在演讲者备注里'}) is False
    assert tool.minimal_notes_requested({'brief': '不要讲稿直接出现在页面上。每页完整的讲解词请写进演讲者备注。'}) is False
    assert tool.minimal_notes_requested({'brief': '不要讲稿出现在幻灯片正文里'}) is False
    assert tool.minimal_notes_requested({'brief': '无需演讲者备注，直接看图即可'}) is True
    assert tool.minimal_notes_requested({'brief': 'Minimal speaker notes please'}) is True


def test_emma_p16_layout_clues_reach_candidate_inventory_and_index(tmp_path):
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
    from pptx.oxml.xmlchemy import OxmlElement
    from review_packet import collect
    import layout_checks

    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13+1/3), Inches(7.5)
    photo = tmp_path/'bleed.png'
    Image.new('RGB',(200,100),'#244469').save(photo)
    for number in range(1,17):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        if number not in (1,2,3,4,16):
            continue
        header = slide.shapes.add_textbox(Inches(.64), Inches(.4), Inches(12.05), Inches(.6))
        header.text = 'Results'
        # Pages 1 & 2 have exactly the P16 envelope, plus a bleed photo on page 2.
        # Page 3 is a centered quote, page 4 has just two left-aligned body objects.
        count = {3:1,4:2}.get(number,3)
        for i in range(count):
            x,w = (4,5+1/3) if number==3 else (.66,7.82)
            body = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(1.55+1.5*i), Inches(w), Inches(.7))
            body.text = f'Observation {i+1}'
        if number == 2:
            slide.shapes.add_picture(str(photo),0,0,deck.slide_width,deck.slide_height)
        if number == 16:
            for i, start_y in enumerate([2.35,3.9],1):
                line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(5.2), Inches(start_y),
                                                  Inches(7.6), Inches(3.15))
                line.name = f'Converging arrow {i}'
                line.line.width = Pt(1.5)
                end = OxmlElement('a:tailEnd')
                end.set('type','triangle')
                line._element.spPr.ln.append(end)
    filename = tmp_path/'emma-geometry.pptx'
    deck.save(filename)
    ws = unpack(filename, base=tmp_path/'projects')
    for n in range(1,17):
        set_notes(ws.root,n,ENGLISH_SPEECH)
    (tmp_path/'request.json').write_text(json.dumps({'mode':'create','pages':16}))
    (tmp_path/'deck-style.json').write_text(json.dumps(STYLE))
    # Exercise the real export, candidate admission and review indexing.
    # The module's renderer fixture supplies stand-in page images.
    candidate = tool.save_candidate(tmp_path,ws.root,'exports/emma.pptx')
    assert candidate['ok'] and Path(candidate['candidate']['path']).is_file()
    clues = candidate['layout_clues']
    original_kinds = ('lopsided_band', 'diagonal_thin_connector')
    original = [c for c in clues if c['kind'] in original_kinds]
    assert {c['slide'] for c in original} == {16}
    bare_pages = {3, *range(5, 16)}  # Page 3 has one observation and a short header.
    assert {c['slide'] for c in clues if c['kind'] == 'bare_slide'} == bare_pages
    report = [{k:v for k,v in item.items() if k!='slide'} for item in original]
    band, first, second = report
    assert band['kind'] == 'lopsided_band'
    assert all(value in band['detail'] for value in ('right','35%','34.94%','0.66..8.48','0.64..12.69'))
    for i, item in enumerate((first,second),1):
        assert item['kind'] == 'diagonal_thin_connector' and item['object'] == f'Converging arrow {i}'
        assert '1.5 pt' in item['detail'] and 'converge' in item['detail']
    out = tmp_path/'packet'
    packet = collect(ws.root,{'pages':[str(photo)]*16},out)
    index = json.loads((out/'review-index.json').read_text())
    assert packet['slides'][15]['layout_clues'] == index['slides'][15]['layout_clues'] == report
    assert all(c['kind'] not in original_kinds for page in index['slides'][:15] for c in page.get('layout_clues', []))
    assert {n for n, page in enumerate(index['slides'], 1)
            if any(c['kind'] == 'bare_slide' for c in page.get('layout_clues', []))} == bare_pages
    # Wide arrows qualify only through tip convergence. Switching geometry to an elbow
    # leaves the remaining isolated 2pt diagonal free of this clue.
    tree = etree.parse(str(ws.root/'ppt/slides/slide16.xml'))
    lines = tree.findall('.//p:cxnSp',tool.NS)
    for line in lines:
        line.find('p:spPr/a:ln',tool.NS).set('w','25400')
    def diagonal_count():
        return sum(i['kind']=='diagonal_thin_connector' for i in layout_checks.check(
            tree,(deck.slide_width,deck.slide_height),number=16))
    assert diagonal_count() == 2
    lines[0].find('p:spPr/a:prstGeom',tool.NS).set('prst','bentConnector3')
    assert diagonal_count() == 0


@pytest.mark.parametrize(('variant', 'expected'), [
    ('opaque', True), ('gradient', True), ('exit', True), ('group', True), ('identity-group', True), ('next-click', True),
    ('exact-width', True), ('small-width', False), ('alpha-mod', False),
    ('same-click', False), ('static', False), ('behind', False), ('local', False),
    ('scrim', False), ('gradient-scrim', False), ('off-canvas', False),
    ('two-text', True), ('one-text', True),
])
def test_full_slide_click_overlays(task, variant, expected):
    from native_builds import set_builds
    root, ws = task
    page_path = ws.root / 'ppt/slides/slide1.xml'
    page = etree.parse(str(page_path)).getroot()
    tree = page.find('p:cSld/p:spTree', tool.NS)
    size = tool.slide_size(etree.parse(str(ws.root / 'ppt/presentation.xml')))
    width, height = size
    for node in list(tree):
        if etree.QName(node).localname in ('pic', 'sp', 'grpSp'):
            tree.remove(node)

    def make(tag, ident, w, h, x=0, paint='', words=''):
        nv = 'nvPicPr' if tag == 'pic' else 'nvSpPr'
        return etree.fromstring(f'<p:{tag} xmlns:p="{tool.NS["p"]}" xmlns:a="{tool.NS["a"]}">'
            f'<p:{nv}><p:cNvPr id="{ident}" name="Shape {ident}"/></p:{nv}><p:spPr><a:xfrm>'
            f'<a:off x="{x}" y="0"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"/>{paint}</p:spPr>{words}</p:{tag}>'.encode())

    text = '<p:txBody><a:p><a:r><a:t>Visible statement</a:t></a:r></a:p></p:txBody>'
    if variant.endswith('-text'):
        tree.append(make('sp', 20, width // 3, height // 4, words=text))
        if variant == 'two-text':
            tree.append(make('sp', 21, width // 3, height // 4, x=width // 3, words=text))
    else:
        tree.append(make('pic', 20, width, height))
    alpha = '89999' if variant == 'scrim' or variant == 'gradient-scrim' else '90000'
    color = f'<a:srgbClr val="000000"><a:alpha val="{alpha}"/></a:srgbClr>'
    if variant == 'alpha-mod':
        color = '<a:srgbClr val="000000"><a:alphaMod val="75000"/></a:srgbClr>'
    fill = f'<a:solidFill>{color}</a:solidFill>'
    if variant.startswith('gradient'):
        fill = f'<a:gradFill><a:gsLst><a:gs pos="0">{color}</a:gs><a:gs pos="100000"><a:srgbClr val="999999"/></a:gs></a:gsLst></a:gradFill>'
    w = width // 2 if variant == 'local' else width
    if variant in ('exact-width', 'small-width'):
        w = width * 65 // 100 - (variant == 'small-width')
    overlay = make('sp', 22, w, height, x=width if variant == 'off-canvas' else 0, paint=fill)
    tree.append(overlay)
    click_target = 22
    if variant == 'behind':
        tree.insert(tree.index(tree.find('p:pic', tool.NS)), overlay)
    if variant in ('group', 'identity-group'):
        group = etree.fromstring(f'<p:grpSp xmlns:p="{tool.NS["p"]}" xmlns:a="{tool.NS["a"]}">'
            f'<p:nvGrpSpPr><p:cNvPr id="30" name="Group"/></p:nvGrpSpPr><p:grpSpPr><a:xfrm>'
            f'<a:off x="0" y="0"/><a:ext cx="{width}" cy="{height}"/><a:chOff x="0" y="0"/>'
            f'<a:chExt cx="100" cy="100"/></a:xfrm></p:grpSpPr></p:grpSp>'.encode())
        extent = overlay.find('p:spPr/a:xfrm/a:ext', tool.NS)
        extent.set('cx', '100')
        extent.set('cy', '100')
        if variant == 'identity-group':
            group.remove(group.find('p:grpSpPr', tool.NS))
            extent.set('cx', str(width))
            extent.set('cy', str(height))
        group.append(overlay)
        tree.append(group)
        click_target = 30
    if variant != 'static':
        steps = [[20, 22]] if variant in ('same-click', 'exit') else [[click_target]]
        if variant == 'next-click':
            steps = [[20], [22]]
        set_builds(page, steps)
        if variant == 'exit':
            page.find('.//p:cTn[@nodeType="clickEffect"]', tool.NS).set('presetClass', 'exit')
    page_path.write_bytes(etree.tostring(page))
    hits = tool.find_full_slide_click_overlays(ws.root)
    assert bool(hits) == expected
    if expected:
        assert hits == [{'slide': 1, 'shape_id': '22', 'name': 'Shape 22', 'coverage': 0.65 if variant == 'exact-width' else 1.0,
                         'occluded_count': 2 if variant == 'two-text' else 1}]
        message = f"第 1 页.*Shape 22.*{hits[0]['coverage']:.1%}.*第 {2 if variant == 'next-click' else 1} 击"
        with mock.patch.object(tool, 'export') as export, pytest.raises(ValueError, match=message):
            save(task)
        export.assert_not_called()


def test_candidate_accepts_synthesis_receipt_and_paraphrase(create_task):
    from native_builds import set_builds
    root, ws = create_task
    plan_path = root / 'decision-plan.json'
    plan = json.loads(plan_path.read_text())
    ref = root / 'ref.png'
    Image.new('RGB', (30, 40), 'pink').save(ref)
    plan['references'] = [{'id': 'R1', 'kind': 'artwork', 'title': 'Reference', 'creator': 'Artist',
            'source': 'https://example.test/ref', 'evidence': ref.name, 'inspection': 'local_image',
            'observed': 'Fine grain', 'borrowed': 'Grain', 'principle': 'Use coarse grain on the title',
            'applications': [{'pages': ['p1'], 'action': 'Texture the title'}]}]
    plan['pages'][0]['behavior'] = 'click_reveal'
    plan_path.write_text(json.dumps(plan))
    for n in range(1, 4):
        set_notes(ws.root, n, ENGLISH_SPEECH)
    slide = ws.root / 'ppt/slides/slide1.xml'
    tree = etree.parse(str(slide)).getroot()
    set_builds(tree, [[2]])
    slide.write_bytes(etree.tostring(tree))
    with pytest.raises(ValueError, match='never read'):
        save(create_task)
    folder = root / 'design-study'
    folder.mkdir()
    (folder / 'synthesis.json').write_text(json.dumps({'references': {ref.name: {
        'status': 'reviewed', 'take': [{'aspect': 'texture_material', 'detail': 'paper tooth'}],
        'principle': 'Photography gets its weight from the grain of the paper'}}}))
    with mock.patch.object(tool, 'paraphrased_principles', side_effect=AssertionError('obsolete gate invoked')):
        assert save(create_task)['ok']


def test_export_rejects_protected_bytes_before_slimming(task):
    root, ws = task
    protected = root / 'references/design-web/poster.png'
    protected.parent.mkdir(parents=True)
    Image.new('RGB', (800, 600), '#282520').save(protected, compress_level=0)
    part = ws.root / 'ppt/media/image1.png'
    part.write_bytes(protected.read_bytes())
    with pytest.raises(ValueError, match='Reference-only media.*image1.png'):
        save(task)
    assert part.read_bytes() == protected.read_bytes()
    assert not list(part.parent.glob('*.jpg'))
    assert not (root / 'delivery.json').exists()
    assert not list((root / 'exports').glob('*.pptx'))

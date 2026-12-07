"""Real font files, glyph coverage, immutable recovery and broker boundaries."""
import io
import json
from pathlib import Path
import tempfile
import time
import sys
import unittest
import zipfile
from unittest.mock import patch
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
import font_assets as f
from font_broker import FontBroker

def font_bytes(family='Test Latin',chars='ABC123'):
    builder=FontBuilder(1000,isTTF=True);glyphs=['.notdef']+['g'+str(ord(c)) for c in chars]
    builder.setupGlyphOrder(glyphs);builder.setupCharacterMap({ord(c):'g'+str(ord(c)) for c in chars})
    pen=TTGlyphPen(None);pen.moveTo((50,0));pen.lineTo((450,0));pen.lineTo((450,700));pen.lineTo((50,700));pen.closePath();glyph=pen.glyph()
    builder.setupGlyf({x:glyph for x in glyphs});builder.setupHorizontalMetrics({x:(500,0) for x in glyphs});builder.setupHorizontalHeader(ascent=800,descent=-200)
    builder.setupNameTable(dict(familyName=family,styleName='Regular',uniqueFontIdentifier=family,fullName=family+' Regular',psName=family.replace(' ','')+'-Regular'))
    builder.setupOS2(sTypoAscender=800,sTypoDescender=-200,usWinAscent=800,usWinDescent=200,fsType=0);builder.setupPost();builder.setupMaxp();out=io.BytesIO();builder.save(out);return out.getvalue()

class FontsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.font=font_bytes();self.license=b'SIL OPEN FONT LICENSE Version 1.1 test fixture'
        self.spec={'url':'https://fonts.example/font.ttf','license_url':'https://fonts.example/OFL.txt','family':'Test Latin','weight':400}
    def tearDown(self):self.tmp.cleanup()
    def download(self,url):return (self.license if url.endswith('.txt') else self.font,url,'')
    def install(self,**kwargs):return f.install(self.root,'fixture',descriptor=self.spec,downloader=self.download,**kwargs)
    def test_real_font_metadata_hash_license_and_missing_characters(self):
        meta=self.install(text='AB中');self.assertEqual(meta['family'],'Test Latin');self.assertEqual(meta['missing_characters'],['中']);self.assertEqual(meta['weight'],400)
        self.assertEqual(f.verified_files(self.root)[meta['file']],self.font);self.assertTrue(meta['editable_embedding_allowed'])
    def test_reuse_does_not_download_and_modified_bytes_are_rejected(self):
        meta=self.install()
        def forbidden(url):raise AssertionError('Unnecessary network')
        self.assertTrue(f.install(self.root,'fixture',downloader=forbidden)['cache_hit'])
        (self.root/meta['file']).write_bytes(font_bytes('Changed'))
        with self.assertRaises(ValueError):f.install(self.root,'fixture',downloader=forbidden)
        with self.assertRaises(ValueError):f.verified_files(self.root)
    def test_cjk_and_latin_pair_coverage_is_actual_not_family_claim(self):
        self.install();self.font=font_bytes('Test Chinese','中文字');self.spec={**self.spec,'family':'Test Chinese'}
        f.install(self.root,'cjk',descriptor=self.spec,downloader=self.download)
        self.assertTrue(f.coverage(self.root,['fixture','cjk'],'中文 ABC 123')['ok'])
        self.assertEqual(f.coverage(self.root,['fixture','cjk'],'中文😀')['missing_characters'],['😀'])
    def test_installed_defaults_use_real_faces_and_verified_provenance_without_download(self):
        from fontTools.ttLib import TTFont,TTCollection
        latin=self.root/'times.ttf';latin.write_bytes(font_bytes('Times New Roman','ABC123'))
        collection=TTCollection();collection.fonts=[TTFont(io.BytesIO(font_bytes('SimSun','中文'))),TTFont(io.BytesIO(font_bytes('NSimSun','中文')))]
        chinese=self.root/'simsun.ttc';collection.save(chinese)
        def candidates(ident):return [chinese if ident=='simsun-regular' else latin]
        def forbidden(url):raise AssertionError('Installed fonts must not be downloaded')
        with patch.object(f,'system_font_candidates',side_effect=candidates):
            a=f.install(self.root,'times-new-roman-regular',downloader=forbidden)
            b=f.install(self.root,'simsun-regular',downloader=forbidden)
        self.assertEqual((a['family'],b['family']),('Times New Roman','SimSun'))
        self.assertTrue(b['extracted_collection_face']);self.assertEqual(b['source_kind'],'host-installed-font')
        self.assertNotEqual(b['license'],'OFL-1.1');self.assertNotIn('license_file',b)
        self.assertTrue(f.coverage(self.root,[a['id'],b['id']],'中文 ABC 123')['ok'])
        other=self.root/'recovered';other.mkdir();f.copy_fonts(self.root,other)
        self.assertEqual(f.verified_files(self.root),f.verified_files(other))
        (self.root/b['provenance_file']).write_text('{}')
        with self.assertRaises(ValueError):f.copy_fonts(self.root,other)
    def test_missing_defaults_are_reported_and_mislabeled_substitutes_are_rejected(self):
        with patch.object(f,'system_font_candidates',return_value=[]):
            result=f.prepare_default_fonts(self.root)
        self.assertEqual(result['available'],[]);self.assertEqual(result['missing'],list(f.STARTER_IDS))
        substitute=self.root/'pretend.ttf';substitute.write_bytes(font_bytes('Noto Serif CJK SC','中文'))
        with patch.object(f,'system_font_candidates',return_value=[substitute]):
            with self.assertRaisesRegex(ValueError,'family mismatch'):f.install(self.root,'simsun-regular')
        self.assertFalse((self.root/'fonts/index.json').exists())
    def test_linux_defaults_have_verified_provenance_and_copy_without_downloads(self):
        from fontTools.ttLib import TTFont,TTCollection
        latin=self.root/'dejavu.ttf';latin.write_bytes(font_bytes('DejaVu Serif','ABC123'))
        collection=TTCollection();collection.fonts=[TTFont(io.BytesIO(font_bytes(name,'中文'))) for name in ('Other JP','Other KR','Noto Serif CJK SC')]
        chinese=self.root/'noto.ttc';collection.save(chinese)
        cache=self.root/'cache';cache.mkdir();task=self.root/'task';task.mkdir()
        def candidates(ident):return [chinese if ident=='noto-serif-sc-regular' else latin]
        with patch.object(f,'STARTER_IDS',tuple(f.LINUX_SYSTEM_FONTS)),patch.object(f,'system_font_candidates',side_effect=candidates):
            result=f.prepare_default_fonts(cache)
            self.assertEqual(result['missing'],[])
            self.assertEqual(set(result['available']),set(f.LINUX_SYSTEM_FONTS))
            f.copy_fonts(cache,task)
        self.assertEqual(f.verified_files(cache),f.verified_files(task))
        self.assertTrue(f.coverage(task,None,'中文 ABC 123')['ok'])
        for item in f.manifest(task)['fonts']:
            self.assertEqual(item['source_kind'],'host-installed-font')
            self.assertIn(item['provenance_file'],f.verified_files(task))
    def test_incomplete_font_source_record_is_rejected_explicitly(self):
        item=self.install()
        index=f.manifest(self.root);index['fonts'][0].pop('license_file')
        f.publish(self.root,'fonts/index.json',json.dumps(index).encode())
        with self.assertRaisesRegex(ValueError,'provenance record is incomplete'):f.verified_files(self.root)
    def test_review_initialization_preserves_author_bytes_before_loading_defaults(self):
        import runner
        source=self.root/'author';source.mkdir();cache=self.root/'cache';cache.mkdir();review=self.root/'review';review.mkdir()
        f.install(source,'fixture',descriptor=self.spec,downloader=self.download)
        other=font_bytes('Test Latin','ABCD123')
        def cached_download(url):return (self.license if url.endswith('.txt') else other,url,'')
        f.install(cache,'fixture',descriptor=self.spec,downloader=cached_download)
        self.assertNotEqual(f.manifest(source)['fonts'][0]['sha256'],f.manifest(cache)['fonts'][0]['sha256'])
        with patch.object(f,'STARTER_IDS',('fixture',)),patch.object(f,'prepare_default_fonts',return_value={'available':['fixture'],'missing':[]}):
            runner.prepare_fonts(review,{'font_cache_directory':str(cache),'_task_font_source':str(source)})
        self.assertEqual(f.verified_files(source),f.verified_files(review))
        f.copy_fonts(source,review)
        with self.assertRaisesRegex(ValueError,'immutable'):f.copy_fonts(cache,review)
    def test_html_and_missing_license_or_mismatched_family_are_rejected(self):
        self.font=b'<html>not a font</html>'
        with self.assertRaises(ValueError):self.install()
        self.font=font_bytes();self.license=b'No license'
        with self.assertRaises(ValueError):self.install()
        self.license=b'SIL OPEN FONT LICENSE';self.spec['family']='Pretend Font'
        with self.assertRaises(ValueError):self.install()
        self.assertFalse((self.root/'fonts/index.json').exists())
    def test_parent_escape_leaf_and_directory_symlinks_are_denied(self):
        private=self.root/'private';private.write_bytes(b'unchanged');(self.root/'alias').symlink_to(private)
        with self.assertRaises(ValueError):f.read(self.root,'alias')
        with self.assertRaises(ValueError):f.publish(self.root,'../escape',b'bad')
        (self.root/'fonts').symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(ValueError):self.install()
        self.assertEqual(private.read_bytes(),b'unchanged')
    def test_recovery_keeps_font_and_license_checksums(self):
        self.install();other=self.root/'recovered';other.mkdir();f.copy_fonts(self.root,other)
        self.assertEqual(f.verified_files(self.root),f.verified_files(other));self.assertIn(str(other/'fonts'),(other/'fonts.conf').read_text())
        (self.root/'fonts/fixture-OFL.txt').write_bytes(b'changed license')
        with self.assertRaises(ValueError):f.copy_fonts(self.root,other)
    def test_broker_queue_downloads_font_and_publishes_verified_reply(self):
        queue=self.root/'font-requests';queue.mkdir();ident='a'*32
        (queue/(ident+'.request.json')).write_text(json.dumps({'font_id':'fixture',**self.spec,'text':'ABC中'}))
        broker=FontBroker(self.root,cache_dir=self.root/'unused-cache')
        try:
            with patch('font_broker.download',side_effect=self.download):
                until=time.monotonic()+3
                while time.monotonic()<until and not (queue/(ident+'.reply.json')).exists():broker.poll();time.sleep(.01)
            reply=json.loads((queue/(ident+'.reply.json')).read_text());self.assertTrue(reply['ok']);self.assertEqual(reply['font']['missing_characters'],['中'])
            self.assertEqual(f.verified_files(self.root)[reply['font']['file']],self.font)
        finally:broker.close()
    def test_downloaded_family_accepts_legacy_typographic_and_full_names(self):
        from fontTools.ttLib import TTFont

        with io.BytesIO(self.font) as source, TTFont(source) as face, io.BytesIO() as out:
            for name, name_id in (('WenKai Demo Medium', 1), ('WenKai Demo', 16), ('WenKai Demo Medium Display', 4)):
                face['name'].setName(name, name_id, 3, 1, 0x409)
                face['name'].setName(name, name_id, 1, 0, 0)
            face.save(out)
            self.font = out.getvalue()
        for i, alias in enumerate(('  WENKAI DEMO MEDIUM ', 'WenKai Demo', 'wenkai demo medium display')):
            with self.subTest(alias=alias):
                item = f.install(self.root, f'alias-{i}', descriptor={**self.spec, 'family': alias},
                                 downloader=self.download)
                self.assertEqual(item['weight'], 400)
                self.assertEqual(item['id'], f'alias-{i}')
        for ident in ('alias-0', 'fake'):
            with self.subTest(ident=ident), self.assertRaisesRegex(ValueError, 'differs'):
                f.install(self.root, ident, descriptor={**self.spec, 'family': 'False claim'}, downloader=self.download)

    def test_cache_reuses_custom_fonts_without_download_and_preserves_existing_hash(self):
        cache = self.root / 'cache'
        cache.mkdir()
        jobs = [self.root / f'job-{i}' for i in range(4)]
        for job in jobs:
            job.mkdir()
        brokers = [FontBroker(job, cache_dir=cache) for job in jobs]
        for broker in brokers:
            self.addCleanup(broker.close)
        request = {'font_id': 'fixture', **self.spec}
        with patch('font_broker.download', side_effect=self.download) as download:
            first = brokers[0].fetch(request)
            self.assertTrue(first['ok'], first)
            self.assertEqual(download.call_count, 2)
        with patch('font_broker.download', side_effect=AssertionError('network forbidden')):
            second = brokers[1].fetch({**request, 'text': '中'})
            self.assertEqual(second['font']['sha256'], first['font']['sha256'])
            self.assertEqual(second['font']['missing_characters'], ['中'])
        self.font = font_bytes(chars='ABCD123')
        with patch('font_broker.download', side_effect=self.download):
            other = brokers[2].fetch({**request, 'url': 'https://fonts.example/other.ttf'})
        self.assertNotEqual(other['font']['sha256'], first['font']['sha256'])
        with patch('font_broker.download', side_effect=AssertionError('network forbidden')):
            self.assertEqual(brokers[3].fetch(request)['font']['sha256'], first['font']['sha256'])

    def test_cache_oserror_is_nonfatal_and_catalog_can_reuse_verified_bytes(self):
        cache = self.root / 'cache'
        cache.mkdir()
        job = self.root / 'job'
        job.mkdir()
        regular = FontBroker(self.root, cache_dir=cache)
        later = FontBroker(job, cache_dir=cache)
        self.addCleanup(regular.close)
        self.addCleanup(later.close)
        with patch.object(f, 'catalog', return_value={'fonts': [{'id': 'fixture', **self.spec}]}), \
             patch('font_broker.catalog', side_effect=f.catalog):
            with patch('font_broker.download', side_effect=self.download), \
                 patch.object(regular, '_cache_lock', side_effect=PermissionError('read-only')):
                self.assertTrue(regular.fetch({'font_id': 'fixture'})['ok'])
            self.assertEqual(list(cache.iterdir()), [])
            self.assertTrue(regular.fetch({'font_id': 'fixture'})['ok'])
            with patch('font_broker.download', side_effect=AssertionError('network forbidden')):
                self.assertTrue(later.fetch({'font_id': 'fixture'})['ok'])

    def test_macos_sync_is_opt_in_and_clears_render_font_cache_for_ofl_only(self):
        home = self.root / 'fake-home'
        host_font = self.root / 'times.ttf'
        host_font.write_bytes(font_bytes('Times New Roman'))
        request = {'font_id': 'fixture', **self.spec}
        broker = FontBroker(self.root, cache_dir=self.root/'unused-cache')
        self.addCleanup(broker.close)
        with patch.object(Path, 'home', return_value=home), patch('font_broker.sys.platform', 'darwin'), \
             patch('font_broker.download', side_effect=self.download), \
             patch.object(f, 'system_font_candidates', return_value=[host_font]), \
             patch('macos_powerpoint_render.installed_font_families') as render_fonts, \
             patch('macos_powerpoint_render.mark_fonts_updated') as mark_updated:
            self.assertFalse(broker.fetch(request)['synced_to_host'])
            self.assertFalse(home.exists())
            synced = broker.fetch_for_preview(request, sync_host=True)
            self.assertTrue(synced['synced_to_host'], synced)
            render_fonts.cache_clear.assert_called_once()
            mark_updated.assert_called_once_with(clear_cache=False)
            # Re-syncing identical bytes must not request another PowerPoint restart.
            again = broker.fetch_for_preview(request, sync_host=True)
            self.assertTrue(again['synced_to_host'], again)
            mark_updated.assert_called_once_with(clear_cache=False)
            host = broker.fetch_for_preview({'font_id': 'times-new-roman-regular'}, sync_host=True)
            self.assertTrue(host['ok'], host)
            self.assertFalse(host['synced_to_host'])
            self.assertEqual([p.read_bytes() for p in (home/'Library/Fonts').glob('rick-ppt-*')], [self.font])
            self.assertEqual(render_fonts.cache_clear.call_count, 2)

    def test_linux_catalog_overlap_downloads_ofl_on_macos(self):
        noto = font_bytes('Noto Serif CJK SC', '中文')
        def dl(url):
            return (noto if url.endswith(('.otf', '.ttf')) else self.license, url, '')
        with patch.object(f.os.sys, 'platform', 'darwin'), \
             patch.object(f, 'system_font_candidates', return_value=[]):
            item = f.install(self.root, 'noto-serif-sc-regular', downloader=dl, text='中文')
            self.assertEqual(item['license'], 'OFL-1.1')
            self.assertEqual(item['family'], 'Noto Serif CJK SC')
            with self.assertRaises(FileNotFoundError):
                f.install(self.root, 'dejavu-serif-regular', downloader=dl)

    def test_catalog_mirrors_unique_ids_and_default_preview_guidance(self):
        source = Path(__file__).with_name('font-catalog.json')
        mirror = source.parents[1] / 'pptx-agent/skills/pptx/assets/font-catalog.json'
        self.assertEqual(source.read_bytes(), mirror.read_bytes())
        data = json.loads(source.read_bytes())
        for group, count in (('fonts', 33), ('pairings', 9)):
            self.assertEqual(len(data[group]), count)
            self.assertEqual(len({entry['id'] for entry in data[group]}), count)
        self.assertTrue(all(entry['mood'] and entry['use'] for entry in data['fonts'][13:]))
        self.assertIn('cjk-kai: lxgw-wenkai-regular, lxgw-wenkai-medium', f.catalog_summary())
        self.assertEqual(f.deployment_defaults('darwin')['east_asian'], 'SimSun')
        self.assertEqual(f.deployment_defaults('linux')['east_asian'], 'Noto Serif CJK SC')
        for platform in ('darwin', 'linux'):
            self.assertIn('pptx_font_preview', f.deployment_defaults(platform)['optional'])
    def test_mixed_native_text_uses_medium_and_semibold_legacy_names(self):
        from fontTools.ttLib import TTFont
        scripts=Path(__file__).parents[1]/'pptx-agent/skills/pptx/scripts';sys.path.insert(0,str(scripts));import native_canvas as canvas
        faces=[]
        for legacy,preferred,style,weight,chars in [('Test CJK Medium','Test CJK','Medium',500,'中文'),('Test Latin SemiBold','Test Latin','SemiBold',600,'English2026 ')]:
            face=TTFont(io.BytesIO(font_bytes(legacy,''.join(dict.fromkeys(chars)))))
            face['name'].setName(preferred,16,3,1,0x409);face['name'].setName(style,17,3,1,0x409);face['OS/2'].usWeightClass=weight
            path=self.root/(str(weight)+'.ttf');face.save(path);faces.append(path)
        workspace=self.root/'workspace';workspace.mkdir()
        with zipfile.ZipFile(scripts.parent/'assets/blank.pptx') as z:z.extractall(workspace)
        result=canvas.add_text(workspace,1,'中文 English 2026',faces[0],18,'202020',x=1,y=1,width=5,max_height=2,latin_font=faces[1])
        self.assertEqual(result['font_family'],'Test CJK Medium');self.assertEqual(result['latin_family'],'Test Latin SemiBold')
        tree=canvas.parse(workspace/'ppt/slides/slide1.xml');shape=next(x for x in tree.iter('{'+canvas.P+'}sp') if x.find('{'+canvas.P+'}nvSpPr/{'+canvas.P+'}cNvPr').get('id')==str(result['shape_id']))
        self.assertEqual(''.join(x.text for x in shape.iter('{'+canvas.A+'}t')),'中文 English 2026')
        self.assertGreater(len(list(shape.iter('{'+canvas.A+'}r'))),1)
        self.assertTrue(all(x.get('typeface')=='Test CJK Medium' for x in shape.iter('{'+canvas.A+'}ea')))
        self.assertTrue(all(x.get('typeface')=='Test Latin SemiBold' for x in shape.iter('{'+canvas.A+'}latin')))
        self.assertTrue(all(x.get('b')=='0' for x in shape.iter('{'+canvas.A+'}rPr')))
    def test_theme_change_keeps_native_slide_bytes_and_requires_available_faces(self):
        from lxml import etree as E
        self.install();workspace=self.root/'workspace';workspace.mkdir()
        with zipfile.ZipFile(Path(__file__).parents[1]/'pptx-agent/skills/pptx/assets/blank.pptx') as z:z.extractall(workspace)
        slide=(workspace/'ppt/slides/slide1.xml').read_bytes()
        with self.assertRaises(ValueError):f.set_theme(self.root,workspace,'Unavailable','Test Latin')
        f.set_theme(self.root,workspace,'Test Latin','Test Latin');self.assertEqual((workspace/'ppt/slides/slide1.xml').read_bytes(),slide)
        ns={'a':'http://schemas.openxmlformats.org/drawingml/2006/main'}
        tree=E.parse(str(workspace/'ppt/theme/theme1.xml'))
        self.assertTrue(all(x.get('typeface')=='Test Latin' for x in tree.findall('.//a:fontScheme/*/a:latin',ns)))



class HostFamilyTests(unittest.TestCase):
    def test_host_font_id_is_stable_and_safe(self):
        import font_assets
        self.assertEqual(font_assets.host_font_id('Hiragino Mincho ProN', 'W3'), 'host-hiragino-mincho-pron-w3')
        self.assertTrue(font_assets.host_font_id('游明朝', 'Regular').startswith('host-f'))

    def test_invalid_family_names_are_rejected(self):
        import font_assets
        for bad in ('', 'a:b', 'x\ny'):
            with self.assertRaises((ValueError, FileNotFoundError)):
                font_assets.find_host_face(bad)

    def test_configure_maps_windows_japanese_names(self):
        import tempfile, font_assets
        with tempfile.TemporaryDirectory() as temp:
            font_assets.configure(temp)
            conf = (Path(temp) / 'fonts.conf').read_text()
            self.assertIn('<family>Yu Mincho</family><prefer><family>YuMincho</family>', conf)
            self.assertIn('<family>Meiryo</family>', conf)


if __name__ == '__main__':
    unittest.main()

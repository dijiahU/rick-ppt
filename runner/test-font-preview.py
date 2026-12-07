"""Use actual TTF glyphs and a mocked downloader for font comparison tests."""
import base64
import io
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageFont

from font_broker import FontBroker
from font_preview import FontPreview, TOOL

font_bytes = runpy.run_path(str(Path(__file__).with_name('test-font-assets.py')))['font_bytes']


class FontPreviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.job = Path(temp.name)
        self.font = font_bytes('汉字样张', ''.join(dict.fromkeys('AB中文正文缺字2026·85%')))
        self.custom = {'font_id': 'off-catalog', 'family': '汉字样张',
                       'url': 'https://fonts.example/cjk.ttf', 'license_url': 'https://fonts.example/OFL.txt'}
        self.host = self.job / 'host.ttf'
        self.host.write_bytes(font_bytes('Local Latin', 'AB206·85%'))
        self.broker = FontBroker(self.job, cache_dir=self.job / 'disabled-cache')
        self.addCleanup(self.broker.close)
        self.preview = FontPreview({}, self.job, broker=self.broker)
        downloader = patch('font_broker.download', side_effect=self.download)
        downloader.start()
        self.addCleanup(downloader.stop)
        finder = patch('font_assets.find_host_face', return_value=(self.host, 0))
        self.finder = finder.start()
        self.addCleanup(finder.stop)

    def download(self, url):
        return (b'SIL OPEN FONT LICENSE Version 1.1' if url.endswith('.txt') else self.font, url, '')

    def call(self, **args):
        result = self.preview.handle({'tool': TOOL, 'arguments': args})
        return result, json.loads(result['contentItems'][0]['text'])

    def assert_png(self, result, body, background):
        preview = result['contentItems'][1]
        self.assertEqual(set(preview), {'type', 'imageUrl'})
        self.assertEqual(preview['type'], 'inputImage')
        prefix, payload = preview['imageUrl'].split(',', 1)
        self.assertEqual(prefix, 'data:image/png;base64')
        data = base64.b64decode(payload, validate=True)
        self.assertEqual(data, (self.job / body['specimen_path']).read_bytes())
        self.assertRegex(body['specimen_path'], r'^fonts/specimen-[0-9a-f]{8}\.png$')
        with io.BytesIO(data) as stream, Image.open(stream) as im:
            self.assertEqual((im.format, im.width), ('PNG', 1600))
            self.assertEqual(im.getpixel((0, 0)), background)
            return im.height

    def test_compare_catalog_host_and_custom_offline(self):
        catalog = {'fonts': [{**self.custom, 'id': 'catalog-demo'}]}
        with patch('font_assets.catalog', return_value=catalog):
            result, body = self.call(candidates=[{'font_id': 'catalog-demo'}, {'host': True, 'family': 'Local Latin'},
                                                 self.custom, {'font_id': 'host', 'family': 'Local Latin', 'style': 'Regular'}],
                                     title='中文A', subtitle='正文', body='B缺字🌙', theme='dark')
        self.assertTrue(result['success'], body)
        rows = body['candidates']
        self.assertEqual([row['label'] for row in rows], list('ABCD'))
        self.assertEqual([row['license'] for row in rows], ['OFL-1.1', 'host', 'OFL-1.1', 'host'])
        self.assertEqual(rows[2]['missing_characters'], ['🌙'])
        self.assertEqual(rows[1]['missing_characters'], sorted(set('中文正文缺字🌙')))
        self.assertTrue(all(row['weight'] == 400 and not row['synced_to_host'] for row in rows))
        self.assertTrue(all(row['specimen_path'] == body['specimen_path'] for row in rows))
        self.finder.assert_called_with('Local Latin', 'Regular')
        self.assertGreater(self.assert_png(result, body, (28, 32, 39)), 650)

    def test_render_failure_and_bad_download_have_independent_rows(self):
        truetype = ImageFont.truetype
        host_bytes = self.host.read_bytes()

        def load(path, *args, **kwargs):
            if isinstance(path, io.BytesIO) and path.getvalue() == host_bytes:
                raise OSError('Pillow rejected this face')
            return truetype(path, *args, **kwargs)

        with patch('font_preview.ImageFont.truetype', side_effect=load):
            result, body = self.call(candidates=[{'font_id': 'missing'}, {'host': True, 'family': 'Local Latin'},
                                                 self.custom], title='中文A', background_hex='123456', text_hex='#FFEEDD')
        self.assertTrue(result['success'], body)
        rows = body['candidates']
        self.assertEqual([row['ok'] for row in rows], [False, False, True])
        self.assertIn('Unknown font', rows[0]['error'])
        self.assertIn('Pillow rejected', rows[1]['error'])
        self.assert_png(result, body, (18, 52, 86))

    def test_all_unavailable_still_emit_a_diagnostic_specimen(self):
        result, body = self.call(candidates=[{'font_id': 'no-such-font'}], title='A')
        self.assertFalse(result['success'])
        self.assertFalse(body['candidates'][0]['ok'])
        self.assert_png(result, body, (250, 249, 246))

    def test_long_cjk_copy_wraps_and_six_candidates_fit(self):
        result, body = self.call(candidates=[self.custom] * 6, title='中' * 60, subtitle='文' * 120, body='字' * 200)
        self.assertTrue(result['success'], body)
        self.assertEqual([row['label'] for row in body['candidates']], list('ABCDEF'))
        self.assertGreater(self.assert_png(result, body, (250, 249, 246)), 1800)

    def test_rejects_invalid_request_and_specimen_symlink(self):
        schema = self.preview.specs()[0]['inputSchema']
        self.assertEqual(schema['required'], ['candidates', 'title'])
        for args in ({'candidates': [], 'title': 'A'},
                     {'candidates': [self.custom] * 7, 'title': 'A'},
                     {'candidates': [self.custom], 'title': ' '},
                     {'candidates': [self.custom], 'title': 'A', 'text_hex': '333'},
                     {'candidates': [self.custom], 'title': 'A', 'sync_host': 'yes'}):
            with self.subTest(args=args):
                self.assertFalse(self.call(**args)[0]['success'])
        outside = self.job / 'outside'
        outside.mkdir()
        (self.job / 'fonts').symlink_to(outside, target_is_directory=True)
        result, _ = self.call(candidates=[self.custom], title='A')
        self.assertFalse(result['success'])
        self.assertEqual(list(outside.iterdir()), [])

    def test_sync_cfg_and_per_call_override_use_a_temporary_home(self):
        self.preview = FontPreview({'sync_downloaded_fonts_to_host': True}, self.job, broker=self.broker)
        home = self.job / 'sandbox-home'
        with patch.object(Path, 'home', return_value=home), patch('font_broker.sys.platform', 'darwin'), \
                patch('macos_powerpoint_render.installed_font_families') as installed:
            result, body = self.call(candidates=[self.custom], title='A', sync_host=False)
            self.assertTrue(result['success'], body)
            self.assertFalse(home.exists())
            result, body = self.call(candidates=[self.custom], title='A')
            self.assertTrue(result['success'], body)
            self.assertTrue(body['candidates'][0]['synced_to_host'])
            installed.cache_clear.assert_called_once()
        self.assertEqual(len(list((home / 'Library/Fonts').glob('rick-ppt-*'))), 1)


if __name__ == '__main__':
    unittest.main()

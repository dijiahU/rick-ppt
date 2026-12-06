"""Offline tests for JSON inspiration, scoped image files and pinned HTTPS."""

import base64
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from PIL import Image

import inspiration_sources as inspiration


def picture(size=(640, 480), format='PNG'):
    output = io.BytesIO()
    Image.new('RGB', size, 'blue').save(output, format)
    return output.getvalue()


def post(title='Type &amp; Color', cover='https://cdn.example.org/cover.png'):
    return {'title': {'rendered': title}, 'link': 'https://bpando.org/article/',
            'excerpt': {'rendered': '<p>Palette &amp; layout. ' + 'X' * 300 + '</p>'},
            'date': '2026-11-01T12:30:00', '_embedded': {'wp:featuredmedia': [{'source_url': cover}]}}


class InspirationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.job = self.root / 'job'
        self.job.mkdir()
        self.fetch = Mock(return_value=[])
        self.download = Mock(return_value=picture())
        self.tool = inspiration.InspirationSources({}, self.job, fetch=self.fetch, download=self.download)

    def call(self, **args):
        response = self.tool.handle({'tool': inspiration.TOOL, 'arguments': args})
        return response, json.loads(response['contentItems'][0]['text'])

    def test_schema_and_funding_gates(self):
        spec, = self.tool.specs()
        self.assertEqual(spec['name'], 'pptx_inspiration')
        schema = spec['inputSchema']
        self.assertIs(schema['additionalProperties'], False)
        self.assertEqual(schema['required'], ['source'])
        self.assertEqual(schema['properties']['source']['enum'], ['bpando', 'filmgrab', 'pixls', 'drawpaint', 'brightcarbon'])
        for cfg in ({'inspiration_sources': False}, {'_customer_funded': True}, {'_model_profile': {'customer_funded': True}}):
            self.tool.cfg = cfg
            self.assertEqual(self.tool.specs(), [])
            response, result = self.call(source='bpando')
            self.assertFalse(response['success'])
            self.assertIs(result['reference_only'], True)
        self.fetch.assert_not_called()

    def test_invalid_parameters_never_fetch(self):
        for args in ({}, {'source': 'other'}, {'source': 'bpando', 'limit': True}, {'source': 'bpando', 'page': 6},
                     {'source': 'bpando', 'limit': 0}, {'source': 'bpando', 'query': 'x' * 151},
                     {'source': 'bpando', 'save_refs': 5}, {'source': 'bpando', 'url': 'https://evil.invalid/'}):
            with self.subTest(args=args):
                response, result = self.call(**args)
                self.assertFalse(response['success'])
                self.assertEqual(result['status'], 'invalid')
        self.fetch.assert_not_called()

    def test_wordpress_endpoints_and_parameters(self):
        endpoints = {'bpando': 'https://bpando.org/wp-json/wp/v2/posts', 'filmgrab': 'https://film-grab.com/wp-json/wp/v2/posts',
                     'drawpaint': 'https://drawpaintacademy.com/wp-json/wp/v2/posts',
                     'brightcarbon': 'https://www.brightcarbon.com/wp-json/wp/v2/articles'}
        for source, endpoint in endpoints.items():
            with self.subTest(source=source):
                _, result = self.call(source=source, query=' light & dark ', page=3, limit=2)
                url = self.fetch.call_args.args[0]
                self.assertEqual(url.split('?', 1)[0], endpoint)
                self.assertEqual(parse_qs(urlsplit(url).query), {'per_page': ['2'], 'page': ['3'], '_embed': ['1'], 'search': ['light & dark']})
                self.assertEqual(result['status'], 'no_results')
                self.assertIs(result['reference_only'], True)
        self.call(source='bpando')
        self.assertEqual(parse_qs(urlsplit(self.fetch.call_args.args[0]).query), {'per_page': ['6'], 'page': ['1'], '_embed': ['1']})

    def test_wordpress_page_out_of_range_returns_no_results(self):
        self.fetch.side_effect = HTTPError('https://bpando.org/', 400, 'page out of range', None, None)
        response, result = self.call(source='bpando', page=5)
        self.assertTrue(response['success'])
        self.assertEqual(result['status'], 'no_results')
        self.assertEqual(result['items'], [])
        self.download.assert_not_called()

    def test_preview_is_numbered_jpeg_and_items_are_reference_only(self):
        fallback = {**post('Fallback', 'http://cdn.example.org/invalid.png'),
                    'jetpack_featured_media_url': 'https://cdn.example.org/fallback.png'}
        self.fetch.return_value = [post(), fallback]
        response, result = self.call(source='bpando', limit=2)
        self.assertIs(result['reference_only'], True)
        self.assertEqual([row['n'] for row in result['items']], [1, 2])
        first = result['items'][0]
        self.assertEqual(first['title'], 'Type & Color')
        self.assertEqual(first['url'], 'https://bpando.org/article/')
        self.assertEqual(first['date'], '2026-11-01T12:30:00')
        self.assertTrue(first['excerpt'].startswith('Palette & layout.'))
        self.assertEqual(len(first['excerpt']), 240)
        self.assertTrue(all(row['reference_only'] is True for row in result['items']))
        self.assertNotIn('web-media-proxy.py', str(response))
        self.assertEqual(result['saved_refs'], [])
        self.assertFalse((self.job / 'references').exists())
        attached = response['contentItems'][1]
        self.assertEqual(attached['type'], 'inputImage')
        self.assertTrue(attached['imageUrl'].startswith('data:image/jpeg;base64,'))
        with Image.open(io.BytesIO(base64.b64decode(attached['imageUrl'].split(',', 1)[1]))) as image:
            self.assertEqual((image.format, image.size), ('JPEG', (400, 220)))
        self.assertEqual([call.args[0] for call in self.download.call_args_list],
                         ['https://cdn.example.org/cover.png', 'https://cdn.example.org/fallback.png'])
        self.assertTrue(all(call.kwargs['limit'] == inspiration.THUMB_BYTES for call in self.download.call_args_list))

    def test_pixls_latest_skips_text_only_pinned_topic_and_offsets_page(self):
        self.fetch.return_value = {'topic_list': {'topics': [
            {'id': 1, 'slug': 'intro', 'title': 'Pinned intro', 'pinned': True},
            {'id': 2, 'slug': 'garden', 'title': 'Garden', 'image_url': '/uploads/garden.jpg', 'excerpt': 'CC-BY-SA 4.0'},
            {'id': 3, 'slug': 'ink', 'title': 'Ink', 'excerpt': 'No licence in excerpt'},
        ]}}
        _, result = self.call(source='pixls', page=3)
        self.fetch.assert_called_once_with('https://discuss.pixls.us/c/processing/playraw/30.json?page=2')
        self.download.assert_called_once_with('https://discuss.pixls.us/uploads/garden.jpg', limit=inspiration.THUMB_BYTES)
        self.assertEqual([row['title'] for row in result['items']], ['Garden', 'Ink'])
        self.assertEqual(result['items'][0]['url'], 'https://discuss.pixls.us/t/garden/2')
        self.assertEqual([row['license'] for row in result['items']],
                         ['CC-BY-SA 4.0', 'Check thread for CC licence (reference only by default)'])

    def test_pixls_search_fetches_bounded_details_and_continues_after_failure(self):
        self.fetch.side_effect = [
            {'topics': [{'id': n, 'title': 'Tree', 'slug': 'tree', 'image_url': None} for n in (7, 8, 9)]},
            OSError('no response'),
            {'image_url': 'https://media.example.org/tree.jpg', 'post_stream': {'posts': [{'cooked': '<p>Licensed CC0.</p>'}]}},
        ]
        _, result = self.call(source='pixls', query='tree', page=2, limit=2)
        search, first, second = [call.args[0] for call in self.fetch.call_args_list]
        self.assertEqual(urlsplit(search).path, '/search.json')
        self.assertEqual(parse_qs(urlsplit(search).query), {'q': ['tree #processing:playraw'], 'page': ['2']})
        self.assertEqual((first, second), ('https://discuss.pixls.us/t/7.json', 'https://discuss.pixls.us/t/8.json'))
        self.download.assert_called_once_with('https://media.example.org/tree.jpg', limit=inspiration.THUMB_BYTES)
        self.assertEqual(result['items'][1]['license'], 'CC0')
        self.assertEqual(result['items'][1]['excerpt'], 'Licensed CC0.')

    def test_save_refs_skips_small_images_preserves_bytes_and_never_clobbers_names(self):
        small, large = picture((80, 80)), picture()
        self.fetch.return_value = [post(cover='https://cdn.example.org/small.png'), post()]
        self.download.side_effect = lambda url, *, limit: small if url.endswith('small.png') else large
        folder = self.job / 'references/design-web'
        folder.mkdir(parents=True)
        (folder / '1.jpg').write_bytes(b'browser capture')
        stem = hashlib.sha256(large).hexdigest()[:8]
        collision = folder / f'api-bpando-2-{stem}.png'
        external = self.root / 'outside.png'
        external.write_bytes(b'existing')
        collision.symlink_to(external)
        _, result = self.call(source='bpando', save_refs=1, limit=2)
        ref, = result['saved_refs']
        self.assertEqual(result['items'][1]['ref_file'], ref)
        self.assertNotIn('ref_file', result['items'][0])
        self.assertEqual((self.job / ref).read_bytes(), large)
        self.assertRegex(ref, r'^references/design-web/api-bpando-2-[a-f0-9]{8}\.png$')
        self.assertTrue(collision.is_symlink())
        self.assertEqual(external.read_bytes(), b'existing')
        self.assertEqual((folder / '1.jpg').read_bytes(), b'browser capture')
        self.assertEqual(list(folder.glob('*.pending')), [])
        self.assertEqual(self.download.call_args_list[-1].kwargs['limit'], inspiration.REFERENCE_BYTES)

    def test_symlinked_reference_directories_are_never_written(self):
        self.fetch.return_value = [post()]
        outside = self.root / 'outside'
        outside.mkdir()
        for parent in (self.job, self.job / 'references'):
            if parent != self.job:
                parent.mkdir()
            target = parent / ('references' if parent == self.job else 'design-web')
            target.symlink_to(outside, target_is_directory=True)
            _, result = self.call(source='bpando', save_refs=1)
            self.assertEqual(result['saved_refs'], [])
            self.assertEqual(list(outside.iterdir()), [])
            target.unlink()

    def test_image_validation_keeps_pixel_policy_local(self):
        before = Image.MAX_IMAGE_PIXELS
        test_cases = (picture((9000, 20)), picture((6000, 6000)), picture(format='BMP'),
                      b'not an image', b'x' * (inspiration.REFERENCE_BYTES + 1))
        self.fetch.return_value = [post()]
        for data in test_cases:
            self.download.return_value = data
            _, result = self.call(source='bpando', save_refs=1)
            self.assertEqual(result['saved_refs'], [])
        self.assertEqual(Image.MAX_IMAGE_PIXELS, before)


class TransportTests(unittest.TestCase):
    @staticmethod
    def curl_reply(code, redirect='', body=b''):
        def run(command, **kwargs):
            Path(command[command.index('--output') + 1]).write_bytes(body)
            return subprocess.CompletedProcess(command, 0, f'{code}\n{redirect}'.encode(), b'')
        return run

    def test_api_uses_fixed_hosts_and_refuses_redirects(self):
        url = 'https://www.brightcarbon.com/wp-json/wp/v2/articles'
        with (patch.object(inspiration.web_media, 'local_proxy', return_value=None),
              patch.object(inspiration.web_media, 'resolve_url', return_value=(url, 'www.brightcarbon.com:443:8.8.8.8')) as dns,
              patch.object(inspiration.subprocess, 'run', side_effect=self.curl_reply(302, 'https://evil.invalid/')) as curl):
            with self.assertRaises(HTTPError):
                inspiration._fetch_json(url)
            self.assertEqual(dns.call_count, 1)
            self.assertEqual(curl.call_count, 1)
            command = curl.call_args.args[0]
            self.assertIn('--resolve', command)
            self.assertEqual(command[command.index('--max-redirs') + 1], '0')
            for blocked in ('https://evil.invalid/', 'https://user@www.brightcarbon.com/', 'https://www.brightcarbon.com:444/'):
                with self.assertRaises(ValueError):
                    inspiration._fetch_json(blocked)
            self.assertEqual(dns.call_count, 1)

    def test_images_pin_every_hop_including_proxy_connect_target(self):
        first = 'https://one.example.org/cover'
        second = 'https://two.example.org/picture'
        proxy = 'http://127.0.0.1:9000'
        routes = [self.curl_reply(302, second), self.curl_reply(200, body=b'picture')]
        with (patch.object(inspiration.web_media, 'local_proxy', return_value=proxy),
              patch.object(inspiration.web_media, 'resolve_url', side_effect=[(first, 'one.example.org:443:8.8.8.8'),
                                                                            (second, 'two.example.org:443:1.1.1.1')]) as dns,
              patch.object(inspiration.subprocess, 'run', side_effect=lambda *args, **kwargs: routes.pop(0)(*args, **kwargs)) as curl):
            self.assertEqual(inspiration._download_image(first, limit=20), b'picture')
        self.assertEqual([call.args for call in dns.call_args_list], [(first, proxy), (second, proxy)])
        for call, pin in zip(curl.call_args_list, ('one.example.org:443:8.8.8.8:443', 'two.example.org:443:1.1.1.1:443')):
            command = call.args[0]
            self.assertEqual(command[command.index('--connect-to') + 1], pin)
            self.assertEqual(command[command.index('--proto') + 1], '=https')
            self.assertEqual(command[command.index('--max-filesize') + 1], '20')
            self.assertEqual(call.kwargs['env'], {'PATH': '/usr/bin:/bin'})

    def test_private_and_unverified_fake_ip_redirects_never_reach_curl(self):
        start = 'https://8.8.8.8/cover'
        with (patch.object(inspiration.web_media, 'local_proxy', return_value=None),
              patch.object(inspiration.web_media.socket, 'getaddrinfo', return_value=[(0, 0, 0, '', ('198.18.0.2', 443))]),
              patch.object(inspiration.web_media, 'dns_addresses', return_value=['198.18.0.2']),
              patch.object(inspiration.subprocess, 'run') as curl):
            for redirect in ('https://127.0.0.1/image.png', 'https://fake.example.org/image.png', 'http://8.8.8.8/cover',
                             'https://@8.8.8.8/cover', 'https://8.8.8.8:8443/cover'):
                with self.subTest(redirect=redirect):
                    curl.reset_mock(side_effect=True)
                    curl.side_effect = self.curl_reply(302, redirect)
                    with self.assertRaises(ValueError):
                        inspiration._download_image(start, limit=20)
                    self.assertEqual(curl.call_count, 1)

    def test_transfer_size_and_number_of_hops_are_bounded(self):
        start = 'https://8.8.8.8/cover'
        with (patch.object(inspiration.web_media, 'local_proxy', return_value=None),
              patch.object(inspiration.subprocess, 'run') as curl):
            curl.side_effect = self.curl_reply(200, body=b'oversized')
            with self.assertRaisesRegex(ValueError, 'byte limit'):
                inspiration._download_image(start, limit=4)
            curl.reset_mock(side_effect=True)
            curl.side_effect = self.curl_reply(302, start)
            with self.assertRaises(HTTPError):
                inspiration._download_image(start, limit=4)
            self.assertEqual(curl.call_count, 5)


if __name__ == '__main__':
    unittest.main()

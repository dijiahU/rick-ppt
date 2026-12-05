"""Offline checks of the dedicated-browser tool boundary (no browser launched)."""
import json
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import cdp_browser as cb
from browser_sources import (SITE, X, BESTPITCH, FONTSINUSE, BPANDO, SITEINSPIRE, BRANDIDENTITY,
                             IIBAWARDS, PUDDING, DESIGNSPIRATION, MINIMALISSIMO, EYEONDESIGN,
                             SITE_HOSTS, configured_sites, source_url)


class Tests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.cfg = {'browser_research': {'enabled': True, 'browser': 'edge', 'sites': [SITE, X]}}
        self.tool = cb.BrowseTool(self.cfg, t.name)

    def test_only_https_urls_on_authorized_sites(self):
        sites = [SITE, X]
        self.assertTrue(cb.allowed('https://www.pinterest.com/search/pins/?q=a', sites))
        self.assertTrue(cb.allowed('https://x.com/search?q=a', sites))
        for url in ('http://x.com/', 'https://evil.example/', 'https://x.com.evil.example/', 'file:///etc/hosts'):
            self.assertFalse(cb.allowed(url, sites), url)

    def test_rejected_url_never_starts_a_browser(self):
        with patch.object(cb, 'PipeBrowser') as browser:
            reply = self.tool.handle({'arguments': {'url': 'https://evil.example/'}})
        self.assertFalse(reply['success']); browser.assert_not_called()

    def test_design_site_opt_in_public_sources_and_aliases(self):
        new_hosts = {IIBAWARDS: ('www.informationisbeautifulawards.com', 'informationisbeautifulawards.com'),
                     PUDDING: ('pudding.cool', 'www.pudding.cool'),
                     DESIGNSPIRATION: ('www.designspiration.com', 'designspiration.com'),
                     MINIMALISSIMO: ('minimalissimo.com', 'www.minimalissimo.com'),
                     EYEONDESIGN: ('eyeondesign.aiga.org',)}
        for site, hosts in new_hosts.items():
            self.assertEqual(site, 'https://' + hosts[0])
            self.assertEqual(SITE_HOSTS[site], hosts)
        sites = [FONTSINUSE, BPANDO, SITEINSPIRE, BRANDIDENTITY, BESTPITCH, *new_hosts]
        self.assertEqual(configured_sites({'browser_research': {'sites': sites}}), sites)
        for site in sites:
            for host in SITE_HOSTS[site]:
                origin = 'https://' + host
                for suffix in ('/work/typography', '/search?q=book', '/?s=book', '/?type=work&category=art&categories=maps'):
                    url = origin + suffix
                    self.assertEqual(source_url(url, site), url)
                    self.assertTrue(cb.allowed(url, [site]))
                    self.assertFalse(cb.allowed(url, [SITE]))
                self.assertEqual(source_url(origin + '/?category=maps&utm_source=unused', site), origin + '/?category=maps')
                for url in ('http://' + host, 'https://me:pwd@' + host, origin + '/%6cogin',
                            origin + '/my-account/', origin + '/wp-login.php', origin + '/?access_token=secret',
                            origin + '/?category=maps&auth=', 'https://unlisted.' + host + '/',
                            origin + '/?X-Amz-Signature=', origin + '.example.org/'):
                    self.assertIsNone(source_url(url, site), url)
                    self.assertFalse(cb.allowed(url, [site]), url)

    def test_read_page_image_thresholds_on_each_origin(self):
        fixture = """
        const document = {title: '', querySelectorAll: () => [],
          images: [[220,160,'grid.jpg'], [219,160,'narrow.jpg'], [220,159,'short.jpg'],
                   [400,250,'feature.jpg'], [400,250,'art.svg'], [400,250,'logo.jpg'],
                   [150,100,'pin.jpg']].map(([naturalWidth,naturalHeight,file]) => ({
            naturalWidth, naturalHeight, alt: '', closest: () => null,
            src: (file === 'pin.jpg' ? 'https://i.pinimg.com/' : 'https://cdn.example/') + file
          }))};
        """
        hosts = ['designspiration.com', 'www.designspiration.com', 'minimalissimo.com', 'www.pinterest.com']
        script = (fixture + 'const results = ' + json.dumps(hosts) + '.map(hostname => {const location = {hostname};'
                  + 'return (' + cb.READ_PAGE + ').images.map(i => i.src.split("/").pop());});'
                  + 'console.log(JSON.stringify(results));')
        result = subprocess.check_output(['node', '-e', script], text=True)
        self.assertEqual(json.loads(result), [['grid.jpg', 'feature.jpg'], ['grid.jpg', 'feature.jpg'],
                                              ['feature.jpg'], ['pin.jpg']])

    def test_save_images_on_authorized_design_page(self):
        url = FONTSINUSE + '/uses/poster'
        src = 'https://cdn.example.org/poster.webp'
        data = io.BytesIO()
        Image.new('RGB', (600, 350), 'blue').save(data, 'WEBP')
        tool = cb.BrowseTool({'browser_research': {'sites': [FONTSINUSE]}}, self.tool.job)
        tool.browser = Mock()
        tool.browser.read.return_value = ({'url': url, 'images': [{'src': src, 'alt': 'Poster', 'pin': url}]}, b'JPEG')
        with patch.object(cb, '_download_reference', return_value=data.getvalue()) as download:
            reply = tool.handle({'arguments': {'url': url, 'save_images': 1}})
        download.assert_called_once_with(src)
        self.assertTrue(reply['success'])
        saved, = json.loads(reply['contentItems'][0]['text'])['saved_images']
        self.assertEqual(Path(saved['file']).parent.as_posix(), 'references/design-web')
        self.assertEqual(Path(saved['file']).suffix, '.webp')
        self.assertEqual(saved, {'file': saved['file'], 'alt': 'Poster', 'source': src, 'pin': url})
        self.assertEqual((tool.job / saved['file']).read_bytes(), data.getvalue())

    def test_saving_rejects_private_redirects_small_large_and_invalid_files(self):
        # Exercise the real redirect loop with only its outbound transport replaced.
        def redirect(cmd, **kwargs):
            self.assertIn('93.184.216.34:443:93.184.216.34', cmd)
            self.assertEqual(cmd[cmd.index('--max-filesize') + 1], str(15 * 1024 * 1024))
            return Mock(returncode=0, stdout=b'302\nhttps://127.0.0.1/internal')
        src = 'https://93.184.216.34/work.jpg'
        with patch('web_media.local_proxy', return_value=None), patch.object(cb.subprocess, 'run', side_effect=redirect) as curl:
            self.assertEqual(self.tool._save_pins([{'src': src}], 1), [])
            curl.assert_called_once()
        tiny = io.BytesIO()
        Image.new('RGB', (399, 249)).save(tiny, 'PNG')
        for body in (tiny.getvalue(), b'\xff\xd8\xffbad'):
            with patch.object(cb, '_download_reference', return_value=body):
                self.assertEqual(self.tool._save_pins([{'src': src}], 1), [])
        def oversized(cmd, **kwargs):
            with Path(cmd[cmd.index('--output') + 1]).open('wb') as payload:
                payload.truncate(15 * 1024 * 1024 + 1)
            return Mock(returncode=0, stdout=b'200\n')
        with patch('web_media.local_proxy', return_value=None), patch.object(cb.subprocess, 'run', side_effect=oversized):
            with self.assertRaisesRegex(ValueError, 'size limit'):
                cb._download_reference(src)
        self.assertFalse((self.tool.job / 'references/design-web').exists())

    def test_pinterest_tries_original_then_verified_fallback(self):
        src = 'https://i.pinimg.com/736x/abc.png'
        original = 'https://i.pinimg.com/originals/abc.png'
        data = io.BytesIO()
        Image.new('RGB', (500, 300)).save(data, 'PNG')
        with patch.object(cb, '_download_reference', side_effect=[ValueError('missing'), data.getvalue()]) as fetch:
            saved, = self.tool._save_pins([{'src': src, 'alt': '', 'pin': None}], 1)
        self.assertEqual([c.args[0] for c in fetch.call_args_list], [original, src])
        self.assertEqual(saved['source'], src)
        self.assertEqual(saved['file'], 'references/pinterest/1.png')

    def test_read_returns_text_and_screenshot(self):
        class Fake:
            def __init__(self, headless=True): self.headless = headless
            def read(self, url): return {'title': 'T', 'url': url, 'text': 'hello', 'links': []}, b'\xff\xd8jpeg'
            def close(self): pass
        with patch.object(cb, 'PipeBrowser', Fake):
            reply = self.tool.handle({'arguments': {'url': 'https://x.com/search?q=silk'}})
        self.assertTrue(reply['success'])
        self.assertEqual(json.loads(reply['contentItems'][0]['text'])['text'], 'hello')
        self.assertTrue(reply['contentItems'][1]['imageUrl'].startswith('data:image/jpeg;base64,'))
        saved = json.loads(reply['contentItems'][0]['text'])['screenshot_file']
        self.assertEqual(saved, 'references/browse/1.jpg')
        self.assertEqual((Path(self.tool.job) / saved).read_bytes(), b'\xff\xd8jpeg')

    def test_local_settings_name_only_known_sites(self):
        # One unknown site makes configured_sites() reject the whole list, silently disabling browsing.
        from browser_sources import SITE_HOSTS, configured_sites
        settings = Path(__file__).resolve().parent / 'settings.local.json'
        if settings.is_file():
            cfg = json.loads(settings.read_text())
            sites = (cfg.get('browser_research') or {}).get('sites') or []
            self.assertEqual([s for s in sites if s not in SITE_HOSTS], [])
            if sites:self.assertEqual(configured_sites(cfg), sites)

    def test_profile_lives_outside_the_repository(self):
        self.assertFalse(cb.PROFILE.resolve().is_relative_to(Path(__file__).resolve().parents[1]))

    def test_shared_browser_closes_when_last_tool_releases_and_reclaims_dead_lock(self):
        closed = []
        class Fake:
            def __init__(self, headless=True): self.headless = headless
            def read(self, url): return {'title': 'T', 'url': url, 'text': 'ok', 'links': []}, b'\xff\xd8jpeg'
            def close(self): closed.append(self.headless)
        cb._close_all_shared()
        with patch.object(cb, 'PipeBrowser', Fake):
            other = cb.BrowseTool(self.cfg, self.tool.job)
            self.assertTrue(self.tool.handle({'arguments': {'url': 'https://x.com/search?q=a'}})['success'])
            self.assertTrue(other.handle({'arguments': {'url': 'https://x.com/search?q=b'}})['success'])
            self.tool.close()
            self.assertEqual(closed, [])
            other.close()
            self.assertEqual(closed, [True])
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp) / 'edge-profile'
            prof.mkdir()
            (prof / 'SingletonLock').symlink_to(f'{cb.socket.gethostname()}-99999999')
            b = cb.PipeBrowser(profile=prof)
            with patch('os.kill', side_effect=ProcessLookupError):
                self.assertTrue(b._cleanup_stale_or_orphan_lock())
            self.assertFalse((prof / 'SingletonLock').exists())

    def test_ephemeral_fallback_when_dedicated_profile_locked_by_live_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp) / 'edge-profile'
            prof.mkdir()
            (prof / 'SingletonLock').symlink_to('other-host-123')
            b = cb.PipeBrowser(profile=prof, executable=__file__)
            launched = []
            def fake_launch(p, *, force_headless=False):
                launched.append((p, force_headless))
                if p == prof:
                    raise cb.CdpError('Edge closed the DevTools pipe')
            with patch.object(b, '_launch', side_effect=fake_launch):
                b.start()
            self.assertEqual(len(launched), 2)
            self.assertEqual(launched[0], (prof, False))
            self.assertNotEqual(launched[1][0], prof)
            self.assertTrue(launched[1][1])
            self.assertIsNotNone(b._ephemeral)
            eph_dir = Path(b._ephemeral.name)
            b.close()
            self.assertFalse(eph_dir.exists())

    def test_orphan_match_is_exact_and_double_close_never_closes_reused_fd(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp) / 'edge-profile'
            b = cb.PipeBrowser(profile=prof, executable='/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge')
            self.assertTrue(b._matches_orphan_edge(
                f'/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge --remote-debugging-pipe --user-data-dir={prof} about:blank'))
            self.assertFalse(b._matches_orphan_edge(
                f'/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge --remote-debugging-pipe --user-data-dir={prof}-personal about:blank'))
            self.assertFalse(b._matches_orphan_edge(
                f'/usr/bin/other --remote-debugging-pipe --user-data-dir={prof}'))
            r1, w1 = cb.os.pipe()
            b.from_browser, b.to_browser = r1, w1
            b.close()
            self.assertIsNone(b.from_browser); self.assertIsNone(b.to_browser)
            r2, w2 = cb.os.pipe()
            try:
                b.close()  # Must not close newly allocated FDs r2/w2.
                cb.os.write(w2, b'ok')
                self.assertEqual(cb.os.read(r2, 2), b'ok')
            finally:
                cb.os.close(r2); cb.os.close(w2)


    def test_pre_request_guard_and_symlink_screenshot_rejection(self):
        from browser_sources import FONTSINUSE
        sites = [FONTSINUSE]
        cb._DNS_PUBLIC_CACHE.clear()
        fake_public = [(cb.socket.AF_INET, cb.socket.SOCK_STREAM, 6, '', ('93.184.216.34', 0))]
        fake_private = [(cb.socket.AF_INET, cb.socket.SOCK_STREAM, 6, '', ('127.0.0.1', 0))]
        with patch.object(cb.socket, 'getaddrinfo', return_value=fake_public):
            self.assertTrue(cb._request_permitted('https://fontsinuse.com/search?terms=editorial', 'Document', sites))
            self.assertFalse(cb._request_permitted('https://evil.example/', 'Document', sites))
            self.assertFalse(cb._request_permitted('http://127.0.0.1:8080/admin', 'Document', sites))
            self.assertFalse(cb._request_permitted('http://169.254.169.254/latest/meta-data/', 'Image', sites))
            self.assertFalse(cb._request_permitted('file:///etc/passwd', 'Image', sites))
            self.assertTrue(cb._request_permitted('https://assets.fontsinuse.com/pic.jpg', 'Image', sites))
            self.assertTrue(cb._request_permitted('data:image/png;base64,abc', 'Image', sites))
        cb._DNS_PUBLIC_CACHE.clear()
        with patch.object(cb.socket, 'getaddrinfo', return_value=fake_private):
            self.assertFalse(cb._request_permitted('https://fontsinuse.com/rebind', 'Document', sites))
            self.assertFalse(cb._request_permitted('https://rebind.example/img.jpg', 'Image', sites))
        cb._DNS_PUBLIC_CACHE.clear()
        with tempfile.TemporaryDirectory() as outside:
            (Path(self.tool.job) / 'references').mkdir(parents=True, exist_ok=True)
            (Path(self.tool.job) / 'references' / 'browse').symlink_to(outside)
            class Fake:
                def __init__(self, headless=True): self.headless = headless
                def read(self, url): return {'title': 'T', 'url': url, 'text': 'hi', 'links': []}, b'\xff\xd8jpeg'
                def close(self): pass
            cb._close_all_shared()
            try:
                with patch.object(cb, 'PipeBrowser', Fake):
                    with self.assertRaises(ValueError):
                        self.tool.handle({'arguments': {'url': 'https://x.com/search?q=test'}})
            finally:
                cb._close_all_shared()
            self.assertEqual(list(Path(outside).iterdir()), [])


if __name__ == '__main__': unittest.main()

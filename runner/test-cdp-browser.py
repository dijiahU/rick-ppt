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
import web_media
from browser_sources import (SITE, X, BESTPITCH, FONTSINUSE, BPANDO, SITEINSPIRE, BRANDIDENTITY,
                             IIBAWARDS, PUDDING, DESIGNSPIRATION, MINIMALISSIMO, EYEONDESIGN,
                             DESIGN_SITES, SITE_HOSTS, configured_sites, source_url)


class PublicHostTests(unittest.TestCase):
    host = 'www.pinterest.com'
    proxy_url = 'http://127.0.0.1:8080'

    def setUp(self):
        cb._DNS_PUBLIC_CACHE.clear()
        self.addCleanup(cb._DNS_PUBLIC_CACHE.clear)
        self.proxy = self.enterContext(patch.object(web_media, 'local_proxy', return_value=None))
        self.lookup = self.enterContext(patch.object(cb.socket, 'getaddrinfo'))
        self.doh = self.enterContext(patch.object(web_media, 'dns_addresses', return_value=['93.184.216.34']))
        self.addresses('198.18.0.28')

    def addresses(self, *ips):
        self.lookup.return_value = [(None, cb.socket.SOCK_STREAM, 6, '', (ip, 0)) for ip in ips]

    def test_fake_ip_and_mapped_fake_ip_use_public_dns(self):
        self.addresses('198.18.0.28', '::ffff:198.19.0.29', '2001:2::18')
        self.proxy.return_value = self.proxy_url
        self.assertTrue(cb._host_resolves_public(' WWW.PINTEREST.COM '))
        self.lookup.assert_called_once_with(self.host, None, type=cb.socket.SOCK_STREAM)
        self.doh.assert_called_once_with(self.host, self.proxy_url, timeout=5.0)

    def test_fake_ip_without_proxy_still_verifies_public_dns(self):
        self.assertTrue(cb._host_resolves_public(self.host))
        self.doh.assert_called_once_with(self.host, None, timeout=5.0)

    def test_fake_ip_rejects_unusable_public_dns_answers(self):
        for addresses in (['93.184.216.34', '10.0.0.2'], [], ['invalid']):
            with self.subTest(addresses=addresses):
                cb._DNS_PUBLIC_CACHE.clear()
                self.doh.return_value = addresses
                self.assertFalse(cb._host_resolves_public(self.host))
        for error in (web_media.MediaError('dns_unavailable', 'Offline'), OSError('Offline'), ValueError('Invalid')):
            with self.subTest(error=error):
                cb._DNS_PUBLIC_CACHE.clear()
                self.doh.side_effect = error
                self.assertFalse(cb._host_resolves_public(self.host))
        self.assertEqual(self.doh.call_count, 6)

    def test_local_hosts_and_nonpublic_literals_never_resolve(self):
        for host in ('', 'localhost', 'foo.localhost', 'foo.local', 'foo.internal', 'foo.local.',
                     '198.18.0.28', '127.0.0.1', '169.254.169.254', '10.0.0.2',
                     '[::1]', '[fec0::1]', '[64:ff9b::1]', '[2001:2::18]', '[::ffff:198.18.0.28]', '[::ffff:127.0.0.1]'):
            with self.subTest(host=host):
                self.assertFalse(cb._host_resolves_public(host))
        self.assertFalse(web_media.is_public_ip('fec0::1'))
        self.assertFalse(web_media.is_public_ip('64:ff9b::1'))
        self.assertTrue(web_media.is_public_ip('2606:2800:220:1:248:1893:25c8:1946'))
        self.assertTrue(cb._host_resolves_public('[::ffff:93.184.216.34]'))
        self.proxy.assert_not_called()
        self.lookup.assert_not_called()
        self.doh.assert_not_called()

    def test_other_nonpublic_answers_never_use_public_dns(self):
        self.proxy.return_value = self.proxy_url
        for addresses in (('10.0.0.2',), ('fec0::1',), ('64:ff9b::1',), ('198.18.0.28', '127.0.0.1'),
                          ('198.18.0.28', '::ffff:169.254.169.254'), ('198.18.0.28', '93.184.216.34')):
            with self.subTest(addresses=addresses):
                cb._DNS_PUBLIC_CACHE.clear()
                self.addresses(*addresses)
                self.assertFalse(cb._host_resolves_public(self.host))
        self.doh.assert_not_called()

    def test_lookup_failure_or_empty_answers_require_a_proxy(self):
        for error in (OSError('Local DNS unavailable'), None):
            with self.subTest(error=error):
                cb._DNS_PUBLIC_CACHE.clear()
                self.doh.reset_mock()
                self.addresses()
                self.lookup.side_effect = error
                self.proxy.return_value = None
                self.assertFalse(cb._host_resolves_public(self.host))
                self.doh.assert_not_called()
                self.proxy.return_value = self.proxy_url
                self.assertTrue(cb._host_resolves_public(self.host))
                self.doh.assert_called_once_with(self.host, self.proxy_url, timeout=5.0)

    def test_invalid_proxy_is_rejected_before_dns(self):
        self.proxy.side_effect = web_media.MediaError('proxy_configuration', 'Invalid proxy')
        self.assertFalse(cb._host_resolves_public(self.host))
        self.lookup.assert_not_called()
        self.doh.assert_not_called()

    def test_cache_reuses_answers_for_each_host_and_proxy(self):
        self.assertTrue(cb._host_resolves_public(self.host))
        self.assertTrue(cb._host_resolves_public(self.host))
        self.doh.assert_called_once_with(self.host, None, timeout=5.0)
        self.proxy.return_value = self.proxy_url
        self.assertTrue(cb._host_resolves_public(self.host))
        self.assertEqual(self.doh.call_count, 2)
        self.doh.assert_called_with(self.host, self.proxy_url, timeout=5.0)
        self.assertTrue(cb._host_resolves_public('i.pinimg.com'))
        self.assertEqual(self.doh.call_count, 3)
        self.doh.assert_called_with('i.pinimg.com', self.proxy_url, timeout=5.0)

    def test_cache_ttl_depends_on_public_dns_result(self):
        for addresses, ok, ttl in ((['93.184.216.34'], True, 60), (['127.0.0.1'], False, 15)):
            with self.subTest(ok=ok), patch.object(cb.time, 'monotonic', return_value=100) as clock:
                cb._DNS_PUBLIC_CACHE.clear()
                self.doh.reset_mock()
                self.doh.return_value = addresses
                self.assertIs(cb._host_resolves_public(self.host), ok)
                clock.return_value += ttl - 1
                self.assertIs(cb._host_resolves_public(self.host), ok)
                self.doh.assert_called_once()
                clock.return_value += 1
                self.assertIs(cb._host_resolves_public(self.host), ok)
                self.assertEqual(self.doh.call_count, 2)

    def test_cache_evicts_oldest_entry_at_capacity(self):
        cb._DNS_PUBLIC_CACHE.update({(f'host{i}.example', None): ('93.184.216.34', float('inf')) for i in range(1024)})
        self.assertTrue(cb._host_resolves_public(self.host))
        self.assertEqual(len(cb._DNS_PUBLIC_CACHE), 1024)
        self.assertNotIn(('host0.example', None), cb._DNS_PUBLIC_CACHE)
        self.assertIn((self.host, None), cb._DNS_PUBLIC_CACHE)

    def test_request_blocks_plain_http_and_non_443_ports(self):
        self.assertFalse(cb._request_permitted('http://i.pinimg.com/pic.jpg', 'Image', [SITE]))
        self.assertFalse(cb._request_permitted('https://i.pinimg.com:8443/pic.jpg', 'Image', [SITE]))
        self.assertEqual(cb._parse_connect_host('CONNECT fontsinuse.com:443 HTTP/1.1'), 'fontsinuse.com')
        self.assertEqual(cb._parse_connect_host('CONNECT [2606:2800:220:1:248:1893:25c8:1946]:443 HTTP/1.1'),
                         '2606:2800:220:1:248:1893:25c8:1946')
        for bad in ('GET http://fontsinuse.com/ HTTP/1.1', 'CONNECT fontsinuse.com:80 HTTP/1.1',
                    'CONNECT 127.0.0.1:8080 HTTP/1.1', 'CONNECT user@fontsinuse.com:443 HTTP/1.1',
                    'CONNECT [::1:443 HTTP/1.1', 'CONNECT fontsinuse.com:443 HTTP/2.0'):
            self.assertIsNone(cb._parse_connect_host(bad), bad)

    def test_request_time_budget_depends_on_resource_type(self):
        self.assertTrue(cb._request_permitted(f'https://{self.host}/', 'Document', [SITE]))
        self.doh.assert_called_once_with(self.host, None, timeout=5.0)
        self.assertTrue(cb._request_permitted('https://i.pinimg.com/pic.jpg', 'Image', [SITE]))
        self.doh.assert_called_with('i.pinimg.com', None, timeout=3.5)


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

    def test_expanded_design_whitelist_aliases_and_blocked_hosts(self):
        hosts = ('www.itsnicethat.com', 'mindsparklemag.com', 'www.dezeen.com', 'minimal.gallery',
                 'www.storytellingwithdata.com', 'www.brightcarbon.com', 'www.ghostranch.com',
                 'www.learnui.design', 'www.refactoringui.com', 'growth.design', 'goodui.org',
                 'film-grab.com', 'shot.cafe', 'www.studiobinder.com', 'blog.frame.io',
                 'www.worldpressphoto.org', '1x.com', 'drawpaintacademy.com', 'discuss.pixls.us', 'www.cosmos.so',
                 'savee.com', 'www.are.na', 'sessa.me')
        self.assertEqual(len(set(DESIGN_SITES)), 33)
        self.assertEqual(len(SITE_HOSTS), 36)
        sites = ['https://' + host for host in hosts]
        self.assertEqual(configured_sites({'browser_research': {'sites': sites}}), sites)
        for site, host in zip(sites, hosts):
            with self.subTest(site=site):
                alias = host.removeprefix('www.') if host.startswith('www.') else 'www.' + host
                self.assertIn(site, DESIGN_SITES)
                self.assertTrue(cb.allowed(site + '/work', [site]))
                self.assertEqual(cb.allowed(f'https://{alias}/work', [site]), host not in ('blog.frame.io', 'discuss.pixls.us'))
                self.assertFalse(cb.allowed(site + '/work', [SITE, X]))
        self.assertTrue(cb.allowed('https://savee.it/work', ['https://savee.com']))
        blocked = ('lensculture.com', 'smarthistory.org', 'muddycolors.com', 'deck.gallery', 'artic.edu', 'reddit.com',
                   'magnumphotos.com', '24slides.com', 'godly.website', 'makeovermonday.co.uk')
        for host in {host for allowed in SITE_HOSTS.values() for host in allowed}:
            self.assertFalse(any(host == domain or host.endswith('.' + domain) for domain in blocked), host)
        for domain in (*blocked, 'api.artic.edu', 'www.artic.edu'):
            self.assertFalse(cb.allowed(f'https://{domain}/work', sites))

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

    def test_browser_error_and_blank_pages_report_load_failure(self):
        self.tool.browser = Mock()
        for final_url in ('chrome-error://chromewebdata/', 'about:blank', 'about:blank#blocked', 'edge://network-error/'):
            with self.subTest(final_url=final_url):
                self.tool.browser.read.return_value = ({'url': final_url}, b'JPEG')
                reply = self.tool.handle({'arguments': {'url': 'https://x.com/search?q=a'}})
                self.assertFalse(reply['success'])
                self.assertEqual(reply['contentItems'][0]['text'], 'Page failed to load.')

    def test_cross_site_page_preserves_the_authorization_error(self):
        self.tool.browser = Mock()
        self.tool.browser.read.return_value = ({'url': 'https://other.example/'}, b'JPEG')
        reply = self.tool.handle({'arguments': {'url': 'https://x.com/search?q=a'}})
        self.assertFalse(reply['success'])
        self.assertEqual(reply['contentItems'][0]['text'], 'Page left the authorized sites.')

    def test_navigation_failure_reports_first_document_block_and_clears_session(self):
        url = 'https://x.com/search?q=a'
        browser = cb.PipeBrowser()
        self.tool.browser = browser

        def pause(request_url, resource_type, request_id, frame_id='main'):
            browser._handle_fetch_pause({'method': 'Fetch.requestPaused', 'sessionId': 'tab', 'params': {
                'requestId': request_id, 'frameId': frame_id,
                'request': {'url': request_url}, 'resourceType': resource_type}})

        def call(method, params=None, **kwargs):
            if method == 'Target.createTarget':
                return {'targetId': 'page'}
            if method == 'Target.attachToTarget':
                return {'sessionId': 'tab'}
            if method == 'Page.getFrameTree':
                return {'frameTree': {'frame': {'id': 'main'}}}
            if method == 'Page.navigate':
                pause('https://ad.example/', 'Document', 'subframe', frame_id='child-iframe')
                pause('https://127.0.0.1/pic.jpg', 'Image', 'image')
                pause(url, 'Document', 'first')
                pause('https://other.example/', 'Document', 'later')
                return {'errorText': 'net::ERR_BLOCKED_BY_CLIENT'}
            return {}

        with patch.object(browser, 'start'), patch.object(browser, 'call', side_effect=call) as cdp, \
                patch.object(browser, '_send_unlocked') as send, \
                patch.object(cb, '_host_resolves_public', return_value=False):
            reply = self.tool.handle({'arguments': {'url': url}})
        self.assertFalse(reply['success'])
        self.assertEqual(reply['contentItems'][0]['text'], 'Page blocked by the public-host guard.')
        self.assertEqual([request.args[1]['requestId'] for request in send.call_args_list], ['subframe', 'image', 'first', 'later'])
        self.assertTrue(all(request.args[0] == 'Fetch.failRequest' for request in send.call_args_list))
        cdp.assert_called_with('Target.closeTarget', {'targetId': 'page'}, timeout=5)
        self.assertEqual(browser._blocked_documents, {})
        self.assertEqual(browser._main_frames, {})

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

    def test_launch_routes_through_pinned_connect_relay_with_optional_upstream(self):
        for env, expected_upstream in (({'HTTPS_PROXY': 'http://localhost:8080'}, 'http://127.0.0.1:8080'),
                                       ({}, None)):
            with self.subTest(env=env), patch.dict(cb.os.environ, env, clear=True):
                profile = self.tool.job / 'edge-profile'
                browser = cb.PipeBrowser(profile=profile)
                self.addCleanup(browser.close)
                fake_relay = Mock(url='http://127.0.0.1:54321')
                with patch.object(cb, '_PinnedConnectProxy', return_value=fake_relay) as relay_cls, \
                        patch.object(cb.subprocess, 'Popen', return_value=None) as popen, \
                        patch.object(browser, 'call'):
                    browser._launch(profile)
                relay_cls.assert_called_once_with(expected_upstream)
                args = popen.call_args.args[0]
                self.assertIn('--proxy-server=http://127.0.0.1:54321', args)
                self.assertIn('--proxy-bypass-list=<-loopback>', args)
                self.assertIn('--force-webrtc-ip-handling-policy=disable_non_proxied_udp', args)
                self.assertIn('--disable-quic', args)
                self.assertIn('--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1', args)
                self.assertTrue(browser._matches_orphan_edge(' '.join(args)))
                browser.close()
                fake_relay.close.assert_called_once()

    def test_pinned_connect_relay_pins_public_ip_and_blocks_private_targets(self):
        c1, s1 = cb.socket.socketpair()
        c2, s2 = cb.socket.socketpair()
        self.addCleanup(c1.close); self.addCleanup(c2.close)
        relay = cb._PinnedConnectProxy.__new__(cb._PinnedConnectProxy)
        relay.upstream_proxy = 'http://127.0.0.1:7890'
        relay._stop = cb.threading.Event()
        relay._conns_lock = cb.threading.Lock()
        relay._conns = set()
        # Reject private/disallowed target with 403 and never open upstream.
        c1.sendall(b'CONNECT rebind.example:443 HTTP/1.1\r\nHost: rebind.example:443\r\n\r\n')
        with patch.object(cb, '_resolve_public_ip', return_value=None), \
                patch.object(relay, '_open_pinned') as open_pinned:
            relay._handle_client(s1)
        self.assertTrue(c1.recv(256).startswith(b'HTTP/1.1 403 Forbidden'))
        open_pinned.assert_not_called()
        # Connect to verified pinned IP (not raw hostname) and relay bytes.
        up_client, up_server = cb.socket.socketpair()
        self.addCleanup(up_server.close)
        def fake_open(pinned_ip):
            self.assertEqual(pinned_ip, '93.184.216.34')
            return up_client, b'srv-'
        c2.sendall(b'CONNECT fontsinuse.com:443 HTTP/1.1\r\nHost: fontsinuse.com:443\r\n\r\nhello')
        c2.shutdown(cb.socket.SHUT_WR)
        up_server.sendall(b'ok')
        up_server.shutdown(cb.socket.SHUT_WR)
        with patch.object(cb, '_resolve_public_ip', return_value='93.184.216.34'), \
                patch.object(relay, '_open_pinned', side_effect=fake_open):
            relay._handle_client(s2)
        self.assertEqual(c2.recv(256), b'HTTP/1.1 200 Connection Established\r\n\r\nsrv-ok')
        self.assertEqual(up_server.recv(256), b'hello')

    def test_launch_rejects_an_invalid_proxy_before_starting_browser(self):
        profile = self.tool.job / 'edge-profile'
        browser = cb.PipeBrowser(profile=profile)
        with patch.dict(cb.os.environ, {'HTTP_PROXY': 'http://proxy.example:8080'}, clear=True), \
                patch.object(cb.subprocess, 'Popen') as popen:
            with self.assertRaisesRegex(cb.CdpError, 'loopback HTTP endpoint'):
                browser._launch(profile)
        popen.assert_not_called()
        self.assertFalse(profile.exists())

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
        self.enterContext(patch.object(web_media, 'local_proxy', return_value=None))
        self.enterContext(patch.object(web_media, 'dns_addresses', side_effect=AssertionError('Unexpected DoH lookup')))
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

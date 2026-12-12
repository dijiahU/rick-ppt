"""Offline checks of the dedicated-browser tool boundary (no browser launched)."""
import base64
import json
import io
import os
import select
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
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
        self.assertEqual(len(set(DESIGN_SITES)), 42)
        self.assertEqual(len(SITE_HOSTS), 45)
        for site in ('https://dribbble.com', 'https://pitch.com', 'https://www.behance.net',
                     'https://www.pentagram.com', 'https://readymag.com', 'https://divisare.com',
                     'https://visuelle.co.uk', 'https://distill.pub', 'https://www.visualcapitalist.com'):
            self.assertIn(site, DESIGN_SITES)
            self.assertTrue(cb.allowed(site + '/work', [site]))
        self.assertTrue(cb.allowed('https://minimalissimo.com/spaces', [MINIMALISSIMO]))
        self.assertFalse(cb.allowed('https://minimalissimo.com/shop', [MINIMALISSIMO]))
        self.assertFalse(cb.allowed('https://minimalissimo.com/cart', [MINIMALISSIMO]))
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
        # Verify srcset picks highest-res URL (preserving comma-in-CDN paths) and gridHost covers Dribbble & Are.na.
        srcset_script = """
        const document = {title: '', querySelectorAll: () => [],
          images: [
            {naturalWidth: 260, naturalHeight: 195, alt: 'Presentation deck', closest: () => null,
             src: 'https://cdn.dribbble.com/small.png',
             srcset: 'https://cdn.dribbble.com/w_400,f_auto/shot.png 400w, https://cdn.dribbble.com/w_1600,f_auto/shot.png 1600w'}
          ]};
        const location = {hostname: 'dribbble.com'};
        console.log(JSON.stringify((""" + cb.READ_PAGE + """).images));
        """
        out = json.loads(subprocess.check_output(['node', '-e', srcset_script], text=True))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]['src'], 'https://cdn.dribbble.com/w_1600,f_auto/shot.png')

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


class PipePeer:
    """The test thread drives Edge's two pipe ends, including the real startup handshake."""

    def __init__(self, case, headless=True):
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        self.browser = cb.PipeBrowser(profile=tmp.name, executable=__file__, headless=headless)
        self.connected = threading.Event()
        self.buffer = b''
        self.commands = self.responses = None
        self.pages = {}
        self.closed_targets = []
        self.process = Mock()
        self.process.poll.return_value = None
        self.popen = case.enterContext(patch.object(cb.subprocess, 'Popen', side_effect=self.connect))
        case.enterContext(patch.object(web_media, 'local_proxy', return_value=None))
        case.enterContext(patch.object(cb, '_PinnedConnectProxy', return_value=Mock(url='http://127.0.0.1:1')))
        case.addCleanup(self.close)
        self.pool = ThreadPoolExecutor(max_workers=12)

    def connect(self, args, *, pass_fds, **kwargs):
        self.commands, self.responses = map(os.dup, pass_fds[-2:])
        self.connected.set()
        return self.process

    def close(self):
        for name in ('commands', 'responses'):
            fd = getattr(self, name)
            if fd is not None:
                os.close(fd)
                setattr(self, name, None)
        self.browser.close()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def recv(self):
        if not self.connected.wait(3):
            raise AssertionError('Edge startup did not reach Popen')
        deadline = time.monotonic() + 3
        while b'\0' not in self.buffer:
            ready, _, _ = select.select([self.commands], [], [], max(0, deadline - time.monotonic()))
            if not ready:
                raise AssertionError('Timed out waiting for next CDP command')
            block = os.read(self.commands, 65536)
            if not block:
                raise AssertionError('Client closed its command pipe')
            self.buffer += block
        message, self.buffer = self.buffer.split(b'\0', 1)
        return json.loads(message)

    def send(self, message):
        data = json.dumps(message).encode() + b'\0'
        while data:
            data = data[os.write(self.responses, data):]

    def event(self, method, *, session=None, **params):
        self.send({'method': method, 'sessionId': session, 'params': params})

    def created(self, target, url):
        self.event('Target.targetCreated', targetInfo={'targetId': target, 'type': 'page', 'url': url})

    def reply(self, command, result=None):
        self.send({'id': command['id'], 'result': result or {}})

    def respond(self, command):
        method = command['method']
        params = command['params']
        session = command.get('sessionId')
        result = {}
        if method == 'Target.createTarget':
            result = {'targetId': f"page-{command['id']}"}
        elif method == 'Target.attachToTarget':
            result = {'sessionId': 'session-' + params['targetId']}
        elif method == 'Target.closeTarget':
            self.closed_targets.append(params['targetId'])
        elif method == 'Page.navigate':
            self.pages[session] = params['url']
            self.event('Page.domContentEventFired', session=session)
        elif method == 'Runtime.evaluate':
            result = {'result': {'value': {'url': self.pages[session], 'text': self.pages[session]}}}
        elif method == 'Page.captureScreenshot':
            result = {'data': base64.b64encode(self.pages[session].encode()).decode()}
        self.reply(command, result)

    def take(self, method, count=1):
        """Hold matched commands without replying. Answer intervening setup/cleanup commands."""
        held = []
        while len(held) < count:
            command = self.recv()
            if command['method'] == method:
                held.append(command)
            else:
                self.respond(command)
        return held

    def read(self, index, settle=0):
        return self.pool.submit(self.browser.read, f'https://x.com/page/{index}', settle=settle,
                                max_settle=0, load_timeout=10, allowed_sites=[X])

    def start(self):
        startup = self.pool.submit(self.browser.start)
        version, = self.take('Browser.getVersion')
        self.reply(version)
        startup.result(2)


class ConcurrentPipeTests(unittest.TestCase):
    def assert_pages(self, futures):
        for i, future in enumerate(futures):
            page, shot = future.result(2)
            url = f'https://x.com/page/{i}'
            self.assertEqual((page, shot), ({'url': url, 'text': url}, url.encode()))

    def test_parallel_reads_route_reversed_replies_events_and_screenshots(self):
        peer = PipePeer(self)
        settle = 0.35
        futures = [peer.read(i, settle) for i in range(3)]
        # None of these batches can complete if a read or a command owns the whole pipe.
        for command in reversed(peer.take('Target.createTarget', 3)):
            peer.respond(command)
        navigations = peer.take('Page.navigate', 3)
        start = time.monotonic()
        for command in navigations:
            peer.pages[command['sessionId']] = command['params']['url']
        for command in navigations[1:] + navigations[:1]:
            peer.event('Page.domContentEventFired', session=command['sessionId'])
        for command in reversed(navigations):
            peer.reply(command)
        for method in ('Runtime.evaluate', 'Page.captureScreenshot', 'Target.closeTarget'):
            for command in reversed(peer.take(method, 3)):
                peer.respond(command)
        self.assert_pages(futures)
        self.assertLess(time.monotonic() - start, 0.8 * (3 * settle))
        peer.popen.assert_called_once()
        self.assertEqual(peer.browser.pending_calls, {})

    def test_target_creation_events_before_both_replies_preserve_sibling_tabs(self):
        peer = PipePeer(self)
        futures = [peer.read(0)]
        first, = peer.take('Page.navigate')  # Discovery and the first guard are active.
        futures.extend(peer.read(i) for i in (1, 2))
        a, b = peer.take('Target.createTarget', 2)
        peer.created('sibling-a', '')
        peer.created('sibling-b', 'about:blank')
        peer.created('blank-popup', 'about:blank')
        peer.created('navigated-popup', 'https://popup.example/')
        immediate = peer.recv()
        self.assertEqual((immediate['method'], immediate['params']), ('Target.closeTarget', {'targetId': 'navigated-popup'}))
        peer.respond(immediate)
        peer.reply(b, {'targetId': 'sibling-b'})
        sibling_b, = peer.take('Page.navigate')
        self.assertEqual(peer.closed_targets, ['navigated-popup'])
        peer.reply(a, {'targetId': 'sibling-a'})
        sibling_a, = peer.take('Page.navigate')
        self.assertEqual(peer.closed_targets, ['navigated-popup', 'blank-popup'])
        for command in (first, sibling_a, sibling_b):
            peer.respond(command)
        for command in peer.take('Target.closeTarget', 3):
            peer.respond(command)
        self.assert_pages(futures)
        self.assertEqual(peer.closed_targets.count('sibling-a'), 1)
        self.assertEqual(peer.closed_targets.count('sibling-b'), 1)

    def test_visible_reads_load_together_and_group_focus_with_capture(self):
        peer = PipePeer(self, headless=False)
        futures = [peer.read(i) for i in range(3)]
        for command in peer.take('Target.createTarget', 3):
            self.assertTrue(command['params']['background'])
            peer.respond(command)
        for command in peer.take('Page.navigate', 3):
            peer.respond(command)
        for command in peer.take('Runtime.evaluate', 3):
            peer.respond(command)
        captures = []
        while len(peer.closed_targets) < 3:
            command = peer.recv()
            if command['method'] == 'Target.closeTarget':
                peer.respond(command)
                continue
            self.assertEqual(command['method'], 'Page.bringToFront')
            peer.reply(command)
            shot = peer.recv()
            while shot['method'] == 'Target.closeTarget':
                peer.respond(shot)
                shot = peer.recv()
            self.assertEqual((shot['method'], shot['sessionId']), ('Page.captureScreenshot', command['sessionId']))
            captures.append(shot['sessionId'])
            peer.respond(shot)
        self.assertEqual(set(captures), set(peer.pages))
        self.assert_pages(futures)

    def check_disconnect(self, cause):
        peer = PipePeer(self)
        browser = peer.browser
        peer.start()
        reader = browser._reader
        waiters = [peer.pool.submit(browser.call, 'Test.pending', timeout=30) for _ in range(3)]
        peer.take('Test.pending', 3)
        for session in ('a', 'b'):
            waiting = threading.Event()
            with browser.lock:
                condition, _ = browser._session_events(session)
                original = condition.wait

                def wait(timeout, original=original, waiting=waiting):
                    waiting.set()
                    return original(timeout)

                self.enterContext(patch.object(condition, 'wait', side_effect=wait))
            waiters.append(peer.pool.submit(browser.wait_event, 'Test.event', session, 30))
            self.assertTrue(waiting.wait(2))
        if cause == 'close':
            closing = peer.pool.submit(browser.close)
        elif cause == 'write':
            os.close(peer.commands)
            peer.commands = None
            waiters.append(peer.pool.submit(browser.call, 'Test.brokenPipe'))
        else:
            os.close(peer.responses)
            peer.responses = None
        for future in waiters:
            with self.assertRaises(cb.CdpError):
                future.result(1)
        if cause == 'close':
            closing.result(2)
        reader.join(1)
        self.assertFalse(reader.is_alive())
        self.assertEqual(browser.pending_calls, {})

    def test_eof_wakes_all_command_and_event_waiters(self):
        self.check_disconnect('eof')

    def test_close_wakes_all_command_and_event_waiters(self):
        self.check_disconnect('close')

    def test_write_error_wakes_all_command_and_event_waiters(self):
        self.check_disconnect('write')

    def test_partial_writes_timeout_cleanup_and_session_event_isolation(self):
        peer = PipePeer(self)
        peer.start()
        browser = peer.browser
        write = os.write

        def short_write(fd, data):
            return write(fd, data[:7] if fd == browser.to_browser else data)

        with patch.object(os, 'write', side_effect=short_write):
            expired = peer.pool.submit(browser.call, 'Test.timeout', timeout=0.05)
            old = peer.recv()
            with self.assertRaisesRegex(cb.CdpError, 'timed out'):
                expired.result(1)
            self.assertEqual(browser.pending_calls, {})
            with self.assertRaises(TypeError):
                browser.call('Test.invalid', {'data': object()})
            self.assertEqual(browser.pending_calls, {})
            pending = peer.pool.submit(browser.call, 'Test.next', {'text': 'partial' * 20})
            current = peer.recv()
            self.assertEqual(current['params']['text'], 'partial' * 20)
            peer.event('Page.domContentEventFired', session='tab-a')
            peer.reply(old, {'value': 'late'})
            peer.reply(current, {'value': 'current'})
            self.assertEqual(pending.result(1), {'value': 'current'})
        self.assertFalse(browser.wait_event('Page.domContentEventFired', 'tab-b', 0))
        self.assertTrue(browser.wait_event('Page.domContentEventFired', 'tab-a', 0))

    def test_eof_with_saturated_command_pipe_and_popup(self):
        peer = PipePeer(self)
        peer.start()
        full = threading.Event()
        write = os.write

        def observe_write(fd, data):
            try:
                return write(fd, data)
            except BlockingIOError:
                full.set()
                raise

        with patch.object(os, 'write', side_effect=observe_write):
            writing = peer.pool.submit(peer.browser.call, 'Test.large', {'data': 'x' * (2 << 20)})
            self.assertTrue(full.wait(2))
            peer.created('popup', 'https://popup.example/')
            os.close(peer.responses)
            peer.responses = None
            with self.assertRaises(cb.CdpError):
                writing.result(1)

    def test_slow_fetch_check_leaves_other_session_and_eof_independent(self):
        peer = PipePeer(self)
        reads = [peer.read(i) for i in range(2)]
        slow, fast = peer.take('Page.navigate', 2)
        started, release = threading.Event(), threading.Event()

        def permitted(url, resource_type, sites):
            if url == slow['params']['url']:
                started.set()
                if not release.wait(4):
                    raise AssertionError('Slow Fetch check was not released')
            return True

        with patch.object(cb, '_request_permitted', side_effect=permitted):
            try:
                for nav in (slow, fast):
                    peer.event('Fetch.requestPaused', session=nav['sessionId'], requestId='request',
                               request={'url': nav['params']['url']}, resourceType='Document')
                    if nav is slow:
                        self.assertTrue(started.wait(2))
                reply = peer.recv()
                self.assertEqual((reply['method'], reply['sessionId']), ('Fetch.continueRequest', fast['sessionId']))
                os.close(peer.responses)
                peer.responses = None
                for read in reads:
                    with self.assertRaises(cb.CdpError):
                        read.result(1)
                peer.browser._reader.join(1)
                self.assertFalse(peer.browser._reader.is_alive())
            finally:
                release.set()

    def test_pump_accepts_a_directly_supplied_pipe(self):
        browser = cb.PipeBrowser()
        browser.from_browser, output = os.pipe()
        self.addCleanup(os.close, output)
        self.addCleanup(browser.close)
        os.write(output, b'{"method":"Test.event","sessionId":"tab"}\0')
        browser.pump_events('tab', 0)
        self.assertTrue(browser.wait_event('Test.event', 'tab', 1))

    def test_last_release_drains_direct_read_before_closing_shared_process(self):
        peer = PipePeer(self, headless=False)
        with patch.object(cb, 'PipeBrowser', return_value=peer.browser):
            browser = cb.shared_browser(False)
        reading = peer.read(0)
        nav, = peer.take('Page.navigate')
        draining = threading.Event()
        original_wait = cb._SHARED_LOCK.wait

        def wait(timeout=None):
            draining.set()
            return original_wait(timeout)

        with patch.object(cb._SHARED_LOCK, 'wait', side_effect=wait):
            release = peer.pool.submit(cb.release_shared_browser, False, browser)
            self.assertTrue(draining.wait(2))
            self.assertFalse(release.done())
            peer.respond(nav)
            target, = peer.take('Target.closeTarget')
            peer.reply(target)
            self.assert_pages([reading])
            self.assertEqual(peer.recv()['method'], 'Browser.close')
            release.result(2)
        self.assertIsNone(browser.proc)


class TabLimitTests(unittest.TestCase):
    def test_limits_are_shared_across_tools_and_concurrent_calls(self):
        from queue import Queue
        for raw, limit in ((2, 2), ('bad', 4), (30, 8), (0, 1)):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as job:
                cfg = {'browser_research': {'sites': [X], 'max_concurrent_tabs': raw}}
                tools = [cb.BrowseTool(cfg, job), cb.BrowseTool(cfg, job)]
                browser = Mock()
                entered = Queue()
                admitted = Queue()
                release = threading.Event()
                n = limit + 2
                active = peak = 0
                lock = threading.Lock()
                real_semaphore = threading.BoundedSemaphore

                class ObservedSemaphore(real_semaphore):
                    def __enter__(self):
                        immediate = self.acquire(blocking=False)
                        admitted.put(immediate)
                        if not immediate:
                            self.acquire()
                        return self

                def read(url):
                    nonlocal active, peak
                    with lock:
                        active += 1
                        peak = max(peak, active)
                    entered.put(url)
                    try:
                        if not release.wait(3):
                            raise AssertionError('Read was not released')
                        return {'url': url}, url.encode()
                    finally:
                        with lock:
                            active -= 1

                browser.read.side_effect = read
                with ThreadPoolExecutor(n) as pool, patch.object(cb.threading, 'BoundedSemaphore', ObservedSemaphore), \
                        patch.object(cb, 'PipeBrowser', return_value=browser) as create:
                    calls = [pool.submit(tools[0].handle, {'arguments': {'url': 'https://x.com/p/0'}})]
                    try:
                        entered.get(timeout=2)
                        cfg['browser_research']['max_concurrent_tabs'] = 8 if limit == 1 else 1
                        calls.extend(pool.submit(tools[i % 2].handle, {'arguments': {'url': f'https://x.com/p/{i}'}})
                                     for i in range(1, n))
                        self.assertEqual(sum(admitted.get(timeout=2) for _ in range(n)), limit)
                        for _ in range(limit - 1):
                            entered.get(timeout=2)
                    finally:
                        release.set()
                    self.assertTrue(all(f.result(3)['success'] for f in calls))
                    create.assert_called_once_with(headless=True)
                    for tool in tools:
                        tool.close()
                    browser.close.assert_called_once_with()
                self.assertEqual(peak, limit)
                self.assertEqual(len(list(Path(job, 'references', 'browse').glob('*.jpg'))), n)

    def test_image_downloads_overlap_outside_single_tab_slot(self):
        with tempfile.TemporaryDirectory() as job:
            tool = cb.BrowseTool({'browser_research': {'sites': [X], 'max_concurrent_tabs': 1}}, job)
            tool.browser = Mock()
            src = 'https://images.example/picture.png'
            tool.browser.read.side_effect = lambda url: ({'url': url, 'images': [{'src': src}]}, b'JPEG')
            payload = io.BytesIO()
            Image.new('RGB', (500, 300)).save(payload, 'PNG')
            downloads = threading.Barrier(3)

            def download(url):
                downloads.wait(3)
                return payload.getvalue()

            with patch.object(cb, '_download_reference', side_effect=download), ThreadPoolExecutor(3) as pool:
                params = {'arguments': {'url': 'https://x.com/p', 'save_images': 1}}
                replies = list(pool.map(tool.handle, [params] * 3))
            self.assertTrue(all(reply['success'] for reply in replies))
            pages = [json.loads(reply['contentItems'][0]['text']) for reply in replies]
            self.assertEqual(len({p['saved_images'][0]['file'] for p in pages}), 3)
            self.assertEqual(len({p['screenshot_file'] for p in pages}), 3)


if __name__ == '__main__': unittest.main()

"""Offline checks of the dedicated-browser tool boundary (no browser launched)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cdp_browser as cb
from browser_sources import SITE, X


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


if __name__ == '__main__': unittest.main()

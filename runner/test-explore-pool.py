"""Unit tests for explore_pool and upgraded scout reference guards (no live browser calls)."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from PIL import Image, ImageDraw

import explore_pool as ep
import gemini_art_scout as scout


def _rich_png(color_a='navy', color_b='gold', size=(640, 420)):
    im = Image.new('RGB', size, color_a)
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, 0, size[0] // 2, size[1]), fill=color_b)
    draw.ellipse((size[0] // 4, size[1] // 4, size[0] * 3 // 4, size[1] * 3 // 4), fill='crimson')
    buf = io.BytesIO()
    im.save(buf, 'PNG')
    return buf.getvalue()


class ExplorePoolTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.cache = self.root / 'cache'
        self.job = self.root / 'job'
        self.job.mkdir()

    def test_verify_image_bytes_filters_flat_tiny_and_sliver_images(self):
        data, suffix, w, h, sha, psig = ep._verify_image_bytes(_rich_png())
        self.assertEqual((suffix, w, h), ('.png', 640, 420))
        self.assertEqual(len(sha), 64)
        self.assertTrue(ep.is_near_duplicate(psig, psig))
        self.assertTrue(len(data) > 0)

        for name, img in (
            ('solid_black', Image.new('RGB', (600, 400), 'black')),
            ('solid_white', Image.new('RGB', (600, 400), 'white')),
            ('tiny', Image.new('RGB', (200, 200), 'navy')),
            ('banner_sliver', Image.new('RGB', (1600, 280), 'navy')),
            ('tall_strip', Image.new('RGB', (280, 1400), 'navy')),
        ):
            buf = io.BytesIO()
            if name in ('banner_sliver', 'tall_strip'):
                ImageDraw.Draw(img).rectangle((0, 0, img.width // 2, img.height), fill='gold')
            img.save(buf, 'PNG')
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    ep._verify_image_bytes(buf.getvalue())

    def test_harvest_and_stratified_sample_publish_under_design_web(self):
        solid_black = io.BytesIO()
        Image.new('RGB', (640, 420), 'black').save(solid_black, 'PNG')
        blobs = {
            'https://cdn.example.org/a1.png': _rich_png('navy', 'orange'),
            'https://cdn.example.org/a2.png': solid_black.getvalue(),  # solid black -> dropped!
            'https://cdn.example.org/b1.png': _rich_png('teal', 'ivory'),
            'https://cdn.example.org/b2.png': _rich_png('maroon', 'linen'),
        }

        class FakeBrowser:
            def __init__(self):
                self.reads = []

            def read(self, url, allowed_sites=None):
                self.reads.append(url)
                if 'minimalissimo.com' in url:
                    return {
                        'url': url, 'title': 'Minimalissimo Spaces',
                        'images': [
                            {'src': 'https://cdn.example.org/a1.png', 'alt': 'Concrete pavilion'},
                            {'src': 'https://cdn.example.org/a2.png', 'alt': 'Broken black frame'},
                            {'src': 'https://cdn.example.org/shop.png', 'alt': 'Buy Now 5.00 EUR'},
                        ],
                    }, b'JPEG'
                return {
                    'url': url, 'title': 'Cosmos Architecture',
                    'images': [
                        {'src': 'https://cdn.example.org/b1.png', 'alt': 'Travertine hall'},
                        {'src': 'https://cdn.example.org/b2.png', 'alt': 'Timber colonnade'},
                    ],
                }, b'JPEG'

        browser = FakeBrowser()
        urls = ['https://minimalissimo.com/spaces', 'https://www.cosmos.so/discover/architecture']
        report = ep.harvest_lane(
            'architecture_minimal', cache_dir=self.cache, browser=browser,
            downloader=lambda u: blobs[u], urls_override=urls,
        )
        self.assertEqual(report['added'], 3)
        self.assertEqual(report['total'], 3)

        # Sampling spreads across sites and publishes inside references/design-web/ (copyright guarded).
        sampled = ep.sample_lane(
            'architecture_minimal', self.job, count=2, cache_dir=self.cache, allow_harvest=False, seed=42,
        )
        self.assertEqual(sampled['count'], 2)
        self.assertEqual(len({item['site'] for item in sampled['saved_images']}), 2)
        for item in sampled['saved_images']:
            self.assertTrue(item['file'].startswith('references/design-web/explore-'))
            self.assertTrue((self.job / item['file']).is_file())

    def test_explore_tool_and_upgraded_scout_guards(self):
        # Pre-seed cache so ExploreTool serves instantaneously without launching Edge.
        lane_dir = self.cache / 'finance_consulting'
        lane_dir.mkdir(parents=True)
        img_bytes = _rich_png('midnightblue', 'orange', (720, 480))
        _, _, w, h, sha, psig = ep._verify_image_bytes(img_bytes)
        (lane_dir / f'dribbble-{sha[:12]}.png').write_bytes(img_bytes)
        (lane_dir / 'index.json').write_text(json.dumps({
            'lane': 'finance_consulting',
            'updated_at': 9_999_999_999.0,
            'items': [{
                'sha256': sha, 'filename': f'dribbble-{sha[:12]}.png',
                'source_url': 'https://cdn.dribbble.com/report.png',
                'page_url': 'https://dribbble.com/shots/123',
                'site': 'dribbble.com', 'title': 'Annual report slide',
                'psig': psig, 'width': w, 'height': h, 'harvested_at': 1.0,
            }],
        }), encoding='utf-8')

        cfg = {'explore_cache_dir': str(self.cache), 'inspiration_sources': False}
        tool = ep.ExploreTool(cfg, self.job)
        # Verify legacy alias finance_data_viz resolves cleanly to finance_consulting.
        reply = tool.handle({'arguments': {'lane': 'finance_data_viz', 'count': 1}})
        self.assertTrue(reply['success'])
        payload = json.loads(reply['contentItems'][0]['text'])
        self.assertEqual(payload['count'], 1)
        self.assertEqual(payload['lane'], 'finance_consulting')
        self.assertFalse(payload['harvested_now'])

        # Near-duplicate JPEG re-encode rejected by filter_candidate_images.
        a = self.job / 'references/design-web/orig.png'
        b = self.job / 'references/design-web/reencode.jpg'
        a.parent.mkdir(parents=True, exist_ok=True)
        a.write_bytes(img_bytes)
        with Image.open(a) as im:
            im.convert('RGB').save(b, 'JPEG', quality=72)
        kept, dropped = scout.filter_candidate_images(
            self.job, [{'file': 'references/design-web/orig.png'}, {'file': 'references/design-web/reencode.jpg'}]
        )
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped[0]['reason'], 'near_duplicate')

    def test_vet_lane_deletes_flagged_junk_and_marks_kept_items_vetted(self):
        lane_dir = self.cache / 'presentation_decks'
        lane_dir.mkdir(parents=True)
        good_bytes = _rich_png('navy', 'orange', (700, 460))
        ad_bytes = _rich_png('teal', 'gold', (700, 460))
        _, _, w1, h1, sha1, psig1 = ep._verify_image_bytes(good_bytes)
        _, _, w2, h2, sha2, psig2 = ep._verify_image_bytes(ad_bytes)
        (lane_dir / f'behance-{sha1[:12]}.png').write_bytes(good_bytes)
        (lane_dir / f'dribbble-{sha2[:12]}.png').write_bytes(ad_bytes)
        (lane_dir / 'index.json').write_text(json.dumps({
            'lane': 'presentation_decks', 'updated_at': 100.0,
            'items': [
                {'sha256': sha1, 'filename': f'behance-{sha1[:12]}.png', 'site': 'behance.net', 'width': w1, 'height': h1, 'psig': psig1},
                {'sha256': sha2, 'filename': f'dribbble-{sha2[:12]}.png', 'site': 'dribbble.com', 'width': w2, 'height': h2, 'psig': psig2},
            ],
        }), encoding='utf-8')
        calls = []

        def fake_asker(prompt, images, schema):
            calls.append(len(images))
            return {'structured': {
                'drop': [{'index': 2, 'reason': 'cheap template ad'}],
                'keep': [{'index': 1, 'role': 'diagram', 'polarity': 'light'}],
            }}

        rep = ep.vet_lane('presentation_decks', cache_dir=self.cache, asker=fake_asker)
        self.assertEqual((rep['vetted'], rep['dropped'], rep['tagged'], rep['total']), (2, 1, 1, 1))
        self.assertTrue((lane_dir / f'behance-{sha1[:12]}.png').is_file())
        self.assertFalse((lane_dir / f'dribbble-{sha2[:12]}.png').exists())
        idx = ep.load_lane_index(self.cache, 'presentation_decks')
        self.assertEqual((idx['items'][0]['role'], idx['items'][0]['polarity']), ('diagram', 'light'))
        # Role/polarity preference sampling prioritizes matching tags.
        dark_bytes = _rich_png('black', 'crimson', (700, 460))
        _, _, w3, h3, sha3, psig3 = ep._verify_image_bytes(dark_bytes)
        (lane_dir / f'visuelle-{sha3[:12]}.png').write_bytes(dark_bytes)
        idx['items'].append({
            'sha256': sha3, 'filename': f'visuelle-{sha3[:12]}.png', 'site': 'visuelle.co.uk',
            'width': w3, 'height': h3, 'psig': psig3, 'vetted': True, 'role': 'cover', 'polarity': 'dark',
        })
        ep._write_lane_index(self.cache, 'presentation_decks', idx)
        picked_dark = ep.sample_lane(
            'presentation_decks', self.job, count=1, role='cover', polarity='dark',
            cache_dir=self.cache, allow_harvest=False, seed=1,
        )
        self.assertEqual(picked_dark['saved_images'][0]['role'], 'cover')
        self.assertEqual(picked_dark['saved_images'][0]['polarity'], 'dark')
        # Second vet_lane call skips already-vetted items (idempotent).
        rep2 = ep.vet_lane('presentation_decks', cache_dir=self.cache, asker=fake_asker)
        self.assertEqual((rep2['vetted'], len(calls)), (0, 1))
        # Chinese Cloudflare challenge title is blocked.
        self.assertTrue(ep._BLOCK_TITLE.search('请稍候…'))
        self.assertTrue(scout._BLOCK_PAGE.search('请稍候…'))

        # Scout guard checks: root homepage, /shop, /discover, /templates rejected from screenshot fallback.
        for bad in (
            'https://bpando.org/',
            'https://minimalissimo.com/shop',
            'https://www.cosmos.so/discover/architecture',
            'https://pitch.com/templates',
            'https://dribbble.com/shots/popular',
        ):
            self.assertTrue(scout._search_page(bad), bad)
        self.assertFalse(scout._search_page('https://www.pentagram.com/work/museum-identity'))

        # Extreme aspect ratio banner rejected by filter_candidate_images.
        sliver = self.job / 'references/design-web/banner.png'
        sliver.parent.mkdir(parents=True, exist_ok=True)
        sliver.write_bytes(_rich_png('navy', 'gold', (1500, 260)))
        kept, dropped = scout.filter_candidate_images(self.job, [{'file': 'references/design-web/banner.png'}])
        self.assertFalse(kept)
        self.assertEqual(dropped[0]['reason'], 'extreme_aspect')


if __name__ == '__main__':
    unittest.main()

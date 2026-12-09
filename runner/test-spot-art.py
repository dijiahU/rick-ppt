"""Offline unit tests for pure-PIL spot-art transparent cutout and 2x2 slicing."""
import io
import unittest

from PIL import Image, ImageDraw

import spot_art


def _png_bytes(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, 'PNG')
    return buf.getvalue()


class SpotArtTests(unittest.TestCase):
    def test_cutout_removes_white_outer_bg_and_enclosed_dark_ring_hole(self):
        # Dark cinnabar ring (like a gear or seal) on pure white #FFFFFF background
        im = Image.new('RGB', (160, 160), (255, 255, 255))
        dr = ImageDraw.Draw(im)
        dr.ellipse([30, 30, 130, 130], fill=(180, 45, 35))
        dr.ellipse([60, 60, 100, 100], fill=(255, 255, 255))  # enclosed inner hole
        outs = spot_art.process_spot_sheet(_png_bytes(im), grid='1x1', pad=4)
        self.assertEqual(len(outs), 1)
        with io.BytesIO(outs[0]) as s, Image.open(s) as cut:
            self.assertEqual(cut.mode, 'RGBA')
            w, h = cut.size
            self.assertLess(w, 130)  # trimmed tightly around ring
            self.assertEqual(cut.getpixel((0, 0))[3], 0)  # outer corner transparent
            self.assertEqual(cut.getpixel((w // 2, h // 2))[3], 0)  # enclosed center hole transparent!
            self.assertGreater(cut.getpixel((w // 2, 16))[3], 230)  # ring body opaque

    def test_cutout_protects_soft_white_highlight_on_pale_teacup(self):
        # Pale celadon disc with a soft white specular patch inside (low contrast boundary)
        im = Image.new('RGB', (160, 160), (255, 255, 255))
        dr = ImageDraw.Draw(im)
        dr.ellipse([25, 25, 135, 135], fill=(95, 115, 105))  # dark outer outline
        dr.ellipse([32, 32, 128, 128], fill=(235, 240, 238))  # pale celadon body (dist ~28 from white)
        dr.ellipse([65, 65, 95, 95], fill=(254, 254, 254))    # soft white highlight surrounded by pale celadon
        outs = spot_art.process_spot_sheet(_png_bytes(im), grid='1x1', pad=4)
        self.assertEqual(len(outs), 1)
        with io.BytesIO(outs[0]) as s, Image.open(s) as cut:
            w, h = cut.size
            self.assertEqual(cut.getpixel((w // 2, h // 2))[3], 255)  # highlight protected!

    def test_split_2x2_produces_four_trimmed_transparent_pngs_and_preview(self):
        im = Image.new('RGB', (240, 240), (255, 255, 255))
        dr = ImageDraw.Draw(im)
        colors = [(40, 60, 90), (170, 50, 40), (45, 115, 70), (140, 105, 45)]
        for idx, color in enumerate(colors):
            r, c = divmod(idx, 2)
            x0, y0 = c * 120 + 25, r * 120 + 25
            dr.rectangle([x0, y0, x0 + 70, y0 + 70], fill=color)
        outs = spot_art.process_spot_sheet(_png_bytes(im), grid='2x2', pad=4)
        self.assertEqual(len(outs), 4)
        for data in outs:
            with io.BytesIO(data) as s, Image.open(s) as cut:
                self.assertEqual(cut.mode, 'RGBA')
                self.assertEqual(cut.getpixel((0, 0))[3], 0)
                self.assertEqual(cut.getpixel((cut.width // 2, cut.height // 2))[3], 255)
        preview = spot_art.render_cutout_preview_jpeg(outs, max_edge=400)
        self.assertTrue(preview.startswith(b'\xff\xd8'))

    def test_2x2_with_missing_quadrant_raises_and_oversized_white_box_stays_bounded(self):
        # Missing 3 quadrants on a 2x2 sheet must fail instead of silently returning 1 item
        sparse = Image.new('RGB', (200, 200), (255, 255, 255))
        ImageDraw.Draw(sparse).rectangle([20, 20, 80, 80], fill=(30, 50, 80))
        with self.assertRaisesRegex(ValueError, 'Expected 4 cutouts'):
            spot_art.process_spot_sheet(_png_bytes(sparse), grid='2x2')

        # Huge enclosed pure-white interior (>15% area) must NOT be punched out or blow memory
        framed = Image.new('RGB', (200, 200), (255, 255, 255))
        dr = ImageDraw.Draw(framed)
        dr.rectangle([10, 10, 190, 190], fill=(30, 30, 30))
        dr.rectangle([20, 20, 180, 180], fill=(255, 255, 255))  # >60% enclosed white interior
        outs = spot_art.process_spot_sheet(_png_bytes(framed), grid='1x1', pad=2)
        with io.BytesIO(outs[0]) as s, Image.open(s) as cut:
            self.assertEqual(cut.getpixel((cut.width // 2, cut.height // 2))[3], 255)

        # Header pixel limit rejected BEFORE convert('RGBA')
        with self.assertRaisesRegex(ValueError, 'pixel limit'):
            huge = Image.new('1', (5000, 5000), 1)
            spot_art.process_spot_sheet(_png_bytes(huge), grid='1x1')


if __name__ == '__main__':
    unittest.main()

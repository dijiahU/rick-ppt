import base64, io, json, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
from PIL import Image, ImageDraw
sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_vision
import design_study


class DesignStudyTest(unittest.TestCase):
    def setUp(self):
        self.job = Path(tempfile.mkdtemp())
        im = Image.new('RGB', (1200, 675), (240, 236, 228))
        d = ImageDraw.Draw(im)
        for k in range(0, 360, 12):  # a busy subject on the right
            d.line([(760 + k, 120), (1180, 120 + k)], fill=(30, 40, 50), width=4)
        d.rectangle([80, 520, 200, 560], fill=(200, 40, 30))  # small red accent
        (self.job / 'references').mkdir()
        im.save(self.job / 'references' / 'r.png')
        self.tool = design_study.DesignStudy({}, self.job)

    def test_measures_focal_quiet_space_and_accent(self):
        reply = self.tool.handle({'arguments': {'file': 'references/r.png'}})
        self.assertTrue(reply['success'])
        value = json.loads(reply['contentItems'][0]['text'])
        self.assertGreater(value['focal_point']['centre'][0], .6)
        self.assertEqual(value['quiet_space']['mostly'], 'left')
        self.assertEqual(value['palette'][0]['role'], 'dominant'); self.assertEqual(len(value['suggested']['light_ground']), 2)
        self.assertTrue(any(c.get('role') == 'accent' and c['hex'].startswith(('C', 'D', 'B')) for c in value['palette']))
        self.assertEqual(reply['contentItems'][1]['type'], 'inputImage')

    def test_compare_sets_reference_beside_page(self):
        Image.new('RGB', (1333, 750), 'white').save(self.job / 'page.png')
        reply = self.tool.handle({'arguments': {'file': 'references/r.png', 'compare': 'page.png'}})
        self.assertTrue(reply['success'])
        self.assertEqual(json.loads(reply['contentItems'][0]['text'])['page'], 'page.png')
        self.assertEqual(reply['contentItems'][1]['type'], 'inputImage')

    def study(self, im, name='x.png'):
        im.save(self.job / name)
        reply = self.tool.handle({'arguments': {'file': name}})
        self.assertTrue(reply['success'])
        return json.loads(reply['contentItems'][0]['text']), reply

    def test_transparent_png_reads_as_white_page(self):
        im = Image.new('RGBA', (800, 600), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse([500, 150, 750, 400], fill=(20, 60, 160, 255))
        value, _ = self.study(im)
        self.assertEqual(value['palette'][0]['hex'], 'FFFFFF')
        self.assertGreater(value['value_masses']['light'], .8)

    def test_flat_picture_has_no_busy_border_or_false_focus(self):
        # PIL edge filters copy the raw outer pixels; that used to make every border cell 'busy'.
        value, _ = self.study(Image.new('RGB', (1000, 600), (30, 90, 160)))
        self.assertEqual(value['quiet_space']['share'], 1.0)
        self.assertEqual(value['focal_point']['box'], [0.0, 0.0, 1.0, 1.0])

    def test_frame_or_mount_does_not_become_the_focus(self):
        im = Image.new('RGB', (600, 900), (225, 210, 180))  # light mount
        d = ImageDraw.Draw(im)
        d.rectangle([60, 0, 540, 899], fill=(120, 95, 60))  # painting
        d.rectangle([0, 0, 8, 899], fill=(10, 10, 10)); d.rectangle([591, 0, 599, 899], fill=(10, 10, 10))
        for k in range(0, 160, 10):  # a dark tree cluster low in the picture
            d.line([(250 + k, 520), (330 - k, 760)], fill=(20, 18, 15), width=5)
        value, _ = self.study(im)
        x, y, w, h = value['focal_point']['box']
        self.assertTrue(.2 < x + w / 2 < .8 and y + h / 2 > .5, value['focal_point'])
        cx, cy = value['focal_point']['centre']
        self.assertTrue(x <= cx <= x + w and y <= cy <= y + h)

    def test_mass_study_separates_low_key_values_and_slide_text(self):
        # A low-key picture: fixed 85/170 cuts would show two values only.
        im = Image.new('L', (420, 300), 40)
        ImageDraw.Draw(im).rectangle([0, 0, 420, 120], fill=110)
        ImageDraw.Draw(im).ellipse([180, 60, 260, 140], fill=160)
        self.assertEqual(len(design_study.notan(im, im.size).getcolors()), 3)
        # A white slide: a paragraph of thin text should read as a grey block, not vanish into the page.
        page = Image.new('L', (420, 236), 255)
        d = ImageDraw.Draw(page)
        for y in range(60, 120, 8):
            for x in range(30, 220, 6):
                d.line([(x, y), (x + 3, y)], fill=60)
        d.rectangle([260, 160, 380, 175], fill=40)
        masses = design_study.notan(page, page.size).convert('L')
        self.assertLess(masses.getpixel((120, 90)), 200)
        self.assertEqual(masses.getpixel((380, 30)), 235)

    def test_dark_red_accent_on_dark_olive_and_ink_on_dark_slide(self):
        im = Image.new('RGB', (900, 600), (67, 70, 60))
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, 900, 200], fill=(120, 120, 106))
        d.rectangle([600, 420, 760, 520], fill=(111, 41, 35))  # dark red tablecloth, 58 RGB from the olive
        palette, _ = self.study(im)
        self.assertTrue(any(c['hex'] == '6F2923' and c['role'] == 'accent' for c in palette['palette']), palette)
        slide = Image.new('RGB', (1280, 720), 'black')
        d = ImageDraw.Draw(slide)
        for y in range(200, 420, 40):
            d.rectangle([100, y, 700, y + 4], fill="white")  # thin lines of white type
        value, _ = self.study(slide, 'dark.png')
        self.assertTrue(any(c.get('role') == 'ink' and c['lightness'] > .8 for c in value['palette']), value)

    def test_odd_formats_and_extreme_sizes(self):
        Image.open(self.job / 'references' / 'r.png').convert('CMYK').save(self.job / 'c.jpg')
        Image.open(self.job / 'references' / 'r.png').convert('P').save(self.job / 'p.gif')
        Image.new('LA', (40, 30), (90, 255)).save(self.job / 'tiny.png')
        for name in ('c.jpg', 'p.gif', 'tiny.png'):
            self.assertTrue(self.tool.handle({'arguments': {'file': name}})['success'], name)
        _, reply = self.study(Image.new('RGB', (300, 3000), 'white'), 'tall.png')
        sheet = Image.open(io.BytesIO(base64.b64decode(reply['contentItems'][1]['imageUrl'].split(',', 1)[1])))
        self.assertLessEqual(sheet.height, 700)  # a scroll or long poster stays a readable sheet

    def test_rejects_paths_outside_the_task(self):
        reply = self.tool.handle({'arguments': {'file': '../../etc/hosts'}})
        self.assertFalse(reply['success'])

    def test_asset_check_displays_the_actual_crop_at_the_intended_width(self):
        tool = self.tool
        request = {'file': 'references/r.png', 'detail': 'the thin dark lines', 'crop': [.5, 0, 0, 0], 'width': 320}
        reply = tool.handle({'arguments': {'asset_check': request}})
        self.assertTrue(reply['success'])
        value = json.loads(reply['contentItems'][0]['text'])
        self.assertEqual(value['source_pixels'], [600, 675])
        self.assertEqual(value['preview_pixels'], [320, 360])
        preview = reply['contentItems'][1]['imageUrl'].split(',', 1)[1]
        with Image.open(io.BytesIO(base64.b64decode(preview))) as image:
            self.assertEqual(image.size, (320, 360))
        for invalid in ({'file': '../../etc/hosts'}, {'crop': [.5, 0, .5, 0]}):
            self.assertFalse(tool.handle({'arguments': {'asset_check': {**request, **invalid}}})['success'])


if __name__ == '__main__':
    unittest.main()

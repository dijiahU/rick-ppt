"""Run the preflight and word-art fixtures without network or a renderer."""

from io import BytesIO
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from zlib import crc32

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.enum.shapes import MSO_AUTO_SHAPE_TYPE
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from slide_preflight_audit import (
    audit_slide_pptx,
    audit_slide_render_balance,
    format_audit_for_critique,
    format_deck_preflight,
    render_script_wordart_png,
    safe_pptx_slide_count,
)


def _textbox(shapes, name, text, bounds, *, face="Arial", size=16, rotation=0):
    box = shapes.add_textbox(*map(Inches, bounds))
    box.name = name
    box.rotation = rotation
    paragraph = box.text_frame.paragraphs[0]
    paragraph.font.name = face
    paragraph.font.size = Pt(size)
    paragraph.text = text
    return box


def _group_coordinates(group, bounds, child_bounds):
    group.left, group.top, group.width, group.height = map(Inches, bounds)
    xfrm = group._element.grpSpPr.xfrm
    for tag, keys, pair in (("a:chOff", ("x", "y"), child_bounds[:2]),
                            ("a:chExt", ("cx", "cy"), child_bounds[2:])):
        node = xfrm.find(qn(tag))
        for key, value in zip(keys, pair):
            node.set(key, str(Inches(value)))


class PptxAuditTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "slide.pptx"
        self.presentation = Presentation()
        self.presentation.slide_width = Inches(10)
        self.presentation.slide_height = Inches(5.625)
        self.slide = self.presentation.slides.add_slide(self.presentation.slide_layouts[6])

    def run_audit(self, index=0):
        self.presentation.save(self.path)
        return audit_slide_pptx(self.path, index)

    def test_clear_slide_ignores_blank_hidden_and_background_shapes(self):
        shapes = self.slide.shapes
        _textbox(shapes, "Title", "Coffee", (1, 1, 2, 0.5))
        _textbox(shapes, "Label", "Origin", (4, 1, 2, 0.5))
        _textbox(shapes, "Blank", "  ", (-1, 0, 3, 1.5))
        hidden = shapes.add_group_shape()
        _textbox(hidden.shapes, "Hidden child", "Hidden", (1, 1, 2, 0.5))
        hidden._element.nvGrpSpPr.cNvPr.set("hidden", "1")
        background = shapes.add_shape(MSO_AUTO_SHAPE_TYPE.RECTANGLE, 0, 0,
                                      Inches(10), Inches(5.625))
        background.text = "Background"
        result = self.run_audit()
        self.assertTrue(result["ok"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["stats"]["text_shapes"], 2)
        self.assertEqual((result["slide_width_in"], result["slide_height_in"]), (10.0, 5.625))

    def test_oob_reports_each_edge_and_honors_tolerances(self):
        slide = self.presentation.slides.add_slide(self.presentation.slide_layouts[6])
        _textbox(slide.shapes, "Left", "L", (-0.03, 1, 0.5, 0.3))
        _textbox(slide.shapes, "Right", "R", (9.56, 1, 0.5, 0.3))
        _textbox(slide.shapes, "Top", "T", (3, -0.03, 0.5, 0.3))
        _textbox(slide.shapes, "Bottom", "B", (3, 5.38, 0.5, 0.3))
        _textbox(slide.shapes, "At tolerance", "OK", (-0.02, 3, 10.07, 0.5))
        result = self.run_audit(index=1)
        self.assertFalse(result["ok"])
        self.assertEqual([i["shapes"] for i in result["issues"]],
                         [["Left"], ["Right"], ["Top"], ["Bottom"]])
        self.assertTrue(all(i["code"] == "oob_text" for i in result["issues"]))
        self.assertAlmostEqual(result["issues"][0]["metrics"]["bounds_in"][0], -0.03)

    def test_nested_group_scales_offsets_and_preserves_absolute_bounds(self):
        shapes = self.slide.shapes
        outer = shapes.add_group_shape()
        inner = outer.shapes.add_group_shape()
        _textbox(inner.shapes, "Nested", "Nested text", (4, 3, 0.8, 0.4))
        _group_coordinates(inner, (3, 1, 2, 2), (4, 3, 2, 1))
        _group_coordinates(outer, (2, 1, 6, 2), (1, 0, 3, 4))
        _textbox(shapes, "Peer", "Peer", (7, 1.65, 1, 0.5))
        issue, = self.run_audit()["issues"]
        self.assertEqual((issue["code"], issue["severity"], issue["shapes"]),
                         ("textbox_overlap", "blocking", ["Nested", "Peer"]))
        for actual, expected in zip(issue["metrics"]["left_bounds_in"], (6, 1.5, 7.6, 1.9)):
            self.assertAlmostEqual(actual, expected)
        self.assertAlmostEqual(issue["metrics"]["overlap_in"][0], 0.6)
        self.assertAlmostEqual(issue["metrics"]["overlap_in"][1], 0.25)

    def test_rotated_vertical_label_overlaps_at_new_bounds(self):
        shapes = self.slide.shapes
        _textbox(shapes, "Vertical", "No. 1", (1, 2.5, 1.6, 0.2), rotation=90)
        _textbox(shapes, "Peer", "Caption", (1.75, 1.92, 0.5, 0.19))
        issue, = self.run_audit()["issues"]
        self.assertEqual(issue["code"], "textbox_overlap")
        for actual, expected in zip(issue["metrics"]["left_bounds_in"], (1.7, 1.8, 1.9, 3.4)):
            self.assertAlmostEqual(actual, expected)

    def test_rotated_vertical_label_clear_of_unrotated_footprint(self):
        shapes = self.slide.shapes
        _textbox(shapes, "Vertical", "No. 1", (1, 2.5, 1.6, 0.2), rotation=270)
        _textbox(shapes, "Peer", "Caption", (2, 2.45, 0.6, 0.4))
        self.assertEqual(self.run_audit()["issues"], [])

    def test_rotated_group_with_nested_label(self):
        shapes = self.slide.shapes
        group = shapes.add_group_shape()
        _textbox(group.shapes, "Grouped", "Label", (4, 2, 1, 0.25))
        _group_coordinates(group, (2, 1, 2, 2), (4, 2, 2, 2))
        group.rotation = 90
        _textbox(shapes, "Peer", "Caption", (3.8, 1.2, 0.5, 0.5))
        issue, = self.run_audit()["issues"]
        self.assertEqual(issue["code"], "textbox_overlap")
        for actual, expected in zip(issue["metrics"]["left_bounds_in"], (3.75, 1, 4, 2)):
            self.assertAlmostEqual(actual, expected)

    def test_overlap_threshold_is_strict(self):
        shapes = self.slide.shapes
        _textbox(shapes, "First", "Label", (1, 1, 1, 1))
        _textbox(shapes, "Second", "Caption", (1.94, 1, 1, 1))
        self.assertEqual(self.run_audit()["issues"], [])

    def test_great_vibes_100pt_fallback_crosses_a_clear_gap(self):
        shapes = self.slide.shapes
        _textbox(shapes, "Script", "Silky", (1, 1, 4, 1), face="Great Vibes", size=100)
        _textbox(shapes, "Caption", "Coffee", (5.35, 1.2, 2, 0.5))
        issue, = self.run_audit()["issues"]
        self.assertEqual((issue["code"], issue["severity"]), ("fallback_collision_risk", "blocking"))
        self.assertAlmostEqual(issue["metrics"]["gap_in"], 0.35)
        self.assertAlmostEqual(issue["metrics"]["fallback_right_in"], 1 + 5 * 0.58 * 1.25 * 100 / 72)

    def test_cormorant_46pt_close_gap_blocks_without_width_expansion(self):
        shapes = self.slide.shapes
        _textbox(shapes, "Serif", "NOW", (1, 1, 1.6, 0.8), face="Cormorant Garamond", size=46)
        _textbox(shapes, "Caption", "Coffee", (2.62, 1.2, 1, 0.5))
        issue, = self.run_audit()["issues"]
        self.assertEqual(issue["code"], "fallback_collision_risk")
        self.assertAlmostEqual(issue["metrics"]["gap_in"], 0.02)
        self.assertAlmostEqual(issue["metrics"]["fallback_right_in"], 2.6)

    def test_unknown_font_uses_cjk_width_and_does_not_cross_rows(self):
        shapes = self.slide.shapes
        _textbox(shapes, "KPI", "咖啡23", (1, 1, 1.15, 0.8), face="Special Sans", size=36)
        _textbox(shapes, "Lower row", "Label", (2.2, 1.75, 2, 0.8))
        result = self.run_audit()
        self.assertTrue(result["ok"])
        issue, = result["issues"]
        self.assertEqual((issue["code"], issue["severity"]), ("fallback_wrap_risk", "warning"))
        self.assertAlmostEqual(issue["metrics"]["fallback_width_in"], (2 * 1.02 + 2 * 0.58) / 2)

    def test_wrap_requires_one_line_and_oldstyle_requires_digits_in_that_run(self):
        shapes = self.slide.shapes
        _textbox(shapes, "Break", "123\v456", (1, 1, 0.6, 0.9), face="Instrument Serif", size=40)
        _textbox(shapes, "KPI", "123456", (1, 3, 0.8, 0.9), face="EB Garamond", size=40)
        mixed = _textbox(shapes, "Mixed", "Number ", (4, 1, 4, 0.9), face="Georgia", size=28)
        run = mixed.text_frame.paragraphs[0].add_run()
        run.text = "123"
        run.font.name = "Arial"
        run.font.size = Pt(25)
        _textbox(shapes, "Oldstyle", "2026", (5, 3, 2, 0.9), face="Georgia", size=22)
        result = self.run_audit()
        self.assertTrue(result["ok"])
        self.assertCountEqual([(i["code"], i["shapes"][0]) for i in result["issues"]], [
            ("fallback_wrap_risk", "KPI"), ("oldstyle_numeral_risk", "KPI"),
            ("oldstyle_numeral_risk", "Oldstyle"),
        ])

    def test_bad_pptx_or_slide_index_raises_value_error(self):
        self.path.write_bytes(b"invalid PPTX")
        with self.assertRaisesRegex(ValueError, "PPTX"):
            audit_slide_pptx(self.path)
        for index in (-1, 1, 0.5, True):
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, "slide_index"):
                self.run_audit(index)


class RenderAuditTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "render.png"

    def run_audit(self, image):
        image.save(self.path)
        return audit_slide_render_balance(self.path)

    def test_both_diagonal_void_orientations(self):
        for corners in (((28, 20, 137, 74), (182, 106, 291, 160)),
                        ((182, 20, 291, 74), (28, 106, 137, 160))):
            with self.subTest(corners=corners):
                image = Image.new("RGB", (320, 180), "#f1e9d8")
                draw = ImageDraw.Draw(image)
                for box in corners:
                    draw.rectangle(box, fill="#42312a")
                result = self.run_audit(image)
                self.assertFalse(result["ok"])
                self.assertEqual([i["code"] for i in result["issues"]], ["quadrant_empty_void"])
                self.assertEqual(sum(value < 0.04 for value in result["quadrants"].values()), 2)

    def test_right_heavy_page_with_empty_bottom_left(self):
        image = Image.new("RGB", (320, 180), "#f1e9d8")
        draw = ImageDraw.Draw(image)
        draw.rectangle((168, 18, 290, 160), fill="#42312a")
        draw.rectangle((50, 37, 105, 58), fill="#42312a")
        result = self.run_audit(image)
        self.assertFalse(result["ok"])
        issue, = result["issues"]
        self.assertIn("bottom_left", issue["message"])
        self.assertEqual(issue["metrics"]["bottom_left"], 0)
        self.assertGreater(issue["metrics"]["content_center"][0], 0.5)

    def test_right_heavy_page_catches_outer_bottom_left_void_even_when_center_pokes_in(self):
        image = Image.new("RGB", (320, 180), "#efefe9")
        draw = ImageDraw.Draw(image)
        # Right-shifted hero painting poking just across x=50% into bottom-left (like MODOU P02)
        draw.rectangle((140, 72, 290, 168), fill="#52463a")
        draw.rectangle((176, 16, 290, 64), fill="#2a2a28")
        draw.rectangle((26, 24, 128, 56), fill="#1c1c1a")
        result = self.run_audit(image)
        self.assertFalse(result["ok"])
        self.assertGreater(result["quadrants"]["bottom_left"], 0.10)
        issue, = result["issues"]
        self.assertEqual(issue["code"], "quadrant_empty_void")
        self.assertIn("bottom_left", issue["message"])

    def test_full_bleed_photo_like_cover_passes(self):
        image = Image.new("RGB", (320, 180))
        image.putdata([(32 + 70 * ((x + 2 * y) % 121) // 120,
                        28 + (y * 5 + x) % 89, 55 + (x * 3 + y) % 120)
                       for y in range(image.height) for x in range(image.width)])
        result = self.run_audit(image)
        self.assertGreater(result["total_activity"], 0.55)
        self.assertTrue(result["ok"])

    def test_low_contrast_full_bleed_with_asymmetric_bright_subject_passes(self):
        image = Image.new("RGB", (320, 180), (16, 16, 16))
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 8, 319, 171), fill=(25, 25, 25))
        draw.ellipse((170, 20, 310, 162), fill=(75, 59, 42))
        result = self.run_audit(image)
        self.assertLess(result["total_activity"], 0.55)
        self.assertLess(result["quadrants"]["bottom_left"], 0.035)
        self.assertGreater(result["quadrants"]["bottom_right"], 0.25)
        self.assertTrue(result["ok"])

    def test_symmetric_data_page_passes_even_with_quiet_lower_half(self):
        image = Image.new("RGB", (320, 180), "white")
        draw = ImageDraw.Draw(image)
        for left, right in ((26, 127), (192, 293)):
            draw.rectangle((left, 27, right, 73), fill="#1c2032")
        draw.rectangle((0, 0, 319, 179), outline="#1c2032", width=2)
        result = self.run_audit(image)
        self.assertTrue(result["ok"])
        self.assertEqual(result["quadrants"]["bottom_left"], 0)
        self.assertEqual(result["quadrants"]["bottom_right"], 0)

    def test_corrupt_and_oversized_images_raise_value_error(self):
        self.path.write_bytes(b"not a PNG")
        with self.assertRaisesRegex(ValueError, "Cannot read render image"):
            audit_slide_render_balance(self.path)
        header = b"IHDR" + pack(">IIBBBBB", 10_000, 4_000, 8, 2, 0, 0, 0)
        end = b"IDAT"
        self.path.write_bytes(b"\x89PNG\r\n\x1a\n" + pack(">I", 13) + header
                              + pack(">I", crc32(header)) + pack(">I", 0) + end
                              + pack(">I", crc32(end)))
        with self.assertRaisesRegex(ValueError, "10000×4000 exceed allowed image dimensions"):
            audit_slide_render_balance(self.path)


class CritiqueFormatTests(unittest.TestCase):
    def test_empty_result(self):
        self.assertEqual(format_audit_for_critique(), "")
        self.assertEqual(format_audit_for_critique({"issues": []}, {"issues": []}), "")

    def test_marks_both_severities_with_numbers_and_caps_length(self):
        blocking = {"code": "oob_text", "severity": "blocking", "message": "Text out of bounds",
                    "metrics": {"bounds_in": (-0.12345, 0.25, 2.5, 3.5)}, "shapes": ["Title"]}
        warning = {"code": "oldstyle_numeral_risk", "severity": "warning", "message": "Digits",
                   "metrics": {"font_pt": 46}, "shapes": ["KPI"]}
        result = format_audit_for_critique({"issues": [warning] + [blocking] * 80})
        self.assertTrue(result.startswith("[PROGRAMMATIC HARD DEFECT - MUST FIX]"))
        self.assertIn("[PROGRAMMATIC WARNING]", result)
        self.assertIn("bounds_in=(-0.123, 0.25, 2.5, 3.5)", result)
        self.assertIn("font_pt=46", result)
        self.assertLessEqual(len(result), 1500)

    def test_format_deck_preflight_preserves_late_page_hard_defects_under_tight_budget(self):
        heavy = {"issues": [{"code": "oob_text", "severity": "blocking", "message": f"Clipped box {i}",
                             "metrics": {}, "shapes": [f"Box{i}"]} for i in range(12)]}
        late = {"issues": [{"code": "textbox_overlap", "severity": "blocking", "message": "Late overlap",
                            "metrics": {}, "shapes": ["KPI", "Caption"]}]}
        entries = [(1, heavy, None), (2, heavy, None), (3, heavy, None), (4, late, None)]
        out = format_deck_preflight(entries, max_chars=550)
        self.assertIn("P4 textbox_overlap", out)
        self.assertLessEqual(len(out), 550)

    def test_zip_bomb_and_small_label_gap_warning(self):
        import zipfile
        # 1. ZIP with >800 entries rejected BEFORE python-pptx unpacks
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
            for i in range(805):
                zf.writestr(f"f{i}.xml", b"x")
        bomb_bytes = buf.getvalue()
        with self.assertRaisesRegex(ValueError, "too many entries"):
            audit_slide_pptx(bomb_bytes)
        self.assertEqual(safe_pptx_slide_count(bomb_bytes), 0)
        # 2. High-ratio deflate bomb (>8MB zero blob) rejected BEFORE python-pptx unpacks
        buf2 = BytesIO()
        with zipfile.ZipFile(buf2, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("ppt/slides/slide1.xml", b"0" * (9 * 1024 * 1024))
        with self.assertRaisesRegex(ValueError, "compression ratio"):
            audit_slide_pptx(buf2.getvalue())
        # 3. Two 12pt single-char labels 0.10in apart downgrade to warning (not blocking)
        prs = Presentation()
        prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        _textbox(slide.shapes, "A", "A", (1.0, 1.0, 1.0, 0.4), face="Cormorant Garamond", size=12)
        _textbox(slide.shapes, "B", "B", (2.10, 1.0, 1.0, 0.4), face="Arial", size=12)
        out = BytesIO()
        prs.save(out)
        res = audit_slide_pptx(out.getvalue())
        self.assertTrue(res["ok"])
        self.assertEqual([(i["code"], i["severity"]) for i in res["issues"]], [("fallback_collision_risk", "warning")])


class WordArtTests(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parent / "font-cache.local"
        candidates = [*sorted(cache.glob("ofl-great-vibes*/fonts/*.ttf")),
                      Path.home() / "Library/Fonts/Great Vibes.ttf",
                      Path.home() / "Library/Fonts/GreatVibes-Regular.ttf",
                      Path("/System/Library/Fonts/Supplemental/Snell Roundhand.ttc"),
                      Path("/System/Library/Fonts/Supplemental/Times New Roman Italic.ttf")]
        self.font = next((path for path in candidates if path.is_file()), None)
        if self.font is None:
            try:
                self.font = Path(ImageFont.truetype("DejaVuSans-Oblique.ttf", 20).path)
            except OSError:
                self.skipTest("No offline TrueType font is available")

    def test_rgba_preserves_the_full_swash_and_exact_padding(self):
        padding, font_size, text = 16, 84, "Jazzy Qf"
        data = render_script_wordart_png(text, self.font, font_size_px=font_size,
                                         color_hex="#79C", padding_px=padding)
        with Image.open(BytesIO(data)) as image:
            self.assertEqual((image.format, image.mode), ("PNG", "RGBA"))
            alpha = image.getchannel("A")
            width, height = image.size
            self.assertEqual(alpha.getbbox(), (padding, padding, width - padding, height - padding))
            self.assertEqual([alpha.getpixel(p) for p in ((0, 0), (width - 1, 0),
                                                         (0, height - 1), (width - 1, height - 1))],
                             [0, 0, 0, 0])
            self.assertGreater(alpha.histogram()[255], 0)
            self.assertGreater(sum(alpha.histogram()[1:255]), 0)
        # Compare ink bounds to a draw with independently allocated large margins.
        reference = Image.new("L", (2000, 800))
        ImageDraw.Draw(reference).text((300, 200), text, font=ImageFont.truetype(
            str(self.font), font_size * 2), fill=255)
        x0, y0, x1, y1 = reference.resize((1000, 400), Image.Resampling.LANCZOS).getbbox()
        self.assertAlmostEqual(width - 2 * padding, x1 - x0, delta=2)
        self.assertAlmostEqual(height - 2 * padding, y1 - y0, delta=2)

    def test_multiline_hex_alpha_and_zero_padding(self):
        kwargs = {"font_size_px": 50, "padding_px": 0}
        with Image.open(BytesIO(render_script_wordart_png("Af", self.font, **kwargs))) as single:
            single_height = single.height
        data = render_script_wordart_png("Af\nAg", self.font, color_hex="#ABCDEF80", **kwargs)
        with Image.open(BytesIO(data)) as image:
            self.assertGreater(image.height, single_height)
            self.assertEqual(image.getchannel("A").getextrema(), (0, 128))
            colors = image.getcolors(image.width * image.height)
            self.assertIn((171, 205, 239, 128), {color for _, color in colors})

    def test_invalid_word_art_arguments(self):
        for kwargs in ({"color_hex": "white"}, {"color_hex": "#GG0000"}, {"font_size_px": 0},
                       {"font_size_px": 100_000}, {"padding_px": -1}, {"padding_px": 30_000}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                render_script_wordart_png("Coffee", self.font, **kwargs)
        with self.assertRaisesRegex(ValueError, "text"):
            render_script_wordart_png(" \n ", self.font)
        with self.assertRaisesRegex(ValueError, "Font path"):
            render_script_wordart_png("Coffee", self.font.with_suffix(".missing"))


if __name__ == "__main__":
    unittest.main()

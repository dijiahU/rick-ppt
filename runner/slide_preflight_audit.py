"""Offline slide geometry, render balance, and transparent word art."""

from dataclasses import dataclass
from io import BytesIO
from itertools import combinations
from math import cos, radians, sin
from pathlib import Path
import re
from statistics import median
from unicodedata import category, east_asian_width
from warnings import catch_warnings, simplefilter
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.enum.shapes import MSO_AUTO_SHAPE_TYPE, MSO_SHAPE_TYPE
from pptx.exc import PackageNotFoundError
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml import parse_xml
from pptx.oxml.ns import qn

__all__ = [
    "audit_slide_pptx",
    "audit_slide_render_balance",
    "format_audit_for_critique",
    "format_deck_preflight",
    "render_script_wordart_png",
    "safe_pptx_slide_count",
]

_EMU_PER_INCH = 914400
_EPSILON = 1e-9  # Keep strict comparisons stable after EMU conversion.
_MAX_IMAGE_PIXELS = 32_000_000
_MAX_IMAGE_SIDE = 16_384
_MAX_ZIP_ENTRIES = 800
_MAX_ZIP_UNCOMPRESSED = 128 * 1024 * 1024
_MAX_ZIP_ENTRY_BYTES = 64 * 1024 * 1024
_QUADRANTS = ("top_left", "top_right", "bottom_left", "bottom_right")
_SAFE_FONTS = frozenset({
    "arial", "arial black", "aptos", "aptos display", "calibri", "cambria", "comic sans ms",
    "consolas", "courier new", "dejavu sans", "dengxian", "georgia", "helvetica", "helvetica neue",
    "hiragino sans", "hiragino sans gb", "lucida grande", "microsoft jhenghei", "microsoft yahei",
    "microsoft yahei ui", "noto sans cjk sc", "pingfang hk", "pingfang sc", "pingfang tc",
    "segoe ui", "simhei", "simsun", "stheiti", "stsong", "tahoma", "times new roman",
    "trebuchet ms", "verdana", "等线", "苹方", "苹方-简", "微软雅黑", "黑体", "宋体",
})
_SCRIPT_OR_NARROW_FONTS = frozenset({
    "alex brush", "arial narrow", "brush script", "brush script mt", "caveat",
    "cormorant garamond", "eb garamond", "great vibes", "instrument serif",
    "pinyon script", "playfair display", "sacramento", "snell roundhand",
})
_OLDSTYLE_FONTS = frozenset({
    "cormorant garamond", "eb garamond", "georgia", "hoefler text",
})
_DIGIT = re.compile(r"[0-9]")
_COLOR = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})")


@dataclass(frozen=True)
class _Transform:
    """An affine transform in OOXML's downward-positive coordinate system."""

    xx: float = 1.0
    xy: float = 0.0
    yx: float = 0.0
    yy: float = 1.0
    x: float = 0.0
    y: float = 0.0

    def point(self, x, y):
        return self.xx * x + self.xy * y + self.x, self.yx * x + self.yy * y + self.y

    def compose(self, inner):
        x, y = self.point(inner.x, inner.y)
        return _Transform(
            self.xx * inner.xx + self.xy * inner.yx,
            self.xx * inner.xy + self.xy * inner.yy,
            self.yx * inner.xx + self.yy * inner.yx,
            self.yx * inner.xy + self.yy * inner.yy,
            x, y,
        )


@dataclass(frozen=True)
class _TextBox:
    name: str
    bounds: tuple[float, float, float, float]
    fallback_width: float
    fallback_fonts: tuple[str, ...]
    font_pt: float
    large_single_line_number: bool
    oldstyle_runs: tuple[tuple[str, float], ...]


def _input_path(value, label):
    try:
        path = Path(value)
        if not path.is_file():
            raise ValueError(f"{label} is not a file: {path}")
    except (OSError, TypeError) as exc:
        raise ValueError(f"Invalid {label}: {value!r}") from exc
    return path


def _xml_find(element, path):
    if element is None:
        return None
    return element.find("/".join(qn(tag) for tag in path.split("/")))


def _xml_bool(element, attribute):
    return element is not None and element.get(attribute) in {"1", "true", "on"}


def _orientation(xfrm, left, top, width, height):
    if xfrm is None:
        return _Transform()
    angle = radians(int(xfrm.get("rot", "0")) / 60000)
    horizontal = -1 if _xml_bool(xfrm, "flipH") else 1
    vertical = -1 if _xml_bool(xfrm, "flipV") else 1
    xx, xy = cos(angle) * horizontal, -sin(angle) * vertical
    yx, yy = sin(angle) * horizontal, cos(angle) * vertical
    center_x, center_y = left + width / 2, top + height / 2
    return _Transform(xx, xy, yx, yy,
                      center_x - xx * center_x - xy * center_y,
                      center_y - yx * center_x - yy * center_y)


def _shape_bounds(transform, left, top, width, height):
    xs, ys = zip(*(transform.point(x, y)
                   for x in (left, left + width) for y in (top, top + height)))
    return (min(xs) / _EMU_PER_INCH, min(ys) / _EMU_PER_INCH,
            max(xs) / _EMU_PER_INCH, max(ys) / _EMU_PER_INCH)


def _theme_fonts(slide):
    try:
        master = slide.slide_layout.slide_master
        theme = parse_xml(master.part.part_related_by(RT.THEME).blob)
    except KeyError:
        return {}
    scheme = _xml_find(theme, "a:themeElements/a:fontScheme")
    fonts = {}
    for key, family in (("mj", "a:majorFont"), ("mn", "a:minorFont")):
        for script, slot in (("lt", "a:latin"), ("ea", "a:ea")):
            face = _xml_find(scheme, f"{family}/{slot}")
            if face is not None and face.get("typeface"):
                fonts[f"+{key}-{script}"] = face.get("typeface")
    return fonts


def _run_size(styles):
    return next((int(style.get("sz")) / 100 for style in styles
                 if style is not None and "sz" in style.attrib), 18.0)


def _run_face(styles, wide, theme, theme_family):
    slots = ("a:ea", "a:latin") if wide else ("a:latin",)
    for style in styles:
        for slot in slots:
            face = _xml_find(style, slot)
            if face is not None and face.get("typeface"):
                name = face.get("typeface")
                resolved = theme.get(name) if name.startswith("+") else name
                if resolved:
                    return resolved.strip()
    return (theme.get(f"+{theme_family}-ea") if wide else None) or theme.get(
        f"+{theme_family}-lt", "")


def _invisible_text(styles):
    for style in styles:
        if style is None:
            continue
        if _xml_find(style, "a:noFill") is not None:
            return True
        fill = _xml_find(style, "a:solidFill")
        if fill is not None:
            color = next(iter(fill), None)
            alpha = _xml_find(color, "a:alpha")
            return alpha is not None and alpha.get("val") in {"0", "0%"}
        if any(_xml_find(style, tag) is not None
               for tag in ("a:gradFill", "a:blipFill", "a:pattFill", "a:grpFill")):
            return False
    return False


def _text_box(shape, bounds, transform, theme, default_style):
    body = _xml_find(shape._element, "p:txBody")
    body_properties = _xml_find(body, "a:bodyPr")
    if body is None or body_properties is None:
        return None
    font_ref = _xml_find(shape._element, "p:style/a:fontRef")
    theme_family = "mj" if font_ref is not None and font_ref.get("idx") == "major" else "mn"
    vertical = body_properties.get("vert", "horz") not in {"horz", "wordArtHorz"}
    horizontal_scale = abs(transform.xx)
    if vertical or horizontal_scale < abs(transform.yx):
        horizontal_scale = 0.0

    lines = []
    oldstyle_runs = set()
    fallback_fonts = set()
    font_pt = 0.0
    number = False
    visible_text = False
    for paragraph in body.findall(qn("a:p")):
        properties = _xml_find(paragraph, "a:pPr")
        level = int(properties.get("lvl", "0")) + 1 if properties is not None else 1
        defaults = (
            _xml_find(properties, "a:defRPr"),
            _xml_find(body, f"a:lstStyle/a:lvl{level}pPr/a:defRPr"),
            _xml_find(default_style, f"a:lvl{level}pPr/a:defRPr"),
            _xml_find(default_style, "a:defPPr/a:defRPr"),
        )
        line_width = 0.0
        for item in paragraph:
            if item.tag == qn("a:br"):
                lines.append(line_width)
                line_width = 0.0
                continue
            text_node = _xml_find(item, "a:t")
            if text_node is None or not text_node.text:
                continue
            run_text = text_node.text
            styles = (_xml_find(item, "a:rPr"), *defaults)
            size = _run_size(styles)
            visible = not _invisible_text(styles)
            faces = {wide: _run_face(styles, wide, theme, theme_family) for wide in (False, True)}
            digits = visible and _DIGIT.search(run_text) is not None
            number |= digits
            if digits and size >= 22 and faces[False].casefold() in _OLDSTYLE_FONTS:
                oldstyle_runs.add((faces[False], size))
            for char in run_text:
                if char in "\n\r\v":
                    lines.append(line_width)
                    line_width = 0.0
                    continue
                if category(char) in {"Cc", "Cf", "Mn", "Me"} and char != "\t":
                    continue
                wide = east_asian_width(char) in {"W", "F"}
                name = faces[wide]
                normalized = name.casefold()
                if visible and not char.isspace():
                    visible_text = True
                    font_pt = max(font_pt, size)
                    if horizontal_scale and name and normalized not in _SAFE_FONTS:
                        fallback_fonts.add(name)
                em = 1.02 if wide else 0.58
                if normalized in _SCRIPT_OR_NARROW_FONTS and size >= 28:
                    em *= 1.25
                line_width += em * size / 72
        lines.append(line_width)
    if not visible_text:
        return None
    width = bounds[2] - bounds[0]
    return _TextBox(shape.name, bounds, max(width, max(lines) * horizontal_scale),
                    tuple(sorted(fallback_fonts)), font_pt, number and len(lines) == 1,
                    tuple(sorted(oldstyle_runs)))


def _text_boxes(shapes, transform, slide_size, theme, default_style):
    for shape in shapes:
        element = shape._element
        nonvisual = next(iter(element), None)
        if _xml_bool(_xml_find(nonvisual, "p:cNvPr"), "hidden"):
            continue
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            xfrm = _xml_find(element, "p:grpSpPr/a:xfrm")
            child_offset = _xml_find(xfrm, "a:chOff")
            child_extent = _xml_find(xfrm, "a:chExt")
            if child_offset is None or child_extent is None:
                continue
            left, top, width, height = shape.left, shape.top, shape.width, shape.height
            # A group containing only coincident edges can have a zero child extent.
            child_width, child_height = int(child_extent.get("cx")), int(child_extent.get("cy"))
            sx = width / child_width if child_width else 1.0
            sy = height / child_height if child_height else 1.0
            child_map = _Transform(sx, 0, 0, sy, left - sx * int(child_offset.get("x")),
                                   top - sy * int(child_offset.get("y")))
            oriented = transform.compose(_orientation(xfrm, left, top, width, height))
            yield from _text_boxes(shape.shapes, oriented.compose(child_map), slide_size,
                                   theme, default_style)
            continue
        if not shape.has_text_frame:
            continue
        left, top, width, height = shape.left, shape.top, shape.width, shape.height
        if left is None or top is None or not width or not height:
            continue
        shape_transform = transform.compose(_orientation(
            _xml_find(element, "p:spPr/a:xfrm"), left, top, width, height))
        bounds = _shape_bounds(shape_transform, left, top, width, height)
        l, t, r, b = bounds
        sw, sh = slide_size
        if (shape.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE
                and shape.auto_shape_type == MSO_AUTO_SHAPE_TYPE.RECTANGLE
                and l <= 0.02 and t <= 0.02 and r >= sw - 0.02 and b >= sh - 0.02):
            continue
        box = _text_box(shape, bounds, shape_transform, theme, default_style)
        if box is not None:
            yield box


def _issue(code, severity, message, shapes, **metrics):
    return {"code": code, "severity": severity, "message": message,
            "shapes": list(shapes), "metrics": metrics}


def _box_issues(boxes, sw, sh):
    for box in boxes:
        left, top, right, bottom = box.bounds
        width = right - left
        names = (box.name,)
        if (left < -0.02 - _EPSILON or top < -0.02 - _EPSILON
                or right > sw + 0.05 + _EPSILON or bottom > sh + 0.05 + _EPSILON):
            yield _issue("oob_text", "blocking", "Text box extends beyond the slide", names,
                         bounds_in=box.bounds, slide_in=(sw, sh))
        if (box.fallback_fonts and box.large_single_line_number and box.font_pt >= 28
                and box.fallback_width > width * 1.12 + _EPSILON):
            yield _issue("fallback_wrap_risk", "warning", "Fallback may wrap the numeric line",
                         names, bounds_in=box.bounds, width_in=width, font_pt=box.font_pt,
                         fallback_width_in=box.fallback_width, fonts=box.fallback_fonts)
        for face, size in box.oldstyle_runs:
            yield _issue("oldstyle_numeral_risk", "warning", "Digits may use oldstyle numerals",
                         names, bounds_in=box.bounds, font=face, font_pt=size)

    for first, second in combinations(sorted(boxes, key=lambda box: box.bounds[0]), 2):
        left, top, right, bottom = first.bounds
        next_left, next_top, next_right, next_bottom = second.bounds
        overlap_width = min(right, next_right) - next_left
        overlap_height = min(bottom, next_bottom) - max(top, next_top)
        names = (first.name, second.name)
        if overlap_width > 0.06 + _EPSILON and overlap_height > 0.06 + _EPSILON:
            yield _issue("textbox_overlap", "blocking", "Text box bounds overlap", names,
                         left_bounds_in=first.bounds, right_bounds_in=second.bounds,
                         overlap_in=(overlap_width, overlap_height))
        if (not first.fallback_fonts or next_left <= left + _EPSILON
                or next_right <= right + _EPSILON):
            continue
        min_height = min(bottom - top, next_bottom - next_top)
        if overlap_height <= 0.08 + _EPSILON or overlap_height < min_height * 0.35 - _EPSILON:
            continue
        gap = next_left - right
        fallback_right = left + first.fallback_width
        crosses_neighbor = fallback_right > next_left - 0.06 + _EPSILON
        tight_display = gap < 0.06 - _EPSILON and first.font_pt >= 20
        if crosses_neighbor or tight_display:
            yield _issue("fallback_collision_risk", "blocking",
                         "Font fallback may collide with the text to its right", names,
                         left_bounds_in=first.bounds, right_bounds_in=second.bounds,
                         gap_in=gap, fallback_right_in=fallback_right, fonts=first.fallback_fonts)
        elif gap < 0.14 - _EPSILON:
            yield _issue("fallback_collision_risk", "warning",
                         "Tight box gap under unembedded font; verify spacing on rendered pixels", names,
                         left_bounds_in=first.bounds, right_bounds_in=second.bounds,
                         gap_in=gap, fallback_right_in=fallback_right, fonts=first.fallback_fonts)


def _validate_pptx_zip(source, label) -> None:
    """Reject ZIP bombs (excessive entry count, uncompressed size, or extreme deflate ratio) before python-pptx loads."""
    try:
        if isinstance(source, BytesIO):
            source.seek(0)
        with ZipFile(source, "r") as archive:
            infos = archive.infolist()
            if len(infos) > _MAX_ZIP_ENTRIES:
                raise ValueError(f"PPTX archive has too many entries ({len(infos)} > {_MAX_ZIP_ENTRIES})")
            total_uncompressed = 0
            for info in infos:
                if info.file_size < 0 or info.file_size > _MAX_ZIP_ENTRY_BYTES:
                    raise ValueError(f"PPTX archive entry exceeds uncompressed size limit ({info.filename})")
                if info.compress_size > 0 and info.file_size > 8 * 1024 * 1024 and (info.file_size / info.compress_size) > 200:
                    raise ValueError(f"PPTX archive entry exceeds safe compression ratio ({info.filename})")
                total_uncompressed += info.file_size
                if total_uncompressed > _MAX_ZIP_UNCOMPRESSED:
                    raise ValueError(f"PPTX archive exceeds uncompressed size limit ({_MAX_ZIP_UNCOMPRESSED} bytes)")
        if isinstance(source, BytesIO):
            source.seek(0)
    except BadZipFile as exc:
        raise ValueError(f"Cannot read PPTX ZIP from {label}: {exc}") from exc


def safe_pptx_slide_count(pptx_path) -> int:
    """Return slide count from a PPTX path or bytes after ZIP-bomb validation, or 0 if invalid."""
    try:
        if isinstance(pptx_path, (bytes, bytearray)):
            source, label = BytesIO(pptx_path), "<bytes>"
        elif isinstance(pptx_path, BytesIO):
            pptx_path.seek(0)
            source, label = pptx_path, "<BytesIO>"
        else:
            path = _input_path(pptx_path, "PPTX path")
            source, label = str(path), str(path)
        _validate_pptx_zip(source, label)
        return len(Presentation(source).slides)
    except Exception:
        return 0


def audit_slide_pptx(pptx_path, slide_index=0) -> dict:
    """Check one zero-based slide using unrounded canvas coordinates in inches."""
    if type(slide_index) is not int or slide_index < 0:
        raise ValueError("slide_index must be a non-negative integer")
    if isinstance(pptx_path, (bytes, bytearray)):
        source = BytesIO(pptx_path)
        label = "<bytes>"
    elif isinstance(pptx_path, BytesIO):
        pptx_path.seek(0)
        source = pptx_path
        label = "<BytesIO>"
    else:
        path = _input_path(pptx_path, "PPTX path")
        source = str(path)
        label = str(path)
    try:
        _validate_pptx_zip(source, label)
        presentation = Presentation(source)
        if slide_index >= len(presentation.slides):
            raise ValueError(f"slide_index {slide_index} is outside the presentation")
        if not presentation.slide_width or not presentation.slide_height:
            raise ValueError("Slide dimensions must be positive")
        sw = presentation.slide_width / _EMU_PER_INCH
        sh = presentation.slide_height / _EMU_PER_INCH
        slide = presentation.slides[slide_index]
        default_style = _xml_find(presentation._element, "p:defaultTextStyle")
        boxes = list(_text_boxes(slide.shapes, _Transform(), (sw, sh), _theme_fonts(slide),
                                 default_style))
    except (BadZipFile, PackageNotFoundError, OSError, SyntaxError, KeyError, TypeError) as exc:
        raise ValueError(f"Cannot read PPTX slide from {label}: {exc}") from exc
    issues = list(_box_issues(boxes, sw, sh))
    blocking = sum(issue["severity"] == "blocking" for issue in issues)
    return {"ok": blocking == 0, "slide_width_in": sw, "slide_height_in": sh,
            "issues": issues, "stats": {"text_shapes": len(boxes), "blocking": blocking,
                                       "warnings": len(issues) - blocking,
                                       "slide_count": len(presentation.slides)}}


def _check_image_size(width, height, label):
    if (min(width, height) <= 0 or max(width, height) > _MAX_IMAGE_SIDE
            or width * height > _MAX_IMAGE_PIXELS):
        raise ValueError(f"{label} dimensions {width}×{height} exceed allowed image dimensions "
                         f"({_MAX_IMAGE_SIDE} px per side, {_MAX_IMAGE_PIXELS} pixels)")


def _rgb_distance(first, second):
    return (abs(first[0] - second[0]) + abs(first[1] - second[1])
            + abs(first[2] - second[2]))


def audit_slide_render_balance(image_path) -> dict:
    """Measure foreground occupancy and check for asymmetric empty corners."""
    path = _input_path(image_path, "Render image path")
    try:
        with catch_warnings():
            simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as source:
                _check_image_size(*source.size, "Render image")
                image = source.convert("RGB").resize((320, 180), Image.Resampling.LANCZOS)
    except (OSError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValueError(f"Cannot read render image {path}: {exc}") from exc

    width, height = image.size
    pixels = image.load()
    edge = [pixels[x, y] for y in range(height) for x in range(width)
            if min(x, y, width - 1 - x, height - 1 - y) < 6]
    background = tuple(median(channel) for channel in zip(*edge))
    inset_x, inset_y = round(width * 0.04), round(height * 0.04)
    corner_x0, corner_x1 = round(width * 0.40), round(width * 0.60)
    corner_y0, corner_y1 = round(height * 0.46), round(height * 0.54)
    area = [0] * 4
    active = [0] * 4
    textured = [0] * 4
    corner_area = [0] * 4
    corner_active = [0] * 4
    sum_x, sum_y = 0, 0
    for y in range(inset_y, height - inset_y):
        for x in range(inset_x, width - inset_x):
            quadrant = 2 * (y >= height // 2) + (x >= width // 2)
            area[quadrant] += 1
            in_corner = (x < corner_x0 or x >= corner_x1) and (y < corner_y0 or y >= corner_y1)
            if in_corner:
                corner_area[quadrant] += 1
            difference = _rgb_distance(pixels[x, y], background)
            gradient = max(_rgb_distance(pixels[x - 2, y], pixels[x + 2, y]),
                           _rgb_distance(pixels[x, y - 2], pixels[x, y + 2]))
            if difference > 14 or gradient > 12:
                textured[quadrant] += 1
            if difference > 52 or gradient > 38:
                active[quadrant] += 1
                if in_corner:
                    corner_active[quadrant] += 1
                sum_x += x
                sum_y += y

    quadrants = {name: count / size for name, count, size in zip(_QUADRANTS, active, area)}
    corner_vals = tuple(count / max(1, size) for count, size in zip(corner_active, corner_area))
    values = tuple(quadrants.values())
    tl, tr, bl, br = values
    total = sum(active) / sum(area)
    left_avg, right_avg = (tl + bl) / 2, (tr + br) / 2
    issues = []
    # A quieter threshold still picks up color variation throughout full-bleed artwork.
    broad_coverage = sum(textured) / sum(area) >= 0.70
    if total < 0.55 and not broad_coverage:
        empty = ()
        for first, second, other_first, other_second in ((1, 2, 0, 3), (0, 3, 1, 2)):
            if ((max(values[first], values[second]) < 0.04
                 and min(values[other_first], values[other_second]) > 0.16)
                    or (max(corner_vals[first], corner_vals[second]) < 0.045
                        and min(corner_vals[other_first], corner_vals[other_second]) > 0.16)):
                empty = (_QUADRANTS[first], _QUADRANTS[second])
                break
        if not empty and abs(left_avg - right_avg) >= 0.18:
            if left_avg < right_avg:
                sparse, dense = (0, 2), (tr, br)
            else:
                sparse, dense = (1, 3), (tl, bl)
            if max(dense) >= 0.25:
                empty = tuple(
                    _QUADRANTS[index] for index in sparse
                    if values[index] < 0.035 or corner_vals[index] < 0.045
                )
        if empty:
            issues.append(_issue("quadrant_empty_void", "blocking",
                                 "Asymmetric empty space in " + ", ".join(empty), (),
                                 **quadrants,
                                 outer_corners=dict(zip(_QUADRANTS, corner_vals)),
                                 total_activity=total,
                                 left_activity=left_avg, right_activity=right_avg,
                                 content_center=(sum_x / sum(active) / (width - 1),
                                                 sum_y / sum(active) / (height - 1))))
    return {"ok": not issues, "quadrants": quadrants, "total_activity": total, "issues": issues}


def _metric_text(value):
    if isinstance(value, float):
        return f"{value:.3f}".rstrip("0").rstrip(".")
    if isinstance(value, (list, tuple)):
        return "(" + ", ".join(_metric_text(item) for item in value) + ")"
    return " ".join(str(value).split())


def _diagnostic_section(heading, issues, limit):
    lines = [heading]
    length = len(heading)
    for issue in issues:
        names = ", ".join(_metric_text(name) for name in issue["shapes"])
        metrics = ", ".join(f"{key}={_metric_text(value)}" for key, value in issue["metrics"].items())
        line = f'- {issue["code"]}' + (f" [{names[:100]}]" if names else "")
        line += f' {" ".join(issue["message"].split())}'
        if metrics:
            line += f" ({metrics})"
        remaining = limit - length - 1
        if len(line) > remaining:
            if len(lines) == 1 and remaining > 1:
                lines.append(line[:remaining - 1] + "…")
            break
        lines.append(line)
        length += len(line) + 1
    return "\n".join(lines)


def format_audit_for_critique(pptx_audit=None, render_audit=None) -> str:
    """Compose a compact prompt section, with blocking defects first."""
    blocking, warnings = [], []
    for audit in (pptx_audit, render_audit):
        if audit is None:
            continue
        if not isinstance(audit, dict) or not isinstance(audit.get("issues", []), list):
            raise ValueError("Audit must be a dictionary with an issues list")
        for issue in audit.get("issues", []):
            if (not isinstance(issue, dict) or not {"code", "message", "shapes", "metrics"} <= issue.keys()
                    or issue.get("severity") not in {"blocking", "warning"}):
                raise ValueError("Audit issue must include code, severity, message, shapes and metrics")
            (blocking if issue["severity"] == "blocking" else warnings).append(issue)
    sections = []
    remaining = 1500
    if blocking:
        sections.append(_diagnostic_section("[PROGRAMMATIC HARD DEFECT - MUST FIX]", blocking,
                                            1100 if warnings else remaining))
        remaining -= len(sections[0]) + 1
    if warnings:
        sections.append(_diagnostic_section("[PROGRAMMATIC WARNING]", warnings, remaining))
    return "\n".join(sections)


def format_deck_preflight(page_entries, *, max_chars=3200) -> str:
    """Format multi-page preflight fairly: include ALL pages' blocking defects before warnings so later pages never vanish."""
    per_page_blocking = []
    per_page_warnings = []
    for page, pptx_audit, render_audit in page_entries:
        p_block, p_warn = [], []
        for audit in (pptx_audit, render_audit):
            if not isinstance(audit, dict):
                continue
            for issue in audit.get("issues", []):
                if not isinstance(issue, dict):
                    continue
                names = ", ".join(_metric_text(n) for n in issue.get("shapes", ()))
                msg = " ".join(str(issue.get("message", "")).split())
                line = f'- P{page} {issue.get("code", "issue")}' + (f" [{names[:60]}]" if names else "") + f": {msg}"
                if issue.get("severity") == "blocking":
                    p_block.append(line)
                elif issue.get("severity") == "warning":
                    p_warn.append(line)
        if p_block:
            per_page_blocking.append((page, p_block))
        if p_warn:
            per_page_warnings.append((page, p_warn))
    if not per_page_blocking and not per_page_warnings:
        return ""
    sections = []
    used_chars = 0
    if per_page_blocking:
        heading = "[PROGRAMMATIC HARD DEFECT - MUST FIX]"
        out = [heading]
        used_chars += len(heading)
        # Round-robin across pages so every page gets its primary blocking defects even on long decks.
        block_budget = int(max_chars * 0.78) if per_page_warnings else max_chars
        max_depth = max(len(items) for _, items in per_page_blocking)
        for depth in range(max_depth):
            for _, items in per_page_blocking:
                if depth >= len(items):
                    continue
                item = items[depth]
                rem = block_budget - used_chars - 1
                if rem < 24:
                    break
                if len(item) > rem:
                    item = item[:rem - 1] + "…"
                out.append(item)
                used_chars += len(item) + 1
        sections.append("\n".join(out))
    if per_page_warnings and used_chars + 48 < max_chars:
        heading = "[PROGRAMMATIC WARNING]"
        out = [heading]
        used_chars += len(heading) + 1
        max_depth = max(len(items) for _, items in per_page_warnings)
        for depth in range(max_depth):
            for _, items in per_page_warnings:
                if depth >= len(items):
                    continue
                item = items[depth]
                rem = max_chars - used_chars - 1
                if rem < 24:
                    break
                if len(item) > rem:
                    item = item[:rem - 1] + "…"
                out.append(item)
                used_chars += len(item) + 1
        if len(out) > 1:
            sections.append("\n".join(out))
    return "\n".join(sections)


def render_script_wordart_png(text, font_path, *, font_size_px=180, color_hex='#FFFFFF',
                              padding_px=28) -> bytes:
    """Rasterize word art with supersampling and an exact transparent border."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty string")
    path = _input_path(font_path, "Font path")
    if not isinstance(color_hex, str) or not _COLOR.fullmatch(color_hex):
        raise ValueError("color_hex must be #RGB, #RRGGBB or #RRGGBBAA")
    if type(font_size_px) is not int or font_size_px <= 0:
        raise ValueError("font_size_px must be a positive integer")
    if type(padding_px) is not int or padding_px < 0:
        raise ValueError("padding_px must be a non-negative integer")
    _check_image_size(2 * font_size_px, 2 * font_size_px, "Supersampled font")
    _check_image_size(2 * padding_px + 1, 2 * padding_px + 1, "Padded word art")

    channels = color_hex[1:]
    if len(channels) == 3:
        channels = "".join(channel * 2 for channel in channels)
    rgba = bytes.fromhex(channels if len(channels) == 8 else channels + "ff")
    spacing = 8
    try:
        font = ImageFont.truetype(str(path), font_size_px * 2)
        if "\n" in text:
            with Image.new("L", (1, 1)) as probe:
                bounds = ImageDraw.Draw(probe).multiline_textbbox((0, 0), text, font=font,
                                                                 spacing=spacing)
        else:
            bounds = font.getbbox(text)
        left, top, right, bottom = bounds
        guard = max(8, font_size_px // 2)
        width, height = right - left + 2 * guard, bottom - top + 2 * guard
        _check_image_size(width, height, "Supersampled word art")
        mask = Image.new("L", (width, height))
        ImageDraw.Draw(mask).text((guard - left, guard - top), text, fill=255,
                                  font=font, spacing=spacing)
    except (OSError, OverflowError, UnicodeError) as exc:
        raise ValueError(f"Cannot render text with font {path}: {exc}") from exc

    ink = mask.getbbox()
    if ink is None:
        raise ValueError("text has no visible glyphs")
    x0, y0, x1, y1 = ink
    # Preserve the resampling kernel's transparent neighbors on all sides.
    mask = mask.crop((x0 - 8, y0 - 8, x1 + 8 + (x1 - x0) % 2, y1 + 8 + (y1 - y0) % 2))
    mask = mask.resize((mask.width // 2, mask.height // 2), Image.Resampling.LANCZOS)
    mask = mask.crop(mask.getbbox())
    size = mask.width + 2 * padding_px, mask.height + 2 * padding_px
    _check_image_size(*size, "Padded word art")
    if rgba[3] != 255:
        mask = mask.point([round(alpha * rgba[3] / 255) for alpha in range(256)])
    art = Image.new("RGBA", mask.size, (*rgba[:3], 0))
    art.putalpha(mask)
    canvas = Image.new("RGBA", size)
    canvas.paste(art, (padding_px, padding_px))
    buffer = BytesIO()
    canvas.save(buffer, "PNG")
    return buffer.getvalue()

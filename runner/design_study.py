"""pptx_study_reference: turn a reference image into measurable design properties.

Models describe a reference in adjectives ("elegant, airy") and then cannot transfer it.
This tool measures what a designer would take from it: the palette with area shares,
the light/mid/dark mass, where the focal point and the quiet space are, and returns a
study sheet (original with thirds grid and focal mark, three-value map, quiet-space
map, palette strip) so the reading is concrete and transferable to a slide.
"""
import base64
import hashlib
import io
import json
import math
from pathlib import Path
import re
import threading
import tempfile
import uuid

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageStat

import design_prompts
import claude_vision
from design_director import is_generic_navy_orange, read_director_brief
from design_inputs import write_plan_file
from language import LANGUAGES
from progress import read_scoped

TOOL = 'pptx_study_reference'
GRID = 12  # analysis cells per side
_RECEIPT_LOCK = threading.Lock()


def _load(path):
    """Any mode (P, LA, CMYK, I;16) as RGB; transparency reads as the white page it will sit on."""
    with Image.open(path) as source:
        rgba = source.convert('RGBA')
    return Image.alpha_composite(Image.new('RGBA', rgba.size, 'white'), rgba).convert('RGB')


def _lab(rgb):
    """CIELAB, so 'distinct colour' means distinct to the eye: in RGB a dark red tablecloth sat only 58 apart
    from the olive shadow it lies in and was dropped as a duplicate."""
    r, g, b = (((c / 255 + .055) / 1.055) ** 2.4 if c > 10 else c / 255 / 12.92 for c in rgb)
    x, y, z = ((.4124 * r + .3576 * g + .1805 * b) / .9505, .2126 * r + .7152 * g + .0722 * b,
               (.0193 * r + .1192 * g + .9505 * b) / 1.089)
    fx, fy, fz = (t ** (1 / 3) if t > .008856 else 7.787 * t + 16 / 116 for t in (x, y, z))
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def _palette(im):
    """Main colours by area plus small, distinct accents (a red title, a teal band) that area-based
    quantisation would merge away."""
    # 320 px keeps thin type strokes as their own colour instead of grey blends with the ground.
    small = im.resize((320, max(1, round(320 * im.height / im.width))))
    quant = small.quantize(colors=16, method=Image.Quantize.MAXCOVERAGE)
    raw = quant.getpalette()[:48]
    total = small.width * small.height
    rows = []
    for share, index in sorted(quant.getcolors(), reverse=True):
        r, g, b = raw[index * 3:index * 3 + 3]
        mx, mn = max(r, g, b), min(r, g, b)
        rows.append({'hex': '%02X%02X%02X' % (r, g, b), 'share': round(share / total, 3),
                     'rgb': (r, g, b), 'lab': _lab((r, g, b)),
                     'saturation': round((mx - mn) / mx, 2) if mx else 0.0,
                     'lightness': round((0.2126 * r + 0.7152 * g + 0.0722 * b) / 255, 2)})

    def far(a, b):
        return math.dist(a['lab'], b['lab']) > 12

    main = []
    for row in rows:
        if len(main) < 4 and (not main or row['share'] >= .03) and all(far(row, m) for m in main):
            main.append(row)
    main[0]['role'] = 'dominant'  # the largest area of the picture, usually not a good page ground
    ground = main[0]

    def fringe(c):
        """A small colour lying on the straight blend between the ground and another colour is the anti-aliased
        edge of type or a shape, not a colour of the design."""
        for o in rows:
            d = [y - x for x, y in zip(ground['rgb'], o['rgb'])]
            n = sum(v * v for v in d)
            if o is c or not n or o['share'] < c['share']:  # the edge of a thing is not bigger than the thing
                continue
            t = sum((x - g) * v for x, g, v in zip(c['rgb'], ground['rgb'], d)) / n
            if .1 < t < .9 and sum((g + t * v - x) ** 2 for g, v, x in zip(ground['rgb'], d, c['rgb'])) < 14 ** 2:
                return True
        return False
    candidates = [r for r in rows if r not in main and r['share'] >= .004 and all(far(r, m) for m in main)
                  and (r['share'] >= .01 or not fringe(r))]
    # Accents differ from the ground in chroma or in plain distance (dark title ink counts). Distance to the ground,
    # not lightness alone, keeps the anti-aliased fringe of a logo from outranking the logo colour itself.
    candidates.sort(key=lambda r: -(r['saturation'] + math.dist(r['lab'], ground['lab']) / 100))
    accents = []
    for row in candidates:
        if len(accents) < 3 and all(far(row, a) for a in accents):
            # ink is type-strength contrast with the ground: dark on light, or white type on a dark slide
            row['role'] = ('accent' if row['saturation'] > .3 else
                           'ink' if abs(row['lightness'] - ground['lightness']) > .5 else 'detail')
            accents.append(row)
    return [{k: v for k, v in r.items() if k not in ('rgb', 'lab')} for r in main + accents]


def _mix(hex_colour, target, amount):
    rgb = [int(hex_colour[i:i + 2], 16) for i in (0, 2, 4)]
    return '%02X%02X%02X' % tuple(round(c + (t - c) * amount) for c, t in zip(rgb, target))


def _suggest(palette):
    """Page colours derived from the picture: a light clean ground of its family (never its mid-tone), a deep anchor
    for text, and the strongest small accent. Starting points to judge by eye, not rules."""
    dominant = palette[0]['hex']
    deepest = min(palette, key=lambda c: c['lightness'])
    accent = next((c['hex'] for c in palette if c.get('role') == 'accent'), None)
    return {'light_ground': [_mix(dominant, (255, 255, 255), a) for a in (.82, .9)],
            'deep_anchor': deepest['hex'] if deepest['lightness'] < .25 else _mix(deepest['hex'], (15, 15, 18), .7),
            'accent': accent,
            'note': 'Keep the picture its own light and colour; give the page a light clean ground of the same family and '
                    'a deep anchor for type. Check the lightness steps between ground, picture and type.'}


def _cells(gray, detail):
    w, h = gray.size
    cw, ch = w / GRID, h / GRID
    cells = []
    for j in range(GRID):
        for i in range(GRID):
            box = (round(i * cw), round(j * ch), round((i + 1) * cw), round((j + 1) * ch))
            stat = ImageStat.Stat(gray.crop(box))
            # Local contrast (spread of values) plus edges: letters and objects are busy, sky and paper are quiet.
            cells.append({'i': i, 'j': j, 'detail': stat.stddev[0] + ImageStat.Stat(detail.crop(box)).mean[0],
                          'value': stat.mean[0]})
    return cells


def study(path):
    im = _load(path)
    scale = min(960, max(240, *im.size)) / max(im.size)  # tiny icons are enlarged so every cell has pixels
    im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
    w, h = im.size
    gray = im.convert('L')
    # PIL kernel filters leave the outer pixel row unfiltered (raw value), which made every border cell look busy.
    edges = ImageOps.expand(ImageOps.crop(gray.filter(ImageFilter.FIND_EDGES), 1), 1, fill=0)
    detail = edges.filter(ImageFilter.BoxBlur(3))
    cells = _cells(gray, detail)
    mean_value = sum(c['value'] for c in cells) / len(cells)
    quiet_limit = sorted(c['detail'] for c in cells)[len(cells) // 3] * 1.15 + 1
    quiet = [c for c in cells if c['detail'] <= quiet_limit]
    # Focal point: where detail and departure from the average value are strongest. Detail shared by a whole
    # row or column (a frame, a scroll mount, a full-width rule, even texture) is structure, not a subject.
    col_floor = [min(c['detail'] for c in cells if c['i'] == i) for i in range(GRID)]
    row_floor = [min(c['detail'] for c in cells if c['j'] == j) for j in range(GRID)]
    weight = [(c['detail'] - max(col_floor[c['i']], row_floor[c['j']]) + abs(c['value'] - mean_value) * .6) ** 2
              for c in cells]
    # Focal region: strong cells clustered around the strongest one; the mark is their weighted centre, so it
    # sits on the subject rather than in the empty middle between two busy areas.
    peak = max(range(len(cells)), key=weight.__getitem__)
    pi, pj = cells[peak]['i'], cells[peak]['j']
    # A flat picture has no focus: the box then covers the whole frame.
    cluster = [(c, wt) for c, wt in zip(cells, weight) if wt >= weight[peak] * .35 and (
               not weight[peak] or abs(c['i'] - pi) <= GRID // 4 and abs(c['j'] - pj) <= GRID // 4)]
    strong = [c for c, _ in cluster]
    total = sum(wt for _, wt in cluster) or 1
    fx = sum((c['i'] + .5) / GRID * wt for c, wt in cluster) / total if weight[peak] else .5
    fy = sum((c['j'] + .5) / GRID * wt for c, wt in cluster) / total if weight[peak] else .5
    xs = [c['i'] for c in strong]; ys = [c['j'] for c in strong]
    focal_box = [round(min(xs) / GRID, 2), round(min(ys) / GRID, 2),
                 round((max(xs) + 1 - min(xs)) / GRID, 2), round((max(ys) + 1 - min(ys)) / GRID, 2)]
    values = [c['value'] for c in cells]
    histogram = gray.histogram()
    pixels = sum(histogram)
    masses = {'dark': sum(histogram[:85]) / pixels, 'mid': sum(histogram[85:170]) / pixels,
              'light': sum(histogram[170:]) / pixels}
    halves = {
        'left': sum(1 for c in quiet if c['i'] < GRID / 2), 'right': sum(1 for c in quiet if c['i'] >= GRID / 2),
        'top': sum(1 for c in quiet if c['j'] < GRID / 2), 'bottom': sum(1 for c in quiet if c['j'] >= GRID / 2)}
    palette = _palette(im)
    suggested = _suggest(palette)
    reading = {
        'aspect': round(w / h, 2),
        'palette': palette,
        'suggested': suggested,
        'value_masses': {k: round(v, 2) for k, v in masses.items()},
        'value_contrast': round((max(values) - min(values)) / 255, 2),
        'focal_point': {'centre': [round(fx, 2), round(fy, 2)], 'box': focal_box,
                        'area_share': round(focal_box[2] * focal_box[3], 2)},
        'quiet_space': {'share': round(len(quiet) / len(cells), 2),
                        'mostly': max(halves, key=halves.get)},
    }
    return reading, _sheet(im, gray, detail, cells, quiet, (fx, fy), focal_box, palette)


def _sheet(im, gray, detail, cells, quiet, focal, focal_box, palette):
    w, h = im.size
    slot, sheet_w = 420, 420 * 3 + 40
    # Each panel fits a 420 x 560 slot, so a tall poster or scroll does not become a 4000 px strip.
    panel = max(1, min(slot, round(560 * w / h)))
    ph = max(1, round(h * panel / w))
    font = ImageFont.load_default(14)
    out = Image.new('RGB', (sheet_w, ph + 96), 'white')
    draw = ImageDraw.Draw(out)
    left = (slot - panel) // 2
    # 1. original with thirds grid and focal box
    a = im.resize((panel, ph))
    da = ImageDraw.Draw(a)
    for k in (1, 2):
        da.line([(panel * k / 3, 0), (panel * k / 3, ph)], fill=(255, 255, 255), width=1)
        da.line([(0, ph * k / 3), (panel, ph * k / 3)], fill=(255, 255, 255), width=1)
    x, y, bw, bh = focal_box
    da.rectangle([x * panel, y * ph, (x + bw) * panel, (y + bh) * ph], outline=(230, 30, 30), width=3)
    da.ellipse([focal[0] * panel - 6, focal[1] * ph - 6, focal[0] * panel + 6, focal[1] * ph + 6], fill=(230, 30, 30))
    out.paste(a, (left, 0))
    # 2. three-value map
    out.paste(notan(gray, (panel, ph)), (left + slot + 20, 0))
    # 3. quiet space (where words can sit) over a faded image
    c = Image.blend(im.resize((panel, ph)), Image.new('RGB', (panel, ph), 'white'), .55)
    dc = ImageDraw.Draw(c, 'RGBA')
    cw, ch = panel / GRID, ph / GRID
    for cell in quiet:
        dc.rectangle([cell['i'] * cw, cell['j'] * ch, (cell['i'] + 1) * cw, (cell['j'] + 1) * ch], fill=(40, 120, 230, 90))
    out.paste(c, (left + slot * 2 + 40, 0))
    # palette strip proportional to area; labels flow in their own row with a swatch, so small accents stay legible
    x = 0
    for colour in palette:
        width = max(6, round(colour['share'] * sheet_w))
        draw.rectangle([x, ph + 8, x + width, ph + 36], fill='#' + colour['hex'])
        x += width
    draw.rectangle([0, ph + 8, x, ph + 36], outline=(150, 150, 150))  # a white or black ground stays visible
    x, y = 4, ph + 44
    for colour in palette:
        label = colour['hex'] + (' ' + colour['role'] if colour.get('role') else '') + f" {round(colour['share'] * 100)}%"
        size = 18 + draw.textlength(label, font=font)
        if x + size > sheet_w:
            x, y = 4, y + 22
        draw.rectangle([x, y + 2, x + 12, y + 14], fill='#' + colour['hex'], outline=(150, 150, 150))
        draw.text((x + 16, y), label, fill=(50, 50, 50), font=font)
        x += size + 14
    for k, name in enumerate(('focal + thirds', 'mass study', 'quiet space')):
        draw.text((slot * k + 20 * k + 4, ph - 20), name, fill=(255, 255, 255), font=font, stroke_width=2,
                  stroke_fill=(40, 40, 40))
    buffer = io.BytesIO()
    out.save(buffer, 'JPEG', quality=82)
    return buffer.getvalue()


def _three_values(hist):
    """Two thresholds splitting the histogram into the three most distinct value groups (multi-level Otsu).
    Fixed 85/170 cuts lost the structure of low-key paintings and of slides, where text blocks are light grey."""
    count, moment = [0], [0]
    for value, n in enumerate(hist):
        count.append(count[-1] + n); moment.append(moment[-1] + value * n)

    def spread(a, b):
        n = count[b] - count[a]
        return (moment[b] - moment[a]) ** 2 / n if n else 0
    return max(((t1, t2) for t1 in range(1, 255) for t2 in range(t1 + 1, 256)),
               key=lambda t: spread(0, t[0]) + spread(t[0], t[1]) + spread(t[1], 256))


def notan(gray, size):
    """Three-value mass study: blur away texture and detail, keep the big shapes, split at the image's own
    value groups (a squint: the darkest, middle and lightest masses of this picture)."""
    small = gray.resize(size).filter(ImageFilter.GaussianBlur(max(1, size[0] / 140)))
    if small.getextrema()[1] - small.getextrema()[0] < 24:  # one flat value: no structure to split
        return Image.new('RGB', size, (235, 235, 235) if small.getextrema()[0] >= 128 else (30, 30, 30))
    dark, light = _three_values(small.histogram())
    return small.point(lambda v: 30 if v < dark else 128 if v < light else 235).convert('RGB')


def compare(reference, page):
    """Reference and page side by side, each with its mass study, at one height."""
    height = 300
    rows = []
    for path in (reference, page):
        im = _load(path)
        width = max(1, min(900, round(im.width * height / im.height)))
        im = im.resize((width, height))
        rows.append((im, notan(im.convert('L'), (width, height))))
    total = max(a.width + b.width for a, b in rows) + 20
    out = Image.new('RGB', (total, height * 2 + 50), 'white')
    draw = ImageDraw.Draw(out)
    for row, (label, (image, masses)) in enumerate(zip(('reference', 'this page'), rows)):
        y = row * (height + 25) + 20
        out.paste(image, (0, y)); out.paste(masses, (image.width + 20, y))
        draw.text((4, y - 16), label, fill=(200, 0, 0))
    buffer = io.BytesIO()
    out.save(buffer, 'JPEG', quality=82)
    return buffer.getvalue()


def build_contact_sheets(job, candidates, out_dir, *, per_sheet=9) -> tuple[list[dict], list[Path]]:
    job = Path(job).resolve(strict=True)
    out_dir = (job / out_dir).resolve()
    if not out_dir.is_relative_to(job) or not 1 <= per_sheet <= 9:
        raise ValueError('Use a task-local output directory and 1–9 tiles per sheet')
    if not isinstance(candidates, list) or not 2 <= len(candidates) <= 16:
        raise ValueError('Pass 2–16 candidate images')
    manifest, tiles = [], []
    for i, item in enumerate(candidates, 1):
        if not isinstance(item, dict) or not isinstance(item.get('file'), str) or Path(item['file']).is_absolute():
            raise ValueError('Candidate file must be a task-relative path')
        path = (job / item['file']).resolve(strict=True)
        if not path.is_relative_to(job) or not path.is_file():
            raise ValueError('Candidate file must be inside the task')
        # Bind the verdict to the exact pixels supplied, even if the author regenerates the file mid-call.
        body = path.read_bytes()
        picture = _load(io.BytesIO(body))
        rel = str(path.relative_to(job))
        tile = ImageOps.contain(picture, (412, 266), Image.Resampling.LANCZOS)
        if min(tile.size) == 0:
            tile = picture.resize((max(1, tile.width), max(1, tile.height)), Image.Resampling.LANCZOS)
        # Sample original pixels before JPEG compression or contact-sheet labels.
        picture.thumbnail((64, 64), Image.Resampling.NEAREST, reducing_gap=None)
        common = sorted(picture.getcolors(4096), reverse=True)[:5]
        manifest.append({**{k: item[k] for k in ('label', 'role', 'target_pages') if k in item},
                         'id': f'#{i:02d}', 'file': rel, 'sha256': hashlib.sha256(body).hexdigest(),
                         'sampled_hex': ['%02X%02X%02X' % rgb for _, rgb in common]})
        tiles.append(tile)

    out_dir.mkdir(parents=True, exist_ok=True)
    font = ImageFont.load_default(18)
    paths = []
    for offset in range(0, len(tiles), per_sheet):
        sheet = Image.new('RGB', (1260, 900), 'white')
        draw = ImageDraw.Draw(sheet)
        for n, tile in enumerate(tiles[offset:offset + per_sheet]):
            x, y = n % 3 * 420, n // 3 * 300
            item = manifest[offset + n]
            sheet.paste(tile, (x + (420 - tile.width) // 2, y + (270 - tile.height) // 2))
            draw.rectangle((x + 3, y + 3, x + 55, y + 29), fill='#202020')
            draw.text((x + 8, y + 5), item['id'], fill='white', font=font)
            draw.rectangle((x, y + 270, x + 419, y + 299), fill='#eeeeee')
            label = str(item.get('label') or Path(item['file']).name)[:64].replace('\n', ' ')
            while label and draw.textlength(label, font=font) > 350:
                label = label[:-1]
            draw.text((x + 6, y + 275), item['id'] + '  ' + label, fill='#202020', font=font)
        path = out_dir / f'contact-sheet-{len(paths) + 1}.jpg'
        buffer = io.BytesIO()
        sheet.save(buffer, 'JPEG', quality=90)
        write_plan_file(out_dir, path.name, buffer.getvalue())
        paths.append(path)
    return manifest, paths


def _migrations(value):
    rows = value.get('migrations') if isinstance(value, dict) else None
    if not isinstance(rows, list) or len(rows) != 3 or not all(isinstance(r, dict) for r in rows):
        return None
    by_distance = {r['distance']: r for r in rows if isinstance(r.get('distance'), str)
                   and isinstance(r.get('page'), str) and r['page'].strip()}
    if set(by_distance) == {'near', 'middle', 'far'}:
        return [by_distance[d] for d in ('near', 'middle', 'far')]
    return None


class DesignStudy:
    def __init__(self, cfg, job, *, trajectory=None, art_session=None):
        self.cfg = cfg; self.job = Path(job).resolve(); self.trajectory = trajectory
        self.art_session = art_session
        self.curation_lock = threading.Lock()

    def specs(self):
        return [{'type': 'function', 'name': TOOL, 'description': (
            'Read a reference picture as composition, not adjectives. On its own it returns a mass study: '
            'light/mid/dark shapes with texture removed, thirds grid, a rough focal mark, the quiet space and the '
            'palette with area shares, so what the eye meets first is something you can point at. With compare (a '
            'task-relative render) reference and page sit side by side with both mass studies. '
            'With migrate it is the borrowing step: a second model reads the picture, names the decision (what an '
            'ordinary version of the same thing would not do), strips it to a principle with no subject left in it, '
            'and returns near, middle and far versions of YOUR page with the roles mapped. Every reference you '
            'apply on a new deck needs a migrate record; save_candidate refuses the deck otherwise. '
            'asset_check shows a picture at placement size and reports whether the detail it must demonstrate is '
            'visible. Curate already checks photographic realism. Use asset_check(realism=true) only for '
            'uncurated or regenerated photos.'),
            'inputSchema': {'type': 'object', 'additionalProperties': False, 'properties': {
                'file': {'type': 'string', 'description': 'Task-relative image path, e.g. references/pinterest/2.jpg'},
                'compare': {'type': 'string', 'description': 'Optional task-relative render of your page to set beside it.'},
                'curate': {
                    'type': 'object', 'additionalProperties': False, 'required': ['candidates'],
                    'description': 'Select assets, review generated photos for realism, derive a palette and record borrowing decisions.',
                    'properties': {'goal': {'type': 'string'}, 'candidates': {
                        'type': 'array', 'minItems': 2, 'maxItems': 16, 'items': {
                            'type': 'object', 'additionalProperties': False, 'required': ['file'],
                            'properties': {'file': {'type': 'string'}, 'label': {'type': 'string'},
                                           'role': {'type': 'string'}, 'target_pages': {
                                               'type': 'array', 'items': {'type': 'integer', 'minimum': 1}}}}}}},
                'migrate': {
                    'type': 'object', 'additionalProperties': False, 'required': ['file', 'page_job'],
                    'properties': {
                        'file': {'type': 'string', 'description': 'Saved reference image in this task.'},
                        'page_job': {'type': 'string',
                                     'description': 'What this page must let the audience see or compare.'},
                        'content': {'type': 'string', 'description': "The page's actual facts, numbers or lines."},
                    },
                    'description': 'Required before applying a reference to a page: the decision, the principle, '
                                   'and near / middle / far versions of this page (references/art-direction.md).'},
                'asset_check': {
                    'type': 'object', 'additionalProperties': False, 'required': ['file', 'detail'],
                    'properties': {
                        'file': {'type': 'string', 'description': 'Task-relative candidate picture.'},
                        'detail': {'type': 'string',
                                   'description': 'Specific visible thing the asset needs to demonstrate.'},
                        'crop': {'type': 'array', 'minItems': 4, 'maxItems': 4, 'items': {'type': 'number'},
                                 'description': 'Fractions to trim on left, top, right and bottom. Default: whole image.'},
                        'width': {'type': 'integer', 'minimum': 1, 'maximum': 1200,
                                  'description': 'Placement width in pixels at intended reading size. Default: 600.'},
                        'realism': {'type': 'boolean',
                                    'description': 'For a generated picture meant to look like a photograph: a second '
                                                   'model lists the tells that make it read as AI-generated, and what to change.'},
                    },
                    'description': 'Before committing a key asset, see its actual crop at placement scale and inspect '
                                   'the required detail. Use realism=true for a detailed photo check, including '
                                   'photos previously screened on a curation contact sheet.'},
            }}}]

    def _curated_realism(self, rel, digest):
        try:
            curation = json.loads(read_scoped(self.job, 'design-study/curation.json', 2 * 1024 * 1024))
        except (ValueError, OSError):
            return None
        if not isinstance(curation, dict) or not isinstance(curation.get('selected'), list):
            return None
        for row in reversed(curation['selected']):
            if not isinstance(row, dict) or row.get('file') != rel or row.get('sha256') != digest:
                continue
            if (row.get('realism_review_resolution') == 'full'
                    and row.get('realism_verdict') in ('convincing', 'some_tells', 'obviously_generated')):
                return {'status': 'reviewed', 'verdict': row['realism_verdict'],
                        'tells': row['realism_tells'] if isinstance(row.get('realism_tells'), list) else [],
                        'fix': str(row.get('why') or '')[:500], 'by': str(curation.get('by') or 'curation'),
                        'source': 'curation'}

    def _asset_check(self, args, params=None):
        path = (self.job / str(args.get('file') or '')).resolve()
        if not path.is_relative_to(self.job) or not path.is_file():
            return self._reply(False, {'status': 'not_found', 'hint': 'Use a picture inside the task.'})
        detail = args.get('detail')
        width = args.get('width', 600)
        crop = args.get('crop', [0, 0, 0, 0])
        if (not isinstance(detail, str) or not detail.strip() or type(width) is not int or not 1 <= width <= 1200
                or not isinstance(crop, list) or len(crop) != 4
                or any(type(v) not in (int, float) or not 0 <= v < 1 for v in crop)
                or crop[0] + crop[2] >= 1 or crop[1] + crop[3] >= 1):
            return self._reply(False, {'status': 'invalid', 'hint': 'Specify a visible detail, placement width and a nonempty crop.'})
        rel = str(path.relative_to(self.job))
        realism = None
        try:
            if args.get('realism') is True or self.trajectory is not None:
                body = path.read_bytes()
                source_sha = hashlib.sha256(body).hexdigest()
                if args.get('realism') is True and not any(crop):
                    realism = self._curated_realism(rel, source_sha)
                image = _load(io.BytesIO(body))
            else:
                image = _load(path)
            left, top, right, bottom = crop
            w, h = image.size
            picture = image.crop((round(left*w), round(top*h), round((1-right)*w), round((1-bottom)*h)))
            if not all(picture.size):
                return self._reply(False, {'status': 'invalid', 'hint': 'The crop contains no source pixels.'})
            preview = ImageOps.contain(picture, (width, 900), Image.Resampling.LANCZOS)
        except (OSError, ValueError) as error:
            return self._reply(False, {'status': 'unreadable', 'error': str(error)})
        buffer = io.BytesIO()
        preview.save(buffer, 'JPEG', quality=90)
        if self.trajectory is not None:
            from trajectory import record
            params = params or {}
            record(self.trajectory, 'emit', 'design.asset_crop', {'source_path': rel, 'source_sha256': source_sha,
                   'crop': crop, 'sha256': hashlib.sha256(buffer.getbuffer()).hexdigest(),
                   'call_id': params.get('callId') or params.get('id') or params.get('itemId'),
                   'thread_id': params.get('threadId'), 'turn_id': params.get('turnId')})
        if args.get('realism') is True and realism is None:
            realism = self._realism(picture, detail.strip())
        return self._reply(True, {**({'realism': realism} if realism else {}),
                                  'file': rel, 'detail': detail.strip(),
                                  'crop': crop, 'source_pixels': list(picture.size),
                                  'preview_pixels': list(preview.size),
                                  'meaning': 'Point to the requested detail in this actual crop. If it is missing or '
                                             'unclear, change the crop, viewpoint, asset or native explanation.'}, buffer.getvalue())

    REALISM_TELLS = ('waxy or plastic skin', 'posed stock smiles and eye contact with the camera', 'everyone attractive and '
                     'tidy', 'perfect symmetry or a centred hero object', 'uniform golden or teal-orange grading', 'glossy '
                     'over-detailed texture with no grain', 'impossible hands, fingers, tools or reflections', 'garbled '
                     'lettering', 'empty, staged surroundings', 'the same light direction on every surface')

    def _realism(self, picture, detail):
        """A second model's verdict on whether a generated picture reads as a real photograph (2026-11-26)."""
        checklist = ('Look at it at full size for: ' + '; '.join(self.REALISM_TELLS) + '. If it reads as generated, '
                     'search a real photograph first; otherwise regenerate in documentary terms (candid, available '
                     'light, mixed colour temperature, clutter, grain, people turned away or cropped, hands and objects '
                     'rather than faces) or switch to an openly illustrative style.')
        import tempfile
        import claude_vision
        schema = {'type': 'object', 'additionalProperties': False, 'required': ['verdict', 'tells', 'fix'],
                  'properties': {'verdict': {'type': 'string', 'enum': ['convincing', 'some_tells', 'obviously_generated']},
                                 'tells': {'type': 'array', 'maxItems': 8, 'items': {'type': 'string', 'maxLength': 160}},
                                 'fix': {'type': 'string', 'maxLength': 500}}}
        prompt = ('This picture was generated for a presentation and is meant to read as a real photograph of: '
                  + detail + '. Would an ordinary viewer believe it is a photograph? Name the specific visible tells '
                  'that give it away (look for: ' + '; '.join(self.REALISM_TELLS) + '). Then say concretely what would '
                  'make it convincing: a different subject framing, light, crop, imperfection, or using a real photo '
                  'or an openly illustrative style instead. Be strict; tidy stock-like images count as tells.')
        try:
            with tempfile.TemporaryDirectory(prefix='pptx-realism-') as temp:
                image = Path(temp) / 'candidate.jpg'
                ImageOps.contain(picture.convert('RGB'), (1600, 1600)).save(image, 'JPEG', quality=90)
                answer = None
                if self.art_session is not None and self.art_session.can_serve(self.cfg, 'critique'):
                    try:
                        answer = self.art_session.ask(prompt, [image], schema=schema, stage='realism', timeout=180)
                    except claude_vision.ClaudeUnavailable:
                        pass
                if answer is None:
                    if not claude_vision.available(self.cfg, 'critique'):
                        return {'status': 'self_check', 'checklist': checklist}
                    answer = claude_vision.ask(self.cfg, prompt, [image], schema, timeout=180, slot='critique')
            return {'status': 'reviewed', **(answer.get('structured') or {}),
                    'by': str(answer.get('adapter') or 'claude') + ':' + answer['model']}
        except claude_vision.ClaudeUnavailable as error:
            return {'status': 'self_check', 'checklist': checklist, 'note': str(error)[:200]}

    MIGRATION_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['decision', 'principle', 'migrations'],
        'properties': {
            'decision': {'type': 'string', 'maxLength': 300,
                         'description': 'What this work does that an ordinary version of the same thing would not.'},
            'principle': {'type': 'string', 'maxLength': 300,
                          'description': 'The relation behind it, stated with no subject from the source.'},
            'migrations': {'type': 'array', 'minItems': 3, 'maxItems': 3, 'items': {
                'type': 'object', 'additionalProperties': False, 'required': ['distance', 'roles', 'page'],
                'properties': {
                    'distance': {'type': 'string', 'enum': ['near', 'middle', 'far']},
                    'roles': {'type': 'string', 'maxLength': 400,
                              'description': 'Who or what plays each of the source\'s parts on this page.'},
                    'page': {'type': 'string', 'maxLength': 600,
                             'description': 'The concrete page: what is where, at what scale, with what colour or crop.'},
                    'risk': {'type': 'string', 'maxLength': 200, 'description': 'What could make this unreadable.'}}}}}}

    RECEIPTS = 'design-study/migrate.json'

    def _record(self, path, value):
        """Keep one row per reference so save_candidate can require that the advisor ran."""
        folder = self.job / 'design-study'
        folder.mkdir(exist_ok=True)
        if folder.is_symlink():
            raise ValueError('Use a task-local design-study directory')
        with _RECEIPT_LOCK:
            try:
                data = json.loads(read_scoped(self.job, self.RECEIPTS, 400000))
            except FileNotFoundError:
                data = {}
            if not isinstance(data, dict):
                raise ValueError('Invalid design-study/migrate.json')
            data[str(path.relative_to(self.job))] = value
            write_plan_file(folder, 'migrate.json', json.dumps(data, ensure_ascii=False, indent=1).encode())

    def _has_advisor_session(self):
        return self.art_session is not None and self.art_session.can_serve(self.cfg, 'advisor')

    def _ask_advisor(self, build_prompt, images, schema, *, stage, timeout):
        if self._has_advisor_session():
            try:
                with self.art_session.lock:
                    persistent = self.art_session.has_director_brief is True
                    return self.art_session.ask(build_prompt(persistent), images, schema=schema,
                                                stage=stage, timeout=timeout)
            except claude_vision.ClaudeUnavailable:
                pass
        if not claude_vision.available(self.cfg, 'advisor'):
            raise claude_vision.ClaudeUnavailable('Advisor slot unavailable')
        return claude_vision.ask(self.cfg, build_prompt(False), images, schema, slot='advisor', timeout=timeout)

    def _curate(self, args):
        folder = self.job / 'design-study'
        try:
            if folder.is_symlink():
                raise ValueError('Use a task-local design-study directory')
            folder.mkdir(exist_ok=True)
            with self.curation_lock, tempfile.TemporaryDirectory(dir=folder, prefix='.curate-') as staging:
                manifest, sheets = build_contact_sheets(self.job, args.get('candidates'), Path(staging))
                answer = self._curation_answer(args, manifest, sheets)
                value, pending_migrations = self._curation_result(manifest, answer)
                batch_id = uuid.uuid4().hex[:8]
                paths = [folder / f'contact-sheet-{batch_id}-{idx}.jpg' for idx, _ in enumerate(sheets, 1)]
                value['contact_sheets'] = [str(p.relative_to(self.job)) for p in paths]
                with _RECEIPT_LOCK:
                    try:
                        existing_receipts = json.loads(read_scoped(self.job, self.RECEIPTS, 400000))
                    except FileNotFoundError:
                        existing_receipts = {}
                    if not isinstance(existing_receipts, dict):
                        raise ValueError('Invalid design-study/migrate.json')
                    merged_receipts = dict(existing_receipts)
                    recorded = []
                    for rel, entry in pending_migrations:
                        prior = merged_receipts.get(rel)
                        if (isinstance(prior, dict) and prior.get('status') == 'reviewed'
                                and entry.get('status') != 'reviewed'):
                            recorded.append(rel)
                            continue
                        merged_receipts[rel] = entry
                        recorded.append(rel)
                    value['recorded_migrations'] = recorded
                    curation_bytes = json.dumps(value, ensure_ascii=False, indent=2).encode()
                    migrate_bytes = (json.dumps(merged_receipts, ensure_ascii=False, indent=1).encode()
                                     if merged_receipts != existing_receipts else None)
                    for src, dest in zip(sheets, paths):
                        src.replace(dest)
                    if migrate_bytes is not None:
                        write_plan_file(folder, 'migrate.json', migrate_bytes)
                    write_plan_file(folder, 'curation.json', curation_bytes)
                return self._reply(True, value, paths[0].read_bytes())
        except (OSError, ValueError, claude_vision.ClaudeUnavailable) as error:
            return self._reply(False, {'error': str(error)})

    def _curation_answer(self, args, manifest, sheets):
        def context(filename):
            try:
                value = json.loads(read_scoped(self.job, filename, 200000))
            except (OSError, ValueError):
                return {}
            return value if isinstance(value, dict) else {}

        style, brief = context('deck-style.json'), read_director_brief(self.job)
        language = LANGUAGES.get(context('request.json').get('language'), 'the deck language')
        goal = args.get('goal', '')
        if not isinstance(goal, str):
            raise ValueError('Curation goal must be text')

        def prompt(persistent):
            base = design_prompts.build_curation_prompt(manifest, goal=goal, deck_style=style,
                                                        director_brief=brief, language=language, persistent=persistent)
            colors = {m['id']: m['sampled_hex'] for m in manifest}
            return base + '\nColors sampled from the candidate pixels (use the selected images): ' + json.dumps(colors)

        return self._ask_advisor(prompt, sheets, design_prompts.CURATION_SCHEMA, stage='curate', timeout=360)

    def _curation_result(self, manifest, answer):
        result = answer.get('structured')
        if not isinstance(result, dict) or not isinstance(result.get('refined_palette'), dict):
            raise ValueError('Advisor returned no curation palette')
        by = str(answer.get('adapter') or 'claude') + ':' + answer['model']
        by_id = {m['id']: m for m in manifest}
        selected, rejected, recorded, seen = [], [], [], set()
        if not isinstance(result.get('selected'), list) or not isinstance(result.get('rejected'), list):
            raise ValueError('Advisor returned no selection lists')
        for row in result['selected']:
            if not isinstance(row, dict) or not isinstance(row.get('file'), str):
                continue
            item = by_id.get(str(row.get('id')))
            if not item or item['id'] in seen:
                continue
            rel = item['file']
            reported = Path(row['file'].replace('\\', '/'))
            if reported.as_posix() != rel:
                matches = [m['id'] for m in manifest if Path(m['file']).name == reported.name]
                if matches != [item['id']] or reported.is_absolute() or '..' in reported.parts:
                    continue
            seen.add(item['id'])
            selected.append({**{k: v for k, v in row.items() if k != 'realism_review_resolution'},
                             'file': rel, 'sha256': item['sha256']})
        if not selected:
            raise ValueError('No selected item matched the candidate manifest')
        for row in result['rejected']:
            if isinstance(row, dict) and isinstance(row.get('id'), str) and row['id'] in by_id and row['id'] not in seen:
                rejected.append(row)
                seen.add(row['id'])
        pending_migrations = []
        for row in selected:
            if row.get('role') != 'reference_design' or not isinstance(row.get('principle'), str) or not row['principle'].strip():
                continue
            migrations = _migrations(row)
            if migrations and not all(isinstance(m.get('roles'), str) and m['roles'].strip() for m in migrations):
                migrations = None
            rel = row['file']
            pending_migrations.append((rel, {'status': 'reviewed' if migrations else 'partial',
                         'reference': rel, 'decision': row.get('decision'), 'principle': row['principle'],
                         'migrations': migrations or [], 'by': by, 'source': 'curation'}))
            recorded.append(rel)
        value = {'selected': selected,
                 'file_sha256': {row['file']: by_id[str(row['id'])]['sha256'] for row in selected},
                 'rejected': rejected, 'refined_palette': result['refined_palette'],
                 'recorded_migrations': recorded, 'by': by}
        upgrades = result.get('blueprint_upgrades')
        if isinstance(upgrades, list):
            selected_ids = {str(r.get('id')) for r in selected}
            cleaned = []
            for row in upgrades:
                if len(cleaned) >= 6:
                    break
                if not isinstance(row, dict):
                    continue
                page, idea, inspired = row.get('page'), row.get('upgraded_idea'), row.get('inspired_by')
                if (type(page) is not int or page < 1
                        or not isinstance(idea, str) or not idea.strip()
                        or not isinstance(inspired, str) or not inspired.strip()):
                    continue
                idea_s, inspired_s = idea.strip(), inspired.strip()
                if len(idea_s) > 560 or len(inspired_s) > 120:
                    continue
                refs = re.findall(r'#\d+', inspired_s)
                if not refs or not all(ref in selected_ids for ref in refs):
                    continue
                cleaned.append({'page': page, 'inspired_by': inspired_s, 'upgraded_idea': idea_s})
            if cleaned:
                value['blueprint_upgrades'] = cleaned
        if is_generic_navy_orange(value['refined_palette']):
            value['palette_cliche_warning'] = 'Recheck the dark navy and orange against the selected photographs.'
        return value, pending_migrations

    def _migrate(self, args):
        """A second model's reading of the reference and three migrations of its decision (2026-11-26)."""
        path = (self.job / str(args.get('file') or '')).resolve()
        if not path.is_relative_to(self.job) or not path.is_file():
            return self._reply(False, {'status': 'not_found', 'hint': 'Use a saved picture inside the task.'})
        page_job = args.get('page_job')
        content = args.get('content') or ''
        if not isinstance(page_job, str) or not page_job.strip():
            return self._reply(False, {'status': 'invalid', 'hint': 'Say what the page must let the audience see.'})
        protocol = ('Name the decision (what an ordinary version would not do), strip it to a principle with no '
                    'subject, map its parts onto this page, then try it at near, middle and far distance '
                    '(references/art-direction.md).')
        if not self._has_advisor_session() and not claude_vision.available(self.cfg, 'advisor'):
            self._record(path, {'status': 'self_work', 'file': str(path.relative_to(self.job))})
            return self._reply(True, {'status': 'self_work', 'protocol': protocol,
                                      'prompt_to_answer_twice': ['What is the decision?', 'What principle?',
                                                                 'Who plays each role here?', 'Near / middle / far?']})
        try:
            style = json.loads(read_scoped(self.job, 'deck-style.json', 20000))
        except (OSError, ValueError):
            style = None
        prompt = design_prompts.build_advisor_prompt(page_job, content, deck_style=style,
                                                     director_brief=read_director_brief(self.job))

        try:
            def ask(text):
                return self._ask_advisor(lambda persistent: text, [path], self.MIGRATION_SCHEMA, stage='migrate', timeout=300)
            answer = ask(prompt)
            value = answer.get('structured') or {}
            rows = _migrations(value)
            if rows is None:  # The relay does not validate the schema: ask once more for the three distances.
                answer = ask(prompt + '\nYour previous reply did not give exactly three migrations '
                             'with distances near, middle and far. Reply again with all three.')
                value = answer.get('structured') or {}
                rows = _migrations(value)
            result = {'status': 'reviewed', 'reference': str(path.relative_to(self.job)),
                      'decision': value.get('decision'), 'principle': value.get('principle'),
                      'migrations': rows or value.get('migrations'),
                      'by': str(answer.get('adapter') or 'claude') + ':' + answer['model']}
            if rows is None:
                result['partial'] = True
                result['meaning'] = ('The advisor did not return three clean distances; use what is usable and work '
                                     'the missing distances yourself: ' + protocol)
            self._record(path, {'status': 'reviewed' if rows else 'partial', **result})
            return self._reply(True, result)
        except claude_vision.ClaudeUnavailable as error:
            return self._reply(True, {'status': 'self_work', 'protocol': protocol, 'note': str(error)[:200]})

    def handle(self, params):
        args = params.get('arguments') or {}
        if isinstance(args.get('curate'), dict):
            return self._curate(args['curate'])
        if isinstance(args.get('migrate'), dict):
            return self._migrate(args['migrate'])
        if isinstance(args.get('asset_check'), dict):
            return self._asset_check(args['asset_check'], params)
        path = (self.job / str(args.get('file') or '')).resolve()
        if not path.is_relative_to(self.job) or not path.is_file():
            return self._reply(False, {'status': 'not_found', 'hint': 'Pass a task-relative image path you saved or picked.'})
        other = (self.job / str(args['compare'])).resolve() if args.get('compare') else None
        if other is not None and (not other.is_relative_to(self.job) or not other.is_file()):
            return self._reply(False, {'status': 'not_found', 'hint': 'compare takes a task-relative rendered page image.'})
        try:
            if other is not None:
                return self._reply(True, {'reference': str(path.relative_to(self.job)), 'page': str(other.relative_to(self.job)),
                                          'meaning': 'Compare the mass studies first: are the big shapes, the eye path and the '
                                                     'empty field arranged as you intended? Name what differs and change the page.'},
                                   compare(path, other))
            reading, sheet = study(path)
        except OSError as error:
            return self._reply(False, {'status': 'unreadable', 'error': str(error)})
        reading['file'] = str(path.relative_to(self.job))
        reading['meaning'] = ('The numbers are rough aids (fractions from the top left; blue cells are quiet space; '
                              'value_masses are absolute, the mass study splits at this picture\'s own darkest, middle '
                              'and lightest groups). Read the composition in the mass study: eye path, big shapes, '
                              'grouping, tension, emptiness. Then call migrate before you apply it.')
        return self._reply(True, reading, sheet)

    @staticmethod
    def _reply(ok, value, image=None):
        items = [{'type': 'inputText', 'text': json.dumps(value, ensure_ascii=False)}]
        if image:
            items.append({'type': 'inputImage', 'imageUrl': 'data:image/jpeg;base64,' + base64.b64encode(image).decode()})
        return {'success': ok, 'contentItems': items}


if __name__ == '__main__':
    import sys
    result, image = study(sys.argv[1])
    print(json.dumps(result, ensure_ascii=False, indent=1))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_bytes(image)

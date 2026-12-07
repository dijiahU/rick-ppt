"""Render a comparison of actual task-local font faces for the slide author."""
import base64
import io
import json
import re
import uuid
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFont

from font_assets import inspect, publish, read
from font_broker import FontBroker

TOOL = 'pptx_font_preview'
WIDTH = 1600
SAMPLE = '2026 · 85%'
TEXT_LIMITS = {'title': 60, 'subtitle': 120, 'body': 200}
INK = {'light': ('#FAF9F6', '#22262C', '#A02532'), 'dark': ('#1C2027', '#F4F2ED', '#FF9D9D')}

CANDIDATE_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'properties': {
        'font_id': {'type': 'string', 'pattern': '^[a-z0-9][a-z0-9-]{0,79}$'},
        'host': {'const': True},
        'family': {'type': 'string', 'minLength': 1, 'maxLength': 128},
        'style': {'type': 'string', 'minLength': 1, 'maxLength': 80},
        'url': {'type': 'string', 'pattern': '^https://'},
        'license_url': {'type': 'string', 'pattern': '^https://'},
        'weight': {'type': 'integer', 'minimum': 100, 'maximum': 900},
    },
    'oneOf': [
        {'required': ['font_id'], 'maxProperties': 1,
         'properties': {'font_id': {'not': {'const': 'host'}}}},
        {'required': ['host', 'family'], 'additionalProperties': False,
         'properties': {key: {} for key in ('host', 'family', 'style')}},
        {'required': ['font_id', 'family'], 'additionalProperties': False,
         'properties': {'font_id': {'const': 'host'}, 'family': {}, 'style': {}}},
        {'required': ['font_id', 'url', 'license_url', 'family'], 'additionalProperties': False,
         'properties': {'font_id': {'not': {'const': 'host'}},
                        **{key: {} for key in ('url', 'license_url', 'family', 'weight')}}},
    ],
}


def _candidate_args(candidate, text):
    if not isinstance(candidate, dict):
        raise ValueError('Each candidate must be an object')
    ident = candidate.get('font_id')
    keys = candidate.keys()
    if ident is not None and (not isinstance(ident, str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,79}', ident)):
        raise ValueError('Use a valid font ID')
    if ident == 'host' or 'host' in keys:
        source_key = 'font_id' if ident == 'host' else 'host'
        if keys - {source_key, 'family', 'style'} or (source_key == 'host' and candidate['host'] is not True):
            raise ValueError('Use host or font_id=host with family and optional style')
    elif 'url' in keys or 'license_url' in keys:
        if not ident or keys - {'font_id', 'url', 'license_url', 'family', 'weight'}:
            raise ValueError('Supply font_id, family, url and license_url for an OFL font')
        FontBroker._descriptor(candidate)
    elif not ident or keys != {'font_id'}:
        raise ValueError('Provide a catalog ID, installed family, or a direct OFL font')
    for key, limit in (('family', 128), ('style', 80)):
        if key in candidate or (key == 'family' and (ident == 'host' or 'host' in keys)):
            value = candidate.get(key)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError(f'Invalid {key}')
    return {**candidate, 'text': text}


def _ui_font(size):
    for filename in ('/System/Library/Fonts/Hiragino Sans GB.ttc',
                     '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
                     '/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc'):
        try:
            return ImageFont.truetype(filename, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _wrap(draw, text, font, width):
    lines = []
    for paragraph in re.sub(r'\n{2,}', '\n\n', text.expandtabs(4)).split('\n'):
        rest = paragraph
        while draw.textlength(rest, font=font) > width:
            end = next(i for i in range(1, len(rest) + 1) if draw.textlength(rest[:i], font=font) > width)
            end = max(1, end - 1)
            space = rest.rfind(' ', 0, end + 1)
            if space >= max(1, end // 2):
                end = space
            lines.append(rest[:end])
            rest = rest[end:].lstrip()
        lines.append(rest)
    return lines


def _specimen(rows, words, colors):
    background, color, red = (ImageColor.getrgb(value) for value in colors)
    muted = tuple((3 * foreground + ground) // 4 for foreground, ground in zip(color, background))
    rule = tuple((foreground + 4 * ground) // 5 for foreground, ground in zip(color, background))
    badge, header, note = (_ui_font(size) for size in (34, 25, 20))
    layouts = []
    with Image.new('RGB', (1, 1)) as measure:
        draw = ImageDraw.Draw(measure)
        for row, faces in rows:
            if row['ok']:
                meta = f"{row['family']}   ·   {row['font_id']}   ·   {row['weight']}   ·   {row['license']}"
                missing = '、'.join(row['missing_characters']) or '0'
                fields = [(meta, header, color, 9), (f'缺字: {missing}', note, red if missing != '0' else muted, 18)]
                fields.extend((word, face, color, 8) for word, face in zip(words, faces) if word)
            else:
                meta = '   ·   '.join(filter(None, (row['family'], row['font_id']))) or 'Unavailable font'
                fields = [(meta, header, color, 10), (row['error'], note, red, 8)]
            blocks = []
            for value, face, ink, gap in fields:
                lines = _wrap(draw, value, face, WIDTH - 150)
                # Use a consistent baseline within each text block, including a tall diacritic or glyph.
                ascent, descent = face.getmetrics()
                boxes = [b for line in lines if line and (b := face.getbbox(line, anchor='ls')) is not None]
                above = max([ascent, *(-box[1] for box in boxes)])
                advance = above + max([descent, *(box[3] for box in boxes)]) + 3
                blocks.append((lines, face, ink, above, advance, gap))
            height = 54 + sum(len(lines) * advance + gap for lines, _, _, _, advance, gap in blocks)
            layouts.append((row['label'], blocks, height))

    with Image.new('RGB', (WIDTH, sum(height for _, _, height in layouts)), background) as sheet:
        draw = ImageDraw.Draw(sheet)
        y = 0
        for label, blocks, height in layouts:
            if y:
                draw.line((36, y, WIDTH - 36, y), fill=rule, width=2)
            draw.text((40, y + 29), label, font=badge, fill=color, anchor='lt')
            cursor = y + 27
            for lines, face, ink, above, advance, gap in blocks:
                for line in lines:
                    draw.text((107, cursor + above), line, font=face, fill=ink, anchor='ls')
                    cursor += advance
                cursor += gap
            y += height
        with io.BytesIO() as output:
            sheet.save(output, 'PNG')
            return output.getvalue()


class FontPreview:
    def __init__(self, cfg, job, *, broker=None, trajectory=None):
        self.cfg, self.job = cfg, Path(job).resolve(strict=True)
        self.broker, self.trajectory = broker, trajectory

    def specs(self):
        return [{'type': 'function', 'name': TOOL, 'description': (
            'Compare up to six fonts in one PNG using the actual deck text. Use catalog IDs, installed host '
            'families, or publicly downloadable HTTPS OFL TTF/OTF files with their license links.'),
            'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['candidates', 'title'],
                            'properties': {
                                'candidates': {'type': 'array', 'minItems': 1, 'maxItems': 6, 'items': CANDIDATE_SCHEMA},
                                **{key: {'type': 'string', 'minLength': int(key == 'title'), 'maxLength': limit}
                                   for key, limit in TEXT_LIMITS.items()},
                                'theme': {'type': 'string', 'enum': list(INK), 'default': 'light'},
                                'background_hex': {'type': 'string', 'pattern': '^#?[0-9a-fA-F]{6}$'},
                                'text_hex': {'type': 'string', 'pattern': '^#?[0-9a-fA-F]{6}$'},
                                'sync_host': {'type': 'boolean'},
                            }}}]

    @staticmethod
    def _reply(ok, value, image=None):
        items = [{'type': 'inputText', 'text': json.dumps(value, ensure_ascii=False)}]
        if image:
            items.append({'type': 'inputImage', 'imageUrl': 'data:image/png;base64,' + base64.b64encode(image).decode()})
        return {'success': ok, 'contentItems': items}

    def _row(self, broker, candidate, index, text, sync_host):
        row = {'label': chr(ord('A') + index), 'ok': False, 'font_id': None, 'family': None,
               'weight': None, 'file': None, 'missing_characters': [], 'synced_to_host': False,
               'error': None, 'specimen_path': None}
        if isinstance(candidate, dict):
            for key in ('font_id', 'family'):
                if isinstance(candidate.get(key), str):
                    row[key] = candidate[key][:128]
        try:
            args = _candidate_args(candidate, text)
            if isinstance(broker, FontBroker):
                fetched = broker.fetch_for_preview(args, sync_host=sync_host)
            else:
                fetched = broker.fetch(args)
            if not fetched.get('ok'):
                raise ValueError(fetched.get('error') or 'Font unavailable')
            font = fetched['font']
            row.update({key: font[key] for key in ('family', 'weight', 'file')})
            row.update(font_id=font['id'], license='OFL-1.1' if font.get('license') == 'OFL-1.1' else 'host',
                       synced_to_host=bool(fetched.get('synced_to_host')))
            data = read(self.job, font['file'])
            faces = []
            for size in (56, 26, 20, 20):
                with io.BytesIO(data) as source:
                    faces.append(ImageFont.truetype(source, size))
            row.update(ok=True, missing_characters=inspect(data, text)['missing_characters'])
            return row, faces
        except Exception as error:
            row.update(error=' '.join(str(error).split())[:300] or type(error).__name__)
            return row, []

    def handle(self, params):
        args = params.get('arguments')
        if params.get('tool') != TOOL or params.get('namespace') is not None:
            return self._reply(False, {'error': 'Unsupported font preview tool'})
        if not isinstance(args, dict) or args.keys() - self.specs()[0]['inputSchema']['properties'].keys():
            return self._reply(False, {'error': 'Invalid font preview arguments'})
        candidates = args.get('candidates')
        words = [args.get(key, '') for key in TEXT_LIMITS]
        theme = args.get('theme', 'light')
        host_allowed = bool(self.cfg.get('sync_downloaded_fonts_to_host', False))
        requested_sync = args.get('sync_host', host_allowed)
        if (not isinstance(candidates, list) or not 1 <= len(candidates) <= 6
                or any(not isinstance(word, str) or len(word) > limit
                       for word, limit in zip(words, TEXT_LIMITS.values()))
                or not words[0].strip() or not isinstance(theme, str) or theme not in INK
                or type(requested_sync) is not bool):
            return self._reply(False, {'error': 'Use 1–6 candidates, a short real title, and valid theme and sync settings'})
        if requested_sync and not host_allowed:
            return self._reply(False, {'error': 'Host font sync is disabled by host configuration'})
        sync_host = requested_sync and host_allowed
        colors = list(INK[theme])
        for i, key in enumerate(('background_hex', 'text_hex')):
            if key in args:
                value = args[key]
                if not isinstance(value, str) or not re.fullmatch('#?[0-9a-fA-F]{6}', value):
                    return self._reply(False, {'error': f'{key} must be a six-digit HEX color'})
                colors[i] = '#' + value.lstrip('#')
        broker = self.broker if self.broker is not None else FontBroker(self.job, self.trajectory)
        text = '\n'.join(words)
        try:
            rows = [self._row(broker, candidate, i, text, sync_host) for i, candidate in enumerate(candidates)]
        finally:
            if self.broker is None:
                broker.close()
        result = {'candidates': [row for row, _ in rows], 'specimen_path': None}
        try:
            image = _specimen(rows, [*words, SAMPLE], colors)
            path = f'fonts/specimen-{uuid.uuid4().hex[:8]}.png'
            publish(self.job, path, image)
        except (OSError, ValueError) as error:
            return self._reply(False, {**result, 'error': str(error)})
        result['specimen_path'] = path
        for row, _ in rows:
            row['specimen_path'] = path
        return self._reply(any(row['ok'] for row, _ in rows), result, image)

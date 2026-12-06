"""Host-side JSON discovery and reference-only image previews."""

import base64
import hashlib
import html
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urljoin, urlsplit
import uuid

from PIL import Image, ImageDraw

import web_media

TOOL = 'pptx_inspiration'
SOURCES = ('bpando', 'filmgrab', 'pixls', 'drawpaint', 'brightcarbon')
WORDPRESS = {
    'bpando': 'https://bpando.org/wp-json/wp/v2/posts',
    'filmgrab': 'https://film-grab.com/wp-json/wp/v2/posts',
    'drawpaint': 'https://drawpaintacademy.com/wp-json/wp/v2/posts',
    'brightcarbon': 'https://www.brightcarbon.com/wp-json/wp/v2/articles',
}
PIXLS = 'https://discuss.pixls.us'
API_HOSTS = {'bpando.org', 'film-grab.com', 'drawpaintacademy.com', 'www.brightcarbon.com', 'discuss.pixls.us'}
THUMB_BYTES = 2 * 1024 * 1024
REFERENCE_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 33_554_432
FORMATS = {'JPEG': 'jpg', 'PNG': 'png', 'WEBP': 'webp', 'GIF': 'gif'}
COPYRIGHT_NOTICE = ('Reference only: extract palette, lighting, composition and typography principles; '
                    'NEVER embed saved reference files into the final PPTX (blocked by candidate_save.py).')
FAILURES = (OSError, ValueError, subprocess.SubprocessError)
CC_LICENSE = re.compile(r'\bCC(?:[ -]*0|[ -]+BY(?:[ -]+(?:NC|SA|ND)){0,2})(?:\s+\d\.\d)?\b', re.I)


def enabled(cfg):
    return (cfg.get('inspiration_sources', True) is not False and not cfg.get('_customer_funded')
            and not (cfg.get('_model_profile') or {}).get('customer_funded'))


def _https(url):
    if not isinstance(url, str) or len(url) > 3000 or '\\' in url or any(ord(c) < 33 for c in url):
        return None
    try:
        parts = urlsplit(url)
        if (parts.scheme == 'https' and parts.hostname and '%' not in parts.hostname
                and parts.username is None and parts.password is None and parts.port in (None, 443)):
            return parts
    except ValueError:
        pass
    return None


def _get(url, *, limit, hosts=None, redirects=0):
    proxy = web_media.local_proxy()
    deadline = time.monotonic() + 15
    with tempfile.NamedTemporaryFile(prefix='pptx-inspiration-') as payload:
        for hop in range(redirects + 1):
            parts = _https(url)
            if parts is None or (hosts is not None and parts.hostname not in hosts):
                raise ValueError('Inspiration URL is not allowed')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Inspiration request timed out')
            url, pin = web_media.resolve_url(url, proxy, timeout=min(8, remaining))
            pin_args = ['--connect-to', pin + ':443'] if proxy else ['--resolve', pin]
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Inspiration request timed out')
            response = subprocess.run([
                '/usr/bin/curl', '-q', '--silent', '--globoff', *web_media.proxy_args(proxy), *pin_args,
                '--proto', '=https', '--max-redirs', '0', '--max-time', str(remaining),
                '--max-filesize', str(limit), '--user-agent', 'Mozilla/5.0', '--output', payload.name,
                '--write-out', '%{http_code}\n%{redirect_url}', '--url', url],
                capture_output=True, timeout=remaining + 1, env={'PATH': '/usr/bin:/bin'})
            if response.returncode:
                raise OSError('Inspiration request failed')
            status, _, redirect = response.stdout.decode().partition('\n')
            if status == '200':
                payload.seek(0)
                body = payload.read(limit + 1)
                if len(body) > limit:
                    raise ValueError('Inspiration response exceeds the byte limit')
                return body
            if hop < redirects and status in ('301', '302', '303', '307', '308') and redirect:
                url = urljoin(url, redirect)
                continue
            raise HTTPError(url, int(status), 'Inspiration request rejected', None, None)


def _fetch_json(url):
    return json.loads(_get(url, limit=4 * 1024 * 1024, hosts=API_HOSTS))


def _download_image(url, *, limit):
    return _get(url, limit=limit, redirects=4)


def _text(value, limit):
    if isinstance(value, dict):
        value = value.get('rendered')
    if not isinstance(value, str):
        return ''
    return ' '.join(html.unescape(re.sub(r'<[^>]*>', ' ', value)).split())[:limit]


def _object(value):
    return value if isinstance(value, dict) else {}


def _first_object(values):
    return _object(values[0]) if isinstance(values, list) and values else {}


def _image_url(url, origin):
    if not isinstance(url, str):
        return None
    if url.startswith('/'):
        url = urljoin(origin, url)
    return url if _https(url) else None


def _thread_license(text):
    license = CC_LICENSE.search(_text(text, 20_000))
    return license.group(0) if license else 'Check thread for CC licence (reference only by default)'


def _picture(data, limit, *, for_reference=False):
    if len(data) > limit:
        raise ValueError('Inspiration image exceeds the byte limit')
    with Image.open(io.BytesIO(data)) as opened:
        ext = FORMATS.get(opened.format)
        w, h = opened.size
        if not ext or w * h > MAX_PIXELS or (for_reference and not 400 <= max(w, h) <= 8192):
            raise ValueError('Inspiration image format or dimensions are not supported')
        opened.load()
        opened.thumbnail((200, 200))
        if opened.mode in ('RGBA', 'LA', 'PA') or (opened.mode == 'P' and 'transparency' in opened.info):
            rgba = opened.convert('RGBA')
            rgb = Image.alpha_composite(Image.new('RGBA', rgba.size, 'white'), rgba).convert('RGB')
        else:
            rgb = opened.convert('RGB')
        return ext, rgb


def _publish_reference(root, source, number, ext, data):
    parts = ('references', 'design-web')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    folder = os.open(root, flags)
    owner = os.fstat(folder) if sys.platform == 'linux' and os.geteuid() == 0 else None
    pending = '.inspiration-' + uuid.uuid4().hex + '.pending'
    try:
        for part in parts:
            try:
                os.mkdir(part, mode=0o700, dir_fd=folder)
                created = True
            except FileExistsError:
                created = False
            child = os.open(part, flags, dir_fd=folder)
            os.close(folder)
            folder = child
            if owner is not None and created:
                os.fchown(folder, owner.st_uid, owner.st_gid)
        fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, 'wb') as stream:
                if owner is not None:
                    os.fchown(stream.fileno(), owner.st_uid, owner.st_gid)
                stream.write(data)
            short = hashlib.sha256(data).hexdigest()[:8]
            for _ in range(8):
                name = f'api-{source}-{number}-{short}.{ext}'
                try:
                    os.link(pending, name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
                except FileExistsError:
                    short = uuid.uuid4().hex[:8]
                else:
                    return '/'.join((*parts, name))
            raise OSError('Could not publish a unique inspiration filename')
        finally:
            os.unlink(pending, dir_fd=folder)
    finally:
        os.close(folder)


def _sheet(thumbnails):
    if not any(thumbnails):
        return None
    columns = min(4, len(thumbnails))
    rows = (len(thumbnails) + columns - 1) // columns
    sheet = Image.new('RGB', (columns * 200, rows * 220), 'white')
    draw = ImageDraw.Draw(sheet)
    for n, thumb in enumerate(thumbnails):
        x, y = n % columns * 200, n // columns * 220
        if thumb is not None:
            sheet.paste(thumb, (x + (200 - thumb.width) // 2, y + (200 - thumb.height) // 2))
        draw.text((x + 6, y + 203), str(n + 1), fill='black')
    buffer = io.BytesIO()
    sheet.save(buffer, 'JPEG', quality=82)
    return {'type': 'inputImage', 'imageUrl': 'data:image/jpeg;base64,' + base64.b64encode(buffer.getvalue()).decode()}


class InspirationSources:
    def __init__(self, cfg, job, *, fetch=None, download=None):
        self.cfg, self.job = cfg, Path(job).resolve(strict=True)
        self.fetch = fetch or _fetch_json
        self.download = download or _download_image

    def specs(self):
        if not enabled(self.cfg):
            return []
        return [{'type': 'function', 'name': TOOL,
                 'description': ('Browse or search public design inspiration from BP&O, FilmGrab, PIXLS.US Play Raw, '
                                 'Draw Paint Academy and BrightCarbon. Returns numbered reference-only items and previews. '
                                 'Use save_refs to keep cover images in references/design-web/ for study only.'),
                 'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['source'], 'properties': {
                     'source': {'type': 'string', 'enum': list(SOURCES)},
                     'query': {'type': 'string', 'default': '', 'maxLength': 150},
                     'page': {'type': 'integer', 'default': 1, 'minimum': 1, 'maximum': 5},
                     'limit': {'type': 'integer', 'default': 6, 'minimum': 1, 'maximum': 8},
                     'save_refs': {'type': 'integer', 'default': 0, 'minimum': 0, 'maximum': 4}}}}]

    @staticmethod
    def _reply(ok, value, preview=None):
        content = [{'type': 'inputText', 'text': json.dumps(value, ensure_ascii=False)}]
        if preview:
            content.append(preview)
        return {'success': ok, 'contentItems': content}

    def handle(self, params):
        args = params.get('arguments')
        if params.get('tool') != TOOL or params.get('namespace') is not None or not enabled(self.cfg):
            return self._reply(False, {'status': 'unavailable', 'reference_only': True})
        if not isinstance(args, dict) or args.keys() - {'source', 'query', 'page', 'limit', 'save_refs'}:
            return self._reply(False, {'status': 'invalid', 'reference_only': True})
        source, query = args.get('source'), args.get('query', '')
        page, limit, save_refs = args.get('page', 1), args.get('limit', 6), args.get('save_refs', 0)
        if (source not in SOURCES or not isinstance(query, str) or len(query) > 150 or
                not all(type(value) is int and lower <= value <= upper
                        for value, lower, upper in ((page, 1, 5), (limit, 1, 8), (save_refs, 0, 4)))):
            return self._reply(False, {'status': 'invalid', 'reference_only': True})
        query = query.strip()
        try:
            rows = self._pixls(query, page, limit) if source == 'pixls' else self._wordpress(source, query, page, limit)
        except FAILURES as error:
            return self._reply(False, {'status': 'unavailable', 'source': source, 'query': query,
                                       'reference_only': True, 'reason': type(error).__name__})

        items, saved, thumbnails = [], [], []
        for n, (item, url) in enumerate(rows, 1):
            item.update(n=n, reference_only=True)
            thumb = None
            if url and len(saved) < save_refs:
                try:
                    data = self.download(url, limit=REFERENCE_BYTES)
                    ext, thumb = _picture(data, REFERENCE_BYTES, for_reference=True)
                    ref = _publish_reference(self.job, source, n, ext, data)
                except (*FAILURES, Image.DecompressionBombError):
                    pass
                else:
                    item['ref_file'] = ref
                    saved.append(ref)
            if url and thumb is None:
                try:
                    _, thumb = _picture(self.download(url, limit=THUMB_BYTES), THUMB_BYTES)
                except (*FAILURES, Image.DecompressionBombError):
                    pass
            items.append(item)
            thumbnails.append(thumb)
        preview = _sheet(thumbnails)
        return self._reply(True, {'status': 'results' if items else 'no_results', 'source': source, 'query': query,
                                  'reference_only': True, 'items': items, 'saved_refs': saved,
                                  'preview': 'Attached JPEG sheet numbers the available previews.' if preview else 'No previews available.',
                                  'copyright_notice': COPYRIGHT_NOTICE}, preview)

    def _wordpress(self, source, query, page, limit):
        endpoint = WORDPRESS[source]
        params = {'per_page': limit, 'page': page, '_embed': '1'}
        if query:
            params['search'] = query
        try:
            data = self.fetch(endpoint + '?' + urlencode(params))
        except HTTPError as error:
            if error.code == 400:
                return []
            raise
        if not isinstance(data, list):
            if _object(data).get('code') == 'rest_post_invalid_page_number':
                return []
            raise ValueError('Invalid WordPress response')
        rows = []
        for post in data[:limit]:
            post = _object(post)
            url = post.get('link')
            if not _https(url):
                continue
            embedded = _object(post.get('_embedded'))
            image = _image_url(_first_object(embedded.get('wp:featuredmedia')).get('source_url'), endpoint)
            image = image or _image_url(post.get('jetpack_featured_media_url'), endpoint)
            rows.append(({'title': _text(post.get('title'), 200), 'url': url, 'excerpt': _text(post.get('excerpt'), 240),
                          'date': _text(post.get('date'), 80), 'license': 'Reference only'}, image))
        return rows

    def _pixls(self, query, page, limit):
        if query:
            endpoint = PIXLS + '/search.json?' + urlencode({'q': f'{query} #processing:playraw', 'page': page})
            data = self.fetch(endpoint)
        else:
            endpoint = PIXLS + '/c/processing/playraw/30.json'
            data = self.fetch(endpoint + ('?' + urlencode({'page': page - 1}) if page > 1 else ''))
            data = _object(_object(data).get('topic_list'))
        topics = _object(data).get('topics') or []
        rows = []
        for topic in (topics[:limit] if query else topics):
            topic = _object(topic)
            tid, slug = topic.get('id'), topic.get('slug')
            if type(tid) is not int or tid < 1 or not isinstance(slug, str) or not re.fullmatch(r'[\w-]+', slug):
                continue
            image = _image_url(topic.get('image_url'), PIXLS)
            excerpt = topic.get('excerpt')
            date = topic.get('created_at') or topic.get('last_posted_at')
            license_text = excerpt
            if query:
                image = None
                try:
                    detail = _object(self.fetch(f'{PIXLS}/t/{tid}.json'))
                except FAILURES:
                    pass
                else:
                    first_post = _first_object(_object(detail.get('post_stream')).get('posts'))
                    text = first_post.get('cooked') or first_post.get('raw')
                    image = _image_url(detail.get('image_url'), PIXLS)
                    excerpt = excerpt or text
                    license_text = text or excerpt
                    date = date or detail.get('created_at')
            if not query and topic.get('pinned') is True and not image:
                continue
            rows.append(({'title': _text(topic.get('title'), 200), 'url': f'{PIXLS}/t/{slug}/{tid}',
                          'excerpt': _text(excerpt, 240), 'date': _text(date, 80), 'license': _thread_license(license_text)}, image))
            if len(rows) >= limit:
                break
        return rows

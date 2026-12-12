"""Curated Explore-feed harvesting, VLM visual vetting/tagging & persistent local reference cache.

Harvests topic-pure, quality-screened, perceptually deduplicated visual references across
7 PresentBench + commercial lanes into ~/.rick-ppt/explore-cache, runs a one-time VLM
visual gate (`vet_lane`) that simultaneously drops junk/ads AND tags every kept image with
page role (`cover` | `layout_spread` | `data_chart` | `diagram` | `mood_photo`) and ground
polarity (`light` | `dark` | `neutral`) at zero runtime latency (~3ms per sample).

Copyright boundary: sampled files are written strictly under ``references/design-web/``
(never ``assets/``) so ``candidate_save.py`` and ``native_canvas.py`` hard-block embedding
them into final slides.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import random
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageOps, ImageStat

import browser_sources
import cdp_browser
import claude_vision
from font_assets import publish
from progress import public_url
from trajectory import record

TOOL = 'pptx_explore_pool'
DEFAULT_CACHE_DIR = Path.home() / '.rick-ppt' / 'explore-cache'
CACHE_TTL_SECONDS = 7 * 86400
MIN_POOL_PER_LANE = 12
MAX_POOL_PER_LANE = 60
MAX_SOURCES_PER_HARVEST = 6
MAX_IMAGES_PER_SOURCE = 8
MAX_IMAGES_PER_PROJECT = 2

VALID_ROLES = ('cover', 'layout_spread', 'data_chart', 'diagram', 'mood_photo')
VALID_POLARITIES = ('light', 'dark', 'neutral')

_BLOCK_TITLE = re.compile(
    r'\b(?:404|403|500|502|503)\b|not found|access denied|just a moment|请稍候|'
    r'captcha|verify you are human|attention required|rate limit|too many requests',
    re.I,
)
_BAD_ALT = re.compile(
    r'buy now|add to cart|checkout|cookie|privacy policy|sign in|log in|'
    r'avatar|favicon|logo|vip\.graphics|graphicriver|envato|designspace|turnkey|'
    r'print\s*ready|300\s*dpi|just\s+drag|your\s+website\s+in\s+framer|website\s+builder\s+that\s+doesn|'
    r'promoted|sponsor|placeholder|accounting\s+dashboard|project\s+management\s+dashboard',
    re.I,
)
_SUFFIXES = {'JPEG': '.jpg', 'PNG': '.png', 'WEBP': '.webp'}
_LANE_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_LANE_LOCKS_GUARD = threading.Lock()

LANE_ALIASES = {
    'finance_data_viz': 'finance_consulting',
    'academia': 'academia_education',
    'education': 'academia_education',
}

LANES: dict[str, dict] = {
    'presentation_decks': {
        'label': '通用 16:9 极简演示 Deck / 商业路演骨架与演讲封面',
        'urls': (
            'https://www.behance.net/search/projects?search=minimalist+presentation+deck',
            'https://dribbble.com/search/minimalist-presentation-deck',
            'https://dribbble.com/search/investor-deck-minimal',
            'https://dribbble.com/search/editorial-keynote-presentation',
            'https://visuelle.co.uk/',
        ),
    },
    'architecture_minimal': {
        'label': '极简建筑空间摄影、建筑专著排版与瑞士网格',
        'urls': (
            'https://minimalissimo.com/spaces',
            'https://www.behance.net/search/projects?search=minimalist+architecture+monograph',
            'https://dribbble.com/search/minimalist-architecture-presentation',
            'https://dribbble.com/search/architecture-portfolio-layout',
            'https://www.are.na/search/minimalist%20architecture%20editorial',
            'https://www.are.na/search/swiss%20editorial%20grid',
        ),
    },
    'finance_consulting': {
        'label': '正式金融投研、机构年报、管理咨询 Deck 与瑞士信息网格（PresentBench Economics）',
        'urls': (
            'https://www.behance.net/search/projects?search=annual+report+editorial+design',
            'https://www.behance.net/search/projects?search=corporate+financial+report+presentation',
            'https://dribbble.com/search/investor-deck-minimal',
            'https://dribbble.com/search/financial-report-presentation',
            'https://www.designspiration.com/search/saves/?q=annual+report+editorial+grid',
        ),
    },
    'data_storytelling': {
        'label': '深度数据新闻、宏观经济信息图与瑞士编辑数据可视化',
        'urls': (
            'https://www.visualcapitalist.com/',
            'https://pudding.cool/',
            'https://www.informationisbeautifulawards.com/showcase',
            'https://www.are.na/search/editorial%20data%20design',
            'https://www.behance.net/search/projects?search=editorial+data+visualization+report',
            'https://dribbble.com/search/data-visualization-presentation',
        ),
    },
    'editorial_brand': {
        'label': '静奢/消费品品牌手册、视觉规范书、杂志跨页与 16:9 字体海报',
        'urls': (
            'https://visuelle.co.uk/',
            'https://www.behance.net/search/projects?search=luxury+brand+guidelines',
            'https://www.behance.net/search/projects?search=editorial+brand+book+spread',
            'https://dribbble.com/search/luxury-brand-guidelines-presentation',
            'https://dribbble.com/search/fashion-editorial-lookbook',
            'https://dribbble.com/search/minimalist-brand-guidelines',
        ),
    },
    'tech_product': {
        'label': '硬科技/AI 产品发布会、工业设计 Keynote 与深色硬件演示页（PresentBench Advertising）',
        'urls': (
            'https://dribbble.com/search/tech-keynote-presentation',
            'https://dribbble.com/search/ai-product-pitch-deck',
            'https://dribbble.com/search/hardware-product-launch-deck',
            'https://dribbble.com/search/dark-mode-keynote-slides',
            'https://www.behance.net/search/projects?search=tech+keynote+presentation+deck',
        ),
    },
    'academia_education': {
        'label': '顶会论文机理图解、高校算法/科学讲义与白底系统架构图（PresentBench Academia & Education）',
        'urls': (
            'https://distill.pub/',
            'https://www.are.na/search/scientific%20diagram%20editorial',
            'https://www.are.na/search/information%20design%20diagram',
            'https://www.behance.net/search/projects?search=scientific+diagram+editorial+infographic',
            'https://dribbble.com/search/technical-diagram-presentation',
        ),
    },
}

_VET_SCHEMA = {
    'type': 'object',
    'additionalProperties': False,
    'required': ['drop', 'keep'],
    'properties': {
        'drop': {
            'type': 'array',
            'items': {
                'type': 'object',
                'additionalProperties': False,
                'required': ['index', 'reason'],
                'properties': {
                    'index': {'type': 'integer', 'minimum': 1},
                    'reason': {'type': 'string', 'maxLength': 140},
                },
            },
        },
        'keep': {
            'type': 'array',
            'items': {
                'type': 'object',
                'additionalProperties': False,
                'required': ['index', 'role', 'polarity'],
                'properties': {
                    'index': {'type': 'integer', 'minimum': 1},
                    'role': {'type': 'string', 'enum': list(VALID_ROLES)},
                    'polarity': {'type': 'string', 'enum': list(VALID_POLARITIES)},
                },
            },
        },
    },
}


def resolve_lane(lane: str) -> str:
    return LANE_ALIASES.get(lane, lane)


def perceptual_signature(rgb: Image.Image) -> dict:
    """Compute an RGB-aware 3-channel 64-bit dHash + mean RGB for fast near-duplicate detection."""
    small = rgb.resize((9, 8), Image.BILINEAR)
    px = list(small.getdata())
    hashes = []
    for ch in range(3):
        bits = 0
        for row in range(8):
            base = row * 9
            for col in range(8):
                bits = (bits << 1) | (1 if px[base + col][ch] > px[base + col + 1][ch] else 0)
        hashes.append(bits)
    mean = [round(v, 1) for v in ImageStat.Stat(small).mean[:3]]
    return {'h': hashes, 'm': mean}


def is_near_duplicate(sig_a: dict | None, sig_b: dict | None) -> bool:
    if not isinstance(sig_a, dict) or not isinstance(sig_b, dict):
        return False
    ha, hb = sig_a.get('h'), sig_b.get('h')
    ma, mb = sig_a.get('m'), sig_b.get('m')
    if not (isinstance(ha, list) and isinstance(hb, list) and len(ha) == 3 and len(hb) == 3):
        return False
    if not (isinstance(ma, list) and isinstance(mb, list) and len(ma) == 3 and len(mb) == 3):
        return False
    if max(abs(a - b) for a, b in zip(ma, mb)) > 14.0:
        return False
    return all((int(a) ^ int(b)).bit_count() <= 4 for a, b in zip(ha, hb))


def _lane_lock(cache_dir: Path, lane: str) -> threading.Lock:
    key = (str(cache_dir.resolve()), lane)
    with _LANE_LOCKS_GUARD:
        lock = _LANE_LOCKS.get(key)
        if lock is None:
            lock = _LANE_LOCKS[key] = threading.Lock()
        return lock


def cache_root(cfg: dict | None = None) -> Path:
    custom = (cfg or {}).get('explore_cache_dir')
    if custom:
        return Path(custom).expanduser()
    env = os.environ.get('RICKPPT_EXPLORE_CACHE')
    if env:
        return Path(env).expanduser()
    return DEFAULT_CACHE_DIR


def _host_label(url: str) -> str:
    return (urlsplit(url).hostname or '').lower().removeprefix('www.')


def _project_key(page_url: str, title: str) -> str:
    """Group multiple slides from the same project/book so one source cannot hijack a sheet."""
    norm_title = re.sub(r'[^a-z0-9]+', ' ', (title or '').lower()).strip()
    if len(norm_title) >= 12:
        return 't:' + norm_title[:36]
    parts = urlsplit(page_url or '')
    segs = [s for s in parts.path.split('/') if s][:2]
    return 'u:' + parts.netloc + '/' + '/'.join(segs)


def _verify_image_bytes(data: bytes) -> tuple[bytes, str, int, int, str, dict]:
    """Validate format, dimensions, aspect ratio & visual variance; transcode AVIF -> JPEG.

    Returns ``(final_bytes, suffix, width, height, sha256, perceptual_sig)`` or raises ``ValueError``.
    """
    if not data or len(data) > cdp_browser.MAX_REFERENCE_BYTES:
        raise ValueError('size_out_of_bounds')
    with Image.open(io.BytesIO(data)) as im:
        fmt = im.format
        suffix = _SUFFIXES.get(fmt)
        w, h = im.size
        if not suffix and fmt != 'AVIF':
            raise ValueError('unsupported_format')
        min_max_edge = 420 if fmt == 'AVIF' else 500
        if min(w, h) < 240 or max(w, h) < min_max_edge or w > 8192 or h > 8192 or w * h > 33_554_432:
            raise ValueError('bad_dimensions')
        aspect = w / max(1, h)
        if aspect < 0.35 or aspect > 3.5:
            raise ValueError('extreme_aspect')
        im.verify()
    final_data = data
    with Image.open(io.BytesIO(data)) as im:
        if 'A' in im.getbands() or 'transparency' in im.info:
            rgba = im.convert('RGBA')
            rgb = Image.alpha_composite(Image.new('RGBA', rgba.size, 'white'), rgba).convert('RGB')
        else:
            rgb = im.convert('RGB')
        if fmt == 'AVIF':
            buf = io.BytesIO()
            rgb.save(buf, 'JPEG', quality=88)
            final_data, suffix = buf.getvalue(), '.jpg'
        thumb = rgb.copy()
        thumb.thumbnail((128, 128))
        if sum(ImageStat.Stat(thumb).stddev) / 3.0 < 10.0:
            raise ValueError('low_variance')
        psig = perceptual_signature(thumb)
    return final_data, suffix, w, h, hashlib.sha256(final_data).hexdigest(), psig


def _index_path(root: Path, lane: str) -> Path:
    return root / lane / 'index.json'


def load_lane_index(root: Path, lane: str) -> dict:
    lane = resolve_lane(lane)
    path = _index_path(root, lane)
    if not path.is_file():
        return {'lane': lane, 'updated_at': 0.0, 'items': []}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'lane': lane, 'updated_at': 0.0, 'items': []}
    if not isinstance(data, dict) or not isinstance(data.get('items'), list):
        return {'lane': lane, 'updated_at': 0.0, 'items': []}
    lane_dir = root / lane
    valid = []
    seen = set()
    for row in data['items']:
        if not isinstance(row, dict):
            continue
        sha = row.get('sha256')
        fname = row.get('filename')
        if not isinstance(sha, str) or not isinstance(fname, str) or sha in seen:
            continue
        if (lane_dir / fname).is_file():
            valid.append(row)
            seen.add(sha)
    return {'lane': lane, 'updated_at': float(data.get('updated_at') or 0.0), 'items': valid}


def _write_lane_index(root: Path, lane: str, payload: dict) -> None:
    lane_dir = root / lane
    lane_dir.mkdir(parents=True, exist_ok=True)
    tmp = lane_dir / f'.index-{os.getpid()}-{threading.get_ident()}.tmp'
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, _index_path(root, lane))


def _render_vet_sheet(lane_dir: Path, rows: list[dict], out_path: Path) -> None:
    cols, cw, ch, pad = 4, 300, 200, 12
    n_rows = max(1, (len(rows) + cols - 1) // cols)
    canvas = Image.new('RGB', (pad + cols * (cw + pad), pad + n_rows * (ch + 26 + pad)), (242, 242, 240))
    draw = ImageDraw.Draw(canvas)
    for idx, row in enumerate(rows):
        r, c = divmod(idx, cols)
        x = pad + c * (cw + pad)
        y = pad + r * (ch + 26 + pad)
        draw.rectangle((x - 1, y - 1, x + cw + 1, y + ch + 23), fill=(255, 255, 255), outline=(210, 210, 210))
        fpath = lane_dir / row['filename']
        try:
            with Image.open(fpath) as im:
                rgb = im.convert('RGB')
                thumb = ImageOps.contain(rgb, (cw - 6, ch - 6), Image.LANCZOS)
            canvas.paste(thumb, (x + (cw - thumb.width) // 2, y + (ch - thumb.height) // 2))
        except Exception:
            pass
        draw.rectangle((x + 4, y + 4, x + 46, y + 24), fill=(20, 20, 24))
        draw.text((x + 10, y + 8), f'#{idx + 1:02d}', fill=(255, 255, 255))
        draw.text((x + 6, y + ch + 6), f"#{idx + 1:02d} {row.get('site', '')}"[:38], fill=(40, 42, 46))
    canvas.save(out_path, 'JPEG', quality=82)


def vet_lane(
    lane: str,
    *,
    cfg: dict | None = None,
    cache_dir: Path | None = None,
    asker=None,
    slot: str = 'image_qa',
    retag_untagged: bool = False,
) -> dict:
    """One-time VLM visual quality gate: drops junk/ads AND tags kept images with role + polarity."""
    lane = resolve_lane(lane)
    if lane not in LANES:
        raise ValueError(f'Unknown explore lane: {lane}')
    if asker is None and (not cfg or not claude_vision.available(cfg, slot)):
        return {'lane': lane, 'vetted': 0, 'dropped': 0, 'skipped': True}

    root = Path(cache_dir) if cache_dir is not None else cache_root(cfg)
    lane_dir = root / lane
    index = load_lane_index(root, lane)
    items = list(index['items'])
    target_positions = [
        i for i, row in enumerate(items)
        if (not row.get('vetted')) or (retag_untagged and not row.get('role'))
    ]
    if not target_positions:
        return {'lane': lane, 'vetted': 0, 'dropped': 0, 'total': len(items)}

    dropped_shas: set[str] = set()
    tags_by_sha: dict[str, dict] = {}
    drop_log: list[dict] = []
    lane_label = LANES[lane]['label']
    for offset in range(0, len(target_positions), 20):
        batch_pos = target_positions[offset:offset + 20]
        batch_rows = [items[p] for p in batch_pos]
        sheet_path = lane_dir / f'.vet-{os.getpid()}-{offset}.jpg'
        try:
            _render_vet_sheet(lane_dir, batch_rows, sheet_path)
            prompt = (
                f'You are a strict Art Director curating a high-craft PPT design reference vault for lane "{lane}" ({lane_label}).\n'
                f'Inspect tiles #01 through #{len(batch_rows):02d} in the attached contact sheet. Partition EVERY tile into either `drop` or `keep`:\n'
                'Put into `drop` ANY tile that matches ANY of these:\n'
                '1. Cheap template-marketplace promo ad (Envato/GraphicRiver/Designspace banners with software icon rows like Ps/Ai/Id/Ppt/Canva/Keynote, "300 DPI", "Print Ready", "Free Font", "Turnkey Template", "Forecast Series" promo banner).\n'
                '2. Site mascot/cartoon/sticker, single isolated logo/icon on blank background, unreadable paper-corner close-up, or web directory thumbnail wall.\n'
                '3. SaaS admin/CRUD dashboard UI or generic corporate website hero when this lane needs presentation slides, brand books, annual reports, diagrams, or editorial spreads.\n'
                '4. Clearly off-domain or clashing tone for this specific lane (e.g. loud gym/neon salon in editorial_brand, baroque/gothic ornate architecture in architecture_minimal, pop-culture trivia or 3D glass ribbon covers with zero charts in finance_consulting/data_storytelling).\n'
                '5. Visual near-duplicate or different zoom/crop of the SAME deck/project already kept in this sheet (keep the sharpest 1, drop the extra).\n'
                'Put EVERY remaining high-craft tile into `keep` with its exact `role` and `polarity`:\n'
                '- `role`: `cover` (hero/cover/poster), `layout_spread` (multi-element slide/editorial/brand-book/report spread), `data_chart` (charts/tables/infographics), `diagram` (technical/scientific/mechanism schematic), or `mood_photo` (pure architectural/editorial photography & material mood).\n'
                '- `polarity`: `light` (predominantly light/white/cream ground), `dark` (predominantly dark/obsidian/navy ground), or `neutral` (full-bleed photo or split 50/50).\n'
                'Return ONLY JSON matching the schema.'
            )
            if asker is not None:
                reply = asker(prompt, [sheet_path], _VET_SCHEMA)
            else:
                reply = claude_vision.ask(cfg, prompt, [sheet_path], schema=_VET_SCHEMA, timeout=120, slot=slot, stage='explore_vet')
            structured = reply.get('structured', reply) if isinstance(reply, dict) else {}
            for entry in structured.get('drop') or []:
                idx = entry.get('index') if isinstance(entry, dict) else None
                if type(idx) is int and 1 <= idx <= len(batch_rows):
                    row = batch_rows[idx - 1]
                    dropped_shas.add(row['sha256'])
                    drop_log.append({'file': row['filename'], 'site': row.get('site'), 'reason': str(entry.get('reason', ''))[:140]})
            for entry in structured.get('keep') or []:
                idx = entry.get('index') if isinstance(entry, dict) else None
                role = entry.get('role') if isinstance(entry, dict) else None
                pol = entry.get('polarity') if isinstance(entry, dict) else None
                if type(idx) is int and 1 <= idx <= len(batch_rows):
                    sha = batch_rows[idx - 1]['sha256']
                    if sha not in dropped_shas:
                        tags_by_sha[sha] = {
                            'role': role if role in VALID_ROLES else 'layout_spread',
                            'polarity': pol if pol in VALID_POLARITIES else 'neutral',
                        }
        except Exception as exc:
            return {'lane': lane, 'vetted': 0, 'dropped': 0, 'error': str(exc)[:200], 'total': len(items)}
        finally:
            try:
                sheet_path.unlink(missing_ok=True)
            except OSError:
                pass

    kept_items = []
    for row in items:
        if row['sha256'] in dropped_shas:
            try:
                (lane_dir / row['filename']).unlink(missing_ok=True)
            except OSError:
                pass
        else:
            row['vetted'] = True
            if row['sha256'] in tags_by_sha:
                row.update(tags_by_sha[row['sha256']])
            kept_items.append(row)
    _write_lane_index(root, lane, {'lane': lane, 'updated_at': round(time.time(), 1), 'items': kept_items})
    return {'lane': lane, 'vetted': len(target_positions), 'dropped': len(dropped_shas),
            'tagged': len(tags_by_sha), 'total': len(kept_items), 'drop_log': drop_log}


def harvest_lane(
    lane: str,
    *,
    cfg: dict | None = None,
    cache_dir: Path | None = None,
    headless: bool | None = None,
    max_sources: int = MAX_SOURCES_PER_HARVEST,
    max_per_source: int = MAX_IMAGES_PER_SOURCE,
    browser=None,
    downloader=None,
    urls_override: list[str] | tuple[str, ...] | None = None,
    vet: bool = True,
) -> dict:
    """Harvest verified high-craft images from topic-pure Explore/Search URLs into cache."""
    lane = resolve_lane(lane)
    if lane not in LANES:
        raise ValueError(f'Unknown explore lane: {lane}. Expected one of: {", ".join(LANES)}')
    if headless is None:
        headless = ((cfg or {}).get('browser_research') or {}).get('headless', True) is not False
    root = Path(cache_dir) if cache_dir is not None else cache_root(cfg)
    lane_dir = root / lane
    lane_dir.mkdir(parents=True, exist_ok=True)
    allowed_sites = list(browser_sources.CURATED_HIGH_CRAFT_SITES)
    if cfg:
        for s in browser_sources.configured_sites(cfg):
            if s not in allowed_sites:
                allowed_sites.append(s)

    existing = load_lane_index(root, lane)
    items = list(existing['items'])
    seen_hashes = {row['sha256'] for row in items}
    seen_srcs = {row.get('source_url') for row in items if row.get('source_url')}
    seen_sigs = [row['psig'] for row in items if isinstance(row.get('psig'), dict)]
    project_counts: dict[str, int] = {}
    for row in items:
        pk = row.get('project_key') or _project_key(row.get('page_url', ''), row.get('title', ''))
        project_counts[pk] = project_counts.get(pk, 0) + 1

    urls = list(urls_override or LANES[lane]['urls'])[:max_sources]
    dl = downloader or cdp_browser._download_reference

    own_browser = browser is None
    active_browser = browser or cdp_browser.shared_browser(headless)
    added = 0
    source_stats = []
    try:
        for url in urls:
            if len(items) >= MAX_POOL_PER_LANE:
                break
            site_host = _host_label(url)
            if not cdp_browser.allowed(url, allowed_sites):
                source_stats.append({'url': url, 'site': site_host, 'status': 'disallowed', 'added': 0})
                continue
            try:
                page, _shot = active_browser.read(url, allowed_sites=allowed_sites)
            except Exception as exc:
                source_stats.append({'url': url, 'site': site_host, 'status': f'read_error:{type(exc).__name__}', 'added': 0})
                continue
            final_url = page.get('url') or url
            page_title = str(page.get('title') or '').strip()
            if _BLOCK_TITLE.search(page_title):
                source_stats.append({'url': final_url, 'site': site_host, 'status': 'blocked_title', 'added': 0})
                continue
            raw_images = page.get('images') or []
            saved_here = 0
            for img in raw_images:
                if saved_here >= max_per_source or len(items) >= MAX_POOL_PER_LANE:
                    break
                src = img.get('src') if isinstance(img, dict) else None
                alt = str((img.get('alt') if isinstance(img, dict) else '') or '').strip()
                pin = (img.get('pin') if isinstance(img, dict) else None) or final_url
                if not isinstance(src, str) or not src.startswith('https://') or not public_url(src):
                    continue
                if src in seen_srcs or _BAD_ALT.search(src + ' ' + alt):
                    continue
                pk = _project_key(pin, alt)
                if project_counts.get(pk, 0) >= MAX_IMAGES_PER_PROJECT:
                    continue
                try:
                    raw_data = dl(src)
                    data, suffix, w, h, sha, psig = _verify_image_bytes(raw_data)
                except Exception:
                    continue
                if sha in seen_hashes or any(is_near_duplicate(psig, s) for s in seen_sigs):
                    seen_srcs.add(src)
                    continue
                fname = f'{site_host.replace(".", "_")}-{sha[:12]}{suffix}'
                target = lane_dir / fname
                tmp = lane_dir / f'.{fname}.{os.getpid()}.tmp'
                tmp.write_bytes(data)
                os.replace(tmp, target)
                row = {
                    'sha256': sha,
                    'filename': fname,
                    'source_url': src,
                    'page_url': pin,
                    'site': site_host,
                    'query_url': url,
                    'project_key': pk,
                    'psig': psig,
                    'title': (alt or page_title or site_host)[:160],
                    'width': w,
                    'height': h,
                    'harvested_at': round(time.time(), 1),
                }
                items.append(row)
                seen_hashes.add(sha)
                seen_srcs.add(src)
                seen_sigs.append(psig)
                project_counts[pk] = project_counts.get(pk, 0) + 1
                saved_here += 1
                added += 1
            source_stats.append({'url': final_url, 'site': site_host, 'status': 'ok',
                                 'found_dom': len(raw_images), 'added': saved_here})
    finally:
        if own_browser:
            cdp_browser.release_shared_browser(headless, active_browser)

    if len(items) > MAX_POOL_PER_LANE:
        items = items[-MAX_POOL_PER_LANE:]
    payload = {'lane': lane, 'updated_at': round(time.time(), 1), 'items': items}
    _write_lane_index(root, lane, payload)
    vet_report = None
    if vet and cfg and claude_vision.available(cfg, 'image_qa'):
        if added > 0 or any(not r.get('vetted') or not r.get('role') for r in items):
            vet_report = vet_lane(lane, cfg=cfg, cache_dir=root, retag_untagged=True)
            items = load_lane_index(root, lane)['items']
    return {'lane': lane, 'added': added, 'total': len(items), 'sources': source_stats,
            **({'vet': vet_report} if vet_report else {})}


def _stratified_sample(items: list[dict], count: int, rng: random.Random) -> list[dict]:
    """Spread samples across distinct query URLs/sites and avoid repeating the same project."""
    by_bucket: dict[str, list[dict]] = {}
    for item in items:
        bucket_key = item.get('query_url') or item.get('site') or 'unknown'
        by_bucket.setdefault(bucket_key, []).append(item)
    keys = list(by_bucket)
    rng.shuffle(keys)
    for bucket in by_bucket.values():
        rng.shuffle(bucket)
    picked: list[dict] = []
    used_projects: set[str] = set()
    while len(picked) < count and keys:
        next_keys = []
        for k in keys:
            bucket = by_bucket[k]
            chosen = None
            while bucket:
                cand = bucket.pop()
                pk = cand.get('project_key') or cand.get('sha256')
                if pk not in used_projects or len(bucket) == 0:
                    chosen = cand
                    used_projects.add(pk)
                    break
            if chosen is not None and len(picked) < count:
                picked.append(chosen)
            if bucket:
                next_keys.append(k)
        keys = next_keys
    return picked


def _select_with_preferences(
    pool: list[dict],
    count: int,
    rng: random.Random,
    *,
    role: str | None = None,
    polarity: str | None = None,
) -> list[dict]:
    """Prefer items matching requested role/polarity, gracefully backfilling from the rest of pool."""
    want_role = role if role in VALID_ROLES else None
    want_pol = polarity if polarity in ('light', 'dark') else None
    if not want_role and not want_pol:
        return _stratified_sample(pool, count, rng)

    tiers: list[list[dict]] = [[], [], []]
    for item in pool:
        r_ok = (not want_role) or item.get('role') == want_role
        p_ok = (not want_pol) or item.get('polarity') in (want_pol, 'neutral')
        if r_ok and p_ok:
            tiers[0].append(item)
        elif r_ok or p_ok:
            tiers[1].append(item)
        else:
            tiers[2].append(item)

    picked: list[dict] = []
    picked_shas: set[str] = set()
    for tier in tiers:
        if len(picked) >= count:
            break
        remaining = [it for it in tier if it['sha256'] not in picked_shas]
        if not remaining:
            continue
        take = _stratified_sample(remaining, count - len(picked), rng)
        picked.extend(take)
        picked_shas.update(it['sha256'] for it in take)
    return picked


def sample_lane(
    lane: str,
    job_dir: Path,
    *,
    count: int = 5,
    role: str | None = None,
    polarity: str | None = None,
    cfg: dict | None = None,
    cache_dir: Path | None = None,
    used_hashes: set[str] | frozenset[str] = frozenset(),
    refresh: bool = False,
    allow_harvest: bool = True,
    headless: bool | None = None,
    browser=None,
    downloader=None,
    seed: int | None = None,
) -> dict:
    """Sample verified, tagged Explore references into ``job_dir/references/design-web/``."""
    lane = resolve_lane(lane)
    if lane not in LANES:
        raise ValueError(f'Unknown explore lane: {lane}. Expected one of: {", ".join(LANES)}')
    count = max(1, min(8, int(count)))
    root = Path(cache_dir) if cache_dir is not None else cache_root(cfg)
    lane_dir = root / lane
    harvested_now = False
    harvest_report = None

    with _lane_lock(root, lane):
        index = load_lane_index(root, lane)
        stale = (time.time() - index['updated_at']) > CACHE_TTL_SECONDS
        unseen = [row for row in index['items'] if row['sha256'] not in used_hashes]
        if allow_harvest and (refresh or len(unseen) < min(count, MIN_POOL_PER_LANE) or (stale and len(index['items']) < MIN_POOL_PER_LANE)):
            harvest_report = harvest_lane(
                lane,
                cfg=cfg,
                cache_dir=root,
                headless=headless,
                browser=browser,
                downloader=downloader,
            )
            harvested_now = True
            index = load_lane_index(root, lane)

    pool = [row for row in index['items'] if row['sha256'] not in used_hashes]
    if not pool:
        pool = list(index['items'])
    rng = random.Random(seed) if seed is not None else random.SystemRandom()
    picked = _select_with_preferences(pool, count, rng, role=role, polarity=polarity)

    job_path = Path(job_dir)
    saved = []
    short_lane = lane.split('_', 1)[0][:10]
    for row in picked:
        src_file = lane_dir / row['filename']
        if not src_file.is_file():
            continue
        data = src_file.read_bytes()
        suffix = src_file.suffix.lower() or '.jpg'
        rel = (Path('references') / 'design-web' / f'explore-{short_lane}-{row["sha256"][:10]}{suffix}').as_posix()
        with cdp_browser._IMAGE_SAVE_LOCK:
            publish(job_path, rel, data)
        tag_bits = '/'.join(bit for bit in (row.get('role'), row.get('polarity')) if bit)
        prefix = f"[{row.get('site', 'explore')}" + (f" · {tag_bits}" if tag_bits else '') + ']'
        saved.append({
            'file': rel,
            'title': f"{prefix} {row.get('title', '')}".strip(),
            'url': row.get('page_url') or row.get('source_url'),
            'source': row.get('source_url'),
            'site': row.get('site'),
            'role': row.get('role'),
            'polarity': row.get('polarity'),
            'width': row.get('width'),
            'height': row.get('height'),
        })

    return {
        'lane': lane,
        'lane_label': LANES[lane]['label'],
        'count': len(saved),
        'cache_size': len(index['items']),
        'harvested_now': harvested_now,
        'harvest_added': (harvest_report or {}).get('added', 0),
        'saved_images': saved,
    }


class ExploreTool:
    """Host tool exposing curated, role/polarity-tagged Explore sampling to per-slide art scouts."""

    def __init__(self, cfg, job, *, used_hashes=frozenset(), browse_lock=None, check=None, trajectory=None):
        self.cfg = cfg or {}
        self.job = Path(job)
        self.used_hashes = frozenset(used_hashes)
        self.browse_lock = browse_lock
        self.check = check
        self.trajectory = trajectory
        research = self.cfg.get('browser_research') or {}
        self.headless = research.get('headless', True) is not False

    def handle(self, params):
        args = (params or {}).get('arguments') or {}
        raw_lane = args.get('lane')
        lane = resolve_lane(raw_lane) if isinstance(raw_lane, str) else None
        if not isinstance(lane, str) or lane not in LANES:
            return {
                'success': False,
                'contentItems': [{'type': 'inputText', 'text': f'lane must be one of: {", ".join(LANES)}'}],
            }
        count = args.get('count', 5)
        if type(count) is not int or not 1 <= count <= 8:
            return {
                'success': False,
                'contentItems': [{'type': 'inputText', 'text': 'count must be an integer between 1 and 8'}],
            }
        role = args.get('role')
        if role is not None and role not in (*VALID_ROLES, 'any'):
            role = None
        polarity = args.get('polarity')
        if polarity is not None and polarity not in (*VALID_POLARITIES, 'any'):
            polarity = None
        refresh = bool(args.get('refresh', False))
        started = time.monotonic()
        try:
            root = cache_root(self.cfg)
            index = load_lane_index(root, lane)
            unseen = [row for row in index['items'] if row['sha256'] not in self.used_hashes]
            needs_harvest = refresh or len(unseen) < min(count, MIN_POOL_PER_LANE)
            if needs_harvest and self.browse_lock is not None:
                while not self.browse_lock.acquire(timeout=0.05):
                    if callable(self.check):
                        self.check()
                try:
                    result = sample_lane(
                        lane, self.job, count=count, role=role, polarity=polarity,
                        cfg=self.cfg, used_hashes=self.used_hashes,
                        refresh=refresh, allow_harvest=True, headless=self.headless,
                    )
                finally:
                    self.browse_lock.release()
            else:
                result = sample_lane(
                    lane, self.job, count=count, role=role, polarity=polarity,
                    cfg=self.cfg, used_hashes=self.used_hashes,
                    refresh=refresh, allow_harvest=needs_harvest, headless=self.headless,
                )
        except Exception as exc:
            return {'success': False, 'contentItems': [{'type': 'inputText', 'text': f'Explore pool failed: {exc}'}]}

        record(self.trajectory, 'emit', 'explore.sample', {
            'lane': lane, 'role': role, 'polarity': polarity,
            'count': result['count'], 'cache_size': result['cache_size'],
            'harvested_now': result['harvested_now'], 'seconds': round(time.monotonic() - started, 2),
        })
        return {
            'success': True,
            'contentItems': [{'type': 'inputText', 'text': json.dumps(result, ensure_ascii=False)}],
        }

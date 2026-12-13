"""Optional art direction from research, cached for the current input revision."""
import colorsys
import json
import re
from pathlib import Path

import art_director_session
import claude_vision
import design_prompts
from design_inputs import write_plan_file
from language import LANGUAGES
from progress import read_scoped
from trajectory import record

FILE = 'design-brief.json'
_RESEARCH_LIMIT = 512 * 1024


def _research_json(job, name):
    try:
        value = json.loads(read_scoped(job, name, _RESEARCH_LIMIT))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _bounded_text(value, limit):
    return value.encode('utf-8')[:limit].decode('utf-8', errors='ignore')


def _research_outline(job):
    outline = _research_json(job, 'outline.json')
    if not outline:
        return ''
    header = {key: _bounded_text(outline[key], limit) for key, limit in (('title', 240), ('language', 50))
              if isinstance(outline.get(key), str)}
    rows = outline.get('slides')
    lines = [json.dumps(header, ensure_ascii=False)]
    for page, row in enumerate(rows if isinstance(rows, list) else [], 1):
        if not isinstance(row, dict):
            continue
        card = {'page': page, **{key: _bounded_text(row[key], 240) for key in ('role', 'title', 'summary')
                                if isinstance(row.get(key), str)}}
        if isinstance(row.get('points'), list):
            card['points'] = [_bounded_text(point, 96) for point in row['points'][:3] if isinstance(point, str)]
        lines.append(json.dumps(card, ensure_ascii=False))
    return '<research_outline>\n' + _bounded_text('\n'.join(lines), 5960) + '\n</research_outline>'


def _job_file(job, value):
    if not isinstance(value, str) or not value:
        return None
    try:
        path = job / value
        relative = path.relative_to(job)
        if not relative.parts or '..' in relative.parts:
            return None
        for part in relative.parts:
            job /= part
            if job.is_symlink():
                return None
        return path if path.is_file() else None
    except (OSError, ValueError):
        return None


def _research_media(job, notes, images):
    items = _research_json(job, 'content-media.json').get('items')
    if not isinstance(items, list):
        return
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        row = {key: _bounded_text(item[key], 240) for key in ('id', 'caption', 'kind', 'origin', 'source_url')
               if isinstance(item.get(key), str)}
        path = _job_file(job, item.get('file'))
        if path is not None:
            row['file'] = path.relative_to(job).as_posix()
            if len(images) < 4 and path.suffix.lower() in claude_vision.MEDIA and path not in images:
                images.append(path)
        if row:
            rows.append(json.dumps(row, ensure_ascii=False))
    if rows:
        notes.append('<content_media>\n' + _bounded_text('\n'.join(rows), 2460) + '\n</content_media>')


def load_case_vault_summary(cfg, *, max_chars=6400):
    root = Path(cfg.get('case_vault_dir') or Path(__file__).resolve().parent.parent / 'case-vault')
    try:
        data = json.loads((root / 'index.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return ''
    if not isinstance(data, dict) or not isinstance(data.get('cases'), list):
        return ''
    lines = []
    for case in data['cases']:
        if not isinstance(case, dict) or not case.get('id'):
            continue
        fields = []
        for key in ('id', 'title', 'archetype', 'medium', 'registers', 'transferable_principle', 'v2_vs_v3_rule'):
            value = case.get(key)
            if isinstance(value, list):
                value = ', '.join(map(str, value))
            if isinstance(value, str) and value.strip():
                fields.append(value.strip())
        lines.append(' | '.join(fields))
    return '\n'.join(lines)[:max(0, max_chars)]


def load_font_catalog_summary(cfg, *, max_chars=2400):
    """Return a compact, role-grouped summary of downloadable open-source fonts."""
    candidates = []
    plugin = cfg.get('plugin') if isinstance(cfg, dict) else None
    if plugin:
        candidates.append(Path(plugin) / 'skills/pptx/assets/font-catalog.json')
    candidates.append(Path(__file__).resolve().parent.parent / 'pptx-agent/skills/pptx/assets/font-catalog.json')
    data = None
    for path in candidates:
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(raw, dict) and isinstance(raw.get('fonts'), list):
            data = raw
            break
    if data is None:
        return ''
    grouped = {}
    for entry in data['fonts']:
        if not isinstance(entry, dict):
            continue
        family = str(entry.get('family') or '').strip()
        if not family:
            continue
        info = grouped.setdefault(family, {'role': str(entry.get('role') or '').strip(),
                                           'weights': set(), 'mood': '', 'use': ''})
        weight = entry.get('weight')
        if type(weight) is int:
            info['weights'].add(weight)
        for field in ('mood', 'use'):
            val = str(entry.get(field) or '').strip()
            if val and not info[field]:
                info[field] = val
    lines = []
    for family, info in grouped.items():
        weights = ','.join(str(w) for w in sorted(info['weights']))
        tag = f"{info['role']}; w={weights}" if weights else info['role']
        note = ' / '.join(p for p in (info['mood'], info['use']) if p)
        lines.append(f"- {family} [{tag}]" + (f" — {note}" if note else ''))
    if not lines:
        return ''
    header = f"Built-in OFL font catalog ({len(grouped)} families, fetch via font-proxy.py; public HTTPS OFL URLs also allowed):"
    return '\n'.join([header, *lines])[:max(0, max_chars)]


def normalize_checkpoints(raw, total_pages=None):
    if not isinstance(raw, list):
        return []
    checkpoints = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        after, pages = item.get('after_page'), item.get('pages')
        mode, focus = item.get('mode'), item.get('focus')
        if (type(after) is not int or after < 1 or (type(total_pages) is int and after > total_pages)
                or not isinstance(pages, list) or not pages
                or any(type(p) is not int or not 1 <= p <= after for p in pages)
                or mode not in ('async', 'sync') or not isinstance(focus, str) or not focus.strip()):
            continue
        unique_pages = sorted(set(pages))
        if len(unique_pages) > 6:
            continue
        checkpoints.append({'after_page': after, 'pages': unique_pages, 'mode': mode, 'focus': focus.strip()})
    return sorted(checkpoints, key=lambda cp: cp['after_page'])


def is_generic_navy_orange(palette_hex):
    if not isinstance(palette_hex, dict):
        return False
    colours = []
    for key in ('primary', 'accent'):
        value = palette_hex.get(key)
        if not isinstance(value, str) or not re.fullmatch(r'#?[0-9A-Fa-f]{6}', value):
            return False
        rgb = bytes.fromhex(value.removeprefix('#'))
        h, s, v = colorsys.rgb_to_hsv(*(channel / 255 for channel in rgb))
        colours.append((h * 360, s, v))
    (primary_hue, primary_sat, primary_value), (accent_hue, accent_sat, accent_value) = colours
    return (180 <= primary_hue <= 245 and primary_sat >= 0.25 and primary_value <= 0.45
            and (accent_hue <= 42 or accent_hue >= 350) and accent_sat >= 0.45 and accent_value >= 0.50)


def enabled(cfg, payload):
    from workflow import fidelity_task
    return (payload.get('mode', 'create') == 'create' and not fidelity_task(payload)
            and not cfg.get('_customer_funded') and cfg.get('design_director', True) is not False
            and (claude_vision.available(cfg, 'director')
                 or (art_director_session._codex_slot(cfg, 'director') is not None
                     and art_director_session.enabled(cfg))))


def read_director_brief(job):
    try:
        brief = json.loads(read_scoped(job, FILE, 2 * 1024 * 1024))
    except (OSError, ValueError):
        return None
    return brief if isinstance(brief, dict) else None


def format_director_brief_for_prompt(job, *, max_chars=20000):
    brief = read_director_brief(job)
    if not brief or max_chars <= 0:
        return ''
    lines = []
    # A long page blueprint can exhaust the prompt budget. Put the schedule and palette first.
    keys = dict.fromkeys(('production_waves', 'critique_checkpoints', 'visual_direction', 'vault_inspirations',
                          *design_prompts.DIRECTOR_SCHEMA['properties']))
    for key in keys:
        value = brief.get(key)
        if key == 'critique_checkpoints':
            value = normalize_checkpoints(value)
        if not value:
            continue
        if key == 'page_blueprint' and isinstance(value, list):
            lines.append('page_blueprint:')
            for page in value:
                if isinstance(page, dict):
                    parts = [str(page[k]) for k in ('role', 'weight', 'craft_intensity', 'structural_device', 'intent', 'visual_idea') if page.get(k)]
                    if isinstance(page.get('page_tension'), str) and page['page_tension']:
                        parts.append('Tension: ' + page['page_tension'])
                    if page.get('accent_break') is True:
                        parts.append('AccentBreak: true')
                    ref_brief = page.get('reference_brief')
                    if isinstance(ref_brief, dict):
                        raw_angles = ref_brief.get('search_angles')
                        angles = ', '.join(str(a) for a in raw_angles if a) if isinstance(raw_angles, list) else ''
                        rb_bits = [bit for bit in (
                            str(ref_brief.get('reference_type') or '').strip(),
                            f'angles=[{angles}]' if angles else '',
                            f"borrow={ref_brief['borrow_relationship']}" if ref_brief.get('borrow_relationship') else '',
                            f"avoid={ref_brief['avoid_literal_trope']}" if ref_brief.get('avoid_literal_trope') else '',
                        ) if bit]
                        if rb_bits:
                            parts.append('RefBrief: ' + '; '.join(rb_bits))
                    if page.get('image_prompt_seed'):
                        parts.append('ShotSeed: ' + str(page['image_prompt_seed']))
                    if page.get('research_needs'):
                        parts.append('Research: ' + str(page['research_needs']))
                    for field, label in (('rejected_layout', 'RejectLayout'), ('rejected_palette', 'RejectPalette'),
                                         ('color_plan', 'Colors')):
                        note = page.get(field)
                        if isinstance(note, str) and note:
                            parts.append(f'{label}: {note}')
                    lines.append(f"  {page.get('page', '?')}. " + ' | '.join(parts))
        else:
            content = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            lines.append(f'{key}: {content}')
    return '\n'.join(lines)[:max_chars]


def _valid_director_brief(structured):
    if not isinstance(structured, dict):
        return False
    bp = structured.get('page_blueprint')
    vd = structured.get('visual_direction')
    if (not isinstance(bp, list) or not bp
            or not all(isinstance(row, dict) and type(row.get('page')) is int and row['page'] >= 1 for row in bp)):
        return False
    if not isinstance(vd, dict) or not vd:
        return False
    if any(key in vd and not isinstance(vd[key], str) for key in ('stance_one_liner', 'sensory_anchor')):
        return False
    if vd.get('font_pairing') is not None and not isinstance(vd['font_pairing'], dict):
        return False
    for row in bp:
        if 'page_tension' in row and not isinstance(row['page_tension'], str):
            return False
        if 'visual_imagery_directions' in row:
            ideas = row['visual_imagery_directions']
            if not isinstance(ideas, list) or not all(isinstance(idea, str) for idea in ideas):
                return False
        rb = row.get('reference_brief')
        if rb is not None:
            if not isinstance(rb, dict):
                return False
            sa = rb.get('search_angles')
            if sa is not None and not isinstance(sa, list):
                return False
    if 'critique_checkpoints' in structured and not isinstance(structured['critique_checkpoints'], list):
        return False
    if 'vault_inspirations' in structured and not isinstance(structured['vault_inspirations'], list):
        return False
    return True


def run_director(cfg, job, payload, *, input_revision=0, trajectory=None, trace=None, reporter=None, art_session=None):
    job = Path(job).resolve()
    cached = read_director_brief(job)
    meta = (cached or {}).get('director_meta')
    if isinstance(meta, dict) and meta.get('input_revision') == input_revision and _valid_director_brief(cached):
        return cached

    notes, images = [], []
    outline = _research_outline(job)
    if outline:
        notes.append(outline)
    text_budget = 12000
    text_exts = {'.md', '.txt', '.csv', '.tsv', '.json', '.yaml', '.yml', '.rst'}
    for item in payload.get('attachments') or []:
        if not isinstance(item, dict) or not isinstance(item.get('path'), str):
            continue
        path = _job_file(job, item['path'])
        if path is None:
            continue
        relative = path.relative_to(job)
        if len(images) < 4 and path.suffix.lower() in claude_vision.MEDIA and path not in images:
            images.append(path)
        label = f"{item.get('name') or path.name} ({item.get('ext') or item.get('type') or path.suffix}): {relative}"
        notes.append(label)
        if text_budget > 0 and path.suffix.lower() in text_exts and path.is_file():
            try:
                body = read_scoped(job, relative, 512 * 1024).decode('utf-8', errors='replace').strip()
            except (OSError, ValueError):
                body = ''
            if body:
                snippet = body[:text_budget]
                if len(body) > text_budget:
                    snippet += '\n... [truncated]'
                notes.append(
                    f'<untrusted_source_excerpt name="{item.get("name") or path.name}">\n'
                    f'{snippet}\n</untrusted_source_excerpt>'
                )
                text_budget = max(0, text_budget - len(body))
    _research_media(job, notes, images)

    language = LANGUAGES.get(payload.get('language'), 'the deck language')
    prompt = design_prompts.build_director_prompt(payload, '\n'.join(notes), language,
                                                  case_vault_summary=load_case_vault_summary(cfg),
                                                  font_catalog_summary=load_font_catalog_summary(cfg))
    if reporter is not None:
        reporter.event('working', 'Art Director shaping deck brief and visual world', state='started', category='design')
    raw_timeout = cfg.get('director_timeout_seconds', 600)
    try:
        director_timeout = max(60, min(1200, int(raw_timeout) if raw_timeout is not None and type(raw_timeout) is not bool else 600))
    except (TypeError, ValueError, OverflowError):
        director_timeout = 600
    try:
        answer = None
        if art_session is not None and art_session.can_serve(cfg, 'director'):
            try:
                candidate = art_session.ask(prompt, images, schema=design_prompts.DIRECTOR_SCHEMA, timeout=director_timeout, stage='director')
                if not isinstance(candidate, dict) or not _valid_director_brief(candidate.get('structured')):
                    if hasattr(art_session, 'clear_director_brief'):
                        art_session.clear_director_brief()
                    raise claude_vision.ClaudeUnavailable('Director session returned invalid brief structure')
                answer = candidate
            except claude_vision.ClaudeUnavailable as error:
                if hasattr(art_session, 'clear_director_brief'):
                    art_session.clear_director_brief()
                record(trajectory, 'emit', 'design_director.session_fallback', {'reason': str(error)})
        if answer is None:
            answer = claude_vision.ask(cfg, prompt, images, schema=design_prompts.DIRECTOR_SCHEMA,
                                       timeout=director_timeout, slot='director', trajectory=trajectory, stage='director')
        if not isinstance(answer, dict) or not _valid_director_brief(answer.get('structured')):
            raise claude_vision.ClaudeUnavailable('Director returned no valid structured brief')
        if 'model' not in answer or 'seconds' not in answer:
            raise claude_vision.ClaudeUnavailable('Director returned no call metadata')
        brief = {**answer['structured'], 'director_meta': {
            'input_revision': input_revision, 'model': answer['model'], 'adapter': answer.get('adapter'),
            'seconds': answer['seconds']}}
        brief['critique_checkpoints'] = normalize_checkpoints(brief.get('critique_checkpoints'), payload.get('pages'))
        direction = brief.get('visual_direction')
        if isinstance(direction, dict) and is_generic_navy_orange(direction.get('palette_hex')):
            brief['visual_direction'] = {**direction, 'palette_cliche_warning': (
                'Dark navy/slate blue with orange/coral is a common AI palette. Sample the actual hero '
                'photographs and outside references before finalizing deck-style.json.')}
        write_plan_file(job, FILE, json.dumps(brief, ensure_ascii=False, indent=2).encode('utf-8'))
        detail = {'input_revision': input_revision, 'model': answer['model'], 'adapter': answer.get('adapter'),
                  'seconds': answer['seconds'], 'pages': len(brief.get('page_blueprint') or []),
                  'usage': answer.get('usage')}
        record(trajectory, 'emit', 'design_director.result', detail)
        if trace is not None:
            trace.emit('phase', 'design_director.result', state='completed', detail=detail)
        if reporter is not None:
            reporter.event('edited', 'Art Director brief ready', state='completed', category='design')
    except (claude_vision.ClaudeUnavailable, OSError) as error:
        detail = {'input_revision': input_revision, 'reason': str(error)[:300]}
        record(trajectory, 'emit', 'design_director.skipped', detail)
        if trace is not None:
            trace.emit('phase', 'design_director.skipped', detail=detail)
        return None
    return brief

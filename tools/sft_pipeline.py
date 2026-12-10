"""Export immutable v2 trajectory evidence as multimodal SFT datasets."""
from __future__ import annotations

import base64
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import fcntl
import hashlib
import json
import math
import mimetypes
import os
from pathlib import Path
import random
import re
import shutil
import stat
import sys
import tempfile


ROLES = ('design_scout', 'slide_author', 'visual_critic', 'deck_orchestrator')
SIDECARS = {
    'art-director': 'design_scout',
    'external-review': 'visual_critic',
}
CRITICAL_GAPS = frozenset({
    'safe_text_unavailable', 'uncaptured_image_view', 'unverified_image',
    'unverified_legacy_tool_image', 'tool_result_not_captured', 'external_reply_unavailable',
    'external_result_missing', 'external_input_image_unavailable', 'input_image_bytes_unavailable',
})
LINK_EVENTS = {'wave.child', 'wave.parent', 'review.child', 'review.parent'}
SKIPS = ('skipped_status', 'skipped_gaps', 'skipped_over_max_tokens', 'skipped_openai_max_images',
         'skipped_review', 'skipped_turns', 'skipped_missing_v2', 'skipped_images', 'failed')
EPISODE_SCHEMA = 'pptx-sft-episode/v2'
ARCHIVE_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError)


def _json(value):
    return json.dumps(value, ensure_ascii=False)


def publish(path, value, *, jsonl=False, indent=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False, encoding='utf-8') as stream:
        staged = Path(stream.name)
        try:
            if jsonl:
                for row in value:
                    stream.write(_json(row) + '\n')
            else:
                json.dump(value, stream, ensure_ascii=False, indent=indent)
            stream.flush()
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)


def _sha256(path):
    with path.open('rb') as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
        return digest.hexdigest()


def _publish_image(source, target, sha):
    """Copy a verified image to an independent inode before publishing it."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / 'image'
        shutil.copyfile(source, staged, follow_symlinks=False)
        if staged.is_symlink() or _sha256(staged) != sha:
            raise ValueError(f'staged image SHA-256 mismatch for {source}')
        staged.chmod(0o644)
        os.replace(staged, target)


def _existing_image(target, sha):
    if not os.path.lexists(target):
        return None
    if target.is_symlink() or not target.is_file() or _sha256(target) != sha:
        raise ValueError(f'existing dataset image SHA-256 or file type mismatch for {target}')
    return target.stat()


def _image_data_url(source, sha):
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError(f'archive image SHA-256 mismatch for {source}')
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        mime = 'image/png'
    elif data.startswith(b'\xff\xd8\xff'):
        mime = 'image/jpeg'
    elif data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        mime = 'image/webp'
    elif data.startswith((b'GIF87a', b'GIF89a')):
        mime = 'image/gif'
    else:
        mime, _ = mimetypes.guess_type(source.name)
    if not mime or not mime.startswith('image/'):
        raise ValueError(f'cannot determine image MIME type for {source}')
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _checked_path(base, relative):
    path = Path(relative)
    if not path.parts or path.is_absolute() or '..' in path.parts:
        raise ValueError(f'invalid image or output path {relative}')
    current = base
    if current.is_symlink():
        raise ValueError(f'symlink in image or output path {current}')
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f'symlink in image or output path {current}')
    if not current.resolve().is_relative_to(base.resolve()):
        raise ValueError(f'path escapes {base}: {relative}')
    return current


class ImageStore:
    def __init__(self, out, embed_openai):
        self.out = out
        self.embed_openai = embed_openai
        self.images = {}
        self.urls = {}

    def prepare(self, run, images):
        prepared = []
        pending = {}
        for image in images:
            relative = image.get('path')
            sha = image.get('sha256')
            if not isinstance(relative, str) or not isinstance(sha, str) or not re.fullmatch('[a-f0-9]{64}', sha):
                raise ValueError('missing image path or invalid SHA-256')
            source = _checked_path(run, relative)
            if not source.is_file() or _sha256(source) != sha:
                raise ValueError(f'missing image or archive image SHA-256 mismatch: {source}')
            suffix = source.suffix.lower()
            if not re.fullmatch(r'\.[a-z0-9]{1,10}', suffix):
                suffix = '.img'
            path = self.images[sha][1] if sha in self.images else pending.setdefault(
                sha, f'img/{sha[:2]}/{sha}{suffix}')
            _checked_path(self.out, path)
            prepared.append((sha, source, path))
        return [path for _, _, path in prepared], prepared

    def commit(self, prepared):
        pending = {}
        urls = {}
        for sha, source, path in prepared:
            if sha in self.images or sha in pending:
                continue
            _existing_image(self.out / path, sha)
            if self.embed_openai:
                urls[path] = _image_data_url(source, sha)
            pending[sha] = (source, path)
        self.images.update(pending)
        self.urls.update(urls)

    def stage(self, directory):
        for sha, (source, path) in self.images.items():
            existing = _existing_image(_checked_path(self.out, path), sha)
            if existing is None or existing.st_nlink != 1 or stat.S_IMODE(existing.st_mode) != 0o644:
                _publish_image(source, directory / path, sha)


@dataclass
class Run:
    path: Path
    manifest: dict
    links: list = field(default_factory=list)
    review: dict | None = None
    parent: str | None = None
    wave_phase: str = ''
    review_role: str = ''

    @property
    def run_id(self):
        return self.path.name


def _load_object(path):
    if path.is_symlink():
        raise ValueError(f'symlink in archive: {path.name}')
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError(f'expected a JSON object in {path.name}')
    return value


def _directories(root):
    return sorted(path for path in root.iterdir() if not path.is_symlink() and path.is_dir())


def _is_run(path):
    return any(os.path.lexists(path / name) for name in
               ('manifest.json', 'episode-v2.json', 'episode.json', 'events.jsonl'))


def _task_roots(root):
    children = _directories(root)
    if any(_is_run(path) for path in children):
        return [root]
    return children


def _numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def _read_run(path):
    manifest_path = path / 'manifest.json'
    manifest = _load_object(manifest_path) if os.path.lexists(manifest_path) else {}
    run = Run(path, manifest, wave_phase=manifest.get('wave_phase') or '')
    for child in manifest.get('child_runs') or []:
        if not isinstance(child.get('run_id'), str):
            raise ValueError('invalid child run ID in manifest')
        kind = 'wave.child' if child.get('phase') or child.get('wave_phase') else 'review.child'
        run.links.append((kind, child))
    events = path / 'events.jsonl'
    if events.is_symlink():
        raise ValueError('symlink in archive: events.jsonl')
    if not events.exists():
        return run
    latest = None
    with events.open(encoding='utf-8') as stream:
        for position, line in enumerate(stream):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                # A live capture can have an incomplete final event.
                if not line.endswith('\n'):
                    break
                raise
            kind = event.get('kind')
            if kind in LINK_EVENTS:
                data = event['data']
                if not isinstance(data.get('run_id'), str):
                    raise ValueError(f'invalid run ID in {kind}')
                run.links.append((kind, data))
            elif kind == 'review.result':
                data = event['data']
                number = data.get('round')
                key = (number if _numeric(number) else 0, position)
                if latest is None or key > latest:
                    latest, run.review = key, data
    return run


def _link_family(runs):
    # Child receipts carry the parent directly. Fall back to the parent's event or manifest.
    for reverse in (True, False):
        for run in runs.values():
            for kind, data in run.links:
                if kind.endswith('.parent') != reverse:
                    continue
                other_id = data['run_id']
                if other_id == run.run_id or (not reverse and other_id not in runs):
                    continue
                parent_id, child = (other_id, run) if reverse else (run.run_id, runs[other_id])
                if child.parent is None:
                    child.parent = parent_id
                if child.parent != parent_id:
                    continue
                if kind.startswith('wave.'):
                    child.wave_phase = child.wave_phase or data.get('phase') or data.get('wave_phase') or ''
                elif not child.review_role:
                    child.review_role = data.get('role') or ''


def _family_review(run, runs):
    review = run.review
    seen = {run.run_id}
    while run.parent in runs and run.parent not in seen:
        run = runs[run.parent]
        seen.add(run.run_id)
        if run.review is not None:
            review = run.review
    return review


def _parts(turn):
    content = turn.get('content')
    if isinstance(content, str):
        return [{'type': 'text', 'text': content}]
    return content or []


def _page_number(task, role, phase, wave_phase):
    for name in (phase, wave_phase):
        match = re.search(r'(?:^|-)p(\d+)(?:-|$)', name)
        if match:
            return int(match[1])
    page = task.get('page_number')
    if type(page) is int and page > 0:
        return page
    return 1 if role == 'slide_author' and (task.get('constraints') or {}).get('pages') == 1 else None


def _quality(status, review, page, gaps):
    receipt = review or {}
    content = receipt.get('content') or {}
    visual = receipt.get('visual') or {}
    content_findings = content.get('findings') or []
    required_content = [f for f in content_findings if f.get('severity') == 'required']
    required_visual = [f for f in (visual.get('findings') or []) if f.get('severity') == 'required']
    required = required_content + required_visual
    pages = sorted({p for f in required for p in (f.get('pages') or []) if type(p) is int})
    assessed = isinstance(content.get('findings'), list) and isinstance(visual.get('findings'), list)
    page_assessed = assessed and all('pages_reviewed' not in part or page in (part['pages_reviewed'] or [])
                                     for part in (content, visual))
    assessment = visual.get('design_assessment') or {}
    readiness = assessment.get('readiness')
    readiness_blocked = readiness in ('needs_revision', 'fail', 'failed', 'blocked')
    readiness_unverified = readiness is not None and readiness not in ('ready', 'pass', 'passed') and not readiness_blocked
    presentation_ids = content.get('presentation_findings') or []
    by_id = {finding.get('id'): finding for finding in content_findings}
    # Runner receipts nominate content findings by ID. Unresolved nominations and
    # findings without explicit pages apply to the entire deck.
    presentation = [by_id.get(ident, {}) if isinstance(ident, str) else {} for ident in presentation_ids]
    deck_blocked = bool(required or presentation_ids or readiness_blocked)
    page_blocked = readiness_blocked
    if page is not None:
        for finding in required + presentation:
            scoped = finding.get('pages') or []
            if not scoped or any(type(p) is not int or p <= 0 for p in scoped) or page in scoped:
                page_blocked = True
                break
    scores = [entry.get('score') for entry in (assessment.get('visual_craft') or {}).values()
              if isinstance(entry, dict) and _numeric(entry.get('score'))]
    return {
        'status': status,
        'review_rounds': receipt.get('round') or 0,
        'required_content': len(required_content),
        'required_visual': len(required_visual),
        'readiness': readiness,
        'generated_look': assessment.get('generated_look'),
        'craft_mean_score': round(sum(scores) / len(scores), 2) if scores else None,
        'pages_with_required': pages,
        'deck_clean': False if deck_blocked else None if readiness_unverified else True if assessed else None,
        'page_number': page,
        'page_clean': (False if page_blocked else None if readiness_unverified else True if page_assessed else None) if page is not None else None,
        'critical_gaps': sorted(gaps & CRITICAL_GAPS),
        'non_critical_gaps': sorted(gaps - CRITICAL_GAPS),
    }


def _gap_codes(episode, turns):
    all_turns = episode['turns']
    # Unscoped gaps apply to the entire run. Scope identified gaps only when their
    # receipt matches a turn in the full episode.
    selectors = {
        'phase_id': ('phase_id',), 'event_seq': ('event_seq', 'input_event_seq'),
        'call_id': ('call_id',), 'request_id': ('request_id',),
    }
    codes = {turn.get('gap') for turn in turns}
    codes.update(p.get('gap') for turn in turns for p in _parts(turn) if p.get('type') == 'gap')
    for gap in episode['meta'].get('gaps', []):
        relevant = True
        for field, keys in selectors.items():
            value = gap.get(field)
            if value is None:
                continue
            if any(t.get(k) == value for t in all_turns for k in keys):
                relevant = any(t.get(k) == value for t in turns for k in keys)
                break
        if relevant:
            codes.add(gap.get('code'))
    return {code for code in codes if isinstance(code, str) and code}


def _episode(path):
    doc = _load_object(path)
    if doc.get('schema') != EPISODE_SCHEMA:
        raise ValueError(f'unsupported episode schema in {path.name}')
    return doc


def _groups(run, episode):
    turns = episode['turns']
    phases = defaultdict(list)
    for turn in turns:
        phase = turn.get('phase') or run.wave_phase or 'unknown'
        phases[turn.get('phase_id'), phase].append(turn)
    if not turns:
        yield 'deck_orchestrator', run.wave_phase or 'unknown', None, []
        return
    names = {phase for _, phase in phases}
    if run.wave_phase.startswith('scout-') or names <= {'scout_spec', 'image_qa'}:
        return
    visual_only = all((t.get('phase') or '').startswith('visual-')
                      or (t.get('source') or '').startswith('external_turn.') for t in turns)
    single_page = (episode['task'].get('constraints') or {}).get('pages') == 1
    first_id, first_phase = next(iter(phases))
    phase = run.wave_phase or first_phase
    phase_id = first_id if len(phases) == 1 else None
    if run.review_role == 'visual' or visual_only:
        yield 'visual_critic', phase, phase_id, turns
    elif len(phases) > 1:
        for (phase_id, phase), phase_turns in phases.items():
            authoring = phase.startswith('slide-') or (single_page and phase == 'author')
            yield ('slide_author' if authoring else 'deck_orchestrator'), phase, phase_id, phase_turns
    else:
        content_run = (run.review_role == 'content' or run.wave_phase.startswith('enrich-')
                       or first_phase.startswith(('enrich-', 'content-')))
        authoring = (run.wave_phase.startswith('slide-') or first_phase.startswith('slide-')
                     or (single_page and not content_run))
        yield ('slide_author' if authoring else 'deck_orchestrator'), phase, phase_id, turns


def _cap(text, limit, marker='\n[truncated]\n'):
    if len(text) <= limit:
        return text
    if limit <= len(marker):
        return marker.strip()[:limit]
    head = (limit - len(marker) + 1) // 2
    tail = limit - len(marker) - head
    return text[:head] + marker + (text[-tail:] if tail else '')


def _paired(action, result):
    return result.get('role') == 'tool' and action.get('call_id') == result.get('call_id')


def _read_pair(turns, i):
    if i + 1 >= len(turns):
        return False
    action, result = turns[i:i + 2]
    call = action.get('tool_call') or {}
    args = call.get('args')
    return (action['role'] == 'assistant' and call.get('name') == 'read'
            and isinstance(args, dict) and set(args) == {'command'} and isinstance(args['command'], str)
            and not _parts(action) and _paired(action, result) and not result.get('gap')
            and result.get('source') != 'image_view'
            and all(p['type'] == 'text' for p in _parts(result)))


def _collapse_reads(turns):
    i = 0
    while i < len(turns):
        if not _read_pair(turns, i):
            yield turns[i], False
            i += 1
            continue
        action = turns[i]
        results, commands = [], []
        while (_read_pair(turns, i) and turns[i].get('trainable') == action.get('trainable')
               and turns[i].get('phase_id') == action.get('phase_id')):
            step, result = turns[i:i + 2]
            commands.append(step['tool_call']['args']['command'])
            results.append(result)
            i += 2
        yield {**action, 'tool_call': {'name': 'read', 'args': {'commands': commands}}}, False
        exits = [str(r['exit_code']) for r in results if r.get('exit_code') is not None]
        heading = f'{len(commands)} read command(s)' + (f'; exit codes: {", ".join(exits)}' if exits else '')
        # Share the excerpt budget so that short reads later in the group remain visible.
        budget = max(0, 599 - len(heading)) // len(results)
        excerpts = [_cap('\n'.join(p['text'] for p in _parts(r)), max(0, budget - 1))
                    for r in results]
        summary = _cap('\n'.join([heading, *(s for s in excerpts if s)]), 600)
        yield {**results[0], 'content': summary}, True


def _clean_turns(turns, role, max_tool_chars):
    if len(turns) > 1 and turns[0]['role'] == 'system' and turns[1]['role'] == 'user':
        prompt = turns[0].get('content')
        if isinstance(prompt, str) and prompt.strip():
            user = turns[1]
            parts = [p for p in _parts(user) if not (
                p['type'] == 'text' and p['text'].strip() == prompt.strip())]
            turns = [turns[0], {**user, 'content': parts}, *turns[2:]]
    steps = (_collapse_reads(turns) if role in ('slide_author', 'deck_orchestrator')
             else ((turn, False) for turn in turns))
    for turn, is_read_summary in steps:
        if turn['role'] != 'tool' or is_read_summary:
            yield turn
            continue
        parts = _parts(turn)
        # Apply one character budget across every text part in the tool turn.
        text = ''.join(p['text'] for p in parts if p['type'] == 'text')
        if len(text) <= max_tool_chars:
            yield turn
            continue
        marker = '\n[truncated]\n'
        budget = max(0, max_tool_chars - len(marker))
        head = (budget + 1) // 2
        tail_start = len(text) - (budget - head)
        replacement = marker[:max_tool_chars]
        kept = []
        offset = 0
        for part in parts:
            if part['type'] != 'text':
                kept.append(part)
                continue
            end = offset + len(part['text'])
            value = text[offset:min(end, head)]
            if offset <= head < end:
                value += replacement
            value += text[max(offset, tail_start):end]
            if value:
                kept.append({'type': 'text', 'text': value})
            offset = end
        yield {**turn, 'content': kept}


def _reindex(turns, archived_images):
    cleaned, images = [], []
    ref_map = {}
    catalog = {image['ref']: image for image in archived_images}
    if len(catalog) != len(archived_images):
        raise ValueError('duplicate archive image refs')
    for turn in turns:
        parts = []
        for part in _parts(turn):
            if part['type'] == 'image':
                ref = part['ref']
                if ref not in catalog:
                    raise ValueError(f'unknown archive image ref {ref}')
                if ref not in ref_map:
                    ref_map[ref] = len(images)
                    images.append({**catalog[ref], 'ref': ref_map[ref]})
                part = {**part, 'ref': ref_map[ref]}
            parts.append(part)
        cleaned.append({**turn, 'content': parts})
    return cleaned, images


def _estimate(texts, image_count):
    cjk = non_cjk = 0
    for text in texts:
        wide = sum(ord(char) > 0x2E80 for char in text)
        cjk += wide
        non_cjk += len(text) - wide
    return int(cjk / 1.4 + non_cjk / 3.8) + image_count * 1000


def _tool_payload(call):
    return {'name': call['name'], 'arguments': call.get('args', {})}


def _text(part):
    if part['type'] == 'text':
        return part['text']
    if part['type'] == 'gap':
        return f"[capture gap: {part.get('gap', 'unknown')}]"
    raise ValueError(f"unknown content part type {part['type']}")


def _raw_tokens(turns):
    texts = []
    images = 0
    for turn in turns:
        if turn.get('tool_call'):
            texts.append(_json(_tool_payload(turn['tool_call'])))
        for part in _parts(turn):
            if part['type'] == 'image':
                images += 1
            else:
                texts.append(_text(part))
    return _estimate(texts, images)


def _openai(turns, paths):
    def message(turn):
        parts = [
            {'type': 'image_url', 'image_url': {'url': paths[p['ref']]}}
            if p['type'] == 'image' else {'type': 'text', 'text': _text(p)}
            for p in _parts(turn)
        ]
        return {'role': turn['role'], 'content': parts,
                'trainable': turn['role'] == 'assistant' and bool(turn.get('trainable'))}

    messages = []
    call_number = 0
    pending = None
    for i, turn in enumerate(turns):
        row = message(turn)
        if row['role'] == 'assistant' and (call := turn.get('tool_call')):
            call_number += 1
            call_id = f'call_{call_number}'
            payload = _tool_payload(call)
            payload['arguments'] = _json(payload['arguments'])
            row['tool_calls'] = [{'id': call_id, 'type': 'function', 'function': payload}]
            messages.append(row)
            if i + 1 < len(turns) and _paired(turn, turns[i + 1]):
                pending = call_id
            else:
                messages.append({'role': 'tool', 'content': [], 'trainable': False, 'tool_call_id': call_id})
            continue
        if row['role'] == 'tool':
            if pending is None:
                # Image views (and some older observations) have no recorded assistant call.
                call_number += 1
                pending = f'call_{call_number}'
                tool = 'image_view' if turn.get('source') == 'image_view' else 'archived_observation'
                messages.append({'role': 'assistant', 'content': [], 'trainable': False, 'tool_calls': [
                    {'id': pending, 'type': 'function', 'function': {'name': tool, 'arguments': '{}'}}]})
            row['tool_call_id'] = pending
            pending = None
            attachments = [part for part in row['content'] if part['type'] == 'image_url']
            if attachments:
                row['content'] = [part for part in row['content'] if part['type'] == 'text'] or [
                    {'type': 'text', 'text': '[image observation attached below]'}]
                messages.append(row)
                messages.append({'role': 'user', 'content': attachments, 'trainable': False})
                continue
        messages.append(row)
    return {'messages': messages}


def _sharegpt(turns, paths):
    tags = {'system': 'system', 'user': 'human', 'assistant': 'gpt', 'tool': 'observation'}
    inputs = {'human', 'observation'}
    conversations, images = [], []
    offset = 0

    def add(tag, value):
        nonlocal offset
        if tag == 'system' and not conversations:
            offset = 1
        else:
            if tag == 'system':
                tag = 'human'
            if len(conversations) > offset and conversations[-1]['from'] == tag and tag != 'function_call':
                previous = conversations[-1]
                previous['value'] = '\n'.join(v for v in (previous['value'], value) if v)
                return
            # ShareGPT accepts alternating input and output turns, with an optional initial system turn.
            if ((len(conversations) - offset) % 2 == 0) != (tag in inputs):
                pad = 'observation' if conversations and conversations[-1]['from'] == 'function_call' else 'human'
                conversations.append({'from': pad if tag not in inputs else 'gpt', 'value': ''})
        conversations.append({'from': tag, 'value': value})

    for turn in turns:
        parts = []
        for part in _parts(turn):
            if part['type'] == 'image':
                images.append(paths[part['ref']])
                parts.append('<image>')
            else:
                parts.append(_text(part).replace('<image>', '<image_tag>'))
        tag = tags[turn['role']]
        if (value := '\n'.join(parts)) or not turn.get('tool_call'):
            add(tag, value)
        if call := turn.get('tool_call'):
            add('function_call', _json(_tool_payload(call)).replace('<image>', r'\u003cimage>'))
    if (len(conversations) - offset) % 2:
        add('gpt', '')
    if sum(m['value'].count('<image>') for m in conversations) != len(images):
        raise ValueError('ShareGPT image placeholder count mismatch')
    return {'conversations': conversations, 'images': images}


def _output_tokens(formats):
    counts = []
    if 'openai' in formats:
        messages = formats['openai']['messages']
        parts = [p for message in messages for p in message['content']]
        texts = [p['text'] for p in parts if p['type'] == 'text']
        for message in messages:
            for tool in message.get('tool_calls', []):
                call = tool['function']
                texts.append(_json({'name': call['name'], 'arguments': json.loads(call['arguments'])}))
        counts.append(_estimate(texts, sum(p['type'] == 'image_url' for p in parts)))
    if 'llamafactory' in formats:
        share = formats['llamafactory']
        counts.append(_estimate((m['value'].replace('<image>', '') for m in share['conversations']),
                                len(share['images'])))
    return max(counts)


def _validation_tasks(task_ids, ratio, seed):
    ordered = sorted(set(task_ids))
    if len(ordered) < 2 or ratio == 0:
        return set()
    if ratio == 1:
        return set(ordered)
    random.Random(seed).shuffle(ordered)
    count = min(len(ordered) - 1, max(1, round(len(ordered) * ratio)))
    return set(ordered[:count])


def _token_stats(values):
    if not values:
        return {'p50': 0, 'p90': 0, 'max': 0}
    values = sorted(values)
    return {'p50': values[math.ceil(len(values) * 0.5) - 1],
            'p90': values[math.ceil(len(values) * 0.9) - 1], 'max': values[-1]}


def _candidate(run, task_id, episode, group, review, args, images, formats):
    role, phase, phase_id, raw = group
    source = episode['meta']['source']
    status = run.manifest.get('status') or source.get('status')
    if args.status and status != args.status:
        return 'skipped_status', None
    page = _page_number(episode['task'], role, phase, run.wave_phase)
    quality = _quality(status, review, page, _gap_codes(episode, raw))
    if quality['critical_gaps'] and not args.include_gapped:
        return 'skipped_gaps', None
    if args.require_review_pass and not quality['page_clean' if page is not None else 'deck_clean']:
        return 'skipped_review', None
    clean = list(_clean_turns(raw, role, args.max_tool_chars))
    if not clean or sum(t['role'] == 'assistant' and bool(t.get('trainable')) for t in clean) < args.min_trainable_turns:
        return 'skipped_turns', None
    turns, catalog = _reindex(clean, episode['images'])
    if args.require_images and not catalog:
        return 'skipped_images', None
    paths, prepared = images.prepare(run.path, catalog)
    output = {}
    openai_skipped_images = False
    if 'openai' in formats:
        oa_doc = _openai(turns, paths)
        oa_img_count = sum(1 for m in oa_doc['messages'] for p in m['content'] if p['type'] == 'image_url')
        oa_cap = getattr(args, 'openai_max_images', 0) or 0
        if oa_cap and oa_img_count > oa_cap:
            openai_skipped_images = True
        else:
            output['openai'] = oa_doc
    if 'llamafactory' in formats:
        output['llamafactory'] = _sharegpt(turns, paths)
    if not output:
        return 'skipped_openai_max_images', None
    tokens = _output_tokens(output)
    if args.max_tokens and tokens > args.max_tokens:
        return 'skipped_over_max_tokens', None
    metadata = {
        'task_id': task_id, 'run_id': run.run_id, 'parent_run_id': run.parent,
        'role': role, 'phase': phase, 'phase_id': phase_id, 'task': episode['task'],
        'model': next((t['model'] for t in raw if t.get('model')), source.get('model')),
        'quality': quality, 'tokens': tokens,
    }
    if 'session_id' in episode:
        metadata['session_id'] = episode['session_id']
    before = _raw_tokens(raw)
    images.commit(prepared)
    if images.embed_openai and 'openai' in output:
        for message in output['openai']['messages']:
            for part in message['content']:
                if part['type'] == 'image_url':
                    image = part['image_url']
                    image['url'] = images.urls[image['url']]
    return ('skipped_openai_max_images' if openai_skipped_images else None), (
        role, before, tokens, {fmt: {**metadata, **row} for fmt, row in output.items()})


def _write_outputs(out, samples, formats, validation):
    info = {}
    for fmt in formats:
        for split in ('train', 'val'):
            split_rows = [(bucket, rows[fmt]) for task_id, bucket, rows in samples
                          if fmt in rows and (task_id in validation) == (split == 'val')]
            for role in (None, *ROLES):
                name = f'{role}_{split}' if role else split
                filename = f'{fmt}/by_role/{name}.jsonl' if role else f'{fmt}/{name}.jsonl'
                rows = (row for bucket, row in split_rows if role is None or role == bucket)
                publish(out / filename, rows, jsonl=True)
                if fmt == 'llamafactory':
                    info[name] = {'file_name': filename, 'formatting': 'sharegpt',
                                  'columns': {'messages': 'conversations', 'images': 'images'},
                                  'tags': {'role_tag': 'from', 'content_tag': 'value', 'user_tag': 'human',
                                           'assistant_tag': 'gpt', 'system_tag': 'system',
                                           'function_tag': 'function_call', 'observation_tag': 'observation'}}
    if info:
        publish(out / 'dataset_info.json', info, indent=2)


def _publish_outputs(out, samples, formats, validation, store, report):
    out.mkdir(parents=True, exist_ok=True)
    directory_fd = os.open(out, os.O_RDONLY)
    try:
        # Stage images and every serialized file before replacing any prior output.
        fcntl.flock(directory_fd, fcntl.LOCK_EX)
        stale = [out / fmt / 'by_role' / f'{role}.jsonl' for fmt in ('openai', 'llamafactory') for role in ROLES]
        stale.append(out / 'llamafactory/dataset_info.json')
        for other_fmt in ('openai', 'llamafactory'):
            if other_fmt not in formats:
                stale.extend([out / other_fmt / 'train.jsonl', out / other_fmt / 'val.jsonl'])
                stale.extend(out / other_fmt / 'by_role' / f'{role}_{split}.jsonl'
                             for role in ROLES for split in ('train', 'val'))
        if 'llamafactory' not in formats:
            stale.append(out / 'dataset_info.json')
        for path in stale:
            if not path.is_symlink() and path.is_dir():
                raise ValueError(f'cannot remove an obsolete output that is a directory: {path}')
        with tempfile.TemporaryDirectory(prefix='.sft-', dir=out) as temporary:
            temp_root = Path(temporary)
            stage = temp_root / 'stage'
            backup = temp_root / 'backup'
            stage.mkdir()
            backup.mkdir()
            store.stage(stage)
            _write_outputs(stage, samples, formats, validation)
            publish(stage / 'report.json', report, indent=2)
            files = sorted((path.relative_to(stage) for path in stage.rglob('*') if path.is_file()),
                           key=lambda path: (path.name == 'report.json', path.parts[0] != 'img', path))
            targets = [_checked_path(out, path) for path in files]
            for target in targets:
                if target.exists() and not target.is_file():
                    raise ValueError(f'cannot replace an output that is not a file: {target}')
                target.parent.mkdir(parents=True, exist_ok=True)
            replaced = []
            try:
                for path, target in zip(files, targets):
                    had_backup = False
                    backup_path = backup / path
                    if target.exists():
                        backup_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(target, backup_path)
                        had_backup = True
                    os.replace(stage / path, target)
                    replaced.append((target, had_backup, backup_path))
            except BaseException:
                for target, had_backup, backup_path in reversed(replaced):
                    try:
                        if had_backup and backup_path.is_file():
                            os.replace(backup_path, target)
                        else:
                            target.unlink(missing_ok=True)
                    except OSError:
                        pass
                raise
        for path in stale:
            path.unlink(missing_ok=True)
    finally:
        os.close(directory_fd)


def export(root, out, args):
    formats = ('openai', 'llamafactory') if args.format == 'both' else (args.format,)
    if out.resolve().is_relative_to(root.resolve()):
        raise ValueError('v2 output directory must be outside the trajectory root')
    for fmt in formats:
        _checked_path(out, fmt)
        _checked_path(out, f'{fmt}/by_role')
    counts = Counter(dict.fromkeys(('runs', 'linked_runs', *SKIPS), 0))
    samples = []
    measurements = {role: ([], []) for role in ROLES}
    store = ImageStore(out, 'openai' in formats and args.openai_image_mode == 'data_url')

    def failed(path, error):
        counts['failed'] += 1
        print(f'{path}: {type(error).__name__}: {error}', file=sys.stderr)

    def collect(run, task_id, episode, groups, review):
        for group in groups:
            try:
                skip, result = _candidate(run, task_id, episode, group, review, args, store, formats)
            except ARCHIVE_ERRORS as error:
                failed(run.path, error)
                continue
            if skip:
                counts[skip] += 1
                if result is None:
                    continue
            role, before, after, rows = result
            measurements[role][0].append(before)
            measurements[role][1].append(after)
            samples.append((task_id, role, rows))

    for task_root in _task_roots(root):
        runs = {}
        for path in _directories(task_root):
            if not _is_run(path):
                continue
            counts['runs'] += 1
            has_episode = os.path.lexists(path / 'episode-v2.json')
            if not has_episode:
                counts['skipped_missing_v2'] += 1
            try:
                runs[path.name] = _read_run(path)
            except ARCHIVE_ERRORS as error:
                if has_episode:
                    failed(path, error)
        _link_family(runs)
        counts['linked_runs'] += sum(run.parent is not None for run in runs.values())
        for run in runs.values():
            path = run.path / 'episode-v2.json'
            if not os.path.lexists(path):
                continue
            if args.status and run.manifest.get('status') not in (None, args.status):
                counts['skipped_status'] += 1
                continue
            review = _family_review(run, runs)
            try:
                episode = _episode(path)
                collect(run, task_root.name, episode, _groups(run, episode), review)
            except ARCHIVE_ERRORS as error:
                failed(path, error)
            for name, role in SIDECARS.items():
                path = run.path / f'{name}-episodes.json'
                if not os.path.lexists(path):
                    continue
                try:
                    doc = _load_object(path)
                    if doc.get('schema') != f'pptx-{name}-episodes/v1':
                        raise ValueError(f'unsupported sidecar schema in {path.name}')
                    for session in doc['sessions']:
                        turns = session['turns']
                        phase = next((t['phase'] for t in turns if t.get('phase')), name)
                        collect(run, task_root.name, session, [(role, phase, None, turns)], review)
                except ARCHIVE_ERRORS as error:
                    failed(path, error)

    tasks = {task_id for task_id, _, _ in samples}
    validation = _validation_tasks(tasks, args.val_ratio, args.seed)
    val_count = sum(task_id in validation for task_id, _, _ in samples)
    report = {
        **counts, 'exported': len(samples),
        'exported_by_format': {fmt: sum(fmt in rows for _, _, rows in samples) for fmt in formats},
        'unique_images': len(store.images),
        'by_role': {role: len(after) for role, (_, after) in measurements.items()},
        'token_stats': _token_stats([value for _, after in measurements.values() for value in after]),
        'tokens_by_role': {role: {'before': _token_stats(before), 'after': _token_stats(after)}
                           for role, (before, after) in measurements.items()},
        'train': len(samples) - val_count, 'val': val_count,
        'train_tasks': len(tasks) - len(validation), 'val_tasks': len(validation),
        'trajectory_root': str(root), 'out': str(out), 'dry_run': args.dry_run,
    }
    if not args.dry_run and not counts['failed']:
        _publish_outputs(out, samples, formats, validation, store, report)
    return report

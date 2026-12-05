"""Capture the visible bytes at a host/tool or external-model transport boundary."""
import base64
import hashlib
import io
import json
from pathlib import Path
import re
import time
import uuid

from PIL import Image

from trajectory_artifacts import atomic_write


class Observations:
    def text_ref(self, text):
        ref = self.blob(text.encode())
        if ref['sha256'] is None:
            # The general file archive limits UTF-8 views for arbitrary binary files.
            safe = self.clean_text(text).encode()
            sha = hashlib.sha256(safe).hexdigest()
            atomic_write(self.root / 'blobs' / sha, safe, mode=0o400)
            ref.update(sha256=sha, bytes=len(safe), view_available=True, sanitized=sha != ref['source_sha256'])
        return ref

    def json_ref(self, value):
        ref = self.text_ref(json.dumps(value, ensure_ascii=False))
        if not ref['sanitized']:
            return ref

        def safe_json(node):
            if isinstance(node, dict):
                return {self.clean_text(k): '[redacted]' if re.fullmatch(
                        r'api[_-]?key|(?:access|refresh)[_-]?token|token|password|secret|authorization', k, re.I)
                        and not isinstance(v, (dict,list)) else safe_json(v) for k,v in node.items()}
            if isinstance(node, list):
                return [safe_json(v) for v in node]
            return self.clean_text(node) if isinstance(node, str) else node

        safe = json.dumps(safe_json(value), ensure_ascii=False).encode()
        sha = hashlib.sha256(safe).hexdigest()
        if sha != ref['sha256']:
            atomic_write(self.root / 'blobs' / sha, safe, mode=0o400)
            ref.update(sha256=sha, bytes=len(safe))
        return ref

    def observation_image(self, data, name, role, source, declared=None):
        with Image.open(io.BytesIO(data)) as opened:
            mime = Image.MIME.get(opened.format)
            opened.verify()
        with Image.open(io.BytesIO(data)) as opened:
            opened.load()
        if not mime or declared and mime != declared:
            raise ValueError('unverified image MIME')
        row = self.artifact(data, name, role, source)
        original = row and row['original']
        if not original or not original.get('raw_sha256'):
            raise ValueError('original image unavailable')
        return {'artifact_id': row['id'], 'sha256': original['raw_sha256'],
                'raw_sha256': original['raw_sha256'], 'bytes': len(data), 'mime': mime}

    def record_tool_result(self, rpc_id, params, result, delivery):
        call_id = next((params[k] for k in ('callId', 'id', 'itemId') if params.get(k) is not None), None)
        payload = {'rpc_id': rpc_id, 'call_id': call_id, 'thread_id': params.get('threadId'),
                   'turn_id': params.get('turnId'), 'tool': params.get('tool'),
                   'success': result['success'], 'delivery': delivery, 'parts': []}
        if 'arguments' in params:
            payload['arguments'] = params['arguments']
        for index, item in enumerate(result['contentItems']):
            kind = item.get('type') if isinstance(item, dict) else None
            if kind == 'inputText' and isinstance(item.get('text'), str):
                ref = self.text_ref(item['text'])
                part = {'type': 'text', 'text_ref': ref, 'sha256': ref['sha256'], 'bytes': ref['bytes']}
            elif kind == 'inputImage':
                try:
                    match = re.fullmatch(r'data:(image/[\w.+-]+);base64,([A-Za-z0-9+/=]+)', item.get('imageUrl') or '')
                    if not match:
                        raise ValueError('invalid image data URL')
                    mime, body = match.groups()
                    name = f"image-{index}." + mime.split('/', 1)[1]
                    part = {'type': 'image', **self.observation_image(base64.b64decode(body, validate=True),
                            name, 'tool-result-images', {'rpc_id': rpc_id, 'index': index, 'call_id': call_id,
                            'observation_seq': self.seq}, mime)}
                except Exception:
                    part = {'type': 'gap', 'gap': 'invalid_tool_result_image'}
            else:
                part = {'type': 'gap', 'gap': 'unsupported_tool_result_part'}
            if 'gap' in part:
                self.gap(part['gap'], {'rpc_id': rpc_id, 'index': index})
            payload['parts'].append(part)
        self.emit('host.tool_result', payload)

    def capture_item_result(self, kind, ident, result):
        def capture(body, mime, index):
            try:
                data = base64.b64decode(body, validate=True)
                name = f'{kind}-{index}.' + (mime or 'image/png').split('/')[-1]
                return {'type': 'image', **self.observation_image(data, name, 'tool-images',
                        {'item_id': ident, 'event_seq': self.seq, 'index': index}, mime)}
            except Exception:
                self.gap('invalid_tool_image', ident)
                return {'type': 'gap', 'gap': 'invalid_tool_image'}

        if isinstance(result, dict) and isinstance(result.get('content'), list):
            parts = []
            for n, part in enumerate(result['content']):
                if isinstance(part, dict) and part.get('type') == 'image' and 'data' in part:
                    part = capture(part['data'], part.get('mimeType'), n)
                parts.append(part)
            return {**result, 'content': parts}
        if kind.startswith('image_generation') and isinstance(result, str):
            if result.startswith('data:image/'):
                header, _, body = result.partition(',')
                return capture(body, header[5:].partition(';')[0], 0)
            if len(result) >= 64 and re.fullmatch(r'[a-zA-Z0-9+/]+=*', result):
                return capture(result, None, 0)
        return result

    def external_prepared(self, identity, prompt, schema, images, mode):
        slots = []
        for index, (source, supplied) in enumerate(images):
            slot = {'source_path': str(source), 'delivery_mode': mode}
            try:
                data = supplied if isinstance(supplied, bytes) else Path(supplied).read_bytes()
                slot.update(self.observation_image(data, Path(source).name, 'external-input-images',
                            {'request_id': identity['request_id'], 'index': index, **slot}))
            except Exception:
                slot['gap'] = 'external_input_image_unavailable'
                self.gap(slot['gap'], {'request_id': identity['request_id'], 'index': index})
            slots.append(slot)
        payload = {**identity, 'phase_id': identity['phase_id'] or self.phase_id or identity['session_id'],
                   'prompt_ref': self.text_ref(prompt), 'schema_ref': self.json_ref(schema)
                   if schema is not None else None, 'images': slots, 'parent_phase_id': self.phase_id,
                   'response_ref': None, 'structured_ref': None, 'validation_status': None, 'usage': None, 'seconds': None}
        self.emit('external_turn.prepared', payload)
        return payload

    def external_result(self, payload, answer, status, seconds):
        structured = answer.get('structured')
        self.emit('external_turn.result', {**payload, 'response_ref': self.text_ref(answer['text'])
                  if isinstance(answer.get('text'), str) else None,
                  'structured_ref': self.json_ref(structured) if structured is not None else None,
                  'validation_status': status, 'usage': answer.get('usage'), 'seconds': answer.get('seconds', seconds)})


class ExternalTurn:
    """One physical request. Reviewers can defer its verdict until host validation."""
    def __init__(self, trajectory, *, session_id=None, attempt_index=1, phase_id=None, retry_of=None,
                 stage=None, slot=None, persistent=False):
        self.trajectory = trajectory
        self.identity = {'session_id': session_id or uuid.uuid4().hex, 'request_id': uuid.uuid4().hex,
                         'attempt_index': attempt_index, 'phase_id': phase_id, 'stage': stage or slot or 'review',
                         'slot': slot, 'persistent': persistent, 'retry_of': retry_of}
        self.prepared = None
        self.answer = {}
        self.started = time.monotonic()
        self.closed = False

    def prepare(self, adapter, model, prompt, schema, images=(), mode='inline'):
        from trajectory import record
        self.prepared = record(self.trajectory, 'external_prepared', {**self.identity, 'adapter': adapter,
                               'model': model}, prompt, schema, images, mode)

    def finish(self, status, answer=None):
        from trajectory import record
        if self.prepared and not self.closed:
            self.closed = True
            record(self.trajectory, 'external_result', self.prepared, self.answer if answer is None else answer,
                   status, round(time.monotonic() - self.started, 3))

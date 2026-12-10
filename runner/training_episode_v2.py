"""Build masked author and critic conversations from immutable run-local evidence."""
import base64
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import shlex

from training_export import _attachments, _image_entry, _read_jsonl, _READ_VERBS, _stats, _extract_script
from training_images import ImageViews
from training_input_images import InputImages
from trajectory_artifacts import atomic_write

ROOT = str(Path(__file__).resolve().parents[1])
SCHEMA = 'pptx-sft-episode/v2'
SHA = re.compile(r'[a-f0-9]{64}')


def text_part(value):
    return {'type': 'text', 'text': value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}


def typed_command(command):
    """Only recognize a bounded, side-effect-free shell grammar as a read."""
    words = []
    body = command
    try:
        words = shlex.split(body)
        if len(words) == 3 and words[0] in ('sh', 'bash', 'zsh', '/bin/sh', '/bin/bash', '/bin/zsh') and words[1] in ('-c', '-lc'):
            body = words[2]
            words = shlex.split(body)
    except ValueError:
        words = []
    verb = words[0] if words else ''
    readonly = verb in _READ_VERBS - {'mkdir'} and not re.search(r'[\r\n;&|<>`$(){}!]|\b(?:python[\d.]*|pptx\.py|mkdir)\b', command)
    if readonly:
        # Inspect options even after non-option arguments (GNU utilities permute them).
        flags = [w for w in words[1:] if w.startswith('-') and w != '-']
        simple_flags = {'rg': 'niFislSwxHvU', 'grep': 'niEFislrwRxHv', 'ls': 'alhArt1dF',
                        'cat': 'nbsETvu', 'file': 'biL', 'diff': 'uqrwBi', 'jq': 'rcseS',
                        'tree': 'adfL', 'head': 'nc', 'tail': 'nc', 'wc': 'lcwm', 'stat': 'fx',
                        'pwd': 'LP', 'column': 'ts', 'echo': 'neE', 'printf': ''}
        if verb == 'sed':
            file_args = words[3:]
            if '--' in file_args:
                dd = file_args.index('--')
                before_dd, after_dd = file_args[:dd], file_args[dd + 1:]
                has_flag = any(w.startswith('-') for w in before_dd)
                file_args = before_dd + after_dd
            else:
                has_flag = any(w.startswith('-') for w in file_args)
            readonly = (len(words) >= 4 and words[1] == '-n'
                        and bool(re.fullmatch(r'\d+(?:,\d+)?p', words[2]))
                        and bool(file_args) and not has_flag)
        elif verb == 'find':
            readonly = all(f in {'-type', '-name', '-iname', '-path', '-maxdepth', '-mindepth', '-print', '-print0'} for f in flags)
        else:
            allowed = simple_flags.get(verb, '')
            long_flags = {'rg': {'--files', '--hidden', '--line-number', '--no-ignore', '--glob'},
                          'ls': {'--all', '--almost-all'}, 'grep': {'--line-number', '--recursive'}}
            readonly = all(f in long_flags.get(verb, ()) or re.fullmatch('-[' + allowed + '0-9]+', f) for f in flags)
    if readonly:
        return {'name': 'read', 'args': {'command': command}}
    script = _extract_script(command)
    if script and script[0] == 'python':
        return {'name': 'run_script', 'args': {'language': 'python', 'code': script[1], 'command': command}}
    return {'name': 'shell', 'args': {'command': command}}


def scrub(value):
    if isinstance(value, str):
        return value.replace(ROOT, '$REPO')
    if isinstance(value, dict):
        return {scrub(k): scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value


def write_json(root, name, doc):
    target = root / name
    atomic_write(target, (json.dumps(doc, ensure_ascii=False, indent=1) + '\n').encode())
    return target


class Projection:
    def __init__(self, root):
        self.root = Path(root)
        manifest = json.loads((self.root / 'manifest.json').read_bytes())
        events = sorted(_read_jsonl(self.root / 'events.jsonl'), key=lambda e: e['seq'])
        artifacts = _read_jsonl(self.root / 'artifacts.jsonl')
        self.catalog = {r['id']: r for r in artifacts}
        self.item_images = {(r.get('phase_id'), (r.get('source') or {}).get('item_id'), r['original'].get('raw_sha256')): r
                            for r in artifacts if r.get('role') == 'tool-images'}
        # Older item envelopes can omit phase metadata; only inherit within an open phase boundary.
        active = None
        for event in events:
            if event['kind'] == 'phase.input':
                d = event['data']
                active = (event.get('phase_id') or d.get('id'), event.get('stage') or d.get('name'))
            if active and event['kind'] in ('phase.input', 'item.completed', 'item.started', 'host.tool_result'):
                pid, stage = active
                if not event.get('phase_id') and event.get('stage') in (None, stage):
                    event['phase_id'] = pid
                if not event.get('stage') and event.get('phase_id') == pid:
                    event['stage'] = stage
            if event['kind'] == 'phase.result':
                active = None
        self.views = ImageViews(self.root, manifest, events, artifacts)
        self.inputs = InputImages(self.root, manifest, events, self.views)
        self.phases = {p['id']: p['name'] for p in manifest.get('phases', [])}
        self.run_id = manifest.get('run_id')
        self.receipts = defaultdict(list)
        self.pairings = {}
        self.external = defaultdict(dict)
        self.first_phase = True
        self.phase_turns = {}
        self.received_phase_inputs = set()
        self.is_child = any(e['kind'] == 'review.parent' for e in events)
        self.is_parent = any(e['kind'] in ('review.child', 'review.result') or
                             e['kind'] == 'phase.input' and not str(e.get('stage')).startswith(('content-', 'visual-'))
                             for e in events)
        request = next((e['data']['request'] for e in events if e['kind'] == 'capture.started'), {})
        self.task = {'brief': request.get('brief'), 'title': request.get('title'), 'lang': request.get('language'),
                     'constraints': {'pages': request.get('pages'), 'style': request.get('style'), 'aspect': '16:9'},
                     'attachments': _attachments(request.get('attachments'))}
        execution = manifest.get('execution') or {}
        self.source = {'run_id': self.run_id, 'task_id': manifest.get('task_id'), 'status': manifest.get('status'),
                       'source_mode': manifest.get('source_mode'), 'trajectory_schema': manifest.get('schema'),
                       'model': (execution.get('model_selection') or {}).get('model'),
                       'plugin': (execution.get('plugin') or {}).get('version') or (manifest.get('plugin') or {}).get('version')}
        self.episode = self.new_episode()
        for e in events:
            if e['kind'] == 'host.tool_result':
                d = e['data']
                if d.get('call_id') is not None:
                    self.receipts[e.get('phase_id'), d['call_id']].append(e)
        candidates = defaultdict(list)
        for e in events:
            item = e['data'].get('item') or {}
            if e['kind'] != 'item.completed' or item.get('type') != 'dynamic_tool_call':
                continue
            ids = {item[k] for k in ('id', 'callId', 'itemId') if item.get(k) is not None}
            matches = [r for ident in ids for r in self.receipts[e.get('phase_id'), ident]
                       if r['data'].get('tool') == item.get('tool') and all(
                           not e['data'].get(k) or not r['data'].get(k) or e['data'][k] == r['data'][k]
                           for k in ('thread_id', 'turn_id'))]
            for r in matches:
                candidates[r['seq']].append(e['seq'])
            self.pairings[e['seq']] = matches
        self.paired_results = set()
        self.ambiguous_results = set(candidates)
        for seq, matches in self.pairings.items():
            if len(matches) == 1 and candidates[matches[0]['seq']] == [seq]:
                self.paired_results.add(matches[0]['seq'])
                self.ambiguous_results.discard(matches[0]['seq'])
        for e in events:
            self.consume(e)
        self.episode['meta']['gaps'].extend(self.inputs.remaining_gaps() + (manifest.get('capture_gaps') or []))
        for doc in [self.episode, *(d for sessions in self.external.values() for d in sessions.values())]:
            for rid in sorted(doc.pop('_pending', set())):
                doc['meta']['gaps'].append({'code': 'external_result_missing', 'request_id': rid})
            doc['meta']['stats'] = _stats(doc['turns'], doc['images'])
        self.episode = scrub(self.episode)

    def new_episode(self):
        return {'schema': SCHEMA, 'task': self.task, 'turns': [], 'images': [],
                'meta': {'source': self.source, 'labels': 'assistant_only', 'gaps': []}}

    def blob(self, doc, ref, event):
        sha = (ref or {}).get('sha256')
        if isinstance(sha, str) and SHA.fullmatch(sha) and self.views.content_hash('blobs/' + sha) == sha:
            return (self.root / 'blobs' / sha).read_text(encoding='utf-8')
        doc['meta']['gaps'].append({'code': 'safe_text_unavailable', 'event_seq': event['seq']})
        return None

    def turn(self, doc, event, role, *, trainable=None, **fields):
        pid = event.get('phase_id')
        phase = event.get('stage') or self.phases.get(pid) or 'unknown'
        turn = {'role': role, 'trainable': role == 'assistant' if trainable is None else trainable,
                'phase': phase, 'phase_id': pid, 'event_seq': event['seq'], **fields}
        if not pid:
            doc['meta']['gaps'].append({'code': 'phase_id_not_captured', 'event_seq': event['seq']})
        doc['turns'].append(turn)
        return turn

    def image(self, doc, slot, event):
        row = self.catalog.get(slot.get('artifact_id'))
        sha = slot.get('raw_sha256') or slot.get('sha256')
        alias = row and row.get('path')
        if (alias and sha and sha == (row.get('original') or {}).get('raw_sha256')
                and self.views.content_hash(alias) == sha):
            image = _image_entry(len(doc['images']), row, slot.get('source_path') or row['name'])
            image.update(event_seq=event['seq'], phase_id=event.get('phase_id'))
            if slot.get('delivery_mode'):
                image['delivery_mode'] = slot['delivery_mode']
            doc['images'].append(image)
            return {'type': 'image', 'ref': image['ref']}
        code = slot.get('gap') or 'unverified_image'
        doc['meta']['gaps'].append({'code': code, 'event_seq': event['seq']})
        return {'type': 'gap', 'gap': code}

    def phase_input(self, e):
        doc = self.episode
        data = e['data']
        ref = data.get('supplied_prompt')
        prompt = self.blob(doc, ref, e)
        parts = []
        if self.first_phase:
            self.first_phase = False
            if prompt is not None:
                self.turn(doc, e, 'system', content=prompt)
            parts.append(text_part(self.task))
        elif prompt is not None:
            parts.append(text_part(prompt))
        turn = self.turn(doc, e, 'user', content=parts, source='phase.input')
        self.phase_turns[e.get('phase_id')] = (turn, (ref or {}).get('sha256'))

    def input_receipt(self, e):
        doc = self.episode
        receipt = self.inputs.receipt(e, doc['meta']['gaps'])
        if not receipt:
            return
        data, provenance = receipt
        pid = e.get('phase_id')
        phase_turn, sha = self.phase_turns.get(pid, (None, None))
        first = pid not in self.received_phase_inputs
        self.received_phase_inputs.add(pid)
        turns = []
        self.inputs.add_turn(receipt, e, doc['images'], turns, doc['meta']['gaps'], _image_entry)
        merge = first and phase_turn and (data.get('prompt_sha256') == sha or provenance == 'historical_prepared_review')
        if merge:
            if turns:
                phase_turn['content'].extend(turns[0]['content'])
                phase_turn.update({k: v for k, v in turns[0].items() if k not in phase_turn})
                phase_turn['input_event_seq'] = e['seq']
            return
        prompt = self.blob(doc, data['prompt_ref'], e) if data.get('prompt_ref') else None
        if turns or prompt is not None:
            turn = turns[0] if turns else {'content': []}
            if prompt is not None:
                turn['content'].insert(0, text_part(prompt))
            self.turn(doc, e, 'user', source='phase.input_images',
                      **{k: v for k, v in turn.items() if k not in ('role','trainable','phase','phase_id','event_seq')})

    def tool_result(self, doc, e, orphan=False):
        d = e['data']
        if orphan and 'arguments' in d and e['seq'] not in self.ambiguous_results:
            self.turn(doc, e, 'assistant', call_id=d.get('call_id'), source='item/tool/call',
                      tool_call={'name': d.get('tool'), 'args': d['arguments']})
        parts = []
        for part in d['parts']:
            if part['type'] == 'image':
                parts.append(self.image(doc, part, e))
            elif part['type'] == 'text':
                text = self.blob(doc, part['text_ref'], e)
                parts.append(text_part(text) if text is not None else {'type': 'gap', 'gap': 'safe_text_unavailable'})
            else:
                parts.append(part)
                doc['meta']['gaps'].append({'code': part.get('gap'), 'event_seq': e['seq']})
        turn = self.turn(doc, e, 'tool', content=parts, source='host.tool_result',
                         **{k: d.get(k) for k in ('call_id','rpc_id','success','delivery','thread_id','turn_id')})
        if d['delivery'] == 'write_failed':
            turn['gap'] = 'tool_result_delivery_unconfirmed'
        if e['seq'] in self.ambiguous_results:
            turn['gap'] = 'ambiguous_tool_result'
        elif orphan and 'arguments' not in d:
            turn['gap'] = 'tool_call_not_captured'
        if turn.get('gap'):
            doc['meta']['gaps'].append({'code': turn['gap'], 'event_seq': e['seq']})

    def external_turn(self, e):
        d = e['data']
        family = 'art-director' if d.get('persistent') else 'external-review'
        if d.get('persistent') or not self.is_child and (self.is_parent or d.get('review_scope') == 'parent'):
            sessions = self.external[family]
            if d['session_id'] not in sessions:
                sessions[d['session_id']] = self.new_episode()
            doc = sessions[d['session_id']]
        else:
            doc = self.episode
        e = {**e, 'stage': d['stage'], 'phase_id': d['phase_id']}
        fields = {k: d.get(k) for k in ('session_id','request_id','attempt_index','retry_of','slot','adapter','model')}
        pending = doc.setdefault('_pending', set())
        if e['kind'] == 'external_turn.prepared':
            pending.add(d['request_id'])
            prompt = self.blob(doc, d['prompt_ref'], e)
            parts = [text_part(prompt)] if prompt is not None else []
            parts.extend(self.image(doc, slot, e) for slot in d['images'])
            if d.get('schema_ref'):
                schema = self.blob(doc, d['schema_ref'], e)
                if schema is not None:
                    if prompt is None or schema not in prompt:
                        parts.append(text_part('JSON Schema\n' + schema))
            self.turn(doc, e, 'user', source=e['kind'], content=parts, **fields)
        else:
            if d['request_id'] not in pending:
                doc['meta']['gaps'].append({'code': 'external_preparation_missing', **fields})
            pending.discard(d['request_id'])
            reply = self.blob(doc, d['response_ref'], e) if d.get('response_ref') else None
            structured = self.blob(doc, d['structured_ref'], e) if d.get('structured_ref') else None
            if reply or structured:
                self.turn(doc, e, 'assistant', content=reply or structured, source=e['kind'], **fields,
                          structured_ref=d.get('structured_ref'), validation_status=d['validation_status'],
                          structured=json.loads(structured) if structured is not None else None,
                          trainable=d['validation_status'] in ('ok', 'format_error'), usage=d.get('usage'), seconds=d.get('seconds'))
            else:
                doc['meta']['gaps'].append({'code': 'external_reply_unavailable', **fields,
                                           'validation_status':d['validation_status'], 'event_seq':e['seq']})

    def consume(self, e):
        kind, d = e['kind'], e['data']
        doc = self.episode
        if kind == 'phase.input':
            self.phase_input(e)
        elif kind.startswith('phase.input_images') or kind == 'turn.started':
            self.input_receipt(e)
        elif kind.startswith('external_turn.'):
            self.external_turn(e)
        elif kind == 'host.tool_result' and e['seq'] not in self.paired_results:
            self.tool_result(doc, e, orphan=True)
        elif kind == 'review.reused':
            doc['meta'].setdefault('reuse', []).append({**d, 'event_seq': e['seq']})
        elif kind == 'item.completed':
            self.item(doc, e, d['item'])

    def archived_part(self, doc, part, e, item):
        if not isinstance(part, dict):
            return text_part(part)
        if part.get('artifact_id'):
            return self.image(doc, part, e)
        if part.get('type') == 'image' and isinstance(part.get('data'), str):
            try:
                sha = hashlib.sha256(base64.b64decode(part['data'], validate=True)).hexdigest()
                row = self.item_images.get((e.get('phase_id'), item.get('id'), sha))
                if row:
                    return self.image(doc, {'artifact_id':row['id'], 'sha256':sha}, e)
            except ValueError:
                pass
            return self.image(doc, {'gap':'unverified_legacy_tool_image'}, e)
        return part if part.get('type') in ('gap','text') else text_part(part)

    def item(self, doc, e, item):
        kind = item['type']
        ident = item.get('callId') or item.get('id') or item.get('itemId')
        def action(name, args):
            self.turn(doc, e, 'assistant', call_id=ident, tool_call={'name': name, 'args': args})

        if kind == 'agent_message' and item.get('text'):
            self.turn(doc, e, 'assistant', content=item['text'])
        elif kind == 'dynamic_tool_call':
            links = self.pairings.get(e['seq'], [])
            paired = len(links) == 1 and links[0]['seq'] in self.paired_results
            if paired:
                ident = links[0]['data']['call_id']
            action(item.get('tool'), item.get('arguments'))
            if paired:
                self.tool_result(doc, links[0])
            else:
                code = 'tool_result_not_captured' if not links else 'ambiguous_tool_result'
                self.turn(doc, e, 'tool', content=[], call_id=ident, gap=code)
                doc['meta']['gaps'].append({'code': code, 'event_seq': e['seq'], 'call_id': ident})
        elif kind == 'command_execution':
            call = typed_command(item.get('command') or '')
            action(call['name'], call['args'])
            output = (item.get('aggregated_output') or '').encode()
            text = output[:65536].decode(errors='ignore')
            turn = self.turn(doc, e, 'tool', call_id=ident, content=[text_part(text)], aggregated_output=text,
                             truncated=len(output) > 65536, exit_code=item.get('exit_code'))
            if item.get('aggregated_output') is None:
                turn['gap'] = 'command_output_not_captured'
        elif kind == 'file_change':
            for change in item.get('changes') or []:
                action('edit_file' if change.get('kind') == 'update' else 'write_file', change)
        elif kind == 'image_view':
            row, binding = self.views.resolve(e)
            if row:
                image = _image_entry(len(doc['images']), row, item['path'])
                image.update(binding=binding, phase_id=e.get('phase_id'), event_seq=e['seq'])
                doc['images'].append(image)
                self.turn(doc, e, 'tool', call_id=ident, content=[{'type':'image','ref':image['ref']}], source='image_view')
            else:
                doc['meta']['gaps'].append({'code':'uncaptured_image_view','event_seq':e['seq'],'binding':binding})
                self.turn(doc, e, 'tool', call_id=ident, content=[], gap='uncaptured_image_view')
        elif kind in ('web_search', 'mcp_tool_call', 'image_generation', 'image_generation_call'):
            fields = {'web_search': ('action','query'), 'mcp_tool_call': ('server','tool','arguments')}.get(
                kind, ('prompt','size','quality','output_format'))
            action(kind, {k:item[k] for k in fields if k in item})
            parts = []
            for k in ('results','response','references','result','error','revised_prompt','revisedPrompt'):
                value = item.get(k)
                if value is None:
                    continue
                if isinstance(value, dict) and isinstance(value.get('content'), list):
                    for part in value['content']:
                        parts.append(self.archived_part(doc, part, e, item))
                    value = {field:v for field,v in value.items() if field != 'content'}
                    if not value:
                        continue
                if isinstance(value, dict) and value.get('artifact_id'):
                    parts.append(self.image(doc, value, e))
                else:
                    parts.append(text_part({k: value}))
            self.turn(doc, e, 'tool', call_id=ident, content=parts,
                      **({} if parts else {'gap': 'tool_output_not_exposed'}))

    def write(self, *, missing_only=False):
        target = self.root / 'episode-v2.json'
        if not missing_only or not target.exists():
            write_json(self.root, target.name, self.episode)
        for family, sessions in self.external.items():
            name = family + '-episodes.json'
            if not missing_only or not (self.root / name).exists():
                write_json(self.root, name, scrub({'schema': 'pptx-' + family + '-episodes/v1',
                           'sessions': [{'session_id': sid, **doc} for sid,doc in sessions.items()]}))
        return target

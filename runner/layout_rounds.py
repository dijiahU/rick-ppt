"""Join native page edits to exact workspace versions and observed renders."""
from collections import defaultdict
from functools import lru_cache
import hashlib
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

from training_episode_v2 import SHA, scrub, typed_command
from training_export import _read_jsonl
from training_images import ImageViews
from trajectory_artifacts import atomic_write


OFFICE_RELATIONSHIPS = (
    'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
    'http://purl.oclc.org/ooxml/officeDocument/relationships',
)


def raw(ref):
    return (ref or {}).get('raw_sha256')


def fingerprints(files, prefix):
    versions = {p[len(prefix):]: r.get('source_sha256') or raw(r) for p,r in files.items() if p.startswith(prefix)}
    native = hashlib.sha256(json.dumps(versions, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    # Same canonical part order, byte lengths and original digests as render_inputs.source_parts_sha256.
    package = hashlib.sha256(b'pptx-render-parts-v1\0')
    for path, sha in sorted(versions.items()):
        size = files[prefix + path].get('raw_bytes')
        if size is None or not isinstance(sha, str) or not SHA.fullmatch(sha):
            return native, None
        name = path.encode()
        package.update(len(name).to_bytes(8,'big') + name + size.to_bytes(8,'big') + bytes.fromhex(sha))
    return native, package.hexdigest()


class LayoutEvidence:
    def __init__(self, root):
        self.root = Path(root)
        self.events = _read_jsonl(self.root / 'events.jsonl')
        manifest = json.loads((self.root / 'manifest.json').read_bytes())
        catalog = _read_jsonl(self.root / 'artifacts.jsonl')
        self.views = ImageViews(self.root, manifest, self.events, catalog)
        self.scoped = defaultdict(list)
        self.renders = defaultdict(dict)
        self.render_sources = set()
        self.outputs = defaultdict(set)
        self.views_by_image = defaultdict(list)
        self.previews = defaultdict(list)
        self.page_previews = defaultdict(list)
        self._indexed_page_previews = set()
        self.request_fonts = {}
        self.render_env_seen = set()
        self.repair_inputs = {}
        self.direct_inputs = defaultdict(list)
        self.tool_results = {}
        self.crops = defaultdict(list)
        self.seeds = defaultdict(list)
        self.overlapping = set()
        active = defaultdict(set)
        self.by_id = {a['id']: a for a in catalog}
        self.by_seq = {e['seq']: e for e in self.events}
        self.steps = {s['after_snapshot']: s for s in _read_jsonl(self.root / 'steps.jsonl') if s.get('after_snapshot')}
        self.read_blob = lru_cache(maxsize=64)(self._read_blob)
        self.render_completed = {e['data']['request_id']: e['seq'] for e in self.events
                                 if e['kind'] == 'render.result' and e['data'].get('request_id')
                                 and e['data'].get('returncode') == 0}
        for row in catalog:
            source = row.get('source') or {}
            sha = raw(row.get('original'))
            if sha and source.get('path'):
                self.scoped[source.get('scope'), source['path'], sha].append(row)
            if row['role'] == 'render-input' and sha and source.get('request_id'):
                self.render_sources.add(sha)
                if source['request_id'] in self.render_completed:
                    self.renders[sha][source['request_id']] = source
            if row['role'] == 'render-output' and sha:
                self.outputs[source.get('request_id')].add(sha)
        req_source = {rid: (sha, src.get('source_parts_sha256'))
                      for sha, by_rid in self.renders.items() for rid, src in by_rid.items()}
        last_result = None
        for e in self.events:
            d = e['data']
            if e['kind'] == 'render.result':
                rid = d.get('request_id')
                last_result = (rid, e['seq']) if (rid and d.get('returncode') == 0 and rid in req_source) else None
            elif e['kind'] == 'render.environment' and d.get('source_sha256'):
                key_env = (d['source_sha256'], d.get('source_parts_sha256'))
                self.render_env_seen.add(key_env)
                ff = d.get('font_files')
                valid_ff = isinstance(ff, list) and all(isinstance(x, dict) and isinstance(x.get('sha256'), str) for x in ff)
                rid = d.get('request_id')
                if not rid and last_result is not None and req_source.get(last_result[0]) == key_env:
                    rid = last_result[0]
                if rid and valid_ff:
                    fset = frozenset(x['sha256'] for x in ff)
                    if rid in self.request_fonts and self.request_fonts[rid] != fset:
                        self.request_fonts[rid] = None  # Ambiguous font environment: fail closed.
                    elif rid not in self.request_fonts:
                        self.request_fonts[rid] = fset
                last_result = None
            elif e['kind'] not in ('artifact.created',):
                last_result = None
            item = d.get('item') or {}
            if item.get('type') in ('command_execution','file_change') and e['kind'] in ('item.started','item.completed'):
                key = (d.get('thread_id') or e.get('thread_id'), item.get('id'))
                running = active[e.get('phase_id')]
                if e['kind'] == 'item.completed' and key not in running:
                    possible = [k for k in running if k[1] == key[1] and (not k[0] or not key[0])]
                    if len(possible) == 1:
                        key = possible[0]
                others = running - {key}
                if others:
                    self.overlapping.update((e.get('phase_id'), k) for k in others | {key})
                if e['kind'] == 'item.started':
                    running.add(key)
                else:
                    running.discard(key)
            if e['kind'] == 'repair.seed':
                self.seeds[d.get('workspace')].append(e)
            if e['kind'] == 'phase.input' and str(e.get('stage')).startswith(('repair-', 'live-revision-')):
                body = self.read_blob((d.get('supplied_prompt') or {}).get('sha256')) or b''
                marker = body.partition(b'HOST REPAIR INPUT:')[2].partition(b'\n{')
                if marker[1]:
                    try:
                        payload, _ = json.JSONDecoder().raw_decode('{' + marker[2].decode())
                        self.repair_inputs[e['phase_id']] = payload
                    except ValueError:
                        pass
            elif e['kind'] == 'design.asset_crop' and d.get('call_id') is not None:
                self.crops[d['source_path'], d['source_sha256']].append(e)
            elif e['kind'] == 'phase.input_images':
                self.direct_inputs[e['phase_id']].append(e)
            elif e['kind'] == 'host.tool_result' and d.get('delivery') == 'sent':
                self.tool_results[e.get('phase_id'), d.get('thread_id'), d.get('turn_id'), d.get('call_id')] = e
            elif e['kind'] == 'item.completed' and (d.get('item') or {}).get('type') == 'image_view':
                image, _ = self.views.resolve(e)
                if image:
                    src = image['source']
                    self.views_by_image[src['scope'], src['path'], raw(image['original'])].append(e)
            elif e['kind'] == 'design.page_preview_sent':
                f, native = d['file'], d['native']
                self.views_by_image[e.get('phase_id'), f.get('file'), f.get('sha256')].append(e)
                scope_token, _, workspace = (d.get('workspace') or '').partition('/')
                if not scope_token.startswith('$') or not native.get('part'):
                    continue
                scope = scope_token[1:].lower()
                path = (workspace + '/' if workspace else '') + native['part']
                receipt = self.tool_results.get((e.get('phase_id'), d.get('thread_id'), d.get('turn_id'), d.get('call_id')), {})
                index = f.get('content_index')
                parts = receipt.get('data', {}).get('parts') or []
                slot = parts[index] if type(index) is int and 0 <= index < len(parts) else {}
                aid = slot.get('artifact_id') if slot.get('sha256') == f.get('sha256') else None
                self.previews[scope, path, native.get('workspace_fingerprint')].append({
                    'source': f.get('file'), 'sha': f.get('sha256'), 'render_source': d.get('render_source_hash'),
                    'page': None, 'xml_sha': native.get('page_sha256'), 'artifact_id': aid,
                    'seq': e['seq'], 'phase_id': e['phase_id']})

    def _read_blob(self, sha):
        if not isinstance(sha, str) or not SHA.fullmatch(sha):
            return None
        name = 'blobs/' + sha
        if self.views.content_hash(name) == sha:
            return (self.root / name).read_bytes()
        return None

    def artifact(self, scope, path, sha):
        for row in self.scoped[scope,path,sha]:
            if self.views.content_hash(row['path']) == sha:
                return {'artifact_id': row['id'], 'sha256': sha}
        return None

    def page_order(self, files, prefix):
        try:
            presentation, rels = [ET.fromstring(self.read_blob(files[prefix + p]['sha256']))
                                  for p in ('ppt/presentation.xml', 'ppt/_rels/presentation.xml.rels')]
            targets = {r.get('Id'): posixpath.normpath(r.get('Target').lstrip('/') if r.get('Target').startswith('/')
                       else posixpath.join('ppt', r.get('Target'))) for r in rels
                       if r.get('Target') and r.get('Type', '').endswith('/slide') and r.get('TargetMode') != 'External'}
            return [next((targets.get(v) for k, v in node.attrib.items() if k.endswith('}id')), None)
                    for node in presentation.findall('./{*}sldIdLst/{*}sldId')]
        except (KeyError, TypeError, ET.ParseError):
            return []

    def page_number(self, files, prefix, part):
        order = self.page_order(files, prefix)
        return order.index(part) + 1 if order.count(part) == 1 else None

    def page_fingerprint(self, snap, prefix, slide):
        """Hash the OPC parts a static page can render, without its workspace path."""
        files = snap['files']
        unavailable = {item['path'] for item in snap.get('unavailable', [])}
        hashes = {}

        def digest(part):
            path = prefix + part
            sha = raw(files.get(path))
            if path in unavailable or not isinstance(sha, str) or not SHA.fullmatch(sha):
                raise ValueError('Missing original part hash')
            return sha

        def xml(part):
            sha = digest(part)
            body = self.read_blob(sha)
            if body is None:
                name = 'raw-blobs/' + sha
                if self.views.content_hash(name) != sha:
                    raise ValueError('Missing original XML')
                body = (self.root / name).read_bytes()
            return ET.fromstring(body)

        def relations(part):
            path = PurePosixPath(part)
            rels = str(path.parent / '_rels' / (path.name + '.rels'))
            if prefix + rels not in files and prefix + rels not in unavailable:
                return rels, []
            tree = xml(rels)
            namespace = '{http://schemas.openxmlformats.org/package/2006/relationships}'
            if tree.tag != namespace + 'Relationships' or any(rel.tag != namespace + 'Relationship' for rel in tree):
                raise ValueError('Invalid OPC relationship part')
            ids = [rel.attrib['Id'] for rel in tree]
            if any(not ident for ident in ids) or len(set(ids)) != len(ids):
                raise ValueError('Invalid OPC relationship identifiers')
            return rels, list(tree)

        def target_part(part, rel):
            if rel.get('TargetMode', 'Internal') != 'Internal':
                raise ValueError('External render dependency')
            uri = urlsplit(rel.attrib['Target'])
            name = unquote(uri.path)
            if uri.scheme or uri.netloc or uri.query or uri.fragment or '\\' in name or not name:
                raise ValueError('Unresolved OPC target')
            name = posixpath.normpath(name.lstrip('/') if name.startswith('/') else posixpath.join(posixpath.dirname(part), name))
            if name in ('.', '..') or name.startswith('../'):
                raise ValueError('OPC target escapes package')
            return name

        def visit(part, *, requires=None):
            if part in hashes:
                return
            hashes[part] = digest(part)
            rels, entries = relations(part)
            if prefix + rels in files:
                hashes[rels] = digest(rels)
            if part.endswith('.xml'):
                ids = {rel.attrib['Id'] for rel in entries}
                references = {value for node in xml(part).iter() for key, value in node.attrib.items()
                              if key.startswith(tuple('{' + ns + '}' for ns in OFFICE_RELATIONSHIPS)) and value}
                if references - ids:
                    raise ValueError('Unresolved XML relationship identifier')
            required = 0
            for rel in entries:
                namespace, _, kind = rel.attrib['Type'].rpartition('/')
                standard = namespace in OFFICE_RELATIONSHIPS
                if standard and kind == 'hyperlink':
                    continue
                name = target_part(part, rel)
                # Notes and slide actions are not drawn on the static page. The
                # master may list sibling layouts that this slide never uses.
                if standard and (kind in ('notesSlide', 'slide') or (requires == 'theme' and kind == 'slideLayout')):
                    continue
                required += standard and kind == requires
                visit(name, requires={'slideLayout': 'slideMaster', 'slideMaster': 'theme'}.get(kind) if standard else None)
            if requires and required != 1:
                raise ValueError('Missing or ambiguous inherited render part')

        try:
            presentation = xml('ppt/presentation.xml')
            sizes = presentation.findall('./{*}sldSz')
            if len(sizes) != 1 or any(int(sizes[0].attrib[key]) <= 0 for key in ('cx', 'cy')):
                return None
            # These presentation-level settings can change typography or table fills.
            for tag in ('defaultTextStyle', 'embeddedFontLst'):
                element = presentation.find('./{*}' + tag)
                if element is not None:
                    hashes[tag] = hashlib.sha256(ET.tostring(element)).hexdigest()
            if presentation.find('./{*}embeddedFontLst/{*}embeddedFont') is not None:
                # Resolve embedded fonts only with a package-wide match.
                return None
            _, entries = relations('ppt/presentation.xml')
            for rel in entries:
                if rel.attrib['Type'].endswith(('/tableStyles', '/theme')):
                    visit(target_part('ppt/presentation.xml', rel))
            visit(slide, requires='slideLayout')
            # A part can retain its bytes while its declared content type changes.
            types = xml('[Content_Types].xml')
            defaults = {node.attrib['Extension'].lower(): node.attrib['ContentType']
                        for node in types.findall('./{*}Default')}
            overrides = {node.attrib['PartName']: node.attrib['ContentType']
                         for node in types.findall('./{*}Override')}
            content_types = {name: overrides.get('/' + name, defaults.get(name.rsplit('.', 1)[-1].lower()))
                             for name in hashes if '/' in name}
            if not all(content_types.values()):
                return None
            hashes['content_types'] = content_types
            hashes['presentation_attributes'] = presentation.attrib
            hashes['sldSz'] = dict(sizes[0].attrib)
            # Hash only actual task-local font binaries (matching _stage_render_fonts); ignore path-dependent fonts.conf.
            font_map = self._snap_font_map(snap)
            if font_map is None:
                return None
            hashes['task_fonts'] = font_map
            return hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        except (KeyError, TypeError, ValueError, ET.ParseError):
            return None

    @staticmethod
    def _snap_font_map(snap):
        if not isinstance(snap, dict):
            return None
        unavailable = {item['path'] for item in snap.get('unavailable', [])}
        if any(p.startswith('fonts/') and p.lower().endswith(('.ttf', '.otf')) for p in unavailable):
            return None
        out = {}
        for p, ref in sorted((snap.get('files') or {}).items()):
            if p.startswith('fonts/') and p.lower().endswith(('.ttf', '.otf')):
                sha = raw(ref)
                if not isinstance(sha, str) or not SHA.fullmatch(sha):
                    return None
                out[p] = sha
        return out

    @classmethod
    def _snap_font_shas(cls, snap):
        fmap = cls._snap_font_map(snap)
        return None if fmap is None else frozenset(fmap.values())

    def index_previews(self, e, snap):
        files = snap['files']
        for path in files:
            if PurePosixPath(path).name != 'state.json':
                continue
            try:
                state = json.loads(self.read_blob(files[path]['sha256']) or b'{}')
            except (TypeError, ValueError):
                continue
            if not isinstance(state, dict) or not isinstance(state.get('page_previews'), dict):
                continue
            home = PurePosixPath(path).parent
            prefix = str(home / 'workspace') + '/'
            fp, package = fingerprints(files, prefix)
            for number, entry in state['page_previews'].items():
                if not isinstance(entry, dict) or fp != entry.get('workspace_fingerprint') or not number.isdigit():
                    continue
                part = entry.get('part')
                if not isinstance(part, str) or not isinstance(entry.get('image'), str):
                    continue
                source = str(home / entry['image'])
                sha = entry.get('image_sha256')
                if (not sha or sha != raw(files.get(source)) or not source.lower().endswith('.png')
                        or not raw(files.get(prefix + part))):
                    continue
                key = (snap['scope'], prefix + part, fp)
                record = {'page': int(number), 'source': source, 'sha': sha,
                          'render_source': entry.get('source_hash'), 'seq': e['seq'], 'phase_id': e['phase_id'],
                          'pdf':raw(files.get(str(PurePosixPath(source).parent / 'deck.pdf'))),
                          'render_snapshot':snap['id'], 'state_ref':files[path],
                          'scope':snap['scope'], 'package':package}
                if not self.previews[key] or self.previews[key][-1] != record:
                    self.previews[key].append(record)
                if self.page_number(files, prefix, part) == record['page']:
                    self.index_page_preview(snap, prefix, part, record)

    def index_page_preview(self, snap, prefix, part, record):
        seen_key = (record['scope'], record['source'], record['sha'], record['package'], record['page'])
        if seen_key in self._indexed_page_previews:
            return
        snap_fonts = self._snap_font_shas(snap)
        if snap_fonts is None:
            return
        requests = self.render_requests(record, record['package'], record['page'], record['seq'] + 1, snap_fonts=snap_fonts)
        if requests:
            fingerprint = self.page_fingerprint(snap, prefix, part)
            if fingerprint:
                self._indexed_page_previews.add(seen_key)
                completed = max(self.render_completed[rid] for rid in requests)
                self.page_previews[fingerprint, record['page']].append((completed, record))

    def index_frozen_previews(self, e, snap):
        # Execution.freeze records the native validation result and actual PNGs
        # together in the host validation snapshot.
        if snap.get('reason') != 'host.validation':
            return
        files = snap['files']
        receipt = files.get('render.json')
        candidate = raw(files.get('result.pptx'))
        if not receipt or not candidate:
            return
        try:
            render = json.loads(self.read_blob(receipt['sha256']) or b'{}')
        except (KeyError, ValueError):
            return
        if not isinstance(render, dict) or render.get('ok') is not True or render.get('selected_page_export') is not False:
            return

        scope = snap['scope']
        token = '$' + scope.upper() + '/'
        prefix = '.pptx-agent/result/workspace/'
        fp, package = fingerprints(files, prefix)
        order = self.page_order(files, prefix)
        images = render.get('pages')
        pdf_name = render.get('pdf')
        if (fp != render.get('workspace_fingerprint') or not order
                or not isinstance(images, list) or len(images) != len(order)
                or render.get('page_numbers') != list(range(1, len(order) + 1))
                or not isinstance(pdf_name, str) or not pdf_name.startswith(token)):
            return
        pdf_path = pdf_name[len(token):]
        pdf = raw(files.get(pdf_path))
        if not pdf:
            return
        base = PurePosixPath(pdf_path).parent
        for page, (part, name) in enumerate(zip(order, images), 1):
            source = str(base / f'slide-{page}.png')
            sha = raw(files.get(source))
            if not part or order.count(part) != 1 or name != token + source or not sha:
                continue
            record = {'page': page, 'source': source, 'sha': sha, 'render_source': render.get('source_hash'),
                      'seq': e['seq'], 'phase_id': e['phase_id'], 'pdf': pdf, 'require_pdf': True,
                      'render_snapshot': snap['id'], 'state_ref': receipt, 'scope': scope, 'package': package,
                      'reviewed_candidate': candidate}
            self.index_page_preview(snap, prefix, part, record)

    def _request_fonts_match(self, rid, render_source, package, snap_fonts):
        if snap_fonts is None:
            return True
        if rid in self.request_fonts:
            return self.request_fonts[rid] == snap_fonts
        if (render_source, package) in self.render_env_seen:
            return False
        return True

    def render_requests(self, preview, package, page, before_seq=None, *, snap_fonts=None):
        return {rid for rid, src in self.renders[preview['render_source']].items()
                if package and src.get('source_parts_sha256') == package
                and (not src.get('exported_pages') or page in src['exported_pages'])
                and (before_seq is None or self.render_completed[rid] < before_seq)
                and (not preview.get('pdf') or preview['pdf'] in self.outputs[rid]
                     or (not preview.get('require_pdf') and not self.outputs[rid]))
                and self._request_fonts_match(rid, preview['render_source'], package, snap_fonts)}

    def picture(self, version, row, *, after):
        target_page = row['page'] if after else row.get('before_page')
        if not version or not version['sha'] or target_page is None:
            return {}
        key = (version['scope'], version['path'], version['fp'])
        for p in sorted(self.previews[key], key=lambda p: p['seq'], reverse=not after):
            if ((p['page'] != target_page and p.get('xml_sha') != version['sha'])
                    or (after and p['phase_id'] != row['phase_id'])
                    or (after and not row['patch_seq'] <= p['seq'] < row['next_patch_seq'])
                    or (not after and p['seq'] >= row['patch_seq'])):
                continue
            proof = self.preview_picture(p, version['scope'], version['package'], target_page, row, after=after)
            if proof:
                return proof
        if not after:
            snap = self.views.snapshot(row['before_snapshot'])
            prefix = version['path'][:-len(row['slide_part'])]
            fingerprint = self.page_fingerprint(snap, prefix, row['slide_part'])
            if fingerprint:
                candidates = self.page_previews[fingerprint, target_page]
                for _, p in sorted(candidates, key=lambda item: (item[0], item[1]['seq']), reverse=True):
                    if p['seq'] >= row['patch_seq']:
                        continue
                    proof = self.preview_picture(p, p['scope'], p['package'], target_page, row, after=False)
                    if proof:
                        return {**proof, 'matched_by': 'page_render_fingerprint'}
        return {}

    def preview_picture(self, p, scope, package, target_page, row, *, after):
        source, sha = p['source'], p['sha']
        artifact = self.artifact(scope, source, sha)
        if not artifact and p.get('artifact_id'):
            exact = self.by_id.get(p['artifact_id'])
            if exact and raw(exact['original']) == sha and self.views.content_hash(exact['path']) == sha:
                artifact = {'artifact_id':exact['id'], 'sha256':sha}
        if not artifact:
            return {}
        target_snap = self.views.snapshot(row['after_snapshot'] if after else row['before_snapshot'])
        target_fonts = self._snap_font_shas(target_snap)
        if target_fonts is None:
            return {}
        if not after and p.get('render_snapshot'):
            render_fonts = self._snap_font_shas(self.views.snapshot(p['render_snapshot']))
            if render_fonts is None or render_fonts != target_fonts:
                return {}
        reported = self.renders[p['render_source']]
        requests = self.render_requests(p, package, target_page, None if after else row['patch_seq'], snap_fonts=target_fonts)
        if p['render_source'] in self.render_sources and not reported:
            return {}
        if any(src.get('source_parts_sha256') for src in reported.values()) and not requests:
            return {}
        views = self.views_by_image[scope,source,sha] + self.views_by_image[row['phase_id'],source,sha]
        observed = [v['seq'] for v in views if v.get('phase_id') == row['phase_id'] and
                    (row['patch_seq'] <= v['seq'] < row['next_patch_seq'] if after else v['seq'] < row['patch_seq'])]
        proof = {k:p[k] for k in ('render_snapshot','state_ref') if k in p}
        return {**artifact, **proof, 'representation':'full_page_png', 'source_path':source,
                'render_request_id': next(iter(requests)) if len(requests) == 1 else None,
                'author_view_event_seq': min(observed) if observed else None}

    def reviewed_picture(self, row, old):
        target_page = row.get('before_page')
        if target_page is None:
            return {}
        payload = self.repair_inputs.get(row['phase_id'], {})
        for page in payload.get('pages', []):
            native = page.get('native') or {}
            if (page.get('page') != target_page or native.get('part') != row['slide_part']
                    or native.get('workspace') != row['workspace'] or native.get('page_sha256') != old['sha']):
                continue
            candidate = payload.get('artifact_sha256')
            if not candidate or self.reviewed_seed(row, old, exact=True) != candidate:
                continue
            snap = self.views.snapshot(row['before_snapshot'])
            prefix = old['path'][:-len(row['slide_part'])]
            fingerprint = self.page_fingerprint(snap, prefix, row['slide_part'])
            if not any(p.get('reviewed_candidate') == candidate and p['seq'] < row['patch_seq']
                       and p['sha'] == page.get('reviewed_image_sha256')
                       for _, p in self.page_previews[fingerprint, target_page]):
                continue
            slots = (slot for e in self.direct_inputs[row['phase_id']] if e['seq'] < row['patch_seq']
                     for slot in e['data'].get('images', []))
            for slot in slots:
                if (slot.get('sha256') and slot['sha256'] == page.get('sha256') and slot.get('scope') == old['scope']
                        and slot.get('path') == page.get('file') and slot.get('artifact_id')):
                    artifact = self.views.exact_artifact(old['scope'], slot['path'], slot['sha256'], slot['artifact_id'])
                    if artifact:
                        return {'artifact_id':artifact['id'], 'sha256':slot['sha256'], 'source_path':slot['path'],
                                'representation':page['representation'], 'reviewed_candidate':payload.get('artifact_sha256')}
        return {}

    def observed_crop(self, row, before):
        for e in reversed(self.crops[before.get('source_path'), before.get('sha256')]):
            d = e['data']
            result = self.tool_results.get((e.get('phase_id'), d.get('thread_id'), d.get('turn_id'), d['call_id']))
            if (e.get('phase_id') != row['phase_id'] or not result or result['seq'] >= row['patch_seq']
                    or result['seq'] < e['seq'] or not result['data']['success']):
                continue
            for part in result['data']['parts']:
                if part.get('type') == 'image' and part['sha256'] == d['sha256']:
                    return {'artifact_id':part['artifact_id'], 'sha256':part['sha256'], 'representation':'page_crop',
                            'crop':d['crop'], 'author_view_event_seq':result['seq']}
        return None

    def reviewed_seed(self, row, old, *, exact=False):
        scope = old['scope']
        prior = self.views.snapshot(row['before_snapshot']).get('files', {})
        for e in reversed(self.seeds[row['workspace']]):
            if e['seq'] >= row['patch_seq']:
                continue
            d = e['data']
            token = '$' + scope.upper() + '/'
            name = d.get('receipt_path', '')
            if not name.startswith(token):
                continue
            body = self.read_blob((prior.get(name[len(token):]) or {}).get('sha256'))
            try:
                receipt = json.loads(body or b'{}')
            except ValueError:
                continue
            parts = receipt.get('baseline_parts') or {}
            prefix = row['workspace'][len(token):] + '/'
            if exact:
                present = {p[len(prefix):]: raw(ref) for p, ref in prior.items() if p.startswith(prefix)}
                if present != {p: ref.get('hash') for p, ref in parts.items()} or not all(present.values()):
                    continue
            if (receipt.get('binding') == d.get('binding') and prefix == str(receipt.get('workspace_relative')) + '/'
                    and old['sha'] and (parts.get(row['slide_part']) or {}).get('hash') == old['sha']
                    and all(raw(prior.get(prefix+p)) == (parts.get(p) or {}).get('hash') and p in parts
                            for p in ('ppt/presentation.xml','ppt/_rels/presentation.xml.rels'))):
                return d['binding'].get('artifact_sha256')
        return None

    _CRITIQUE_TOOLS = frozenset({'pptx_design_critique', 'pptx_page_design_context', 'pptx_study_reference'})

    def _tool_result_text(self, event):
        chunks = []
        for part in (event.get('data') or {}).get('parts') or ():
            if part.get('type') == 'text':
                sha = (part.get('text_ref') or {}).get('sha256') or part.get('sha256')
                body = self.read_blob(sha) if sha else None
                if body:
                    chunks.append(body.decode('utf-8', 'replace'))
        return '\n'.join(chunks)

    def review(self, row, before, old):
        """A frozen review binds through its seed + pre-edit page; an in-author critique requires verified sent delivery."""
        seq = row['patch_seq']
        target_page = row.get('before_page')
        if target_page is None:
            return []
        seed = before.get('reviewed_candidate') or self.reviewed_seed(row, old)
        critiques = []
        reviews = {}
        delivered = {}
        phase_tool_results = []
        candidates = []
        for e in self.events:
            if e['seq'] >= seq:
                break
            d = e['data']
            if e['kind'] == 'review.result':
                reviews[d.get('artifact_sha256')] = e
            elif e['kind'] == 'design_critique.delivered' and e.get('phase_id') == row['phase_id']:
                for cid in d.get('ids') or ():
                    delivered.setdefault(cid, (e['seq'], d.get('delivery')))
            elif e['kind'] == 'host.tool_result' and e.get('phase_id') == row['phase_id']:
                phase_tool_results.append(e)
            elif e['kind'] == 'design_critique.result' and before.get('sha256'):
                if (e.get('phase_id') == row['phase_id'] and any(im.get('page') == target_page
                        and im.get('sha256') == before['sha256'] and im.get('source_path') == before.get('source_path')
                        for im in d.get('images', []))):
                    candidates.append(e)
        for e in candidates:
            d = e['data']
            cid = d.get('id')
            info = delivered.get(cid)
            if info is None:
                continue
            deliv_seq, deliv_mode = info
            allowed_tools = {'pptx_design_critique'} if deliv_mode == 'sync' else self._CRITIQUE_TOOLS
            tref_sha = (d.get('text_ref') or {}).get('sha256')
            needle_bytes = self.read_blob(tref_sha) if tref_sha else None
            needle = needle_bytes.decode('utf-8', 'replace').strip() if needle_bytes else ''
            # Require a verified sent host.tool_result after deliv_seq from a critique-carrying tool.
            following = [tr for tr in phase_tool_results
                         if tr['seq'] > deliv_seq and tr['data'].get('tool') in allowed_tools]
            if not following:
                continue
            matched = False
            if needle:
                probe = needle[:200]
                matched = any(tr['data'].get('delivery') == 'sent' and probe in self._tool_result_text(tr)
                              for tr in following)
            else:
                # Without text_ref bytes, only the immediately following critique-tool response counts, and must be sent.
                matched = following[0]['data'].get('delivery') == 'sent'
            if matched:
                critiques.append(e['seq'])
        if seed and seed in reviews:
            review = reviews[seed]
            for role in ('content', 'visual'):
                findings = (review['data'].get(role) or {}).get('findings') or []
                if any(target_page in f.get('pages', []) for f in findings):
                    critiques.append(review['seq'])
                    break
        return sorted(set(critiques))

    def rows(self):
        changes = []
        previous = {}
        for e in self.events:
            if e['kind'] != 'workspace.snapshot' or not str(e.get('stage', '')).startswith(('author','repair-','live-revision-')):
                continue
            snap = self.views.snapshot(e['data']['snapshot_id'])
            if not snap:
                continue
            scope = snap['scope']
            prior = previous.get(scope)
            previous[scope] = snap
            self.index_previews(e, snap)
            self.index_frozen_previews(e, snap)
            if not prior or prior.get('phase_id') != snap.get('phase_id'):
                continue
            if snap.get('reason') == 'host.validation':
                continue
            paths = sorted(
                p for p in (prior['files'].keys() | snap['files'].keys())
                if re.search(r'(?:^|/)ppt/slides/[^/]+\.xml$', p)
                and '/snapshots/' not in p
                and raw(prior['files'].get(p)) != raw(snap['files'].get(p))
            )
            if not paths:
                continue
            multi_slide = len(paths) > 1
            for path in paths:
                deleted = path not in snap['files']
                if path in prior['files'] and not raw(prior['files'][path]):
                    continue
                if any(f.get('path') == path for s in (prior,snap) for f in s.get('unavailable', [])):
                    continue
                prefix, part = path.rsplit('ppt/slides/', 1)
                part = 'ppt/slides/' + part
                scope_token = '$' + scope.upper() + '/'
                step = self.steps.get(snap['id'], {})
                command_event = self.by_seq.get(step.get('end_event_seq'), {})
                if not command_event and snap['reason'] == 'after.command_execution':
                    # Some archives only retain the snapshot/catalog cause, without a step ledger.
                    possible = set() if deleted else {
                        a.get('cause_event_seq') for a in self.scoped[scope,path,raw(snap['files'][path])]
                        if a.get('phase_id') == snap.get('phase_id')}
                    possible.add(snap.get('after_event_seq'))
                    witnesses = [self.by_seq[n] for n in possible if n in self.by_seq
                                 and prior['after_event_seq'] < n < e['seq'] and self.by_seq[n]['kind'] == 'item.completed'
                                 and self.by_seq[n]['data']['item']['type'] == 'command_execution']
                    if len(witnesses) == 1:
                        command_event = witnesses[0]
                item = command_event.get('data', {}).get('item', {})
                cmd = item.get('command')
                thread = command_event.get('data', {}).get('thread_id') or command_event.get('thread_id')
                overlap = (snap['phase_id'], (thread, item.get('id'))) in self.overlapping
                if (overlap or item.get('type') != 'command_execution' or not cmd or typed_command(cmd)['name'] == 'read'
                        or command_event.get('phase_id') != snap['phase_id']):
                    cmd = None
                before_page = self.page_number(prior['files'], prefix, part) if path in prior['files'] else None
                page = None if deleted else self.page_number(snap['files'], prefix, part)
                versions = []
                for snapshot in (prior, snap):
                    fp, package = fingerprints(snapshot['files'], prefix)
                    versions.append({'sha':raw(snapshot['files'].get(path)), 'fp':fp, 'package':package,
                                     'scope':scope, 'path':path})
                before, after = [self.artifact(scope, path, v['sha']) if v['sha'] else None for v in versions]
                kind = 'delete' if deleted else ('repair' if versions[0]['sha'] else 'create')
                row = {'schema':'pptx-layout-round/v1', 'kind':kind,
                       'page':page, 'before_page':before_page, 'slide_part':part, 'phase':e['stage'],
                       'phase_id':e['phase_id'], 'workspace':scope_token + prefix.rstrip('/'),
                       'patch_seq':command_event.get('seq') or e['seq'],
                       'patch':{'event_seq':command_event.get('seq') if cmd else None, 'command':cmd,
                                'exit_code':item.get('exit_code') if cmd else None, 'slide_xml_before':before,
                                'slide_xml_after':after},
                       'before_snapshot':prior['id'], 'after_snapshot':snap['id'],
                       'gaps':['multi_slide_patch'] if multi_slide else []}
                if multi_slide:
                    row['multi_slide_edit'] = True
                    row['sibling_slide_parts'] = [
                        'ppt/slides/' + sp.rsplit('ppt/slides/', 1)[1] for sp in paths if sp != path
                    ]
                changes.append((row,versions))
        following = {}
        for row, (_, new) in reversed(changes):
            key = (row['phase_id'], new['scope'], new['path'])
            row['next_patch_seq'] = following.get(key, float('inf'))
            following[key] = row['patch_seq']
        for row, (old, new) in changes:
            before = self.reviewed_picture(row, old) or self.picture(old, row, after=False)
            after = self.picture(new, row, after=True)
            row['critique'] = [{'event_seq': seq, 'source': self.by_seq[seq]['kind'],
                                **({'text_ref': self.by_seq[seq]['data']['text_ref']}
                                   if self.by_seq[seq]['data'].get('text_ref') else {})}
                               for seq in self.review(row, before, old)]
            crop = self.observed_crop(row, before)
            if crop:
                before['crop'] = crop
            row['before'] = {**before, 'slide_xml':row['patch']['slide_xml_before']}
            row['after'] = {**after, 'slide_xml':row['patch']['slide_xml_after']}
            gaps = row['gaps']
            if row['kind'] == 'delete':
                row['after']['representation'] = 'deleted_slide_part'
                for key in ('command', 'exit_code'):
                    if row['patch'][key] is None:
                        gaps.append('patch_' + key + '_unbound')
                if row.get('before_page') is None:
                    gaps.append('before_page_order_unbound')
                if not before:
                    gaps.append('before_image_unbound')
                if not row['before']['slide_xml']:
                    gaps.append('before_slide_xml_unbound')
            else:
                if row['page'] is None:
                    gaps.append('page_order_unbound')
                for key in ('command','exit_code','slide_xml_after'):
                    if row['patch'][key] is None:
                        gaps.append('patch_' + key + '_unbound')
                if row['kind'] == 'repair':
                    if row.get('before_page') is None:
                        gaps.append('before_page_order_unbound')
                    if not before:
                        gaps.append('before_image_unbound')
                    if not row['before']['slide_xml']:
                        gaps.append('before_slide_xml_unbound')
                    if not row['critique']:
                        gaps.append('critique_unbound')
                for key in ('artifact_id','render_request_id','author_view_event_seq'):
                    if not after.get(key):
                        gaps.append('after_' + key + '_unbound')
                if row['kind'] == 'create':
                    row['before']['representation'] = 'new_slide_part'
            del row['patch_seq'], row['next_patch_seq']
            yield scrub(row)


def write_layout_rounds(run_root):
    target = Path(run_root) / 'layout-rounds.jsonl'
    body = b''.join((json.dumps(row, ensure_ascii=False) + '\n').encode() for row in LayoutEvidence(run_root).rows())
    atomic_write(target, body)
    return target

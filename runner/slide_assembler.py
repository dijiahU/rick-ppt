"""Assemble a native PresentationML package without rendering its slides."""
from __future__ import annotations

import hashlib
import io
import posixpath as pp
import re
import unicodedata
import zipfile
from urllib.parse import quote, urlsplit

from lxml import etree as ET

from canvas_snapshot import NS
from draft_progress import _target
from office_policy import archive, validate_delivery, xml
from user_pages import CT, relpart

P, A, R = (f'{{{NS[key]}}}' for key in ('p', 'a', 'r'))
PR = '{http://schemas.openxmlformats.org/package/2006/relationships}'
T = '{' + CT + '}'
PRES = 'ppt/presentation.xml'
TYPES = '[Content_Types].xml'
SLIDE_TYPE = 'application/vnd.openxmlformats-officedocument.presentationml.slide+xml'


def _serialize(root):
    return ET.tostring(root, xml_declaration=True, encoding='UTF-8', standalone=True)


def _kind(rel):
    return rel.attrib['Type'].rsplit('/', 1)[-1]


def _external(rel):
    return rel.get('TargetMode', 'Internal').strip().lower() == 'external'


def _relative(owner, part):
    return quote(pp.relpath(part, pp.dirname(owner)), safe="/-._~")


def _number(number, limit):
    if type(number) is not int or not 1 <= number <= limit:
        raise ValueError(f'Page must be an integer between 1 and {limit}')
    return number


class _Package:
    def __init__(self, data):
        validate_delivery(data, single_file=True)
        with archive(data) as z:
            self.parts = {n: z.read(n) for n in z.namelist() if not n.endswith('/')}
        self.rels = {}
        for part, raw in self.parts.items():
            if part.endswith(('.xml', '.rels', '.svg', '.vml')):
                tree = xml(raw)
                if part.endswith('.rels'):
                    ids = set()
                    for rel in tree.iterchildren(PR+'Relationship'):
                        rid = rel.get('Id')
                        if not rid or rid in ids:
                            raise ValueError(f'Duplicate or missing relationship ID in {part}')
                        ids.add(rid)
                        if _external(rel) and _kind(rel) != 'hyperlink':
                            raise ValueError('External dependency must be a hyperlink')
                        if rel.get('TargetMode', 'Internal') not in ('Internal', 'External'):
                            raise ValueError('Invalid relationship target mode')
                    self.rels[part] = tree
        self.types = xml(self.parts[TYPES])
        self.overrides = {e.attrib['PartName'][1:]: e for e in self.types if e.tag == T+'Override'}
        self.defaults = {e.attrib['Extension'].lower(): e.attrib['ContentType']
                         for e in self.types if e.tag == T+'Default'}
        self.pres = xml(self.parts[PRES])
        self.listing = self.pres.find(P+'sldIdLst')
        targets = {r.get('Id'): part for r, part in self.edges(PRES, 'slide')}
        self.slides = [targets[s.attrib[R+'id']] for s in self.listing]
        size = self.pres.find(P+'sldSz')
        self.size = tuple(int(size.attrib[k]) for k in ('cx', 'cy'))

    def edges(self, owner, kind=None):
        for rel in self.rels.get(relpart(owner), ()):
            if rel.tag == PR+'Relationship' and not _external(rel) and (kind is None or _kind(rel) == kind):
                yield rel, _target(owner, rel.attrib['Target'])

    def related(self, owner, kind):
        return next((p for _, p in self.edges(owner, kind)), None)

    def reachable(self, start='', cut=None):
        seen, pending = set(), [start]
        while pending:
            part = pending.pop()
            if part in seen:
                continue
            seen.add(part)
            if part != cut:
                pending.extend(p for _, p in self.edges(part))
        return seen

    def discard(self, names):
        for part in names:
            self.parts.pop(part, None)
            rp = relpart(part)
            self.parts.pop(rp, None)
            self.rels.pop(rp, None)
            if part in self.overrides:
                self.types.remove(self.overrides.pop(part))

    def declare(self, part, content_type):
        node = self.overrides.get(part)
        if node is None:
            node = ET.SubElement(self.types, T+'Override', PartName='/'+part)
            self.overrides[part] = node
        node.set('ContentType', content_type)

    def copy_type(self, source, old, new):
        ext = old.rsplit('.', 1)[-1].lower()
        if old in source.overrides:
            self.declare(new, source.overrides[old].attrib['ContentType'])
        else:
            content_type = source.defaults[ext]
            if ext not in self.defaults:
                ET.SubElement(self.types, T+'Default', Extension=ext, ContentType=content_type)
                self.defaults[ext] = content_type
            elif self.defaults[ext] != content_type or new in self.overrides:
                self.declare(new, content_type)

    def set_rels(self, owner, tree):
        rp = relpart(owner)
        self.parts[rp] = _serialize(tree)
        self.rels[rp] = tree

    def presentation_rel(self, kind, target):
        rels = self.rels[relpart(PRES)]
        ids = {r.get('Id') for r in rels}
        n = 1
        while f'rId{n}' in ids:
            n += 1
        rid = f'rId{n}'
        ET.SubElement(rels, PR+'Relationship', Id=rid, Type=NS['r']+'/'+kind,
                      Target=_relative(PRES, target))
        return rid

    def pack(self):
        self.parts[PRES] = _serialize(self.pres)
        self.set_rels(PRES, self.rels[relpart(PRES)])
        self.parts[TYPES] = _serialize(self.types)
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w') as z:
            for part in sorted(self.parts):
                item = zipfile.ZipInfo(part, date_time=(1980, 1, 1, 0, 0, 0))
                item.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(item, self.parts[part])
        result = out.getvalue()
        validate_delivery(result, single_file=True)
        return result


def _set_fonts(pkg, fonts):
    if not isinstance(fonts, tuple) or len(fonts) != 2 or any(
        not isinstance(v, str) or not v.strip() or len(v) > 128 or
        any(unicodedata.category(c).startswith('C') for c in v) for v in fonts
    ):
        raise ValueError('Expected two safe theme typefaces')
    for part in pkg.parts:
        if pp.dirname(part) != 'ppt/theme' or not part.endswith('.xml'):
            continue
        tree = xml(pkg.parts[part])
        for family in tree.xpath('.//a:majorFont | .//a:minorFont', namespaces=NS):
            for i, tag in enumerate(('latin', 'ea')):
                node = family.find(A+tag)
                if node is None:
                    node = ET.Element(A+tag)
                    family.insert(i, node)
                node.set('typeface', fonts[i])
            hans = family.findall('a:font[@script="Hans"]', NS)
            if not hans:
                node = ET.Element(A+'font', script='Hans')
                ext = family.find(A+'extLst')
                family.insert(len(family) if ext is None else family.index(ext), node)
                hans = [node]
            for node in hans:
                node.set('typeface', fonts[1])
        pkg.parts[part] = _serialize(tree)


def _skeleton(pkg, index, count, fonts):
    source = pkg.slides[index]
    layout = pkg.related(source, 'slideLayout')
    if not layout:
        raise ValueError('Template slide is missing its layout')
    master = pkg.related(layout, 'slideMaster')
    theme = pkg.related(master, 'theme')
    rels = pkg.rels[relpart(PRES)]
    for rel, target in list(pkg.edges(PRES)):
        kind = _kind(rel)
        if kind == 'slide' or kind == 'slideMaster' and target != master:
            rels.remove(rel)
            for node in list(pkg.pres.iter()):
                if node.get(R+'id') == rel.get('Id'):
                    node.getparent().remove(node)
        elif kind == 'theme' and theme:
            rel.set('Target', _relative(PRES, theme))
    for node in pkg.listing[:]:
        pkg.listing.remove(node)
    for node in pkg.pres.findall(P+'custShowLst'):
        pkg.pres.remove(node)

    # The seed may come from a populated page. Keep a passive background
    # and the layout binding, never copy drawing objects or timing targets.
    original = xml(pkg.parts[source])
    slide = ET.Element(P+'sld', nsmap=original.nsmap)
    common = ET.SubElement(slide, P+'cSld')
    bg = original.find('p:cSld/p:bg', NS)
    if bg is not None and not any(k.startswith(R) for n in bg.iter() for k in n.attrib):
        common.append(bg)
    group = ET.SubElement(common, P+'spTree')
    nv = ET.SubElement(group, P+'nvGrpSpPr')
    ET.SubElement(nv, P+'cNvPr', id='1', name='')
    ET.SubElement(nv, P+'cNvGrpSpPr')
    ET.SubElement(nv, P+'nvPr')
    ET.SubElement(group, P+'grpSpPr')
    mapping = original.find(P+'clrMapOvr')
    if mapping is not None:
        slide.append(mapping)
    body = _serialize(slide)
    for i in range(1, count+1):
        part = f'ppt/slides/slide{i}.xml'
        rid = pkg.presentation_rel('slide', part)
        ET.SubElement(pkg.listing, P+'sldId', id=str(255+i), attrib={R+'id': rid})
        pkg.parts[part] = body
        links = ET.Element(PR+'Relationships', nsmap={None: PR[1:-1]})
        ET.SubElement(links, PR+'Relationship', Id='rId1', Type=NS['r']+'/slideLayout',
                      Target=_relative(part, layout))
        pkg.set_rels(part, links)
        pkg.declare(part, SLIDE_TYPE)
    alive = pkg.reachable()
    pkg.discard({n for n in pkg.parts if n != TYPES and not n.endswith('.rels')} - alive)
    if fonts is not None:
        _set_fonts(pkg, fonts)
    if 'docProps/app.xml' in pkg.parts:
        app = xml(pkg.parts['docProps/app.xml'])
        for node in app.findall('{*}Slides'):
            node.text = str(count)
            pkg.parts['docProps/app.xml'] = _serialize(app)
    return pkg.pack()


def init_master_skeleton(blank_pptx: bytes, page_count: int, *,
                         theme_fonts: tuple[str, str] | None = None) -> bytes:
    if not isinstance(blank_pptx, (bytes, bytearray)):
        raise ValueError('blank_pptx must contain Office package bytes')
    _number(page_count, 50)
    return _skeleton(_Package(bytes(blank_pptx)), 0, page_count, theme_fonts)


def make_single_slide_seed(master_bytes: bytes, page: int = 1) -> bytes:
    pkg = _Package(master_bytes)
    return _skeleton(pkg, _number(page, len(pkg.slides))-1, 1, None)


def _shape_ids(raw):
    tree = xml(raw)
    nodes = list(tree.iter(P+'cNvPr'))
    ids = {int(v) for node in nodes if (v := node.get('id', '')).isascii() and v.isdecimal()}
    fresh = max(ids | {0}) + 1
    owners, changed = {}, False
    for node in nodes:
        old = node.get('id')
        ident = int(old) if old and old.isascii() and old.isdecimal() else None
        if ident is None or ident in owners:
            node.set('id', str(fresh))
            fresh += 1
            changed = True
        owners.setdefault(ident, []).append((node.getparent().getparent(), node.get('id')))
    if not changed:
        return raw
    for ref in tree.iter():
        attr = 'id' if ref.tag in (A+'stCxn', A+'endCxn') else 'spid'
        value = ref.get(attr, '')
        if not value.isascii() or not value.isdecimal():
            continue
        candidates = owners.get(int(value), ())
        if len(candidates) <= 1:
            continue
        # Prefer the enclosing shape or AlternateContent branch. The root
        # spTree has a bookkeeping ID but cannot be an animation target.
        ancestors = set(ref.iterancestors())
        shapes = [(owner, new) for owner, new in candidates if owner.tag != P+'spTree']
        best = max(shapes or candidates, key=lambda item:
                   (item[0] in ancestors, len(ancestors.intersection(item[0].iterancestors()))))
        ref.set(attr, best[1])
    return _serialize(tree)


def _master_theme(pkg, layout):
    master = pkg.related(layout, 'slideMaster')
    return pkg.parts.get(pkg.related(master, 'theme')) if master else None


def _same_family(src, layout, dst, candidate):
    """Match an already imported layout, including its master, theme and artwork."""
    todo, seen = [(layout, candidate)], set()
    while todo:
        left, right = todo.pop()
        if (left, right) in seen:
            continue
        seen.add((left, right))
        a, b = src.parts[left], dst.parts[right]
        if a != b:
            if not left.endswith('.xml') or not right.endswith('.xml'):
                return False
            trees = [xml(raw) for raw in (a, b)]
            if any(tree.tag != P+'sldMaster' for tree in trees):
                return False
            for tree in trees:
                for node in tree.iter(P+'sldLayoutId'):
                    node.attrib.pop('id', None)
            if ET.tostring(trees[0], method='c14n') != ET.tostring(trees[1], method='c14n'):
                return False
        def relations(pkg, owner):
            return {r.attrib['Id']: r for r in pkg.rels.get(relpart(owner), ()) if r.tag == PR+'Relationship'}
        first, second = relations(src, left), relations(dst, right)
        if first.keys() != second.keys():
            return False
        for rid, original in first.items():
            other = second[rid]
            if original.get('Type') != other.get('Type') or _external(original) != _external(other):
                return False
            old, new = original.attrib['Target'], other.attrib['Target']
            if _external(original):
                if old != new:
                    return False
            elif urlsplit(old).fragment != urlsplit(new).fragment:
                return False
            else:
                todo.append((_target(left, old), _target(right, new)))
    return True


def _register_master(pkg, part, kind):
    if any(target == part for _, target in pkg.edges(PRES, kind)):
        return
    short = 'sldMaster' if kind == 'slideMaster' else 'notesMaster'
    listing = pkg.pres.find(P+short+'IdLst')
    if listing is None:
        listing = ET.Element(P+short+'IdLst')
        index = 1 if kind == 'notesMaster' and pkg.pres.find(P+'sldMasterIdLst') is not None else 0
        pkg.pres.insert(index, listing)
    attrs = {R+'id': pkg.presentation_rel(kind, part)}
    if kind == 'slideMaster':
        # Layout IDs and master IDs share the presentation's high ID range.
        used = [int(n.get('id')) for n in listing]
        for _, owner in pkg.edges(PRES, kind):
            if owner != part:
                used.extend(int(n.attrib['id']) for n in xml(pkg.parts[owner]).iter(P+'sldLayoutId'))
        number = max([2147483647, *used]) + 1
        attrs['id'] = str(number)
        master = xml(pkg.parts[part])
        for i, node in enumerate(master.iter(P+'sldLayoutId'), number+1):
            node.set('id', str(i))
        pkg.parts[part] = _serialize(master)
    ET.SubElement(listing, P+short+'Id', attrib=attrs)


def _layout_rels_only_master(pkg, layout):
    rels = [r for r in pkg.rels.get(relpart(layout), ()) if r.tag == PR + 'Relationship']
    return len(rels) == 1 and (rels[0].get('Type') or '').endswith('/slideMaster')


def _same_master_surface(src, src_layout, dst, dst_layout):
    sm, dm = src.related(src_layout, 'slideMaster'), dst.related(dst_layout, 'slideMaster')
    if not sm or not dm:
        return False
    st, dt = xml(src.parts[sm]), xml(dst.parts[dm])
    for tag in ('p:cSld', 'p:clrMap', 'p:txStyles'):
        sc, dc = st.find(tag, NS), dt.find(tag, NS)
        if sc is None or dc is None:
            if sc is not dc:
                return False
        elif ET.tostring(sc, method='c14n') != ET.tostring(dc, method='c14n'):
            return False
    def non_layout_theme(pkg, master):
        items = []
        for r in pkg.rels.get(relpart(master), ()):
            if r.tag != PR + 'Relationship':
                continue
            rtype = r.get('Type') or ''
            if rtype.endswith(('/slideLayout', '/theme')):
                continue
            target = r.attrib.get('Target', '')
            if _external(r):
                items.append((rtype, 'External', target.encode()))
            else:
                part = pp.normpath(pp.join(pp.dirname(master), urlsplit(target).path))
                items.append((rtype, 'Internal', pkg.parts.get(part, b'')))
        return sorted(items)
    if non_layout_theme(src, sm) != non_layout_theme(dst, dm):
        return False
    st_raw, dt_raw = _master_theme(src, src_layout), _master_theme(dst, dst_layout)
    if st_raw == dt_raw:
        return True
    if not st_raw or not dt_raw:
        return False
    st_xml, dt_xml = xml(st_raw), xml(dt_raw)
    for tree in (st_xml, dt_xml):
        for fs in list(tree.iter(A + 'fontScheme')):
            parent = fs.getparent()
            if parent is not None:
                parent.remove(fs)
    return ET.tostring(st_xml, method='c14n') == ET.tostring(dt_xml, method='c14n')


def graft_single_slide(master_bytes: bytes, page_bytes: bytes, target_page: int, *,
                       source_page: int = 1, namespace_prefix: str | None = None) -> bytes:
    dst, src = _Package(master_bytes), _Package(page_bytes)
    target = dst.slides[_number(target_page, len(dst.slides))-1]
    source = src.slides[_number(source_page, len(src.slides))-1]
    if any(abs(a - b) > 1000 for a, b in zip(dst.size, src.size)):
        raise ValueError('Slide size mismatch')
    if namespace_prefix is not None and not isinstance(namespace_prefix, str):
        raise ValueError('Invalid namespace prefix')
    prefix = namespace_prefix or f'p{target_page:02d}'
    if not re.fullmatch(r'[a-z0-9_-]{1,24}', prefix):
        raise ValueError('Invalid namespace prefix')
    layout, own_layout = src.related(source, 'slideLayout'), dst.related(target, 'slideLayout')
    if layout is None:
        raise ValueError('Source slide has no layout')
    reuse = bool(own_layout and src.parts[layout] == dst.parts[own_layout] and (
        _same_family(src, layout, dst, own_layout)
        or (_layout_rels_only_master(src, layout) and _layout_rels_only_master(dst, own_layout)
            and _same_master_surface(src, layout, dst, own_layout))
    ))
    if not reuse:
        for _, master in dst.edges(PRES, 'slideMaster'):
            existing = next((p for _, p in dst.edges(master, 'slideLayout')
                             if dst.parts[p] == src.parts[layout] and _same_family(src, layout, dst, p)), None)
            if existing:
                own_layout, reuse = existing, True
                break
    protected = dst.reachable(cut=target)
    if reuse:
        protected.update(dst.reachable(own_layout))
    # Remove exactly the outgoing dependencies that lose their last owner.
    dst.discard(dst.reachable(target) - protected)
    mapped = {source: target}
    if reuse:
        mapped[layout] = own_layout
    registered = {}
    allocated = {part.casefold() for part in dst.parts}

    def destination(part, kind):
        if part in mapped:
            return mapped[part]
        if kind == 'slide' or part in src.slides:
            if part not in src.slides or src.slides.index(part) >= len(dst.slides):
                raise ValueError('Slide navigation target is unavailable')
            other = dst.slides[src.slides.index(part)]
            if other == target:
                raise ValueError('Source navigation collapses onto its own destination')
            return other
        if part not in src.parts:
            raise ValueError(f'Missing source part {part}')
        if kind == 'notesMaster' and (existing := dst.related(PRES, kind)):
            return existing
        if kind == 'theme' and dst.parts.get(part) == src.parts[part] and relpart(part) not in src.parts:
            return part
        if kind == 'notesSlide':
            new = f'ppt/notesSlides/notesSlide{target_page}.xml'
            if new.casefold() in allocated:
                raise ValueError('Notes slot is already referenced by another page')
        else:
            directory = pp.dirname(part)
            basename = re.sub(r'[^a-zA-Z0-9_.-]', '_', pp.basename(part))
            digest = hashlib.sha256(src.parts[part]).hexdigest()[:12]
            new = pp.join(directory, f'{prefix}-{digest}-{basename}')
            salt = 0
            while new.casefold() in allocated:
                salt += 1
                digest = hashlib.sha256(f'{part}:{salt}:{digest}'.encode()).hexdigest()[:12]
                new = pp.join(directory, f'{prefix}-{digest}-{basename}')
        mapped[part] = new
        allocated.add(new.casefold())
        copy(part, new)
        if kind in ('notesMaster', 'slideMaster'):
            registered[new] = kind
        return new

    def copy(old, new):
        dst.parts[new] = _shape_ids(src.parts[old]) if old == source else src.parts[old]
        dst.copy_type(src, old, new)
        rp = relpart(old)
        if rp not in src.parts:
            return
        links = xml(src.parts[rp])
        for rel in links.iterchildren(PR+'Relationship'):
            if _external(rel):
                continue
            raw = rel.attrib['Target']
            part = _target(old, raw)
            if old.startswith('ppt/notesSlides/') and _kind(rel) == 'slide':
                new_target = target
            else:
                new_target = destination(part, _kind(rel))
            fragment = urlsplit(raw).fragment
            rel.set('Target', _relative(new, new_target) + ('#'+fragment if fragment else ''))
        dst.set_rels(new, links)

    copy(source, target)
    for part, kind in registered.items():
        _register_master(dst, part, kind)
    return dst.pack()


def extract_used_media(pptx_bytes: bytes, *, exclude_pages: set[int] | frozenset[int] = frozenset()) -> list[dict]:
    pkg = _Package(pptx_bytes)
    result = []
    for page, slide in enumerate(pkg.slides, 1):
        if page in exclude_pages:
            continue
        pending, visited, media = [slide], set(), set()
        while pending:
            part = pending.pop()
            if part in visited:
                continue
            visited.add(part)
            if part.startswith('ppt/media/'):
                media.add(part)
                continue
            if part.endswith(('.xml', '.vml', '.svg')):
                used = {v for n in xml(pkg.parts[part]).iter() for k, v in n.attrib.items()
                        if k.startswith(R) or k == '{urn:schemas-microsoft-com:office:office}relid'}
            else:
                used = set()
            for rel, dep in pkg.edges(part):
                if (rel.get('Id') in used and
                    _kind(rel) not in ('slideLayout', 'slideMaster', 'theme', 'notesSlide', 'notesMaster', 'slide')):
                    pending.append(dep)
        for part in sorted(media):
            raw = pkg.parts[part]
            result.append(dict(page=page, file=part, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw)))
    return result

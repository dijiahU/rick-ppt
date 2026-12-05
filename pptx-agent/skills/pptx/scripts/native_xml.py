"""Insert one passive native DrawingML object in a slide."""
import re
from lxml import etree as E
if __package__:
    from .native_ooxml import (P, A, R, C, EMU, page, scoped, write, handle, next_id, transform,
                              SHAPE_ORDER, RUN_ORDER, BLIP_ORDER, order_rank, node)
else:
    from native_ooxml import (P, A, R, C, EMU, page, scoped, write, handle, next_id, transform,
                              SHAPE_ORDER, RUN_ORDER, BLIP_ORDER, order_rank, node)
if __package__:
    from .pptx_core.relationships import relationships
else:
    from pptx_core.relationships import relationships

PREFIXES = dict(p=P, a=A, r=R, c=C, a14='http://schemas.microsoft.com/office/drawing/2010/main',
                m='http://schemas.openxmlformats.org/officeDocument/2006/math')
OBJECTS = {f'{{{P}}}{k}' for k in ('sp', 'grpSp', 'cxnSp', 'graphicFrame', 'pic')}
PROPERTIES = {f'{{{P}}}spPr': SHAPE_ORDER, f'{{{A}}}rPr': RUN_ORDER, f'{{{A}}}blip': BLIP_ORDER}
REL_TYPES = {
    (f'{{{A}}}blip', 'embed'): {R + '/image'},
    (f'{{{C}}}chart', 'id'): {R + '/chart'},
    (f'{{{A}}}hlinkClick', 'id'): {R + '/hyperlink', R + '/slide'},
    (f'{{{A}}}hlinkMouseOver', 'id'): {R + '/hyperlink', R + '/slide'},
}


def _fragment(xml):
    if not isinstance(xml, str) or len(xml.encode('utf-8')) > 256 * 1024:
        raise ValueError('XML fragment must be text within 256 KiB')
    if re.search(r'<!\s*(DOCTYPE|ENTITY)', xml, re.I):
        raise ValueError('XML declarations of entities and DTDs are forbidden')
    declarations = ' '.join(f'xmlns:{p}="{ns}"' for p, ns in PREFIXES.items())
    parser = E.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, load_dtd=False,
                         remove_comments=True)
    try:
        wrapper = E.fromstring(f'<wrapper {declarations}>{xml}</wrapper>'.encode(), parser)
    except E.XMLSyntaxError as exc:
        raise ValueError('Invalid native XML fragment') from exc
    if (len(wrapper) != 1 or wrapper[0].tag not in OBJECTS or
            (wrapper.text or '').strip() or (wrapper[0].tail or '').strip()):
        raise ValueError('Supply one native DrawingML object')
    return wrapper[0]


def _passive(fragment, links):
    for el in fragment.iter():
        if not isinstance(el.tag, str):
            raise ValueError('XML processing instructions are forbidden')
        q = E.QName(el)
        if q.namespace not in PREFIXES.values() or q.localname.lower() in (
                'oleobj', 'control', 'contentpart', 'vbadatapart', 'macro', 'cmd', 'externaldata'):
            raise ValueError('Unsafe native XML element')
        for key, value in el.attrib.items():
            attr = E.QName(key)
            if (attr.localname.lower() in ('macro', 'href', 'action', 'onaction') or
                    (attr.localname.lower() == 'targetmode' and value.strip().lower() == 'external') or
                    re.match(r'(?:javascript|file|vbscript):', ''.join(value.split()), re.I)):
                raise ValueError('Unsafe link or macro in native XML')
            if attr.namespace == R:
                rel = links.get(value)
                allowed = REL_TYPES.get((el.tag, attr.localname))
                if not allowed or not rel or rel['external'] or rel['type'] not in allowed:
                    raise ValueError('Unsafe or missing slide relationship')


def _remap(fragment, first):
    objects = [el for el in fragment.iter() if el.tag in OBJECTS]
    mapping = {}
    for ident, obj in enumerate(objects, first):
        props = obj.findall(f'*/{{{P}}}cNvPr')
        if len(props) != 1:
            raise ValueError('Each native object needs its own cNvPr')
        old = props[0].get('id')
        if old is not None:
            if old in mapping:
                raise ValueError('Ambiguous duplicate object id in XML')
            mapping[old] = str(ident)
        props[0].set('id', str(ident))
    if sum(1 for _ in fragment.iter(f'{{{P}}}cNvPr')) != len(objects):
        raise ValueError('Unexpected object properties in native XML')
    for el in fragment.iter(f'{{{A}}}stCxn', f'{{{A}}}endCxn'):
        if el.get('id') in mapping:
            el.set('id', mapping[el.get('id')])


def _box(fragment, box):
    kind = E.QName(fragment).localname
    holder = fragment if kind == 'graphicFrame' else fragment.find(
        f'{{{P}}}' + ('grpSpPr' if kind == 'grpSp' else 'spPr'))
    if holder is None:
        raise ValueError('Native object lacks shape properties for box')
    ns = P if kind == 'graphicFrame' else A
    old = holder.find(f'{{{ns}}}xfrm')
    xf = transform(holder, box, ns)
    if old is not None:
        xf.attrib.update(old.attrib)
        for child in list(old):
            if child.tag not in (f'{{{A}}}off', f'{{{A}}}ext'):
                xf.append(child)
        holder.replace(old, xf)
    elif kind == 'graphicFrame':
        holder.insert(1, xf)
    else:
        holder.insert(0, xf)
    if kind == 'grpSp' and xf.find(f'{{{A}}}chExt') is None:
        if xf.find(f'{{{A}}}chOff') is None:
            node(xf, A, 'chOff', x=0, y=0)
        node(xf, A, 'chExt', cx=round(box[2]*EMU), cy=round(box[3]*EMU))


def add_xml(workspace, number, xml, *, layer='front', name=None, box=None):
    fragment = _fragment(xml)
    root, path, tree, shapes = page(workspace, number)
    links = {rel['id']: rel for rel in relationships(root, path.relative_to(root).as_posix())}
    _passive(fragment, links)
    ident = next_id(tree)
    _remap(fragment, ident)
    if name is not None:
        if not isinstance(name, str) or not name.strip():
            raise ValueError('Name the native XML object')
        fragment.find(f'*/{{{P}}}cNvPr').set('name', name)
    if box is not None:
        _box(fragment, box)
    for el in fragment.iter(*PROPERTIES):
        el[:] = sorted(el, key=lambda child: order_rank(child, PROPERTIES[el.tag]))
    ext = shapes.find(f'{{{P}}}extLst')
    front = len(shapes) if ext is None else shapes.index(ext)
    if layer == 'front':
        index = front
    elif layer == 'back':
        index = 2
    elif type(layer) is int and layer >= 2:
        index = min(layer, front)
    else:
        raise ValueError('layer must be front, back or an integer >= 2')
    shapes.insert(index, fragment)
    write(path, tree)
    return handle(workspace, number, ident)

"""Shared DrawingML primitives and schema ordering."""
import math
import os
import posixpath
import re
import uuid
from pathlib import Path
from lxml import etree as E

P='http://schemas.openxmlformats.org/presentationml/2006/main'
A='http://schemas.openxmlformats.org/drawingml/2006/main'
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
C='http://schemas.openxmlformats.org/drawingml/2006/chart'
PKG='http://schemas.openxmlformats.org/package/2006/relationships'
CT='http://schemas.openxmlformats.org/package/2006/content-types'
EMU=914400


def node(parent, ns, tag, **attrs):
    child = E.SubElement(parent, f'{{{ns}}}{tag}', {k: str(v) for k, v in attrs.items()})
    if parent.tag == f'{{{P}}}spTree' and tag != 'extLst':
        ext = parent.find(f'{{{P}}}extLst')
        if ext is not None:
            ext.addprevious(child)
    return child
def write(path,tree):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    pending=path.with_name('.'+path.name+'.'+uuid.uuid4().hex+'.pending')
    try:
        pending.write_bytes(E.tostring(tree,encoding='UTF-8',xml_declaration=True,standalone=True))
        os.replace(pending,path)
    finally:pending.unlink(missing_ok=True)
def parse(path):return E.parse(str(path),E.XMLParser(resolve_entities=False,no_network=True))
def color(value):
    if not isinstance(value,str) or not re.fullmatch(r'[0-9A-Fa-f]{6}',value):raise ValueError('Specify a six-digit RGB color')
    return value.upper()
def solid(parent, value, opacity=1.0):
    rgb = node(node(parent, A, 'solidFill'), A, 'srgbClr', val=color(value))
    if opacity < 1:
        node(rgb, A, 'alpha', val=round(opacity * 100000))

def _bounded(value, field, low, high):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError(f'{field} must be a number between {low} and {high}')
    return value

def scoped(root,relative):
    root=Path(root).resolve(strict=True);path=root/relative
    if not path.resolve().is_relative_to(root):raise ValueError('Path escaped native workspace')
    current=root
    for part in Path(relative).parts:
        current=current/part
        if current.is_symlink():raise ValueError('Native workspace symlink is forbidden')
    return path

def page(workspace,number):
    root=Path(workspace).resolve(strict=True);pres=parse(scoped(root,'ppt/presentation.xml'))
    slides=pres.findall('{'+P+'}sldIdLst/{'+P+'}sldId')
    if not 1<=number<=len(slides):raise ValueError('Slide number out of range')
    rid=slides[number-1].get('{'+R+'}id');rels=parse(scoped(root,'ppt/_rels/presentation.xml.rels'))
    rel=next(r for r in rels.getroot() if r.get('Id')==rid)
    if rel.get('TargetMode')=='External':raise ValueError('External slide forbidden')
    target=rel.get('Target');part=posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('ppt',target))
    path=scoped(root,part);tree=parse(path);shapes=tree.find('{'+P+'}cSld/{'+P+'}spTree')
    if shapes is None:raise ValueError('Slide has no object tree')
    return root,path,tree,shapes

def transform(parent,box,ns=A):
    if len(box)!=4 or not all(math.isfinite(x) for x in box) or min(box[2:])<=0:raise ValueError('Invalid native object box')
    x,y,w,h=box;xf=node(parent,ns,'xfrm');node(xf,A,'off',x=round(x*EMU),y=round(y*EMU));node(xf,A,'ext',cx=round(w*EMU),cy=round(h*EMU));return xf

def next_id(tree):return max((int(n.get('id')) for n in tree.iter('{'+P+'}cNvPr')),default=1)+1

def handle(workspace,number,ident):
    return {'workspace':str(Path(workspace).resolve()),'slide':number,'shape_id':int(ident)}

def target(workspace,number,value):
    if isinstance(value,dict):
        if value.get('workspace')!=str(Path(workspace).resolve()) or value.get('slide')!=number:
            raise ValueError('Native handle belongs to a different workspace or slide')
        value=value.get('shape_id')
    if type(value) is not int or value<=0:raise ValueError('Use a returned native handle or positive object ID')
    return value

def relations(root,path):
    relpath=path.parent/'_rels'/(path.name+'.rels')
    return relpath,parse(relpath) if relpath.exists() else E.ElementTree(E.Element('{'+PKG+'}Relationships',nsmap={None:PKG}))

FILLS = ('noFill', 'solidFill', 'gradFill', 'blipFill', 'pattFill', 'grpFill')
# ECMA-376 child sequences (fills share one slot); PowerPoint rejects out-of-order children.
SHAPE_ORDER = ('xfrm', 'custGeom', 'prstGeom', FILLS, 'ln', 'effectLst', 'effectDag', 'scene3d', 'sp3d', 'extLst')
RUN_ORDER = ('ln', FILLS, 'effectLst', 'effectDag', 'highlight', 'uLnTx', 'uLn', 'uFillTx', 'uFill',
             'latin', 'ea', 'cs', 'sym', 'hlinkClick', 'hlinkMouseOver', 'rtl', 'extLst')
# CT_Blip has a repeatable effect choice followed by extLst. Effect order is significant.
BLIP_ORDER = ('extLst',)


def order_rank(el, order):
    name = E.QName(el).localname
    return next((i for i, slot in enumerate(order)
                 if name in (slot if isinstance(slot, tuple) else (slot,))), -1)


def _place(parent, child, order):
    rank = order_rank(child, order)
    later = next((c for c in parent if isinstance(c.tag, str) and order_rank(c, order) > rank), None)
    if later is None:
        parent.append(child)
    else:
        later.addprevious(child)
    return child


def cover_crop(source_aspect, frame_aspect, focus):
    keep, point, before, after = ((frame_aspect / source_aspect, focus[0], 'l', 'r')
                                 if source_aspect > frame_aspect else
                                 (source_aspect / frame_aspect, focus[1], 't', 'b'))
    cut = 1 - keep
    start = min(max(point - keep / 2, 0), cut)
    return {before: round(start * 100000), after: round((cut - start) * 100000)}

PICTURE_SHAPES = ('rect', 'ellipse', 'roundRect', 'parallelogram', 'triangle', 'diamond', 'hexagon',
                  'round2SameRect', 'snip1Rect')

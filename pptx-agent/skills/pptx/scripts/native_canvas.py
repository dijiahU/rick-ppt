"""Native text metrics, image layering and editable one-unit bar charts.

No slide templates, card backgrounds, automatic font shrinking or style defaults.
Choose composition yourself; snapshot, validate, render and inspect afterward.
"""
import argparse
from functools import lru_cache
import io
import json
import math
import os
from pathlib import Path
import posixpath
import re
import shutil
import uuid
import unicodedata
import zipfile
from lxml import etree as E
from PIL import Image,ImageFont

if __package__:
    from .native_ooxml import (P, A, R, C, PKG, CT, EMU, node, write, parse, color, solid, _bounded,
                              scoped, page, transform, next_id, handle, target, relations)
else:
    from native_ooxml import (P, A, R, C, PKG, CT, EMU, node, write, parse, color, solid, _bounded,
                              scoped, page, transform, next_id, handle, target, relations)
SHAPE_GEOMETRIES = ('rect', 'roundRect', 'ellipse', 'triangle', 'diamond')
LINE_DASHES = ('solid', 'dash', 'dot', 'dashDot', 'lgDash', 'lgDashDot')
# Shared batch-interface metadata; these are allowed fields, not chosen values.
BATCH_STYLE_FIELDS = {
    'text': {'font_file', 'index', 'latin_font', 'latin_index', 'size', 'ink', 'padding', 'align', 'valign',
             'line_spacing', 'tracking', 'space_after', 'rotate'},
    'shape': {'fill', 'stroke', 'line_width', 'gradient', 'corner_radius', 'fill_opacity',
              'stroke_opacity', 'dash', 'shadow'},
    'connector': {'ink', 'line_width', 'style', 'bend', 'arrow_size', 'start_arrow', 'dash'},
    'path': {'fill', 'stroke', 'line_width', 'arrow_size', 'dash', 'fill_opacity', 'stroke_opacity'},
    'icon': {'ink', 'line_scale'},
    'image': {'fit', 'shape', 'corner_radius', 'opacity', 'soft_edge', 'rotate', 'compress'},
    'table': {'font_file', 'index', 'latin_font', 'latin_index', 'font_size', 'header_size', 'text_ink',
              'header_ink', 'header_fill', 'row_fills', 'border_ink', 'border_width', 'border_style',
              'align', 'cell_padding'},
    'chart': {'font_family', 'east_asian_font_family', 'font_size', 'grid_ink', 'axis_ink', 'text_ink',
              'show_values', 'show_legend', 'horizontal', 'smooth', 'marker'},
    'bars': {'font_family', 'east_asian_font_family', 'font_size'},
}
def _validate_opacities(fill, stroke, fill_opacity, stroke_opacity):
    _bounded(fill_opacity, 'fill_opacity', 0, 1)
    _bounded(stroke_opacity, 'stroke_opacity', 0, 1)
    if fill_opacity != 1 and fill is None:
        raise ValueError('fill_opacity requires a solid fill')
    if stroke_opacity != 1 and stroke is None:
        raise ValueError('stroke_opacity requires a stroke')

def _outer_shadow(parent, shadow):
    if not isinstance(shadow, dict) or shadow.keys() - {'blur_pt', 'dist_pt', 'angle_deg', 'color', 'opacity'}:
        raise ValueError('shadow must be an object with supported shadow fields')
    blur = _bounded(shadow.get('blur_pt', 14.0), 'blur_pt', 0.5, 48)
    dist = _bounded(shadow.get('dist_pt', 4.0), 'dist_pt', 0, 36)
    angle = _bounded(shadow.get('angle_deg', 90.0), 'angle_deg', 0, 360)
    opacity = _bounded(shadow.get('opacity', 0.08), 'shadow opacity', 0.01, 0.5)
    rgb = color(shadow.get('color', '0F172A'))
    outer = node(node(parent, A, 'effectLst'), A, 'outerShdw', blurRad=round(blur * 12700),
                 dist=round(dist * 12700), dir=round((angle % 360) * 60000) % 21600000, algn='ctr', rotWithShape='0')
    node(node(outer, A, 'srgbClr', val=rgb), A, 'alpha', val=round(opacity * 100000))

def _linear_gradient(parent, gradient):
    if not isinstance(gradient, dict):
        raise ValueError('gradient must be an object')
    angle = gradient.get('angle', 0)
    if type(angle) not in (int, float) or not 0 <= angle <= 359:
        raise ValueError('gradient angle must be between 0 and 359')
    if 'stops' in gradient:
        stops = gradient['stops']
        if set(gradient) - {'angle', 'stops'} or not isinstance(stops, list) or not 2 <= len(stops) <= 8:
            raise ValueError('gradient needs 2–8 stops and an optional angle')
    else:
        if not {'from', 'to'} <= gradient.keys() or set(gradient) - {'from', 'to', 'from_opacity', 'to_opacity', 'angle'}:
            raise ValueError('gradient needs from and to colors')
        stops = [{'pos': pos, 'color': gradient[key], 'opacity': gradient.get(key + '_opacity', 1)}
                 for pos, key in ((0, 'from'), (100, 'to'))]
    fill = node(parent, A, 'gradFill', rotWithShape='1')
    stop_list = node(fill, A, 'gsLst')
    validated = []
    for stop in stops:
        if not isinstance(stop, dict) or set(stop) - {'pos', 'color', 'opacity'}:
            raise ValueError('Each gradient stop needs a position and color')
        pos, opacity = stop.get('pos'), stop.get('opacity', 1)
        if type(pos) not in (int, float) or not 0 <= pos <= 100:
            raise ValueError('Gradient stop position must be between 0 and 100')
        if type(opacity) not in (int, float) or not 0 <= opacity <= 1:
            raise ValueError('Gradient stop opacity must be between 0 and 1')
        validated.append((pos, color(stop.get('color')), opacity))
    for pos, rgb, opacity in sorted(validated, key=lambda stop: stop[0]):
        rgb_node = node(node(stop_list, A, 'gs', pos=round(pos * 1000)), A, 'srgbClr', val=rgb)
        node(rgb_node, A, 'alpha', val=round(opacity * 100000))
    node(fill, A, 'lin', ang=round((angle % 360) * 60000) % 21600000, scaled='1')


def add_shape(workspace,number,box,*,geometry,fill,stroke,line_width,name,gradient=None,
              corner_radius=None,fill_opacity=1.0,stroke_opacity=1.0,dash='solid',shadow=None):
    # Every visual choice is explicit. A semantic object need not be a card.
    if geometry not in SHAPE_GEOMETRIES:raise ValueError('Unsupported explicit geometry')
    if gradient is not None and fill is not None:
        raise ValueError('Choose either fill or gradient, not both')
    if corner_radius is not None:
        if geometry != 'roundRect':
            raise ValueError('corner_radius requires roundRect geometry')
        _bounded(corner_radius, 'corner_radius', 0, 0.5)
    _validate_opacities(fill, stroke, fill_opacity, stroke_opacity)
    if dash not in LINE_DASHES or (dash != 'solid' and stroke is None):
        raise ValueError('Non-solid dashes require a supported dash and a visible stroke')
    if fill is not None:color(fill)
    if stroke is not None:color(stroke)
    if not math.isfinite(line_width) or line_width<=0:raise ValueError('Positive line width required')
    if not isinstance(name,str) or not name.strip():raise ValueError('Name the native object')
    _,path,tree,shapes=page(workspace,number);ident=next_id(tree)
    sp=node(shapes,P,'sp');nv=node(sp,P,'nvSpPr');node(nv,P,'cNvPr',id=ident,name=name);node(nv,P,'cNvSpPr');node(nv,P,'nvPr')
    pr=node(sp,P,'spPr');transform(pr,box)
    adjustments = node(node(pr, A, 'prstGeom', prst=geometry), A, 'avLst')
    if corner_radius is not None:
        node(adjustments, A, 'gd', name='adj', fmla=f'val {round(corner_radius * 100000)}')
    if gradient is not None:
        _linear_gradient(pr, gradient)
    elif fill is not None:
        solid(pr, fill, fill_opacity)
    else:
        node(pr, A, 'noFill')
    ln=node(pr,A,'ln',w=round(line_width*12700))
    solid(ln,stroke,stroke_opacity) if stroke is not None else node(ln,A,'noFill')
    if dash != 'solid':
        node(ln, A, 'prstDash', val='sysDot' if dash == 'dot' else dash)
        node(ln, A, 'round')
    if shadow is not None:
        _outer_shadow(pr, shadow)
    write(path,tree);return handle(workspace,number,ident)

def add_path(workspace,number,box,commands,*,path_size,fill,stroke,line_width,name,
             dash='solid',start_arrow='none',end_arrow='none',fill_opacity=1.0,stroke_opacity=1.0,arrow_size='med'):
    """Native editable freeform in explicit local coordinates, not an image trace.

    M/L/Q/C/Z mean move, line, quadratic/cubic Bezier and close. Open arrows are
    fixed paths; use add_connector for actual node endpoint binding.
    """
    def numbers(values,count):
        if (not isinstance(values,(list,tuple)) or len(values)!=count or
                any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>1_000_000 for v in values)):
            raise ValueError('Path coordinates must be bounded finite numbers')
    numbers(path_size,2)
    if min(path_size)<.001:raise ValueError('Local path_size must be at least .001 per axis')
    numbers(box,4)
    if min(box[2:])<=0:raise ValueError('Positive native path box required')
    if not isinstance(name,str) or not name.strip():raise ValueError('Name the native path')
    _validate_opacities(fill, stroke, fill_opacity, stroke_opacity)
    if fill is not None:color(fill)
    if stroke is not None:color(stroke)
    if type(line_width) not in (int,float) or not math.isfinite(line_width) or line_width<=0:
        raise ValueError('Positive path line_width required')
    if dash not in LINE_DASHES:
        raise ValueError('Unsupported explicit path dash')
    if start_arrow not in ('none','triangle','stealth','diamond','oval','arrow') or end_arrow not in ('none','triangle','stealth','diamond','oval','arrow'):
        raise ValueError('Unsupported explicit path arrow')
    if stroke is None and (start_arrow!='none' or end_arrow!='none'):
        raise ValueError('Arrows require a visible path stroke')
    if not isinstance(commands,list) or not 2<=len(commands)<=4096:
        raise ValueError('Supply 2–4096 explicit path commands')
    arity={'M':2,'L':2,'Q':4,'C':6,'Z':0};active=False;segments=0
    for command in commands:
        if not isinstance(command,list) or not command or not isinstance(command[0],str) or command[0] not in arity:
            raise ValueError('Use path commands M/L/Q/C/Z')
        kind=command[0];numbers(command[1:],arity[kind])
        if kind=='M':active=True
        elif not active:raise ValueError('Each subpath starts with M')
        else:
            if kind!='Z':segments+=1
            if kind=='Z':active=False
    if not segments:raise ValueError('A path needs a line, curve or closed contour')
    _,path,tree,shapes=page(workspace,number);ident=next_id(tree)
    sp=node(shapes,P,'sp');nv=node(sp,P,'nvSpPr');node(nv,P,'cNvPr',id=ident,name=name);node(nv,P,'cNvSpPr');node(nv,P,'nvPr')
    pr=node(sp,P,'spPr');transform(pr,box);geom=node(pr,A,'custGeom')
    for tag in ('avLst','gdLst','ahLst','cxnLst'):node(geom,A,tag)
    node(geom,A,'rect',l='0',t='0',r='r',b='b')
    local=node(node(geom,A,'pathLst'),A,'path',w=round(path_size[0]*1000),h=round(path_size[1]*1000),
               fill='none' if fill is None else 'norm',stroke='0' if stroke is None else '1')
    tags={'M':'moveTo','L':'lnTo','Q':'quadBezTo','C':'cubicBezTo','Z':'close'}
    for command in commands:
        segment=node(local,A,tags[command[0]])
        for n in range(1,len(command),2):node(segment,A,'pt',x=round(command[n]*1000),y=round(command[n+1]*1000))
    solid(pr,fill,fill_opacity) if fill is not None else node(pr,A,'noFill')
    ln=node(pr,A,'ln',w=round(line_width*12700),cap='rnd')
    solid(ln,stroke,stroke_opacity) if stroke is not None else node(ln,A,'noFill')
    node(ln,A,'prstDash',val='sysDot' if dash=='dot' else dash);node(ln,A,'round')
    _line_ends(ln, start_arrow, end_arrow, arrow_size)
    write(path,tree);return handle(workspace,number,ident)

def add_icon(workspace,number,icon,box,*,ink,name,task_root=None,line_scale=1.0):
    """Library icon (assets/icons/*.json from pptx_icons) as native editable paths.

    Keeps the icon's aspect ratio centred in box; recolour with ink. Line icons
    scale their stroke with size (line_scale adjusts it). Several layers become
    one named group. Returns the icon's handle.
    """
    source=Path(icon).resolve(strict=True);task_root=Path(task_root or Path.cwd()).resolve()
    if not source.is_relative_to(task_root):raise ValueError('Icon must be task-scoped')
    if source.stat().st_size>2_000_000:raise ValueError('Icon file too large')
    data=json.loads(source.read_text())
    if not isinstance(data,dict) or data.get('schema')!='native-icon/v1':raise ValueError('Use an icon file returned by pptx_icons')
    vw,vh=data['viewbox'];layers=data['layers']
    if not (isinstance(layers,list) and 1<=len(layers)<=16):raise ValueError('Invalid icon layers')
    color(ink)
    if len(box)!=4 or not all(math.isfinite(v) for v in box) or min(box[2:])<=0:raise ValueError('Invalid icon box')
    if type(line_scale) not in (int,float) or not .2<=line_scale<=5:raise ValueError('line_scale must be 0.2–5')
    x,y,w,h=box;scale=min(w/vw,h/vh);fw,fh=vw*scale,vh*scale;fitted=[x+(w-fw)/2,y+(h-fh)/2,fw,fh]
    handles=[]
    for index,layer in enumerate(layers):
        if not isinstance(layer,dict) or not (layer.get('fill') or layer.get('stroke')):raise ValueError('Invalid icon layer')
        width=max(.25,float(layer.get('stroke_width') or 0)*scale*72*line_scale) if layer.get('stroke') else .75
        handles.append(add_path(workspace,number,fitted,layer['commands'],path_size=[vw,vh],
                                fill=ink if layer.get('fill') else None,stroke=ink if layer.get('stroke') else None,
                                line_width=width,name=name if len(layers)==1 else f'{name} part {index+1}'))
    if len(handles)==1:return handles[0]
    return semantic_group(workspace,number,handles,name=name)

def _line_ends(line, start, end, size):
    if size not in ('sm', 'med', 'lg'):
        raise ValueError('arrow_size must be sm, med or lg')
    for tag, arrow in [('headEnd', start), ('tailEnd', end)]:
        node(line, A, tag, type=arrow, **({'w': size, 'len': size} if arrow != 'none' else {}))


def add_connector(workspace,number,start,end,*,points,start_site,end_site,ink,line_width,arrow,name,
                  style='auto',bend=None,arrow_size='med',start_arrow='none',dash='solid'):
    if __package__:
        from .native_structure import anchor
    else:
        from native_structure import anchor
    if len(points)!=4 or not all(math.isfinite(v) for v in points):raise ValueError('Specify exact start/end coordinates')
    if not math.isfinite(line_width) or line_width<=0:raise ValueError('Positive line width required')
    arrows = ('none', 'triangle', 'stealth', 'diamond', 'oval')
    if start_arrow not in arrows or arrow not in arrows or dash not in LINE_DASHES:
        raise ValueError('Unsupported connector arrow or dash')
    if style not in ('auto', 'straight', 'elbow'):
        raise ValueError('style must be auto, straight or elbow')
    diagonal = abs(points[2]-points[0]) > .05 and abs(points[3]-points[1]) > .05
    elbow = style == 'elbow' or (style == 'auto' and diagonal)
    if style == 'straight' and diagonal and (start_arrow != 'none' or arrow != 'none') and line_width < 2:
        raise ValueError("Diagonal arrows require style='elbow' or line_width >= 2.0")
    if bend is not None:
        _bounded(bend, 'bend', .05, .95)
        if not elbow:
            raise ValueError('bend requires elbow geometry')
    color(ink);start=target(workspace,number,start);end=target(workspace,number,end)
    _,path,tree,shapes=page(workspace,number);ident=next_id(tree)
    cx=node(shapes,P,'cxnSp');nv=node(cx,P,'nvCxnSpPr');node(nv,P,'cNvPr',id=ident,name=name);node(nv,P,'cNvCxnSpPr');node(nv,P,'nvPr')
    pr=node(cx,P,'spPr');x1,y1,x2,y2=points
    if x1==x2 and y1==y2:raise ValueError('Connector must have a length')
    xf=transform(pr,(min(x1,x2),min(y1,y2),max(abs(x2-x1),1/EMU),max(abs(y2-y1),1/EMU)))
    if x2<x1:xf.set('flipH','1')
    if y2<y1:xf.set('flipV','1')
    adjustments = node(node(pr,A,'prstGeom',prst='bentConnector3' if elbow else 'line'),A,'avLst')
    if bend is not None:
        node(adjustments, A, 'gd', name='adj1', fmla=f'val {round(bend*100000)}')
    ln=node(pr,A,'ln',w=round(line_width*12700));solid(ln,ink)
    if dash != 'solid':
        node(ln, A, 'prstDash', val='sysDot' if dash == 'dot' else dash)
    _line_ends(ln, start_arrow, arrow, arrow_size)
    anchor(tree,ident,start,end,start_site,end_site)
    write(path,tree);return handle(workspace,number,ident)

def semantic_group(workspace,number,members,*,name):
    if __package__:
        from .native_structure import group
    else:
        from native_structure import group
    _,path,tree,_=page(workspace,number)
    ident=group(tree,[target(workspace,number,m) for m in members],name)
    write(path,tree);return handle(workspace,number,int(ident))

def reveal(workspace,number,steps,*,replace=False):
    if __package__:
        from .native_builds import set_builds
    else:
        from native_builds import set_builds
    _,path,tree,_=page(workspace,number)
    ids=[[target(workspace,number,m) for m in step] for step in steps]
    set_builds(tree.getroot(),ids,replace=replace);write(path,tree)
    return {'slide':number,'steps':ids,'playback_verified':False}

if __package__:
    from .native_text import (script_runs, font_info, _font_info, native_font_name, check_glyphs,
                             text_measure, measure_text_options, add_text)
else:
    from native_text import (script_runs, font_info, _font_info, native_font_name, check_glyphs,
                             text_measure, measure_text_options, add_text)

def _compressed_png(image, byte_size):
    if (image.format != 'PNG' or byte_size <= 600*1024 or image.width*image.height < 400_000
            or getattr(image, 'n_frames', 1) != 1):
        return None
    if 'A' in image.getbands() or 'transparency' in image.info:
        if image.convert('RGBA').getchannel('A').getextrema()[0] != 255:
            return None
    with image.convert('RGB') as rgb:
        rgb.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        rgb.save(buffer, format='JPEG', quality=88, subsampling=0, optimize=True)
        return buffer.getvalue() if buffer.tell()*100 <= byte_size*65 else None


def add_image(workspace,number,source,box,*,fit,layer,task_root=None,crop=None,focus=None,shape='rect',
              corner_radius=None,opacity=1.0,soft_edge=None,rotate=None,name='Selected image',compress=True):
    if __package__:
        from .native_ooxml import PICTURE_SHAPES, cover_crop
    else:
        from native_ooxml import PICTURE_SHAPES, cover_crop
    if fit not in ('contain','cover') or layer not in ('back','front'):raise ValueError('Choose fit contain/cover and layer back/front')
    if shape not in PICTURE_SHAPES or not isinstance(name, str) or not name.strip():
        raise ValueError('Invalid picture shape or name')
    if type(compress) is not bool:
        raise ValueError('compress must be boolean')
    if corner_radius is not None:
        if shape != 'roundRect':
            raise ValueError('corner_radius requires roundRect')
        _bounded(corner_radius, 'corner_radius', 0, .5)
    _bounded(opacity, 'opacity', 0, 1)
    if soft_edge is not None:
        _bounded(soft_edge, 'soft_edge', 0, 72)
        if soft_edge == 0:
            raise ValueError('soft_edge must be positive')
    if rotate is not None and (type(rotate) not in (int, float) or not math.isfinite(rotate)):
        raise ValueError('rotate must be finite')
    if len(box)!=4 or not all(math.isfinite(v) for v in box) or min(box[2:])<=0:raise ValueError('Invalid image box')
    if focus is not None:
        if crop is not None or fit != 'cover' or not isinstance(focus, (list, tuple)) or len(focus) != 2:
            raise ValueError('focus needs two coordinates, fit=cover and no crop')
        for coordinate in focus:
            _bounded(coordinate, 'focus', 0, 1)
    if crop is not None and (not isinstance(crop, (list, tuple)) or len(crop) != 4 or
            any(type(v) not in (int, float) or not 0 <= v < .9 for v in crop) or
            crop[0]+crop[2] >= .95 or crop[1]+crop[3] >= .95):
        raise ValueError('Invalid crop fractions')
    source=Path(source).resolve(strict=True);task_root=Path(task_root or Path.cwd()).resolve()
    if not source.is_relative_to(task_root):raise ValueError('Image must be task-scoped')
    # Reject copyrighted reference-only captures BEFORE any PNG->JPEG auto-compression changes bytes.
    if __package__:
        from .candidate_save import REFERENCE_FOLDERS, reference_digests
    else:
        from candidate_save import REFERENCE_FOLDERS, reference_digests
    rel_parts = source.relative_to(task_root).parts
    if len(rel_parts) >= 2 and rel_parts[0] == 'references' and rel_parts[1] in REFERENCE_FOLDERS:
        raise ValueError(f'Reference-only image cannot be embedded: {source.relative_to(task_root).as_posix()}. '
                         'Use pptx_open_images with embeddable=true, user attachments, or original topic photos.')
    ref_map = reference_digests(task_root)
    if ref_map:
        import hashlib
        with source.open('rb') as stream:
            src_digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if src_digest in ref_map:
            raise ValueError(f'Reference-only image cannot be embedded ({source.relative_to(task_root).as_posix()} '
                             f'matches {ref_map[src_digest]}). Use pptx_open_images with embeddable=true, '
                             'user attachments, or original topic photos.')
    with Image.open(source) as image:
        iw, ih = image.size
        fmt = image.format
        data = _compressed_png(image, source.stat().st_size) if compress else None
    suffix,mime={'PNG':('.png','image/png'),'JPEG':('.jpg','image/jpeg'),'GIF':('.gif','image/gif')}['JPEG' if data is not None else fmt]
    x,y,w,h=box
    if crop is not None:
        iw *= 1-crop[0]-crop[2]
        ih *= 1-crop[1]-crop[3]
        crop = {k: round(v*100000) for k,v in zip(('l','t','r','b'), crop)}
    if fit=='contain':
        scale=min(w/iw,h/ih);nw,nh=iw*scale,ih*scale;box=(x+(w-nw)/2,y+(h-nh)/2,nw,nh)
    elif crop is None:
        crop = cover_crop(iw/ih, w/h, focus or (.5, .5))
    root,path,tree,shapes=page(workspace,number);ident=next_id(tree);relpath,rels=relations(root,path)
    filename = 'canvas-'+uuid.uuid4().hex+suffix
    dest = scoped(root, 'ppt/media/'+filename)
    dest.parent.mkdir(exist_ok=True)
    if data is None:
        shutil.copyfile(source, dest)
    else:
        dest.write_bytes(data)
    rid='rIdCanvas'+uuid.uuid4().hex;node(rels.getroot(),PKG,'Relationship',Id=rid,Type=R+'/image',Target='../media/'+filename)
    pic=node(shapes,P,'pic');nv=node(pic,P,'nvPicPr');node(nv,P,'cNvPr',id=ident,name=name);node(node(nv,P,'cNvPicPr'),A,'picLocks',noChangeAspect=1);node(nv,P,'nvPr')
    fill=node(pic,P,'blipFill')
    blip=node(fill,A,'blip')
    blip.set('{'+R+'}embed',rid)
    if opacity != 1:
        node(blip, A, 'alphaModFix', amt=round(opacity*100000))
    if crop:node(fill,A,'srcRect',**crop)
    node(node(fill,A,'stretch'),A,'fillRect')
    pr=node(pic,P,'spPr')
    xf=transform(pr,box)
    if rotate is not None:
        xf.set('rot', str(round(rotate*60000) % 21600000))
    adjustments=node(node(pr,A,'prstGeom',prst=shape),A,'avLst')
    if corner_radius is not None:
        node(adjustments, A, 'gd', name='adj', fmla=f'val {round(corner_radius*100000)}')
    if soft_edge is not None:
        node(node(pr, A, 'effectLst'), A, 'softEdge', rad=round(soft_edge*12700))
    if layer=='back':shapes.remove(pic);shapes.insert(2,pic)
    types=parse(scoped(root,'[Content_Types].xml'))
    # OPC extensions are case-insensitive; legacy decks may declare JPG (and
    # even image/.jpg). Reuse that declaration for the detected image format.
    matches=[t for t in types.getroot() if t.tag=='{'+CT+'}Default' and t.get('Extension','').lower()==suffix[1:]]
    if matches:
        matches[0].set('ContentType',mime)
        for duplicate in matches[1:]:types.getroot().remove(duplicate)
    else:node(types.getroot(),CT,'Default',Extension=suffix[1:],ContentType=mime)
    write(path,tree);write(relpath,rels);write(scoped(root,'[Content_Types].xml'),types)
    return {**handle(workspace,number,ident),'fit':fit,'layer':layer,'media':'ppt/media/'+filename}

if __package__:
    from .native_charts import workbook, add_bar_chart, add_chart
else:
    from native_charts import workbook, add_bar_chart, add_chart
if __package__:
    from .native_tables import add_table
else:
    from native_tables import add_table
if __package__:
    from .native_xml import add_xml
else:
    from native_xml import add_xml

def main():
    p=argparse.ArgumentParser(description=__doc__);commands=p.add_subparsers(dest='command',required=True)
    for kind in ('measure','text'):
        s=commands.add_parser(kind);s.add_argument('--text',required=True);s.add_argument('--font',required=True);s.add_argument('--font-index',type=int,default=0);s.add_argument('--size',type=float,required=True);s.add_argument('--width',type=float,required=True)
        s.add_argument('--latin-font');s.add_argument('--latin-index',type=int,default=0)
        if kind=='text':
            s.add_argument('--workspace',required=True);s.add_argument('--slide',type=int,required=True);s.add_argument('--x',type=float,required=True);s.add_argument('--y',type=float,required=True);s.add_argument('--max-height',type=float,required=True);s.add_argument('--color',required=True)
    image=commands.add_parser('image');image.add_argument('--workspace',required=True);image.add_argument('--slide',type=int,required=True);image.add_argument('--file',required=True);image.add_argument('--box',type=float,nargs=4,required=True);image.add_argument('--fit',choices=('contain','cover'),required=True);image.add_argument('--layer',choices=('back','front'),required=True)
    bars=commands.add_parser('bars');bars.add_argument('--workspace',required=True);bars.add_argument('--slide',type=int,required=True);bars.add_argument('--data',required=True);bars.add_argument('--box',type=float,nargs=4,required=True);bars.add_argument('--font-family',required=True);bars.add_argument('--font-size',type=float,required=True);bars.add_argument('--east-asian-font-family')
    a=p.parse_args()
    if a.command=='measure':result=text_measure(a.text,a.font,a.size,a.width,index=a.font_index,latin_font=a.latin_font,latin_index=a.latin_index)
    elif a.command=='text':result=add_text(a.workspace,a.slide,a.text,a.font,a.size,a.color,x=a.x,y=a.y,width=a.width,max_height=a.max_height,index=a.font_index,latin_font=a.latin_font,latin_index=a.latin_index)
    elif a.command=='image':result=add_image(a.workspace,a.slide,a.file,a.box,fit=a.fit,layer=a.layer)
    else:
        data=json.loads(Path(a.data).read_text());result=add_bar_chart(a.workspace,a.slide,data['labels'],data['values'],data['unit'],data['colors'],a.box,font_family=a.font_family,font_size=a.font_size,east_asian_font_family=a.east_asian_font_family)
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()

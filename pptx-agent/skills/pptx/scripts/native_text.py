"""Selected-font text measurement and DrawingML paragraphs."""
from functools import lru_cache
import math
from pathlib import Path
import re
import unicodedata
from PIL import ImageFont
if __package__:
    from .native_ooxml import (P, A, EMU, node, transform, solid, color, page, next_id, handle, write, _bounded)
else:
    from native_ooxml import (P, A, EMU, node, transform, solid, color, page, next_id, handle, write, _bounded)

def script_runs(text):
    runs=[]
    for char in text:
        role='ea' if unicodedata.east_asian_width(char) in ('W','F') else 'latin'
        if unicodedata.combining(char) and runs:role=runs[-1][0]
        if runs and runs[-1][0]==role:runs[-1]=(role,runs[-1][1]+char)
        else:runs.append((role,char))
    return runs

@lru_cache(maxsize=64)
def _font_info(path,index,mtime,size):
    # PowerPoint uses legacy family/subfamily style linking. Pillow may return
    # the typographic family instead: then a Medium/SemiBold file can render as
    # regular/bold under the same family, despite different measured metrics.
    from fontTools.ttLib import TTFont
    with TTFont(str(path),fontNumber=index,lazy=True) as font:
        family,style=font['name'].getDebugName(1),font['name'].getDebugName(2)
        if not family or not style:raise ValueError('Selected font lacks a native family/style name')
        return family,style,frozenset((font.getBestCmap() or {}).keys())


def font_info(path,index=0):
    path=Path(path).resolve(strict=True);stat=path.stat()
    return _font_info(str(path),index,stat.st_mtime_ns,stat.st_size)


def native_font_name(path,index):
    return font_info(path,index)[:2]


def check_glyphs(text,font_file,index=0,latin_font=None,latin_index=0):
    """Do not measure tofu and silently rely on a different viewer's fallback."""
    east=font_info(font_file,index)
    latin=font_info(latin_font,latin_index) if latin_font else east
    missing={}
    for role,chunk in script_runs(text):
        selected=east if role=='ea' else latin
        for char in chunk:
            if char.isspace() or unicodedata.category(char)=='Cf' or char in ('\ufe0e','\ufe0f'):continue
            if ord(char) not in selected[2]:missing.setdefault(selected[0],set()).add(char)
    if missing:
        details='; '.join(f'{family}: '+', '.join(f'{ch} (U+{ord(ch):04X})' for ch in sorted(chars)) for family,chars in missing.items())
        raise ValueError('Selected font is missing glyphs: '+details+'. Choose an actual covering face or use native geometry for graphical arrows/icons; do not rely on fallback.')

def text_measure(text,font_file,size,width,*,index=0,padding=.04,line_spacing=1.12,latin_font=None,latin_index=0):
    if not isinstance(text,str) or not text.strip() or not all(math.isfinite(x) for x in (size,width,padding,line_spacing)) or size<=0 or width<=2*padding or padding<0 or line_spacing<1:
        raise ValueError('Invalid text measurement input')
    check_glyphs(text,font_file,index,latin_font,latin_index)
    font=ImageFont.truetype(str(font_file),round(size*4),index=index)
    latin=ImageFont.truetype(str(latin_font),round(size*4),index=latin_index) if latin_font else font
    def length(value):
        return sum((font if role=='ea' else latin).getlength(chunk) for role,chunk in script_runs(value)) if latin_font else font.getlength(value)
    available=(width-2*padding)*72*4;lines=[]
    for paragraph in text.split('\n'):
        chunks=[]
        for token in re.findall(r'[^ \t]+|[ \t]+',paragraph):
            if any('\u3400'<=ch<='\u9fff' or '\u3040'<=ch<='\u30ff' for ch in token):
                # CJK breaks between characters, but numbers and Latin words inside it stay whole ("2024年").
                for piece in re.findall(r'[A-Za-z0-9.,%+\-/:]+|.',token):
                    if piece in '，。！？；：、）】》」』' and chunks:chunks[-1]+=piece
                    else:chunks.append(piece)
            else:chunks.append(token)
        current=''
        for chunk in chunks:
            candidate=current+chunk
            if length(candidate)<=available:current=candidate;continue
            if not chunk.strip():continue
            if current.strip():lines.append(current.rstrip());current=chunk.lstrip()
            else:current=chunk
            if length(current)>available:raise ValueError('Unbreakable text exceeds the chosen width; widen, shorten or add a meaningful break')
        lines.append(current.rstrip())
    ascent,descent=font.getmetrics();la,ld=latin.getmetrics();line_points=max(size,(ascent+descent)/4,(la+ld)/4)*line_spacing
    family,style=native_font_name(font_file,index)
    latin_family,latin_style=native_font_name(latin_font,latin_index) if latin_font else (family,style)
    return {'lines':lines,'height':len(lines)*line_points/72+2*padding,
            'line_points':line_points,'font_family':family,'bold':'bold' in style.lower() or 'demi' in style.lower(),'italic':'italic' in style.lower() or 'oblique' in style.lower(),
            'latin_family':latin_family,'latin_bold':'bold' in latin_style.lower() or 'demi' in latin_style.lower(),
            'latin_italic':'italic' in latin_style.lower() or 'oblique' in latin_style.lower(),
            'size':size,'width':width,'padding':padding,'measurement':'Actual selected-font estimate; actual native render still required'}

class _DefaultAlignment(str):
    """Keep the legacy inherited alignment when the caller omits align."""


_DEFAULT_ALIGN = _DefaultAlignment('left')
ALIGN = {'left': 'l', 'center': 'ctr', 'right': 'r', 'justify': 'just'}
ANCHOR = {'top': 't', 'middle': 'ctr', 'bottom': 'b'}
RUN_FIELDS = {'text', 'ink', 'size', 'bold', 'italic', 'underline', 'baseline', 'font_file',
              'index', 'latin_font', 'latin_index', 'tracking'}


def _style(run, defaults):
    if not isinstance(run, dict) or run.keys() - RUN_FIELDS or not isinstance(run.get('text'), str):
        raise ValueError('Each run needs text and supported formatting fields')
    style = {**defaults, **run}
    size = style['size']
    if type(size) not in (int, float) or not math.isfinite(size) or not 1 <= round(size * 100) <= 400000:
        raise ValueError('Invalid run size')
    for key in ('bold', 'italic', 'underline'):
        if key in run and type(run[key]) is not bool:
            raise ValueError(f'{key} must be boolean')
    baseline = style.get('baseline', 0)
    if baseline not in ('sup', 'sub') and type(baseline) is not int:
        raise ValueError('baseline must be sup, sub or an integer')
    shift = {'sup': 30000, 'sub': -25000}.get(baseline, baseline)
    tracking = style['tracking']
    if tracking is not None:
        _bounded(tracking, 'tracking', -5, 20)
    color(style['ink'])
    ea, ei = style['font_file'], style['index']
    latin, li = (style['latin_font'], style['latin_index']) if style['latin_font'] else (ea, ei)
    check_glyphs(run['text'], ea, ei, latin, li)
    faces = {}
    for role, file, idx in [('ea', ea, ei), ('latin', latin, li)]:
        family, sub = native_font_name(file, idx)
        font = ImageFont.truetype(str(file), max(1, round(size * 4)), index=idx)
        faces[role] = (family, font, style.get('bold', any(v in sub.lower() for v in ('bold', 'demi'))),
                       style.get('italic', any(v in sub.lower() for v in ('italic', 'oblique'))))
    return {**style, 'shift': shift, 'faces': faces}


def _rich_layout(text, runs, defaults, width, padding, line_spacing, space_after):
    if runs is None:
        runs = [{'text': text}]
    elif text is not None or not isinstance(runs, list) or not runs:
        raise ValueError('Supply text or a nonempty list of runs')
    styles = [_style(run, defaults) for run in runs]
    content = ''.join(style['text'] for style in styles)
    if not content.strip() or not math.isfinite(width) or not math.isfinite(padding) or padding < 0 or width <= 2*padding:
        raise ValueError('Invalid text measurement input')
    # Tokenise across run boundaries, so changing the colour inside a word
    # does not create a new line-break opportunity.
    spans = []
    for idx, style in enumerate(styles):
        for role, chunk in script_runs(style['text']):
            spans.extend([(idx, role)] * len(chunk))

    def pieces(start, end):
        result = []
        while start < end:
            idx, role = spans[start]
            stop = start + 1
            while stop < end and spans[stop] == (idx, role):
                stop += 1
            result.append((styles[idx], role, content[start:stop]))
            start = stop
        return result

    def metrics(parts):
        length = above = below = 0
        for style, role, chunk in parts:
            font = style['faces'][role][1]
            length += font.getlength(chunk)/4 + (style['tracking'] or 0)*len(chunk)
            ascent, descent = font.getmetrics()
            shift = style['shift'] * style['size'] / 100000
            above = max(above, ascent/4 + shift)
            below = max(below, descent/4 - shift)
        return length, (above + below)*line_spacing

    available = (width - 2*padding)*72
    lines = []
    offset = 0
    for paragraph in content.split('\n'):
        start = end = offset
        # Keep closing punctuation with its preceding CJK glyph.
        tokens = re.finditer(r'[ \t]+|[\u2e80-\u9fff\uf900-\ufaff][，。！？；：、）】》」』]*|[^ \t\u2e80-\u9fff\uf900-\ufaff]+', paragraph)
        for match in tokens:
            left, right = offset + match.start(), offset + match.end()
            if metrics(pieces(start, right))[0] <= available:
                end = right
                continue
            if not match.group().strip():
                continue
            if content[start:end].strip():
                stop = start + len(content[start:end].rstrip())
                lines.append((pieces(start, stop), False))
            start, end = left, right
            if metrics(pieces(start, end))[0] > available:
                raise ValueError('Unbreakable text exceeds the chosen width')
        stop = start + len(content[start:end].rstrip())
        blank_style, role = spans[min(start, len(spans)-1)]
        lines.append((pieces(start, stop) or [(styles[blank_style], role, '')], True))
        offset += len(paragraph) + 1
    rendered = [(parts, metrics(parts)[1], space_after if last else 0) for parts, last in lines]
    first = styles[0]
    return rendered, {'lines': [''.join(piece for _, _, piece in parts) for parts, _, _ in rendered],
                      'height': 2*padding + sum(line + after for _, line, after in rendered)/72,
                      'line_points': max(line for _, line, _ in rendered), 'font_family': first['faces']['ea'][0],
                      'latin_family': first['faces']['latin'][0], 'size': defaults['size'], 'padding': padding,
                      'width': width, 'measurement': 'Selected-font run metrics'}


def _layout(text, font_file, size, ink, width, index, padding, latin_font, latin_index,
            line_spacing, tracking, space_after, runs):
    _bounded(line_spacing, 'line_spacing', 1, 3)
    if type(space_after) not in (int, float) or not math.isfinite(space_after) or space_after < 0:
        raise ValueError('space_after must be finite and nonnegative')
    if runs is None and tracking is None:
        measured = text_measure(text, font_file, size, width, index=index, padding=padding,
                                line_spacing=line_spacing, latin_font=latin_font, latin_index=latin_index)
        measured['height'] += space_after * len(measured['lines'])/72
        return None, measured
    defaults = dict(font_file=font_file, size=size, ink=ink, index=index, latin_font=latin_font,
                    latin_index=latin_index, tracking=tracking)
    return _rich_layout(text, runs, defaults, width, padding, line_spacing, space_after)


def measure_text_options(text, font_file, size, ink, width, *, index=0, padding=.04, latin_font=None,
                         latin_index=0, line_spacing=1.12, tracking=None, space_after=0., runs=None):
    return _layout(text, font_file, size, ink, width, index, padding, latin_font, latin_index,
                   line_spacing, tracking, space_after, runs)[1]


def add_text(workspace,number,text,font_file,size,ink,*,x,y,width,max_height,index=0,padding=.04,
             name='Editable text',latin_font=None,latin_index=0,align=_DEFAULT_ALIGN,valign='top',line_spacing=1.12,
             tracking=None,space_after=0.0,rotate=None,runs=None):
    if align not in ALIGN or valign not in ANCHOR:
        raise ValueError('Invalid text alignment')
    color(ink)
    if rotate is not None and (type(rotate) not in (float, int) or not math.isfinite(rotate)):
        raise ValueError('rotate must be finite')
    rich, measure = _layout(text, font_file, size, ink, width, index, padding, latin_font, latin_index,
                            line_spacing, tracking, space_after, runs)
    if not math.isfinite(max_height) or measure['height'] > max_height or max_height <= 0:
        raise ValueError(f"Text exceeds its allocated height: needs {measure['height']:.3f} inches; available {max_height:.3f}")
    _, path, tree, shapes = page(workspace, number)
    ident = next_id(tree)
    sp = node(shapes, P, 'sp')
    nv = node(sp, P, 'nvSpPr')
    node(nv, P, 'cNvPr', id=ident, name=name)
    node(nv, P, 'cNvSpPr', txBox=1)
    node(nv, P, 'nvPr')
    pr = node(sp, P, 'spPr')
    xf = transform(pr, (x, y, width, measure['height'] if valign == 'top' else max_height))
    if rotate is not None:
        xf.set('rot', str(round(rotate*60000) % 21600000))
    node(node(pr, A, 'prstGeom', prst='rect'), A, 'avLst')
    node(pr, A, 'noFill')
    node(node(pr, A, 'ln'), A, 'noFill')
    body = node(sp, P, 'txBody')
    inset = round(padding*EMU)
    bp = node(body, A, 'bodyPr', wrap='none', anchor=ANCHOR[valign], lIns=inset, rIns=inset, tIns=inset, bIns=inset)
    node(bp, A, 'noAutofit')
    node(body, A, 'lstStyle')
    if rich is None:
        style = dict(size=size, ink=ink, tracking=None, shift=0,
                     faces={'ea': (measure['font_family'], None, measure['bold'], measure['italic']),
                            'latin': (measure['latin_family'], None, measure['latin_bold'], measure['latin_italic'])})
        rich = [([(style, role, chunk) for role, chunk in (script_runs(line) if latin_font else [('ea', line)])],
                 measure['line_points'], space_after) for line in measure['lines']]
    for parts, line_points, after in rich:
        p = node(body, A, 'p')
        pp = node(p, A, 'pPr', **({'algn': ALIGN[align]} if align is not _DEFAULT_ALIGN or runs is not None else {}))
        node(node(pp, A, 'lnSpc'), A, 'spcPts', val=round(line_points*100))
        node(node(pp, A, 'spcAft'), A, 'spcPts', val=round(after*100))
        for style, role, chunk in parts:
            run = node(p, A, 'r')
            _, _, bold, italic = style['faces'][role]
            rp = node(run, A, 'rPr', sz=round(style['size']*100), b=int(bold), i=int(italic))
            if 'underline' in style:
                rp.set('u', 'sng' if style['underline'] else 'none')
            if style['tracking'] is not None:
                rp.set('spc', str(round(style['tracking']*100)))
            if style['shift']:
                rp.set('baseline', str(style['shift']))
            solid(rp, style['ink'])
            _families(rp, style['faces']['latin'][0], style['faces']['ea'][0])
            node(run, A, 't').text = chunk
        ending = node(p, A, 'endParaRPr', sz=round((parts[-1][0]['size'] if parts else size)*100))
        _families(ending, parts[-1][0]['faces']['latin'][0] if parts else measure['latin_family'],
                  parts[-1][0]['faces']['ea'][0] if parts else measure['font_family'])
    write(path, tree)
    return {**handle(workspace, number, ident), **measure}


def _families(properties, latin, east):
    for script, family in [('latin', latin), ('ea', east), ('cs', latin)]:
        node(properties, A, script, typeface=family)

"""Native editable DrawingML tables."""
import math
if __package__:
    from .native_ooxml import P, A, EMU, color, handle, next_id, node, page, solid, transform, write
else:
    from native_ooxml import P, A, EMU, color, handle, next_id, node, page, solid, transform, write
if __package__:
    from .native_text import ALIGN, check_glyphs, native_font_name, _families
else:
    from native_text import ALIGN, check_glyphs, native_font_name, _families


def graphic_frame(shapes, ident, box, name, uri):
    frame = node(shapes, P, 'graphicFrame')
    nv = node(frame, P, 'nvGraphicFramePr')
    node(nv, P, 'cNvPr', id=ident, name=name)
    node(nv, P, 'cNvGraphicFramePr')
    node(nv, P, 'nvPr')
    transform(frame, box, P)
    return node(node(frame, A, 'graphic'), A, 'graphicData', uri=uri)


def _dimensions(weights, count, total):
    if weights is None:
        weights = [1]*count
    if not isinstance(weights, (list, tuple)) or len(weights) != count or any(
            type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in weights):
        raise ValueError('Table dimensions need one finite positive weight per column or row')
    endpoints = [0]
    position = 0
    for weight in weights:
        position += weight
        endpoints.append(round(position/sum(weights)*total*EMU))
    sizes = [b-a for a,b in zip(endpoints, endpoints[1:])]
    if min(sizes) <= 0:
        raise ValueError('Table dimensions must be positive in EMU')
    return sizes


def add_table(workspace, number, box, headers, rows, *, col_widths=None, font_file, index=0,
              latin_font=None, latin_index=0, font_size=12, header_size=None, text_ink='0F172A',
              header_ink=None, header_fill=None, row_fills=None, border_ink='CBD5E1', border_width=0.75,
              border_style='horizontal', align=None, cell_padding=0.06, row_heights=None,
              cell_styles=None, name='Native table'):
    if not isinstance(headers, (list, tuple)) or not headers or not isinstance(rows, (tuple, list)):
        raise ValueError('Table needs headers and rows')
    cols = len(headers)
    data = [headers, *rows]
    if any(not isinstance(row, (list, tuple)) or len(row) != cols for row in data):
        raise ValueError('Each table row must match headers')
    aligns = ['left' if align is None else align]*cols if align is None or isinstance(align, str) else align
    if not isinstance(aligns, (list, tuple)) or len(aligns) != cols or any(
            v not in ('left', 'center', 'right') for v in aligns):
        raise ValueError('Invalid table column alignment')
    if border_style not in ('horizontal', 'grid', 'none'):
        raise ValueError('Invalid table border_style')
    if row_fills is not None and not isinstance(row_fills, (list, tuple)):
        raise ValueError('row_fills must be a list')
    for ink in [text_ink, border_ink, header_ink, header_fill, *(row_fills or [])]:
        if ink is not None:
            color(ink)
    for value in (border_width, cell_padding, font_size, header_size if header_size is not None else font_size):
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError('Invalid table size, border width or padding')
    if font_size <= 0 or header_size == 0:
        raise ValueError('Font sizes must be positive')
    if not isinstance(name, str) or not name.strip():
        raise ValueError('Name the table')
    overrides = {}
    for style in cell_styles if cell_styles is not None else []:
        if not isinstance(style, dict) or style.keys() - {'row','col','align','bold','ink','fill'}:
            raise ValueError('Invalid cell style')
        r, c = style.get('row'), style.get('col')
        if (type(r) is not int or type(c) is not int or not -1 <= r < len(rows) or not 0 <= c < cols or
                ('bold' in style and type(style['bold']) is not bool) or
                ('align' in style and style['align'] not in ('left', 'center', 'right'))):
            raise ValueError('Invalid cell style coordinate or typography')
        overrides[r, c] = style
    _, path, tree, shapes = page(workspace, number)
    ident = next_id(tree)
    graphic = graphic_frame(shapes, ident, box, name, 'http://schemas.openxmlformats.org/drawingml/2006/table')
    table = node(graphic, A, 'tbl')
    node(table, A, 'tblPr')
    grid = node(table, A, 'tblGrid')
    for w in _dimensions(col_widths, cols, box[2]):
        node(grid, A, 'gridCol', w=w)
    ea = native_font_name(font_file, index)[0]
    latin = native_font_name(latin_font, latin_index)[0] if latin_font else ea
    for r, (row, height) in enumerate(zip(data, _dimensions(row_heights, len(data), box[3])), -1):
        tr = node(table, A, 'tr', h=height)
        for c, value in enumerate(row):
            style = overrides.get((r,c), {})
            fill = header_fill if r == -1 else (row_fills[r % len(row_fills)] if row_fills else None)
            fill = style.get('fill', fill)
            ink = style.get('ink', (header_ink or text_ink) if r == -1 else text_ink)
            size = (header_size or font_size) if r == -1 else font_size
            text = '' if value is None else str(value)
            check_glyphs(text, font_file, index, latin_font, latin_index)
            tc = node(tr, A, 'tc')
            body = node(tc, A, 'txBody')
            node(body, A, 'bodyPr')
            node(body, A, 'lstStyle')
            for line in text.split('\n'):
                p = node(body, A, 'p')
                node(p, A, 'pPr', algn=ALIGN[style.get('align', aligns[c])])
                run = node(p, A, 'r')
                rp = node(run, A, 'rPr', sz=round(size*100), b=int(style.get('bold', r == -1)))
                solid(rp, ink)
                _families(rp, latin, ea)
                node(run, A, 't').text = line
            pr = node(tc, A, 'tcPr', **{k: round(cell_padding*EMU) for k in ('marL','marR','marT','marB')})
            for side in ('lnL', 'lnR', 'lnT', 'lnB'):
                ln = node(pr, A, side, w=round(border_width*12700))
                if border_style == 'grid' or (border_style == 'horizontal' and side in ('lnT','lnB')):
                    solid(ln, border_ink)
                else:
                    node(ln, A, 'noFill')
            if fill is None:
                node(pr, A, 'noFill')
            else:
                solid(pr, fill)
    write(path, tree)
    return handle(workspace, number, ident)

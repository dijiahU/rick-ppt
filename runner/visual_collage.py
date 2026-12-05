"""Labeled review sheets that preserve the full slide beneath each header."""
from math import ceil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


def _on_white(source):
    if source.mode in ('RGBA', 'LA', 'PA') or 'transparency' in source.info:
        rgba = source.convert('RGBA')
        picture = Image.new('RGB', rgba.size, 'white')
        picture.paste(rgba, mask=rgba.getchannel('A'))
        return picture
    return source.convert('RGB')


def build_side_by_side_gap(reference_path, render_path, out_path, *, ref_label='REFERENCE',
                          draft_label='CURRENT SLIDE', height=680, quality=92) -> Path:
    if height < 1:
        raise ValueError('Image height must be positive')
    header = 32
    with Image.open(reference_path) as ref, Image.open(render_path) as draft:
        widths = [max(1, round(image.width * height / image.height)) for image in (ref, draft)]
        size = (sum(widths), height + header)
        if max(size) > 65500 or size[0] * size[1] > Image.MAX_IMAGE_PIXELS:
            raise ValueError('Gap sheet exceeds JPEG or pixel limits')
        sheet = Image.new('RGB', size, '#1E1E1E')
        draw = ImageDraw.Draw(sheet)
        font = ImageFont.load_default(20)
        x = 0
        for source, width, label in zip((ref, draft), widths, (ref_label, draft_label)):
            sheet.paste(_on_white(source).resize((width, height), Image.Resampling.LANCZOS), (x, header))
            draw.text((x + 8, header // 2), label, font=font, anchor='lm', fill='white')
            x += width
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path, 'JPEG', quality=quality)
    return path


def build_labeled_collages(items, out_dir, *, prefix='sheet', tile_size=(960, 540),
                           cols=2, rows=2, quality=92) -> list[Path]:
    if not items or min(cols, rows, *tile_size) < 1:
        raise ValueError('Provide images and positive grid and tile dimensions')
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    width, height = tile_size
    header = 28
    font = ImageFont.load_default(18)
    paths = []
    for offset in range(0, len(items), cols * rows):
        group = items[offset:offset + cols * rows]
        columns = min(cols, len(group))
        sheet = Image.new('RGB', (columns * width, ceil(len(group) / columns) * (height + header)), '#EAEAEA')
        draw = ImageDraw.Draw(sheet)
        for index, (label, path) in enumerate(group):
            x = index % columns * width
            y = index // columns * (height + header)
            with Image.open(path) as source:
                tile = ImageOps.contain(_on_white(source), tile_size, Image.Resampling.LANCZOS)
            sheet.paste(tile, (x + (width - tile.width) // 2, y + header + (height - tile.height) // 2))
            draw.rectangle((x, y, x + width - 1, y + header - 1), fill='#1E1E1E')
            draw.text((x + 8, y + header // 2), label, font=font, anchor='lm', fill='white')
        path = out_dir / f'{prefix}-{len(paths) + 1}.jpg'
        sheet.save(path, 'JPEG', quality=quality)
        paths.append(path)
    return paths

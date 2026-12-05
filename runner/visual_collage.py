"""Labeled review sheets that preserve the full slide beneath each header."""
from math import ceil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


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
                if source.mode in ('RGBA', 'LA', 'PA') or 'transparency' in source.info:
                    rgba = source.convert('RGBA')
                    picture = Image.new('RGB', rgba.size, 'white')
                    picture.paste(rgba, mask=rgba.getchannel('A'))
                else:
                    picture = source.convert('RGB')
                tile = ImageOps.contain(picture, tile_size, Image.Resampling.LANCZOS)
            sheet.paste(tile, (x + (width - tile.width) // 2, y + header + (height - tile.height) // 2))
            draw.rectangle((x, y, x + width - 1, y + header - 1), fill='#1E1E1E')
            draw.text((x + 8, y + header // 2), label, font=font, anchor='lm', fill='white')
        path = out_dir / f'{prefix}-{len(paths) + 1}.jpg'
        sheet.save(path, 'JPEG', quality=quality)
        paths.append(path)
    return paths

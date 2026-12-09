"""Pure-PIL transparent background cutout and 1x1/2x2 sprite-sheet slicing for custom spot art."""
from __future__ import annotations

from collections import deque
import io

from PIL import Image, ImageDraw

MAX_SPOT_PIXELS = 4096 * 4096
MAX_WORK_EDGE = 2048
MAX_HOLE_PIXELS = 250_000


def _border_bg_rgb(px, w: int, h: int) -> tuple[int, int, int]:
    border = []
    step_x = max(1, w // 40)
    step_y = max(1, h // 40)
    for x in range(0, w, step_x):
        border.append(px[x, 0][:3])
        border.append(px[x, h - 1][:3])
    for y in range(0, h, step_y):
        border.append(px[0, y][:3])
        border.append(px[w - 1, y][:3])
    mid = len(border) // 2
    return (
        sorted(c[0] for c in border)[mid],
        sorted(c[1] for c in border)[mid],
        sorted(c[2] for c in border)[mid],
    )


def cutout_solid_bg(
    im: Image.Image,
    *,
    bg_thresh: float = 22.0,
    soft_band: float = 28.0,
    clear_interior_holes: bool = True,
) -> Image.Image:
    """Remove a flat solid outer background via border BFS + smooth edge decontamination.

    When clear_interior_holes is True, enclosed pure-background voids sharply bordered by
    high-contrast foreground (such as gear bores, stamp cutouts, or branch loops) are also
    cleared while soft white specular highlights on light subjects remain protected.
    """
    w, h = im.size
    if w < 4 or h < 4 or w * h > MAX_SPOT_PIXELS:
        raise ValueError(f'Unsupported spot-art dimensions: {w}x{h}')
    if max(w, h) > MAX_WORK_EDGE:
        im = im.copy()
        im.thumbnail((MAX_WORK_EDGE, MAX_WORK_EDGE), Image.Resampling.LANCZOS)
        w, h = im.size
    rgba = im.convert('RGBA')
    px = rgba.load()
    bg_r, bg_g, bg_b = _border_bg_rgb(px, w, h)
    outer_thresh = bg_thresh + soft_band
    outer_sq = outer_thresh * outer_thresh
    inner_thresh = min(bg_thresh * 0.75, 14.0)
    inner_sq = inner_thresh * inner_thresh

    def dist_sq(r: int, g: int, b: int) -> float:
        dr, dg, db = r - bg_r, g - bg_g, b - bg_b
        return float(dr * dr + dg * dg + db * db)

    visited = bytearray(w * h)
    q = deque()

    def seed(x: int, y: int) -> None:
        idx = y * w + x
        if not visited[idx]:
            r, g, b, _ = px[x, y]
            if dist_sq(r, g, b) <= outer_sq:
                visited[idx] = 1
                q.append((x, y))

    for x in range(w):
        seed(x, 0)
        seed(x, h - 1)
    for y in range(h):
        seed(0, y)
        seed(w - 1, y)

    while q:
        x, y = q.popleft()
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                idx = ny * w + nx
                if not visited[idx]:
                    r, g, b, _ = px[nx, ny]
                    if dist_sq(r, g, b) <= outer_sq:
                        visited[idx] = 1
                        q.append((nx, ny))

    if clear_interior_holes:
        seen_inner = bytearray(w * h)
        max_hole_area = min(int(w * h * 0.15), MAX_HOLE_PIXELS)
        for y in range(1, h - 1):
            row_off = y * w
            for x in range(1, w - 1):
                idx = row_off + x
                if visited[idx] or seen_inner[idx]:
                    continue
                r, g, b, _ = px[x, y]
                if dist_sq(r, g, b) > inner_sq:
                    continue
                comp: list[int] = []
                fringe: list[int] = []
                too_large = False
                border_dist_sum = 0.0
                border_count = 0
                seen_inner[idx] = 1
                hq = deque([idx])
                while hq:
                    cidx = hq.popleft()
                    cy, cx = divmod(cidx, w)
                    if not too_large:
                        comp.append(cidx)
                        if len(comp) > max_hole_area:
                            too_large = True
                            comp.clear()
                            fringe.clear()
                    for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                        if 0 <= nx < w and 0 <= ny < h:
                            nidx = ny * w + nx
                            if visited[nidx] or seen_inner[nidx]:
                                continue
                            nr, ng, nb, _ = px[nx, ny]
                            ds = dist_sq(nr, ng, nb)
                            if ds <= inner_sq:
                                seen_inner[nidx] = 1
                                hq.append(nidx)
                            elif not too_large:
                                if ds <= outer_sq:
                                    if len(fringe) <= max_hole_area:
                                        fringe.append(nidx)
                                else:
                                    border_dist_sum += ds ** 0.5
                                    border_count += 1
                if not too_large and 12 <= len(comp) <= max_hole_area and border_count > 0:
                    if (border_dist_sum / border_count) >= 55.0:
                        for cidx in comp:
                            visited[cidx] = 1
                        for fidx in fringe:
                            visited[fidx] = 1

    for y in range(h):
        row_off = y * w
        for x in range(w):
            if visited[row_off + x]:
                r, g, b, _ = px[x, y]
                d = dist_sq(r, g, b) ** 0.5
                if d <= bg_thresh:
                    px[x, y] = (r, g, b, 0)
                else:
                    alpha = max(0.0, min(1.0, (d - bg_thresh) / soft_band))
                    eff_a = max(alpha, 0.25)
                    nr = int(max(0, min(255, round((r - (1.0 - alpha) * bg_r) / eff_a))))
                    ng = int(max(0, min(255, round((g - (1.0 - alpha) * bg_g) / eff_a))))
                    nb = int(max(0, min(255, round((b - (1.0 - alpha) * bg_b) / eff_a))))
                    px[x, y] = (nr, ng, nb, int(round(alpha * 255)))
    return rgba


def _trim_transparent(rgba: Image.Image, pad: int = 8) -> Image.Image | None:
    alpha = rgba.getchannel('A')
    bbox = alpha.point(lambda v: 255 if v > 16 else 0).getbbox()
    if not bbox:
        return None
    x0 = max(0, bbox[0] - pad)
    y0 = max(0, bbox[1] - pad)
    x1 = min(rgba.width, bbox[2] + pad)
    y1 = min(rgba.height, bbox[3] + pad)
    return rgba.crop((x0, y0, x1, y1))


def process_spot_sheet(
    png_bytes: bytes,
    *,
    grid: str = '1x1',
    bg_thresh: float = 22.0,
    soft_band: float = 28.0,
    pad: int = 8,
    clear_interior_holes: bool = True,
) -> list[bytes]:
    """Convert a generated flat-white spot PNG (1x1 or 2x2) into transparent trimmed PNGs."""
    if grid not in ('1x1', '2x2'):
        raise ValueError(f'Unsupported spot grid: {grid}')
    with io.BytesIO(png_bytes) as stream, Image.open(stream, formats=('PNG',)) as raw:
        w, h = raw.size
        if w < 4 or h < 4 or w * h > MAX_SPOT_PIXELS:
            raise ValueError(f'Spot sheet exceeds pixel limit: {w}x{h}')
        if max(w, h) > MAX_WORK_EDGE:
            raw.thumbnail((MAX_WORK_EDGE, MAX_WORK_EDGE), Image.Resampling.LANCZOS)
        im = raw.convert('RGBA')
    w, h = im.size
    if grid == '2x2':
        mx, my = w // 2, h // 2
        crops = [im.crop((0, 0, mx, my)), im.crop((mx, 0, w, my)),
                 im.crop((0, my, mx, h)), im.crop((mx, my, w, h))]
    else:
        crops = [im]
    outputs: list[bytes] = []
    for crop in crops:
        cut = cutout_solid_bg(crop, bg_thresh=bg_thresh, soft_band=soft_band,
                              clear_interior_holes=clear_interior_holes)
        trimmed = _trim_transparent(cut, pad=pad)
        if trimmed is None:
            continue
        with io.BytesIO() as buf:
            trimmed.save(buf, 'PNG', optimize=True)
            outputs.append(buf.getvalue())
    if grid == '2x2' and len(outputs) != 4:
        raise ValueError(f'Expected 4 cutouts for 2x2 spot_art sheet, got {len(outputs)}')
    if not outputs:
        raise ValueError('Spot art cutout removed all pixels; solid foreground not detected')
    return outputs


def render_cutout_preview_jpeg(png_list: list[bytes], *, max_edge: int = 900) -> bytes:
    """Render 1 or up to 4 transparent PNGs onto a neutral mid-grey preview card for visual QA."""
    images = []
    for data in png_list[:4]:
        with io.BytesIO(data) as s, Image.open(s, formats=('PNG',)) as im:
            images.append(im.convert('RGBA'))
    if not images:
        raise ValueError('No cutout PNGs provided for preview')
    bg = (224, 227, 232)
    if len(images) == 1:
        im = images[0]
        im.thumbnail((max_edge, max_edge))
        canvas = Image.new('RGB', im.size, bg)
        canvas.paste(im, (0, 0), im)
    else:
        cell = max_edge // 2
        pad = 16
        canvas = Image.new('RGB', (cell * 2 + pad * 3, cell * 2 + pad * 3), bg)
        draw = ImageDraw.Draw(canvas)
        for idx, im in enumerate(images):
            r, c = divmod(idx, 2)
            x0 = pad + c * (cell + pad)
            y0 = pad + r * (cell + pad)
            draw.rectangle([x0, y0, x0 + cell, y0 + cell], fill=(238, 240, 243), outline=(185, 190, 198), width=1)
            copy = im.copy()
            copy.thumbnail((cell - 24, cell - 24))
            px = x0 + (cell - copy.width) // 2
            py = y0 + (cell - copy.height) // 2
            canvas.paste(copy, (px, py), copy)
            draw.text((x0 + 8, y0 + 6), f'#{idx + 1}', fill=(40, 44, 52))
    with io.BytesIO() as out:
        canvas.save(out, 'JPEG', quality=87)
        return out.getvalue()

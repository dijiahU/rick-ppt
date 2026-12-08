"""Grade a local photo with Pillow and optionally save a side-by-side preview."""

import argparse
from contextlib import ExitStack, contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import random
import re
import stat
import sys
import uuid
import warnings

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageOps


MODES = ('monochrome', 'cool_desat', 'warm_film', 'match_palette')
MAX_PIXELS = 40_000_000
ALLOWED_EXTS = {'.png', '.jpg', '.jpeg', '.webp'}

_FORMATS = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.webp': 'WEBP'}
_REC_709 = (0.2126, 0.7152, 0.0722, 0)
_LEVELS = tuple(value / 255 for value in range(256))


def _checked_path(value, root):
    path = Path.cwd() / Path(value)
    # Inspect the original spelling, including components canceled by '..'.
    if any(part.is_symlink() for part in (*reversed(path.parents), path)):
        raise ValueError(f'Path must not traverse a symlink: {path}')
    path = Path(os.path.normpath(path))
    if root is not None and not path.is_relative_to(root):
        raise ValueError(f'Path escapes the task root: {path}')
    if path.suffix.lower() not in ALLOWED_EXTS:
        raise ValueError(f'Unsupported image extension: {path}')
    return path


@contextmanager
def _open_parent(path):
    # Anchor file operations to a directory opened without following symlinks.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(path.anchor, flags)
    try:
        for part in path.parent.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=directory)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise ValueError(f'Path must use real directories without symlinks: {path}') from exc
                raise
            os.close(directory)
            directory = child
        yield directory
    finally:
        os.close(directory)


def _file_stat(directory, path):
    try:
        info = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode):
        raise ValueError(f'Path must not be a symlink: {path}')
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f'Path must be a regular file: {path}')
    return info


def _read_photo(directory, path):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        descriptor = os.open(path.name, flags, dir_fd=directory)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(f'Input must not be a symlink: {path}') from exc
        raise
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f'Input must be a regular file: {path}')
        size_error = f'Image dimensions must be positive and contain at most {MAX_PIXELS:,} pixels'
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                photo = Image.open(stream, formats=('PNG', 'JPEG', 'WEBP'))
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise ValueError(size_error) from exc
        with photo:
            if min(photo.size) < 1 or photo.width * photo.height > MAX_PIXELS:
                raise ValueError(size_error)
            ImageOps.exif_transpose(photo, in_place=True)
            has_alpha = photo.mode in ('RGBA', 'LA') or (
                photo.mode == 'P' and 'transparency' in photo.info
            )
            oriented = photo.convert('RGBA' if has_alpha else 'RGB')
            oriented.info.pop('transparency', None)
            return oriented, info


def _lut(curve):
    return [round(255 * curve(level)) for level in _LEVELS]


def _warm_film(rgb, strength):
    def tone(level, amber):
        lift = 0.045 * (1 - level) ** 2
        shoulder = 0.036 * level ** 3
        return level + strength * (lift - shoulder + amber * level * (1 - level))

    toned = rgb.point([value for amber in (0.12, 0.028, -0.10)
                       for value in _lut(lambda level: tone(level, amber))])
    saturated = ImageEnhance.Color(toned).enhance(1 + 0.08 * strength)
    # Fade the saturation boost close to the RGB gamut boundaries.
    mask_lut = _lut(lambda level: min(1, 8 * level, 8 * (1 - level)))
    red, green, blue = toned.split()
    headroom = ImageChops.darker(red.point(mask_lut), green.point(mask_lut))
    headroom = ImageChops.darker(headroom, blue.point(mask_lut))
    return Image.composite(saturated, toned, headroom)


def _match_palette(rgb, target_hex, strength):
    target = tuple(int(target_hex[index:index + 2], 16) for index in (1, 3, 5))
    neutral = sum(channel * weight for channel, weight in zip(target, _REC_709))
    desaturated = ImageEnhance.Color(rgb).enhance(1 - 0.18 * strength)

    def tint(level, offset):
        headroom = 1 - level ** 2 if offset >= 0 else level * (2 - level)
        return level + offset * headroom

    offsets = [0.23 * strength * (channel - neutral) / 255 for channel in target]
    tinted = desaturated.point([value for offset in offsets
                                for value in _lut(lambda level: tint(level, offset))])
    mask = rgb.convert('L', _REC_709).point(_lut(lambda level: 6.75 * level * (1 - level) ** 2))
    return Image.composite(tinted, desaturated, mask)


def _grade_rgb(rgb, mode, target_hex, strength):
    if strength == 0:
        return rgb
    if mode == 'monochrome':
        curve = _lut(lambda level: level + 0.44 * level * (1 - level) * (level - 0.5))
        mono = rgb.convert('L', _REC_709).point(curve).convert('RGB')
        return Image.blend(rgb, mono, strength)
    if mode == 'cool_desat':
        desaturated = ImageEnhance.Color(rgb).enhance(1 - 0.65 * strength)
        return desaturated.point([value for shift in (-0.11, 0.018, 0.15)
                                  for value in _lut(lambda level: level + shift * strength * level * (1 - level))])
    if mode == 'warm_film':
        return _warm_film(rgb, strength)
    return _match_palette(rgb, target_hex, strength)


def _on_white(image):
    if image.mode == 'RGB':
        return image
    background = Image.new('RGB', image.size, 'white')
    background.paste(image, mask=image.getchannel('A'))
    return background


def _preview(before, after, mode):
    bounds = (640, 480)

    def thumbnail(image):
        if image.width >= 2 * bounds[0] * image.height:
            return image.resize((bounds[0], 1), Image.Resampling.LANCZOS)
        if image.height >= 2 * bounds[1] * image.width:
            return image.resize((1, bounds[1]), Image.Resampling.LANCZOS)
        return ImageOps.contain(image, bounds, Image.Resampling.LANCZOS)

    left, right = thumbnail(before), thumbnail(after)
    panel_width = max(144, left.width)
    header_height = 24
    preview = Image.new('RGB', (2 * panel_width, left.height + header_height), 'white')
    draw = ImageDraw.Draw(preview)
    for x, image, label in ((0, left, 'BEFORE'), (panel_width, right, f'AFTER ({mode})')):
        draw.text((x + 6, 5), label, fill='#202020')
        preview.paste(_on_white(image), (x + (panel_width - image.width) // 2, header_height))
    return preview


def _check_destination(directory, path, protected):
    existing = _file_stat(directory, path)
    if existing is not None and any(os.path.samestat(existing, info) for info in protected):
        raise ValueError(f'Destination must not overwrite the input or the other output: {path}')
    return existing


def _save_atomic(directory, path, image, quality, protected):
    image_format = _FORMATS[path.suffix.lower()]
    if image_format == 'JPEG':
        options = {'quality': quality, 'optimize': True}
    elif image_format == 'WEBP':
        options = {'lossless': True, 'method': 0, 'exact': True}
    else:
        options = {'compress_level': 1}

    temporary = f'.grade-{uuid.uuid4().hex}.tmp'
    descriptor = os.open(temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
    try:
        with os.fdopen(descriptor, 'w+b') as stream:
            image.save(stream, format=image_format, **options)
            stream.seek(0)
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            info = os.fstat(stream.fileno())
        _check_destination(directory, path, protected)
        os.replace(temporary, path.name, src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass
    return digest, info


def grade_image(input_path, output_path, *, mode, target_hex=None, strength=0.75,
                preview_path=None, task_root=None, quality=90) -> dict:
    """Grade a photo and return a receipt for the written image."""
    if mode not in MODES:
        raise ValueError(f'Unknown mode: {mode}')
    if type(strength) not in (int, float) or not 0 <= strength <= 1:
        raise ValueError('Strength must be a number between 0 and 1')
    strength = float(strength)
    if target_hex is not None:
        if not isinstance(target_hex, str) or not re.fullmatch(r'#?[0-9a-fA-F]{6}', target_hex):
            raise ValueError('target_hex must be a six-digit hexadecimal color')
        target_hex = '#' + target_hex.lstrip('#').upper()
    elif mode == 'match_palette':
        raise ValueError('match_palette requires target_hex')

    root = Path(task_root).resolve(strict=True) if task_root is not None else None
    in_path = _checked_path(input_path, root)
    out_path = _checked_path(output_path, root)
    prev_path = _checked_path(preview_path, root) if preview_path is not None else None
    if in_path == out_path or in_path == prev_path:
        raise ValueError('Destination must not overwrite the input')
    if out_path == prev_path:
        raise ValueError('Output and preview must use different paths')
    if prev_path is not None and prev_path.suffix.lower() == '.webp':
        raise ValueError('Preview must be a JPEG or PNG image')

    with ExitStack() as stack:
        input_dir = stack.enter_context(_open_parent(in_path))
        output_dir = stack.enter_context(_open_parent(out_path))
        before, input_info = _read_photo(input_dir, in_path)
        protected = (input_info,)
        old_output = _check_destination(output_dir, out_path, protected)
        if prev_path is not None:
            preview_dir = stack.enter_context(_open_parent(prev_path))
            _check_destination(preview_dir, prev_path, protected + ((old_output,) if old_output else ()))

        if before.mode == 'RGBA' and strength == 0:
            after = before
        else:
            rgb = before if before.mode == 'RGB' else before.convert('RGB')
            after = _grade_rgb(rgb, mode, target_hex, strength)
            if before.mode == 'RGBA':
                after.putalpha(before.getchannel('A'))
        output = _on_white(after) if _FORMATS[out_path.suffix.lower()] == 'JPEG' else after
        digest, written = _save_atomic(output_dir, out_path, output, quality, protected)
        if prev_path is not None:
            preview = _preview(before, after, mode)
            _save_atomic(preview_dir, prev_path, preview, quality, protected + (written,))

    return {
        'ok': True,
        'input': str(in_path),
        'output': str(out_path),
        'mode': mode,
        'strength': round(strength, 4),
        'target_hex': target_hex,
        'size': list(output.size),
        'has_alpha': output.mode == 'RGBA',
        'sha256': digest,
        'bytes': written.st_size,
        'preview': str(prev_path) if prev_path is not None else None,
    }


def generate_paper_grain(output_path, *, base_hex='#F6F1E7', width=256, height=256,
                         intensity=0.035, seed=42, task_root=None, quality=92) -> dict:
    """Create a subtle deterministic seamless-friendly paper/film micro-grain tile."""
    if not isinstance(base_hex, str) or not re.fullmatch(r'#?[0-9a-fA-F]{6}', base_hex):
        raise ValueError('base_hex must be a six-digit hexadecimal color')
    base_hex = '#' + base_hex.lstrip('#').upper()
    if type(width) is not int or type(height) is not int or not (16 <= width <= 2048 and 16 <= height <= 2048):
        raise ValueError('width and height must be integers between 16 and 2048')
    if type(intensity) not in (int, float) or not 0 <= float(intensity) <= 0.15:
        raise ValueError('intensity must be between 0 and 0.15')
    intensity = float(intensity)
    root = Path(task_root).resolve(strict=True) if task_root is not None else None
    out_path = _checked_path(output_path, root)
    br, bg, bb = (int(base_hex[i:i + 2], 16) for i in (1, 3, 5))
    rng = random.Random(int(seed))
    amp = 255.0 * intensity
    buf = bytearray(width * height * 3)
    idx = 0
    for y in range(height):
        row_bias = (rng.random() - 0.5) * amp * 0.25 if (y % 2 == 0) else 0.0
        for _ in range(width):
            delta = (rng.random() - 0.5) * 2.0 * amp + row_bias
            chroma = (rng.random() - 0.5) * amp * 0.22
            r = max(0, min(255, round(br + delta + chroma)))
            g = max(0, min(255, round(bg + delta)))
            b = max(0, min(255, round(bb + delta - chroma)))
            buf[idx] = r; buf[idx + 1] = g; buf[idx + 2] = b
            idx += 3
    tile = Image.frombytes('RGB', (width, height), bytes(buf))
    with _open_parent(out_path) as output_dir:
        _check_destination(output_dir, out_path, ())
        digest, written = _save_atomic(output_dir, out_path, tile, quality, ())
    return {
        'ok': True,
        'output': str(out_path),
        'mode': 'paper_grain',
        'base_hex': base_hex,
        'intensity': round(intensity, 4),
        'seed': int(seed),
        'size': [width, height],
        'sha256': digest,
        'bytes': written.st_size,
    }


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def _main():
    parser = _ArgumentParser(description=__doc__)
    parser.add_argument('input_path', metavar='INPUT', nargs='?')
    parser.add_argument('--mode', choices=MODES)
    parser.add_argument('--paper-grain', action='store_true',
                        help='Generate a subtle matte paper/film micro-grain tile instead of grading INPUT')
    parser.add_argument('--base-hex', default='#F6F1E7')
    parser.add_argument('--width', type=int, default=256)
    parser.add_argument('--height', type=int, default=256)
    parser.add_argument('--intensity', type=float, default=0.035)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--output', dest='output_path', required=True)
    parser.add_argument('--target-hex')
    parser.add_argument('--strength', type=float, default=0.75)
    parser.add_argument('--preview', dest='preview_path')
    parser.add_argument('--task-root')
    parser.add_argument('--quality', type=int, default=90)
    try:
        ns = parser.parse_args()
        if ns.paper_grain:
            receipt = generate_paper_grain(
                ns.output_path, base_hex=ns.base_hex, width=ns.width, height=ns.height,
                intensity=ns.intensity, seed=ns.seed, task_root=ns.task_root, quality=ns.quality,
            )
        else:
            if not ns.input_path or not ns.mode:
                raise ValueError('INPUT and --mode are required unless --paper-grain is set')
            receipt = grade_image(
                ns.input_path, ns.output_path, mode=ns.mode, target_hex=ns.target_hex,
                strength=ns.strength, preview_path=ns.preview_path, task_root=ns.task_root,
                quality=ns.quality,
            )
    except (ValueError, OSError, SyntaxError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(receipt))
    return 0


if __name__ == '__main__':
    raise SystemExit(_main())

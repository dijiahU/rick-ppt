"""Pixel statistics, file safety, and CLI behavior for photo grading."""

import hashlib
import json
import os
import struct
import subprocess
import sys
import zlib

from PIL import Image, ImageStat
import pytest

import photo_grade
from photo_grade import grade_image


@pytest.fixture
def task_dir(tmp_path):
    return tmp_path.resolve()


@pytest.fixture
def color_photo(task_dir):
    path = task_dir / 'original.png'
    swatches = [(224, 61, 43), (35, 151, 88), (41, 95, 185), (216, 155, 82)]
    pixels = b''.join(bytes(color) * 24 for color in swatches)
    Image.frombytes('RGB', (96, 48), pixels * 48).save(path)
    return path


def _saturation(image):
    return ImageStat.Stat(image.convert('HSV')).mean[1]


def _blue_bias(image):
    red, _, blue = ImageStat.Stat(image).mean
    return blue - red


def _run_cli(*args):
    return subprocess.run(
        [sys.executable, '-W', 'error', photo_grade.__file__, *map(str, args)],
        capture_output=True, text=True, check=False,
    )


def test_monochrome_full_strength_and_partial_desaturation(color_photo, task_dir):
    full = task_dir / 'monochrome.png'
    partial = task_dir / 'partial.png'
    grade_image(color_photo, full, mode='monochrome', strength=1.0)
    grade_image(color_photo, partial, mode='monochrome', strength=0.65)

    with Image.open(full) as mono, Image.open(partial) as mixed, Image.open(color_photo) as original:
        red, green, blue = (band.tobytes() for band in mono.split())
        assert red == green == blue
        assert 0 < _saturation(mixed) < 0.6 * _saturation(original)


def test_monochrome_uses_rec709_luminance(task_dir):
    source, output = task_dir / 'primaries.png', task_dir / 'mono.png'
    Image.frombytes('RGB', (3, 1), bytes((255, 0, 0, 0, 255, 0, 0, 0, 255))).save(source)
    grade_image(source, output, mode='monochrome', strength=1)

    with Image.open(output) as image:
        red, green, blue = image.getchannel('R').tobytes()
        assert red == pytest.approx(54, abs=7)
        assert green == pytest.approx(182, abs=7)
        assert blue == pytest.approx(18, abs=7)


def test_cool_desat_reduces_saturation_and_shifts_blue(color_photo, task_dir):
    output = task_dir / 'cool.png'
    grade_image(color_photo, output, mode='cool_desat')

    with Image.open(color_photo) as original, Image.open(output) as graded:
        assert _saturation(graded) < _saturation(original) * 0.75
        assert _blue_bias(graded) > _blue_bias(original) + 6


def test_warm_film_warms_midtones_and_preserves_highlight_detail(task_dir):
    source, output = task_dir / 'cold.png', task_dir / 'warm.png'
    values = (16, 90, 140, 230, 235, 240, 245, 250, 255)
    pixels = bytes(channel for value in values for channel in (value - 4, value - 2, value))
    Image.frombytes('RGB', (len(values), 1), pixels).save(source)
    grade_image(source, output, mode='warm_film', strength=1.0)

    with Image.open(source) as original, Image.open(output) as graded:
        assert -_blue_bias(graded) > -_blue_bias(original) + 5
        assert graded.getpixel((0, 0))[0] > original.getpixel((0, 0))[0]
        highlight_red = graded.getchannel('R').tobytes()[3:]
        assert list(highlight_red) == sorted(set(highlight_red))
        assert max(high for _, high in graded.getextrema()) < 255


@pytest.mark.parametrize(('target', 'direction'), [('#d19052', -1), ('528bcf', 1)])
def test_match_palette_shifts_midtones_without_tinting_white(task_dir, target, direction):
    source, output = task_dir / 'grays.png', task_dir / 'palette.png'
    Image.frombytes('L', (4, 1), bytes((40, 128, 248, 255))).save(source)
    receipt = grade_image(source, output, mode='match_palette', target_hex=target, strength=1)

    assert receipt['target_hex'] == '#' + target.lstrip('#').upper()
    with Image.open(output) as graded:
        red, _, blue = graded.getpixel((1, 0))
        assert 8 <= direction * (blue - red) < 35
        assert max(graded.getpixel((2, 0))) - min(graded.getpixel((2, 0))) <= 1
        assert graded.getpixel((3, 0)) == (255, 255, 255)


@pytest.mark.parametrize('target', [None, '', '#abc', 'A23FG1', '1234567', 123456])
def test_match_palette_requires_six_hex_digits(color_photo, task_dir, target):
    with pytest.raises(ValueError, match='target_hex'):
        grade_image(color_photo, task_dir / 'out.png', mode='match_palette', target_hex=target)


def test_optional_target_is_also_validated(color_photo, task_dir):
    with pytest.raises(ValueError, match='target_hex'):
        grade_image(color_photo, task_dir / 'out.png', mode='warm_film', target_hex='orange')


@pytest.mark.parametrize('mode', photo_grade.MODES)
def test_zero_strength_preserves_pixels_and_input_bytes(color_photo, task_dir, mode):
    output = task_dir / 'original-look.png'
    before = color_photo.read_bytes()
    receipt = grade_image(color_photo, output, mode=mode, strength=0, target_hex='993399')

    assert color_photo.read_bytes() == before
    assert receipt['strength'] == 0.0
    with Image.open(color_photo) as original, Image.open(output) as graded:
        assert original.tobytes() == graded.tobytes()


@pytest.mark.parametrize('strength', [-0.1, 1.5, True, float('nan'), float('inf'), '0.75'])
def test_invalid_strength(color_photo, task_dir, strength):
    with pytest.raises(ValueError, match='Strength'):
        grade_image(color_photo, task_dir / 'out.png', mode='monochrome', strength=strength)


@pytest.mark.parametrize(('source_mode', 'suffix'), [('RGBA', '.png'), ('LA', '.png'),
                                                    ('P', '.png'), ('RGBA', '.webp')])
def test_transparent_images_keep_the_full_alpha_channel(task_dir, source_mode, suffix):
    source, output = task_dir / 'transparent.png', task_dir / ('out' + suffix)
    if source_mode == 'P':
        original = Image.frombytes('P', (3, 1), bytes((0, 1, 2)))
        original.putpalette([180, 60, 40, 140, 125, 60, 60, 90, 200])
        original.info['transparency'] = bytes((0, 97, 255))
    else:
        color = (180, 60, 40) if source_mode == 'RGBA' else (120,)
        original = Image.frombytes(source_mode, (3, 1), bytes(color + (0,) + color + (97,) + color + (255,)))
    original.save(source)
    original_bytes = source.read_bytes()

    receipt = grade_image(source, output, mode='cool_desat')

    assert receipt['has_alpha'] is True
    assert source.read_bytes() == original_bytes
    with Image.open(output) as graded:
        assert graded.mode == 'RGBA'
        assert graded.getchannel('A').tobytes() == bytes((0, 97, 255))


def test_rgba_to_jpeg_composites_against_white(task_dir):
    source, output = task_dir / 'transparent.png', task_dir / 'opaque.jpg'
    original = Image.new('RGBA', (48, 16), (255, 0, 0, 0))
    original.paste((0, 0, 255, 128), (16, 0, 32, 16))
    original.paste((0, 0, 255, 255), (32, 0, 48, 16))
    original.save(source)

    receipt = grade_image(source, output, mode='monochrome', strength=0, quality=95)

    assert receipt['has_alpha'] is False
    with Image.open(output) as graded:
        assert graded.mode == 'RGB'
        assert graded.getpixel((8, 8)) == (255, 255, 255)
        assert graded.getpixel((24, 8)) == pytest.approx((127, 127, 255), abs=3)
        assert graded.getpixel((40, 8)) == pytest.approx((0, 0, 255), abs=3)


def test_exif_rotation_is_applied_before_grading(task_dir):
    source, output = task_dir / 'rotated.jpg', task_dir / 'upright.png'
    original = Image.new('RGB', (40, 20), (255, 0, 0))
    original.paste((0, 0, 255), (20, 0, 40, 20))
    exif = Image.Exif()
    exif[274] = 6
    original.save(source, exif=exif)

    receipt = grade_image(source, output, mode='monochrome', strength=0)

    assert receipt['size'] == [20, 40]
    with Image.open(source) as original, Image.open(output) as graded:
        assert graded.getpixel((10, 10)) == original.getpixel((10, 9))
        assert graded.getpixel((10, 30)) == original.getpixel((30, 9))
        assert graded.getexif().get(274) in (None, 1)


def test_rejects_input_as_output_or_preview(color_photo, task_dir):
    output = task_dir / 'out.png'
    before = color_photo.read_bytes()
    with pytest.raises(ValueError, match='overwrite'):
        grade_image(color_photo, color_photo, mode='monochrome')
    with pytest.raises(ValueError, match='overwrite'):
        grade_image(color_photo, output, mode='monochrome', preview_path=color_photo)
    alias = task_dir / 'alias.png'
    os.link(color_photo, alias)
    with pytest.raises(ValueError, match='overwrite'):
        grade_image(color_photo, alias, mode='monochrome')
    assert color_photo.read_bytes() == before
    assert not output.exists()


@pytest.mark.parametrize('location', ['input', 'output', 'preview', 'parent', 'parent_with_dotdot'])
def test_rejects_symlinks_in_every_path(color_photo, task_dir, location):
    paths = {'input': color_photo, 'output': task_dir / 'out.png', 'preview': None}
    if location.startswith('parent'):
        real = task_dir / 'real'
        real.mkdir()
        link = task_dir / 'folder'
        link.symlink_to(real, target_is_directory=True)
        paths['output'] = link / ('../out.png' if location.endswith('dotdot') else 'out.png')
    else:
        link = task_dir / 'link.png'
        link.symlink_to(color_photo if location == 'input' else task_dir / 'missing.png')
        paths[location] = link

    with pytest.raises(ValueError, match='symlink'):
        grade_image(paths['input'], paths['output'], mode='monochrome', preview_path=paths['preview'],
                    task_root=task_dir)


@pytest.mark.parametrize('location', ['input', 'output', 'preview'])
def test_rejects_paths_outside_task_root(color_photo, task_dir, location):
    root = task_dir / 'root'
    root.mkdir()
    inside = root / 'inside.png'
    inside.write_bytes(color_photo.read_bytes())
    paths = {'input': inside, 'output': root / 'out.png', 'preview': None}
    paths[location] = root / '..' / ('original.png' if location == 'input' else 'escaped.png')

    with pytest.raises(ValueError, match='task root'):
        grade_image(paths['input'], paths['output'], mode='monochrome', preview_path=paths['preview'],
                    task_root=root)
    assert not (task_dir / 'escaped.png').exists()


def test_rejects_unsupported_extension(color_photo, task_dir):
    with pytest.raises(ValueError, match='extension'):
        grade_image(color_photo, task_dir / 'out.gif', mode='monochrome')


@pytest.mark.parametrize('height', [10001, 25000, 50000])
def test_rejects_excessive_pixel_count_before_decoding(color_photo, task_dir, height, monkeypatch):
    data = color_photo.read_bytes()
    # Change the PNG size in IHDR while leaving the compressed pixel data small.
    header = b'IHDR' + struct.pack('>II', 4000, height) + data[24:29]
    color_photo.write_bytes(data[:12] + header + struct.pack('>I', zlib.crc32(header)) + data[33:])
    output = task_dir / 'out.png'

    def reject_decode(*args, **kwargs):
        pytest.fail('Oversized image reached EXIF transpose and decoding')

    monkeypatch.setattr(photo_grade.ImageOps, 'exif_transpose', reject_decode)
    with pytest.raises(ValueError, match='40,000,000 pixels'):
        grade_image(color_photo, output, mode='monochrome')
    assert not output.exists()


@pytest.mark.parametrize('phase', ['encode', 'replace'])
def test_atomic_write_cleans_temporary_file_on_failure(color_photo, task_dir, monkeypatch, phase):
    output = task_dir / 'out.png'
    output.write_bytes(b'previous output')

    def fail(*args, **kwargs):
        assert len(list(task_dir.glob('.grade-*.tmp'))) == 1
        raise OSError('simulated write failure')

    if phase == 'encode':
        monkeypatch.setattr(Image.Image, 'save', fail)
    else:
        monkeypatch.setattr(photo_grade.os, 'replace', fail)
    with pytest.raises(OSError, match='simulated write failure'):
        grade_image(color_photo, output, mode='monochrome')
    assert output.read_bytes() == b'previous output'
    assert not list(task_dir.glob('.grade-*.tmp'))


@pytest.mark.parametrize('suffix', ['.png', '.jpg'])
def test_cli_success_reports_output_and_writes_side_by_side_preview(task_dir, suffix):
    source = task_dir / 'original.png'
    output = task_dir / 'graded.png'
    preview = task_dir / ('preview' + suffix)
    Image.new('RGB', (800, 600), (230, 90, 40)).save(source)
    result = _run_cli(source, '--mode', 'monochrome', '--strength', '1', '--output', output,
                      '--preview', preview, '--task-root', task_dir, '--quality', '92')

    assert result.returncode == 0, result.stderr
    assert result.stderr == ''
    assert json.loads(result.stdout) == {
        'ok': True, 'input': str(source), 'output': str(output), 'mode': 'monochrome',
        'strength': 1.0, 'target_hex': None, 'size': [800, 600], 'has_alpha': False,
        'sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
        'bytes': output.stat().st_size, 'preview': str(preview),
    }
    with Image.open(preview) as image:
        assert image.format == ('JPEG' if suffix == '.jpg' else 'PNG')
        assert image.size == (1280, 504)
        assert image.getpixel((320, 240)) == pytest.approx((230, 90, 40), abs=3)
        red, green, blue = image.getpixel((960, 240))
        assert red == green == blue
        for left in (0, 640):
            assert image.crop((left, 0, left + 144, 24)).convert('L').getextrema()[0] < 100
    assert not list(task_dir.glob('.grade-*.tmp'))


@pytest.mark.parametrize(('source_size', 'preview_size', 'sample_x'), [
    ((1280, 1), (1280, 25), 320),
    ((1, 960), (288, 504), 71),
])
def test_preview_keeps_one_pixel_for_extreme_aspect_ratios(task_dir, source_size, preview_size, sample_x):
    source, output, preview = (task_dir / name for name in ('original.png', 'graded.png', 'preview.png'))
    Image.new('RGB', source_size, (230, 90, 40)).save(source)
    grade_image(source, output, mode='monochrome', preview_path=preview)

    with Image.open(preview) as image:
        assert image.size == preview_size
        assert image.getpixel((sample_x, 24)) == (230, 90, 40)


@pytest.mark.parametrize(('options', 'message'), [
    (('--mode', 'invalid'), 'invalid choice'),
    (('--mode', 'match_palette'), 'target_hex'),
    (('--mode', 'monochrome', '--strength', 'not-a-number'), 'invalid float'),
    (('--mode', 'monochrome', '--task-root', '.'), 'task root'),
])
def test_cli_errors_are_json_on_stderr(color_photo, task_dir, options, message):
    output = task_dir / 'out.png'
    result = _run_cli(color_photo, '--output', output, *options)

    assert result.returncode == 1
    assert result.stdout == ''
    error = json.loads(result.stderr)
    assert error['ok'] is False
    assert message in error['error']
    assert not output.exists()


def test_paper_grain_cli_and_determinism(task_dir):
    from photo_grade import generate_paper_grain
    out1 = task_dir / 'grain1.png'
    out2 = task_dir / 'grain2.png'
    out3 = task_dir / 'grain3.png'
    r1 = generate_paper_grain(out1, base_hex='#F6F1E7', width=64, height=64, intensity=0.035, seed=7, task_root=task_dir)
    r2 = generate_paper_grain(out2, base_hex='f6f1e7', width=64, height=64, intensity=0.035, seed=7, task_root=task_dir)
    assert r1['ok'] is True and r1['mode'] == 'paper_grain'
    assert r1['sha256'] == r2['sha256']
    assert out1.read_bytes() == out2.read_bytes()
    with Image.open(out1) as im:
        assert im.size == (64, 64) and im.mode == 'RGB'
        px = list(im.getdata())
        # Should hover around #F6F1E7 (246, 241, 231) with subtle non-zero variance.
        assert len(set(px)) > 20
        avg_r = sum(p[0] for p in px) / len(px)
        assert 235 <= avg_r <= 253
    res = _run_cli('--paper-grain', '--base-hex', '#151B18', '--width', '32', '--height', '32',
                   '--intensity', '0.03', '--output', out3, '--task-root', task_dir)
    assert res.returncode == 0
    payload = json.loads(res.stdout)
    assert payload['ok'] is True and payload['base_hex'] == '#151B18' and out3.is_file()
    with pytest.raises(ValueError, match='intensity'):
        generate_paper_grain(task_dir / 'bad.png', intensity=0.5, task_root=task_dir)
    missing = _run_cli('--output', task_dir / 'missing.png')
    assert missing.returncode == 1 and 'required' in json.loads(missing.stderr)['error']

import json
import zipfile
from pathlib import Path

import pytest
from lxml import etree

from pptx_core.common import PptxError, sha256
from pptx_core.diff import diff
from pptx_core.manifest import affected_slides, manifest
from pptx_core.package import Workspace, pack, safe_extract, unpack
from pptx_core.relationships import relationships, resolve_target, reverse_refs, slide_parts
from pptx_core.snapshots import rollback, snapshot
from pptx_core.validator import validate


def test_unpack_native_parts_and_bytes(ws, deck):
    assert validate(ws.root).ok
    assert sha256(deck) == sha256(ws.home / "original.pptx")
    with zipfile.ZipFile(deck) as source:
        for name in source.namelist():
            assert source.read(name) == (ws.root / name).read_bytes()
    assert (ws.home / "original.pptx").stat().st_mode & 0o222 == 0
    assert not ws.state["dirty"]


@pytest.mark.parametrize("target,expected", [("../media/a%20b.png", "ppt/media/a b.png"),
                                            ("/ppt/media/a.png", "ppt/media/a.png"),
                                            ("../media/a.png#x", "ppt/media/a.png")])
def test_target_resolution(target, expected):
    assert resolve_target("ppt/slides/slide1.xml", target) == expected


@pytest.mark.parametrize("target", ["../../../outside", "https://example.com/a", "..\\bad", "//host/a"])
def test_unsafe_relationship(target):
    with pytest.raises(PptxError):
        resolve_target("ppt/slides/slide1.xml", target)


@pytest.mark.parametrize("member", ["../escape", "/absolute", "ppt/../../escape", "ppt\\escape", "C:/x"])
def test_zip_slip(tmp_path, member):
    source = tmp_path / "bad.pptx"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr(member, b"bad")
    target = tmp_path / "extract"
    target.mkdir()
    with pytest.raises(PptxError):
        safe_extract(source, target)
    assert not list(target.iterdir())


def test_duplicate_zip_and_symlink(tmp_path):
    for variant in ("duplicate", "symlink"):
        path = tmp_path / (variant + ".pptx")
        with zipfile.ZipFile(path, "w") as z:
            if variant == "duplicate":
                z.writestr("ppt/A.xml", "a")
                z.writestr("ppt/a.xml", "b")
            else:
                info = zipfile.ZipInfo("link")
                info.external_attr = 0o120777 << 16
                z.writestr(info, "../secret")
        with pytest.raises(PptxError):
            unpack(path)


def test_reordered_slides(ws):
    p = ws.root / "ppt/presentation.xml"
    tree = etree.fromstring(p.read_bytes())
    ids = tree.find("{*}sldIdLst")
    ids.insert(0, ids[-1])
    p.write_bytes(etree.tostring(tree))
    assert slide_parts(ws.root)[0] == "ppt/slides/slide3.xml"
    assert affected_slides(ws.root, ["ppt/slides/slide3.xml"]) == [1]
    assert affected_slides(ws.root, ["ppt/theme/theme1.xml"]) == "ALL"


@pytest.mark.parametrize("kind", ["xml", "relationship", "shape", "content-type", "namespace", "target", "doctype"])
def test_validation_rejects_corruption(ws, kind):
    p = ws.root / "ppt/slides/slide1.xml"
    text = p.read_text()
    if kind == "xml":
        p.write_text(text + "<")
    elif kind == "relationship":
        p.write_text(text.replace('r:embed="rId2"', 'r:embed="rId999"'))
    elif kind == "shape":
        p.write_text(text.replace('id="3"', 'id="2"', 1))
    elif kind == "content-type":
        (ws.root / "ppt/media/new.unknown").write_bytes(b"x")
    elif kind == "namespace":
        p = ws.root / "ppt/presentation.xml"
        p.write_text(p.read_text().replace("presentationml/2006/main", "invalid"))
    elif kind == "target":
        (ws.root / "ppt/media/image1.png").unlink()
    else:
        p.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x>&e;</x>')
    assert not validate(ws.root).ok


def test_unused_media_and_rels_are_permitted(ws):
    (ws.root / "ppt/media/orphan.png").write_bytes((ws.root / "ppt/media/image1.png").read_bytes())
    assert validate(ws.root).ok


def test_reverse_refs_shared_image(ws):
    refs = reverse_refs(ws.root, "ppt/media/image1.png")
    assert len(refs) == 3
    assert all(r["id"] == "rId2" for r in refs)


def test_snapshot_rollback_preserves_recovery(ws):
    original = manifest(ws.root)
    ident = snapshot(ws)
    p = ws.root / "ppt/slides/slide1.xml"
    p.write_text(p.read_text().replace("Original title 1", "Edited title"))
    result = rollback(ws, ident)
    assert not diff(ws)["modified"]
    assert (ws.home / "snapshots" / result["recovery_snapshot"] / "workspace" / "ppt/slides/slide1.xml").read_text().find("Edited title") >= 0
    assert manifest(ws.root).keys() == original.keys()
    with pytest.raises(PptxError):
        rollback(ws, "../outside")


def test_modified_bytes_tracking_and_diff(ws):
    path = ws.root / "ppt/slides/slide1.xml"
    path.write_text(path.read_text().replace("Original title 1", "Original title X"))
    ws.refresh()
    assert ws.state["changed_slides"] == [1]
    assert diff(ws)["modified"] == ["ppt/slides/slide1.xml"]
    assert "Original title X" in diff(ws, "slide1")


def test_symlink_workspace_rejected(ws, tmp_path):
    (ws.root / "leak").symlink_to(tmp_path)
    assert not validate(ws.root).ok


def test_unpack_name_collision_does_not_overwrite(ws, deck):
    other = unpack(deck)
    assert other.home != ws.home
    assert other.home.name.endswith("-2")


def test_slim_rewrites_package_wide_relationships_and_freezes_exact_zip_baseline(ws, tmp_path, monkeypatch):
    import random
    from PIL import Image
    from pptx_core.package import export, slim_workspace_media

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / 'runner'))
    from repair_bootstrap import _parts
    root = ws.root
    original, original_manifest = (ws.home / 'original.pptx').read_bytes(), ws.state['original_manifest']
    media = root / 'ppt/media'
    png = media / 'A photo.png'
    rgb = Image.frombytes('RGB', (800, 600), random.Random(42).randbytes(800 * 600 * 3))
    # Low-frequency image stays above the PNG size threshold and compresses well as JPEG.
    rgb = rgb.resize((400, 300)).resize((800, 600), Image.Resampling.BILINEAR)
    rgb.putalpha(254)
    rgb.save(png, compress_level=0)
    duplicate = media / 'Z.png'
    duplicate.write_bytes(png.read_bytes())
    before_size = png.stat().st_size
    existing = media / 'A photo.jpg'
    rgb.convert('RGB').resize((2, 2)).save(existing)
    orphan = media / 'unused.png'
    orphan.write_bytes(b'orphan')
    relationships = root / '_rels/.rels'
    rels = etree.parse(str(relationships)).getroot()
    rel_tag = rels[0].tag
    etree.SubElement(rels, rel_tag, Id='opaque', Type='urn:test', Target='/ppt/media/Z.png')
    etree.SubElement(rels, rel_tag, Id='reserved', Type='urn:test', Target='ppt/media/A%20photo.jpg')
    etree.SubElement(rels, rel_tag, Id='external', Type='urn:test', Target='ppt/media/unused.png', TargetMode='External')
    relationships.write_bytes(etree.tostring(rels))
    path = root / 'customXml/_rels/item1.xml.rels'
    path.parent.mkdir(parents=True)
    (root / 'customXml/item1.xml').write_text('<data/>')
    rels = etree.Element(f'{{{etree.QName(rel_tag).namespace}}}Relationships')
    etree.SubElement(rels, rel_tag, Id='photo', Type='urn:test', Target='../ppt/media/A%20photo.png')
    path.write_bytes(etree.tostring(rels))
    ct = root / '[Content_Types].xml'
    types = etree.parse(str(ct)).getroot()
    for name in ('A%20photo.png', 'Z.png', 'unused.png'):
        etree.SubElement(types, '{'+etree.QName(types).namespace+'}Override', PartName='/ppt/media/'+name,
                         ContentType='image/png')
    ct.write_bytes(etree.tostring(types))
    embed = next((root / 'ppt/embeddings').iterdir())
    embed_bytes = embed.read_bytes()
    stats = slim_workspace_media(root)
    jpg = media / 'A photo-2.jpg'
    assert stats == {'removed_orphans': 1, 'orphan_bytes_saved': 6, 'deduped_files': 1,
                     'dedup_bytes_saved': before_size, 'compressed_pngs': 1,
                     'png_bytes_saved': before_size - jpg.stat().st_size}
    assert not any(p.exists() for p in (png, duplicate, orphan))
    assert embed.read_bytes() == embed_bytes
    assert 'Target="/ppt/media/A%20photo-2.jpg"' in relationships.read_text()
    assert 'Target="../ppt/media/A%20photo-2.jpg"' in path.read_text()
    assert 'Target="ppt/media/unused.png" TargetMode="External"' in relationships.read_text()
    assert not any(t.get('PartName', '').endswith(('Z.png', 'unused.png', 'photo.png'))
                   for t in etree.parse(str(ct)).getroot())
    assert ('jpg', 'image/jpeg') in [(t.get('Extension'), t.get('ContentType')) for t in etree.parse(str(ct)).getroot()]
    before = manifest(root)
    assert not any(slim_workspace_media(root).values())
    assert manifest(root) == before
    orphan.write_bytes(b'another orphan for export')
    monkeypatch.setattr('pptx_core.renderer.render_package', lambda *a, **k: {'pages': []})
    output = export(ws, tmp_path / 'slim.pptx')
    assert ws.state['baseline'] == _parts(output.read_bytes())
    assert Workspace(ws.home).state['baseline'] == ws.state['baseline']
    assert ws.state['latest_output'] == str(output)
    assert ws.state['last_compatibility']['artifact_sha256'] == sha256(output)
    assert ws.state['original_manifest'] == original_manifest and (ws.home / 'original.pptx').read_bytes() == original


def test_slim_png_transparency_and_animation(ws):
    from PIL import Image
    from pptx_core.package import slim_workspace_media
    photo = ws.root / 'ppt/media/image1.png'
    for kind in ('alpha', 'palette', 'animated'):
        image = Image.new('RGBA', (800, 600), 'red')
        if kind == 'alpha':
            image.putpixel((0, 0), (255, 0, 0, 253))
        if kind == 'palette':
            image = image.convert('RGB')
            image.save(photo, transparency=(255, 0, 0), compress_level=0)
        elif kind == 'animated':
            image.save(photo, save_all=True, append_images=[Image.new('RGBA', image.size, 'blue')], compress_level=0)
        else:
            image.save(photo, compress_level=0)
        assert photo.stat().st_size > 600 * 1024
        before = manifest(ws.root)
        assert not any(slim_workspace_media(ws.root).values())
        assert manifest(ws.root) == before


def test_slim_does_not_follow_symlink(ws, tmp_path):
    from pptx_core.package import slim_workspace_media
    outside = tmp_path / 'outside'
    outside.write_bytes(b'keep')
    (ws.root / 'ppt/media/orphan.png').symlink_to(outside)
    with pytest.raises(PptxError, match='Symlinks'):
        slim_workspace_media(ws.root)
    assert outside.read_bytes() == b'keep'


def test_export_can_preserve_orphan_and_no_op_pack(ws, tmp_path, monkeypatch):
    from pptx_core.package import export
    orphan = ws.root / 'ppt/media/unused.png'
    orphan.write_bytes((ws.root / 'ppt/media/image1.png').read_bytes())
    monkeypatch.setattr('pptx_core.renderer.render_package', lambda *a, **k: {'pages': []})
    dest = export(ws, tmp_path / 'preserved.pptx', slim=False)
    with zipfile.ZipFile(dest) as archive:
        assert archive.read('ppt/media/unused.png') == orphan.read_bytes()
    assert ws.state['last_compatibility']['artifact_sha256'] == sha256(dest)

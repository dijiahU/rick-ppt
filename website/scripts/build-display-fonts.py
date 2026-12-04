#!/usr/bin/env python3
"""Subset the heavy CJK display face to the glyphs the landing headings use.

The landing page sets its Latin headings in Archivo. Chinese and Japanese headings
need a face of the same weight on every platform, but a full CJK font is megabytes,
so only the characters that appear in the heading strings are kept.

Run again whenever a heading changes (fontTools and brotli required):

    python3 scripts/build-display-fonts.py NotoSansSC-Black.woff2 NotoSansJP-Black.woff2

Sources: Noto Sans SC / JP, weight 900 (SIL Open Font License 1.1), for example the
`chinese-simplified-900-normal` and `japanese-900-normal` files of @fontsource.
"""
import re, sys
from pathlib import Path
from fontTools import subset
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
KEYS = ("heading", "workspaceTitle", "history", "workflow")
SOURCES = ("lib/gallery-i18n.ts", "lib/landing-i18n.ts", "lib/i18n.ts")
CJK = re.compile(r"[　-ヿ㐀-鿿＀-￯]")


def heading_text() -> str:
    found = []
    for name in SOURCES:
        text = (ROOT / name).read_text(encoding="utf-8")
        for key in KEYS:
            found += [m.group(2) for m in re.finditer(rf"""\b{key}:\s*(['"])(.*?)\1""", text)]
    # The wall heading lives beside its component.
    decks = (ROOT / "app/example-decks.tsx").read_text(encoding="utf-8")
    found += re.findall(r"<h2[^>]*>\{zh\?'([^']*)'", decks)
    return "".join(sorted(set(CJK.findall("".join(found)))))


def build(source: str, target: str, text: str) -> None:
    options = subset.Options()
    options.flavor = "woff2"
    options.layout_features = ["kern", "palt"]
    options.name_IDs = [1, 2]
    options.notdef_outline = True
    font = TTFont(source)
    subsetter = subset.Subsetter(options)
    subsetter.populate(text=text)
    subsetter.subset(font)
    subset.save_font(font, str(ROOT / target), options)
    print(f"{target}: {len(text)} characters, {(ROOT / target).stat().st_size} bytes")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    characters = heading_text()
    build(sys.argv[1], "public/fonts/display-sc.woff2", characters)
    build(sys.argv[2], "public/fonts/display-jp.woff2", characters)

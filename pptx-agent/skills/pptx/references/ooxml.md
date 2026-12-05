# Direct OOXML, Faithful Recreation & Formulas

Use when a design or faithful edit exceeds `native_batch` helpers. **OOXML is the full implementation surface—never flatten slides, rasterize diagrams, or downgrade aesthetics because a helper lacks an effect.** Prefer `op: "xml"` for single-element DrawingML injection, or `lxml` directly on unpacked `ppt/slides/slideN.xml` for multi-part edits.

## 1. Package & Namespace Essentials
- A `.pptx` is an OPC ZIP containing `[Content_Types].xml`, `_rels/.rels`, `ppt/presentation.xml` (`p:sldIdLst` + `ppt/_rels/presentation.xml.rels`), `ppt/slides/slideN.xml` + `ppt/slides/_rels/slideN.xml.rels`, `ppt/media/`, `ppt/charts/`, `ppt/embeddings/`.
- Standard namespaces:
  - `p` = `http://schemas.openxmlformats.org/presentationml/2006/main`
  - `a` = `http://schemas.openxmlformats.org/drawingml/2006/main`
  - `r` = `http://schemas.openxmlformats.org/officeDocument/2006/relationships`
  - `c` = `http://schemas.openxmlformats.org/drawingml/2006/chart`
  - `m` = `http://schemas.openxmlformats.org/officeDocument/2006/math`
- Coordinates are in **EMU** (`1 inch = 914400 EMU`, `1 pt = 12700 EMU`; font `sz` is hundredths of a point, e.g. `2400` = 24 pt; rotation `rot` is 60000ths of a degree; opacity `alpha val` is 0..100000).

## 2. ECMA-376 Child Order & Safe Mutations
PowerPoint rejects out-of-order XML children:
- **`p:spPr`**: `xfrm`, `custGeom | prstGeom`, fill (`noFill | solidFill | gradFill | blipFill | pattFill | grpFill`), `ln`, `effectLst`, `effectDag`, `scene3d`, `sp3d`, `extLst`.
- **`a:rPr`**: `ln`, fill, `effectLst`, `effectDag`, `highlight`, `uLnTx`, `uLn`, `uFillTx`, `uFill`, `latin`, `ea`, `cs`, `sym`, `hlinkClick`, `hlinkMouseOver`, `rtl`, `extLst`.
- **`a:blip`**: `alphaModFix`, `extLst`.
- **Safe mutation checklist**:
  1. Snapshot (`pptx.py --workspace WS snapshot`) before risky XML, master, layout, theme, or relationship edits.
  2. Never reuse duplicate `p:cNvPr/@id` on the same slide; update `p:timing` (`spTgt/@spid`) and `stCxn`/`endCxn` when deleting/duplicating shapes.
  3. Preserve unknown extension markup, `mc:AlternateContent`, Morph metadata, SmartArt, and untouched template bytes.
  4. When touching `slideMasters`, `slideLayouts`, `theme`, or `[Content_Types].xml`, render and inspect the whole affected deck (prefer local slide overrides for single-page changes).
  5. Keep `r:id` unique per `.rels` file with valid relative `Target`; never add external media links, `p:oleObj`, or macros.
  6. Test advanced DrawingML (radial gradients, gradient text, glow, reflection, bevel, custom `a:custGeom` paths, `<p:timing>` Fade/motion) on one slide render at full resolution before propagating.

## 3. Faithful Diagram / Image Recreation (`recreation_tools.py`)
- **Published paper/report figures are evidence**: crop originals from 200–300 dpi PDF renders and place cleanly with editable callouts/captions. Rebuild natively only when values/labels must change, the original is illegible at projection size, animation is needed, or all-native output was requested.
- Inspect regions in source pixels (`[left, top, right, bottom]` after EXIF) and compare before/after renders:
  ```sh
  HOST_PYTHON SCRIPTS/recreation_tools.py inspect --task-root TASK --source reference.png --regions regions.json --grid 200 --out source-inspection
  HOST_PYTHON SCRIPTS/recreation_tools.py compare --task-root TASK --source reference.png --render rendered.png --regions source-inspection/receipt.json --out comparison-v1
  ```
- Pass optional `source_frame` in `native_batch` to work in source pixel coordinates while keeping font/line sizes in points. Pass `--render-box l t r b` if aspect ratios differ.
- Preserve every token, count, cell fill/empty state, arrow direction, feedback loop, and symbol faithfully; never replace a diagram meant for recreation with a single flat image.

## 4. Mathematical Formula Fidelity
- Retain exact equations, definitions, units, signs, and assumptions in `source-notes.md`. Never infer an equation from a blurry web thumbnail.
- **Simple expressions**: native text `runs` with real `baseline: "sup" | "sub"` (never literal underscores `_` or decorative Unicode "math alphabet" letters just to fake italics/bold).
- **Fractions, matrices, sums, integrals**: write verified native Office Math (`<a14:m><m:oMathPara>...`) via `op: "xml"` or `lxml`—do not leave raw LaTeX/MathML strings expecting conversion.
- Distinguish minus sign (`−`, U+2212) vs hyphen, Greek vs Latin lookalikes, and multiplication (`×`). Verify glyph coverage in the actual installed font and inspect a full-size render before propagating.
- Optional diagnostic:
  ```sh
  HOST_PYTHON PLUGIN/skills/pptx/scripts/inspect_formulas.py /absolute/deck.pptx
  ```

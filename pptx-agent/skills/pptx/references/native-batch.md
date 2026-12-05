# Native Composable Primitives (`native_batch`, `native_pages`, `native_edit`, `reveal`)

> **TOOL RULE — Compose with existing primitives first; drop to OOXML before ever downgrading.**
> When existing `native_batch.py` primitives (`text/shape/path/icon/image/connector/table/chart/group/reveal`) can cleanly realize your design, **compose them** rather than reinventing fragile raw XML or manual coordinate layouts (they handle font measurement, glyph checks, atomic rollback, auto IDs, and data-bound charts/tables). **Whenever your design needs anything beyond these parameters**—complex gradients, custom masks, Office Math equations, composite/dual-axis charts, bespoke graphic forms, or advanced animations—**use `op: "xml"` or edit unpacked `slideN.xml` directly with `lxml` (`references/ooxml.md`). NEVER downgrade or flatten a design aesthetic because a helper lacks an option.**

## Running a Single-Page Batch
```sh
HOST_PYTHON PLUGIN/skills/pptx/scripts/native_batch.py --task-root TASK_ROOT --workspace PARTS_OR_SESSION_DIR --input page-1.json
```
- Optional `--check-only` validates and measures on a temporary copy without committing.
- Input schema: `{"version": 1, "batch_id": "page-1-v1", "defaults": {...}, "operations": [...]}` (one page number per batch; author sequentially).
- Every object-producing op needs a unique `id` string inside the batch so later `connector`, `group`, and `reveal` ops can reference it by name (or by positive numeric shape ID).
- `@token` colors (from `deck-style.json`) resolve automatically in `native_batch` (direct `native_canvas` calls take 6-digit hex).
- Optional `defaults` reuses style choices within one batch only (`text`, `shape`, `path`, `connector`, `table`, `chart`, `bars`). Per-op values override defaults.

## Composable Primitives Cheat Sheet

| `op` | Helper | Core Parameters | Key Optional Upgrades |
| :--- | :--- | :--- | :--- |
| **`text`** | `add_text` | `text` **or** `runs`, `font_file`, `size`, `ink`, `x`, `y`, `width`, `max_height` (number or `"auto"`) | `align` (`left\|center\|right\|justify`), `valign` (`top\|middle\|bottom`), `line_spacing` (`1.0–3.0`), `tracking` (pt, `-5..20`), `space_after` (pt), `rotate` (deg), `index`, `latin_font`, `latin_index`, `padding`, `name` |
| **`shape`** | `add_shape` | `box` `[x,y,w,h]`, `geometry`, `fill` (or `gradient`), `stroke`, `line_width` (>0 even if `stroke:null`), `name` | `gradient` (`{"angle":0,"stops":[{"pos":0,"color":"...","opacity":0.9},...]}`), `corner_radius` (`0..0.5` on `roundRect`), `fill_opacity`, `stroke_opacity`, `dash`, `shadow` (`{"color","blur","dist","angle","opacity"}`) |
| **`path`** | `add_path` | `box`, `commands` (`M/L/Q/C/Z` lists), `path_size` `[vw,vh]`, `fill`, `stroke`, `line_width`, `name` | `dash`, `start_arrow`, `end_arrow` (`none\|triangle\|stealth\|diamond\|oval\|arrow`), `arrow_size` (`sm\|med\|lg`), `fill_opacity`, `stroke_opacity` |
| **`icon`** | `add_icon` | `icon` (`assets/icons/*.json` from `pptx_icons`), `box`, `ink`, `name` | `line_scale` (`0.2..5`) |
| **`image`** | `add_image` | `source` (task-local file), `box`, `fit` (`cover\|contain`), `layer` (`back\|front`) | `crop` `[l,t,r,b]` (`0..0.9`), `focus` `[fx,fy]` (`0..1`, mutually exclusive with `crop`), `shape` (`rect\|ellipse\|roundRect\|parallelogram\|triangle\|diamond\|hexagon\|round2SameRect\|snip1Rect`), `corner_radius`, `opacity` (`0..1`), `soft_edge` (pt, `0..72`), `rotate` (deg), `name`, `compress` (`true` default: shrinks large opaque PNG photos >600 KB to quality-88 JPEG when ≥35% smaller; keeps transparent/small PNGs intact) |
| **`connector`** | `add_connector` | `start`, `end`, `points` `[x1,y1,x2,y2]`, `start_site`, `end_site`, `ink`, `arrow` (`none\|triangle`), `name` | `line_width` (defaults `2.0` pt), `style` (`auto\|elbow\|straight`; `auto` routes orthogonal `bentConnector3` whenever both `dx,dy > 0.05"`), `bend` (`0.05..0.95`), `arrow_size` (`sm\|med\|lg`), `start_arrow`, `dash`. **Thin (`<2.0 pt`) straight diagonal arrows are rejected.** |
| **`table`** | `add_table` | `box`, `headers`, `rows`, `font_file`, `text_ink` | `col_widths`, `row_heights`, `font_size`, `header_size`, `header_ink`, `header_fill`, `row_fills`, `border_ink`, `border_width`, `border_style` (`horizontal\|grid\|none`), `align` (str or per-column list), `cell_padding`, `cell_styles` (`[{"row","col","fill","ink","bold","align"}]`, `row=-1` for header), `index`, `latin_font`, `latin_index`, `name` |
| **`chart`** | `add_chart` | `kind` (`bar\|stacked_bar\|line\|scatter`), `series`, `box`, `font_family` | `categories` (required for non-scatter), `east_asian_font_family`, `font_size`, `unit`, `show_values`, `show_legend`, `axis_min`, `axis_max`, `grid_ink`, `axis_ink`, `text_ink`, `horizontal`, `smooth`, `marker`, `name`. Embeds real `.xlsx` workbook! |
| **`bars`** | `add_bar_chart` | `labels`, `values`, `unit`, `colors`, `box`, `font_family`, `font_size` | `east_asian_font_family` (legacy single-series bar helper) |
| **`group`** | `semantic_group` | `members` (`>=2` distinct ids), `name` | Adjacency/parent rules apply; animate group **or** children, never both |
| **`reveal`** | `reveal` | `steps` (`[["id1","id2"],["id3"]]`, no `id` on op) | `replace` (`true` only when replacing timing is authorized) |
| **`xml`** | `add_xml` | `xml` (DrawingML root: `p:sp\|p:grpSp\|p:cxnSp\|p:graphicFrame\|p:pic`) | `layer` (`front\|back` or int `>=2`), `name`, `box` `[x,y,w,h]`. Auto-binds standard `p/a/r/c/a14/m` namespaces, assigns unique `cNvPr id` (remapping internal group `stCxn/endCxn`), enforces ECMA-376 child order, blocks XXE/OLE/external links/missing `rId`, and returns a handle usable in later `group`/`connector`/`reveal`! |

### Inline Rich Text (`runs`) Example
Use `runs` whenever one sentence needs mixed weight, color, size, or sub/superscript—**never split one inline sentence into separate floating text boxes!**
```json
{
  "op": "text", "id": "stat", "slide": 3, "x": 0.8, "y": 2.2, "width": 8.0, "max_height": "auto",
  "font_file": "fonts/song.ttf", "size": 24, "ink": "@text", "align": "left",
  "runs": [
    {"text": "超过一半", "size": 34, "ink": "@accent", "bold": true},
    {"text": "的美国人在 30 岁前已遇到终生伴侣。"}
  ]
}
```
Supported per-run keys: `text`, `ink`, `size`, `bold`, `italic`, `underline`, `baseline` (`"sup"|"sub"|int`), `font_file`, `index`, `latin_font`, `latin_index`, `tracking`.

### Multi-Series `chart` Series Shape
- `bar` / `stacked_bar` / `line`: `categories: ["Math","Physics"]`, `series: [{"name":"Human","values":[75.0,64.5],"color":"@text"}, {"name":"Model","values":[48.0,63.0],"color":"@primary"}]`
- `scatter`: `series: [{"name":"Group A","x":[1.2,2.5],"y":[4.0,7.1],"color":"@accent"}]`

### Connector Hard Boundary
- **No thin slanted converging arrows**: offset horizontal/vertical boxes MUST use orthogonal `style: "elbow"` bends (default in `auto`) or bold lines (`line_width >= 2.0`) with visible arrowheads (`arrow_size: "med"` or `"lg"`). Never pinch two diagonal arrows into the exact same single point on a box edge.
- Valid connection site indices: `rect`/`roundRect`/`diamond` = top `0`, left `1`, bottom `2`, right `3`; `ellipse` = 8 sites (top `0`, left `2`, bottom `4`, right `6`); `triangle` = 6 sites (top vertex `0`, sides `1/5`).

## Creating Sequential Blank Pages (`native_pages.py`)
Not a slide clone—creates one empty-content page preserving layout → master → theme chain:
```sh
HOST_PYTHON PLUGIN/skills/pptx/scripts/native_pages.py \
  --task-root TASK --workspace PARTS_OR_SESSION \
  --page 2 --source-slide 1 --key page-2 --mode blank_from_layout
```
Use `--layout ppt/slideLayouts/slideLayout7.xml` instead of `--source-slide` when targeting a specific layout. Stable `--key` makes retries idempotent. Pages must append sequentially (`current + 1`).

## Targeted In-Place Edits (`native_edit.py` / `edit_objects`)
Prefer targeted edits over rebuilding an entire slide during refinement:
```sh
HOST_PYTHON PLUGIN/skills/pptx/scripts/native_edit.py --workspace PARTS_DIR --input edits.json
```
Each item targets `"slide"` + `"target"` (unique object name or numeric shape ID) and accepts: `box`, `size`, `ink`, `fill`, `text` (string or nested `[["4.6","%"],["label"]]` preserving run styles), `delete`, `rotate`, `vertical`, `tracking`, `leading`, `opacity`, `gradient`, `shape`, `crop` `[l,t,r,b]`, `focus` `[fx,fy]`.

## Native Click Reveals (`reveal` / `native_builds.py`)
- New decks require at least one content-led native click reveal unless admitted with `--allow-legacy` or a static contract (decorative title entrances or transitions alone do not count). Covers and single-message slides may stay static.
- Group each reasoning step or object **with its label and connector** (`clickEffect` on first object of a step, `withEffect` on co-appearing members—**never put multiple `spTgt` inside one preset entrance row**).
- Keep entry (0-click) state clean (no orphaned dots/connectors before their group enters) and final view completely readable.
- Standalone CLI: `HOST_PYTHON PLUGIN/skills/pptx/scripts/native_builds.py --workspace PATH --slide 2 --steps '[[4,5],[6,7]]'` (`--replace` only when replacing timing is authorized).
- For Fade, emphasis, motion paths, or advanced timing, write verified `<p:timing>` OOXML (`references/ooxml.md`). Never claim real PowerPoint/WPS playback from static state renders alone.

## Scoping & Limits
- Numeric `max_height` on `text` is strict (reports all overflow failures with actual `needs_height`; never silently shrinks fonts). Use `"max_height": "auto"` when you want measured height.
- Images must be task-local files (no symlinks/escaping). Font files must reside in `TASK_ROOT/fonts` or real host system font directories.

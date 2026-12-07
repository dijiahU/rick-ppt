---
name: pptx
description: Research, create and edit standalone native PowerPoint with editable content, composable native primitives, raw OOXML authoring, native animation, actual rendering and independent reviews.
---

# Native PowerPoint

Use `scripts/pptx.py` with the exact Python interpreter in `tool-manifest.json.python` (never bare `python`/`python3`). Open only needed tool groups via `tool_prepare.py --group GROUP_ID`.

## Canonical Reference Map (10 docs total)

| File | Scope |
| :--- | :--- |
| `references/content.md` | Research, non-commercial media sourcing, Pinterest discovery, `planning_commit`, continuity |
| `references/art-direction.md` | Fit-first direction, anti-AI color workflow, per-page dual rejection, room/medium unity, borrowing |
| `references/native-batch.md` | Composable primitives (`text/shape/path/icon/image/connector/table/chart/group/reveal/xml`), `native_pages`, `native_edit`, click reveals |
| `references/ooxml.md` | Direct `lxml`/OOXML editing, relationships, masters, safe mutations, faithful diagram recreation, math formulas |
| `references/fonts.md` | Open font policy, script matching, host/OFL install, theme pairing, connector sites, Windows/WPS compatibility |
| `references/workflow-branches.md` | Compact v4 `decision-plan.json` contract & tool-group discovery (`tool_prepare.py`) |
| `references/design-completion.md` | Shared completion criteria, `visual_coverage`, craft scores, `readiness` |
| `references/content-review.md` | Independent content review (blind pass + source verification + review packet layout) |
| `references/visual-review.md` | Independent visual review, reading order, `generated_look` check, failure calibration |

## Pipeline

1. **Research** (`references/content.md`): verify facts, actively inspect live outside design references (`pptx_inspiration` JSON APIs and 2–4 topic-matched sites via `pptx_browse` when enabled—strictly **reference-only**, never pasted into slides!) ahead of generic local templates, gather authentic embeddable photos/museum assets (`pptx_open_images` `embeddable=true` or clean public web topic photos) matching the deck's real mood, write `source-notes.md`, `outline.json`, and v4 `decision-plan.json` via `planning_commit.py`.
2. **Art Direction, Per-Page Multi-Ref Synthesis & Font Preview** (`references/art-direction.md`, `references/fonts.md`): derive mood, temperature, brightness, and visual carrier directly from **this specific topic** (`core_concept` + `blind_genre_test`—keep serious reports/papers crisp & analytical while letting lifestyle/humanities/brand decks vary shot scale and editorial rhythm). Gather 12–32 cross-domain references across all slide roles into `pptx_study_reference(curate=...)` (multiple batches merge by page) to extract individual design parts (`13` aspects + `other`), record `take`/`leave`/`why_it_works`/`adaptation`, and give **every slide (`1..N`)** its own multi-reference **`page_recipes`** fusion inside ONE cohesive `deck_synthesis` world—calling extra targeted inspiration + `synthesize` mid-build whenever a slide needs a sharper spark (**never `distance: "near"` literal single-image copying!**). For fonts, **compare 3–4 candidates side-by-side via `pptx_font_preview`** (from shortcut `font-catalog.json`, host fonts, or newly discovered online OFL font URLs) on the actual deck title—do not default lazily to weightless `SimSun`. On **every page**, submit `page_plan` rejecting both mediocre layout (`average`) and mediocre palette (`rejected_palette`) before drawing.
3. **Author, Photo Grading & Async Image Fallback** (`references/native-batch.md`, `references/ooxml.md`, `imagegen-skill.md`): build native pages in order (or per-stage parallel single-slide craft when staged wave authoring is active), giving every page full visual craft. When a real photo fights the deck's color temperature or saturation (e.g. a bright sunny street snap inside a monochrome deck), grade it offline via `scripts/photo_grade.py` (`monochrome|cool_desat|warm_film|match_palette`, never overwriting the original). When real libraries lack a subject-accurate, appetizing, tone-fitting photo, submit **`pptx_generate_checked_image(action="submit")`** asynchronously in the background (automatic Gemini subject + realism QA, up to 3 drafts per image within the host deck image budget) and keep building. Never put a bare black/grey placeholder tile inside a photo grid or paste cold audit disclaimers onto live stage slides (put caveats in speaker notes). Render and inspect every page before moving on.
4. **Animate** (`references/native-batch.md`): use native click reveals (`reveal` / `native_builds.py`) for multi-step content; covers and single-message slides may stay static.
5. **Save**: run `design_references.py --workspace PARTS_DIR`, then `scripts/candidate_save.py --task-root TASK_DIR --workspace PARTS_DIR --output exports/VERSION.pptx` (fresh filename per version; updates `delivery.json`).
6. **Review & repair**: host runs fresh independent content and visual reviews. Fix assigned findings and save a fresh export.

<hard_boundaries>
- **One standalone editable `.pptx`**: keep text, shapes, charts, tables, formulas, and animation native (no add-ins, macros, OLE, web scenes, runnable code, or external media links).
- **Compose with existing tools first; drop to OOXML before ever downgrading**: combine existing `native_batch` primitives (`text/shape/path/icon/image/connector/table/chart/group/reveal`) whenever they can cleanly realize the design—native `table` and `chart` avoid fragile manual coordinates. Whenever a design needs anything beyond existing primitives (complex geometry, gradients, masks, composite charts, Office Math, bespoke layouts), **write native DrawingML via `op: "xml"` or edit unpacked `slideN.xml` with `lxml`**. Never downgrade design aesthetics to fit a helper.
- **No bare/empty slides & no full-slide click overlays**: every slide must carry complete, purposeful visual design—never leave a single-, two-, or multi-color flat solid slide holding only an isolated sentence or two (`bare_slide`), and never cover `>= 65%` of an earlier photo/scene with a later-click opaque rectangle (`candidate_save.py` blocks this—split onto a new slide instead).
- **Clean connectors & objective geometry**: avoid thin (`< 2.0 pt`) slanted converging straight arrows (use orthogonal `elbow` bends or bold `>= 2.0 pt` lines with clear arrowheads); keep alignment, label/axis clearance, and footer baselines exact.
- **No AI-template defaults**: reject overused AI color combos, pale tinted card boxes impersonating diagrams, cover-to-body mood/brightness whiplash, mixed incompatible visual media, waxy AI faces, generic unrelated props (glass prisms, glowing wires), and primitive-shape pictograms.
- **Source truth**: keep facts, numbers, units, symbols, conditions, and quotes accurate. Never fabricate real-world evidence (studies, historical photographs of actual events, real app screenshots).
- **Copyrighted references vs. non-commercial topic media**: NEVER embed third-party images captured from copyrighted inspiration/reference sites (`references/pinterest/`, `references/design-web/`, `references/browse/` via `pptx_browse` / `pptx_inspiration`, or V&A items with `embeddable: false`) into final slides—extract composition, lighting, color, and typography principles only (`candidate_save.py` hard-blocks matching hashes). For actual slide imagery on personal/non-commercial decks, prefer `pptx_open_images` (`embeddable: true` CC0/open collections) or clean watermark-free public web topic photos (skip stock watermarks and login/paywall walls); do **not** clutter slides with CC-license footers or redundant `"AI 生成 / 生成示意 / 插画"` small-text labels.
- **Fonts**: choice is truly open—compare 3–4 topic-matched candidates side-by-side (`pptx_font_preview`) using shortcut OFL fonts, host fonts, or online OFL URLs; avoid weightless `SimSun` for Chinese display headlines; match script to language, install actual files into the task, and list used families in the completion summary.
- **Scope & continuity**: honor supplied-only/offline and scoped-edit limits; preserve original files, earlier exports, IDs, relationships, and untouched parts. Use the requested language for slides and notes.
</hard_boundaries>

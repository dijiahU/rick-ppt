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
2. **Art Direction & Color Workflow** (`references/art-direction.md`): derive mood, temperature, brightness, and authenticity carrier directly from **this specific topic** (`core_concept` + `blind_genre_test`—never assume every talk is dark blue-black or every warm ground is AI slop); design 1–3 memorable, genuinely appealing peak pages (scaled to deck length); on lifestyle/humanities/storytelling decks, **shed the uniform `eyebrow + top-left title + bottom rule` report shell** where full-bleed cinema frames, magazine spreads, photo diptychs, or poster-scale type serve better; feed real captured outside references into `curate`, **allow real imagery to flip Turn-1 polarity/temperature when more authentic**, and apply returned `blueprint_upgrades` without dropping planned photo anchors or forcing sparse floating arrows / matching-quiz curves / default blocky arrows / awkward diagrams onto human stories. Reject formulaic recycling in both directions (`#F5F2EC` cream+tinted cards AND indiscriminate `#0F1419` cold blue-black). On **every page**, submit `page_plan` rejecting **both** mediocre/AI layout (`average`) and mediocre/AI palette (`rejected_palette`) before drawing. If a cover/hero photo is swapped later, re-align `deck-style.json` and body slides to the actual chosen photo.
3. **Author** (`references/native-batch.md`, `references/ooxml.md`): build native pages in order from `assets/blank.pptx` or a template. Render and inspect every meaningful page before moving on.
4. **Animate** (`references/native-batch.md`): use native click reveals (`reveal` / `native_builds.py`) for multi-step content; covers and single-message slides may stay static.
5. **Save**: run `design_references.py --workspace PARTS_DIR`, then `scripts/candidate_save.py --task-root TASK_DIR --workspace PARTS_DIR --output exports/VERSION.pptx` (fresh filename per version; updates `delivery.json`).
6. **Review & repair**: host runs fresh independent content and visual reviews. Fix assigned findings and save a fresh export.

<hard_boundaries>
- **One standalone editable `.pptx`**: keep text, shapes, charts, tables, formulas, and animation native (no add-ins, macros, OLE, web scenes, runnable code, or external media links).
- **Compose with existing tools first; drop to OOXML before ever downgrading**: combine existing `native_batch` primitives (`text/shape/path/icon/image/connector/table/chart/group/reveal`) whenever they can cleanly realize the design—native `table` and `chart` avoid fragile manual coordinates. Whenever a design needs anything beyond existing primitives (complex geometry, gradients, masks, composite charts, Office Math, bespoke layouts), **write native DrawingML via `op: "xml"` or edit unpacked `slideN.xml` with `lxml`**. Never downgrade design aesthetics to fit a helper.
- **No bare/empty slides**: every slide must carry complete, purposeful visual design and content—never leave a flat solid-color slide holding only an isolated sentence or two (with or without a tiny accent dash/rule).
- **Clean connectors & objective geometry**: avoid thin (`< 2.0 pt`) slanted converging straight arrows (use orthogonal `elbow` bends or bold `>= 2.0 pt` lines with clear arrowheads); keep alignment, label/axis clearance, and footer baselines exact.
- **No AI-template defaults**: reject overused AI color combos, pale tinted card boxes impersonating diagrams, cover-to-body mood/brightness whiplash, mixed incompatible visual media, waxy AI faces, generic unrelated props (glass prisms, glowing wires), and primitive-shape pictograms.
- **Source truth**: keep facts, numbers, units, symbols, conditions, and quotes accurate. Never fabricate real-world evidence (studies, historical photographs of actual events, real app screenshots).
- **Copyrighted references vs. non-commercial topic media**: NEVER embed third-party images captured from copyrighted inspiration/reference sites (`references/pinterest/`, `references/design-web/`, `references/browse/` via `pptx_browse` / `pptx_inspiration`, or V&A items with `embeddable: false`) into final slides—extract composition, lighting, color, and typography principles only (`candidate_save.py` hard-blocks matching hashes). For actual slide imagery on personal/non-commercial decks, prefer `pptx_open_images` (`embeddable: true` CC0/open collections) or clean watermark-free public web topic photos (skip stock watermarks and login/paywall walls); do **not** clutter slides with CC-license footers or redundant `"AI 生成 / 生成示意 / 插画"` small-text labels.
- **Fonts**: choice is open; match script to language (Japanese in a Japanese face, never SimSun), install actual files into the task, and list used families in the completion summary.
- **Scope & continuity**: honor supplied-only/offline and scoped-edit limits; preserve original files, earlier exports, IDs, relationships, and untouched parts. Use the requested language for slides and notes.
</hard_boundaries>

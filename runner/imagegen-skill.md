---
name: "imagegen"
description: "Built-in bitmap image generation for PPTX slides when conceptual illustration, artwork, or a bespoke plate fits better than sourced real photography or native vector graphics."
---

# PPTX Image Generation Guide

Use the exposed built-in image generation tool (`image_gen` / `pptx_generate_image`). No external API key or CLI fallback is used in this harness.

## When to generate vs. not generate
- **Generate** for conceptual visuals, original editorial illustrations (watercolour, ink, collage, minimalist art), textures, or bespoke atmospheric plates that fit the deck's actual mood and audience.
- **Prefer real photographs (`pptx_open_images` / `image_query`)** for real places, artefacts, artworks, maps, and everyday documentary scenes or people—authentic photos usually create stronger empathy and trust than AI-generated faces.
- **Never generate** historical/documentary reconstructions, real app screenshots, user-owned products/team/premises presented as real, or text-heavy charts/infographics (keep text, diagrams, charts, and formulas native and editable in OOXML).

## Prompting for fit and realism
- Match the **aspect ratio** of the target slot (e.g. wide 16:9 for full-bleed plates) and request clean negative space where native text will sit—no text, watermarks, or logos inside the image.
- Tailor lighting, colour temperature, setting, and human subjects to **this specific topic and audience** (do not reuse one generic cool-grey architectural prefix across every slide, and do not insert abstract glass prisms/glowing wires where unrelated).
- When generating a realistic scene, describe candid framing, natural available light, ordinary details, and realistic imperfections; consider hands/objects or openly illustrative styles when faces look artificial.

## Saving, checking, and disclosing
- Copy/move the selected output from `$CODEX_HOME/...` into a versioned task-local path (never overwrite earlier assets), register it in `assets/index.json`, and inspect the pixels at placement scale (`asset_check` with `realism=true` for photo-style generations).
- Record provenance in `source-notes.md`. Disclose generated imagery honestly (discreetly in speaker notes or a closing colophon for pure mood plates; with a visible caption when an illustration could otherwise be mistaken for real evidence).

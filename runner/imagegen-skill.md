---
name: "imagegen"
description: "Built-in bitmap image generation for PPTX slides when conceptual illustration, artwork, or a bespoke plate fits better than sourced real photography or native vector graphics."
---

# PPTX Image Generation Guide

Use the exposed built-in image generation tool (`image_gen` / `pptx_generate_image`). No external API key or CLI fallback is used in this harness.

## When to generate vs. not generate
- **Real photos first (`pptx_open_images` / `image_query`)** for real places, artefacts, artworks, maps, and everyday scenes when a clean, subject-accurate, tone-fitting photograph is found.
- **Default AI fallback when real search comes up short**: if real libraries lack a fitting, accurate photograph (e.g. a very specific local scene, square-pruned trees in Cairo, intimate steaming culinary macro, or cohesive atmospheric backdrop), **do NOT delete the visual and leave a bare text slide, and do NOT force a mismatched stand-in photo!** Submit an async background request via **`pptx_generate_checked_image`** (`action="submit"`) and keep building other pages while it runs.
- **Original artwork / mood plates**: also use `pptx_generate_checked_image` (`style_mode="editorial_illustration"`) for bespoke watercolour, ink, collage, woodblock, or tactile plates.
- **Never fabricate documentary proof**: never generate counterfeit historical/news evidence photographs, real app screenshots, user-owned products/team/premises presented as real, or text-heavy charts/infographics (keep text, diagrams, charts, and formulas native and editable in OOXML).

## Async Generation + Automatic Gemini Quality Gate (`pptx_generate_checked_image`)
- **Non-blocking**: `submit` returns a job `id` immediately; keep editing other slides and check `status` / `get` near placement time (finished jobs also append brief notices automatically).
- **Automatic Gemini review & retry**: every generated PNG is automatically inspected by the `critique` reviewer (Gemini) for **exact subject match**, **photographic realism** (no plastic skin, waxy sheen, impossible hands, garbled text, stock symmetry), and **deck mood/color-temperature coherence**. Failed drafts are **automatically regenerated in the background** using Gemini's concrete `fix` (**up to 2 retries = 3 drafts max per image; up to the host's configured deck budget, default 6, up to 16**).
- **If all 3 drafts fail (`state: "needs_fallback"`)**: stop regenerating blindly! Read Gemini's returned `fallback_plan` (e.g. switch to openly illustrative editorial art, crop to hands/objects/textures instead of faces, or build a strong typographic visual composition) together with `best_candidate` before deciding how to finish the slide.

## Prompting for fit and realism
- Match the **aspect ratio** of the target slot (e.g. wide 16:9 for full-bleed plates) and request clean negative space where native text will sit—no text, watermarks, or logos inside the image.
- Tailor lighting, colour temperature, setting, and human subjects to **this specific topic and audience** (do not reuse one generic cool-grey architectural prefix or insert unrelated abstract props like glass prisms or glowing wires).
- When generating a realistic scene, describe candid framing, natural available light, ordinary details, and realistic imperfections; consider hands/objects or openly illustrative styles when faces look artificial.

## Saving, checking, and disclosing
- Copy/move the selected output from `$CODEX_HOME/...` into a versioned task-local path (never overwrite earlier assets), register it in `assets/index.json`, and inspect the pixels at placement scale (`asset_check` with `realism=true` for photo-style generations).
- Do **not** paste redundant `"AI 生成 / 生成示意 / 概念插画"` small-text labels under editorial/mood images on slides or clutter speaker notes with disclaimers (only preserve factual honesty: never present a generated image as a real benchmark screenshot, real person's news photo, or historical evidence).
- Keep ONE cohesive visual medium and lighting across the deck: never mix gritty documentary photographs with oversaturated warm-yellow/ochre painterly AI storybook drawings.

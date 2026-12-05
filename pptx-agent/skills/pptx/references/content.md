# Research, Media Sourcing & Continuity

<!-- research-breadth/v1 --> <!-- design-task/v1 --> <!-- execution-continuity/v1 -->

## Objective
Produce verified `source-notes.md`, ordered `outline.json`, and v4 `decision-plan.json` via one `planning_commit.py` call—without creating slides yet. Stop once each slide has a clear point, support, and visual direction.

<hard_boundaries>
- **No fabricated external facts**: never invent research numbers, quotes, screenshots, case results, or historical photographs attributed to real people, studies, or companies.
- **Keep precision intact**: preserve periods, units, denominators, conditions, and example labels (`"example"`, `"e.g."`).
- **Respect scope**: honor supplied-only, offline, and scoped-edit limits. Keep private attachments and credentials out of public web queries.
- **No production notes on slides**: never print `"待补"`, `"pending"`, or `"No entry for this day"`.
- **Non-commercial personal use — no license-hunting OCD**: when a real public web/library image fits the mood and is clean (no visible Getty/Shutterstock/Alamy watermark, no paywall/login bypass), import and use it directly. Do **not** reject a great photo solely because its page lacks a CC license badge, do **not** spend extra turns verifying license legalese, and do **not** require forced CC-byline footers on slides.
- **No redundant AI-generated captions**: never stamp `"AI 生成 / 生成示意 / 摄影式插画 / 概念插画"` small text under decorative/editorial images or bloat slides with disclaimers. Only preserve factual truth (never pass off a generated image as a real benchmark screenshot, real person's news photo, or historical evidence).
</hard_boundaries>

## Research & Photo Sourcing Strategy
1. **Search the question, not just the title**: gather mechanism, concrete cases, conditions, competing views, and primary evidence in batched Chinese/English queries.
2. **Gather three things together**:
   - Verified facts/numbers and exact locators;
   - **Real visual material**: for **photographic / narrative / live storytelling decks** (TED talks, salon shares, personal essays, lifestyle stories), gather **4–6 cohesive real documentary photos** sharing a consistent light/mood—not 1 cover photo plus AI filler. Use multiple varied short English queries, `page=1..3`, `orientation`, `min_px=1200`, and `photo_only=true` on `pptx_open_images`, alongside built-in web/image search (`image_query`);
   - Finished visual references matching the occasion and emotional mood (editorial publications, documentary photo essays, film stills, posters, data journalism—not just generic PPT template shops).
3. **Asset routing**:

| Need | Preferred Route |
| :--- | :--- |
| Real place, street, object, artwork, map, specimen, documentary scene/person | **Real photo first**: `pptx_open_images` (`openverse`, `wikimedia`, `met`, `artic`, plus `pexels`/`unsplash` when configured) or built-in web image search → import direct image URL via `web-media-proxy.py`. Skip watermarked previews. |
| Original conceptual artwork / texture / mood plate when no fitting photo exists | Built-in image generation (`imagegen-skill.md`). Match the deck's **one visual medium & lighting**—never mix gritty B&W documentary photos with warm-yellow painterly AI storybook illustrations, and never use buzzwords (`cinematic`, `golden hour`, `stock`) that trigger synthetic AI sameness. |
| Small semantic signposts | `pptx_icons` (one consistent vector set; never build pictograms from raw primitives). |
| Processes, comparisons, quantitative data | Native editable diagrams (`connector`/`path`/`xml`), tables (`table`), and data-bound charts (`chart`). |

4. **User-owned subjects**: never generate a user's unprovided real product, shop, staff, or event as if real—use supplied photos, or a clean placeholder (`替换为实拍：…`) listed in the completion summary.
5. **Preserve narrative voice**: for first-person talks, keynotes, or personal stories, preserve vivid verbatim lines and the speaker's authentic perspective in `source-notes.md` instead of flattening them into dry third-person summaries.

## Pinterest & Visual Reference Discovery
- Search the subject plus the visual relationship (e.g. `site:pinterest.com/pin/ documentary essay layout`), avoiding `"PPT template"` filler. A search grid is a lead, not an inspected work—open actual image pixels.
- If `capabilities.json` exposes `pptx_browse`, use it once for authorized visual archives (`save_images` saves to `references/`). Do **not** retry login walls, CAPTCHAs, or blocked pages; do not guess `originals/` URLs or scrape whole boards.
- Use `web-media-proxy.py` with the observed direct image URL + `--source-page` + `--purpose`, then inspect the downloaded local file through the image channel.

## Templates & Thin Briefs
- **Templates** (`pptx_reference_library` `action=templates` or user-supplied): choose `base` (fill slots in place, verify diagram meaning), `new` (master/theme only, compose natively), or `structure` (borrow relation via `pptx_study_reference`). Start from `blank.pptx` when no template fits.
- **Casual / one-line briefs**: cover what an informed, relatable presenter would include (human tension, core reality/facts, concrete story/detail, nuance—both good and bad when personal, takeaways/closing resonance).
- **Missing user-owned numbers** (budget, price, team size): supply plausible, consistent placeholders labelled visibly (`示例数字，请替换` / `Illustrative — replace`), keeping external facts real and sourced.
- **Missing requested breakdown**: restructure honestly around known facts and note the assumption in the completion summary.

## Submitting the Planning Bundle (`planning_commit.py`)
Write one task-local JSON file (`planning-input.json`):
```json
{
  "version": 1,
  "outline": {
    "title": "Reader-facing deck title",
    "purpose": "What this audience should understand or feel",
    "style": "Optional description of actual visual direction",
    "slides": [{"id": "page-1", "title": "Page title", "summary": "Substantive public summary + brief visual idea", "section": "Optional"}]
  },
  "decisions": {"version": 4, "task": {}, "template_preservation": [], "design_direction": "...", "references": [], "pages": []},
  "source_notes_file": "source-notes.md"
}
```
- Supply **either** `"source_notes"` (inline Markdown) **or** `"source_notes_file"` (existing task-local UTF-8 `.md`, preserved byte-for-byte). Limits: outline 2 MiB, decisions 512 KiB, source notes 2 MiB. Public outline text stays free of local paths, logs, and credentials.
- In `source-notes.md`, record verified evidence/locators, image URLs/local files (internal metadata only—no forced slide footers), and fenced `pptx-handoff` blocks (`art-direction.md`) for key pages.
- Run once:
  ```sh
  HOST_PYTHON PLUGIN/skills/pptx/scripts/planning_commit.py --task-root TASK --input planning-input.json --mode create --expected-pages N
  ```
  (`--mode edit` for edits; `--allow-legacy` reserved for admitted historical v1–v3 contracts only.) Fix any rejected field in place without re-running research, then publish `outline.json` with the host publisher.

## Continuity & Resuming
- Always use the current task folder and task-relative paths (older absolute paths in resumed threads are historical). Unpack the source once, refresh `tool_prepare.py --workspace RETURNED_PATH`, and reuse it.
- Work sequentially in page order: build → render → inspect → refine. On recovery, continue from retained files/receipts rather than restarting.
- Images viewed stay in context: inspect each reference once, note the borrowed decision, and reopen a slide render only after it changed.
- Use `candidate_save.py` for versioned checkpoints and completion (always fresh `exports/` filename; older exports stay preserved).

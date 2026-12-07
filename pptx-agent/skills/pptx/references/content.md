# Research, Media Sourcing & Continuity

<!-- research-breadth/v1 --> <!-- design-task/v1 --> <!-- execution-continuity/v1 -->

## Objective
Produce verified `source-notes.md`, ordered `outline.json`, and v4 `decision-plan.json` via one `planning_commit.py` call—without creating slides yet. Stop once each slide has a clear point, support, and visual direction.

<hard_boundaries>
- **No fabricated external facts**: never invent research numbers, quotes, screenshots, case results, or historical photographs attributed to real people, studies, or companies.
- **Keep precision intact**: preserve periods, units, denominators, conditions, and example labels (`"example"`, `"e.g."`).
- **Respect scope**: honor supplied-only, offline, and scoped-edit limits. Keep private attachments and credentials out of public web queries.
- **No production notes on slides**: never print `"待补"`, `"pending"`, or `"No entry for this day"`.
- **Copyrighted inspiration library — NEVER embed reference images**: captures and thumbnails saved under `references/pinterest/`, `references/design-web/`, and `references/browse/` (from `pptx_inspiration` or `pptx_browse`), plus V&A items marked `embeddable: false`, are strictly for extracting **palette, lighting, framing, negative space, and typography principles**. Never copy or embed them into final slides (`candidate_save.py` checks SHA-256 hashes and rejects delivery!).
- **Non-commercial personal topic photos — clean canvases**: for actual slide visuals, prioritize CC0 / open-access collections (`pptx_open_images` items with `embeddable: true`), or clean watermark-free public web topic photos (no Getty/Shutterstock/Alamy watermarks, no paywall/login bypass). Do **not** clutter non-commercial slides with forced CC-byline footers.
- **No redundant AI-generated captions**: never stamp `"AI 生成 / 生成示意 / 摄影式插画 / 概念插画"` small text under decorative/editorial images or bloat slides with disclaimers. Only preserve factual truth (never pass off a generated image as a real benchmark screenshot, real person's news photo, or historical evidence).
</hard_boundaries>

## Research & Photo Sourcing Strategy
1. **Search the question, not just the title**: gather mechanism, concrete cases, conditions, competing views, and primary evidence in batched Chinese/English queries.
2. **Gather three things together**:
   - Verified facts/numbers and exact locators;
   - **Visual material matching actual page needs**: gather enough cohesive, high-resolution images/assets to support every visual page you plan (avoid under-sourcing to one cover image that forces bare text slides later). Use varied short queries, `page`, `orientation`, `min_px=1200`, and `photo_only` on `pptx_open_images`, alongside built-in web/image search (`image_query`);
   - Finished visual references matching the occasion and emotional mood (editorial publications, documentary photo essays, film stills, posters, data journalism—not just generic PPT template shops).
3. **Asset routing**:

| Need | Preferred Route |
| :--- | :--- |
| Real place, street, object, artwork, map, specimen, documentary scene/person | **Real photo first**: `pptx_open_images` (`openverse`, `wikimedia` CC BY-SA, `met` CC0, `cleveland` CC0 paintings/photos, `vam` design/posters—import **only** `embeddable: true` items!) or built-in web image search → import direct URL via `web-media-proxy.py`. **If no subject-accurate, clean, tone-fitting real photo exists**, fall back to **`pptx_generate_checked_image`** (async background generation with automatic Gemini subject + realism QA and up to 2 background retries; max 6 generated images/deck). Never settle for a mismatched stand-in (e.g. conical trees for square trees) or blurry flash outtakes! |
| Original conceptual artwork / texture / mood plate / unavailable lived scene | **`pptx_generate_checked_image`** (or built-in generation; `imagegen-skill.md`). Runs asynchronously in the background while you build other pages; Gemini checks subject match + realism + deck mood automatically and returns a fallback plan if 3 drafts still fail. Never fake real news/historical photos or real product screenshots. |
| Small semantic signposts | `pptx_icons` (one consistent vector set; never build pictograms from raw primitives). |
| Processes, comparisons, quantitative data | Native editable diagrams (`connector`/`path`/`xml`), tables (`table`), and data-bound charts (`chart`). |

4. **User-owned subjects**: never generate a user's unprovided real product, shop, staff, or event as if real—use supplied photos, or a clean placeholder (`替换为实拍：…`) listed in the completion summary.
5. **Preserve narrative voice**: for first-person talks, keynotes, or personal stories, preserve vivid verbatim lines and the speaker's authentic perspective in `source-notes.md` instead of flattening them into dry third-person summaries.

## Curated Inspiration Library (`pptx_inspiration` & `pptx_browse`) — Reference Only
Pick **2–4 topic-matched sources** (do NOT wander blindly through the full catalog; all non-CC0 specimens are **reference-only**):
- **Fast JSON APIs (`pptx_inspiration`, 1–3 s, no browser lock)**: `bpando` (brand/print/type critiques), `filmgrab` (16:9 cinema stills, lighting & grading), `pixls` (Play Raw before/after photography; check per-thread CC), `drawpaint` (painting composition & color temperature), `brightcarbon` (PPT tips & makeovers). Use `save_refs` to store specimens in `references/design-web/`.
- **Edge browser (`pptx_browse`, pure-frontend & editorial archives)**:
  - *Cinema 16:9 & grading*: `film-grab.com`, `shot.cafe`, `studiobinder.com`, `blog.frame.io`
  - *Documentary & art photography*: `worldpressphoto.org`, `1x.com`, `discuss.pixls.us`
  - *Brand, print, typography & magazines*: `bpando.org`, `the-brandidentity.com`, `fontsinuse.com`, `itsnicethat.com`, `mindsparklemag.com`, `eyeondesign.aiga.org`
  - *Minimal still-life, architecture & serene web*: `minimalissimo.com`, `dezeen.com`, `minimal.gallery`, `siteinspire.com`
  - *Data stories & PPT/chart/UI makeovers*: `pudding.cool`, `informationisbeautifulawards.com`, `bestpitchdeck.com`, `storytellingwithdata.com`, `brightcarbon.com`, `ghostranch.com`, `learnui.design`, `refactoringui.com`, `growth.design`, `goodui.org`
  - *Moodboards & visual curation (browser-only)*: `pinterest.com` (avoid `"PPT template"` filler), `cosmos.so`, `savee.com`, `are.na`, `designspiration.com`, `sessa.me`
- Do **not** retry login walls, CAPTCHAs, or blocked pages; do not guess `originals/` URLs or scrape whole boards. Record source URLs in `source-notes.md`. Use `web-media-proxy.py` only for embeddable topic assets (`embeddable: true` open-access libraries or clean public topic photos)—never to bypass reference-only isolation.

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

# Research & Page Content

<!-- research-breadth/v1 --> <!-- design-task/v1 -->

## Objective
Produce verified `source-notes.md`, an ordered `outline.json`, and `decision-plan.json` sufficient to build a truthful, engaging deck—without creating slides yet. Stop once each planned slide has a clear point, support, and visual direction.

<hard_boundaries>
- **No fabricated external facts**: never invent research numbers, quotes, screenshots, case results, or historical photographs attributed to real people, studies, or companies.
- **Keep precision intact**: preserve periods, units, denominators, conditions, and example labels (`"example"`, `"e.g."`) in `source-notes.md` and `outline.json`.
- **Respect scope**: honor supplied-only, offline, and scoped-edit limits. Keep private attachments out of public web queries.
- **No production notes on slides**: never print `"待补"`, `"pending"`, or `"No entry for this day"` for the audience.
</hard_boundaries>

## Research Strategy
1. **Search the question, not just the title**: explore mechanism, concrete cases, conditions, competing views, and primary evidence (multiple reposts of one claim are not independent confirmation).
2. **Gather three things together** in batched Chinese/English queries:
   - Verified facts/numbers and exact locators;
   - Real visual material (photos, source figures, documents, real screens);
   - Finished visual references matching the occasion and emotional mood (never default every topic to minimalist design blogs).
3. **Channels**:
   - Built-in web search is the fast main channel (text + image queries).
   - `pptx_browse` reaches logged-in sites (e.g. Pinterest, editorial archives); pass `save_images` to save references under `references/`. Use another creator's work only as inspiration unless openly licensed. Do not retry login/captcha walls.
4. **Preserve narrative voice**: for first-person talks, keynotes, or human stories, keep vivid verbatim lines and the speaker's authentic perspective in `source-notes.md`—do not flatten emotional storytelling into dry third-person summaries.

## Templates (Optional Starting Point)
Rank local candidates with `pptx_reference_library` (`action=templates`) or inspect a user-supplied template:
- **`base`**: keep the page layout when it truly matches the message and relationship; replace all sample text and refill picture frames. Verify template diagrams match your meaning (overlap = shared parts, arrow = sequence/cause).
- **`new` (master-only)**: keep template masters/colours/fonts and compose the slide natively.
- **`structure`**: borrow a composition from `action=inspire` + `pptx_study_reference`.
- Start from `blank.pptx` whenever no library template fits the needed mood/craft, or when requested; record the choice in `decision-plan.json`.

## Thin Briefs & Missing User Figures
- **One-line topic**: cover what an informed presenter would include (core facts, key voice/perspective, how it works, significance, debate/limitation, concrete detail).
- **Missing user-owned numbers** (budget, price, traction, team size): supply plausible, internally consistent placeholders labelled visibly on-slide (`示例数字，非真实数据，请替换` / `Illustrative figure — replace with actual`), and list every item to replace in the completion summary. Keep all *external* facts real and sourced.
- **Missing requested breakdown** (e.g. "one page per day" with no day-by-day log): restructure honestly around what is known (by theme/place/threshold) rather than inventing fake daily entries; state the assumption and ask the user in the completion summary.

## Output Files
- **`source-notes.md`**: concise verified notes with exact locators, asset candidates/provenance, research channels, and fenced `pptx-handoff` blocks (`page-design.md`) for key pages (`question`, `evidence`/`materials`, `preserve`, `uncertainties`, `visual_opportunity`).
- **`outline.json`**: `title`, `purpose`, optional `style`, and ordered `slides` (`id`, `title`, substantive summary + brief planned visual, optional `section`). Keep IDs stable on reorder.

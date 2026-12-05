# Art Direction, Borrowing & Page Design

<!-- developed-composition/v1 --> <!-- style-context/v1 --> <!-- deck-surface/v3 --> <!-- background-exclusion/v1 -->
<!-- concrete-reference-transfer/v1 --> <!-- visible-explanation/v1 --> <!-- visual-presence/v2 --> <!-- visual-coverage/v1 --> <!-- image-first/v1 -->
<!-- audience-first-reference/v1 -->

Read once before page 1. You own the whole visual sequence. For scoped edits keep the existing visual language and touch only requested scope.

## 1. First Principle: Fit & Visual Coherence
Decide style, polarity, palette, density, visual richness, and medium directly from this task's subject, audience, occasion, and viewing context. **Appropriate fit and accomplished craft beat both generic templates and artificial austerity.**

- Match the visual world to the actual scenario (e.g. a dense analytical briefing, a classroom lesson, a product launch, a personal talk, and a celebration naturally call for different balances of light/dark ground, text density, data graphics, and imagery)—let the material decide rather than forcing any preset style.
- **Keep one cohesive visual world from cover through closing**: maintain consistent palette logic, brightness discipline, and compatible visual media across the deck instead of mixing jarring, incompatible worlds on neighboring slides.
- **Cover/hero swap realignment**: if you replace a cover or hero image after curation, immediately re-align `deck-style.json` and body slides to match the actual chosen visual.
- **No bare/empty slides**: every slide must show deliberate, finished design and meaningful substance—do not output flat solid-color slides holding only an isolated sentence or two (even with a short accent dash/rule).

## 3. Delivery Voice, Speaker Notes & Clean Canvases
- **Live first-person talks**: preserve authentic human voice and vivid verbatim quotes. Never flatten a speech into third-person report bullets or stamp per-slide `"据演讲稿"` labels.
- **Clean canvases (non-commercial use)**: do **not** clutter slides with CC-license credit footers or redundant `"AI 生成 / 生成示意 / 摄影式插画 / 概念插画"` small-text captions under editorial/mood images. Keep labels only when needed to prevent factual confusion (e.g. marking a simulated/example number `"示例"`).
- **Speaker notes**: natural spoken script for each slide/click in the deck's language. No internal draft tags (`TODO:`, `[PPTX-`, `Click 1:`, `设计参考：`, `阅读顺序：`).

## 4. Deck Direction (Before Page 1)
1. **Name occasion, audience, feeling**, then submit `deck_plan` via `pptx_page_design_context`.
2. **Pick `register` as a starting instinct**:

| Register | Typical genres | Starting latitude |
| :--- | :--- | :--- |
| `restrained` | academic papers, earnings/work reports, technical reviews | High-clarity information design, authentic figures/charts, disciplined accents |
| `standard` | lessons, proposals, project reviews, explainers | Balanced imagery, tables, diagrams, and clear reading hierarchy |
| `expressive` | keynotes, salon talks, personal stories, launches, cultural decks | Strong atmosphere, visual storytelling, expressive imagery/composition unified in tone |
| `celebratory` | weddings, birthdays, annual parties, festivals, team events | People-centered, lively fitting color, rich occasion-authentic composition |

3. **Write `deck-style.json`** (`scripts/deck_style.py`): `register`, palette tokens (`background`, `text`, `muted`, `primary`, `accent`, optional `positive`/`negative`), type scale (projected body usually ≥18 pt, labels ≥14 pt), margin, reusable `devices`, `quiet_system` (`ground`, `display`, `mark`), and rhythm (`peak`/`working`/`rest`). Use `@tokens`.
   - Test direction on page 1 + page 2 together: if page 2's brightness or emotional temperature jars against page 1, fix `deck-style.json` immediately before building page 3.

## 5. Page Design Sheet (`page_plan`) & `pptx-handoff`
In `source-notes.md`, write fenced `pptx-handoff` blocks for key pages (`page_id`, `question`, `evidence`, `materials`, `preserve`, `uncertainties`, `poster_move`, `visual_opportunity`). While authoring, query context via `pptx_page_design_context` (or `page_design.py context`) — it returns task evidence, material images, object index, `layout_checks` clues (incl. `lopsided_band` and `diagonal_thin_connector`), and current render.

Submit `page_plan` before building:
- **Cover, key, section, closing pages**: 1. `takeaway`, 2. `relationship`, 3. `steps` (click reveal), 4. `hero` (dominant element & share), 5. `reading_order` (①②③), 6. `cut`, 7. `visual_idea`, 8. `rejected`, plus `anchor` (concrete fact/quote/scene—never empty `"____"` blanks), `form`, `average` (the cliché you reject), and `poster_move` (one unmistakable viewer-visible visual move).
- **Ordinary pages**: `takeaway`, `relationship`, `reading_order`, `quiet_system` device, `anchor`, `form`, `average`, and `reference` + `borrow_kind` if borrowing.

## 6. Reference Borrowing (`pptx_study_reference`)
A borrowing transfers a **specific structural relation** (not template colors or generic platitudes like `"big image beside text"`):
1. **Batch `curate`** once on gathered candidate photos + references (`design-study/migrate.json` + `refined_palette`), or `migrate={"file": ..., "page_job": ..., "content": ...}` for an individual work.
2. Pick distance (`near` = same object kind, `middle` = native object + same relation, `far` = pure principle) that maximizes clarity and honesty—**data fidelity always overrides visual metaphor** (never distort bar heights/ratios to imitate a graphic).
3. Copy the advisor's `principle` **word for word** into `decision-plan.json` (`references[].principle`) and the page task (`candidate_save.py` rejects paraphrases). Every applied reference needs a `migrate` receipt (`self_work` fallback if advisor unavailable). Never register a reference you didn't actually use.

## 7. Building, Composing & The Design Loop
- **Tool balance (reuse first, XML when needed)**: compose from existing `native_batch` primitives (`text/shape/path/icon/image/connector/table/chart/group/reveal`) whenever they can cleanly realize the design—in particular, prefer native `table` and `chart` over error-prone hand-placed grids/axes when building standard tables or quantitative charts. Whenever the design calls for richer layout, geometry, effects, masks, math, or bespoke charts beyond helper parameters, use `op: "xml"` or direct `lxml` editing (`ooxml.md`). **Never downgrade design aesthetics to fit a helper.**
- **Objective geometry & connectors**: never draw thin (`< 2pt`) slanted straight arrows pinching into one point (use orthogonal `elbow` bends or bold `>= 2pt` lines with clear arrowheads). Avoid unfinished half-width diagrams leaving a dead empty side (`lopsided_band`), bare single-sentence slides (`bare_slide`), tight label/axis collisions (`text_near_collision`), misaligned headers/columns, or mismatched footer baselines (`footer_baseline_drift`).
- **One picture, one job**: do not repeat the same photo or tight crop across slides (including cover→closing). Verify prominent photo-style generations at placement scale with `asset_check(realism=true)`.
- **Loop**: render → inspect at reading scale (is the hierarchy clear, the visual craft rich and finished, the tone unified, and every alignment/label/axis/footer clean?) → fix genuine issues in batched `edit_objects` calls → keep passing pages intact. Close earlier critique `FIX_NOW` items before saving.

## 8. Layout & Structural Hygiene (No Preset Templates)
- Let each slide's relationship (comparison, process, change over time, evidence, story scene, closing) drive a distinct, well-crafted composition—do not fall into repeating the same page skeleton across slides.
- Do not substitute flat bare text lists for genuine visual relationships, and do not strip away visual craft into empty single-sentence slides.
- Keep data encoding honest and readable: labels stay on the true side of reference/grid lines, aligned with their data points/columns, with clear clearance from axis ticks.
- Stage multi-part ideas cleanly via `click_reveal` with labels/connectors bound to their objects; never leave `"____"` fill-in blanks on content slides.

*(Optional pattern lookup: `pptx_reference_library` `action=search` / `inspire` / `craft`.)*

## 9. Repairs
Fix the identified defect while preserving working neighbours, facts, and click groups. Update content wording without ruining hierarchy (put long qualifiers in subtitles/notes, not giant titles). Verify before vs. after renders.

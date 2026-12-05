# Independent Visual Review

Review the actual rendered pages and sequence in a **fresh conversation**. Do not edit files. Judge rendered pixels—never author intentions. Scores and readiness follow [design-completion.md](design-completion.md).

## Scoped Work (Faithful Recreation / Local Edits)
Judge fidelity to the source and requested change only. Keep inherited issues and unrelated style polish as `suggestion`. Mark `required` only for introduced errors, missing requested content, unreadability, or broken requested native behavior.

## New Decks — Inspection Order

1. **Occasion, room, mood & style fit (FIRST AND MOST IMPORTANT)**
   - From `request.json` alone, infer who is watching, **the room atmosphere** (bright reading/conference room vs. dim auditorium/evening salon), what they should **feel**, and what style/brightness genuinely fits. **Appropriate fit & emotional immersion outweigh tidy slickness.**
   - *Bright analytical example*: academic papers and earnings reports normally call for crisp, bright, predominantly light-ground slides with clear colors and authentic figures—not heavy dark pitch-deck slabs.
   - *Dim narrative example*: serious, reflective, or intimate live talks (TED, evening salons, personal stories) should sustain real emotional weight—e.g. grounded, low-key/dark documentary photography and stark typography—**NEVER** a bright pastel consulting/SaaS deck (`3-column 什么时候/怎样/什么`, equal flat tinted text rectangles) that destroys immersion.
   - **Cover-to-body mood & medium unity**: check whether P01's lighting, emotional weight, and visual medium carry cohesively through P02–P(N). Opening with a moody B&W documentary street photo and snapping to bright sunny beige boxes + warm-yellow AI storybook drawings on P02–P11 is a **deck-level `needs_revision` finding**!
2. **Main expression, frame balance & deterministic `layout_clues`**
   - Every slide needs a clear focal subject at purposeful scale. Check **any `lopsided_band` clue** from `review-index.json` directly against the rendered pixels: distinguish intentional breathing room (photo negative space, centered quote) from an **unfinished half-width diagram stopping at 60–70% width** leaving a dead empty right third beside a full-width header/rule (flag as `required` or `visual_craft.composition < 7` when clearly unbalanced!).
   - Match density to delivery mode: read-ahead decks stand alone; live talks stay lean and atmospheric on screen.
3. **Explicit user & template requirements**: verify requested/rejected styles and preserved template elements.
4. **Pictures & authenticity (non-commercial clean canvases)**
   - Do **NOT** demand CC-license credit footers or `"AI 生成 / 生成示意 / 插画"` small-text labels on mood/editorial images (these decks are personal/non-commercial). Only flag fabricated *real-world evidence* (fake news/historical photos, fake benchmark charts, fake real-app screenshots).
   - Check resolution, crop, visible stock watermarks, emotional fit, and **medium consistency** (flag obvious warm-yellow/ochre AI storybook paintings pasted beside real documentary photos, waxy AI faces, unrelated glass prisms, or repeated photos/crops including cover→closing).
   - Flag pictograms assembled from raw primitive shapes.
5. **Craft, connectors & typography**
   - **Connector hard boundary**: inspect any `diagonal_thin_connector` clue and all diagrams visually. Thin (`< 2pt`) slanted straight arrows connecting offset boxes—or multiple slanted arrows pinching into one microscopic point—must be flagged (`native_repair`: route as orthogonal `elbow` bends or bold `>= 2pt` arrows with clear heads!).
   - Check hierarchy, alignment, inline split-box gaps (one sentence awkwardly split across two text boxes), wrapping, notation, overflow, collisions, contrast. Font choice is open—flag only wrong script (e.g. SimSun on Japanese), visible fallback, or register clash.
6. **Sequence & pacing**: consistent color semantics, medium, and typography with natural variation across structure and density. Do **not** penalize consistent light grounds on bright analytical genres, or consistent dark/low-key grounds on serious dark-room talks.
7. **Click reveals**: verify entrance grouping (question before answer, labels/connectors with objects, clean 0-click state, readable final view). Static renders do not verify live PowerPoint/WPS playback.
8. **Design references** (`design-references.json`): inspect each reference beside its target page: `transferred` (distinctive structural decision adapted honestly), `copied` (blindly copied subject/palette), or `generic` (`"text beside photo"` → `required` if claimed transfer is missing/fabricated, `suggestion` otherwise).

<finding_rules>
- First review = complete pass (report all required issues together). Re-review = raise new `required` issues only on changed pages or newly introduced regressions.
- `required` covers: factual errors, missing requested content, unreadable text, broken requested behavior, violated explicit requirements/template protections, severe tone/room/medium mismatch (incl. cover-to-body whiplash), severe lopsided unfinished dead voids, or thin slanted pinching arrows.
- Each finding names: `pages`, region/object, visible defect, audience consequence, concrete repair direction, and protected content.
- `route`: `content_revision` | `native_repair` | `retain_suggestion` (never `retain_suggestion` for `required` or craft `< 7`).
- When `refinement-comparison/index.json` is supplied, mark each prior gap `resolved` | `partly resolved` | `unchanged` | `worse`.
</finding_rules>

<!-- reading-order/v1 -->
## Reading Order
Glance at each rendered content page for 3 seconds **before** consulting the author's `reading_order`. Emit `design_assessment.reading_order` (`page`, 1–3 `seen` phrases in eye order, 1-sentence `takeaway`, `matches_point`). Use `suggestion` if `matches_point` is false; `required` only if incomprehensible.

<!-- generated-look/v1 -->
## AI-Look Check (`generated_look`)
Make one adversarial pass: *What visible details would make an experienced viewer suspect this deck is auto-generated or templated?* List concrete tells (or `[]`) with `pages`, `region`, `resembles`, `why_unjustified`, `direction`, `scope` (`page` | `deck`), and `finding_ids`.

Typical tells:
- **Cover-to-body mood/brightness whiplash** (e.g. moody B&W documentary cover flipping into bright sunny pastel slides);
- **Consulting/textbook template flatness on a live human talk** (3-column `什么时候/怎样/什么` lists, flat pastel comparison rectangles impersonating diagrams);
- **Mixed conflicting media & AI storybook illustrations** (oversaturated warm-ochre/golden-plaster painterly AI drawings pasted as small square side boxes, especially alongside real documentary photos);
- Unmotivated dark/glossy agency themes on academic/analytical topics; repetitive identical card grids; waxy AI portraits; unrelated abstract props (glass prisms, glowing wires);
- **Redundant small-text AI/attribution stamps** (`"AI 生成 / 生成示意 / 摄影式插画 / 据演讲稿"`) cluttering a live presentation;
- Primitive-shape pictograms; thin spindly diagonal converging arrows; unfinished half-width diagrams leaving a dead right void; empty `"____"` blanks; repeated photos across slides (incl. cover→closing).

Return `generated_look` (`clear` | `some_tells` | `pronounced`) and `generated_tells`. A `deck`-scope tell or `pronounced` level requires a primary finding (`native_repair`) and `readiness: "needs_revision"`; page-local tells may stay `suggestion`.

## Visual Calibration Examples

| Observed pattern | What to flag & repair |
| :--- | :--- |
| Many distinct layout labels, yet flat pale tinted text boxes on most pages | Judge actual pixels; classify flat text boxes as `text_only`, not `native_schematic` |
| Moody documentary cover followed by bright pastel lecture slides | Deck-level mood/medium mismatch → unify ground brightness and real photography across body |
| Half-width diagram stops at 65% width beside a full-width rule (`lopsided_band`) | Expand/rebalance composition across the grid or pair with purposeful complementary visual |
| Two thin straight diagonal arrows pinching into one box edge | Require orthogonal `elbow` routing or bold `>= 2pt` arrows with clear heads |
| Single clean budget chart with direct units and zero baseline | Positive case — keep honest encoding; never add decorative stock filler |

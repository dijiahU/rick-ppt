# Independent Visual Review

Review the actual rendered pages and sequence in a **fresh conversation**. Do not edit files. Judge rendered pixels—never author intentions. Scores and readiness follow [design-completion.md](design-completion.md).

## Scoped Work (Faithful Recreation / Local Edits)
Judge fidelity to the source and requested change only. Keep inherited issues and unrelated style polish as `suggestion`. Mark `required` only for introduced errors, missing requested content, unreadability, or broken requested native behavior.

## New Decks — Inspection Order

1. **Occasion, fit, mood & medium unity (FIRST)**
   - From `request.json` alone, infer who is watching, the setting, what they should understand or feel, and what visual style genuinely **fits**—without imposing a fixed aesthetic preference (light vs. dark, photography vs. diagram, etc.). Judge whether P01's lighting, tone, and visual medium carry cohesively through P02–P(N); abrupt cover-to-body mood/brightness whiplash or incompatible mixed visual media is a **deck-level `needs_revision` finding**.
2. **Main expression, craft richness & deterministic `layout_clues`**
   - Every slide needs purposeful, finished visual design—**flag bare/empty slides (`bare_slide`: flat solid-color canvas holding only an isolated sentence or two, with or without a tiny accent dash/rule) as `required`**, not "breathing room".
   - Check every deterministic `layout_clues` flag from `review-index.json` directly against rendered pixels (`lopsided_band`, `diagonal_thin_connector`, `bare_slide`, `text_near_collision`, `footer_baseline_drift`). Distinguish intentional negative space inside a composed image/layout from an unfinished half-width diagram leaving a dead empty side.
   - Match density and design depth to the delivery mode without collapsing into barebones under-designed slides.
3. **Explicit user & template requirements**: verify requested/rejected styles and preserved template elements.
4. **Pictures & authenticity (non-commercial clean canvases)**
   - Do **NOT** demand CC-license credit footers or `"AI 生成 / 生成示意 / 插画"` small-text labels on mood/editorial images (personal/non-commercial use). Only flag fabricated *real-world evidence* (fake news/historical photos, fake benchmark charts, fake real-app screenshots).
   - Check resolution, crop, visible stock watermarks, emotional/subject fit, and medium consistency across slides (plus repeated photos/crops including cover→closing).
   - Flag pictograms assembled from raw primitive shapes.
5. **Objective craft, formatting, connectors & typography**
   - **Connector hard boundary**: thin (`< 2pt`) slanted straight arrows connecting offset boxes—or multiple slanted arrows pinching into one point—must be flagged (`native_repair` → orthogonal `elbow` bends or bold `>= 2pt` arrows with clear heads).
   - **Objective layout accuracy**: verify column headers align with their data columns (e.g. a left-aligned header over right-aligned entries is broken), data labels clear axis ticks without crowding/collision (`text_near_collision`) and sit on the true side of reference/grid lines, related left/right edges align cleanly, and footer items share a common baseline (`footer_baseline_drift`). Also check inline split-box gaps, wrapping, overflow, and contrast. Font choice is open—flag wrong script (e.g. SimSun on Japanese), visible fallback, or unreadable rendering.
6. **Sequence & pacing**: consistent visual language with genuine structural variety (flag repeated identical slide skeletons where jobs differ). Do not penalize consistent light or dark polarity when it fits the task.
7. **Click reveals**: verify entrance grouping (question before answer, labels/connectors with objects, clean 0-click state, readable final view). Static renders do not verify live PowerPoint/WPS playback.
8. **Design references** (`design-references.json`): inspect each reference beside its target page: `transferred` (distinctive structural decision adapted honestly), `copied` (blindly copied subject/palette), or `generic` (`"text beside photo"` → `required` if claimed transfer is missing/fabricated, `suggestion` otherwise).

<finding_rules>
- First review = complete pass (report all required issues together). Re-review = raise new `required` issues only on changed pages or newly introduced regressions.
- `required` covers: factual errors, missing requested content, unreadable text, broken requested behavior, violated explicit requirements/template protections, severe tone/medium mismatch (incl. cover-to-body whiplash), **bare/empty single-sentence slides (`bare_slide`)**, **objective formatting/alignment defects** (header misaligned with its data column, accidental inconsistent indentation/edges, label colliding with axis ticks or placed on the misleading side of a gridline, mismatched footer baselines, overflow/clipping), severe lopsided dead voids (`lopsided_band`), or thin slanted pinching arrows (`diagonal_thin_connector`). Never downgrade these objective defects to `suggestion`.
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
- Cover-to-body mood/brightness whiplash or incompatible mixed visual media within the same deck;
- Repetitive templated slide skeletons or flat text lists impersonating relational diagrams;
- Barebones empty slides (flat solid ground with only an isolated sentence and tiny accent dash);
- Synthetic/stock visual artifacts (waxy faces, visible stock watermarks, unmotivated generic props, repeated photos across slides including cover→closing, primitive-shape pictograms);
- Redundant small-text AI/attribution stamps cluttering non-commercial slides;
- Thin slanted converging arrows, unfinished half-width diagrams leaving a dead side void, misaligned headers/columns/footers, colliding chart labels, or empty `"____"` blanks.

Return `generated_look` (`clear` | `some_tells` | `pronounced`) and `generated_tells`. A `deck`-scope tell or `pronounced` level requires a primary finding (`native_repair`) and `readiness: "needs_revision"`; page-local tells may stay `suggestion`.

## Visual Calibration Examples

| Observed pattern | What to flag & repair |
| :--- | :--- |
| Plain text boxes or columns claiming diagram coverage | Classify as `text_only`, not `native_schematic` |
| Flat solid-color slide with only 1–2 isolated sentences (`bare_slide`) | Flag `required` → add purposeful visual design and substantive structure |
| Cover-to-body mood/brightness whiplash or conflicting visual media | Deck-level `needs_revision` → unify ground tone and visual medium across body |
| Column header left-aligned over right-aligned rows, drifted footer, or chart label colliding with/crossing a tick line | Flag `required` → fix exact alignment, baseline, and label-to-tick geometry |
| Half-width diagram leaving a dead empty side (`lopsided_band`) | Rebalance composition across the usable width |
| Thin straight diagonal arrows pinching into one point (`diagonal_thin_connector`) | Route as orthogonal `elbow` bends or bold `>= 2pt` arrows with clear heads |
| Clean data chart with direct units and clear label clearance | Positive case — keep honest encoding |

# Independent Visual Review

Review the actual rendered pages and sequence in a **fresh conversation**. Do not edit files. Judge rendered pixels—never author intentions. Scores and readiness follow [design-completion.md](design-completion.md).

## Scoped Work (Faithful Recreation / Local Edits)
Judge fidelity to the source and requested change only. Keep inherited issues and unrelated style polish as `suggestion`. Mark `required` only for introduced errors, missing requested content, unreadability, or broken requested native behavior.

## New Decks — Inspection Order

1. **Independent Topic-Native Gut-Check, Real Appeal & Authenticity (FIRST)**
   - **Derive your yardstick independently from `request.json` alone** *before* accepting the author's direction (do NOT assume one fixed bucket—e.g. "TED = dark blue-black" or "all decks need photos"). Ask what emotional temperature (warm vs. cool), brightness, energy, and immersion/evidence carrier *this* specific topic genuinely requires, then apply **3 fresh-eyes audience checks**:
     - **Blur-the-text topic fit**: blurring out all words and reading only background polarity, color temperature, and imagery, what subject and emotion does the deck evoke? If it clearly misfires (e.g. cold, depressive ink blue-black `#0F1419` or mourning monochrome on warm/appetizing/joyful stories; frivolous candy tones on solemn legal/historical inquiry; dark heavy slabs on bright study material), raise a **deck-level `needs_revision` (`visual_expression <= 6`)** even if every slide is tidy, aligned, and internally consistent!
     - **Genuine visual appeal, artistic expression & ink balance ("does it actually look good?")**: stepping back as a real viewer in the target audience, is the deck actually pleasing, expressive, and inviting—not just "non-formulaic"? Reward lifestyle/humanities/storytelling decks that shed the repetitive `— eyebrow + top-left title + bottom thin footer rule` report shell for cinematic full-bleed frames, magazine spreads, diptychs, or poster-scale display typography. Flag clever-on-paper designs that look awkward, sparse, or cramped in real pixels: good real photos shrunk into small stamps inside dark/grey nested boxes, gimmicky notched/clipped corners, box-in-box borders, dry 2D quadrants/Venn diagrams forced onto emotional/narrative points, **dense Bezier-curve references reduced to 2–4 floating words with smiley/S-curve arrows or "school matching-quiz" wires across blank white space**, **stray curved-line hooks poking into text labels**, **default blocky PowerPoint arrows (`rightArrow`)**, **tiny lone flat geometric primitives** (e.g. a grey circle + brown square beside a refined photo), **two unrelated topics/eras jammed onto one overloaded slide** beside airy 40-char slides, and **left-heavy actual-ink imbalance** (judge where visible glyphs stop, NOT invisible textbox width—flag wide textboxes wrapping early leaving a dead 30–40% right void!).
     - **Proportional authenticity, photo-tone unity & grounding**: do the slides—especially cover, key pages, and closing—feature the carrier that earns closeness/conviction for *this* topic (vivid true-color real photos, authentic portraits/stills, and real-world anchors at generous scale when rooted in life/people/food/places/products; honest figures when analytical; expressive abstract form when conceptual)? Flag arbitrary desaturation of lively subjects into cold monochrome, swapping real subjects for anonymous dark silhouettes, **a single jarring loud-color / noisy-signage street snapshot breaking an otherwise restrained monochrome/low-saturation documentary deck**, **dropped photo anchors** where the author discarded an image planned in `blueprint_upgrades` for bare arrows, or accidental cross-slide hero-photo reuse (intentional closing filmstrip callbacks excepted).
   - Check actual rendered pixels (and any provided `surface_audit` summary) for **formulaic recycled taste in BOTH directions**: unmotivated warm-cream `#F5F2EC` + pale tinted card rectangles + navy+terracotta / dusty sage (warm/bright grounds themselves are completely valid when earned by the subject without cookie-cutter card boxes!), indiscriminate **cold ink blue-black `#0F1419`/`#0E1520` applied across unrelated talks**, purple-blue gradients, dark-neon tech slop, or muddy low-contrast themes.
   - Judge cover-to-body lighting, mood, and visual medium unity across P01–P(N): abrupt cover-to-body mood/brightness whiplash or conflicting mixed media (real documentary photo next to oversaturated warm-yellow painterly AI storybook drawings) is a **deck-level `needs_revision` finding**.
2. **Creative ambition, idea fidelity & deterministic `layout_clues`**
   - Judge whether the deck actually shows **original art direction, visual ingenuity, and memorable peak pages**—not just safe, error-free tidiness. Do **NOT** award `8/8/8/8` merely because nothing is broken (`7` = tidy & safe; `8+` requires memorable craft). When the brief or `curation.json` (`blueprint_upgrades`) planned an expressive visual idea or signature device and the author timidly flattened it into a plain rectangular box/table/list, flag it for elevation!
   - Every slide needs purposeful, finished visual design—**flag bare/empty slides (`bare_slide`: ANY flat single-color, two-color hard-split, or multi-block solid canvas holding only an isolated sentence or two, with or without a tiny accent dash/rule) as `required`**, not "breathing room" or "minimalist quote pause".
   - **Flag full-slide opaque click overlays as `required`**: if a later click (`click >= 1`) places a `>= 65%`-area opaque solid rectangle above earlier photos/content so the final static/PDF render hides the underlying scene, demand splitting the second idea onto a separate slide.
   - Check every deterministic `layout_clues` flag from `review-index.json` directly against rendered pixels (`lopsided_band`, `diagonal_thin_connector`, `bare_slide`, `text_near_collision`, `footer_baseline_drift`). Distinguish intentional negative space inside a composed image/layout from an unfinished half-width diagram leaving a dead empty side.
   - Match density and design depth to the delivery mode without collapsing into barebones under-designed slides; also verify callout text overlaid on bright/busy areas of photos carries real contrast (gradient veil, subtle scrim, or clear quiet zone).
3. **Explicit user & template requirements**: verify requested/rejected styles and preserved template elements.
4. **Pictures & authenticity (non-commercial clean canvases)**
   - Do **NOT** demand CC-license credit footers or `"AI 生成 / 生成示意 / 插画"` small-text labels on mood/editorial images (personal/non-commercial use). Only flag fabricated *real-world evidence* (fake news/historical photos, fake benchmark charts, fake real-app screenshots).
   - **Subject-truth & photographic coherence**: check that every photograph literally depicts what the headline/text claims (flag subject mismatches such as conical trees illustrating square trees as `required`!), has clean focus/framing (no blurry flash outtakes, foreground blobs blocking the subject, or harshly cropped people), matches the deck's color temperature/grade, and gives crisp pixel contrast under any overlaid caption or page number.
   - Check resolution, crop, visible stock watermarks, emotional/subject fit, and medium consistency across slides (plus repeated photos/crops including cover→closing).
   - Flag pictograms assembled from raw primitive shapes.
5. **Objective craft, formatting, connectors & typography**
   - **Connector hard boundary**: thin (`< 2pt`) slanted straight arrows connecting offset boxes—or multiple slanted arrows pinching into one point—must be flagged (`native_repair` → orthogonal `elbow` bends or bold `>= 2pt` arrows with clear heads).
   - **Objective layout accuracy**: verify column headers align with their data columns (e.g. a left-aligned header over right-aligned entries is broken), data labels clear axis ticks without crowding/collision (`text_near_collision`) and sit on the true side of reference/grid lines, related left/right edges align cleanly, and footer items share a common baseline (`footer_baseline_drift`). Also check inline split-box gaps, wrapping, overflow, and contrast. Font choice is open—flag wrong script (e.g. SimSun on Japanese), visible fallback, or unreadable rendering.
6. **Sequence & pacing**: consistent visual language with genuine structural variety (flag repeated identical slide skeletons where jobs differ). Do not penalize consistent light or dark polarity when it fits the task.
7. **Click reveals**: verify entrance grouping (question before answer, labels/connectors with objects, clean 0-click state, readable final view). Static renders do not verify live PowerPoint/WPS playback.
8. **Design references — two-step judgment (`design-references.json`)**:
   - **Step A (blind quality first)**: judge every slide *before* comparing against reference images. **Similarity to a reference NEVER excuses a dead void, clipped headline, barren canvas, or weak visual appeal** (e.g. transplanting a vertical print poster's 80% empty field onto a 16:9 dark grey slide).
   - **Step B (5-tier verdict)**: inspect each reference beside its target page(s) and emit `reference_verdicts` with one of:
     - `synthesized` — borrowed spark(s)/mood/proportions are seamlessly fused (especially blending parts from 2+ references) into an original, 16:9-native slide that stands on its own;
     - `partial` — part of the borrowed strength arrived, but execution feels incomplete;
     - `over_copied` — **literal template/surface mimicry** or transplanted invalid preconditions (dead poster void, mismatched aspect ratio, unadapted palette) — flag `required` whenever it harms balance or appeal;
     - `clashed` — multiple borrowed styles/temperatures fight each other without unified art direction;
     - `generic` — none of the distinctive spark arrived; fell back to ordinary default PPT layout.

<finding_rules>
- First review = complete pass (report all required issues together). Re-review = raise new `required` issues only on changed pages or newly introduced regressions.
- `required` covers: factual errors, missing requested content, unreadable text, broken requested behavior, violated explicit requirements/template protections, severe tone/medium mismatch (incl. cover-to-body whiplash, **a glaring full-color/cold-fluorescent snapshot clashing with a monochrome or warm deck**, **emotion/subject clash such as a cheerful bright-sky outdoor photo on a mourning slide or wrong object color**, **unappetizing/muddy clipped food photos on culinary decks**, **missing-photo bare black/grey placeholder tiles inside a photo grid**, **unblended white-background 3D/stock cutouts with visible box edges**, **2+ consecutive sparse all-white consulting slides on expressive talks**, and **cold AI audit/meta-captions printed on live stage slides** like `"原稿未注明统计年份/样本口径未详"` / `"箭头示意…"` / `"上轨引入…"`), **bare/empty single-sentence slides (`bare_slide`)**, **objective formatting/alignment defects** (header misaligned with its data column, accidental inconsistent indentation/edges, label colliding with axis ticks or placed on the misleading side of a gridline, mismatched footer baselines, overflow/clipping), severe lopsided dead voids (`lopsided_band`), or thin slanted pinching arrows (`diagonal_thin_connector`). Never downgrade these objective defects to `suggestion`.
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
- **Recycled formulaic palettes & card surfaces**: unmotivated warm-cream/ivory/beige `#F5F2EC` paper + pale tinted rectangles + slate-navy & burnt-terracotta (or muted dusty sage/teal), indiscriminate **cold ink blue-black `#0F1419`/`#0E1520`** slapped onto warm/lively/appetizing talks to look "cinematic", default purple-blue gradients, dark-neon glow, or muddy low-contrast stock schemes;
- **Wrong-world tone / over-worked or sparse-wire awkwardness**: arbitrary monochrome/anonymous dark silhouettes draining warmth from lived/culinary topics, shrunk real photos trapped inside nested boxes or gimmicky notched/clipped corners, dry 2D quadrants/Venn diagrams forced onto emotional human stories, **sparse floating Bezier/matching-quiz lines connecting 2–4 short words in huge empty white space**, **default blocky `rightArrow` shapes**, **tiny lone decorative circles/squares beside photography**, **stray curved-line start/end hooks poking text**, or **early-wrapping textboxes leaving dead 30–40% right voids**;
- **Jarring single-slide photographic tone clash & overloaded density whiplash**: one high-saturation commercial-signage street photo breaking an otherwise monochrome/restrained documentary deck, or two unrelated topics/eras crammed onto one dense 300+ char slide next to 40-char sparse slides;
- **Cover-to-body mood/brightness whiplash** (e.g. dark moody documentary cover flipping straight into bright sunny beige/pastel consulting slides);
- **Consulting/SaaS template flatness on emotional or live talks** (cookie-cutter 3-column summary grids, uniform flat pale-tinted text boxes impersonating relational diagrams, repetitive identical card grids or split skeletons);
- **Conflicting mixed media & synthetic AI imagery** (oversaturated warm-ochre/yellow painterly AI storybook illustrations pasted beside real documentary photos, waxy AI faces, unrelated abstract props like glass prisms or glowing wires, visible stock watermarks, repeated photos incl. cover→closing, primitive-shape pictograms);
- **Barebones empty / single-sentence slides** (flat single-color, two-color split, or multi-block solid canvas holding only an isolated sentence or two with no real imagery, texture, or display typographic craft) and **weightless default `SimSun` Chinese display headlines**;
- **Full-slide opaque click overlays** hiding underlying photos/content in final/PDF view;
- Redundant small-text AI/attribution stamps cluttering non-commercial slides;
- Thin slanted converging arrows, unfinished half-width diagrams leaving a dead side void, misaligned headers/columns/footers, colliding/cross-gridline chart labels, or empty `"____"` blanks.

Return `generated_look` (`clear` | `some_tells` | `pronounced`) and `generated_tells`. A `deck`-scope tell or `pronounced` level requires a primary finding (`native_repair`) and `readiness: "needs_revision"`; page-local tells may stay `suggestion`.

## Visual Calibration Examples

| Observed pattern | What to flag & repair |
| :--- | :--- |
| Plain text boxes or columns claiming diagram coverage | Classify as `text_only`, not `native_schematic` |
| Flat single-, two-, or multi-color solid slide with only 1–2 isolated sentences (`bare_slide`) | Flag `required` → add fitting photography/illustration, deliberate typography, or complete visual design |
| Later-click opaque rectangle covering `>= 65%` of an earlier photo/scene | Flag `required` → remove cover overlay and split onto a separate slide |
| Literal poster/reference copy creating a dead 40%+ void on 16:9 (`over_copied`) | Flag `over_copied` + `required` → rebalance for 16:9 screen and actual content |
| Cover-to-body mood/brightness whiplash or conflicting visual media | Deck-level `needs_revision` → unify ground tone and visual medium across body |
| Column header left-aligned over right-aligned rows, drifted footer, or chart label colliding with/crossing a tick line | Flag `required` → fix exact alignment, baseline, and label-to-tick geometry |
| Half-width diagram leaving a dead empty side (`lopsided_band`) | Rebalance composition across the usable width |
| Thin straight diagonal arrows pinching into one point (`diagonal_thin_connector`) | Route as orthogonal `elbow` bends or bold `>= 2pt` arrows with clear heads |
| Clean data chart with direct units and clear label clearance | Positive case — keep honest encoding |

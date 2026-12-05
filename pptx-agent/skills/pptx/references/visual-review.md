# Independent Visual Review

Review the actual rendered pages and sequence in a **fresh conversation**. Do not edit files. Judge rendered pixels—never author intentions. Scores and readiness follow [design-completion.md](design-completion.md).

## Scoped Work (Faithful Recreation / Local Edits)
Judge fidelity to the source and requested change only. Keep inherited issues and unrelated style polish as `suggestion`. Mark `required` only for introduced errors, missing requested content, unreadability, or broken requested native behavior. Do not ask for a redesign.

## New Decks — Inspection Order

1. **Occasion, audience & style fit (FIRST AND MOST IMPORTANT)**
   - From `request.json` alone, determine who is watching, what they should feel, and what visual style fits the room. **Appropriate fit outweighs slickness or polish.**
   - *Example*: An academic paper oral normally calls for clean, bright, predominantly light-ground slides with clear readable colors and authentic source figures—not heavy dark slides or stylized low-saturation effects. Judge every other scenario (live talks, stories, lessons, reports, launches, celebrations) on its own terms.
   - A glossy, tidy deck whose tone feels cold, detached, or genre-mismatched (e.g. a warm human talk styled like a sterile architectural gallery, an academic paper half-painted black like a startup pitch, a cold sparse wedding) is a deck-level `needs_revision` finding.
2. **Main expression & framing**
   - Each slide should clearly show its subject (object, scene, process, comparison, data, or quote) at useful scale with a decided focal point.
   - Judge image integration by fit: full-bleed / gradient fade suits atmospheric photography; clean intentional framing (e.g. subtle rounded white frames on tinted cards) suits paper figures, archival photos, and screenshots.
   - Match density to delivery mode: read-ahead decks stand alone on screen; live stage talks may stay lean on screen while carrying nuance in speaker notes.
3. **Explicit user & template requirements**: check requested/rejected styles and preserved template elements.
4. **Pictures & authenticity**:
   - Historical/documentary subjects must be authentic; disclose generated imagery honestly (speaker notes/colophon for pure mood plates; discreet on-slide caption when evidence-adjacent).
   - Check resolution, crop, emotional/cultural fit, and realism (flag waxy/stock AI faces or unrelated decorative props such as generic glass prisms). Avoid reusing the same photograph or tight crop across slides (adjacent slides or cover→closing).
   - Flag pictograms assembled from raw primitive shapes or huge generic icons serving as the sole hero visual.
5. **Craft & typography**: hierarchy, alignment, spacing, label ownership, wrapping, notation, overflow, collisions, contrast, and clean horizontal/vertical connector routing. Font choice is open—flag only wrong script (e.g. SimSun on Japanese text), visible fallback/substitution, or a face that fights the register.
6. **Sequence & pacing**: consistent colour meaning and typography with natural variation across focus, scale, layout structure, and density. Flag consecutive pages that look mechanically identical for unrelated jobs. Do **not** penalize consistent light grounds where bright clarity belongs (e.g. academic papers), nor demand arbitrary dark breaks. Flag unmotivated or low-contrast default palettes.
7. **Click reveals**: when staged pacing applies, verify entrance grouping (question before answer, labels/connectors with objects, readable final view). Respect static/printout requests. Note that static renders do not verify live PowerPoint/WPS playback.
8. **Design references** (`design-references.json`): inspect each reference alongside its target page and score borrowing (not palette copying):
   - `transferred`: the reference's distinctive structural decision is clearly adapted for this content (omitting a local motif that would distort real numbers still counts as `transferred`).
   - `copied`: reproduces source arrangement/subject/palette where the content did not call for it.
   - `generic`: took only a trivial platitude ("text beside photo") → actionable finding naming the real decision to land (`required` when a claimed reference transfer is missing or fabricated; `suggestion` otherwise).

<finding_rules>
- First review = complete pass (report all required issues together). Re-review = raise new `required` issues only on changed pages or newly introduced regressions.
- `required` covers: factual errors, missing requested content, unreadable text, broken requested behavior, violated explicit requirements/template protections, or severe tone/genre mismatch. Never require unprovided user material (logos/product photos).
- Each finding names: `pages`, region/object, visible defect, audience consequence, concrete repair direction, and protected content.
- `route`: `content_revision` (facts/sources/explanation), `native_repair` (layout/fonts/assets/behavior), `retain_suggestion` (optional refinement only—never for `required` or craft `< 7`).
- When `refinement-comparison/index.json` is supplied, mark each prior gap `resolved` / `partly resolved` / `unchanged` / `worse`.
</finding_rules>

<!-- reading-order/v1 -->
## Reading Order
Glance at each rendered content page for 3 seconds **before** consulting the author's `reading_order`. Emit `design_assessment.reading_order` (`page`, 1–3 `seen` phrases in eye order, 1-sentence `takeaway`, `matches_point`). Use `suggestion` if `matches_point` is false; `required` only if the message is incomprehensible.

<!-- generated-look/v1 -->
## AI-Look Check (`generated_look`)
Make one adversarial pass: *What visible details would make an experienced viewer suspect this deck is auto-generated?* List concrete tells (or `[]`; never manufacture tells) with `pages`, `region`, `resembles`, `why_unjustified`, `direction`, `scope` (`page` | `deck`), and `finding_ids`.

Typical tells: unmotivated dark/glossy agency theme on an unrelated topic, repetitive identical card grids/skeletons, waxy/stock AI portraits or unrelated abstract props (glass prisms, glowing wires), repetitive on-slide `"生成示意 / 据演讲稿"` compliance stamps on a live talk, primitive-shape pictograms, empty `"____"` blanks on a presented deck, repeated photos across slides (incl. cover→closing), muddy low-contrast default palettes, or unfinished flat text walls.

Return `generated_look` (`clear` | `some_tells` | `pronounced`) and `generated_tells`. A `deck`-scope tell or `pronounced` level requires a primary finding (`native_repair`) and `readiness: "needs_revision"`; page-local tells may stay `suggestion`.

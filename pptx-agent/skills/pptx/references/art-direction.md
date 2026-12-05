# Art direction

<!-- developed-composition/v1 --> <!-- style-context/v1 --> <!-- deck-surface/v3 --> <!-- background-exclusion/v1 -->
<!-- concrete-reference-transfer/v1 --> <!-- visible-explanation/v1 --> <!-- visual-presence/v2 --> <!-- visual-coverage/v1 --> <!-- image-first/v1 -->
<!-- audience-first-reference/v1 -->

Read once before page 1. You own the whole visual sequence: direction, pages, render checks, and repairs. For a small scoped edit keep the existing visual language and touch only what the edit needs.

## First principle: style fit and clarity come first

Before choosing colors, layouts, references, or images, decide what visual style, surface brightness, emotional temperature, and level of restraint genuinely **fit** this task, audience, and viewing room. **Appropriate fit always beats flashiness or slickness.**

- *Example*: An academic paper talk normally favors clean, bright, predominantly light-ground slides with clear readable colors and authentic source figures/charts—building rhythm through typography, spacing, and visual structure rather than dark slides or stylized low-saturation effects.
- Judge every other scenario (live storytelling talks, classes, executive briefings, product launches, celebrations) from its own real audience and emotional tone. When rules conflict, choose what serves the audience best.

## Delivery mode & speaker voice

- **Read-ahead report / lesson**: self-contained on screen—headline takeaway, concrete evidence, labelled points, units/qualifiers, and teaching captions.
- **Live keynote / storytelling talk**: leaner on screen so the room listens and feels. Preserve the speaker's authentic voice and memorable verbatim lines instead of flattening them into third-person report bullets. Do not stamp per-slide `"据演讲稿"` attributions when the deck *is* the speaker's own talk—credit once on the cover/closing or in speaker notes.
- **Speaker notes**: write the natural spoken script for each page/click in the deck's language. Discreet source, licence, or image-generation credits may sit in speaker notes or a closing/colophon slide rather than cluttering every slide canvas (keep an on-slide caption whenever an illustrative figure could otherwise be mistaken for real evidence). Never put internal draft tags (`TODO:`, `[PPTX-`, `Click 1:`, `设计参考：`, `阅读顺序：`) in notes.

## Deck direction (before page 1)

1. **Name the occasion, audience, and feeling**, then submit `deck_plan` via `pptx_page_design_context`. Explicit user choices and protected template elements come first.
2. **Look at strong real examples** of this occasion and mood (see [content](content.md) and [research and assets](research-and-assets.md)). Register useful ones as references.
3. **Pick the register** as a starting point (not a rigid box):

| Register | Typical genres | Starting instinct |
| --- | --- | --- |
| `restrained` | academic talks, weekly/work reports, technical reviews | Clean light ground, crisp dark text, clear high-contrast accent(s), authentic figures/charts |
| `standard` | lessons, proposals, project reviews, explainers, training, public talks | Light or warm-light ground suited to mood; optional coloured cover/openers; balanced imagery & diagrams |
| `expressive` | product launches, pitches, brand decks, stage talks, exhibitions | Bold subject/brand colour, full-bleed photography, deliberate dark or atmospheric peaks where earned |
| `celebratory` | weddings, birthdays, annual parties, recruitment, festivals, team events | People at the centre; warm joyful colour the occasion expects; lively layered composition |

4. **Write `deck-style.json`** (`scripts/deck_style.py`): `register`, palette tokens (`background`, `text`, `muted`, `primary`, `accent`, optional `positive`/`negative`), type scale (projected body usually ≥18 pt, labels ≥14 pt), margin, reusable `devices`, `quiet_system` (`ground`, `display`, `mark`), and page rhythm (`peak` / `working` / `rest`). Use `@tokens` in new designs.
   - Choose ground temperature by fit—clean neutral/cool white for crisp analytical clarity, or clean warm-white/ivory/paper when the topic calls for warmth. Avoid muddy low-contrast default palettes or repeating one house palette across unrelated topics.
   - Avoid both default extremes: unmotivated stock/AI styling (identical tinted card grids, unrelated dark themes, generic glass prisms, waxy AI faces) and bare uncomposed walls of flat text.
5. **Typography** ([fonts](fonts.md)): font choice is open—pick readable faces that fit the script (Japanese in a Japanese face, never SimSun) and style, and install actual font files into the task.
6. **Test the direction on the first body page.** If the tone or contrast feels off, adjust `deck-style.json` before it spreads.

## Page design sheet (`page_plan`)

Before building the cover, key pages, or closing page, submit `page_plan` via `pptx_page_design_context` with concise decisions:
1. **Takeaway** (one clear sentence; assertion when analytical, memorable line when narrative).
2. **Relationship** (object, magnitude, map, timeline, process, cause, comparison, story).
3. **Steps** (what appears on entry vs. each click; keep one main focus per moment).
4. **Hero** (the single dominant element and approximate share of the slide).
5. **Reading order** (① ② ③ matching size, contrast, position, and click order).
6. **Cut** (filler or decoration removed without cutting real substance).
7. **Visual idea** (one content-specific visual move that would not fit an unrelated deck).
8. **Rejected** (one weaker option and why it serves this audience worse).

For every page (key or ordinary), also specify:
- **Anchor**: the concrete real thing on the page (real numbers or labelled example data, an actual quote, a named person, a real scene/specimen—avoid pure abstract label boxes or empty `"____"` fill-in blanks on presented decks).
- **Form**: a real-world or editorial form whose traits naturally fit (receipt, handbook page, ticket, ledger, diagram—or `无：` + reason when none fits; never force skeuomorphism).
- **Average**: the generic cliché layout you are deliberately avoiding (e.g. "title + 3 equal icon cards").
- **`poster_move`** (cover, key, section, closing): the single deliberate visual decision a viewer can point to.

Ordinary pages need items 1, 2, 5, the `quiet_system` device used, `anchor`, `form`, `average`, and `reference` (when borrowing from the library or outside work) with `borrow_kind`.

## Every page

For a template base page, fill existing slots in place and inspect the render. For a newly composed page:

1. **Choose the right visual medium** ([research and assets](research-and-assets.md)):
   - **Real places, artefacts, artworks, maps, documents, interfaces, and everyday documentary scenes/people**: prefer authentic supplied or sourced photographs (`pptx_open_images`, `image_query`) over AI generation.
   - **Original conceptual illustrations, artwork, or bespoke mood plates**: use built-in generation when it genuinely fits better than available photos, tailoring light, warmth, and cultural setting to this topic (never copy-paste one rigid style prefix across every page). Disclose honestly in speaker notes/colophon (or on-slide caption if evidence-adjacent).
   - **Processes, comparisons, data**: native editable diagrams (aligned horizontal/vertical connectors, clean non-crossing leader lines) and native charts with honest scales (never distort bar heights/ratios to imitate a reference motif).
   - **Words as subject** (quote, pivot, decision): purposeful typographic scale contrast and negative space.
   - **Small signposts**: one consistent icon set from `pptx_icons` (never assemble pictograms from raw primitive shapes).
   - **One picture, one job**: avoid reusing the exact same photograph or tight crop across slides (including adjacent slides and cover→closing repeats).
2. **Borrow structural relations, not templates**: see [borrowing](borrowing.md) (`pptx_study_reference` `curate` / `migrate` / `compare` / `asset_check`). Inspect the actual pixels, look beyond commercial PPT templates when craft matters, and choose the migration distance (`near` / `middle` / `far`) that stays most readable and authentic for this audience.
3. **Build with fitting craft**:
   - Native tools support `gradient` (smooth photo fades), `shadow` (subtle elevation), `corner_radius`, `fill_opacity`/`stroke_opacity`, `dash`, crops, and masks—**use only what suits the deck's chosen style**.
   - Choose image integration by fit: full-bleed or gradient melt shines for atmospheric hero photography; clean intentional framing (e.g. subtle rounded white frames on tinted surfaces) suits paper figures, archival photos, and screenshots.
   - Secondary text is typeset with clear hierarchy, shared alignment edges, and proximity (labels touch what they name; units sit on the number's baseline). Keep recurring small details (marks, folios, rules, captions) subtle and consistent where used—do not add heavy header/footer bars mechanically if the deck reads cleaner without them.
   - **Quiet / text-only pages** stay intentional through strong grid alignment, deliberate typographic scale contrast, a subtle second surface/tint if fitting, a small recurring mark, and exact spacing (`action=craft` shows before/after examples).
   - Before placing key photos or generated realistic images, verify resolution, crop, and realism at placement scale (`asset_check` with `realism=true` for generated photo-style images).
4. **Render and look**: inspect the rendered image at reading size (3-second glance: is the takeaway obvious and did the eye follow ① ② ③?). A passing first render can stand—fix real weaknesses with batched `edit_objects` edits rather than making cosmetic churn. Check consecutive pages at section milestones for natural pacing and coherence.

### Side-by-side judgment reminders
- Prefer a **direct shared scale** over a clever layout when fast quantitative comparison is the job.
- When explaining a physical operation or mechanism, pick a viewpoint showing the action's path and contact point clearly.
- Keep text, diagrams, charts, and formulas **native and editable**; never fake real screenshots, photos, quotes, or data.

## Repairs

Fix the identified region while keeping working neighbours, facts, and click groups intact. A content fix updates wording without breaking the page's hero, picture, or hierarchy (put longer qualifiers in subtitles/notes, not giant cover titles). Render, verify before vs. after, and record applied/retained choices honestly in `review.md`.

# Art Direction, Borrowing & Page Design

<!-- developed-composition/v1 --> <!-- style-context/v1 --> <!-- deck-surface/v3 --> <!-- background-exclusion/v1 -->
<!-- concrete-reference-transfer/v1 --> <!-- visible-explanation/v1 --> <!-- visual-presence/v2 --> <!-- visual-coverage/v1 --> <!-- image-first/v1 -->
<!-- audience-first-reference/v1 -->

Read once before page 1. You own the whole visual sequence. For scoped edits keep the existing visual language and touch only requested scope.

## 1. First Principle: One Topic, One Yardstick (Topic-Native Fit, Real Appeal & Authenticity)
"Clean and error-free" is only the starting floor—and "clever on paper" fails too if it feels emotionally wrong or unappealing to real viewers. Give every deck an **unmistakable, topic-born visual concept (`core_concept`)** that passes the **blur-the-text gut-check (`blind_genre_test`)**: *blurring out every word, do the background color, brightness, warmth, and hero imagery immediately feel like THIS topic?*

- **Never force a topic into a rigid preset bucket** (do NOT assume "every TED/live talk must be dark blue-black `#0F1419`", "every lifestyle topic must be warm", or "every topic requires photos"). Derive every visual coordinate fresh from **THIS specific content, speaker voice, sensory world, audience, and occasion**:
  - *Sensory & emotional temperature*: warm or cool, bright or deep, appetizing/inviting or austere/solemn, breezy/intimate or structured/ceremonial—**the subject's real feeling outranks generic room guesses or anti-AI paranoia**. (A food story belongs in an appetizing, human world—not depressing cold blue-black; a solemn legal or historical reflection may legitimately earn darkness or monochrome; a technical manual shines through razor clarity and spatial intuition.)
  - *Proportional authenticity & carrier*: decide what genuinely brings *this* audience closer. When a topic is rooted in real life, food, people, places, history, or products, put **authentic, vivid, true-color photographs, real portraits/stills, and tangible real-world anchors** (menus, tickets, notes, maps, screenshots, artefacts) in starring roles—especially on cover, key emotional slides, and closing—at generous scale without shrinking them into tiny dark-boxed stamps, adding gimmicky notched/clipped corners, desaturating lively subjects to cold black-and-white, or forcing human stories into dry 2D quadrants / Venn diagrams. When a topic is conceptual, mathematical, philosophical, or avant-garde, lean honestly into sharp schematics, typography, or unified abstract/artistic craft.
- **One cohesive visual world & medium from cover through closing**: keep brightness discipline, color temperature, and compatible visual media unified across P01–P(N). Never mix incompatible worlds inside one deck (e.g. gritty documentary photography alongside oversaturated warm-yellow painterly AI storybook drawings).
- **Real-material polarity flip & cover-swap realignment**: if the strongest real photographs/references gathered naturally point to a brighter, warmer, or deeper polarity than Turn-1's blind preset—or if you swap the cover/hero image later—immediately re-align `deck-style.json` and body slides to match the real visuals instead of shrinking, desaturating, or rejecting great photos to protect an initial guess.
- **No bare/empty slides (`bare_slide`)**: immersion and restraint NEVER mean emptiness. Every slide—including narrative pause or transition slides—must show deliberate, finished visual design and meaningful substance (never a flat solid-color slide holding only an isolated sentence or two, even with a tiny accent dash/rule).

## 2. Dedicated Color Workflow (Reject Formulaic Recycling First)
Before writing `deck-style.json`, run an explicit **reject-then-derive** color step:
1. **List and explicitly negate formulaic & cliché palettes** for this topic (`rejected_palettes`): guard against **BOTH** forms of recycling—(a) dumping **warm-cream/ivory paper (`#F5F2EC` / `#F5F3ED`) + pale beige/sage card boxes + slate-navy & burnt-terracotta** across unrelated briefs, AND (b) slapping **cold ink blue-black (`#0F1419` / `#0E1520`)** indiscriminately onto every talk/story (even warm, cheerful, or appetizing subjects!), as well as dusty teal/sage, default navy+orange tech templates, purple-blue gradients, dark-neon glow, or charcoal+crimson clichés.
2. **Derive a genuinely appealing, subject-grounded palette** (`background`, `text`, `muted`, `primary`, `accent`) directly from the real topic, setting, and inspected photographs/references—with high legibility and clear hierarchy. **Warm, bright, dark, colorful, and monochrome grounds are all valid when earned by the subject**: enable `allow_warm_ground: true` (with a concrete subject reason) whenever warm paper, daylight, culinary warmth, or tactile materials genuinely fit the topic—just without cookie-cutter pale-beige card boxes!
3. **Recalibrate after image curation (`refined_palette`)**: allow real selected visuals to refine—or cleanly flip (light↔dark, cool↔warm)—the Turn-1 palette so the deck feels authentic and attractive, keeping cover-to-body tone consistent.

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

Submit `page_plan` before building **every slide** (key AND ordinary)—explicitly listing and rejecting **both** mediocre/AI layout (`average`) and mediocre/AI color/card habits (`rejected_palette`), then locking this page's concrete colors (`page_colors`):
- **Cover, key, section, closing pages (`kind="key"`)**: 1. `takeaway`, 2. `relationship`, 3. `steps` (click reveal), 4. `hero` (dominant element & share), 5. `reading_order` (①②③), 6. `cut`, 7. `visual_idea`, 8. `rejected`, plus `anchor` (concrete fact/quote/scene—never empty `"____"` blanks), `form`, **`average`** (mediocre & AI-default layout rejected on this page), **`rejected_palette`** (mediocre & AI-default palette/tinted-card habit rejected on this page), **`page_colors`** (this page's exact ground/ink/accent assignment), and `poster_move`.
- **Ordinary pages (`kind="ordinary"`)**: `takeaway`, `relationship`, `reading_order`, `device` (`quiet_system`), `anchor`, `form`, **`average`** (mediocre/AI layout rejected), **`rejected_palette`** (mediocre/AI color habit rejected), **`page_colors`** (exact ground/ink/accent roles), and `reference` if borrowing.
- After rendering, inspect the actual pixels to confirm the slide did **NOT** slide back into its rejected `average` layout or `rejected_palette` colors.

## 6. Reference Borrowing (`pptx_study_reference`)
A borrowing transfers a **specific structural relation** (not template colors or generic platitudes like `"big image beside text"`):
1. **Batch `curate` with REAL outside references first**: prioritize putting live-captured external design specimens (`references/pinterest/`, `references/design-web/`, and strong `references/browse/` page screenshots from `pptx_browse`) plus candidate photos into `curate` ahead of generic built-in templates. Review `design-study/migrate.json`, `refined_palette`, and **apply any `blueprint_upgrades`** returned by the Art Director so key/peak pages benefit from real visual inspiration rather than blind initial guesses. (Use individual `migrate` when borrowing a single additional work.)
2. Pick distance (`near` = same object kind, `middle` = native object + same relation, `far` = pure principle) that maximizes clarity and honesty—**data fidelity always overrides visual metaphor** (never distort bar heights/ratios to imitate a graphic).
3. Copy the advisor's `principle` **word for word** into `decision-plan.json` (`references[].principle`) and the page task (`candidate_save.py` rejects paraphrases). Every applied reference needs a `migrate` receipt (`self_work` fallback if advisor unavailable). Never register a reference you didn't actually use.

## 7. Building, Composing & The Design Loop
- **Never flatten bold peak ideas**: give 2–3 peak showcase pages memorable composition, scale contrast, conceptual wit, or tactile craft. When the brief or `blueprint_upgrades` specifies an expressive structure, visual metaphor, artefact layout, or bespoke visual (`pptx_generate_image` in ONE consistent medium), actually build it—do NOT chicken out and downgrade it into a plain rectangular table, timid 50/50 split, or generic thin-line bullet list.
- **Tool balance (reuse first, XML when needed)**: compose from existing `native_batch` primitives (`text/shape/path/icon/image/connector/table/chart/group/reveal`) whenever they can cleanly realize the design—in particular, prefer native `table` and `chart` over error-prone hand-placed grids/axes when building standard tables or quantitative charts (keeping chart backgrounds transparent/`noFill` unless a distinct frame is intentional). Whenever the design calls for richer layout, geometry, effects, masks, math, or bespoke charts beyond helper parameters, use `op: "xml"` or direct `lxml` editing (`ooxml.md`). **Never downgrade design aesthetics to fit a helper.**
- **Objective geometry & connectors**: never draw thin (`< 2pt`) slanted straight arrows pinching into one point (use orthogonal `elbow` bends or bold `>= 2pt` lines with clear arrowheads). Avoid unfinished half-width diagrams leaving a dead empty side (`lopsided_band`), bare single-sentence slides (`bare_slide`), tight label/axis collisions (`text_near_collision`), misaligned headers/columns, or mismatched footer baselines (`footer_baseline_drift`).
- **One picture, one job**: do not repeat the same photo or tight crop across slides (including cover→closing). Verify prominent photo-style generations at placement scale with `asset_check(realism=true)`.
- **Loop**: render → inspect at reading scale (is the hierarchy clear, the visual craft rich and finished, the tone unified, and every alignment/label/axis/footer clean?) → fix genuine issues in batched `edit_objects` calls → keep passing pages intact. Close earlier critique `FIX_NOW` items before saving.

## 8. Layout & Anti-AI Structural Hygiene (No Preset Templates)
- Let each slide's relationship (comparison, process, change over time, evidence, story scene, closing) drive a distinct, well-crafted composition—reject generic AI defaults (uniform flat pale-tinted text rectangles, cookie-cutter 3-column summary grids, repeated identical split skeletons, unrelated glass prisms/glowing wires, primitive-shape pictograms).
- Never mistake "minimalism" for leaving a bare single-sentence slide (`bare_slide`), and never mistake pale tinted boxes for a relational diagram.
- Keep data encoding honest and readable: labels stay on the true side of reference/grid lines, aligned with their data points/columns, with clear clearance from axis ticks.
- Stage multi-part ideas cleanly via `click_reveal` with labels/connectors bound to their objects; never leave `"____"` fill-in blanks on content slides.

*(Optional pattern lookup: `pptx_reference_library` `action=search` / `inspire` / `craft`.)*

## 9. Repairs
Fix the identified defect while preserving working neighbours, facts, and click groups. Update content wording without ruining hierarchy (put long qualifiers in subtitles/notes, not giant titles). Verify before vs. after renders.

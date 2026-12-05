# Art Direction, Borrowing & Page Design

<!-- developed-composition/v1 --> <!-- style-context/v1 --> <!-- deck-surface/v3 --> <!-- background-exclusion/v1 -->
<!-- concrete-reference-transfer/v1 --> <!-- visible-explanation/v1 --> <!-- visual-presence/v2 --> <!-- visual-coverage/v1 --> <!-- image-first/v1 -->
<!-- audience-first-reference/v1 -->

Read once before page 1. You own the whole visual sequence. For scoped edits keep the existing visual language and touch only requested scope.

## 1. First Principle: Style Fit & Room Reality
Before picking colors, layouts, references, or images, decide what visual world genuinely **fits** this task, audience, viewing room, and emotional weight. **Appropriate fit always beats flashiness or slick template polish.**

Contrast two common rooms (illustrative—judge every genre on its own terms):
- **Bright-room reading / analytical decks** (academic paper orals, earnings briefings, technical audits, dense lessons): crisp, predominantly light grounds, clear readable high-contrast colors, authentic paper figures/tables/charts, self-contained takeaways, units and qualifiers. Rhythm comes from typography, scale, and visual structure—not arbitrary dark slides.
- **Dim-room live talks & human storytelling** (TED talks, evening salon shares, personal essays, lifestyle reflections, cultural speeches): the speaker's voice carries nuance; the huge screen carries **atmosphere, human presence, a stark number, or one unforgettable line**.
  - When the theme is **serious, weighty, reflective, lonely, or intimate** (e.g. modern exhaustion, growing apart, life regret, quarter-life urgency), **stay moody, grounded, low-key, or dark-toned with real documentary photography and stark typography throughout**—do **NOT** open with a moody cover and flip into bright pastel consulting matrices (`3-column 什么时候/怎样/什么`, flat colored text rectangles, textbook summaries)!
  - When a live story is warm, lived-in, and grounded (e.g. slow life in a small town, good AND bad), use natural, unfiltered documentary photography—never cheesy inspirational posters or plastic studio gloss.

## 2. One Cohesive Visual Medium & Cover-Swap Realignment
- **Commit to ONE dominant visual medium** across the deck (e.g. documentary photography + crisp typography + sparse stark numbers, OR authentic paper figures + clean schematics, OR cohesive illustration). **Never mix incompatible worlds** inside one deck (e.g. a gritty B&W documentary cover + bright pastel vector boxes + warm-yellow AI storybook paintings!).
- **Cover/hero swap realignment rule**: if you replace a curated cover/hero photograph after curation (e.g. switching from a warm dusk photo to a cool/B&W rainy street), **immediately re-align `deck-style.json` and body slides P02–P(N) (brightness, palette temperature, photo mood) to match the ACTUAL chosen photo**—never carry over the discarded candidate's palette!

## 3. Delivery Voice, Speaker Notes & Clean Canvases
- **Live first-person talks**: preserve authentic human voice and vivid verbatim quotes. Never flatten a speech into third-person report bullets or stamp per-slide `"据演讲稿"` labels.
- **Clean canvases (non-commercial use)**: do **not** clutter slides with CC-license credit footers or redundant `"AI 生成 / 生成示意 / 摄影式插画 / 概念插画"` small-text captions under editorial/mood images. Keep labels only when needed to prevent factual confusion (e.g. marking a simulated/example number `"示例"`).
- **Speaker notes**: natural spoken script for each slide/click in the deck's language. No internal draft tags (`TODO:`, `[PPTX-`, `Click 1:`, `设计参考：`, `阅读顺序：`).

## 4. Deck Direction (Before Page 1)
1. **Name occasion, audience, feeling**, then submit `deck_plan` via `pptx_page_design_context`.
2. **Pick `register` as a starting instinct**:

| Register | Typical genres | Starting instinct |
| :--- | :--- | :--- |
| `restrained` | academic papers, earnings/work reports, technical reviews | Clean light ground, crisp dark ink, high-contrast semantic accents, real figures/charts |
| `standard` | lessons, proposals, project reviews, explainers | Light or warm-light ground; balanced real imagery, tables, and diagrams |
| `expressive` | TED/salon talks, personal stories, launches, brand/cultural decks | Full-bleed documentary photography, authentic dark/moody or bold tonal unity, cinematic breathing room |
| `celebratory` | weddings, birthdays, annual parties, festivals, team events | People first, joyful fitting color, lively layered composition |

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
- **Never downgrade design to fit a helper**: use `native_batch` composable primitives for standard objects, and immediately drop to `op: "xml"` or direct `lxml` editing (`ooxml.md`) whenever the design calls for richer layout/effects/math/masks/charts.
- **Connectors & frame balance**: never draw thin (`< 2pt`) slanted straight arrows pinching into one point; use orthogonal `elbow` bends or bold (`≥ 2pt`) lines with proportional arrowheads. Distinguish **intentional breathing room** (photo negative space, centered quote) from an **unfinished half-width diagram** leaving a dead empty right third beside a full-width rule (`lopsided_band`).
- **One picture, one job**: do not repeat the same photo or tight crop across slides (including cover→closing). Verify prominent photo-style generations at placement scale with `asset_check(realism=true)`.
- **Loop**: render → inspect at reading scale (3-second glance: ①②③ clear? tone matches cover and room? any `lopsided_band` / arrow / framing flaw? any pasted AI vibe?) → fix genuine issues in batched `edit_objects` calls → keep passing pages intact. Close earlier critique `FIX_NOW` items before saving.

## 8. Layout & Calibration Reference (Reasoning, Not Templates)

| Situation / Relationship | Weak Default to Reject | Content-Led Upgrade |
| :--- | :--- | :--- |
| **Emotional / narrative stage beat** | Bright white 3-column summary (`时间/态度/目标`) or 2 flat pastel boxes | Full-bleed/large documentary photo matching cover mood + gradient veil + 1 stark verbatim quote or single bold takeaway |
| **Single standout metric** | 3 equal KPI cards hiding the spike | Oversized hero figure + baseline unit + minimal quiet context line |
| **Multi-part change / exception** | Dense paragraph table or equal boxes | Side-by-side before/after strip (4 steps → 2) or proportional filled bar |
| **Scientific / process flow** | Offset boxes joined by thin slanted converging arrows | Separate main path from inputs; route with orthogonal `elbow` bends or bold `≥ 2pt` connectors |
| **Academic paper figure / table** | Heavy dark glow or stripped numbers | Crisp light ground, full original figure crop or quiet comparable table highlighting only the focal delta |
| **Multi-part concept** | Everything dumped flat at equal weight | Stage into 2–4 clean `click_reveal` groups keeping labels/connectors bound to their objects; clean 0-click state |
| **Abstract formula** | Empty `"____"` fill-in blanks | Concrete labelled worked example with units/qualifiers |
| **Closing slide** | Generic `"Thank you"` or half-width leftover diagram | Full-composition visual bookend, emotional closing image, or direct next-action convergence balanced across the full frame |

*(Optional pattern lookup: `pptx_reference_library` `action=search` / `inspire` / `craft`.)*

## 9. Repairs
Fix the identified defect while preserving working neighbours, facts, and click groups. Update content wording without ruining hierarchy (put long qualifiers in subtitles/notes, not giant titles). Verify before vs. after renders.

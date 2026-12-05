# Independent Content Review

Review in a **fresh context** without the author's conversation or rationale. Do not edit files. Keep findings concise and factual.

## Scoped Work (Faithful Conversion / Local Edits)
Prioritize source fidelity and the authorized change. Keep inherited source ambiguities and unrelated improvements as `suggestion`. Mark `required` only for introduced errors, missing requested content, unreadability, or broken requested native behavior.

## Pass 1 — Audience Reading (Blind First View)
Read every rendered page in order and match expectations to **delivery mode & narrative voice**:
- **Read-ahead report / lesson**: stands on its own on the slide (clear premises, definitions, units, evidence, conclusions).
- **Live keynote / storytelling talk (`viewing=live`)**: intentionally leaner on screen with punchy lines or visuals while carrying fuller nuance in the spoken script. Do not force a first-person speech into a dense third-person book report, and do not demand per-slide `"according to <speaker>'s talk"` stamps when the deck *is* the speaker's own talk (credit once on cover/closing or in speaker notes).

Check: entry/unexplained terms, continuity & causal logic, real substance/depth (not paraphrased headings), concrete examples, cognitive load, natural follow-up questions (conditions/evidence/limits), and closing payoff.

## Pass 2 — Source & Evidence Verification
*(When the host supplies a sealed `first-view.json`, Pass 1 is already complete—do not repeat it.)*
Verify all claims, numbers, units, denominators, conditions, symbols, diagram directions, examples (`"example"` / `"e.g."`), quotes, attribution, and scope directly against `request.json` and source files (inspect images for spatial/diagram meaning). Separate source errors from author errors.

## Severity & Boundary Rules
- **`required`**: false/fabricated external fact, unlabelled invented number, missing requested item, unreadable statement, misleading example missing its qualifier, empty broken frame filled with unrelated content, or printed production notes (`"待补"` / `"No entry for this day"`).
- **Not `required`**:
  - Unsupplied user-owned facts (prices, budgets, logos, contact info) filled with consistent, visibly labelled illustrative figures (`示例数字，非真实数据` / `Illustrative figure`).
  - Honest restructuring around known facts when a requested breakdown (e.g. "one page per day") lacks source data, with assumption noted and open question listed for the user.
  - Stylistic wording tweaks or extra scholarly nuance (`suggestion`).
- **First pass vs. re-review**: report all `required` issues on Round 1. On re-review, raise new `required` issues only on changed pages, newly introduced errors, or verified errors proven by newly supplied evidence. No finding quota or numerical taste score.

## Source Meaning During Visual Simplification
Compare directly with source evidence before flagging a simplification `required`. Ensure cleaner diagrams preserve example labels, units, conditions, operation order, actors, and input/output direction.

## Finding Route
Assign one `route` per finding by required action (not reviewer role):
- `content_revision`: facts, sources, or explanation changes;
- `native_repair`: layout, fonts, captions, placement, or native behavior without new research;
- `retain_suggestion`: non-blocking refinement only (never on `required`).

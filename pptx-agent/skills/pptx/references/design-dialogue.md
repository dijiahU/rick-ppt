# The design conversation

A page is finished by looking at it and deciding what it still needs, not by filling a
form or clearing a checklist. The author keeps one continuing design conversation with
the page: intent, a candidate or two, a real render, a page-specific round of questions,
one visible change, and another look. The same conversation carries into the deck pass.

This is a habit of work, not a scoring system. No threshold, count or mandatory field
here decides a page.

## Design craft calibration (think before drawing)

Before submitting `page_plan` for any slide, reject your first generic instinct internally
and push past the merely "clean enough" draft into editorial craft. The three compact
walkthroughs below calibrate the *depth of thinking* expected—never treat them as fixed
templates to copy; invent whatever structure best serves your actual content.

1. **No-photo / data-heavy slide (pushing past "clean enough" to V2 restraint or V3 world anchor)**
   - *Reject V0*: Centered title + 3 equal rounded cards with `01`/`02`/`03` circle badges
     giving 49% and 10% equal visual weight, plus a bottom summary pill burying the `$0.58`
     profit.
   - *Don't stop at V1*: Removing cards and splitting 38/62 (big `$0.58` left, proportional
     bar + table right) is clean, *but* flat symbol/number weight, floating lower-left
     whitespace, a neutral title, and an unannotated bar still read like a routine draft.
   - *V2 editorial craft (formal / executive / academic decks)*: Pair typography by role
     (serif display for headline & decoupled `$` / massive `0.58` / italic `/cup`, sans
     labels, monospace right-aligned ledger decimals); lock a quiet bottom-left basis block
     flush with the ledger's closing rule so middle space breathes; turn the headline into an
     assertion and add a crisp bracket over the dominant 49.4% block + hairline pointer to
     the 10.6% profit slice, tinting *only* the profit row.
   - *V3 world-anchored physical artifact (consumer / brand / explainer talks where tone fits)*:
     Translate the breakdown into the real-world physical carrier of the story—a crisp
     native-vector serrated café receipt on warm paper with inline proportional share bars,
     minimalist barcode, and a tilted `10.6% NET MARGIN` ink stamp. Keep it clean editorial
     vector, never noisy clipart; stop at V2 when the occasion demands formal restraint.

2. **Pure text-only slide (zero photos, zero numbers—pure typographic architecture)**
   - *Reject V0*: 2×2 boxed white cards with circled icons or a centered bullet list.
   - *Upgrade to V2*: Drop every card and icon. Split asymmetrically (~38/62): anchor a giant
     high-contrast display manifesto statement on the left pole with a bottom-locked
     colophon, and set the 3–4 principles on the right as full-width hairline index rows with
     large muted numerals (accenting only rule `01`) and crisp sans titles. Let 5× type scale
     contrast, exact alignment, and deliberate negative space carry the entire slide.

3. **Breaking a stiff 50/50 text-left / image-right slide**
   - *Reject V0*: Three stacked white cards on the left beside a moody photo shrunk inside a
     bordered right-hand frame.
   - *Upgrade to V1*: Bleed the photograph 100% edge-to-edge, place a smooth native linear
     gradient veil (`gradFill`, dark/ground color fading to 0% opacity) over the photo's
     natural quiet/dark side so typography stays razor-sharp while the focal subject shines
     untouched, and compress the three specs into one unboxed horizontal hairline strip.

**Pre-build commitment in `page_plan` (keep short & falsifiable—no essays):** Fill
`average` with the exact cliché you rejected, `form` with the concrete real-world carrier or
editorial form (or `无：` + reason), `visual_idea` with the actual spatial/visual move, and
optional `detail_watch` with the ONE micro-detail (type scale contrast, pole/baseline lock,
gradient legibility, focal bracket, tabular alignment) you will verify on the render.

**Three non-negotiable craft & fidelity red lines:**
1. *Data-fidelity overrides visual metaphor*: Never let a borrowed geometric motif (stepped
   heights, progressive band thicknesses, decorative scales) contradict or invert the actual
   quantitative values on the slide (e.g., never draw a 5-hour short-sleep block taller than
   a recovery block just to imitate a poster's rising steps).
2. *Diagram leader-line & 0-click discipline*: Route anatomical or technical leader lines
   along short, clear paths that NEVER cross unrelated organs, regions, or text; keep marker
   dot styling identical across all callouts on one figure; and keep 0-click initial states
   clean (no orphaned target dots or divider rules visible before their click group enters).
3. *Close earlier async `FIX_NOW` before export*: On the final synchronous checkpoint (and
   before `candidate_save`), verify that every concrete `FIX_NOW` item returned by earlier
   async checkpoints was actually applied and verified on the render.

## The loop

1. **Intent.** Say what this page must make the audience understand, and how it should
   feel. One or two sentences, in your own words.
2. **Candidates.** Describe two or three compositions before building them: where the
   focus sits, how text and image relate, what could go wrong with each. Choose one and
   say why. A left-image/right-panel page and a full-bleed annotated image are different
   answers, not the same answer with a different box.
3. **Build** the chosen page only.
4. **Look.** Open the rendered page. Judge the picture, not the code or the outline. If
   you have not viewed it, the page is not ready to judge.
5. **Ask about this page.** Generate the questions from what is actually on this page and
   in this render. Do not reuse the same list page after page; a question that could be
   asked of any deck is not doing any work. Start from the visible symptoms:
   - Is this area empty because it is breathing, or because the page is unfinished? If it
     is unfinished, what content belongs there, and in what form?
   - Would an ordinary generated deck look exactly like this? Which element gives it
     away, and what would a designer do instead for *this* content?
   - Does the image need to be this size? Full-bleed, cropped detail, inset, or absent?
     Does the crop keep the thing the audience must see?
   - Does the type suit this subject and register? Is the title big enough, is the line
     break deliberate, is the label level distinct from the body?
   - Is this callout/panel/quote too plain? Would a rule, corner mark, leader line, node,
     texture or a different contour make it belong to this deck?
   - Is a pictogram standing in for evidence? Should this be a photograph, a real
     diagram, a table or a native chart?
   - What repeats from the previous page: the same skeleton, the same card row, the same
     title position? What is the content-led reason to change it?
   - Where does the eye actually go first, second, third — and is that the intended order?
6. **Change something visible.** Answer the questions with decisions, then make at least
   one change that serves the content; re-render and compare. If the answer is "keep",
   say what makes it right. Hero pages (cover, the main evidence page, the closing) get a
   second round.
7. **Carry the decision.** Keep what the deck has agreed on (palette roles, type scale,
   marks); let the page's structure follow its content.

## Same language, different pages

A deck shares its material, palette, type, rules and recurring marks. Pages do not share
one skeleton. Vary the structural device with the content: a full-bleed image, a centred
subject with labels around it, two framed panels, an annotation tree, a sequence, a
table, a quiet statement. The variation is the design work; the shared details are what
make the set one deck.

## Detail moves to consider (choose only what the page earns)

- inset detail crops (a magnified corner inside or beside the main image);
- a centred subject with labels and leader lines around it;
- tabbed panels with corner marks and a shared hairline;
- an organic callout shape instead of a rectangle when the voice is informal;
- a small pill, tab or seal carrying one piece of metadata;
- bleed or overlap between image and panel, instead of a gutter;
- a recurring icon system in one badge shape;
- source or caption set as a small, deliberate block rather than a footnote;
- a table with a coloured header band and alternating rows, not a bordered grid;
- paper/stone/textile texture as a ground when the subject calls for it;
- one hand-drawn route, arrow or underline where the content is a path.

A move is not decoration when it carries meaning: a leader line names its object, a
corner mark frames a quotation, an inset shows the detail being discussed.

## Working with the critique

The independent design critique is the second pair of eyes. When it returns, do not
apply instructions mechanically: read each one against the page, decide what it is
really pointing at, and make the change that fits this content. If an instruction would
break the deck's language, keep the language and solve the underlying problem another
way. Record a consequential decision (what was wrong, what changed, what to preserve) so
later pages and a resumed session can see it.

## Stop when

The page answers its intent at a glance, the eye follows the intended order, the details
belong to this deck, and the last change did not introduce a new problem. Stop there;
more rounds without a new observation are churn.

# Art direction

<!-- developed-composition/v1 --> <!-- style-context/v1 --> <!-- deck-surface/v3 --> <!-- background-exclusion/v1 -->
<!-- concrete-reference-transfer/v1 --> <!-- visible-explanation/v1 --> <!-- visual-presence/v2 --> <!-- visual-coverage/v1 --> <!-- image-first/v1 -->
<!-- audience-first-reference/v1 -->

Read once before the first page. You own the whole visual sequence: direction,
pages, render checks and repairs. For a small scoped edit keep the existing visual
language and use only what the edit needs.

## First principle: design is for getting the message across

Every visual decision serves one goal: the audience takes in the message quickly and
correctly. Beauty, variety and finish matter because they help attention and
understanding, never for their own sake. A page that looks impressive but makes the
audience search, guess or read everything at once has failed. When rules conflict,
choose what the audience will grasp faster.

Work each page out like a designer before building it. For the cover, every key page
and the closing page, submit this **page design sheet** with `pptx_page_design_context`
using `action=page_plan` (saved on acceptance). Give one short decision per item,
then build from it:

1. **Takeaway.** The one sentence this audience should leave with; it becomes the
   headline (the point, not the topic: "注册转化率升至 4.6%", not "注册数据").
2. **Relationship.** What the content is: who/what (portrait, object), how much (one
   number or a chart), where (map), when (timeline), how (flow), why (cause, comparison).
3. **Steps.** How many things the audience must take in, in order, and where each gets
   its moment: its own page if the count allows, otherwise its own click. One thing
   holds the main position at a time; the page can still carry several.
4. **Hero.** The single element that carries the takeaway and its share of the page
   (e.g. "+23, about 40% of the height"). Everything else is visibly secondary.
5. **Reading order.** ① ② ③: what the eye should meet first, second, third. Size,
   contrast, position and click order must agree.
6. **Cut.** Decoration, repetition and filler you removed. Cut never removes
   substance: every content page still gives the audience something they did not
   know (a date, a number, a quote, a name, a mechanism, a consequence) on the page
   itself, not only in the speaker's words.
7. **Visual idea.** The one move that makes this page specific to this content and
   memorable, e.g. "+23 is the only figure going against the trend", "one entrance
   followed through all four stages". If the idea would fit any deck, it is not one.
8. **Rejected.** One option you considered and why it reads worse for this audience.

Every page, key or ordinary, also answers three questions before any layout:

- **Anchor.** What real thing is this page anchored to? Real numbers or clearly
  labelled example data ("示例：一袋 180 元、1000 克、单杯 18 克"), an actual quote, a
  named person, a specific scene. Pages that only name concepts ("袋价 ÷ 净重 × 用粉",
  "三项原则", "沟通流程") are where the generated look comes from: with nothing concrete
  the only possible form is a generic container (cards, tables, blanks, tinted boxes).
- **Form.** Where does this content live in the real world, and can the page borrow
  that form? A cost lives on a receipt, a bean on its bag label, a first-week plan on
  a desk calendar, a leave request in a chat message, a rule in the handbook page,
  a decision in meeting minutes, a route on a ticket. Borrow the form's structure
  (its rows, stub, stamp, margin, perforation), drawn natively; do not fake screenshots
  or invent brands. Write "无：" with a reason when nothing fits.
- **Average.** Name the most common way this content would be laid out ("标题加三张
  等宽卡片", "标题加灰色副标题再加表格", "两行公式加填空线") and do not build that. If the
  page you were about to build is the average, go back to the anchor and the form.

These are `anchor`, `form` and `average` in the page plan. Text-only pages open
action=craft move 6 (real-world anchor) first.

**Anchor adds; it never replaces.** Keep the pictures, the hero and the composition the
page would otherwise have, and add the concrete numbers, examples or quote on top. A
photo of the real cup, bean or scene is itself an anchor: do not swap it for text.
`average` names a layout skeleton to avoid (equal cards, a grey-subtitle-plus-table
opener, blanks); it is never a reason to drop a picture that carries the page.

**A borrowed form must be visible.** If `form` names an object, the page must show at
least two of its traits so a viewer recognises it without being told: a receipt is a
narrow slip with dashed section rules and label-left / amount-right lines; a bag label
has a die-cut edge, a stamp and printed fields; a desk calendar has a grid and big
date numerals; a ticket has a stub and perforation; minutes have a header block and
numbered decisions. A tinted rectangle is not a form.

**Colour at real strength; refined elevation over clumsy grey boxes.** When a page needs contrast (the exception,
the result, the one number, the category that matters), use a colour at clearly visible
strength: a true red, crimson, cobalt, emerald, or luminous amber taken from the subject or the brand, not a
muddy greyed version of it. Low-saturation dirty beige (`#F3EFE8`), muddy moss/olive green, dusty teal, and
slate-grey as the whole palette is an unmistakable generated look. Equally, do NOT over-correct into bare
flat white voids with only 0.5pt hairline lists: reject *repetitive clumsy grey-bordered cards*, NOT *refined
modern visual depth*! Pure-white (`#FFFFFF`) elevated panels with whisper-soft ambient drop shadows (`shadow`),
frosted translucent dark/light layers (`fill_opacity` + crisp subtle rim stroke), seamless multi-stop `gradFill`
photo melts, bespoke editorial still-life photography, semantic pill badges (`roundRect` `corner_radius=0.5`),
and dashed threshold/guide lines (`dash`) create studio-grade depth without looking like cheap templates. Cream
or beige panels remain refused at save; clumsy tinted grey text cards in a muted palette are warned.

**No blank fill-in lines in a presented deck.** Empty underlines, "____" and empty
form fields read as unfinished on a screen. When the content is a form or a
calculation, show it filled with labelled example data; leave blanks only when the
user asked for a worksheet or handout to print.

Ordinary pages need items 1, 2 and 5, the device they use from the quiet system, the
anchor, form and average, and the reference they looked at (a library page id or
craft-N) with `borrow_kind` and a named borrowed decision.

**Every page is also a poster.** At least for the cover, key, section and closing pages,
name the page's one move in `poster_move`: the single decision a viewer could point to (a
full-bleed picture meeting a shaped seam, one word at half-page height). The deck stays a
deck — order, rhythm, one visual grammar — while each page is designed rather than filled
by a layout. See [borrowing](borrowing.md) for placed versus made.

**Measure references with your eyes before writing coordinates (no rigid rules).** Text
advice alone rarely breaks default equal-weight tables OR bare hairline lists. Before coding a key, comparison,
or data page that draws on a visual reference, inspect the reference image directly and
note five perceptual dimensions: (1) where the eye lands in 0.5 seconds and how decisively
that focal hero dominates secondary items (e.g. 3-light vs 1-dominant); (2) how atmospheric light,
tonal depth, or surface elevation (`shadow`, `fill_opacity`, `gradFill`) prevents the slide from feeling
barren or flat white while staying cohesive with the deck's real visual world; (3) what rich visual carrier
anchors each idea (bespoke studio photography/still-life, real data graphics, paired contrast curves, or
layered diagrams—NEVER leaving 150-char text walls OR tiny 1px outline icons masquerading as main visuals);
(4) how tactile micro-details (semantic pills, dashed thresholds, fine ticks, directional guides) elevate finish
without cluttering; and (5) crisp substantive on-screen copy (~70–115 chars with long details in speaker notes)
with zero clerical top/bottom full-width header/footer shells. After rendering, compare your render directly
against the reference and deck world and close the sharpest visual gap.

**Density follows the audience and the viewing mode.** A lesson, an explainer, an
art or history introduction, a study report or a deck read on a laptop explains on the
page: beside the hero, two to four labelled points, a caption that teaches, a data
note, a short quote with its source line. A page of only a headline and one picture
is right for a cover, a section opener or a deliberate pause, not for every page.

**Secondary text is typeset, not dropped in.** Captions, labels, object details and
side notes form a designed block: two or three levels of size, weight or colour; a
shared left edge aligned to the picture or grid; related lines grouped and set apart
from the next group by space or a rule; consistent line lengths. Several paragraphs in
one default size stacked beside a picture are a bare page.

**One picture, one job.** Show the same full image at most twice in a deck (for
example opening and closing); other pages use different crops, details, comparison
works or diagrams, so every page shows the audience something new.

**Quiet pages: how a simple page still looks designed.** Simple, restrained or
minimal never means one flat white field with small text. Strong minimalist decks
solve every text-only page with the same few moves; decide them once in
`deck-style.json` "quiet_system" and apply one or more on every quiet page:
1. *A second surface.* The page is never one field: a colour band or dark column
   taking a quarter to a third of the width, a white card laid on a tinted or textured
   ground, a soft grey block under the text group, a toned photograph or paper texture
   as the ground. Light and dark pages alternate through the deck.
2. *Type as image.* One display element at 40–60% of the page height: a section
   numeral, a single character, a key number or a four-word line, often cropped by the
   page edge or set in a pale tint behind the text. Everything else is small, so the
   contrast does the work.
3. *A recurring mark.* One small sign that belongs to this deck (a small circle, a short
   thick rule, a coloured dot, a stamp from the subject) always in the same places:
   header, page number, section label, beside the key word.
4. *A strong grid.* An asymmetric grid with a wide margin; the text group hangs from one
   strong edge; rules, labels and numbers align to it; vertical or rotated labels can
   add texture at the edge.
5. *Few weights, exact.* Two or three sizes and weights, generous leading, consistent
   rule weights; a quiet page is judged on precision.
Solve a quiet page like this: name its point; choose which of the five moves carries
it (usually type as image or a second surface); place the text group on the grid
against that move; add the mark; check that the page is calm yet clearly designed.

**Finishing details on every page.** The quiet system is not only for text pages:
its mark, grid and small details run through every page, picture pages included, so
the deck reads as finished and as one family. Give each page two or three of them,
in the same places every time:
- a header line: a small section label (Chinese name plus a small English or pinyin
  line, or a part number) with the deck's mark beside it;
- a page meta system: page number with a short rule or the mark, the deck title or
  part name at the opposite edge;
- numbering: 01 / 02 or 壹 / 贰 with a thin rule running from it;
- a thin rule or short thick bar grouping the text block, in one weight deck-wide;
- a small vertical label or rotated line at one edge;
- an offset block behind a picture (a grey or colour rectangle shifted from it), or a
  thin frame;
- a caption system: small label, date or source line in one style under every picture.
Details are small, quiet and identical across pages; a detail used once is decoration,
a detail repeated in the same place is structure.

**Speaker notes hold only the spoken script**: full sentences the presenter says for
this page and for each click, in the deck's language. Nothing else goes there: no
sources, credits, URLs, design references, reading orders, click plans or reminders
(credits belong in on-page captions or a references page; design records in
decision-plan.json and page-plans.json). Write the script as you build each page; if
you cannot write what to say, the page is not thought through.

Worked examples of the whole sheet, with
the plain version each replaced, are in [worked-examples.md](worked-examples.md):
read them once before page 1.

After the render, check from the audience's seat: glance for three seconds. Can you
say the takeaway? Did the eye follow ① ② ③? If not, the page is not done. Organise
with alignment (one grid, shared edges), contrast (clear primary and secondary,
nothing equal by default), repetition (one system across the deck) and proximity
(related items closer to each other than to anything else; a label touches what it
names; a unit sits on its number's baseline, never over it). A page that keeps three
or more competing elements (a photo, a portrait, a paragraph, a chart) at similar
weight must be split: across pages when the count allows, or into clicks where only
one element holds the main position at each step.

## Deck direction (before page 1)

1. **Name the occasion and its audience, then submit the deck plan.** Who is watching,
   in what setting, and what should they feel and expect to see? A wedding opening is
   for relatives and friends who want to see the couple and feel joy; a club recruitment
   is for new students who want to see people having fun; a weekly report is for a
   manager who wants the exceptions fast. Submit it with `pptx_page_design_context`
   `action=deck_plan` before any page plan; every page's hero and idea serve it.
   Explicit user choices and protected template elements come first.
2. **Look before choosing**: two or three strong examples of this occasion (a real
   wedding opening, a club recruitment poster, a launch keynote) for what its audience
   expects, and two or three works of craft in the same mood (see content.md).
   Register the useful ones as references.
3. **Pick the register** and start from its defaults:

| Register | Typical genres | Defaults |
| --- | --- | --- |
| restrained | weekly and work reports, academic talks, technical reviews | White ground, dark text, one primary plus one accent, clear charts and real pictures |
| standard | lessons, proposals, project reviews, public talks, explainers, training | Light ground with full-colour covers and section pages; colour, pictures and diagrams carry the pages; richer layering than a report |
| expressive | product launches, pitches, brand decks, exhibitions | Brand or subject colour used boldly; full-bleed photography; dark grounds allowed; covers and key pages composed like posters |
| celebratory | weddings, birthdays, annual parties, recruitment, ceremonies, festivals, team events | People at the centre (photos, or clear frames for them, or illustrated people); warm saturated colour the occasion expects (red and gold for a Chinese wedding, bright colour for students); big pictures, layered composition, lively type and decoration with meaning; nothing cold, sparse or office-like |

   Restrained is for reading fast, not a safe default: lessons, events and personal
   stories need richer, more layered pages. Reserve peaks for the messages that need
   emphasis; routine pages may reuse layouts.
4. **Write `deck-style.json`** in the task root (format in scripts/deck_style.py):
   register, named colours (background, text, muted, primary, accent, and positive or
   negative when needed), type sizes, margin, reusable layouts, references and page
   rhythm (peak, working or rest). Check rhythm in the rendered sequence. Use `@primary`, `@text` and so on for new designs in native batches
   and edits. Include retained template colours in the palette used by page checks.
   Record the choice and its reason in `design_direction`.
5. **Reuse graphic devices with a clear job**, such as an accent mark for exceptions or a rule grouping related items. Type is your choice (references/fonts.md): pick faces
   for the language and the register; Japanese text takes a Japanese face; a requested
   hand-drawn, pixel or editorial style can carry into the display face. When nothing
   argues otherwise the default is SimSun for Chinese reading text, DengXian (等线) light,
   regular and bold for headings and figures, Arial for Latin numerals and labels. Set a type scale of
   three or four steps in deck-style.json "type" and keep to it: a projected page needs
   body text of 18 pt or more and labels of 14 pt or more, and a middle step between a
   giant figure and the small text so the page does not jump from 200 pt to 14 pt;
   units and qualifiers are sized and spaced with their number. If used, record the devices and their jobs in deck-style.json "devices".
6. Avoid both failures. The generic AI look: dark navy, dark green or charcoal full-page
   surfaces on a report; a kicker over every title; tinted cards around everything;
   many shades of one colour; ornament with no job; a greyed palette (sage, dusty teal,
   slate blue, cream) used everywhere so nothing has contrast; and the quiet AI look, a warm-white
   page with one object, a thin rule and a lot of empty space, used whatever the
   occasion. The bare page: every element boxed inside the margins from the top left,
   no device, text set flat in one size; tidy, but not designed. Complexity is a skill
   to use: layered pictures, several sizes of type, decoration that carries the
   occasion, a dense but ordered page are often what the audience expects.
7. Test the style on the first real body page. If it does not work, change the file
   now, before it spreads.

## Every page

For a [template base page](content.md), fill the existing slots and check the render
in step 5. Keep the source arrangement and type hierarchy as required by the brief.
Use the composition comparison below when developing a new page or redesigning
within authorized scope.

1. **Message and main visual.** What should the audience see, understand or compare
   here? When the story is about people (a couple, a team, a club, a customer), the
   people are the subject: use supplied photos, a clearly marked frame "替换为你们的照片"
   sized for one, or illustrated people labelled illustrative; never let an object
   metaphor stand in for them. Choose what carries it and make it big:
   - real places, objects, artworks, documents, products, interfaces: authentic
     images (supplied files, `pptx_open_images`, `image_query`) with native labels;
   - For illustrative scenes, concepts, people or mood, generate when useful and label the image illustrative. For a generated full-bleed plate reserve clear title space, crop to the deck aspect ratio and set text natively. A
     generated full-page mock-up can find a key page's direction; rebuild it as plate
     plus native text. Objects in a set are generated one by one in one style;
   - processes, structures, comparisons: native diagrams showing the real objects and
     the change, not boxes of paragraphs joined by arrows;
   - data: native charts with direct labels and honest scales;
   - words as the subject (a quote, a decision): typography with strong scale contrast;
   - mood, an option in any genre rather than a default: atmosphere or texture
     photography (licensed, or generated and labelled illustrative) for a cover, a
     section opener or a picture-and-text split, when the deck's direction calls for it;
     many decks are better served by graphic devices, data and real subjects alone.
     Choose its feeling for the occasion (a report: morning light, a workspace; a
     wedding: the couple, warmth, celebration; a recruitment: people together) and let
     it keep its own light and colour. Choose picture and layout together: its horizon, diagonal or empty
     area decides where the words go. Take the palette from it (pptx_study_reference
     suggested): a light clean ground of its family, never its dominant mid-tone; a deep
     anchor for type; at most one small accent; distinct lightness steps between ground,
     picture and type;
   - small signposts: one icon set from `pptx_icons`.
2. **Reference.** Name the visual job, then look before designing — and look before you
   decide a layout. Search first by subject and feeling, never by layout words; open the
   actual images, then work the borrowing as [borrowing](borrowing.md) describes. A page can be worth
   borrowing without sharing its structure. Decide what kind of thing you are taking:
   `structure` (where things sit), `visual_grammar` (scale, density, colour or lightness
   relationships), `treatment` (how a picture is misted, faded, cropped, overlaid),
   `motif` (a path, a repeat, an isolated dot, a frame, empty space), `mood` (quiet,
   theatrical, cold, warm) or `idea` (the organizing thought, which can transfer to
   unrelated content). Within the brief's reference scope:
   - action=inspire takes what the page must do ("一个关键数字加两条说明", "图文叠压 标题跨图",
     "雾化边缘", "对角线分区", "秩序里的一个孤点") and returns both layout fits and pages worth
     borrowing for treatment or idea. Its best pages come from any genre, so a fashion or
     exhibition page may hold the right composition for a report, and a photograph or painting
     may contribute one treatment even though nothing on it matches this page.
   - For a quiet or text-only page, and whenever you revise a plain page, also open
     action=craft (second surface, type as image, recurring mark, strong grid, exact
     weights) and choose the move to use. Each board pairs a weak page GPT actually made
     (left) with the same content redone (right): find the left page that looks like
     yours and do what the right page added. Choose by what this page lacks (no hero:
     type as image; no zones: second surface; mixed levels: exact weights), not the same
     move for every page. For the cover, key pages and closing page go further when the
     library has nothing that fits: painting, film stills, photography, posters and
     editorial design; Pinterest (English and Chinese, save_images) and image_query.
   Record the page id or craft-N as the page plan's reference, pick it with `action=pick`,
   and study it with pptx_study_reference (its mass study is the composition under the
   content). Say in your own words where the eye lands first and goes next, how the big
   shapes balance or pull, what is grouped, what is empty and why it works. If the
   structure is hard to name, rebuild it in grey blocks.
   **Work the borrowing as a relation, not a copy** ([borrowing](borrowing.md)): name the
   decision, strip it to a principle with no subject, assign the roles on your page, and try
   it at near, middle and far distance before choosing. On the cover and the pages that carry
   the argument, get the three distances from the advisor (`design_study` `migrate`: decision,
   principle, near/middle/far) and write the chosen principle into the page task, so the
   borrowing can be checked against the render. Copying stops at "this looks like the
   source"; borrowing carries a principle across a gap so the page becomes yours. A worked
   example: "what is not looked at is still a loss" → render absence as a gap in a line that
   should have continued → your page keeps one continuous line and leaves a measured gap
   where the lost thing would be.
   In the reference register record
   `borrow_kind`, `borrowed` (e.g. "右侧照片左缘用白渐变洗淡，只留一条清晰通道") and each
   application's `action` (where it lands on this page, with a size, crop, spacing or
   weight where possible). A page may contribute a treatment or an idea while matching
   none of the layout; do not force its structure. Take at most two or three decisions
   from one work. A borrowing that cannot be pointed to in the render is not a borrowing.
   **Take the work's most distinctive decision.** Before you register a work, say what
   it does that an average version of the same thing would not: the hand-lettered type
   wrapped round the loaf, the confections scattered across a scroll of vertical
   writing, the one pale field with a deer far off. Borrow that, adapted to this page.
   "Separate text from picture", "a large photo beside a narrow column" or "align the
   labels" describe every template; if that is all you found, you have not looked yet:
   look again or choose another work. Check the result side by side with the source
   (pptx_study_reference compare) and ask whether the distinctive decision survived.
   **Look beyond the template library.** The library holds commercial PPT templates:
   useful for structure, weak as a standard of craft. For the cover and the key pages,
   find at least one actual work outside it on your own — for the subject or the
   feeling: an exhibition identity, poster, book or magazine spread, photo essay, film
   still, painting, a shop's or brand's real printed matter (web search, Pinterest,
   image_query, museum and design sites). A user's attached example counts as one
   reference, not as the search.
   Consider distinct solutions where
   useful: one work may organize comparable information and another show an
   object, action or detail. Use an actual inspected feature for each role.
   Combine them only when their roles help the same reading path and can coexist
   at reading size. A direct composition, one partial borrowing or a whole-page
   treatment can each suffice. Register each applied work, creator, source and
   concrete adaptation once.
3. **Distance.** Ask the advisor (`migrate`) for the decision, the principle and
   near / middle / far versions of this page, then take one. Rule out anything that is
   not readable at the viewing distance; among the readable versions prefer the farthest
   one, not the safest — a page a generic deck would also produce has not used the
   borrowing. Check the chosen version can be built with actual available assets.
   Ordinary pages can reuse a working relationship and graphic voice.
4. **Build.** Decide each element's size, position, crop and colour. Size follows
   the takeaway. Label hypotheses and keep supporting details secondary. Hold the craft in every register: decisive scale contrast, one alignment
   grid, labels attached to what they name, qualifiers and units kept, careful
   tracking, leading, line length and Chinese punctuation. For a key picture, decide
   the observable detail and request or acquire a viewpoint that shows it. Before
   building around it, use `pptx_study_reference` with `asset_check`, or inspect the
   actual file at the intended crop and size. Point to the detail in the pixels. An
   ambiguous detail calls for a different view, crop, asset or native explanation.
   Confirm the picture and its label together on the first actual render. Plan click reveals
   for multi-step content: entry state, each click group, complete final view.
   Covers, section openers and closing pages, and every page of an expressive or
   celebratory deck, go further: type as image, full-bleed plates, layered pictures,
   bold scale and colour.
5. **Look.** Render. For the cover, key pages and closing page use fresh_eyes
   (blurred, stamp-sized, mirrored: can you point to one focal point?) and compare with
   the reference. Check base pages against their source, including ordinary pages.
   A passing first render can stand. Build each new page in one batch and render;
   fix the biggest problem with batched edits and render once more:
   two renders settle an ordinary page, key pages may take a third. If the intended
   structure is missing (a title too light to hold its side, a split focus, an empty
   field that filled up), fix the biggest problem first and render again. When a newly
   composed key page reads flat, empty or generic in fresh_eyes, return to step 2 with
   a different structural query (inspire, a template page with that arrangement, a picture).
   Sketch again and rebuild the page at most once. Snapshot
   before a big recomposition and revert if it gets worse. Every few pages view the
   rendered sequence and check the planned rhythm.

### Worked choices from Rick's side-by-side review

- **A meeting must locate a bottleneck.** Rick preferred the direct page, which
  kept the duration comparison together and the next action easy to scan. A
  borrowed equal-column arrangement made the bottleneck salient at the cost of a
  common scale. Borrow emphasis selectively when the shared scale already works.
- **A new employee must see how an operation happens.** Rick preferred the
  reference-informed page with the path of the action visible in one image. In
  the hand-pour example, the adapted picture shows the spout, stream and point of
  contact. The top-down photo shows bubbles well, and a side view or section can
  show the rise in height. Use these choices when the viewing task calls for them
  and check where the instructions and numbers fit around the picture.

Native tools: edit_objects adds rotate, vertical, tracking, leading, opacity, gradient
(scrim over a picture), shape (a picture cut to an ellipse or diagonal) and crop.
Connectors in flow diagrams run in aligned horizontal and vertical routes with
consistent strokes; use named native groups for composite objects.

Every new deck needs real pictures on its important pages, not one token image: in a
five-page lesson expect several pages built around an actual artefact, place, map or
scene. Acquire files early so pages are composed around them; embedded assets need
local files and provenance (research-and-assets.md).

## Truth and editability

Never fake real screenshots, photos, results, quotes or data; generated images are
illustrative. Keep text, diagrams, charts and formulas native and editable; raster
images are for real pictures, not whole-slide text.

## Repairs

Fix the region the reviewer identified while keeping successful neighbours, facts and
animation. A content fix changes words, not design: keep the page's hero, picture,
scale and layout, and fit the new wording into them (a cover keeps its large title and
whole picture; a longer message goes into the subtitle, not the title). Render the
page and compare it with the previous version; if the page lost its hero or picture,
restore them. For weak structure, choose a better-fitting source page for a template base
page. For a plain or thin page, open action=craft and add the missing
second surface, display type, mark or finishing details before anything else. For a newly composed page, return to step 2 and search, read and rebuild. Fix
layout details locally. Note which suggestions you applied or kept and why. Never
claim an unapplied change.

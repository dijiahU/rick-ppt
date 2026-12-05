# Visual References & Assets

Respect supplied-only/offline scope; never put private attachments or credentials into public queries.

## Design References
Inspect actual finished work matching **this topic's genre, mood, and visual problem** (posters, publications, data stories, scientific figures, photography, films, strong genre decks). Open actual pixels—a title is not inspection. Record applied works once in `decision-plan.json` (`workflow-branches.md`). Inspiration references need not be embedded; embedding requires proper rights.

## Asset Routing

| Need | Preferred Route |
| :--- | :--- |
| Real place, artefact, artwork, map, specimen, historical figure, or everyday documentary scene/person | **Real photo first**: `pptx_open_images` (`openverse`, `wikimedia`, `met`, `artic` — short 2–3 word queries) or built-in `image_query`. Check licence on source page; import via `web-media-proxy.py`. Browser screenshots are references, not slide assets. |
| Conceptual visual, original editorial illustration (ink, watercolour, collage), texture, or bespoke mood plate with no fitting real photo | Built-in image generation (`imagegen-skill.md`). Match lighting, warmth, and cultural setting to *this* topic (never copy-paste one rigid style prefix across slides). |
| Small semantic signposts (categories, steps, roles) | `pptx_icons` (one consistent vector set; never assemble pictograms from primitive shapes). |
| Exact processes, comparisons, quantitative data | Native editable diagrams and data-bound charts (`charts.md`). |

<hard_boundaries>
- **Authentic evidence only**: never generate historical/documentary reconstructions, real app screens, case photos, or research results.
- **Never generate user-owned subjects** as if real (their product, shop, staff, premises, events). Use supplied photos, or a clearly framed placeholder captioned with the shot needed (`替换为实拍：…`) and list it in the completion summary.
- **Honest disclosure**: disclose generated images cleanly—in speaker notes or a closing colophon for pure mood plates; in a discreet on-slide caption whenever an illustration could otherwise be mistaken for real evidence.
- **Rights & integrity**: record creator, source page, URL, and licence in `source-notes.md`. Never strip watermarks or bypass access controls.
</hard_boundaries>

## Making Generated Visuals Convincing
- Prompt realistic scenes like candid documentary frames (available natural light, ordinary details, realistic imperfections)—avoid buzzwords (`cinematic`, `golden hour`, `stock`, `editorial architecture`) that trigger glossy AI sameness.
- Prefer hands, objects, or openly illustrative styles when AI-generated faces feel stiff.
- Verify every prominent photo-style generation at placement scale via `pptx_study_reference` `asset_check(realism=true)`. On `some_tells` or `obviously_generated`, replace with a real photo, regenerate, or switch to an openly illustrative medium.
- Inspect every embedded image at intended crop/size to verify the target detail is legible before moving on.

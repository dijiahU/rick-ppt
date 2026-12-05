---
name: rick-pptx
description: Research, design, create and edit standalone editable PowerPoint with content-led composition, inspected images and art references, native click reveals, actual rendering and independent reviews. Use for PPTX creation, redesign and scoped edits; preserve supplied templates and scope.
---

# Rick PPTX

For new presentations and substantive redesigns on a configured DSH backend,
use the packaged [full workflow](references/full-workflow.md) by default. Loading
this file alone does not start that engine. Run portable_workflow.py with the
explicitly selected provider/model configuration; then inspect its status and
host execution receipt. It handles planning/design handoff, material preparation,
native authoring, independent reviews, bounded repairs, recovery and traces.
Use core helpers directly for scoped edits or explicitly requested manual work.
Report that route accurately; do not describe it as a full managed run.

Use the actual selected account/model and available services. Do not infer API
access from a desktop subscription or silently switch harness, model or account.
If the selected harness has no complete adapter, or required prerequisites are
missing, report the specific gap and preserve work; do not silently downgrade a
requested complete run. Another harness invoking --backend dsh still uses DSH.

Any agent with shell, image viewing and a second fresh context can run this skill on macOS, Windows or Linux; read [Any agent, any OS](references/any-host.md) for setup and tool mapping. In Claude Code, read [Claude Code route](references/claude-code.md) first. The
session itself is the continuing author using the core helpers; it maps host
image viewing, search, independent reviewers and fonts to Claude Code tools.
State that route in the delivery report; it is not the managed DSH engine run.

Resolve SKILL_ROOT from this file. Use scripts/pptx.py with Python 3.11+, lxml,
Pillow, jsonschema and fonttools in a separate task folder outside the skill.
First run `python SKILL_ROOT/scripts/doctor.py`; read
[Environment and commands](references/environment.md) when needed. Rendering needs
LibreOffice and Poppler; recipients need only the PPTX. Do not silently install
dependencies. This skill does not provide model keys or website queues. The full
workflow creates reviewer contexts through its selected harness; search and
generation use actual configured host services. Never package credentials.
Save request.json with mode (create/edit) and agreed language.
Without a host, create them with `tool_prepare.py --task-root TASK_DIR --workspace PARTS_DIR`.
Use the task's tool-quickstart.md or manifest discovery index to open only needed
scenario groups with tool_prepare.py --group GROUP_ID; keep full tool details out
of the initial context. See [Tool discovery](references/workflow-branches.md).

## Delivery boundaries

Deliver one standalone PPTX with editable essential text, analytical diagrams,
charts and native animation. Use direct OOXML and embedded assets. Preserve original
files and authorized edit scope. Content Add-ins, browser scenes, runnable code
labs, local servers, macros and external media dependencies are outside this workflow.

Preserve source facts, units, symbols, conditions and operation order. Distinguish
reported results, interpretation and illustrative examples. Real interfaces,
historical/documentary subjects and case evidence require authentic sources.
[Research and assets](references/content.md) covers acquisition and evidence.

New decks must include useful pictures, concrete native illustrations/schematics,
or permitted sourced/generated imagery. Statistical charts/tables and trees of
text labels do not satisfy this pictorial requirement. See [Art direction](references/art-direction.md)
for what qualifies; preserve faithful/scoped work and explicit text-only requests.

Default new English/Latin to Times New Roman and Chinese to SimSun (宋体), using
genuine font metrics and explicit runs/themes. This includes text recreated from an
image without a specified source typeface; a rounded or handwritten appearance is
not permission to choose a decorative font. Preserve explicit user font choices
and actual supplied template typefaces. Functional exceptions need actual
family/weight/glyph-coverage evidence plus recipient availability or verified
editable embedding. Read [fonts and Windows/WPS compatibility](references/fonts.md) when choosing or repairing
text/connectors. Mac/static previews do not certify Windows WPS playback.

## Roles and continuity

One continuing author can own research, examples, narrative, design and native
implementation in the same conversation; research and authoring remain ordered
checkpoints. Follow the host's pinned context mode. New local Codex tasks retain
that conversation; independent content and visual reviews use separate contexts.
Batch independent search queries and overlap permitted downloads without splitting
the author’s judgment. Use model-backed helpers only when the host advertises them.
Legacy/API/DSH split routes retain the actual outline, source notes, inspected
material and protected scope as their handoff. Preserve one canonical native
workspace and page order; do not invent an independent collaborator.

## Research and plan

Read [Content](references/content.md). Establish purpose, audience, viewing mode,
language and source scope. Inspect supplied material. For topic research, discover
broadly before narrowing, deepen useful cases and verify selected claims. Targeted
fact checking and design exploration are independent: a specified paper or a supplied
template does not by itself prohibit relevant visual research. Honor actual
supplied-only/offline limits and small editing scopes.

Write source-notes.md for evidence, qualifications and useful reference observations.
During planning, turn the request into page-specific design intentions using the
existing handoffs: audience outcome, main subject/evidence, the relationship to make
visible, a chosen working expression and its visible completion condition. Resolve
these before native authoring; follow content.md / page-design.md. Separate user
requirements and facts from revisable proposals, and preserve scoped edit boundaries.
Write outline.json with title, purpose and ordered slides (stable id, title,
substantive summary). Include the content and a short reader-facing account of its
proposed expression in each designed page's summary. Plan the main visual decision
now; the continuing designer refines composition and wording against actual material
and renders. A provisional plan is a concrete starting point, not a final layout.
Hand over traceable source locations, useful examples and necessary qualifications,
not final equal-length paragraphs or fixed coordinates. The designer may refine
expression and request focused missing evidence while preserving factual meaning.
For material-rich pages, [page evidence](references/art-direction.md) provides optional
indexed pointers within the same notes and a current-page lookup tool. Simple
pages and scoped edits retain their existing lightweight handoff.
Use the requested language for public copy and notes; preserve proper names/code.
Publish the outline through the host when available and synchronize revisions.

The compact v4 decision-plan.json records the existing create/edit entry, viewing,
factual research route, actual template elements to protect, a short design direction,
page behavior/assets and any applied references. [Delivery decisions](references/workflow-branches.md)
defines the exact format. Visual forms and compositions are author choices, without
mandatory design categories or eligibility combinations. Run scripts/workflow_decisions.py --stage planning --mode create (or edit)
from the task folder. Preserve historically admitted records on recovery.

## Design and author

Use [Shared aesthetic judgment](references/design-completion.md#shared-aesthetic-judgment)
from planning through rendered refinement: task authenticity, visible relationships
and accomplished craft must work together. Review feedback identifies gaps and
visible improvement targets; the continuing author owns the composition.

The continuing designer reads [Art direction](references/art-direction.md) once
at design entry and applies it while authoring to develop focus, scale, spatial
relationships, typography, imagery and rhythm without a fixed page taxonomy.

Establish one short, provisional deck-wide visual agreement in the existing
design_direction and source notes, then resolve the current page's composition
and wording. Test the direction on the first substantive page exercising it in
normal presentation order. If the actual material or render defeats the idea,
recompose before propagating it. Preserve facts, scope and effective semantic
encoding; an early layout choice is revisable, not a delivery constraint.
Let the audience inspect useful subjects, mechanisms, changes and comparisons.
Build the main visual relationship before supporting details; use actual renders
to refine expression as well as technical fit. Retain coherent semantic encoding
while allowing content-led changes in proportion, density and image/type relations.

For new decks or substantive redesigns with creative latitude, actively explore
whether relevant art/design/scientific illustration can strengthen the direction.
Inspect the actual work and transfer useful visual relationships into current pages.
A template protects its required elements; it does not supply every body-page design.
Use the reference procedure in Research and assets; no artist list, reference quota
or separate inspiration stage. Record only actually inspected/applied work.
For relevant poster, editorial, identity or image/type references, consider
[Pinterest](references/content.md) alongside original portfolios. Use the
current host's search/browser and image channels; links alone are not inspection.

Start from the supplied template/source when required, otherwise assets/blank.pptx.
Use one continuing designer/native author and make pages in presentation order. Helpers may prepare
independent later-page evidence/assets through the host's PREFETCH.md when available; inspect and
choose their results. Work with actual assets, not assumed future files.

Use [native composable primitives](references/native-batch.md) whenever existing helpers cleanly express the design (font measurements, shapes, paths, image crops/layers, connectors, editable tables and charts), and drop to `op: "xml"` or direct [OOXML](references/ooxml.md) editing whenever a design exceeds helper parameters—never downgrade aesthetics to fit a helper.
For supplied-image recreation, see [OOXML & recreation](references/ooxml.md)
for source-pixel coordinates, editable paths and hash-bound local comparisons.

New presentations require meaningful native click reveals. Plan entry context,
semantic click groups, persistent orientation and a complete readable final view.
Static covers and single-message pages are allowed; an entirely static deck or
cosmetic title entrance does not satisfy this requirement. Read
[Animations](references/native-batch.md); preserve faithful-source/scoped-edit behavior.

Develop each page through a build-render-view-revise loop. Render once its main
composition, real material and key wording can be judged, before polishing minor
decoration. View the exact preview through the image channel at normal reading
scale and inspect uncertain detail at full size. Use the existing page-design host
context with page_id and workspace after rendering when supported; otherwise open
the returned image with the available viewer. Paths and render success are not viewing.
Use the rendered page to choose the most useful feasible design improvement.
Locate the affected region and decide local repair or substantial recomposition
within scope; implement it while authoring, then render/view the result before
proceeding. Final optional repair does not replace developing the page. Keep earlier
renders and snapshot before substantial recomposition; revert a regression when
appropriate. Within creative scope, retain a first result when supported meaning,
the intended visual task and audience-appropriate composition/craft are resolved
at reading scale. Validity/readability alone is insufficient. Address consequential
visual gaps within existing time/repair bounds; keep the best verified version at
the limit and report remaining design limits. No forced edit, revision quota or
new approval stage. Preserve faithful/scoped work.
At section boundaries compare saved unchanged previews for sequence coherence.
The page-design helper can optionally bind consequential author observations to
render bytes in existing notes; these records grant no independent review pass.

Register each applied outside work once with its inspected evidence and page actions.
Before saving a complete candidate, use design_references.py --workspace PARTS_DIR
to write page reference associations/slide notes; preserve existing notes.
Speaker notes add useful presenter cues, explanation or citations; a full prose
transcript is needed only when the task calls for one. Preserve requested detail
and original notes. Reuse the reference writer for registered work attribution
instead of manually copying the register into another notes file.
Use `scripts/candidate_save.py --task-root TASK_DIR --workspace PARTS_DIR --output exports/CHOSEN_VERSION.pptx`
to export/render, run the existing authored check and atomically update delivery.json.
Save meaningful finished repairs before further optional polish, refreshing after
additional completed corrections. The check covers assets, notes and native behavior,
not aesthetic quality. The original export route remains available: run
workflow_decisions.py --stage authored --artifact YOUR_EXPORT on its exact candidate
and declare it explicitly. Independent review follows either route.

## Review, revise and deliver

Use two fresh independent contexts: [content review](references/content-review.md)
and [visual review](references/visual-review.md). Give required artifacts and the
relevant guide, without the author's conversation. Content first reads the audience
surface, then sources/brief. Visual review judges actual pages/sequence before
reference claims. Reviewers do not edit; if independence is unavailable, disclose it.

Report technical delivery validity and design readiness distinctly. A readable,
accurate deck may still need concrete design refinements. Required findings concern
explicit requirements, substantive errors/omissions, comprehension/readability or
broken native features; discretionary artistic alternatives remain suggestions.
Authors and visual reviewers use the same [Design completion](references/design-completion.md)
standard. At first design entry and existing render points, judge the actual
subject, visible relationships and craft against this task's use, not the presence
of information alone. 清楚只是最低要求：信息完整、文字可读、没有排版错误，不能代替画面设计完成；严肃可以克制，但不能只是把内容摆齐。
The independent visual_craft dimension rates composition, visual expression, typography
and sequence with page/region evidence; a substantive low rating enters the existing
bounded response. The host consumes ready / needs_revision / uncertain
separately from technical validity. Substantive primary findings can return once
to the continuing author within the existing bound; minor preferences alone do
not trigger a pass. Compare actual before/after pages: keep a valid candidate
only when supported as better without material regression; otherwise retain the
reviewed baseline. Preserve incomplete/uncertain design status at the budget
boundary; no repeated taste-score loop or unsupported readiness claim.
Historical receipts and scoped fidelity edits retain their prior policy. Record findings/resolutions
in review.md with reviewer and frozen artifact hash/version. Static timing/state
inspection is not target-player playback; say exactly what was verified.

On resume inspect retained pages, exports, sources and receipts before continuing.
Preserve historical originals and frozen reviewed bytes. Ordinary chat does not
invalidate reviews; modification requests update only affected material. Deliver
only the returned export path and briefly identify actual reference applications
or honestly report that none were used.

## Technical references

Use [execution continuity](references/content.md) to reuse current
saved work and actual tool interfaces without repeating unchanged preparation.

Unpack with scripts/pptx.py and retain the workspace path. Put --workspace before
list slides / inspect N / render N / export. Take snapshots for risky changes;
inspect partial failures before retry. Preserve IDs, relationships and untouched
source parts. Use the verified environment interpreter consistently.

Read as needed: [native composable primitives](references/native-batch.md),
[direct OOXML, formulas & safe edits](references/ooxml.md), and
[fonts & WPS compatibility](references/fonts.md).

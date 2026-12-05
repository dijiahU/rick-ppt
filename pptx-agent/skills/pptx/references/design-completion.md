# Design Completion Criteria

Shared criteria for author and independent reviewers. Technical validity, design readiness, and round-over-round improvement are separate judgments; model scores are not human-calibrated.

**核心共识：清楚可读、格式准确只是底线；由任务、受众与场景本身决定最合适的风格与设计精致度，保持整套情绪与媒介统一。能用已有基础工具组合实现的优先组合使用；工具组合不够时直接写原生 OOXML，绝不降级审美。**

## Shared Aesthetic Judgment

<!-- shared-aesthetics/v1 -->
**把内容组织成设计完整、精致耐看、贴合真实场景的作品。** 明确的用户要求、事实真相与受保护模板优先。

- **风格贴合场景，不套固定模板**：由主题、受众、观演环境与内容性质自主决定明暗、配色、密度与表现形式，不预设单一风格偏好。
- **整套媒介与情绪统一**：封面定下的明暗、色调与视觉媒介应贯通全套；避免封面与正文情绪/画风割裂，也避免在同一套内混搭互不兼容的视觉媒介。
- **禁止空页与裸字偷懒**：每一页都应有完整、用心的视觉设计与实质信息承载，不得出现纯平底色上只孤零零放一两句话（或加一条小短线）的空页。
- **事实真实，画面干净（非商用）**：严禁伪造外部事实、数据、历史照片或真实产品截图。**不要**强塞 CC 版权页脚，也**不要**在氛围图/插画下方贴多余的“AI 生成 / 生成示意 / 概念插画”小字。
- **格式与图形准确严谨**：对齐统一（表头与数据列、同列左边线、同行页脚基线）、数据标签不撞刻度且不跨刻度线误导、无溢出裁切；连线采用直角折线（`elbow`）或粗线清晰箭头（禁止细斜线扎尖），版面保持平衡（避免无故单侧死空）。
- **借鉴参考的真实结构关系**（比例、视线、字图关系），而非机械抄色或套模板。
<!-- /shared-aesthetics -->

## Independent Visual Report (`readiness`)
Determine expected audience outcome from `request.json` first (`design-task.json` is derived, not a new requirement). In `audience_fit`, state what the audience needs, whether the deck looks like a strong real example for its room, and concrete visible evidence.

- **`ready`**: usable for this purpose without a main style-fit, composition, or expression revision; remaining items are minor polish.
- **`needs_revision`**: a concrete style-fit, mood/medium-coherence, main-expression, bare-slide, or objective formatting/craft gap remains (list finding IDs, most important first, in `primary_findings`).
- **`uncertain`**: insufficient visual evidence (`primary_findings: []`).

## Visual Coverage

<!-- visual-coverage/v1 -->
Emit `design_assessment.visual_coverage` — one row per page in order: `page`, `kind` (`embedded_image` | `native_illustration` | `native_schematic` | `native_chart` | `document_example` | `text_only`), `subject`, `status` (`sufficient` | `text_appropriate` | `missing` | `uncertain`), `evidence`, `finding_ids`.
- **Honest classification (NO inflation)**: plain side-by-side text boxes or multi-column text lists without genuine spatial/relational encoding are **`text_only`**, **NEVER** `native_schematic: sufficient`. Reserve `native_schematic` for genuine relational/spatial diagrams (networks, processes, maps, axes, mechanisms).
- `missing` requires a same-page finding, `visual_expression < 7`, and `needs_revision`.
- New decks require at least one `sufficient` `embedded_image`, `native_illustration`, or genuine `native_schematic` (charts/text alone excluded) unless `image_requirement_exemption` quotes an explicit no-images request verbatim from `request.json`.

## Visual Craft Scores

<!-- visual-craft/v2 -->
<!-- strict-craft-review/v1 -->
**先找出影响实际使用、视觉完整度、格式准确性与媒介统一的主要问题，再打分；高分必须有具体画面依据，处于两档之间时取较低档。**

Emit `design_assessment.visual_craft` (`score` 1–10 or `null`, `pages`, `evidence`, `finding_ids`):
- **`composition`**: focal structure, scale, proportion, grid alignment, spacing, and frame balance (penalize bare empty slides, unfinished half-width diagrams leaving a dead empty side, header/column alignment breaks, and footer baseline drift).
- **`visual_expression`**: genre/occasion fit, design craft & richness (neither sterile generic templates nor barebones under-designed austerity), cover-to-body mood & medium unity, image authenticity, and clean connector/diagram craft.
- **`typography`**: hierarchy, reading rhythm, wrapping, inline alignment (flag clumsy gaps from split single-sentence boxes), label-to-axis clearance (no tick collisions or cross-line label misplacement), and notation.
- **`sequence`**: coherent visual language across the deck with natural variation in focus, scale, layout structure, and density. Judge ground polarity by task fit without forcing arbitrary dark or light switches.

**Scale**: `1–2` unresolved · `3–4` placed with little design · `5` weak main treatment · `6` draft needing a main design action · `7` solid and usable with minor local polish · `8` strong finished work genuinely fitted to its audience & room · `9` exceptionally resolved · `10` exemplary.

Any dimension `< 7` or `null` blocks `ready` (requires an actionable finding linked in `finding_ids` and `primary_findings`). When all four are `≥ 7`, with `0` `required` findings and no deck-wide `generated_look`, mark `ready`.

## Bounded Revision Comparison
When before/after renders are supplied, rate candidate as `better` | `equivalent` | `worse` | `uncertain`, report each prior finding's status, and list still-present prior defects in `carried_findings` (never link newly introduced defects). Only an overall better candidate without material regression replaces the baseline.

## Final Source-Checked Content Report

<!-- content-presentation/v1 -->
Emit `presentation_findings` (IDs, most consequential first): only source-confirmed presentation gaps that materially impede explanation (with page/region, success condition, protected meaning), or `[]`. Source corrections stay `content_revision`. A visual `ready` verdict does not dismiss a nominated content gap.

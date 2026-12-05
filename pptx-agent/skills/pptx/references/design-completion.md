# Design Completion Criteria

Shared criteria for author and independent reviewers. Technical validity, design readiness, and round-over-round improvement are separate judgments; model scores are not human-calibrated.

**核心共识：清楚可读只是底线；先根据任务、场景、受众与主题确定合适风格，“合适搭配”永远高于光鲜炫技。**

## Shared Aesthetic Judgment

<!-- shared-aesthetics/v1 -->
**把内容组织成值得观看、适合实际使用的画面。** 明确的用户要求、真实素材边界与受保护模板优先。

- **像这一类真实作品（合适搭配第一）**：例如学术论文报告通常以简洁、干净的亮白底为主，配清晰易读的色彩与真实原图，而非大片深色或低饱和炫技；其他场景（演讲、课件、周报、发布会、庆典等）按各自真实语境自主判断。风格与观众期待错位就是主要问题。
- **真实性与克制署名**：历史与纪实证据必须真实，严禁伪造照片/截图/结果。纯氛围生成图可在备注或尾页统一说明；容易被误认为真实证据的示意/生成图在页内低调标注。
- **让关键对象与关系进入画面**：展示真实对象、过程、对比或数据，不靠空洞标签框和装饰小图凑数；文字本身是主角时可以主导。
- **配色从主题、素材与情绪出发**：清晰可读、冷暖贴题（温暖题材可用干净暖白/纸色，分析/学术题材可用净白或淡中性底），避免脏灰低对比或跨题套用同一种 AI 配色。
- **整套统一，页面随内容变化**：延续色彩含义、字体层级与克制的图示语言；尺度、密度与构图随每页任务自然变化。
- **借鉴参考的真实结构关系**（比例、视线、字图关系），而非机械抄色或套模板。
<!-- /shared-aesthetics -->

## Independent Visual Report (`readiness`)
Determine expected audience outcome from `request.json` first (`design-task.json` is derived, not a new user requirement). In `audience_fit`, state what the audience needs, whether the deck looks like a strong real example for its setting, and concrete visible evidence.

- **`ready`**: usable for this purpose without a main composition/expression revision; remaining items are minor refinements.
- **`needs_revision`**: a concrete style-fit, main-expression, or craft gap remains (list finding IDs, most important first, in `primary_findings`).
- **`uncertain`**: insufficient visual evidence (`primary_findings: []`).

## Visual Coverage

<!-- visual-coverage/v1 -->
Emit `design_assessment.visual_coverage` — one row per page in order: `page`, `kind` (`embedded_image` | `native_illustration` | `native_schematic` | `native_chart` | `document_example` | `text_only`), `subject`, `status` (`sufficient` | `text_appropriate` | `missing` | `uncertain`), `evidence`, `finding_ids`.
- `missing` requires a same-page finding, `visual_expression < 7`, and `needs_revision`.
- New decks require at least one `sufficient` `embedded_image`, `native_illustration`, or concrete `native_schematic` (charts/text alone excluded) unless `image_requirement_exemption` quotes an explicit no-images request verbatim from `request.json`.

## Visual Craft Scores

<!-- visual-craft/v2 -->
<!-- strict-craft-review/v1 -->
**先找出影响实际使用与受众代入的主要问题，再打分；高分必须有具体画面依据，处于两档之间时取较低档。**

Emit `design_assessment.visual_craft` (`score` 1–10 or `null`, `pages`, `evidence`, `finding_ids`):
- **`composition`**: focal structure, scale, proportion, spacing, balance.
- **`visual_expression`**: genre/audience fit, palette temperature & clarity, image authenticity and intentional framing (bleed, fade, or clean frame suited to the image), native diagram craft, and emotional resonance. A slick tidy deck that feels cold, synthetic, or off-tone does not earn 8.
- **`typography`**: hierarchy, reading rhythm, wrapping, alignment, labels, and notation.
- **`sequence`**: coherent visual language with natural variation across focus, scale, structure, and density. Shift surface polarity only when the occasion and story earn it—do **not** penalize consistent light grounds on bright-clarity genres (such as academic papers).

**Scale**: `1–2` unresolved · `3–4` placed with little design · `5` weak main treatment · `6` draft needing a main design action · `7` solid and usable with minor local polish room · `8` strong finished work well fitted to its audience · `9` exceptionally resolved · `10` exemplary.

Any dimension `< 7` or `null` blocks `ready` (requires an actionable finding linked in `finding_ids` and `primary_findings`). When all four are `≥ 7`, with `0` `required` findings and no deck-wide `generated_look`, mark `ready`.

## Bounded Revision Comparison
When before/after renders are supplied, rate candidate as `better` | `equivalent` | `worse` | `uncertain`, report each prior finding's status, and list still-present prior defects in `carried_findings` (never link newly introduced defects). Only an overall better candidate without material regression replaces the baseline.

## Final Source-Checked Content Report

<!-- content-presentation/v1 -->
Emit `presentation_findings` (IDs, most consequential first): only source-confirmed presentation gaps that materially impede explanation (with page/region, success condition, protected meaning), or `[]`. Source corrections stay `content_revision`. A visual `ready` verdict does not dismiss a nominated content gap.

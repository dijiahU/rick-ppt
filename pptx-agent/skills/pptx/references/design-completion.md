# Design Completion Criteria

Shared criteria for author and independent reviewers. Technical validity, design readiness, and round-over-round improvement are separate judgments; model scores are not human-calibrated.

**核心共识：清楚可读只是底线；先根据任务、场景、受众与观演环境确定合适风格，“合适搭配”与“整套情绪/媒介统一”永远高于光鲜炫技。工具不够时必须写原生 XML，绝不允许降级审美。**

## Shared Aesthetic Judgment

<!-- shared-aesthetics/v1 -->
**把内容组织成值得观看、贴合真实场景的作品。** 明确的用户要求、事实真相与受保护模板优先。

- **像这一类真实作品（合适搭配第一）**：
  - *亮场阅读/分析类*（如学术论文报告、财报/工作汇报）：以干净、清爽的亮底为主，清晰易读的色彩与真实原图/图表，不堆大片暗色或低饱和 AI 配色。
  - *暗场叙事/现场演讲类*（如 TED、晚间沙龙、个人故事分享）：如果主题严肃、沉重、克制或私密，**整套应保持沉静/低明度/纪实摄影基调与大幅留白呼吸感**，靠讲者口述展开，不要把演讲稿退化成亮白粉彩三栏汇报或读书笔记。其他场景按各自真实语境自主判断。
- **整套媒介与情绪统一**：封面定下的明暗与视觉媒介（例如冷峻黑白纪实摄影）必须贯通正文；**禁止风格撕裂或画风混搭**（如黑白纪实封面 → 亮米白粉彩框正文 + 暖黄 AI 绘本小图）。
- **事实真实，画面干净（非商用）**：严禁伪造外部事实、数据、历史照片或真实产品截图。**不要**在幻灯片上强塞 CC 版权页脚，也**不要**在氛围图/插画下方贴多余的“AI 生成 / 生成示意 / 概念插画”小字。
- **让关键对象与关系进入画面**：展示真实场景、对象、过程、对比或数据，不靠空洞纯色文字框和三栏清单冒充图示；连线箭头采用直角折线（`elbow`）或粗线清晰箭头（禁止细斜线扎尖），主视觉与版面保持平衡（避免无故单侧死空）。
- **借鉴参考的真实结构关系**（比例、视线、字图关系），而非机械抄色或套模板。
<!-- /shared-aesthetics -->

## Independent Visual Report (`readiness`)
Determine expected audience outcome from `request.json` first (`design-task.json` is derived, not a new requirement). In `audience_fit`, state what the audience needs, whether the deck looks like a strong real example for its room, and concrete visible evidence.

- **`ready`**: usable for this purpose without a main style-fit, composition, or expression revision; remaining items are minor polish.
- **`needs_revision`**: a concrete style-fit, mood/medium-coherence, main-expression, or craft gap remains (list finding IDs, most important first, in `primary_findings`).
- **`uncertain`**: insufficient visual evidence (`primary_findings: []`).

## Visual Coverage

<!-- visual-coverage/v1 -->
Emit `design_assessment.visual_coverage` — one row per page in order: `page`, `kind` (`embedded_image` | `native_illustration` | `native_schematic` | `native_chart` | `document_example` | `text_only`), `subject`, `status` (`sufficient` | `text_appropriate` | `missing` | `uncertain`), `evidence`, `finding_ids`.
- **Honest classification (NO inflation)**: plain side-by-side tinted text boxes (e.g. two flat colored rectangles) or multi-column text lists under a dotted line (e.g. `"什么时候 / 怎样 / 选择什么"`) are **`text_only`**, **NEVER** `native_schematic: sufficient`! Reserve `native_schematic` for genuine relational/spatial diagrams (networks, processes, maps, axes, mechanisms).
- `missing` requires a same-page finding, `visual_expression < 7`, and `needs_revision`.
- New decks require at least one `sufficient` `embedded_image`, `native_illustration`, or genuine `native_schematic` (charts/text alone excluded) unless `image_requirement_exemption` quotes an explicit no-images request verbatim from `request.json`.

## Visual Craft Scores

<!-- visual-craft/v2 -->
<!-- strict-craft-review/v1 -->
**先找出影响实际使用、情绪代入与媒介统一的主要问题，再打分；高分必须有具体画面依据，处于两档之间时取较低档。**

Emit `design_assessment.visual_craft` (`score` 1–10 or `null`, `pages`, `evidence`, `finding_ids`):
- **`composition`**: focal structure, scale, proportion, spacing, and **horizontal/vertical frame balance** (penalize unfinished half-width diagrams leaving a dead empty third beside full-width rules).
- **`visual_expression`**: genre/room fit, emotional immersion, **cover-to-body mood & medium unity**, image authenticity (zero jarring AI-storybook mix-ins), clean connector/diagram craft (no thin slanted pinching arrows), and crisp intentional framing. A tidy deck that feels bright/sterile/template-like on a heavy human talk, or mixes conflicting visual media, **cannot earn 8** (`<= 6` if deck-wide mismatch).
- **`typography`**: hierarchy, reading rhythm, wrapping, inline alignment (flag clumsy gaps from split single-sentence boxes), labels, and notation.
- **`sequence`**: coherent visual language across the entire deck with natural variation in focus, scale, structure, and density. Match polarity to the room—do **not** penalize consistent light grounds on academic papers, and do **not** penalize consistent dark/moody grounds on serious dark-room storytelling talks.

**Scale**: `1–2` unresolved · `3–4` placed with little design · `5` weak main treatment · `6` draft needing a main design action · `7` solid and usable with minor local polish · `8` strong finished work genuinely fitted to its audience & room · `9` exceptionally resolved · `10` exemplary.

Any dimension `< 7` or `null` blocks `ready` (requires an actionable finding linked in `finding_ids` and `primary_findings`). When all four are `≥ 7`, with `0` `required` findings and no deck-wide `generated_look`, mark `ready`.

## Bounded Revision Comparison
When before/after renders are supplied, rate candidate as `better` | `equivalent` | `worse` | `uncertain`, report each prior finding's status, and list still-present prior defects in `carried_findings` (never link newly introduced defects). Only an overall better candidate without material regression replaces the baseline.

## Final Source-Checked Content Report

<!-- content-presentation/v1 -->
Emit `presentation_findings` (IDs, most consequential first): only source-confirmed presentation gaps that materially impede explanation (with page/region, success condition, protected meaning), or `[]`. Source corrections stay `content_revision`. A visual `ready` verdict does not dismiss a nominated content gap.

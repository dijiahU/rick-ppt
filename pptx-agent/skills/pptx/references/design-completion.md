# Design Completion Criteria

Shared criteria for author and independent reviewers. Technical validity, design readiness, and round-over-round improvement are separate judgments; model scores are not human-calibrated.

**核心共识：清楚可读、格式准确只是底线，绝非好作品的终点。每套作品都应有源自题材本身的原创视觉构思、真实巧思与令人记住的高光页表达，保持整套情绪与媒介统一。能用已有基础工具组合实现的优先组合使用；工具组合不够时直接写原生 OOXML 或统一画风的定制视觉，绝不为了求稳把大胆构思削平为平庸方框。**

## Shared Aesthetic Judgment

<!-- shared-aesthetics/v1 -->
**把内容组织成设计完整、精致耐看、贴合真实场景的作品。** 明确的用户要求、事实真相与受保护模板优先。

- **一题一尺：由题材本身决定风格、冷暖与真实载体，拒绝套公式**：不把主题硬塞进固定分类抽屉（既不假设“演讲 = 必须冷暗黑”，也不假设“暖底 = AI 味”）。开干前走专门配色与盲猜检验（`blind_genre_test`）：遮住文字只看底色、明暗和主图，第一眼联想到的情绪必须贴合本题；反 AI 味打击的是**不分题材反复套公式**（无论是 `#F5F2EC` 暖米底+浅卡片+藏青陶土红，还是 `#0F1419/#0E1520` 冷墨蓝黑硬套一切演讲、蓝紫渐变、黑底霓虹等）。当真实搜到的素材天然更贴题时，允许策展阶段直接翻转明暗/冷暖底色，不委屈、缩小或任意去色好照片。
- **合适、好看、有艺术表达与真实代入感**：不为了显得“不公式”而硬拗别扭装饰（怪异切角边框、框套框、把好照片缩成暗盒小邮票、把鲜活人文故事硬塞进象限图/韦恩图/稀疏弯箭头连线题/默认粗块箭头 `rightArrow` 或孤立小圆小方块）。生活、人物、美食、旅行、文化与纪实类题材**敢于脱掉每页同款的“眉标 + 左上标题 + 底栏细灰线”汇报制服**，用全出血电影感实拍 + 克制字幕大字、跨时空双图并置、独立杂志跨页留白或海报级大字传递情绪（细节留给演讲备注），同时避免把两件无关主题硬塞成一页超载字墙。分析类重精准图示；概念/抽象/艺术类重原创视觉张力。
- **逐页双否定（排版 + 配色）**：每一页在绘制前都先明确写出并舍弃平庸/AI 排版（`average`）与平庸/AI 配色（`rejected_palette`），渲染后对照像素确认未滑回被否定的套路。
- **整套媒介、影调与情绪统一**：封面定下的明暗、色调与视觉媒介应贯通全套；**禁止风格撕裂、单页影调跳戏或画风混搭**（如暗调纪实封面突变亮米白粉彩咨询框正文、黑白/低饱和克制整套中突然插入一张高饱和杂乱招牌街拍、或真实摄影旁硬贴暖黄绘本风 AI 插画、蜡质 AI 人脸、玻璃棱镜/发光线条）。禁止跨页无故重复同一张主图。
- **版权参考与入稿素材硬隔离**：外部灵感站（`pptx_inspiration` / `pptx_browse`）保存进 `references/` 的参考图仅用于提取构图、光影、配色与字阶原理，**严禁直接嵌入最终 `.pptx`**（仅允许公版/开源 `embeddable: true` 图库、用户附件或干净主题实拍）。
- **禁止空页、单句硬切色块与整页遮罩盖底图**：氛围与克制不等于空洞。每一页都应有完整、用心的视觉设计与实质信息承载——**无论单色、双色硬切还是多色块底面，只要缺少实景/插画/精良版式与展示字设计、孤零零放一两句话，一律判定不合格（`bare_slide`，`required`）**；同时**严禁在第 N 击叠加 `>= 65%` 面积的不透明矩形盖死底层主图**（内容塞不下就拆成独立页面）。
- **场景自适应的景别与节奏**：生活、美食、旅行、人文与品牌叙事题材，像纪录片导演与杂志编辑一样变化**镜头景别**（大特写、全景跨页、主次悬殊组合）与**翻页节奏**（大小/明暗/疏密起伏）；严肃商业汇报与学术论文仍以结论清晰、数据严谨、图表公式完整可读为最高准则，不强行文艺暗房化。
- **事实真实，画面干净（非商用）**：严禁伪造外部事实、数据、历史照片或真实产品截图。**不要**强塞 CC 版权页脚，也**不要**在氛围图/插画下方贴多余的“AI 生成 / 生成示意 / 概念插画”小字。
- **格式、实际墨迹重心与图形准确严谨**：对齐统一（表头与数据列、同列左边线、同行页脚基线）、大数字与说明文字留足横向间距、数据标签不撞刻度且不跨刻度线误导、无溢出裁切；连线采用直角折线（`elbow`）或粗线清晰箭头（禁止细斜线扎尖、禁止弯线起终点出现戳向文字的杂乱小拐钩）；**按实际可见文字墨迹而非隐形文本框宽度**判断版面平衡（严防宽框早换行造成右侧 30%–40% 死白）。
- **多图混血借鉴与盲评优先**：借鉴是审美判断与取舍——每张参考图只取 1–2 个零件（可纯借光影、配色占比、材质、字体气质、裁切胆量、视线关系等 13 类或 `other` 自定义亮点），明确写掉“舍什么”与“成立前提体检”，围绕本页需求融合多图优点（禁止 `near` 照搬单图）。评审先遮住参考图独立看画面是否好看平衡，再判 `synthesized / partial / over_copied / clashed / generic`（**禁止拿“像参考图”为半页死空开脱**）。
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
- **`composition`**: focal structure, scale, proportion, grid alignment, spacing, and **actual-ink** frame balance (judge where visible glyphs/elements actually end, not invisible textbox width! Penalize bare empty slides, early-wrapping textboxes or half-width diagrams leaving a dead 30–40% side void, cramming two unrelated topics/eras onto one overloaded slide beside 40-char slides, tight metric-to-label crowding, header/column alignment breaks, and footer baseline drift).
- **`visual_expression`**: **topic-native emotional & sensory fit** (passes the blur-the-text gut-check for *this* subject—no wrong-world cold/depressive ground on warm topics or frivolous tone on solemn topics), **genuine audience appeal & artistic bravery** (actually looks good, expressive, and inviting—reward lifestyle/humanities/storytelling decks that shed uniform `eyebrow + top-left title + bottom footer rule` report shells for cinematic/magazine spreads; penalize tiny boxed photos, gimmicky notched corners, forced quadrants/Venn diagrams, sparse floating Bezier/matching-quiz arrows on 2–4 words, stray arrow hooks poking text, default blocky `rightArrow` shapes, and tiny lone decorative circles/squares), **proportional authenticity & photo-tone unity** (vivid true-color real photos & anchors when rooted in lived reality; catch single jarring full-color noisy-signage photos breaking a monochrome/restrained deck, dropped planned photo anchors, or accidental cross-slide hero photo reuse), **original art direction & idea fidelity** (distinct concept, memorable peak pages, didn't flatten fitting bold ideas into plain boxy tables), anti-formula palette originality (neither recycled `#F5F2EC` cream+card templates nor indiscriminate `#0F1419` cold blue-black), cover-to-body mood & medium unity, and clean connector/diagram craft. Mere neatness with zero defects is **at most `7`**, never `8`. A deck whose tone/palette clearly fails the topic gut-check (even if internally consistent!), looks awkward/unappealing, feels AI-templated, timidly flattens its peak ideas, clashes cover-to-body, or mixes conflicting media scores **`<= 6` (`needs_revision`)**.
- **`typography`**: hierarchy, reading rhythm, wrapping, inline alignment (flag clumsy gaps from split single-sentence boxes), label-to-axis clearance (no tick collisions or cross-line label misplacement), and notation.
- **`sequence`**: coherent visual language across the deck with natural variation in focus, scale, layout structure, and density. Judge ground polarity by task fit without forcing arbitrary dark or light switches.

**Scale**: `1–2` unresolved · `3–4` placed with little design · `5` weak main treatment · `6` draft needing a main design action (including a tidy, bug-free deck whose peak concepts are flattened into dull/timid template boxes) · `7` clean, error-free, and usable, yet safe/predictable with mild originality · `8` genuinely authored, memorable craft with distinct creative point of view, visual ingenuity, and standout peak pages fitted to its audience & room · `9` exceptionally resolved and inventive · `10` exemplary award-caliber.

Any dimension `< 7` or `null` blocks `ready` (requires an actionable finding linked in `finding_ids` and `primary_findings`). When all four are `≥ 7`, with `0` `required` findings and no deck-wide `generated_look`, mark `ready`.

## Bounded Revision Comparison
When before/after renders are supplied, rate candidate as `better` | `equivalent` | `worse` | `uncertain`, report each prior finding's status, and list still-present prior defects in `carried_findings` (never link newly introduced defects). Only an overall better candidate without material regression replaces the baseline.

## Final Source-Checked Content Report

<!-- content-presentation/v1 -->
Emit `presentation_findings` (IDs, most consequential first): only source-confirmed presentation gaps that materially impede explanation (with page/region, success condition, protected meaning), or `[]`. Source corrections stay `content_revision`. A visual `ready` verdict does not dismiss a nominated content gap.

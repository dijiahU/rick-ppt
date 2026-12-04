# Design Case Vault（专属 PPT 审美与改稿案例库）

这里用来持续沉淀所有值得借鉴的 PPT 单页改造案例、优秀杂志跨页、海报、真实世界物理媒介（小票、登机牌、蓝图、化验单、校样稿等）以及“改前 → 改后”的视觉样本。

## 工作机制
1. **不塞爆 GPT 上下文**：这里可以放几十上百个案例，但平时不会全量塞给 GPT。
2. **开局由 Neon 艺术总监按需检索**：每次新建 PPT 时，`design_director` 会自动读取 `case-vault/index.json` 的紧凑索引，只挑出最贴合当前主题的 0–2 条思路写进视觉指导单，避免套路化和上下文膨胀。

## 如何持续往里加新案例
1. 在 `cases/<新案例目录>/` 放入你的参考图或改前/改后对比图（PNG/JPG，可选放原 `.pptx`）。
2. 在 `index.json` 的 `cases` 数组里追加一条记录，写清 4 个核心字段：
   - `archetype`：场景类型（如 `data_breakdown`、`text_only_principles`、`photo_and_specs`、`timeline`、`comparison`、`process`、`kpi_scorecard`）
   - `rejected_default`：要避开的平庸默认做法
   - `transferable_principle`：真正值得迁移的结构/字体/空间/媒介手法（去掉原题材名词）
   - `v2_vs_v3_rule`：适用场合与克制边界（严肃汇报 vs 表达型汇报）

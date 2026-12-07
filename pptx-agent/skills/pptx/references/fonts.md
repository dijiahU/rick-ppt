# Actual Fonts: Open-World Discovery, Multi-Font Comparison & Selection

**Font choice is truly open—never stay trapped in preinstalled `SimSun`/`DengXian` or a fixed tiny list.** Use your world knowledge to choose typefaces whose personality genuinely belongs to **this topic, audience, and emotional temperature**. List every used family (Latin and East Asian) in the completion summary.

## 1. Typography Personality Guide (Choose Before Building)
- **Never use weightless `SimSun` (no real bold!) for Chinese display headlines, covers, or hero quotes** when a stronger weighted or expressive face fits. `SimSun` + `DengXian` are legacy fallback defaults, NOT creative defaults.
- **Match the script**: Japanese uses a Japanese face (`Hiragino Mincho ProN` / `Hiragino Sans` / `Yu Mincho` / `Yu Gothic` / `Meiryo`, never SimSun); Korean uses a Korean face; Chinese uses a real Chinese face with full glyph coverage for the actual deck text. Set run `lang` (`zh-CN`, `ja-JP`, `ko-KR`).
- **Match the mood & voice** (keep 1–2 core families + optional 1 accent display face):
  - *Documentary, literature, journalism, solemn legal / keynote*: high-weight editorial serif (`Noto Serif CJK SC` SemiBold/Bold/Black + `Source Serif 4` / `Playfair Display` / `DM Serif Display`) paired with crisp sans body (`Noto Sans CJK SC` / `Inter`).
  - *Culinary, travel essays, warm lifestyle, personal stories*: humanist Kai / graceful serif (`LXGW WenKai` Medium/Regular, `ZCOOL XiaoWei`), optionally accented on covers/chapter stamps by expressive brush/script (`Ma Shan Zheng`, `Zhi Mang Xing`, `Long Cang`).
  - *Modern brand, design launch, youth culture, bold posters*: sculpted or high-impact display sans (`Noto Sans CJK SC` Black, `ZCOOL QingKe HuangYou`, `Space Grotesk`, `Fraunces`).
  - *Serious business reports, earnings, technical/academic papers*: clean, readable sans or balanced serif+sans (`Noto Sans CJK SC` Regular/Medium/Bold + `Inter` / `Source Sans 3`, `JetBrains Mono` for code/metrics).
  - *Casual, humorous, playful, family/sketchbook*: approachable rounded/handwritten accent (`ZCOOL KuaiLe`, `Long Cang`) paired with clean readable body.
- **Shortcut catalog vs. open web search**: `font-catalog.json` is ONLY a **fast zero-search shortcut library** (25+ verified OFL faces)—NOT a ceiling! If the topic deserves a voice not in `font-catalog.json` (even a font not installed on this machine), search public official **SIL Open Font License (OFL)** repositories (Google Fonts GitHub, `notofonts`, official GitHub releases) for a direct `.ttf`/`.otf` URL + `OFL.txt`/`LICENSE` URL and fetch it on demand.

## 2. Side-by-Side Multi-Font Specimen Comparison (`pptx_font_preview`)
Do NOT guess blindly how a font feels from its name alone. Before committing fonts on a new deck, call **`pptx_font_preview`** with **3–4 candidate fonts** (mixing shortcut IDs, host fonts, and/or newly discovered OFL HTTPS URLs) plus your deck's **actual `title`, `subtitle`, and `body` text**:
- It downloads/caches missing OFL fonts, checks real glyph coverage (`missing_characters`), optionally syncs OFL fonts to the host font library for accurate PowerPoint rendering, and returns **ONE `A / B / C / D` visual comparison sheet**.
- Inspect the rendered strokes, weight contrast, spacing, and missing-glyph counts **side by side**, then commit the winning pair in `font_assets.py theme`.

## 3. Standalone CLI / Manual Font Install into `fonts/`
```sh
python font-proxy.py lxgw-wenkai-medium --text '本页实际中文内容'
python font-proxy.py host --family 'Hiragino Mincho ProN' --style W3 --text '…'
python font-proxy.py custom-font --url HTTPS_FONT_URL --license-url HTTPS_OFL_URL --family 'Actual Family'
```
*(Direct TTF/OTF URLs only—no download pages, WOFF, or installers.)*
- Check exact glyph coverage before rendering:
  ```sh
  python PLUGIN/skills/pptx/scripts/font_assets.py --root . check --ids noto-serif-sc-bold noto-sans-sc-regular --text '中文 English 2026，α + β'
  ```
- Never rename Songti SC / Noto as SimSun or silently rely on fallback. Set the deck's theme pair to your chosen winning families:
  ```sh
  python PLUGIN/skills/pptx/scripts/font_assets.py --root . theme --workspace WORKSPACE --latin 'Source Serif 4' --east-asian 'Noto Serif CJK SC'
  ```
- Installing into `fonts/` does **not** embed font files inside the `.pptx`; list used families in the completion summary.

## 3. Windows / WPS Connector & Compatibility Rules
- **Avoid symbol-font arrows/icons**: use native editable `connector`, `path`, or `pptx_icons` vectors.
- **Anchored connector site indices** (validated within 2 EMU after group/flip/rotation transforms):
  - `rect`, `roundRect`, `diamond`: top `0`, left `1`, bottom `2`, right `3`.
  - `ellipse`: 8 sites — top `0`, left `2`, bottom `4`, right `6` (diagonals lie on the ellipse, not box corners).
  - `triangle`: 6 sites — top vertex `0`, side midpoints `1` and `5`.
  - Never guess unsupported preset/group site IDs: attach to a valid child shape or draw an explicit editable `path`.
- **Scaling groups**: scale `off`/`ext`/`chOff`/`chExt` together so lines and endpoints never drift.
- **Diagnostics**: every export saves `compatibility-HASH.json` (`compatibility.py --workspace WORKSPACE`) listing declared fonts, connector mismatches, negative extents, and symbol-font icons. Fix findings inside edit scope; static Mac/LibreOffice renders do not certify live Windows WPS playback (note unverified if WPS was not run).

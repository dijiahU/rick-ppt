# Actual Fonts & Windows / WPS Compatibility

**Font choice is open.** Pick readable faces that fit the language, register, and style; there is no restricted list. List every used family (Latin and East Asian) in the completion summary.

## 1. Script & Style Matching
- **Match the script**: Japanese uses a Japanese face (`Hiragino Mincho ProN` / `Hiragino Sans` / `Yu Mincho` / `Yu Gothic` / `Meiryo`, never SimSun); Korean uses a Korean face; Chinese keeps a Chinese face. Set run `lang` when relevant (`ja-JP`, `ko-KR`, `zh-CN`).
- **Match the style**: keep 1–2 core families plus an optional display face. Preserve explicit user/template font choices on scoped edits.
- **Starting defaults** (only when nothing argues otherwise): Times New Roman / Arial (Latin) + SimSun 宋体 / DengXian 等线 (Chinese); Linux fallback: DejaVu Serif + Noto Serif CJK SC.

## 2. Installing Actual Font Files into `fonts/`
Install real files so measurements, previews, and reviews match:
```sh
python font-proxy.py host --family 'Hiragino Mincho ProN' --style W3 --text '…'
python font-proxy.py noto-serif-sc-regular --text '本页实际中文内容'
python font-proxy.py custom-font --url HTTPS_FONT_URL --license-url HTTPS_OFL_URL --family 'Actual Family'
```
*(Direct TTF/OTF URLs only—no download pages, WOFF, or installers. Standalone without broker: `font_assets.py --root TASK_DIR ensure times-new-roman-regular simsun-regular`.)*
- Check exact glyph coverage before rendering:
  ```sh
  python PLUGIN/skills/pptx/scripts/font_assets.py --root . check --ids simsun-regular times-new-roman-regular --text '中文 English 2026，α + β'
  ```
- Never rename Songti SC / Noto as SimSun or silently rely on fallback. Note: `simsun-regular` has no supplied bold face—use size, spacing, or a weighted face for hierarchy.
- Set the deck's theme pair on new decks so inherited text matches:
  ```sh
  python PLUGIN/skills/pptx/scripts/font_assets.py --root . theme --workspace WORKSPACE --latin 'Times New Roman' --east-asian SimSun
  ```
- Installing into `fonts/` does **not** embed font files inside the `.pptx`.

## 3. Windows / WPS Connector & Compatibility Rules
- **Avoid symbol-font arrows/icons**: use native editable `connector`, `path`, or `pptx_icons` vectors.
- **Anchored connector site indices** (validated within 2 EMU after group/flip/rotation transforms):
  - `rect`, `roundRect`, `diamond`: top `0`, left `1`, bottom `2`, right `3`.
  - `ellipse`: 8 sites — top `0`, left `2`, bottom `4`, right `6` (diagonals lie on the ellipse, not box corners).
  - `triangle`: 6 sites — top vertex `0`, side midpoints `1` and `5`.
  - Never guess unsupported preset/group site IDs: attach to a valid child shape or draw an explicit editable `path`.
- **Scaling groups**: scale `off`/`ext`/`chOff`/`chExt` together so lines and endpoints never drift.
- **Diagnostics**: every export saves `compatibility-HASH.json` (`compatibility.py --workspace WORKSPACE`) listing declared fonts, connector mismatches, negative extents, and symbol-font icons. Fix findings inside edit scope; static Mac/LibreOffice renders do not certify live Windows WPS playback (note unverified if WPS was not run).

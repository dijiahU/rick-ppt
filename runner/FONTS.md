# Fonts — Open-World Choice & Side-by-Side Comparison

**Font choice is completely open—do NOT stay inside preinstalled `SimSun`/`DengXian` or a fixed small list.** Use your world knowledge to pick typefaces whose voice fits **this topic, language, and mood**, fetch any public **OFL** `.ttf`/`.otf` font on demand, and **compare 3–4 candidates visually** before committing. Details: `references/fonts.md`.

- **Recommended workflow (`pptx_font_preview`)**: pass 3–4 candidate fonts (from `font-catalog.json` shortcut IDs, host family names, OR newly searched public HTTPS OFL direct URLs + `OFL.txt` URLs) with your deck's actual `title`, `subtitle`, and `body`. You get back **ONE `A / B / C / D` specimen PNG** with real glyph-coverage checks (`missing_characters`) so you can compare strokes and weight contrast side by side.
- **Avoid weightless `SimSun` for Chinese display headlines / covers / quotes**: `SimSun` ships only as regular weight (no bold!). Pick a weighted or expressive face that fits the mood:
  - Documentary / literary / legal / keynote: `Noto Serif CJK SC` (`semibold`/`bold`/`black`) + `Noto Sans CJK SC`
  - Warm lifestyle / culinary / travel essays: `LXGW WenKai` (`regular`/`medium`), `ZCOOL XiaoWei`, optional brush/script cover accent (`Ma Shan Zheng`, `Zhi Mang Xing`, `Long Cang`)
  - Modern bold poster / brand / youth: `Noto Sans CJK SC` (`black`), `ZCOOL QingKe HuangYou`, `Space Grotesk`, `Fraunces`
  - Serious business / earnings / academic: `Noto Sans CJK SC` (`regular`/`medium`/`bold`) + `Inter` / `Source Sans 3`, `JetBrains Mono`
  - Japanese / Korean: match script (`Hiragino Mincho ProN`, `Yu Mincho`, `Yu Gothic`, `Apple SD Gothic Neo`, never `SimSun`).
- **`font-catalog.json` is ONLY a fast shortcut library, NOT a limit**: search the web for any legitimate public HTTPS **SIL Open Font License (OFL)** font when a topic calls for a fresher voice, then install via `pptx_font_preview` or `font-proxy.py`.
- CLI install & fallback defaults (`SimSun` / `DengXian` / `Times New Roman` / `Arial` remain preinstalled only for legacy/fallback and compatibility checks; optional Office faces `microsoft-yahei-*`, `simhei-regular`, `kaiti-regular`, `fangsong-regular`, `calibri-*`, `cambria-*`, `georgia-*`, `century-gothic-*`, `verdana-*`, `tahoma-*` also available on demand):

```
python font-proxy.py lxgw-wenkai-medium --text '真实标题文本'
python font-proxy.py host --family 'Hiragino Mincho ProN' --style W3 --text '実際の本文'
python font-proxy.py custom-font --url HTTPS_TTF --license-url HTTPS_OFL_URL --family 'Actual Family'
```

Set the theme of a new deck to your chosen winning pair:

```
python PLUGIN/skills/pptx/scripts/font_assets.py --root . theme --workspace WORKSPACE --latin 'Source Serif 4' --east-asian 'Noto Serif CJK SC'
```

Check coverage of actual text and pass the installed font files to `native_canvas`:

```
python PLUGIN/skills/pptx/scripts/font_assets.py --root . check --ids noto-serif-sc-bold noto-sans-sc-regular --text '中文 English 2026'
```

Downloads are cached and (when enabled by host config) synced to user fonts for PowerPoint rendering; they are **not** embedded inside the `.pptx`. List every used family in the completion summary. LibreOffice previews do not prove PowerPoint/WPS rendering.

"""Aesthetic and design-direction prompt builders authored for the Neon + GPT pipeline.

Centralizes the high-craft editorial and art-direction prompts used by:
- design_director.py (pre-research Neon Art Director Brief + dynamic async critique schedule)
- design_study.py (context-aware Borrowing Advisor)
- design_critique.py (in-author Design Conversation Critic with borrowing principle verification)
- workflow.py (Visual Reviewer craft lens & multi-page inspection guidance)
"""
from __future__ import annotations

import json


DIRECTOR_SCHEMA = {
    'type': 'object',
    'additionalProperties': False,
    'required': [
        'occasion',
        'audience',
        'feeling',
        'subject',
        'expectations',
        'wrong_looks',
        'narrative_arc',
        'visual_direction',
        'page_blueprint',
        'outside_reference_directions',
        'critique_checkpoints',
    ],
    'properties': {
        'occasion': {'type': 'string', 'maxLength': 240},
        'audience': {'type': 'string', 'maxLength': 240},
        'feeling': {'type': 'string', 'maxLength': 240},
        'subject': {'type': 'string', 'maxLength': 240},
        'expectations': {
            'type': 'array',
            'minItems': 2,
            'maxItems': 5,
            'items': {'type': 'string', 'maxLength': 240},
        },
        'wrong_looks': {
            'type': 'array',
            'minItems': 2,
            'maxItems': 4,
            'items': {'type': 'string', 'maxLength': 240},
        },
        'narrative_arc': {'type': 'string', 'maxLength': 1200},
        'visual_direction': {
            'type': 'object',
            'additionalProperties': False,
            'required': [
                'register',
                'core_concept',
                'allow_warm_ground',
                'warm_ground_reason',
                'rejected_palettes',
                'palette_rationale',
                'surface_and_palette',
                'palette_hex',
                'typography_mood',
                'signature_devices',
                'quiet_system',
            ],
            'properties': {
                'register': {
                    'type': 'string',
                    'enum': ['restrained', 'standard', 'expressive', 'celebratory'],
                },
                'core_concept': {'type': 'string', 'maxLength': 480},
                'allow_warm_ground': {'type': 'boolean'},
                'warm_ground_reason': {'type': 'string', 'maxLength': 240},
                'rejected_palettes': {
                    'type': 'array',
                    'minItems': 2,
                    'maxItems': 3,
                    'items': {'type': 'string', 'maxLength': 240},
                },
                'palette_rationale': {'type': 'string', 'maxLength': 420},
                'surface_and_palette': {'type': 'string', 'maxLength': 500},
                'palette_hex': {
                    'type': 'object',
                    'additionalProperties': False,
                    'required': ['background', 'text', 'muted', 'primary', 'accent'],
                    'properties': {
                        'background': {'type': 'string', 'pattern': '^[0-9A-Fa-f]{6}$'},
                        'text': {'type': 'string', 'pattern': '^[0-9A-Fa-f]{6}$'},
                        'muted': {'type': 'string', 'pattern': '^[0-9A-Fa-f]{6}$'},
                        'primary': {'type': 'string', 'pattern': '^[0-9A-Fa-f]{6}$'},
                        'accent': {'type': 'string', 'pattern': '^[0-9A-Fa-f]{6}$'},
                    },
                },
                'typography_mood': {'type': 'string', 'maxLength': 400},
                'signature_devices': {
                    'type': 'array',
                    'minItems': 2,
                    'maxItems': 4,
                    'items': {'type': 'string', 'maxLength': 320},
                },
                'quiet_system': {
                    'type': 'object',
                    'additionalProperties': False,
                    'required': ['ground', 'display', 'mark'],
                    'properties': {
                        'ground': {'type': 'string', 'minLength': 8, 'maxLength': 220},
                        'display': {'type': 'string', 'minLength': 8, 'maxLength': 220},
                        'mark': {'type': 'string', 'minLength': 8, 'maxLength': 220},
                    },
                },
            },
        },
        'page_blueprint': {
            'type': 'array',
            'minItems': 1,
            'maxItems': 50,
            'items': {
                'type': 'object',
                'additionalProperties': False,
                'required': [
                    'page',
                    'role',
                    'weight',
                    'intent',
                    'visual_idea',
                    'structural_device',
                    'rejected_layout',
                    'rejected_palette',
                    'color_plan',
                    'research_needs',
                ],
                'properties': {
                    'page': {'type': 'integer', 'minimum': 1},
                    'role': {
                        'type': 'string',
                        'enum': [
                            'cover',
                            'opener',
                            'evidence',
                            'mechanism',
                            'comparison',
                            'story',
                            'rest',
                            'closing',
                        ],
                    },
                    'weight': {'type': 'string', 'enum': ['peak', 'working', 'rest']},
                    'intent': {'type': 'string', 'maxLength': 360},
                    'visual_idea': {'type': 'string', 'maxLength': 700},
                    'image_prompt_seed': {'type': 'string', 'maxLength': 420},
                    'structural_device': {'type': 'string', 'maxLength': 320},
                    'rejected_layout': {'type': 'string', 'maxLength': 260},
                    'rejected_palette': {'type': 'string', 'maxLength': 260},
                    'color_plan': {'type': 'string', 'maxLength': 220},
                    'research_needs': {'type': 'string', 'maxLength': 320},
                },
            },
        },
        'outside_reference_directions': {
            'type': 'array',
            'minItems': 2,
            'maxItems': 4,
            'items': {'type': 'string', 'maxLength': 360},
        },
        'vault_inspirations': {
            'type': 'array',
            'minItems': 0,
            'maxItems': 2,
            'items': {
                'type': 'object',
                'additionalProperties': False,
                'required': ['case_id', 'target_pages', 'how_to_adapt'],
                'properties': {
                    'case_id': {'type': 'string', 'maxLength': 120},
                    'target_pages': {
                        'type': 'array',
                        'minItems': 1,
                        'maxItems': 8,
                        'items': {'type': 'integer', 'minimum': 1},
                    },
                    'how_to_adapt': {'type': 'string', 'maxLength': 280},
                },
            },
        },
        'critique_checkpoints': {
            'type': 'array',
            'minItems': 1,
            'maxItems': 6,
            'items': {
                'type': 'object',
                'additionalProperties': False,
                'required': ['after_page', 'pages', 'mode', 'focus'],
                'properties': {
                    'after_page': {'type': 'integer', 'minimum': 1},
                    'pages': {
                        'type': 'array',
                        'minItems': 1,
                        'maxItems': 6,
                        'items': {'type': 'integer', 'minimum': 1},
                    },
                    'mode': {'type': 'string', 'enum': ['async', 'sync']},
                    'focus': {'type': 'string', 'maxLength': 240},
                },
            },
        },
    },
}


def build_director_prompt(request, attachment_notes='', language='the deck language', *, case_vault_summary=''):
    """Build the pre-research Art Director Brief prompt for Neon."""
    req_json = json.dumps(
        {k: request.get(k) for k in ('title', 'brief', 'style', 'pages', 'language', 'mode') if request.get(k) is not None},
        ensure_ascii=False,
        indent=2,
    )
    pages = request.get('pages')
    page_rule = (
        f'Generate exactly {pages} entries in page_blueprint (page 1 through {pages}).'
        if isinstance(pages, int) and pages > 0
        else 'Generate a tight, well-paced page_blueprint matching the brief.'
    )
    attachments = f'\nSupplied attachments summary:\n{attachment_notes}\n' if attachment_notes else ''
    vault_block = (
        '\nCurated Design Case Vault index (strictly optional — default `[]`; pick at most 1–2 entries into '
        '`vault_inspirations` ONLY when a case brings a genuinely rare structural fit. NEVER fall back on the same '
        'vault layout like full-bleed + side gradient + thin ruler as a house skin across unrelated topics—prioritize '
        'fresh original concepts and live outside design references first):\n'
        + case_vault_summary.strip() + '\n'
    ) if case_vault_summary and case_vault_summary.strip() else ''
    return f'''You are the Lead Creative & Art Director for an award-caliber presentation studio.
Your engineering partner (an implementation model) handles factual verification, live web & design-archive research, native OOXML/DrawingML layout, typography measurement, click animations, and rendering.

Your mission is NOT to play it safe and produce a merely "tidy, error-free" slide deck. An unremarkable deck that breaks no rules still fails. Your mission is **original art direction, visual imagination, conceptual wit, and genuine artistic expression** rooted deeply in this specific subject—so the audience feels *"a real creative mind made this, and I will remember how it looked."*

Write all human-readable fields in {language} (keep proper names, code, and hex values verbatim).

User request:
{req_json}
{attachments}{vault_block}
Creative mandate & guardrails:
1. **Invent an unmistakable `core_concept` & visual world FIRST**:
   - Start from the soul of THIS topic, audience, occasion, and viewing room (bright reading room vs. dim auditorium/stage vs. product showroom vs. classroom vs. lively social gathering).
   - **`core_concept`**: Articulate ONE original, topic-born visual thesis, metaphor, or artistic point of view that unifies the deck (drawn from its real artefacts, craft tradition, architecture, cinema, print publications, instruments, or sensory texture—never a hollow phrase like "clean minimalist layout" or "modern professional"). Ask: *If an acclaimed graphic designer, exhibition curator, or publication art director (e.g. Pentagram, The Pudding, Dieter Rams, Kinfolk, GO OUT, Swiss technical monograph, museum catalog) were commissioned for THIS brief, what surprising, deeply fitting visual idea would they invent?*
   - **Originality across every genre**: Expressiveness adapts to the genre rather than vanishing in serious topics—a lecture/paper can feel thrilling through ingenious visual intuition, spatial schematics, bold typographic tension, and crisp Swiss/Tufte diagram craft; a product launch through dramatic scale, kinetic cropping, and tactile material contrast; a live talk or personal story through cinema, poetry, unexpected metaphor, and emotional pacing.
   - `feeling` names genuine human emotion/atmosphere (e.g. 烟火暖意、敬畏、惊奇、屏息、顿悟、笃定、松弛愉悦), never generic style adjectives.
   - `wrong_looks` names both AI-template clichés AND the "competent-but-boring" safe version that would drain life from this topic.
2. **Dedicated Color Workflow — REJECT cliché/AI palettes BEFORE deriving (`visual_direction`)**:
   - Match `register` (`restrained` / `standard` / `expressive` / `celebratory`) honestly—do not artificially downgrade lively, narrative, cultural, or showcase topics to timid conservatism.
   - **Step 2a (`rejected_palettes`, 2–3 concrete rejections)**: Explicitly discard the most mediocre and AI-default palettes for this topic and WHY—specifically avoid reflexively recycling **warm-cream/ivory paper (`#F5F2EC`/`#F5F3ED`) + pale beige/sage card fills + slate-navy & burnt-terracotta**, dusty teal/sage, default navy+orange tech templates, purple-blue gradients, dark-neon glow, or charcoal+crimson clichés.
   - **Step 2b (`allow_warm_ground`, default `false`)**: Set `true` ONLY when this specific subject has an unmistakable, concrete reason (e.g. archival parchment, sunlit culinary editorial, warm film stock—never vague "friendly/warm").
   - **Step 2c (`palette_hex` + `palette_rationale` + `surface_and_palette`)**: Derive a brave, cohesive, high-contrast palette from THIS subject's real world (light, objects, materials, photography), to be refined once real external visuals are curated.
   - **`signature_devices` & `quiet_system`**: Invent fresh recurring visual devices tailored to *this* deck—do **NOT** automatically reuse "1pt ruler line + single-side dark gradient scrim" on every unrelated deck unless that geometry specifically belongs to this subject!
3. **Design memorable peak pages, bold visual variety & per-page dual rejection (`page_blueprint`)**:
   - {page_rule}
   - **1–3 unforgettable `peak` showcase pages** (scale to deck length—1 peak on a 1–3 slide deck, 2–3 on fuller decks): Give your peak pages genuine artistic ambition and visual surprise—unexpected scale contrast, typographic drama, figure-ground tension, tactile artefact composition, layered photographic framing, conceptual visual metaphors, or ingenious bespoke diagrams (your engineer can drop to raw native DrawingML / OOXML whenever helper primitives aren't expressive enough!). Do NOT settle for uniform "left text + right photo" or "top title + 3 thin hairline rows" across the whole deck.
   - **Rhythm & polarity**: Vary composition, focal scale, density, and visual energy across consecutive slides (`peak` / `working` / `rest`). Keep cover-to-body mood and lighting cohesive (never open with a moody cinematic cover and abruptly snap into bright pastel/beige consulting matrices).
   - **Per-page dual rejection (REQUIRED on EVERY page row)**:
     - `rejected_layout`: name the mediocre / typical AI layout you reject for this page (e.g. 3 equal pale-tinted cards, plain title + 01/02/03 hairline list, safe symmetric 50/50 split, bare single-sentence slide).
     - `rejected_palette`: name the mediocre / typical AI color/surface habit you reject on this page (e.g. pale beige cards on cream, muted dusty-teal pills, glowing neon borders, dark cover flipping to pastel body).
     - `color_plan`: concrete ground, ink, and accent assignment for this page.
   - **One cohesive visual world & active art-direction for imagery (`image_prompt_seed`)**:
     - Give every slide purposeful visual craft—no flat solid-color slides holding only an isolated sentence (`bare_slide`).
     - Keep visual medium and lighting cohesive (never mash real documentary photography directly next to clashing oversaturated warm-yellow AI storybook drawings, waxy AI faces, glass prisms, or crude primitive-shape pictograms).
     - **Use `image_prompt_seed` actively when it elevates art direction**: Don't force yourself to settle for mundane stock photos when a slide calls for an evocative bespoke visual! Whenever a cohesive studio still-life, macro sensory shot, conceptual photographic metaphor, editorial collage, architectural lighting study, technical cutaway, or unified art medium (e.g. printmaking, paper-cut, gouache, risograph—consistent across its role in the deck) will make the page extraordinary, write a crisp, art-directed `image_prompt_seed` (lighting, lens/texture, framing, negative space for type, palette alignment). Leave empty only for slides driven by authentic supplied/real-world evidence photos or pure native vector/data craft.
     - Non-commercial personal use: prefer the strongest clean fitting imagery (skip only visible stock watermarks); do not waste turns hunting CC badges or stamping redundant `"AI 生成 / 生成示意"` captions on slides.
   - `research_needs`: Specify exact verified facts/numbers, real examples, and distinct photography/visual leads (never invent unverified facts—flag what needs verification).
4. **Live outside reference search directions (`outside_reference_directions`)**:
   - Remember: you are writing this initial blueprint *before* seeing external reference images—and in Turn 2 curation you will inspect real captured pages/pins and **upgrade** these ideas with your eyes open!
   - Propose 2–4 sharp, non-generic search directions across real design archives (`Pinterest`, `Fonts In Use`, `The Pudding`, `Information is Beautiful Awards`, `Designspiration`, `BP&O`, `The Brand Identity`, `Minimalissimo`, `AIGA Eye on Design`, `Siteinspire`, `BestPitchDeck`, plus domain-authentic publications/exhibitions)—naming exact styles, eras, or graphic movements and which target pages each will inspire.
5. **Schedule lean mid-production critique checkpoints (`critique_checkpoints`)**:
   - Minimize round-trip overhead while gating both **creative ambition** and **craft accuracy** early:
     - For `<= 6` pages: **2 checkpoints** (`[1, 2]` `async` after page 2, `[3..N]` `sync` after last page).
     - For `7–12` pages: **3 checkpoints** (`[1, 2]` `async` after cover+first body page, `[3..mid]` `async` at midpoint, `[mid+1..N]` `sync` after last page; each group `<= 6` pages).
     - For `13+` pages: **3–4 checkpoints** (each group `<= 6` pages; for 20+ page decks, up to 4–5 checkpoints keeping each group `<= 6` pages).
   - **Set `mode: "async"` on all intermediate checkpoints** and **`mode: "sync"` on the final checkpoint**.
   - Every entry must have ascending `after_page`, all `pages <= after_page`, and a concrete `focus` that checks BOTH **whether peak creative ideas actually came alive (not flattened into plain boxes/tables!)** AND objective geometry/contrast/data honesty.

Be vivid, concrete, and executable in `core_concept`, `signature_devices`, and `visual_idea` (skip generic filler words; give your engineer real artistic direction to build!). Return ONLY the JSON object matching the provided schema.'''


CURATION_SCHEMA = {
    'type': 'object',
    'additionalProperties': False,
    'required': ['selected', 'rejected', 'refined_palette'],
    'properties': {
        'selected': {
            'type': 'array',
            'minItems': 1,
            'maxItems': 8,
            'items': {
                'type': 'object',
                'additionalProperties': False,
                'required': ['id', 'file', 'role', 'target_pages', 'why', 'decision', 'principle', 'migrations'],
                'properties': {
                    'id': {'type': 'string', 'maxLength': 16},
                    'file': {'type': 'string', 'maxLength': 260},
                    'role': {'type': 'string', 'enum': ['reference_design', 'hero_photo', 'visual_evidence']},
                    'target_pages': {
                        'type': 'array',
                        'minItems': 1,
                        'maxItems': 12,
                        'items': {'type': 'integer', 'minimum': 1},
                    },
                    'why': {'type': 'string', 'maxLength': 280},
                    'realism_verdict': {
                        'type': 'string',
                        'enum': ['convincing', 'some_tells', 'obviously_generated', 'not_applicable'],
                    },
                    'realism_tells': {
                        'type': 'array',
                        'maxItems': 5,
                        'items': {'type': 'string', 'maxLength': 140},
                    },
                    'decision': {'type': 'string', 'maxLength': 300},
                    'principle': {'type': 'string', 'maxLength': 300},
                    'migrations': {
                        'type': 'array',
                        'minItems': 0,
                        'maxItems': 3,
                        'items': {
                            'type': 'object',
                            'additionalProperties': False,
                            'required': ['distance', 'roles', 'page'],
                            'properties': {
                                'distance': {'type': 'string', 'enum': ['near', 'middle', 'far']},
                                'roles': {'type': 'string', 'maxLength': 400},
                                'page': {'type': 'string', 'maxLength': 600},
                                'risk': {'type': 'string', 'maxLength': 200},
                            },
                        },
                    },
                },
            },
        },
        'rejected': {
            'type': 'array',
            'minItems': 0,
            'maxItems': 16,
            'items': {
                'type': 'object',
                'additionalProperties': False,
                'required': ['id', 'reason'],
                'properties': {
                    'id': {'type': 'string', 'maxLength': 16},
                    'reason': {'type': 'string', 'maxLength': 200},
                },
            },
        },
        'refined_palette': {
            'type': 'object',
            'additionalProperties': False,
            'required': ['background', 'text', 'muted', 'primary', 'accent', 'rationale'],
            'properties': {
                'background': {'type': 'string', 'pattern': '^[0-9A-Fa-f]{6}$'},
                'text': {'type': 'string', 'pattern': '^[0-9A-Fa-f]{6}$'},
                'muted': {'type': 'string', 'pattern': '^[0-9A-Fa-f]{6}$'},
                'primary': {'type': 'string', 'pattern': '^[0-9A-Fa-f]{6}$'},
                'accent': {'type': 'string', 'pattern': '^[0-9A-Fa-f]{6}$'},
                'rationale': {'type': 'string', 'maxLength': 360},
            },
        },
        'blueprint_upgrades': {
            'type': 'array',
            'minItems': 0,
            'maxItems': 6,
            'items': {
                'type': 'object',
                'additionalProperties': False,
                'required': ['page', 'inspired_by', 'upgraded_idea'],
                'properties': {
                    'page': {'type': 'integer', 'minimum': 1},
                    'inspired_by': {'type': 'string', 'maxLength': 120},
                    'upgraded_idea': {'type': 'string', 'maxLength': 560},
                },
            },
        },
    },
}


def build_curation_prompt(candidates, *, goal='', deck_style=None, director_brief=None, language='the deck language', persistent=False):
    """Build the Contact-Sheet Curation & Batch Borrowing prompt for Turn 2."""
    cand_lines = []
    for item in candidates:
        parts = [f"{item['id']} | file={item['file']}"]
        if item.get('label'):
            parts.append(f"label={item['label']}")
        if item.get('role'):
            parts.append(f"hint_role={item['role']}")
        if item.get('target_pages'):
            parts.append(f"target_pages={item['target_pages']}")
        cand_lines.append(' - ' + ' | '.join(parts))
    context_note = ''
    if not persistent:
        blocks = []
        if isinstance(director_brief, dict) and director_brief:
            slim = {k: director_brief[k] for k in ('occasion', 'audience', 'feeling', 'wrong_looks', 'visual_direction') if k in director_brief}
            blocks.append('Deck Art Director Brief:\n' + json.dumps(slim, ensure_ascii=False))
        if isinstance(deck_style, dict) and deck_style:
            blocks.append('Current deck-style.json:\n' + json.dumps(deck_style, ensure_ascii=False))
        if blocks:
            context_note = '\n\n' + '\n\n'.join(blocks)
    goal_line = f'\nCuration goal: {goal.strip()}\n' if goal and goal.strip() else ''
    return (
        'You are the Art Director reviewing numbered contact sheet(s) of candidate reference works, templates, '
        'and photographic imagery gathered for this deck.\n'
        f'Write human-readable notes in {language} (keep ids, file paths, and hex values exact).\n'
        + goal_line
        + '\nCandidate manifest (exact id -> task-relative file):\n'
        + '\n'.join(cand_lines)
        + context_note
        + '\n\nInspect EVERY numbered tile on the attached contact sheet(s) carefully and do FIVE things in ONE pass:\n'
        '1. **Curate ruthlessly (`selected` vs `rejected`) — favor real outside design works over generic templates**: '
        'Pick the strongest 2–7 candidates that genuinely spark fresh visual craft (editorial layouts, posters, data stories, '
        'Pinterest / Fonts In Use / Pudding / BP&O captures, evocative photography, or crisp scientific figures). '
        'Prefer distinctive external design specimens over bland built-in slide templates whenever available. '
        'Reject generic stock, watermarked/cluttered templates, AI-plastic visuals, or off-tone pieces with one concrete reason.\n'
        '2. **Translate design references immediately**: For EVERY selected item with `role: "reference_design"`, write '
        'its exact non-obvious `decision` (what an ordinary slide would NOT dare do), subject-free structural `principle`, '
        'and ALL THREE concrete `migrations` (`near`, `middle`, `far` with `roles`, `page`, and `risk`) tailored to '
        '`target_pages`. Data-fidelity & shape-fit red line: verify the borrowed geometry fits the real data shape without '
        'inverting quantitative values. For `hero_photo` or `visual_evidence`, specify bold framing/crop/type-meets-image '
        'treatment in `decision` and `principle` (you may leave `migrations` as `[]`).\n'
        '3. **Check photographic realism in this same pass**: For every selected `hero_photo` or `visual_evidence` '
        'candidate meant to read as a photograph (especially generated images), set `realism_verdict` (`convincing`, '
        '`some_tells`, or `obviously_generated`) and list concrete visible tells in `realism_tells` (empty list if '
        'convincing). Use `realism_verdict: "not_applicable"` and `realism_tells: []` for posters, templates, or '
        'scientific schematics.\n'
        '4. **Derive `refined_palette` from the topic and REAL selected visuals (anti-AI color gate)**: Choose confident, '
        'high-contrast, subject-authentic 6-digit hex codes (`background`, `text`, `muted`, `primary`, `accent`) and confirm '
        'they do **NOT** slip back into `visual_direction.rejected_palettes` or generic AI defaults (unmotivated warm-cream '
        '`#F5F2EC` + navy & terracotta, dusty teal/sage, purple-blue gradients, muddy low-contrast schemes). Keep '
        'cover-to-body lighting and temperature unified with the ACTUAL selected hero photo. Keep `muted` legible at '
        '4-meter projection distance, and reject any image whose visual medium clashes with the deck.\n'
        '5. **Design with your eyes open (`blueprint_upgrades`, 0–6 entries)**: Your Turn-1 `design-brief.json` was written '
        '*blind* before seeing these real references and photographs. Now that the actual visual sparks are in front of you, '
        'sharpen and **elevate** up to 6 key/peak pages (or skip with `[]` if none add value on a tiny/strictly scoped deck) '
        'whose initial idea now looks too safe or generic—cite selected `#id`(s) from `selected` (`inspired_by`) and describe '
        'the exact upgraded composition, typographic tension, artefact craft, or bespoke visual concept (`upgraded_idea`) the '
        'engineer should build instead!\n'
        'Use the exact `id` and `file` strings from the candidate manifest above. Return ONLY the JSON object.'
    )


def build_persistent_critique_prompt(
    *,
    pages,
    checkpoint_focus='',
    plans='',
    borrowing_principles='',
    style='',
    references='',
    upcoming_pages='',
    unclosed_fixes='',
    collage_mode=False,
    language='the deck language',
    fonts='',
):
    """Compact delta critique prompt for an active persistent ArtDirectorSession.

    Avoids resending the entire deck brief and static manifesto; relies on session memory
    for deck world/rhythm and adds AHEAD_TIP guidance for upcoming pages.
    """
    sections = [
        f'MID-BUILD CHECKPOINT ({pages}) — Continuing our active Art Director session for this deck.',
        f'Write in {language}. Judge ONLY the newly attached render pixels below (any plan/style text is intent, not proof).',
    ]
    if collage_mode:
        sections.append(
            'IMAGE LAYOUT: Multiple slides are packed into high-resolution labeled collage tile(s) (`PAGE N`). '
            'Call read_file on all listed image file(s) in ONE parallel turn and inspect every `PAGE N` tile carefully.'
        )
    if references:
        sections.append(references.strip())
    if checkpoint_focus:
        sections.append(checkpoint_focus.strip())
    if borrowing_principles:
        sections.append(borrowing_principles.strip())
    if style:
        sections.append(style.strip())
    if plans:
        sections.append(plans.strip())
    if unclosed_fixes:
        sections.append(
            'EARLIER CHECKPOINT FIX_NOW ITEMS TO VERIFY CLOSED (check if any remain unfixed on visible pages or '
            'need closure before export):\n' + unclosed_fixes.strip()
        )
    if upcoming_pages:
        sections.append(f'UPCOMING PAGES THE AUTHOR IS ABOUT TO BUILD NEXT:\n{upcoming_pages.strip()}')
    sections.append(
        'Judge EVERY page as an ambitious Art Director — NOT a timid copy-editor. **"Clean and error-free" is only a 7/10 '
        'baseline, NEVER an 8+.** (Scale: `6` = draft OR safe/timid page that flattened a bold idea into plain boxes/lists; '
        '`7` = clean, usable, error-free, but predictable/forgettable; `8` = genuinely authored craft with real visual '
        'invention, tension, emotional resonance, and memorable peak presence; `9+` = award-caliber).\n'
        'Check these four essentials:\n'
        '- **Idea fidelity & anti-mediocrity (CRITICAL)**: Did the engineer actually realize the bold `visual_idea`, '
        '`signature_devices`, borrowed reference principle, or `blueprint_upgrades` planned for this page—OR did they chicken '
        'out and flatten it into a plain rectangular box, safe 50/50 split, or generic thin-line bullet list? If a peak page '
        'feels timid or watered down, issue a concrete `FIX_NOW` showing ONE daring compositional, typographic, visual, or '
        'native-OOXML upgrade (they can use raw DrawingML `op: "xml"` / `lxml` or bespoke art whenever helpers fall short).\n'
        '- **Style, imagination & empathy fit**: Does the palette, imagery, craft depth, and voice feel unmistakably invented '
        'for THIS audience and viewing room—never slick AI-default templates, recycled house skins, or cold stock flatness?\n'
        '- **Visual hierarchy, rhythm & real visuals**: Flag walls of dense text, bare empty single-sentence slides, tiny crude '
        'primitive-shape icons acting as the sole focal point, synthetic-looking AI people, or consecutive slides wearing the '
        'same layout skeleton when their jobs differ.\n'
        '- **Data fidelity, geometry & contrast**: Flag any metaphor/scale contradicting actual numbers, thin slanted pinching '
        'arrows, label-vs-tick collisions, misaligned headers/footers, or low-contrast text floating over busy photos.\n'
        'Verify actual rendered pixels against saved `page_plan` rejections (`average` layout AND `rejected_palette` colors).\n\n'
        'Reply concisely in this exact structure (skip empty praise; 1–2 concrete sentences per bullet; target <= 550 words):\n'
        'VERDICT: pass | revise\n'
        'DECK DIRECTION: 1–2 sentences on creative personality, palette, emotional pull, and whether peak pages truly stand out.\n'
        'For each rendered page:\n'
        '- PAGE <N> (<score>/10): GLANCE (3s takeaway & eye path) | CRAFT_CHECK (alive & inventive vs. safe/flattened?) | KEEP (1 thing to preserve).\n'
        '- FIX_NOW (0–4 numbered executable changes naming exact object/region, exact edit, and visible artistic/craft result; push timid 6–7 peak pages toward memorable craft; write "None" only if already >= 8/10).\n'
        'AHEAD_TIP: 1–2 bold, specific art-direction pushes for UPCOMING pages (unexpected scale, visual metaphor, spatial tension, or richer native craft).'
    )
    if fonts:
        sections.append(f'Fixed constraints: fonts available ({fonts}); keep slides native and editable.')
    return '\n\n'.join(sections)


def build_advisor_prompt(page_job, content, *, deck_style=None, director_brief=None):
    """Build the context-aware Borrowing Advisor prompt for design_study._migrate."""
    context_blocks = []
    if isinstance(deck_style, dict) and deck_style:
        slim_style = {
            k: deck_style[k]
            for k in ('register', 'colors', 'type', 'quiet_system', 'devices')
            if k in deck_style
        }
        context_blocks.append(
            'Deck visual language (deck-style.json — keep migrations harmonious with this world unless the principle intentionally breaks it for a peak page):\n'
            + json.dumps(slim_style, ensure_ascii=False)
        )
    if isinstance(director_brief, dict) and director_brief:
        slim_brief = {
            k: director_brief[k]
            for k in ('occasion', 'audience', 'feeling', 'wrong_looks')
            if k in director_brief
        }
        vd = director_brief.get('visual_direction')
        if isinstance(vd, dict):
            slim_brief['visual_direction'] = {
                k: vd[k]
                for k in ('register', 'surface_and_palette', 'signature_devices')
                if k in vd
            }
        if slim_brief:
            context_blocks.append(
                'Deck Art Director Brief (design-brief.json):\n'
                + json.dumps(slim_brief, ensure_ascii=False)
            )
    deck_context = ('\n\n' + '\n\n'.join(context_blocks) + '\n') if context_blocks else ''
    return (
        'You are a demanding Design Director helping an author borrow a distinctive visual decision from a reference '
        'work without copying its template or subject.\n'
        'The attached picture is the reference work.\n'
        'Target page job: ' + page_job.strip() + '\n'
        "Target page's actual content: " + (content.strip() or '(not supplied)')
        + deck_context + '\n'
        'Work in three disciplined steps:\n'
        '1. **Decision**: Inspect the reference pixels closely and name the ONE specific compositional, typographic, '
        'colour-seam, scale, or framing move that a competent but ordinary version of the same work would NOT have '
        'made. Reject generic labels ("clear hierarchy", "good whitespace", "big image beside text") — if the sentence '
        'could describe any tidy slide, look deeper until you find the actual structural tension or inversion.\n'
        '2. **Principle**: Distill that decision into ONE crisp, unforgettable structural relation with ZERO words '
        'from the reference\'s original subject. Keep it concrete enough to execute directly on a canvas (who carries '
        'the evidence, what bleeds/overlaps/inverts/scales, how type meets image).\n'
        '3. **Three migrations (`near`, `middle`, `far`)**:\n'
        '   - `near`: keeps the source\'s kind of visual object while replacing all content with the author\'s facts.\n'
        '   - `middle`: carries the exact same structural relation using an object native to the author\'s topic and '
        'harmonized with the deck\'s existing palette, register, and signature devices.\n'
        '   - `far`: only the pure principle survives in a fresh form this page has not used yet, fully native to '
        'this deck\'s visual language.\n'
        'For each migration, specify exact `roles` (who plays each part from the reference), concrete `page` '
        'execution (exact region, scale/proportion, colour token or treatment, crop/bleed, type placement), and the '
        'real readability `risk` to watch out for. Data-fidelity & shape-fit override visual metaphor: never distort bar '
        'heights, widths, or scales in a way that contradicts the slide\'s actual numbers; if a poster\'s local motif '
        'conflicts with the data shape, keep its grid/alignment/whitespace discipline and explicitly drop the conflicting '
        'motif. Be concrete to THIS content; a migration that fits any slide is useless.'
    )


CRITIQUE_PROMPT_TEMPLATE = '''# Role & Task
You are a demanding art director inspecting rendered slides ({pages}). Judge only the attached pixels (any design sheet below states intent, not proof).

The deck: {brief}

{references}{checkpoint_focus}{borrowing_principles}{director_brief}{style}{deck_plan}{plans}<principles>
- **Creative ambition, idea fidelity & anti-AI originality**: Judge whether the deck shows **genuine imagination, conceptual ingenuity, and artistic craft**—not merely safe, error-free tidiness—for restrained genres and expressive genres alike. Check whether rendered pixels honored the deck's `core_concept`, `blueprint_upgrades`, and each page's `page_plan` rejections (`average` layout AND `rejected_palette` colors). **Catch flattened ideas**: if a planned peak page or inventive device was watered down into a plain rectangular table, timid 50/50 split, or generic thin-line bullet list, call it out and give a concrete bolder move! Flag AI defaults (unmotivated warm-cream `#F5F2EC` + pale tinted card boxes + slate-navy/terracotta or dusty sage/teal, purple-blue gradients, muddy low-contrast palettes), abrupt **cover-to-body mood/brightness whiplash**, or conflicting mixed media (real documentary photo + clashing warm-yellow AI storybook drawings). Reserve `8+` for genuinely memorable, authored craft (`7` = tidy & error-free but forgettable).
- **No AI slop, bare slides, dead voids, formatting breaks, or ugly arrows**: Flag **bare/empty slides** (`bare_slide`: flat solid-color canvas holding only an isolated sentence or two, with or without a tiny accent dash), generic consulting/SaaS template flatness on emotional/live talks (3-column summary grids, uniform flat pale-tinted text rectangles impersonating diagrams, identical card grids, repeated split skeletons), unrelated abstract props (glass prisms, glowing wires), waxy AI portraits, primitive-shape pictograms, visible stock watermarks, redundant `"AI 生成 / 生成示意"` caption stamps or forced CC-license footers, **objective formatting breaks** (column header misaligned with its data column, accidental inconsistent indentation, chart label colliding with axis ticks or placed on the wrong side of a reference line, footer baseline drift), unfinished half-width diagrams leaving a dead empty side (`lopsided_band`), and thin (`< 2pt`) slanted converging straight arrows (`diagonal_thin_connector` → orthogonal `elbow` bends or bold `>= 2pt` clear arrows).
- **Authentic visuals & borrowing**: For organic/figurative subjects, use real photographs, authentic scientific figures, or fitting illustrations—never crude hand-drawn Bezier shapes. If APPLIED BORROWING PRINCIPLES are listed, verify whether the structural relation actually transferred (`transferred` / `partial` / `generic`). Check contrast of all footers/labels over photos.
- **Hard constraints**: Font choice is open ({fonts}; script must match language—e.g. Japanese needs a Japanese face, never SimSun). Tinted or warm grounds are fine when set as the deck's declared background in `deck-style.json`. Slides stay native and editable. Do not invent factual content changes.
</principles>

<output_contract>
Write in {language}. Skip empty praise. {audience_check}
- Start with "DECK DIRECTION": is the register right for this occasion, topic, and audience? Keep or adjust what (2–3 sentences)?
- With three or more pages add "RHYTHM": how weight, focus, and density flow across the sequence (without forcing arbitrary dark slides on light-ground genres).
- For each page:
  - **GLANCE**: 3-second takeaway, eye path (1→2→3), and score `/10`.
  - **ASKS**: 2–4 concrete questions tied to visible regions of *this* page (not a boilerplate list), each answered with keep or a specific alternative.
  - **DETAIL**: one change that elevates fit/craft, and one generic default to remove (if any).
  - **KEEP**: one strength to preserve.
  - **FIX_NOW** (0–5 numbered executable instructions naming object/region, exact edit, and visible result; write `None` if ready).
</output_contract>
'''


def build_critique_prompt(
    *,
    pages,
    brief,
    references,
    language,
    style,
    deck_plan,
    audience_check,
    plans,
    fonts,
    director_brief='',
    checkpoint_focus='',
    borrowing_principles='',
):
    """Build the Design Conversation critique prompt while preserving unit-test contracts."""
    return CRITIQUE_PROMPT_TEMPLATE.format(
        pages=pages,
        brief=brief,
        references=references,
        checkpoint_focus=checkpoint_focus,
        borrowing_principles=borrowing_principles,
        director_brief=director_brief,
        language=language,
        style=style,
        deck_plan=deck_plan,
        audience_check=audience_check,
        plans=plans,
        fonts=fonts,
    )


def build_visual_review_addon(
    *,
    page_count,
    has_director_brief=False,
    is_agy_cli=False,
    collage_mode=False,
    incremental_summary='',
):
    """Supplemental visual-review craft lens for Neon visual review."""
    parts = [
        '\nINDEPENDENT VISUAL REVIEW LENS: First infer from `request.json` what style, viewing room (bright reading room '
        'vs. dim stage/salon vs. product keynote vs. casual daytime gathering), polarity, palette, and visual medium '
        'genuinely **fit** this specific task and audience. Check actual pixels (and any provided `surface_audit` '
        'warnings) for **AI-default taste**: flag unmotivated recycled warm-cream/beige '
        '`#F5F2EC` grounds + pale tinted card boxes + slate-navy & burnt-terracotta (or muted dusty teal/sage), '
        'purple-blue gradients, dark-neon glow, or muddy low-contrast themes; flag **cover-to-body mood/brightness '
        'whiplash** (e.g. dark moody cover snapping straight into bright beige/pastel consulting matrices); flag '
        'consulting/SaaS template flatness on emotional live talks (3-column summary grids, uniform flat tinted text '
        'rectangles impersonating diagrams); and flag conflicting mixed media (real documentary photo + oversaturated '
        'warm-yellow AI storybook drawings), waxy AI faces, glass prisms/glowing wires, primitive-shape pictograms, '
        'visible stock watermarks, and repeated photos across slides (incl. cover→closing). Classify plain text boxes '
        'and multi-column text lists honestly as `text_only`, NEVER `native_schematic: sufficient`. Do NOT demand '
        'CC-license footers or `"AI 生成 / 生成示意"` captions (non-commercial clean canvases; flag repetitive small-text '
        'AI/attribution stamps as a tell). Inspect every deterministic `layout_clues` flag against the pixels and treat '
        'objective defects as `required` (never downgrade to `suggestion`): **bare/empty single-sentence slides '
        '(`bare_slide`)**, **tight label/axis collisions (`text_near_collision`)** or labels on the misleading side of '
        'a gridline, **header-vs-column alignment breaks** and accidental edge/indentation slips, **footer baseline '
        'drift (`footer_baseline_drift`)**, **unfinished half-width diagrams leaving a dead empty side (`lopsided_band`)**, '
        'and **thin (`< 2pt`) slanted straight arrows or pinching diagonal arrows (`diagonal_thin_connector`)**. '
        'For **new decks** (on scoped edits or faithful recreations, follow the scoped fidelity criteria instead), '
        'do NOT award `8/8/8/8 ready` merely because a deck is tidy and bug-free! **`7` = clean, error-free, passes baseline '
        '`ready` when nothing is broken, yet safe and forgettable; `8+` requires unmistakable art direction, creative '
        'ingenuity, cohesive visual storytelling, and standout peak pages** (1 on a 1–3 slide deck, 2–3 on fuller decks) '
        'whose bold design ideas were actually realized rather than flattened into plain rectangular tables, timid 50/50 '
        'splits, or generic bullet rows. On new decks, if a deck shows recycled AI-default palette/template taste, flattened '
        'peak concepts that leave the whole deck dull and template-like (`visual_expression: 6`), bare empty slides, '
        'cover-to-body whiplash, or objective formatting breaks, return `needs_revision` with concrete `native_repair` '
        'actions (naming exact objects/regions and an inventive, executable upgrade). Score '
        '`reference_verdicts` as `transferred` when a reference\'s distinctive structural/spatial decision clearly elevates '
        'the page. Keep every JSON text field crisp and non-repetitive.'
    ]
    if has_director_brief:
        parts.append(
            'Compare the finished renders against the deck\'s stated occasion, audience feeling, and rhythm: verify '
            'that peak pages genuinely carry visual weight, working pages stay scannable, and consecutive pages do '
            'not collapse into repeated card grids or identical split skeletons.'
        )
    if is_agy_cli and collage_mode:
        parts.append(
            f'FAST COLLAGE INSPECTION ({page_count} pages): Attached labeled grid sheet(s) pack full-detail page '
            'tiles (`PAGE N` at 960×540) alongside overview/state/reference sheets (if incremental, see below). '
            'Call read_file on ALL listed isolated image files in ONE SINGLE PARALLEL TURN, inspect every '
            f'page 1–{page_count} attentively (do NOT skim later pages), and immediately emit the complete JSON verdict.'
        )
    elif is_agy_cli and page_count >= 7:
        parts.append(
            f'MULTI-PAGE INSPECTION DISCIPLINE ({page_count} pages): Inspect any attached page contact sheet '
            'first (when present) to judge deck-wide rhythm and skeleton repetition, then call read_file on EVERY '
            'individual full-size page image in clean parallel batches of 4–5 images (do NOT skim or skip later '
            f'pages 7–{page_count}) and inspect every attached reference image side by side with its target page '
            'before writing your JSON verdict.'
        )
    if incremental_summary:
        parts.append(
            incremental_summary.strip()
            + ' Output discipline on re-review: write full concrete detail ONLY for focus/changed/prior-open pages; '
            'keep every unchanged passing page to one terse clause so you do not regenerate long prose for untouched slides.'
        )
    return ' '.join(parts)

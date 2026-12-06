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
        'narrative_arc': {'type': 'string', 'maxLength': 900},
        'visual_direction': {
            'type': 'object',
            'additionalProperties': False,
            'required': [
                'register',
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
                    'items': {'type': 'string', 'maxLength': 220},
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
                    'intent': {'type': 'string', 'maxLength': 320},
                    'visual_idea': {'type': 'string', 'maxLength': 420},
                    'image_prompt_seed': {'type': 'string', 'maxLength': 320},
                    'structural_device': {'type': 'string', 'maxLength': 240},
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
        '\nCurated Design Case Vault index (optional — pick 0–2 entries into `vault_inspirations` ONLY if one '
        'genuinely elevates a page here; never force-fit a case to the wrong tone):\n'
        + case_vault_summary.strip() + '\n'
    ) if case_vault_summary and case_vault_summary.strip() else ''
    return f'''You are the Creative & Editorial Art Director for a high-craft PowerPoint production team.
Your engineering partner (an implementation model) will handle factual verification, web/library research, native OOXML layout, typography measurement, click animations, and rendering. Your job is what separates an authored editorial presentation from a generic AI slide deck: decode the user's true intent, establish an unmistakable visual world, design the narrative rhythm, give every page a distinct content-led visual premise, and schedule dynamic mid-production design checkpoints so quality is gated while building rather than patched only at the end.

Write all human-readable fields in {language} (keep proper names, code, and hex values verbatim).

User request:
{req_json}
{attachments}{vault_block}
Design standards to enforce:
1. **FIRST — Fit style, viewing room, and craft depth directly to this task (anti-AI defaults)**:
   - Before picking colors, layouts, references, or images, decide what visual style, surface polarity, density, emotional tone, and visual richness genuinely **fit** this specific subject, occasion, viewing room, and audience. **Appropriate fit and accomplished craft beat both generic AI templates and empty austerity.**
   - *Room-reality lens (judge each genre honestly—never reuse one house skin)*:
     - **Bright-room reading / analytical decks** (academic papers, earnings briefings, technical audits): crisp pure/neutral light grounds, sharp semantic contrast, authentic paper figures/tables/charts—never heavy dark pitch-deck slabs or muddy beige filler.
     - **Dim-room live talks & emotional storytelling** (TED talks, evening salons, personal essays): carry genuine human atmosphere and cohesive emotional weight from P01 through closing—do **NOT** open with a moody cover photo and snap into bright pastel/beige consulting matrices (3-column summary grids or flat pale-tinted text rectangles)! And do **NOT** fake immersion with empty single-sentence blank slides.
     - **Launches, hardware/products, lessons, outdoor/social & celebratory decks**: take color, light, texture, and energy from the actual subject (sleek studio hardware, fresh daylight, festival vibrancy, etc.).
   - `feeling` must name genuine human emotions or atmosphere (e.g. 温暖共鸣、好奇、屏息、顿悟、笃定、欢快), never empty style labels like "简洁高级" or "现代专业".
   - `wrong_looks` must name specific clichés, AI-template habits, or tone mismatches that would ruin *this* topic (e.g. bright pastel consulting grids on an intimate talk, generic beige paper + pale tinted cards + terracotta on a tech keynote, heavy dark pitch-deck styling on an academic paper).
2. **Dedicated Color Workflow — REJECT cliché/AI palettes BEFORE choosing (`visual_direction`)**:
   - Match `register` (`restrained` / `standard` / `expressive` / `celebratory`) honestly to the occasion and audience.
   - **Step 2a (`rejected_palettes`, 2–3 concrete rejections)**: explicitly name and discard the most mediocre and AI-default palettes for this topic and WHY they feel templated/wrong—specifically guard against automatically reusing **warm-cream/ivory/beige paper (`#F5F2EC` / `#F5F3ED`) + pale beige/sage card fills + slate-navy & burnt-terracotta**, muted dusty teal/sage, default navy+orange tech templates, purple-blue gradients, dark-neon glow, or dark-charcoal + crimson clichés across unrelated briefs.
   - **Step 2b (`allow_warm_ground`, default `false`)**: warm cream/beige paper is one of the strongest AI-generated tells. Set `allow_warm_ground: false` (`warm_ground_reason: ""`) by default; set `true` ONLY when this specific subject has an unmistakable, concrete reason (never vague excuses like "warm and friendly").
   - **Step 2c (`palette_hex` + `palette_rationale` + `surface_and_palette`)**: derive a distinct, subject-grounded, high-contrast palette from the real world of THIS topic (its actual environment, objects, light, or photography), noting colors will be refined once real visuals/references are curated.
   - Choose `signature_devices` and `quiet_system` (`ground`, `display`, `mark`, each >= 8 characters) that match the chosen style.
3. **Choreograph natural narrative rhythm & per-page dual rejection (`page_blueprint`)**:
   - {page_rule}
   - Plan genuine pacing across `weight` (`peak` / `working` / `rest`), density, scale, and layout structure so consecutive slides do not look mechanically identical when their jobs differ. Shift polarity only when the story genuinely calls for it—never insert arbitrary dark slides on a naturally light analytical deck, and never break cover-to-body mood unity.
   - **Per-page dual rejection (REQUIRED on EVERY page row)**:
     - `rejected_layout`: name the mediocre / typical AI layout you explicitly reject for this page (e.g. 3 equal pale-tinted cards, generic left-title + 01/02/03 hairline list, flat textbook summary grid, bare single-sentence slide).
     - `rejected_palette`: name the mediocre / typical AI color or surface-fill habit you explicitly reject on this page (e.g. pale beige rectangle cards on cream ground, muted dusty-teal pills, glowing neon borders, dark cover flipping to bright pastel body).
     - `color_plan`: name this page's concrete ground, ink, and accent assignment (matching the deck's chosen visual world and cover-to-body unity).
   - **No bare/empty slides & one cohesive visual world (`image_prompt_seed`)**: Give every planned page substantive visual design and content—never plan a flat solid-color page carrying only an isolated sentence. Keep the deck's visual medium, brightness discipline, and color temperature cohesive from cover through closing—never mix gritty documentary photography with oversaturated warm-yellow painterly AI storybook drawings, waxy AI faces, or unrelated abstract props (glass prisms, glowing wires). Request enough fitting, high-resolution images in `research_needs` to support all visual pages planned. Leave `image_prompt_seed` empty unless a slide genuinely calls for a bespoke generated visual. Non-commercial local use: use clean fitting photos (skip only visible stock watermarks); do not waste effort hunting CC badges or adding AI-generated caption stamps on slides.
   - `research_needs` tells the engineer concretely what verified numbers, real examples, documentary photos, or authentic domain imagery to gather for that page (never invent unverified facts here — flag what needs verification).
4. **Outside reference search directions (`outside_reference_directions`)**:
   - Propose 2–4 concrete reference search directions beyond generic PowerPoint templates that genuinely match THIS topic's genre, mood, and viewing setting (covering layout/typography, data/diagrams, or photography/illustration as the deck actually needs).
   - Draw from whichever traditions and searchable archives fit best—editorial publications, data journalism (`The Pudding`, `Information is Beautiful Awards`), documentary photography, textbooks/scientific figures, cultural/event posters, `Pinterest`, `Designspiration`, `AIGA Eye on Design`, `Fonts In Use`, `BP&O`, `The Brand Identity`, `Minimalissimo`, `Siteinspire`, `BestPitchDeck`, etc.—and state which target pages each informs.
5. **Schedule lean mid-production critique checkpoints (`critique_checkpoints`)**:
   - Minimize Neon↔GPT round-trip overhead while still gating quality before defects propagate:
     - For `<= 6` pages: **2 checkpoints** (`[1, 2]` `async` after page 2, `[3..N]` `sync` after the last page).
     - For `7–12` pages: **3 checkpoints** (`[1, 2]` `async` after cover+first body page, `[3..mid]` `async` at midpoint, `[mid+1..N]` `sync` after the last page; each group `<= 6` pages).
     - For `13+` pages: **3–4 checkpoints** (4–5 pages per group, `<= 6` pages per group).
   - **Set `mode: "async"` on all intermediate checkpoints** so the engineer submits the finished group to the critic in the background and immediately keeps building the next page in parallel (zero idle waiting; feedback arrives asynchronously into the next turn!).
   - **Set `mode: "sync"` on the final checkpoint** (after the last page) so all remaining pages and earlier async critiques resolve before `candidate_save`.
   - Every entry must have `after_page` ascending, all `pages` values `<= after_page`, and a concrete `focus` naming the exact risks to verify for that group (e.g., cover-to-body light unity, borrowing principle transfer, data-vs-geometry honesty, diagram leader-line clarity, footer contrast on full-bleed photography).

Keep every JSON field concise and concrete (1–2 crisp sentences per field; zero essay padding). Return ONLY the JSON object matching the provided schema.'''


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
        + '\n\nInspect EVERY numbered tile on the attached contact sheet(s) carefully and do four things in ONE pass:\n'
        '1. **Curate ruthlessly (`selected` vs `rejected`)**: Pick only the strongest 2–6 candidates that genuinely '
        'elevate this deck (high photographic lighting/composition, real editorial/poster craft, or crisp scientific '
        'clarity). Reject generic stock photos, watermarked/cluttered templates, AI-plastic visuals, or off-tone pieces '
        'with one concrete reason per rejected id.\n'
        '2. **Translate design references immediately**: For EVERY selected item with `role: "reference_design"`, write '
        'its exact non-obvious `decision`, subject-free structural `principle`, and ALL THREE concrete `migrations` '
        '(`near`, `middle`, `far` with `roles`, `page`, and `risk`) tailored to `target_pages`. Data-fidelity & shape-fit '
        'red line: check that the reference geometry fits the target page\'s data shape; never let a borrowed motif '
        '(stepped heights, progressive bands, scale ratios) invert or contradict real quantitative values—explicitly drop '
        'any conflicting local graphic while keeping the reference\'s grid/alignment/whitespace logic. For `hero_photo` or '
        '`visual_evidence` items, state the exact framing/crop/gradient-veil treatment in `decision` and `principle` '
        '(you may leave `migrations` as `[]`).\n'
        '3. **Check photographic realism in this same pass**: For every selected `hero_photo` or `visual_evidence` '
        'candidate meant to read as a photograph (especially generated images), set `realism_verdict` (`convincing`, '
        '`some_tells`, or `obviously_generated`) and list concrete visible tells in `realism_tells` (empty list if '
        'convincing). Use `realism_verdict: "not_applicable"` and `realism_tells: []` for posters, templates, or '
        'scientific schematics.\n'
        '4. **Derive `refined_palette` from the topic and REAL selected visuals (anti-AI color gate)**: Choose clean, high-contrast, '
        'subject-authentic 6-digit hex codes (`background`, `text`, `muted`, `primary`, `accent`) and confirm they do **NOT** '
        'slip back into `visual_direction.rejected_palettes` or generic AI defaults (unmotivated warm-cream `#F5F2EC` + navy & '
        'terracotta, dusty teal/sage, purple-blue gradients, muddy low-contrast schemes). Keep cover-to-body light and color '
        'temperature unified with the ACTUAL selected hero photo (if the cover photo changed mood, adjust body palette to match!). '
        'Keep `muted` clearly legible at 4-meter projection distance, and reject any candidate image whose visual medium or tone '
        'clashes with the deck (e.g. warm-yellow AI storybook drawings beside real documentary photos).\n'
        'Keep every text field tight and actionable (1–2 crisp sentences). Use the exact `id` and `file` strings from '
        'the candidate manifest above. Return ONLY the JSON object.'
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
        'Judge EVERY page against what genuinely works for *this* specific occasion, theme, and audience '
        '(**appropriate fit always beats flashiness**; scale: 6 = working draft, 7 = usable with minor polish, '
        '8 = finished for this brief, 9+ = exemplary). For example, an academic paper shines through clean bright '
        'legibility and authentic figures, not forced dark pages; judge every other genre on its own terms.\n'
        'Check these essentials:\n'
        '- **Style & empathy fit**: Does the tone, palette, imagery, and copy voice genuinely connect with this '
        'audience (warm/human when the topic is personal, crisp/clear when analytical, bold when celebratory/launch)? '
        'Flag slick-but-distant stock/AI styling or off-tone palettes immediately.\n'
        '- **Clear visual hierarchy & real visuals**: Flag walls of dense text, genuinely unfinished emptiness, '
        'tiny crude icons acting as a slide\'s sole focal point, synthetic-looking generated people/scenes, or '
        'repetitive layouts across consecutive slides serving different jobs.\n'
        '- **Data fidelity & clean diagrams**: Flag any visual metaphor/height/scale that contradicts actual numbers, '
        'or messy/crossing leader lines and broken 0-click states.\n'
        'If saved page plans above include `average`, `form`, `visual_idea`, or `detail_watch`, verify the actual '
        'rendered pixels against them.\n\n'
        'Reply concisely in this exact structure (skip praise; 1 tight sentence per bullet; target <= 450 words total):\n'
        'VERDICT: pass | revise\n'
        'DECK DIRECTION: 1–2 sentences on whether the style, palette, emotional tone, and pacing fit the task and audience.\n'
        'For each rendered page:\n'
        '- PAGE <N> (<score>/10): GLANCE (3s takeaway & eye path) | FIT_CHECK (suits topic/audience & clear visual carrier?) | KEEP (1 thing to preserve).\n'
        '- FIX_NOW (0–4 numbered executable changes naming exact object/region, exact edit, and visible result; write "None" if already >= 8/10).\n'
        'AHEAD_TIP: 1–2 concrete tips for UPCOMING pages (pacing, visual variety, or tone fit—never forcing arbitrary dark breaks or style effects).'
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
- **First principle — fit, room reality & anti-AI palette/medium unity**: Judge whether the visual style, surface brightness, palette originality, imagery, design richness, and voice genuinely suit *this* occasion, topic, viewing room, and audience—for restrained genres and expressive genres alike. Check whether the slide honored its own `page_plan` rejections (`average` layout AND `rejected_palette` colors) instead of slipping back into cliché AI defaults (unmotivated warm-cream `#F5F2EC` + pale tinted card boxes + slate-navy/terracotta or dusty sage/teal, purple-blue gradients, muddy low-contrast palettes). Flag abrupt **cover-to-body mood/brightness whiplash** (e.g. dark moody cover → bright beige/pastel body) or conflicting mixed media (real documentary photo + warm-yellow AI storybook drawings).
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
        'Do NOT award `8/8/8/8 ready` when the deck shows recycled AI-default palette/template taste, bare empty slides, '
        'cover-to-body whiplash, or objective formatting breaks. Score `reference_verdicts` as `transferred` when a '
        'reference\'s structural/spatial decision clearly serves the page. Keep every JSON text field crisp and '
        'non-repetitive (1–2 tight sentences).'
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

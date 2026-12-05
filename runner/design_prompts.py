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
1. **Decode the real room and emotion (not style buzzwords)**:
   - `feeling` must name genuine human emotions or room atmosphere (e.g. 好奇、屏息、顿悟、温暖笃定、锋利紧迫), never empty style labels like "简洁高级" or "现代专业".
   - For celebratory/social occasions, name joyful human presence; for technical/academic/editorial talks, aim for the precision of Financial Times graphics, Swiss exhibition catalogs, Massimo Vignelli, or Kenya Hara — quiet does not mean plain.
   - `wrong_looks` must name specific clichés that would ruin THIS topic (e.g. "深蓝科技风配霓虹发光线条", "每页标题下放三张等宽浅灰卡片").
2. **Build one cohesive, NON-CLICHÉ visual world (`visual_direction`)**:
   - **HARD PALETTE BAN**: NEVER choose the generic AI default combination of **dark navy / slate blue (`#102030`–`#284565`) paired with orange / coral / vermilion (`#C84B20`–`#F07030`) on cool light grey**, and NEVER default to all-muted sage-green / dusty-blue boxes!
   - Derive `palette_hex` from the subject's real physical materials, light, or editorial print tradition (for example: crisp gallery white + true charcoal ink + deep forest/mineral green, or oxblood/burgundy, or cobalt/indigo WITHOUT orange, or obsidian + warm tungsten amber for nocturnal topics). Note explicitly in `surface_and_palette` that final `deck-style.json` colours will be refined during reference/photo curation so cover and body pages share one authentic light world.
   - Keep `allow_warm_ground=false` unless the subject truly earns a warm paper/editorial/museum/archival ground (and explain why in `warm_ground_reason`; otherwise set `warm_ground_reason` to `""`).
   - `signature_devices` and `quiet_system` (`ground`, `display`, `mark`, each >= 8 characters) must give ordinary/working pages subtle architectural craft (a shared hairline grid, oversized translucent section numeral, edge index tab, caption block, corner registration mark) instead of tinted rounded cards.
3. **Choreograph the deck as a sequence (`page_blueprint`)**:
   - {page_rule}
   - Plan genuine rhythm across `weight` (`peak` / `working` / `rest`): covers, core evidence/reveal pages, and closings carry peak weight; data/process pages work clearly; at least one deliberate rest/pause page lets a long deck breathe.
   - **Never repeat the same `structural_device` on consecutive pages.** Vary across full-bleed photographic/editorial bleed with linear gradient veil, centred hero object with leader annotations, asymmetric split with hairline ledger, world-anchored physical artifact (receipt, boarding pass, lab grid, proof sheet—only when tone fits!), chronological/causal ribbon, cropped documentary evidence with callouts, bold typographic statement with oversized metric, two-state visual contrast, etc.
   - **Medium discipline & English shot prompts (`image_prompt_seed`)**: Every `visual_idea` must specify the right medium. Organic/anatomical/biological/figurative subjects (brains, organs, faces, animals, scenes) MUST use real high-resolution photographs, authentic scientific/museum figures with editable native leader lines, or generated illustrations — **NEVER hand-drawn raw vector Bezier sketches**. Native OOXML vector drawing is strictly for geometric charts, clean schematics, timelines, axes, architectural lines, and crisp stylized flat artifacts. For key pages that need generated photography or custom illustration (cover, closing, atmospheric/still-life scenes), also populate optional `image_prompt_seed` with 1–2 crisp English photography/illustration prompt sentences specifying framing, light direction, physical materials, negative-space side for text, and shared recurring scene/fabric anchors across paired pages (e.g., same walnut headboard + wrinkled linen from night cover to morning close).
   - `research_needs` tells the engineer concretely what verified numbers, real examples, documentary photos, or authentic domain imagery to gather for that page (never invent unverified facts here — flag what needs verification).
4. **World-knowledge outside reference search directions (`outside_reference_directions`)**:
   - Use your deep knowledge of photography, painting, cinema, print magazines, exhibition posters, scientific illustration, and editorial design to propose 2–4 **concrete** reference search directions outside PowerPoint templates.
   - **Archetype coverage & semantic shape fit**: Cover ALL distinct visual archetypes in this deck (hero atmosphere/photography, quantitative data/chart layout, AND comparison/editorial text grid) so data and comparison pages start strong on Draft 1 instead of needing rework. Match each reference's geometric logic to the target page's data shape (e.g. progressive stepped motifs ONLY for monotonically rising/cumulative progressions, never for up-and-down experimental comparisons).
   - Each direction should name the **specific genre/artist/publication/film/visual tradition**, **exact English (and optional Chinese) search queries** (using enabled elite archives like Pinterest, Fonts In Use, BP&O, Siteinspire, The Brand Identity, or BestPitchDeck when relevant), and **which target pages** it will inform during contact-sheet curation.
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
        '4. **Derive `refined_palette` from the REAL selected visuals**: Pull harmonious, non-cliché 6-digit hex codes '
        '(`background`, `text`, `muted`, `primary`, `accent`) grounded in the actual lighting and materials of the '
        'chosen hero photographs/references so cover and body pages inhabit ONE authentic visual world (still NEVER '
        'generic navy+orange on cool grey!). Bright-room contrast floor: on light/warm-paper grounds, keep `muted` '
        'clearly legible at 4-meter projection distance (dark enough charcoal/taupe, e.g. `#524D45` or darker—never '
        'washed-out pale grey that fades on sunlit screens).\n'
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
        'Check EVERY page ruthlessly against our editorial standard (never stop at "clean enough" V1 if craft details '
        'still read flat or template-like; check medium integrity—flag any hand-drawn raw Bezier organic subjects; '
        'check footer/caption legibility over photography; verify borrowing principles actually transferred structurally).\n'
        'Also enforce two high-impact red lines:\n'
        '- **Data-fidelity overrides visual metaphor**: Flag immediately if any bar/band height, thickness, or scale '
        'contradicts the underlying quantitative data (e.g. a 5h short-sleep block drawn taller than a recovery block '
        'just to imitate a poster\'s rising steps).\n'
        '- **Diagram leader-line & 0-click discipline**: Flag leader lines that cross unrelated organs/text, '
        'inconsistent marker dot styles within one diagram, or orphaned dots/lines left visible before their step enters.\n'
        'If saved page plans above include `average`, `form`, `visual_idea`, or `detail_watch`, explicitly verify '
        'whether the rendered pixels actually beat `average`, realized `form`/`visual_idea`, and nailed `detail_watch`.\n\n'
        'Reply concisely in this exact structure (skip praise; 1 tight sentence per bullet; target <= 500 words total):\n'
        'VERDICT: pass | revise\n'
        'DECK DIRECTION: 1–2 sentences on light/palette/rhythm continuity from earlier pages.\n'
        'For each rendered page:\n'
        '- PAGE <N> (<score>/10): GLANCE (3s takeaway & eye path) | PROMISE_CHECK (beat `average` + nailed `visual_idea`/`detail_watch`?) | KEEP (1 thing to preserve).\n'
        '- FIX_NOW (0–4 numbered executable changes naming exact object/region, exact edit, and visible result; write "None" if already high-craft).\n'
        'AHEAD_TIP: 1–2 concrete proactive art-direction ideas for the UPCOMING pages listed above (how to break rhythm '
        'from the pages just reviewed, a sharper composition/full-bleed gradient/world-anchor idea, or a pitfall to avoid before drawing).'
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


CRITIQUE_PROMPT_TEMPLATE = '''You are a demanding art director. A designer has just rendered the slides attached
below ({pages}). You never saw their reasoning; judge only the pictures (any design sheet below states intent, not proof).

The deck: {brief}

{references}{checkpoint_focus}{borrowing_principles}{director_brief}{style}{deck_plan}{plans}Standard: what a master of this register would make for exactly this audience and
setting (for restrained genres think Swiss and editorial information design, Vignelli,
FT graphics, Kenya Hara: simple, but every proportion and every empty area decided),
never a generic AI-generated deck and never merely an average example of the genre.
A clean page built from the usual parts (title bar, tinted cards, boxes joined by
lines, dot timelines) is not yet the standard, however tidy; neither is a bare page
where everything sits boxed inside the margins with no recurring graphic device, no
element bleeding, overlapping or breaking the grid, and text set flat. Simple is not
plain.

Registers: restrained genres (lessons, work and weekly reports, academic talks, training)
look best on white or a quiet tint taken from the deck's imagery, with dark text, one primary colour and at most
one accent, real pictures and clear charts, a few graphic devices with a job; standard genres
(proposals, reviews, explainers) add a coloured cover or section style; expressive
genres (product launches, pitches, brand decks) may use bold colour, full-bleed photos
and dark surfaces. Content pages are calmer than the cover in every register. Every page is
held to the craft of a good poster or magazine spread in its register; a restrained page
reaches it by precision, not effects.

The generic AI look is made of defaults. For each page name the elements a generic
AI-generated deck would have made the same way (layout, card, kicker, icon, colour,
equal sizes, centring) and say what a designer would decide instead for this content,
using the attached real references where they apply.
If APPLIED BORROWING PRINCIPLES are listed above, explicitly judge whether each target
page actually carries the advisor's structural principle (transferred / partial / generic);
if it collapsed into generic surface resemblance, make fixing that structural transfer
Instruction #1.
Also check medium integrity strictly: if an organic, anatomical, biological or figurative
subject (e.g. brain, organ, person, animal, scene) was crudely hand-drawn out of raw vector
paths/primitives instead of a real photograph, authentic scientific figure or generated
illustration, flag it immediately and instruct replacing it with a real image or generated
illustration paired with clean native labels. Also inspect all footers, captions and labels
over photography to ensure zero highlight collision or legibility loss.

Write in {language}. {audience_check}Start with "DECK DIRECTION": is the register right for this genre and
setting, and keep or change the overall direction (surface and palette, type, image
treatment), in two to four sentences. With three or more pages add "RHYTHM": which pages
carry weight and which rest, and whether they all weigh the same. Then for each page:
"GLANCE": what a viewer takes away in three seconds and where the eye goes first, second
and third, judged from the picture alone (the designer compares it with what the page
was meant to say); a score out of 10 against that standard; "ASKS": three to five
questions generated from this page's own content and picture, never from a reusable
checklist. Each question points at a visible region or object (the empty lower half, the
right-hand card, the cropped umbrella, the caption under the chart) and is answered with
a decision: keep, or change to a named alternative. Ask about emptiness against
breathing, whether this page would look like an ordinary generated deck and which
element gives it away, whether the image should be cropped, inset, full-bleed or
replaced, whether the type suits this subject and register, and which detail (rule,
corner mark, leader line, node, contour, texture, icon treatment, caption style) would
make the page belong to this deck. Reuse a question only when the page genuinely has the
same symptom; do not ask what any slide could be asked.
"DETAIL": the one small decision that would make this page unmistakably this deck, and
the one generic default (equal cards, floating labels, stock palette, default icon set,
undecorated callout) to remove; "KEEP": the one thing that
works and must survive the changes; and up to six numbered instructions the designer
can execute immediately. Each instruction names the object
or region, the exact change (size, position, colour, crop, replace with a real
photo or a generated illustration or a library icon, delete, regroup, realign) and the
visible result it should produce. For a set of consecutive pages, also name the
structural device that repeats and one content-led alternative that breaks the
repetition without changing the deck's language. Look for these symptoms but turn each
into this page's question rather than reporting the list: subjects described in text
instead of shown, small or missing pictures, pictograms or objects drawn from
primitive shapes, the same card grid repeated, default-looking palettes (navy or dark
"tech" themes on unrelated subjects), weak focal point, crowded or empty areas,
misalignment, unattached labels, small text for the viewing setting. Skip what is
already good; do not praise. No facts or content changes beyond presentation.

Fixed project constraints (never suggest otherwise): font choice is open ({fonts}); suggest a
different face only when it does not suit the script, register or requested style (Japanese text
needs a Japanese face, not SimSun or DengXian); hierarchy from size, spacing and weights; a tinted ground is fine when it is the deck's
declared background in deck-style.json (taken from its imagery or references), never a
default off-white; slides stay native and editable.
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
        '\nDESIGN-CONVERSATION VISUAL REVIEW LENS: Focus your judgment on concrete visible craft, data-vs-geometry '
        'honesty (flag any bar/band height or scale that contradicts the actual numbers), clean leader-line routing '
        '(no lines crossing unrelated organs/text; consistent marker dot style), and audience comprehension rather '
        'than mechanical score-chasing. When judging `reference_verdicts`, if a page genuinely transfers a poster\'s '
        'grid/alignment/whitespace structure while deliberately omitting a local geometric motif (such as rising stepped '
        'bars) that would contradict the slide\'s real quantitative data, score it `transferred` rather than penalizing '
        'it as `generic`. For every finding, name the exact page and visible region, explain what reads as unfinished or '
        'generic, and give one concrete executable change the engineer can apply cleanly in a single repair pass without '
        'breaking the deck\'s shared visual language. Keep every JSON text field crisp and non-repetitive (1–2 tight '
        'sentences per field; never repeat the same paragraph across summary, visual_craft, visual_coverage, and findings).'
    ]
    if has_director_brief:
        parts.append(
            'Compare the finished renders against the deck\'s stated occasion, audience feeling, and rhythm: verify '
            'that peak pages genuinely carry visual weight, working pages stay scannable, and consecutive pages do '
            'not collapse into repeated card grids or identical split skeletons.'
        )
    if is_agy_cli and collage_mode:
        parts.append(
            f'FAST COLLAGE INSPECTION ({page_count} pages): Pages are packed into high-resolution labeled grid '
            'sheet(s) (`PAGE N` at 960×540 per tile) alongside state/reference sheets. Call read_file on ALL listed '
            'isolated image files in ONE SINGLE PARALLEL TURN (do not open them one by one), inspect EVERY page tile '
            f'1–{page_count} thoroughly (do NOT skim later pages), and immediately emit the complete JSON verdict.'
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

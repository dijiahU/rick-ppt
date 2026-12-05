# The design conversation

A page is finished by looking at the rendered pixels and deciding what the audience still needs—not by clearing a mechanical checklist. This is a working habit, not a scoring system.

## Think before drawing

Before submitting `page_plan`, pause and reject the laziest default for that slide (e.g. identical rounded cards around unequal metrics, a dense wall of unformatted paragraphs, or a tiny unframed icon standing in for real content). Choose the structure that best matches **this content, audience, and style**:
- Formal / analytical / academic slides earn craft through precision: clear typography by role, shared honest scales, clean alignment, decisive whitespace, and authentic source figures.
- Storytelling / brand / consumer slides can lean on authentic photography, generous breathing room, expressive display scale, or an occasional real-world native-vector form when tone genuinely calls for it.

Record brief, falsifiable commitments in `page_plan` (`average`, `form`, `visual_idea`, optional `detail_watch`).

## Three non-negotiable fidelity habits

1. **Data fidelity overrides visual metaphor**: never distort bar heights, band thicknesses, or ratios just to mimic a reference graphic.
2. **Clean diagram routing & 0-click state**: keep leader lines short and aligned without crossing unrelated regions or text; use one consistent marker style per diagram; keep initial 0-click states clean (no orphaned dots or lines visible before their click group enters).
3. **Close verified feedback before saving**: verify that concrete fixes raised during earlier design checkpoints are actually reflected in the final render before calling `scripts/candidate_save.py`.

## The loop

1. **Intent**: one sentence on what the audience should grasp or feel.
2. **Candidates**: briefly compare 2–3 genuinely different compositions for key pages, pick one, and build only that.
3. **Look**: open the rendered page at reading size and judge the pixels, not your code or plan.
4. **Ask page-specific questions** driven by visible symptoms (never copy-paste a static checklist):
   - Does the tone, colour temperature, and imagery genuinely fit this audience—or does it feel cold, distant, or mismatched?
   - Is an empty zone deliberate breathing room, or unfinished emptiness?
   - Is the image authentic, clear at placement scale, and cropped/framed intentionally for its job?
   - Does the eye land in the intended order (① ② ③) within 3 seconds?
   - Does anything repeat blindly from the previous slide even though the content job changed?
5. **Refine only what improves the slide**: apply targeted edits and re-render. A genuinely passing first render can stand—do not invent decorative churn merely to show effort.
6. **Keep shared language, vary structure**: palette roles, typography, and subtle recurring marks unify the deck; layout topology adapts to each slide's meaning.

## Working with design critique

Treat mid-build critique as a second pair of eyes, not a blind command list. Check each note against the rendered page and the user's real goal: fix the underlying visual problem in a way that keeps the deck cohesive, and record consequential decisions so later pages stay consistent. Stop once the slide lands clearly at a glance and fits its audience.

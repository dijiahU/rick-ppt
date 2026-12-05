# Borrowing

A borrowing is not a thing you copy. It is a **relation you carry across a gap**: the reference
makes one decision an ordinary version of the same thing would not make, and your page makes the
same kind of decision in terms its own content needs.

Examples of a decision (all from real references, all subject-specific):

- the text band is the *same* colour as the sky, so the poster has no "text area" at all —
  the type sits inside the picture;
- the caption is printed *on the object*, following its folds;
- the same diagram is drawn twice, the later period at twice the diameter, so the total is
  read as size, not as a number;
- a wall of identical figures with exactly one turned toward the camera;
- one diagonal edge cuts the page in two, and all type right-aligns to that edge.

None of them is "has hierarchy", "uses whitespace", "one big image beside text". If your sentence
would describe any well-made page, you have not found the decision yet.

## The procedure — four calls, no more

1. **Look.** `pptx_study_reference file=references/<saved>.jpg` returns the mass study: big shapes,
   eye path, quiet space, palette shares. Read the composition from the picture, not from adjectives.
2. **Ask.** `migrate={"file": ..., "page_job": "<what this page must let the audience see>",
   "content": "<the page's facts>"}`. A second model returns the **decision**, the **principle**
   with none of the source's subject left in it, and **near / middle / far** versions of your page:

   | distance | keeps | example (Nightingale → complaints page) |
   |---|---|---|
   | near | the source's kind of object | two rose charts side by side, the later one at 2× diameter |
   | middle | your own object, same relation | two stacked composition bars, the later one twice as tall |
   | far | only the principle | the quarter's bar carries its own breakdown inside it |

3. **Choose one and apply it.** Pick the distance (`near` / `middle` / `far`) that best fits this audience and stays clearly readable at viewing distance—prefer a genuine structural transfer over copying the source's surface.
4. **Copy the advisor's sentence; do not rewrite it.** In `decision-plan.json` put the advisor's
   `principle` into the reference's `principle` field **word for word**, and the chosen version in
   `distance` (`near` / `middle` / `far`). `scripts/candidate_save.py` refuses a paraphrase so the
   borrowed structural relation is preserved rather than flattened into a generic summary. Put the
   same sentence in the page task's `principle`, and use `applications[].action` for where it lands
   (region, size, crop, colour). `borrowed` stays as your own one-line statement of the page's move.

## What the save will refuse

On a new deck, every reference with `applications` needs a `migrate` record. `save_candidate`
fails with the list of references you applied without asking. This is not a formality: it is the
only step that forces you to say what an ordinary version of this page would have done, and that
sentence is where a borrowing either exists or does not.

If the advisor is unavailable the call still records a `self_work` receipt and the save warns
instead of failing — answer its two questions yourself and write the answers into `borrowed`.

## Placed or made

A picture casually dropped beside a text box with no grid, colour, or scale relation is **placed**.
Whether a picture bleeds to the edge, fades into a gradient, shares a colour tone, or sits in a clean
intentional frame (such as an archival print, screenshot, or scientific paper figure), make the
integration deliberate. A quiet page still shows a clear decision rather than an absence of one.

## Where it goes wrong

- **"My page looks like a template."** You took step 1's reading at the generic level. Re-read the
  mass study and name what is *slightly wrong* in the reference — the thing that makes it not
  ordinary — and take that.
- **"The far option is unreadable."** The principle was wrong for this page. Take the middle one
  and say why in the page notes.
- **"Nothing in this reference fits."** Then do not apply it. Registering a work you did not take
  anything from is worse than not registering it.

# Training data from agent trajectories

`runner/trajectory.py` records observable runs under `trajectory/<task_id>/<run_id>/`.
`runner/training_export.py` projects one run into one **training episode**
(`pptx-sft-episode/v1`): a chat-shaped record where every exposed item becomes a
turn carrying an explicit `trainable` flag.

## Where the output comes from

| Source in the run directory | Episode element |
|---|---|
| `manifest.json` → `phases[].supplied_prompt.raw_sha256` → `raw-blobs/` | `turns[0]`, role `system` |
| `capture.started` → `data.request` | `task` (brief, language, pages, attachments) |
| `item.completed` `agent_message` | assistant turn, trainable |
| `item.completed` `dynamic_tool_call` | assistant tool call, trainable |
| `item.completed` `file_change` | assistant `write_file` / `edit_file`, trainable |
| `item.completed` `command_execution` | normalized action, trainable |
| `item.completed` `image_view` | tool turn with `{"type":"image","ref":n}` |
| Acknowledged `phase.input_images` | masked user turn with the images in host submission order and their detail settings |
| `artifacts.jsonl` (`cause_event_seq`, `original.raw_sha256`) | `images[]` entry |
| `manifest.capture_gaps` | `meta.gaps` |

Rules the exporter enforces:

* **Only model output is trainable.** Tool output, inputs, images and recovered
  file state are masked (`trainable: false`).
* **No invented observations.** An `image_view` whose artifact was not captured
  becomes `{"code":"uncaptured_image_view"}` plus an explicit
  `[observation not captured]` turn. It is never replaced by a guess.
* **Shell is normalized, not memorized.** Inline interpreter heredocs become
  `run_script` with the real program body; `rg`/`cat`/`ls`/`sed` exploration is
  collapsed into a single `read` action; `apply_patch` stays `apply_patch`.
* **Documents are not observations.** Artifacts with role `documents`/`files`
  never become image turns.

Image views use the recorded scope and complete path. The exporter compares
snapshots around the observed tool call and verifies the archived file hash.
For older runs with no snapshots, a unique version at that exact scoped path
is labeled `legacy_unique_scoped_version`. An ambiguous observation produces
an explicit gap.

For newly recorded Codex AppServer turns, `host_transport` identifies the
frozen image bytes submitted by the host and acknowledged for a particular
thread and turn. Model-side resizing and decoding are outside this evidence.
Unconfirmed input requests carry a gap. A retried acknowledgement for the
same turn contributes a single input.

For an audited older review, a run-local `prepared-review-inputs.json` can
bind the recovered input order to the run, manifest hash, phase, prompt hash,
and preceding frozen snapshot. Each listed file must match its archived hash.
Those user turns carry `historical_prepared_review` provenance. Older reviews
with no image receipt or audited replay record have an explicit gap.

## Commands

```bash
# Export every completed run into a self-contained dataset directory.
python3 tools/build-sft-dataset.py \
    --trajectory-root trajectory --out dataset --materialize

# Also write episode.json next to each run's manifest (backfill).
python3 tools/build-sft-dataset.py \
    --trajectory-root trajectory --out dataset --rewrite-run --materialize

# Inspect yield without writing anything.
python3 tools/build-sft-dataset.py --trajectory-root trajectory --out /tmp/x --dry-run
```

Output layout:

```
dataset/
  episodes/<episode_id>.json   # one episode per run
  img/<ab>/<sha>.<ext>         # hardlinked from artifacts/, content addressed
  index.jsonl                  # one line per exported episode
  report.json                  # counts, yield, skip reasons
```

`--status complete` (default) drops abandoned runs; `--min-trainable-turns`
drops runs with too little model output; `--require-images` keeps only runs that
actually observed a rendered page.

## Live capture

`Trajectory.finish()` writes `episode.json` into the run directory after the
archive is closed. The call is wrapped so an export failure can never fail a
delivery. **A worker process started before this change does not have the hook** —
restart it (`pptx-test-runner/start-worker.py`, `--reload` drains first) or
backfill with `--rewrite-run`.

## Tests

```bash
python3 runner/test-training-export.py
python3 runner/test-training-images.py
python3 runner/test-training-input-images.py
python3 runner/test-turn-input-images.py
```

# Delivery Decisions (v4) & Tool Groups

<!-- tool-groups/v1 -->

`assets/workflow-choices.json` defines allowed technical routing values. Design is written in natural language and judged on rendered pixels.

## 1. `decision-plan.json` (v4)
```json
{
  "version": 4,
  "task": {"operation": "create", "viewing": "live", "research": "targeted_verification"},
  "template_preservation": [],
  "design_direction": "Concise deck-wide direction: mood, surface tone, medium, palette, type, and why.",
  "references": [],
  "pages": [
    {"id": "method", "behavior": "click_reveal", "assets": [{"route": "source_grounded_native"}]}
  ]
}
```
- `task.operation`: host's `create` / `edit` entry. `pages` uses exact `outline.json` IDs and order.
- `viewing`: `live` | `self_reading` | `dual_use` | `unspecified`.
- `research`: `supplied_only` | `targeted_verification` | `topic_research` (`supplied_only` when offline/no search).
- `behavior`: `static` | `click_reveal` | `internal_navigation` | `embedded_playback`.
- `assets`:
  - `none` / `source_grounded_native`: only `{"route": "..."}`.
  - `supplied` / `web_import` / `generate`: `{"route", "kind" ("documentary"|"illustrative"|"media"), "status" ("planned"|"ready"|"unavailable"), "file", "origin"}`. Before authored check, chosen files must be `ready`, task-scoped, and embedded.

## 2. Reference Register (Written Once)
```json
{
  "id": "R1", "kind": "design_work", "borrow_kind": "structure",
  "title": "Exact work title", "creator": "Creator (or unknown)",
  "source": "https://original.source/work", "inspection": "local_image",
  "evidence": "references/work.png", "observed": "What is visible",
  "borrowed": "Distinctive non-generic decision taken",
  "principle": "EXACT verbatim principle from curate/migrate in design-study/migrate.json",
  "distance": "middle",
  "applications": [{"pages": ["method"], "action": "Concrete placement, scale, crop, or seam"}]
}
```
- `kind`: `artwork` | `design_work` | `teaching` | `supplied_system`.
- `borrow_kind`: `structure` | `visual_grammar` | `treatment` | `motif` | `mood` | `idea`.
- `inspection`: `local_image` | `hosted_visual` | `read_text` | `unavailable` (then `evidence`/`borrowed` null, `applications: []`).
- Record only works whose pixels you actually inspected. Copy `principle` verbatim (paraphrases are rejected by `candidate_save.py`).

## 3. Validation Checks
`planning_commit.py` (or `workflow_decisions.py --stage planning`), then `workflow_decisions.py --stage authored --artifact YOUR_EXPORT`. Historical v1–v3 records remain readable with `--allow-legacy`.

## 4. Tool-Group Discovery (`tool_prepare.py`)
`tool-manifest.json`'s `discovery.groups` exposes read-only scenario views (`plan`, `recreate`, `compose`, `images`, `edit`, `animate`, `fonts`, `verify`). Open only what you need with `tool_prepare.py --task-root TASK --group NAME` (`--list-groups` to list). Always use the exact `tool-manifest.json.python` interpreter.
- Without host preparation: `HOST_PYTHON PLUGIN/skills/pptx/scripts/tool_prepare.py --task-root . --python HOST_PYTHON`.
- After unpacking blank/template, refresh once with `--workspace RETURNED_PATH` to populate `session_dir` and `parts_dir`.
- On partial script failure, inspect saved objects or restore the snapshot before retrying; use returned handles instead of hard-coded IDs.

# Sequential Design Overview

> Canonical authoring workflow now lives in [art-direction.md](art-direction.md) and [design-dialogue.md](design-dialogue.md). This short index preserves the core decision sequence without repeating rules.

1. **Audience & scenario fit first**: determine style, surface tone, delivery mode, and narrative voice from the brief before choosing layouts or colours.
2. **Evidence & expression per page**: identify the one takeaway, its verified material (authentic image, chart, diagram, quote, or disclosed illustration), and its focal relationship.
3. **Native build & click pacing**: construct editable OOXML objects with clean aligned connectors and semantic click groups (keeping labels/connectors attached).
4. **Render-and-verify loop**: inspect actual rendered pixels at reading size; fix genuine defects with batched edits; keep a passing simple page as-is.
5. **Save cleanly**: export and declare a fresh standalone `.pptx` via `scripts/candidate_save.py` (never overwrite earlier exports; never claim untested player playback).

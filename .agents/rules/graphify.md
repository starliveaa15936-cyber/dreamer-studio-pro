---
trigger: always_on
description: Token-efficient codebase navigation using graphify-out/graph.json before reading large Python files
---

# Graphify-First Code Navigation (Token Saving Rule)

This workspace maintains a live AST knowledge graph at `graphify-out/graph.json` (auto-updated by Git hooks). Several files exceed 2,500–4,800 lines (`studio_app.py`, `ui_widgets.py`, `tests/test_core.py`, `mv_renderer.py`, `lyrics_aligner.py`, `core/render_engine.py`).

1. **Never blind-read multi-thousand-line files from line 1.** When locating symbols, call paths, blast radius, or unit tests, run terse `graphify` lookups first (returns exact `file:line` in tens of tokens):
   - `graphify outline <FILE>` — list all classes/functions with line numbers before reading a large file
   - `graphify def <NAME>` — locate exact `file:line` definition (`Class.method` or `FILE:NAME` to disambiguate)
   - `graphify callers <NAME> [--depth 2]` / `graphify callees <NAME>` — trace callers/callees across files
   - `graphify chain <FROM> <TO>` / `graphify affected "<NAME>"` — trace cross-file call paths or change impact
   - `graphify tests <NAME>` — find exact unit tests in `tests/test_core.py` covering `<NAME>`
   - `graphify query "<question>" --budget 1500` — broad architectural questions spanning multiple modules
2. **Surgical `read_file`:** After `graphify` gives `file:line`, pass narrow `StartLine` and `EndLine` around the target symbol instead of paging whole files.
3. **Keep graph fresh after uncommitted edits:** After modifying `.py` files (before committing), run `graphify update .` (100% local AST, 0 LLM tokens) if line numbers shifted significantly.

# Agent guide

Self-hosted research-paper server: FastAPI + SQLite backend
(`researchshelf/`), Vue 3 SPA (`web/`), sidecar CLIs for Zotero-connector
capture and MCP. Full design doc for making changes:
**[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)** (code map, invariants,
recipes). Product architecture: [docs/SPEC.md](docs/SPEC.md).

## Commands

```sh
uv venv && uv pip install -e ".[dev]"      # setup
.venv/bin/pytest -q                         # tests (must stay green)
.venv/bin/ruff check researchshelf tests    # lint (must stay clean)
cd web && npm run build                     # SPA → researchshelf/static/ (required to see UI changes)
.venv/bin/researchshelf                     # serve on :8340
```

## Hard rules

- **Additive-only schema**: `create_all` only adds new tables. Never
  alter existing tables/columns — user databases upgrade in place.
- **Tests never touch the network**: stub external fetchers (see the
  autouse fixture in `tests/conftest.py`); external calls in product
  code fail soft.
- Long-running work (> ~1s) runs through `JobManager` (202 + poll), not
  in the request.
- Library access via `deps.get_library_with_role`; non-members get 404.
- New server settings are declared once in `settings_registry.SETTINGS`
  (everything else derives from it); never rename keys or change stored
  value meanings.
- Derived files live under `data_dir` and are removed with their rows;
  user files stay in library folders untouched.
- No implementation-journey comments in code or docs; keep ruff clean;
  update SPEC.md's Roadmap when shipping features.
- Never put agent-session links in commit messages or PR bodies.
- Vue pitfall: `@submit.prevent="fn"` passes the SubmitEvent as the
  first argument — always call with parens when `fn` has parameters.
- Verify UI changes in a real browser before shipping, not just tests.

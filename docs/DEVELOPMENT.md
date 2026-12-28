# ResearchShelf — Development Design Doc

The working map of this codebase: what lives where, the invariants that
must not break, and the recipes for extending it. Written so that any
agentic coding model (or human) can pick up mid-stream and make changes
safely. Product architecture and rationale live in [SPEC.md](SPEC.md);
this document is about the code.

## The one-paragraph mental model

One FastAPI process serves a REST API (`/api/*`) and the built Vue SPA
(everything else). SQLite holds metadata; **the filesystem holds files**
— user files in library folders, derived data (narrations, compiled
manuscripts) under the data directory. Long work runs in background
threads (`JobManager`), external services fail soft, schema changes are
additive-only, and every UI capability goes through the public API. Two
sidecar CLIs (`researchshelf-connector`, `researchshelf-mcp`) are thin
HTTP clients of that same API and run on other machines; the MCP tools are
also served in process at `/mcp`.

## Backend map (`researchshelf/`)

| Module | Responsibility |
|---|---|
| `main.py` | `create_app()`: engine + WAL pragmas, `create_all`, FTS setup, router registration, SPA static mount with fallback |
| `config.py` | `Settings` dataclass from `RESEARCHSHELF_*` env vars |
| `models.py` | All SQLAlchemy models (SQLAlchemy 2 style, `Mapped`/`mapped_column`) |
| `schemas.py` | All Pydantic request/response models |
| `deps.py` | Auth dependencies: `get_current_user`, `resolve_token` (raw token → user), `current_session_hash`, `PasswordGuard` (429 brute-force guard around a password check), `require_admin`, `get_library_with_role`. A deactivated account (`user_deactivations` row, `User.active`) resolves to no user |
| `security.py` | scrypt password hashing (`verify_password_or_dummy` for equal-cost misses), token generation/hashing, `AttemptLimiter` (in-memory failed-password throttle) |
| `sessions.py` | Sign-in sessions: `start_session` (the one place tokens are minted; TTL via `session_ttl_days`), last-used tracking, list/end sessions (never API keys), User-Agent → client label |
| `settings_registry.py` | THE declaration of every admin setting (type, default, section, help, bounds, unit, `advanced`, `external`, `depends_on`, env backing); derives `DEFAULTS`, the `/api/server-settings` models, validation, the `/schema` listing, and `SERVICES` (the outbound-integration overview) |
| `server_settings.py` | Storage (string key/value rows) and typed accessors: `get_bool`/`get_int`/`get_float`/`get_str`, `conf_value` for a loaded dict, `effective_settings` (env-backed overrides), `reader` for long-lived threads, `bind`/`live` for shared API clients reading their key at call time |
| `jobs.py` | `JobManager`: background threads with own sessions; jobs are library-scoped or user-scoped |
| `fts.py` | FTS5 index: `extract_text` (surrogate/NUL scrubbing!), `index_pdf` (never raises), `search` |
| `ingest.py` | Shared ingestion: `ingest_pdf` (bytes → paper), `create_fileless`, `attach_pdf`, `set_paper_tags`, filename/sha helpers |
| `scanner.py` | Folder scan → papers (uses metadata extraction + ingest conventions) |
| `metadata.py` | Local PDF metadata extraction + Crossref enrichment (`crossref_work`) |
| `resolver.py` | Add-by-identifier: parse DOI/arXiv → metadata (arXiv/Crossref/publishers) → OA PDF (arXiv/Unpaywall) or fileless |
| `publishers.py` | Elsevier/Springer/IEEE metadata by API key (resolver fallback) |
| `discovery.py` | Project-inbox sources: arXiv search, OpenAlex search, PubMed (E-utilities) search, RSS/Atom feed parsing |
| `notify.py` | Notifications: `notify()` (create or bump by key, honours mutes; never commits), member lookups, rendering, transports (`_send_email`, `_post_ntfy`, `_post_webhook`), cadence-aware delivery and pruning scheduler |
| `inbox.py` | Project inbox: deduplicating suggestion insert, `refresh_project_inbox` (one discovery run, serialized per project), and the background scheduler for stale inboxes |
| `citations.py` | Reference fetching (Semantic Scholar → GROBID fallback), graph building (edges resolved at query time by `match_keys`, the shared DOI/arXiv/normalized-title work matcher) |
| `gaps.py` | Project citation gaps: groups stored references by `citations.match_keys`, drops what the caller's libraries already hold, ranks by how many project papers cite them |
| `claims.py` | Project claim ledger: claims + evidence links serialized with per-caller redaction (`claims_for`, `claims_markdown` for the brief) and the lifecycle hooks called by project delete, highlight delete and duplicate merge |
| `suggest.py` | Inline citation suggestions for the editor: passage → salient terms, ranked on relevance + co-citation + engagement, each with a reason |
| `anchors.py` | Quote anchors: `find` (letters-and-digits match, exact then similarity, numbers must survive), `locate` across a paper's pages, `create`, merge cleanup |
| `journal.py` | The operation journal: `snapshot`/`record` around an edit (fields: metadata, `details`, `tags`, `collection:<id>`), `undo`/`redo` with the still-unchanged check (`Conflict`), the caller's last undoable/redoable edit |
| `openalex.py` | THE OpenAlex client: `get(path, params)` adds the key and contact email, tracks the day's cost against `openalex_daily_budget_cents`, retries a per-second 429 once and pauses on an exhausted daily budget; `status`/`note` for the admin; `_http_get` is the network call |
| `semscholar.py` | Semantic Scholar key header (`x-api-key`), one-call-a-second pacing with a key, `paper()` lookups; `_http_get` is the network call |
| `scholarly.py` | The open-data cache (`scholarly_records`): OpenAlex metric and Semantic Scholar summary slices per identifier, TTLs, allowed sources by setting, `refresh` (job only), `summary` with the caller's shelf context |
| `retractionwatch.py` | The local Retraction Watch copy: ETag-conditional download (`_download`, the network call), CSV parse, `retraction_notices` reload, `apply` (flags, reinstatements, concern notifications), `notices_for`, `retracted_dois`, scheduler |
| `integrity.py` | Research integrity sweeps: retraction watch (Crossref `update-to`), preprint→published detection (Crossref title search), external cited-by counts (OpenAlex) |
| `grobid.py` | GROBID `processReferences` + TEI parsing |
| `removal.py` | Paper and library deletion: `delete_library` (its papers, collections, tags, links, history; a managed folder too), `delete_paper` (every row that describes a paper, derived files, managed-library files) and the `removed_files` record scans and syncs skip (`removed_hashes`; `forget_removal` when a file is added on purpose). New tables that reference papers must be cleaned up here and in `dedupe._merge_one`; ones that reference a library go in `_LIBRARY_ROWS` |
| `dedupe.py` | Duplicate grouping (union-find over DOI/arXiv/normalized title) + merge (re-points all FKs) |
| `bibtex.py` | BibTeX generation; `_citekey` is THE citekey algorithm (deterministic given iteration order) |
| `exports.py` | CSL-JSON and RIS export |
| `annotated_pdf.py` | Embeds shared highlights as standard PDF annotations (pypdf; top-left fractions → bottom-up points) |
| `tts.py` | Narration: text cleanup, sentence chunking, providers (kokoro as the `kokoro` package or the installed kokoro-onnx addon, MP3 where `lameenc` is present, `kokoro_providers` picks GPU or processor; `chatterbox`/`chatterbox_turbo` (`LOCAL_MODELS`) through the chatterbox addon's runner; `server`, any OpenAI-compatible speech endpoint; openai; elevenlabs), OCR text for scans, transcript sidecar, `forget_positions` |
| `latex.py` | Manuscript compile: engine detection (tectonic in a sandbox/latexmk/pdflatex), generated `references.bib`, confined scratch-dir compile (TeX Live paranoid env, tectonic in a bwrap sandbox, or under macOS `sandbox-exec` with home folders, other disks, temp files and the data directory closed) |
| `addons.py` | Optional parts the server installs for itself (`ADDONS`): Python packages into `data_dir/tools/python-X.Y` (appended to `sys.path` by `activate`), model files beside them with pinned SHA-256, a GROBID Docker container, and voice models in a virtual environment of their own run through `runners/<name>_runner.py` (`run_model`). `install`, `installed`, `installable`, `gpu`; one install per addon at a time with its step and progress (`claim`, `report`, `finish`, `install_state`); `_pip`, `_fetch`, `_docker`, `_make_venv`, `_pip_venv`, `_run` leave the process |
| `texinstall.py` | The LaTeX engine the server fetches for itself: the official tectonic build for this computer, pinned by version and SHA-256, under `data_dir/tools` (`install`, `installed`; a tectonic on PATH wins); `_download` is the network call |
| `launcher.py` | The `researchshelf` command: `pick`s the version to run (its own, or a newer one adopted in `data_dir/app`, never from a checkout), becomes it with `execv`, `serve`s, and restarts on request. `data_dir/app/state.json` holds the adopted version, the one before it and its start attempts; `give_up` undoes one that doesn't start, `confirm` keeps one that did. `check` (`--check`) tries this version on a copy of a database |
| `upgrade.py` | Upgrading from Settings (`Upgrades`): newest release from PyPI into an environment of its own, or a git checkout moved to its branch's newest commit; backup, `--check` on a copy, wait for jobs, restart; the daily check, the admin notification and unattended upgrades (`tick`). Progress goes through `addons.claim`/`report`/`finish`; `_index` and `_run` leave the process |
| `manuscript_audit.py` | Pre-submission audit: LaTeX cite-key parsing, unresolved keys, cited retractions/supersessions, uncited project papers |
| `llm.py` | AI client: providers (ollama / openai_compatible / openai / anthropic, plus a member's chatgpt plan), `for_user` (lays a member's own connection over the server settings as `member_ai_*`), `chat_config`, `readiness`, `is_remote` (disclosure), key masking, `embed` (always the server's endpoint); `_post_json` and `_anthropic_message` (official SDK) are the network calls |
| `chatgpt.py` | A member's ChatGPT plan: Sign in with ChatGPT (PKCE, agent registration, loopback callback caught by `listen` on the server's own computer or pasted otherwise), token refresh and revocation, model list, Responses API streaming; `_post_form`, `_get_json`, `_stream` are the network calls |
| `citecontext.py` | How a paper is cited: candidate citing papers in its library, citing sentences via each one's bibliography and in-text markers, optional supports/contrasts/mentions labelling by the caller's model |
| `clipping.py` | Web clips: the `webpage` item, a Markdown text snapshot attachment (full-text indexed), the selection as a note; duplicate-address lookup |
| `readerview.py` | Reader extras: per-page paragraphs for the text view (cached under `data_dir/text/` by file hash), area-snapshot transcription to LaTeX or CSV via `llm.complete(..., image=)` |
| `synthesis.py` | Evidence synthesis: effect sizes (MD, Hedges' g, log OR/RR, reported estimates), pooling with the stored methods, checks (small-study test, subgroups, leave-one-out, without high risk), χ² tail, the forest-plot payload; RoB 2 / ROBINS-I (V1, V2) / QUADAS-2 definitions, worst-domain overall, final judgments (consensus or agreement); lifecycle hooks |
| `metastats.py` | Meta-analysis statistics, pure Python: t and χ² distributions, τ² (REML, Paule–Mandel, DerSimonian–Laird), `pool` with HKSJ and prediction intervals, Mantel–Haenszel, Peto, Egger and Harbord tests, subgroup differences. Tests pin it to reference values (BCG trials) |
| `grade.py` | GRADE per analysis: suggested changes from the analysis, ratings, certainty, Summary of findings (rows, HTML, .docx) |
| `searches.py` | The review's search log (PRISMA-S): import of a search export with exact and fuzzy deduplication (`dedupe.FuzzyIndex`), held duplicates and decisions, PRISMA parts |
| `explain.py` | “Explain this” in the reader: page-context gathering and the explain/define/simplify/translate prompts |
| `semantic.py` | Passages (`paper_chunks`, page-tagged, rebuilt on file change), embeddings and paper vectors, cosine search/similar, retrieval for questions (semantic or BM25 fallback), grounded answers with `[n]` citation checking, background indexer |
| `drafting.py` | Grounded related-work drafts: paper selection via `papers_with_citekeys`, the caller's own notes/highlights as context, post-generation citation grounding |
| `study.py` | Paper summaries: page-tagged passages (`paper_text`) → the writing-assistant model (`summarize`); `remove_paper` for delete and merge |
| `oidc.py` | Single sign-on: provider discovery, PKCE login attempts, ID-token verification (RS256/ES256 via JWKS), identity → account mapping, one-time exchange codes; `_get_json`/`_post_form` are the network calls |
| `webpush.py` | Browser push: VAPID key (`vapid_keys`), RFC 8291 payload encryption, known-push-service endpoint check; `_post` is the one network call |
| `alerts.py` | For you feed: OpenAlex author search, followed-author works, citation watches (`cites:` filter), related-works recommendations from recent reading, shelf exclusion by `match_keys`, the `alerts` notification and the per-member scheduler; `openalex_get` is the one network call |
| `citestyles.py` | Citation styles (author-year default, APA, Chicago, Harvard, IEEE, Vancouver): in-text labels, reference entries, numeric ordering, natbib `.bst`; per-manuscript style row |
| `manuscript_history.py` | Manuscript versions (session folding, pruning, named/sent versions, restore), submission status changes and timeline, reviewer-point splitting, the response-to-reviewers letter, manuscript-delete cleanup |
| `richtext.py` | Rich-text (Markdown) manuscripts: mode table helpers, Markdown parse, Markdown→LaTeX, .docx render (optional `python-docx`) |
| `itemtypes.py` | THE item-type table (book, chapter, thesis, dataset, …): labels, venue label and fields per type, mappings to/from BibTeX, CSL-JSON, RIS, Zotero and Crossref; `paper_details` storage (`set_details`, `details_for`, `decorate` for outputs) |
| `projecttools.py` | Which optional tools a project shows as tabs (`project_tools`): the tool list, starting templates, the default set per field, and what counts as in use |
| `domains.py` | Project field presets (`DOMAINS`): discovery sources, suggested matrix columns, exclusion reasons, citation style, review-first |
| `review.py` | Systematic review: per-stage screening state (single/dual, blind, conflicts, resolutions), Cohen's κ, PRISMA counts, included set, lifecycle hooks |
| `notebook.py` | Research notebook: access rules (`readable_entries`, `can_read`, `can_delete`), `/papers/<id>` link sync (`sync_links`), per-reader redaction of linked papers (`entries_out`), Markdown export, lifecycle hooks for project delete and duplicate merge |
| `refimport.py` | Reference-file import: BibTeX (dependency-free parser, LaTeX → text), RIS, CSL-JSON → `RefEntry`; `import_entries` files them as fileless papers (DOI/arXiv/normalized-title dedupe, tags, notes) |
| `backup.py` | Personal data export zip (`export_user_data`) and server backups (SQLite online-backup snapshot + manuscript files, optional managed library folders; schedule and retention) |
| `zotero.py` | Zotero data-dir import (sqlite snapshot, storage/, notes, collections, tags) |
| `connector.py` | Zotero browser-connector relay CLI (port 23119 protocol → REST API) |
| `mcp_server.py` | MCP server CLI (FastMCP tools → REST API) |
| `mcp_http.py` | The MCP tools served at `/mcp`: `build` (FastMCP over the in-process API, stateless Streamable HTTP, the caller's own bearer token per call), `Endpoint` (on/off switch and token check, 401/404), `lifespan` (runs the session manager) |
| `bibliography.py` | A paper's own reference section → cached entries (`PaperBibliography`, job-built, keyed to the PDF hash); in-text marker → entry mapping (numbered; unique surname+year); entry → work via `match_keys`, scoped to the caller's libraries |
| `routers/` | `auth`, `libraries` (+`collections_router`), `papers` (+`attachments_router`), `annotations`, `projects`, `manuscripts`, `me`, `notifications`, `notebook`, `review` (domain, protocol, screening, PRISMA, matrix), `semantic` (search, similar, index, ask), `manuscript_history` (styles, versions, comments, submissions), `alerts` (feed, follows, citation watches), `study` (summaries), `ai` (members' AI connections, explain), `reader` (text view, area transcription, citation contexts), `synthesis` (meta-analyses, risk of bias), `scholarly` (cached metrics and summaries for any DOI or arXiv id), `anchors` (anchors, locate), `journal` (history, undo/redo, batch edit), `sso` (sign-on start, callback, exchange), `data` (exports, backups), `admin` |

## Frontend map (`web/src/`)

- `offline.js` + `public/sw.js` + `public/manifest.webmanifest` — the
  installable app: service-worker registration (production builds only),
  papers saved for offline reading (Cache Storage `rs-offline`, index in
  localStorage, cleared on sign-out), the `online` ref, and push display.
  `public/` is copied as-is to the static root.
- `player.js` + `components/PlayerBar.vue` — the narration player: one `Audio` element for the whole app (`playPaper`, `loadPaper`, `toggle`, `seek`, `setRate`, `closePlayer`), Media Session controls for the lock screen, the position saved in the browser and on the server (`/api/papers/{id}/audio/position`). The bar is mounted in `App.vue` and stays across pages.
- `search.js` — `useSearch()`: the shelf, meaning and outside-source search shared by the quick finder (`components/FindPapers.vue`) and the search page (`views/SearchView.vue`, `/search?q=`).
- `api.js` — fetch wrapper (bearer token from `localStorage.rs_token`,
  `ApiError` with `.status`), `downloadText`/`downloadBlob`, `authorizedUrl`.
- `clip.js` — the browser button (bookmarklet) that posts a page to `/clip` (`views/ClipView.vue`).
- `components/SplitHandle.vue` + `splits.js` — the divider dragged between two neighbouring flex panes (a share of the pair, or a pixel width for a side panel), and the size remembered per browser (`storedSplit`). Used by the manuscript editor, the side-by-side reader and the reader's panel.
- `graphFetch.js` — whether opening a graph should start the citation fetch unasked (no references yet; once a day per browser).
- `undo.js` — the toast (`showToast`, rendered by `App.vue`), `offerUndo`
  after an edit, `undoLast`/`redoLast`, `undoKey` for Ctrl+Z, and
  `journalTick`, which views watch to reload after an undo or redo.
- `prefs.js` — theme/accent/density applied by JS (`html.dark` class +
  `data-*` attributes), cached in localStorage, synced via `/api/me/prefs`.
  `prefs` is a reactive ref: views read per-user defaults from it and
  `watch` it to apply changes live; `savePrefs(partial)` sends only the
  changed keys. New prefs go in `schemas.Prefs` (with a default equal to
  the old behavior) and `DEFAULT_PREFS`.
- `style.css` — the entire design system: CSS custom-property tokens for
  light + dark + five accents. **No CSS framework.** New UI must use the
  tokens (`var(--surface)`, `--text-2`, `--accent`, …).
- `router.js` — routes; `meta: { bare: true }` hides the app chrome
  (login, reader, manuscript editor).
- `views/` — one file per screen: Home, Library, Paper, Reader (+ Compare, two reader panes), Project,
  Manuscript, Notebook, Alerts (For you), Study, Settings, Login. `components/` — Modal, PaperList,
  CitationGraph (zoom/pan view; clustering, layout and label placement
  are pure functions in `components/graph/layout.js`), CitationGaps,
  LibraryInsights.
- `views/SettingsView.vue` + `views/settings/` — the Settings shell
  (`/settings/:section`, sidebar or phone picker, search, unsaved-changes
  guard) and its pages. `sections.js` is the page map and search index;
  server pages render from `/api/server-settings/schema` through
  `ServerSectionPage` → `SettingField` (one control per registry type),
  with drafts, dirty tracking and partial saves in `serverStore.js`.
  Preferences pages are declared in `sections.js` (`PREF_PAGES`) and save
  instantly through `prefs.js`.
- Jobs UX pattern: POST returns `202 {id,...}` → poll `/api/jobs/{id}`
  every ~1.5s → apply report; resume tracking on page load via
  `/api/libraries/{id}/jobs`.

## Invariants — do not break these

1. **Additive-only schema migration.** `Base.metadata.create_all` runs at
   startup and only creates *new tables*. Never alter or drop existing
   tables/columns — user databases must upgrade in place. Need a new
   field on an existing concept? New table, or reuse a sentinel (e.g.
   fileless entries are `file_path=""` + `file_sha256="fileless:<uuid>"`
   because those columns are NOT NULL/unique).
2. **Filesystem is source of truth; derived data under `data_dir`.**
   User files live in library folders (papers relative to the library
   root, attachments under `attachments/paper-{id}/`). Server-generated
   artifacts (narrations `audio/`, compiled manuscripts `manuscripts/`)
   live under `settings.data_dir` and must be cleaned up when their row
   is deleted.
3. **External calls fail soft** (log + return None/[]), and **tests never
   touch the network**: `tests/conftest.py` has an autouse fixture
   stubbing every network entry point (`NETWORK_ENTRY_POINTS`) and
   making httpx's real transports refuse and record requests, failing any
   test that tries one. New external fetchers must be added to that list
   — CI runners have open egress and real results once broke the suite
   (see git history of `tests/conftest.py`). A test that drives a real
   fetcher against a fake `httpx.get` restores it with `use_real_fetcher`.
4. **Auth shape.** Bearer tokens (expiring) and API keys (long-lived)
   both resolve through `deps.resolve_token`. Library access always goes
   through `get_library_with_role`; non-members get **404, not 403**.
   Query-parameter tokens are allowed *only* for media the browser can't
   send headers for (audio streaming) — don't add them elsewhere.
5. **Long work is a job.** Anything slower than ~a second (scan, import,
   TTS, LaTeX compile, citation refresh) returns `202 JobOut` and runs via
   `request.app.state.jobs.start(kind, library_id, work, user_id=None)`.
   The `work(db)` callback gets its own session and must re-fetch its
   objects. *Expected* failures (LaTeX errors) belong in the report, not
   as job failures.
6. **Citekeys are deterministic.** `bibtex._citekey` with a shared
   `used` set, iterated in a stable order (`library_id, id`). The
   manuscript bibliography, the citekeys map, and library export must
   keep using the same ordering or `\cite` keys shift under users.
7. **Settings are declared once**, in `settings_registry.SETTINGS`.
   `DEFAULTS`, the request/response models and the schema endpoint the
   Settings UI renders from all derive from it. Stored values stay
   strings (bools `"1"`/`"0"`, `""` = default or "follow the environment");
   never rename a key or change what a stored value means — old databases
   must read identically. Partial PUTs use `exclude_unset` — never blank
   unsent keys. Read settings at call time (inside a job's `work()` with
   the job's session), never at import time.
8. **Versions hand over to each other.** The version being replaced runs
   the new one's `python -m researchshelf.launcher --check <root>` and reads
   the last line it prints (`{"version": …}` or `{"error": …}`), and every
   version reads the same `data_dir/app/state.json`. Keep both compatible,
   and the module's name. The launcher must import nothing outside the
   standard library until it has picked a version.
9. **Repo hygiene**: no implementation-journey comments, no model names
   in artifacts, no agent-session links in commit messages or PR bodies,
   additive tests per feature file (`tests/test_<area>.py`), ruff clean
   (`E,F,I,W,B,SIM`; line length 100).

## Dev workflow

```sh
uv venv && uv pip install -e ".[dev]"     # backend + test deps (incl. mcp)
.venv/bin/pytest -q                        # 90+ tests, ~40s
.venv/bin/ruff check researchshelf tests   # lint (must stay clean)
cd web && npm install && npm run build     # SPA → researchshelf/static/
cd web && npm run dev                      # hot reload, proxies /api → :8340
.venv/bin/researchshelf                    # serve on :8340
```

- Optional runtime deps: a LaTeX engine (tectonic/TeX Live) for
  manuscripts; `researchshelf[tts]` + `espeak-ng` for local Kokoro TTS;
  GROBID via `docker compose --profile grobid up`. All are detected at
  runtime and fail with friendly messages when absent — tests that need
  them must skip (see `tests/test_latex.py::needs_engine`).
- Frontend changes are only visible after `npm run build` (the server
  serves `researchshelf/static/`), or via the dev server.
- Verify features end-to-end in a real browser (Playwright) against a
  seeded demo server before shipping — this has caught real bugs that
  tests missed (Vue SubmitEvent-as-argument, editor mounting before the
  `v-if` template rendered, paint races). Known Vue pitfall: never bind
  `@submit.prevent="fn"` when `fn` has optional params — the SubmitEvent
  becomes the first argument. Use `@submit.prevent="fn()"`.

## Testing conventions

- `tests/conftest.py`: `client` (fresh app + tmp data dir,
  `crossref_enabled=False`), `admin_token`, `auth(token)`, `make_pdf`
  (metadata-only), `make_text_pdf` (extractable body text), `wait_job`,
  `scan`, and the autouse network-stub fixture.
- External services are stubbed per test by monkeypatching module-level
  functions (`resolver._crossref_metadata`, `citations.fetch_references_s2`,
  `discovery.fetch_feed`, `tts._openai_chunk`, …).
- Connector and MCP tests run their sidecars in-process against the app
  via `httpx.ASGITransport` — no sockets.

## Recipes

**New endpoint**: handler in the right `routers/*.py` (auth dependency +
role check first), schemas in `schemas.py`, test in the feature's test
file, and — if the UI needs it — the view change plus `npm run build`.

**New server setting**: add one `Setting(...)` to
`settings_registry.SETTINGS` — type, default (wire format), section,
label, plain-language help saying what it does and what it costs or
sends where, bounds/unit, `advanced=True` for power-user knobs,
`external=True` if it sends data off the server (and list it in a
`SERVICES` entry), `depends_on` for settings that only matter when
another is on, a `link` for credentials. Secrets (`type="secret"`) are
masked automatically. Read it with `get_bool/get_int/...(db, key)` or
`conf_value(conf, key)` where the code runs; if it is a module constant
today, keep the name as `default_value(key)` for callers. The Settings
UI renders it from `/api/server-settings/schema`; cover gating in
`tests/test_settings_registry.py`.

**New background job**: wrap the work in a closure taking a fresh
session, `jobs.start(kind, library_id, work)` (or `user_id=` for
non-library work), return the job dict with `response_model=JobOut,
status_code=202`. UI: poll and render via the existing job-banner
pattern in LibraryView or the compile flow in ManuscriptView.

**New discovery source**: fetcher + parser in `discovery.py` (fail-soft,
returns suggestion dicts with `source` set), merge its results in
`inbox.refresh_project_inbox`, stub it in the conftest autouse fixture, test the
parser against canned payloads.

**New notification kind**: add it to `notify.KINDS` and the
`Prefs.muted_notifications` literal, call `notify(db, user_ids, kind, …,
actor_id=…)` where the event happens (before its commit, after its rows
are complete — `notify` queries and so autoflushes), and give it an icon
in `NotificationBell.vue`.

**New AI feature**: get settings with `llm.for_user(db, user.id)` in the
request (it resolves the member's own connection and refreshes a ChatGPT
token), check `llm.readiness(conf)` (422 with its reason), and call
`llm.complete(conf, system, prompt)` inside a job. Hide the UI entry
point unless `GET /api/me/ai` says `ready`.

**Journaled edit**: an endpoint that changes a paper's metadata, tags or
collections takes `before = journal.snapshot(db, papers, fields)` first
and calls `journal.record(db, user, library_id, kind, summary, before,
papers)` before its commit, so the edit shows in the history and can be
undone. A new kind of field needs `read` and `write` in `journal.py`.

**New MCP tool**: add to `mcp_server.py` with a docstring (that's the
tool description), route errors through `check()` so API messages reach
the agent, and cover it in `tests/test_mcp.py`. It is served both by the
stdio program and at `/mcp`; build links with `link(path)` so they point
at the address users open.

## Current state & where to go next

- Version: `researchshelf/__init__.py` is the one place it is written
  (`pyproject.toml` reads it). To release: set it, add a `## <version>`
  section at the top of `CHANGELOG.md`, merge, then tag `v<version>` on
  that commit. The tag triggers `release.yml` (SPA build → wheel/sdist →
  GitHub release with the changelog section as notes → PyPI), which
  refuses a tag that differs from the version. Tags are pushed by the
  repo owner (tag pushes are restricted). There is no CI on pushes
  or pull requests right now: run the test, lint, and build commands
  above locally before pushing.
- Feature state and roadmap: the **Roadmap** section at the bottom of
  [SPEC.md](SPEC.md) is kept current (Done / Next / Then / Later).
  Notable open items: watch folders, OCR for scanned PDFs, manuscript
  multi-file projects, shared projects.
- Deliberate non-goals: Word cite-while-you-write (interoperate with
  Zotero instead), publisher-PDF scraping (legal OA + browser connector
  only), heavyweight realtime infra (polling over websockets at lab
  scale).

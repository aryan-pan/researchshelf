# Integration plan: closing the gaps with established tools

This plan comes from a competitor check made on 2026-12-02. The check
covered:

- **Reference managers and readers:** Zotero 8–10, Paperpile, ReadCube,
  Mendeley, EndNote, Citavi, JabRef, Readwise Reader, Semantic Reader.
- **Discovery and citations:** scite, Semantic Scholar, ResearchRabbit,
  Litmaps, Connected Papers, Inciteful, Google Scholar Labs, OpenAlex,
  Dimensions, Undermind.
- **Systematic reviews and synthesis:** Covidence, Rayyan, DistillerSR,
  EPPI-Reviewer, ASReview, Nested Knowledge, Elicit, RevMan, metafor,
  robvis, GRADEpro.
- **Writing:** Overleaf, Typst, Quarto/MyST, Manubot, the Word and Docs
  plugins, Writefull, iThenticate, arXiv, OpenAI Prism.
- **AI assistants:** Gemini Notebook (formerly NotebookLM), Elicit,
  Consensus, ChatGPT deep research, Claude Research, Undermind, Beaver,
  ElevenReader, Speechify, Anki (FSRS).
- **Lab work:** eLabFTW, RSpace, Obsidian, Instrumentl, Pivot-RP,
  SciENcv, Zenodo, OSF.

The approach is **not** to bolt on 80 features. Most of what competitors
do better rests on six shared foundations. Build those once and the
features become thin layers over them, and they reinforce each other:
the same "quote anchor" powers AI answers, matrix extraction, citation
context, claims and cite-from-PDF.

The design rules from the last round still hold:

- Everything new is hidden until someone reaches for it.
- Every outside service has its own switch in the outbound-services
  overview.
- The schema only ever grows.
- Long work runs as jobs.
- Tests stay offline.

---

## 0. Fix first: OpenAlex now needs a key

Since February 2026, OpenAlex requires a free API key for production use
and meters usage at $1 a day per key:

- List and filter calls cost $0.0001 each.
- Search calls cost $0.001 each.
- PDF downloads cost $0.01 each.

ResearchShelf sends only `mailto`. The discovery inbox, the For you feed,
integrity sweeps and Find papers all depend on OpenAlex, so they will be
throttled or fail.

Changes:

- Add the setting `openalex_api_key` (secret, external, under
  Integrations, with a link to the key page).
- Add the advanced setting `openalex_daily_budget_cents` (default 100).
- Add one shared `openalex_get()` that adds the key, counts the cost per
  call type, backs off on 429, and pauses the schedulers once the daily
  budget is spent. The pause appears on the outbound-services page as
  "paused until midnight UTC".
- Prefer single-record lookups (free) over filtered lists where the code
  can.
- Add the setting `semantic_scholar_api_key` (secret). Semantic Scholar
  keys are limited to 1 request a second, so raise
  `semantic_scholar_pause` to at least 1.0 when a key is set.

Size: S. It ships before anything else, because everything in section 2
leans on it.

---

## 1. Foundations

### F1. Quote anchors and "show me where"

**What competitors do better:**
- Consensus, Elicit, Anara, Beaver and Gemini Notebook all cite at the
  sentence level.
- A click opens the PDF scrolled to the passage, with the passage
  highlighted.
- Elicit's and Covidence's extraction cells carry the supporting quote.

ResearchShelf cites at the page level.

**Build:**
- **One `anchors` table:** paper, page, character range in the page text,
  quote, and an optional bounding box.
- **A resolver** turns a quote into page coordinates. Exact match on the
  page's pdf.js text layer first, then fuzzy match on normalized text.
- **The reader takes `?anchor=<id>`.** It jumps to the passage and flashes
  it, in both the PDF and the text view.

**Who uses anchors:**
- Answers in Ask and in grounded drafts (each `[n]` becomes a quote).
- Citation-context sentences.
- Claim evidence.
- Matrix extraction cells (F4).
- Cite-from-PDF in the editor.
- Reference check results.

**Trust behaviour in Ask:**
- The model must quote. Any quote that does not resolve on its page is
  dropped and reported, the way off-list citations are already stripped
  today.
- When nothing supports the answer, it says so ("Not found in these
  papers") instead of answering.

Size: M. This is the highest-value item in the plan.

### F2. Open scholarly data layer

**What competitors do better:**
- scite and Semantic Scholar show how a paper is cited across the whole
  literature.
- Litmaps, ResearchRabbit and Connected Papers build maps and similarity
  from shared references and citations.
- Covidence, Zotero and ResearchRabbit put retraction flags wherever a
  paper is used.

ResearchShelf only sees its own libraries.

**Build:**
- **One cached `works` store, keyed by DOI, arXiv ID or OpenAlex ID.** It
  holds:
  - OpenAlex metadata, `referenced_works`, `cited_by_count` and FWCI;
  - Semantic Scholar's TLDR, citation contexts, intents and
    influential-citation flags;
  - Crossref `updated-by` notices.
- **Fill it lazily.** Entries are fetched when a paper is opened, mapped
  or watched, have a time-to-live, and stay within the F0 budget.
- **Mirror the Retraction Watch CSV daily.** Crossref publishes it on
  GitLab. A local copy means checks run offline and in bulk, show the
  retraction reason, and also cover corrections, expressions of concern
  and withdrawals, not just retractions.
- **Everything ResearchShelf already has reads from this store:** the
  citation graph, the gap finder, alerts and integrity checks.
- **New features read from it too:** maps, derivative works, global
  citation context, and badges.

Size: M–L. It replaces several bespoke fetchers, so it also removes
code.

### F3. One kind of watch

**What competitors do better:**
- Litmaps Monitor and Semantic Scholar feeds watch a *set* of seed
  papers.
- scite watches a collection for new supporting or contrasting
  citations, and for retractions.
- GrantForward and Pivot-RP watch open funding calls.

ResearchShelf has separate per-paper citation watches, author follows
and project keywords.

**Build:**
- **A generic `watches` table** with:
  - a kind: query, seed set, author, citations to a set, similar to a
    collection, funding calls, or new notices on cited papers;
  - a scope: a member, a project or a collection;
  - a cadence;
  - a last-run marker.
- **One scheduler.** It feeds the For you feed or the project inbox, and
  then the existing notifications and digests.
- **Existing follows and citation watches become rows of this table.**
  A new table is backfilled from the old ones, which stay readable.
- **Hidden until used:** a quiet "Watch this" (the eye icon) on a
  collection, a project, a search, a seed map or a funding search. It is
  the same affordance everywhere.

Size: M.

### F4. Agent runtime: plan, trace, approve, undo

**What competitors do better:**
- Elicit Research Agent, Consensus agent, ChatGPT deep research and
  Undermind:
  - show a plan you can edit before the run;
  - show a visible trace of steps;
  - produce a cited report;
  - let you pick which of the sources found to import.
- ReadCube, Readwise and Beaver act on the library from chat ("tag
  these", "fetch PDFs"), with an approval step and undo.

**Build:**
- **A `research_runs` job kind.** The member's model gets a fixed tool
  set taken from existing internal functions:
  - semantic and full-text search of the shelf;
  - OpenAlex and Semantic Scholar search, including snippet search;
  - citation expansion through F2;
  - reading a paper's passages;
  - proposing library actions.
- **Plan first.** The run shows the plan for approval or editing, unless
  the member skips that step.
- **Trace.** Every step is written to the run, so the trace is visible
  and can be reported with the search strategy. Librarians criticise
  deep-research tools for exactly this gap.
- **The report uses F1 anchors.** Papers it found but the shelf lacks
  appear as a "Proposed papers" list with tick boxes that go to the
  project inbox.
- **Library edits are proposals.** They apply only when the member
  approves, and they go through F5, so they can be undone.
- **Threads.** Saved per project and private to each member, as Gemini
  Notebook does. A member can share a thread to the project.
- **Where it appears:** an "Investigate…" entry in the project's Ask box,
  once the member's AI is ready.

Size: L. It also powers reference check (§2C), matrix extraction (§2D)
and audio overviews (§2F).

### F5. Operation journal: undo, batch edit, audit

**What competitors do better:**
- Zotero 10 has undo/redo and batch editing.
- DistillerSR keeps an audit trail.
- The agentic tools need reversible edits.

**Build:**
- **An `operations` table:** actor (member or agent run), target, the
  JSON patch going forward and backward, and a time.
- **Metadata, tag, collection and merge edits write to it.**
- **Undo:** an "Undo" toast after an edit, plus Ctrl+Z on the library
  list.
- **Batch edit:** a "Change field…" action on a selection in the
  library.

Size: M.

### F6. Live documents (revisits a non-goal)

**What competitors do better:**
- Overleaf, Google Docs, Typst and TeXlyre offer real-time co-editing
  with cursors, and suggestion mode with accept and reject.
- Overleaf's self-hosted Community Edition does **not** have track
  changes or comments. A self-hosted tool that has both has a real
  opening.

ResearchShelf saves last-write-wins with version history, so
simultaneous edits can be lost.

**Build:**
- **Yjs for the CRDT:**
  - y-codemirror.next (MIT) in the LaTeX and Markdown editors;
  - pycrdt (MIT) on the server, with the document state stored as a blob
    and the existing versions kept as snapshots.
- **Transport:** a WebSocket endpoint per manuscript, with HTTP
  long-polling as a fallback for proxies that block WebSockets.
- **Suggestion mode:** suggestions are attributed ranges stored as marks,
  accepted or rejected per range. Review comments are anchored to Yjs
  relative positions, so they survive edits.
- **The non-goal to change:** SPEC lists "heavyweight realtime infra
  (polling over websockets at lab scale)" as a non-goal. Change it to
  allow live editing for documents only, with no extra services: Yjs
  runs inside the existing process and needs no Redis.
- **Later:** the wiki and shared notebook entries can use the same core.

Size: L. It is the single most visible gap for co-authors.

---

## 2. Area by area

Each item names the tool that does it better, what ResearchShelf will
do, where it appears in the app (hidden until used), and any new
settings.

### 2A. Reader and annotations

| Better elsewhere | ResearchShelf integration | Where it appears | Size |
|---|---|---|---|
| Zotero: EPUB and snapshot annotation | EPUB (epub.js, MIT) and saved web clips render in the text view with the same highlight and comment layer. Their anchors are character ranges, not PDF boxes (F1) | Opens automatically for EPUB and clip items | M |
| Zotero iPad, Readwise: stylus ink | Ink annotations from pointer events with pen pressure, stored as paths in page fractions, exported as PDF ink annotations | A pen tool that appears only when a pen is detected (`pointerType === 'pen'`) | M |
| Zotero 8/10: underline, notes, search by colour or tag | Underline and sticky-note annotation types; annotations can be filtered and searched by colour, tag and comment | The reader sidebar filter, and search results | S |
| Zotero 9, Better Notes, EndNote "Cite from PDF" | Annotation → note templates (Markdown, with `[[citekey]]` and page links back). Image annotations insert into manuscripts as figures with their citation | The "…" menu on a highlight, and the editor's evidence picker | S |
| Zotero 9/10, Speechify: read-aloud for papers | Narration skips citations, headers, footers, figures, tables and equations; highlights each sentence as it reads; and a key highlights the sentence just heard | The existing narration player | M |
| Semantic Reader: citation cards | Clicking an in-text citation shows the cited paper's TLDR (F2) and a badge for "in your library" or "cited by N of your papers" | The existing citation popover | S |
| Semantic Reader: skimming highlights | Optional Goal, Method and Result highlights from the member's model, saved per paper | A "Skim" toggle, shown only when AI is ready | S |
| Zotero 10: reflowable mode that maps back to the PDF | Check that highlights made in the text view land on the right PDF coordinates; fix them through F1 if not | — | S |

### 2B. Library

| Better elsewhere | ResearchShelf integration | Size |
|---|---|---|
| Zotero 10 | Undo/redo and batch edit (F5) | — |
| Zotero 10: nested advanced search | Advanced search with nested conditions, saved as **smart collections** that update themselves | M |
| Better BibTeX: auto-export and pull export | A live `.bib` / CSL-JSON URL per collection or project, behind a secret token. It works with Overleaf's "link from URL", Quarto and pandoc, and closes the Word/Docs gap without writing plugins | S |
| JabRef: paste a citation | "Paste a reference": the text is parsed by rules, then by the model if one is ready, then matched against Crossref, then added | S |
| Citavi: spreadsheet round-trip | Export the literature matrix to a spreadsheet and re-import it, filling only empty cells | S |
| Zotero: rename files from metadata | **Uploaded and fetched files only.** Library folders are the user's own and stay untouched, as the invariant requires | S |

### 2C. Discovery, citations and integrity

| Better elsewhere | ResearchShelf integration | Size |
|---|---|---|
| scite: stance across the whole literature | Citation context gains an "Across the literature" tab. Semantic Scholar supplies the citing sentences (F2), which are labelled supports, contrasts or mentions by the member's model on demand and cached. Counts appear as badges on the paper page. We do **not** claim scite-scale coverage; the panel shows how many statements were checked | M |
| scite: Reference Check; Overleaf: Citation Reviewer | **Reference check** in the manuscript audit, also run on an uploaded PDF. For every reference it shows notices of every type (F2), global stance counts, and claims that look unsupported. The checks are anchored claim-by-claim using F1 and F4 | M |
| Covidence, ResearchRabbit, Zotero: retraction flags where papers are used | Flags in library lists, search results, the citation picker, the BibTeX export warning and the screening list, plus a "Hide retracted" filter in discovery | S |
| Litmaps, ResearchRabbit: seed maps | **Seed map:** pick papers, then plot them on time × citations, with the axes and node size chosen by the user. It can be expanded by references, citations or similar papers, with checkpoints to step back to. "Watch this map" uses F3 | M |
| Connected Papers: prior and derivative works | Prior and derivative works for a project, using shared references and shared citations. This extends the gap finder | S |
| Inciteful: path finder | "How are these two papers connected?": the shortest citation path through F2 | S |
| Semantic Scholar: feeds and recommendations | "Similar to this collection" watches use Semantic Scholar recommendations from positive and negative examples (the dismissed papers) | S |
| Undermind, Scholar Labs, Asta | Deep search through F4, over open data | — |
| OpenAlex | FWCI on paper pages, and OpenAlex semantic search as a Find-papers mode | S |

### 2D. Systematic review and synthesis

The statistics are pure Python with no numpy, which is enough for review
sizes. Tests compare the results with fixtures generated once from R
metafor; no R is needed in CI.

| Better elsewhere | ResearchShelf integration | Size |
|---|---|---|
| RevMan, Cochrane Handbook | **REML as the default τ² estimator**, with Paule–Mandel and DerSimonian–Laird selectable. Existing analyses keep DL: the stored meaning doesn't change, and new analyses default to REML. HKSJ confidence intervals when τ² > 0 and k > 2, and prediction intervals | M |
| metafor, JASP | Funnel plot, plus a small-study test only when k ≥ 10 (Egger for mean differences; Peters or Harbord for odds ratios, as the Handbook advises). Subgroups with a test for differences between them. Leave-one-out, and "exclude high risk of bias" using the existing judgments | M |
| RevMan | Mantel–Haenszel and Peto pooling for binary data | S |
| GRADEpro | GRADE certainty per outcome (five reasons to downgrade, three to upgrade), with risk of bias, inconsistency and imprecision pre-filled from data the project already holds; a Summary-of-findings table exported as HTML or .docx | M |
| robvis | QUADAS-2; ROBINS-I V2 added as a new tool id with V1 kept; summary bars weighted by meta-analysis weight | S |
| ASReview, Rayyan, Covidence | **Prioritised screening:** TF-IDF and Naive Bayes in pure Python (or scikit-learn as an optional extra), retrained as a job. It is hidden from blinded second reviewers, never excludes anything automatically, and shows a stopping hint ("the last 200 were all irrelevant") | M |
| Covidence, Elicit, Nested Knowledge | **AI as second reviewer:** screening suggestions with the criterion and quote behind them, and **matrix extraction** with an F1 quote per cell. Every cell is accepted or rejected by a person. Numbers are labelled "verify": the published evidence says AI misses numeric outcomes | M |
| PRISMA-S, the PRISMA2020 app | A search log per source (database, platform, the search string, date, limits, count), feeding a PRISMA diagram with an "other sources" arm and counts per source | S |
| ASySD | Fuzzy deduplication when importing database exports, with a review screen and the method recorded for PRISMA-S | S |
| Covidence | Integrity flags in screening | — |

### 2E. Writing and publishing

| Better elsewhere | ResearchShelf integration | Size |
|---|---|---|
| Overleaf, Docs | Live co-editing and suggestions (F6) | — |
| Zotero, Paperpile, Mendeley: 10,000+ styles | **Full CSL:** citeproc-py (BSD) on the server plus the CSL styles repository (CC BY-SA) shipped as a data package. The six built-in styles stay as fast defaults, and a style search finds the rest. Existing stored style ids keep their meaning | M |
| Overleaf: SyncTeX | Compile with `-synctex=1` / `--synctex` and query it with the `synctex` CLI. Clicking the PDF preview jumps to the source line, and Ctrl+click in the source jumps to the PDF | M |
| Overleaf, the roadmap: multi-file projects | Multi-file manuscripts with a file tree, figure upload, `\input` and `\include`. This is the existing roadmap item, and it is a prerequisite for real templates | L |
| Writefull, Grammarly | **Grammar and spelling that run in the browser** with Harper (Apache-2.0, WASM), so no text leaves the device. LaTeX commands and maths are masked before checking. Optionally a LanguageTool server URL set by the admin | M |
| Overleaf | A LaTeX-aware word count (texcount), shown in the status bar | S |
| Overleaf Error Assist | "Explain this error" on compile failures, using the member's model, with a suggested fix applied as a suggestion (F6) | S |
| arxiv_latex_cleaner, arXiv 2025–26 | The bundle prunes unused files, removes `\todo` commands, optionally downsizes images, can ship the `.bib` instead of the `.bbl` (arXiv now accepts it), and writes the `00README` with `texlive_version` | S |
| Overleaf: Git | A smart-HTTP Git remote per manuscript (dulwich), authenticated with the member's API key | M |
| Overleaf: template gallery, MyST's 400+ templates | "Start from a template zip or URL", once projects are multi-file, plus a curated list of CTAN classes with links | S |
| MyST, Quarto, Pandoc | JATS export (Markdown manuscripts, through pandoc when installed) | S |
| Typst | Typst as a third engine. Optional and later | L |
| iThenticate | **Not replicable.** The overlap check gains an optional comparison against open-access full text for the shelf's own works, and a pointer to the institution's iThenticate | — |
| Word and Docs plugins | **Still a non-goal.** The live `.bib` / CSL-JSON URLs (2B) and the Zotero bridge cover it | — |

### 2F. AI, studying and listening

| Better elsewhere | ResearchShelf integration | Size |
|---|---|---|
| Consensus, Elicit, Beaver | Quote-level grounding and abstaining (F1) | — |
| Gemini Notebook, ChatGPT deep research | Saved threads and an investigation agent with plan, trace and report (F4) | — |
| Gemini Notebook Audio Overview; ElevenReader GenFM | **Audio overview** of a paper, a collection or a project's reading list. The member's model writes a two-host script grounded in anchored passages, in "deep dive", "brief" or "critique" format. Each line is voiced with a different voice from the existing narration providers, and the episode is stored as a narration with a transcript that links to the sources | M |
| Anki 23.10+, RemNote: FSRS | FSRS replaces SM-2 for new reviews. Its state lives in a new table, and existing SM-2 cards migrate on their next review. Quizzes are generated from summaries | S |
| Consensus figures, Undermind | Questions about figures go to the vision model on an area snapshot. This extends the existing transcription | S |
| Gemini Notebook mind map | **Skipped.** The topic map on the roadmap covers the useful part | — |
| Elicit, Consensus, Undermind APIs | Optional external search providers for F4, each behind its own switch and the member's own key. Later | — |

### 2G. Lab, grants and profile

| Better elsewhere | ResearchShelf integration | Size |
|---|---|---|
| Instrumentl, GrantForward, Pivot-RP, SPIN | **Open calls:** Grants.gov `search2` (no key needed), plus the EU Funding & Tenders portal as an optional, fail-soft source. They are matched on the project's keywords and the lab's papers, and "Watch these calls" uses F3 and digests. Calls appear next to past awards in "Who funds work like this?" | M |
| Dimensions, Gateway to Research, CORDIS | Past UK (GtR, no key) and EU (CORDIS bulk data) awards join NIH and NSF | S |
| SciENcv, ERC | **CV and biosketch output:** an ERC-style track record, a general academic CV (.docx/LaTeX), and an NSF/NIH "prefill sheet" that does **not** imitate the forms SciENcv must generate. It lists what to paste where | S |
| Zenodo | **Deposit to Zenodo** from a manuscript's bundle or a project's files, with the member's token. It goes to the Zenodo sandbox first (a preview mode), and the DOI is stored on the paper. This moves from "Then" to now | M |
| Researchfish closing on 2027-07-31 | **Outputs per grant:** papers, datasets and Zenodo DOIs linked to a grant, exported as a report | S |
| Obsidian Zotero Integration | **Two-way vault:** re-importing a vault folder updates the Notes section of each paper by citekey, using three-way merge against what was exported last, and keeps both versions when they conflict | M |
| OSF | Store a pre-registration DOI on a project's protocol. ResearchShelf links to OSF rather than copying its templates | S |
| GitHub Projects | A timeline view of milestones, grant deadlines and reading-group sessions | S |
| eLabFTW, RSpace | Links to experiments on notebook entries (by URL or `.eln` reference) | S |

---

## 3. Deliberately not built

- **What a self-hosted tool cannot replicate:**
  - scite's 1.6B classified citation statements and its publisher
    full-text deals;
  - iThenticate's corpus;
  - Dimensions' links between grants, patents and trials;
  - Google Scholar, which has no API;
  - Consensus's and Elicit's paywalled full-text indexes.
  ResearchShelf rents the open equivalents instead (F2), and could later
  offer the paid services as optional providers through members' own
  keys.
- **Electronic lab notebook compliance:**
  - RFC 3161 timestamps, Part 11 signatures, witnessing, and inventory.
  - These carry legal weight and need validation, and eLabFTW and RSpace
    are open-source and self-hosted. ResearchShelf links to them.
- **Writing to ORCID:** this needs a member institution's credentials.
- **Word, Docs and Pages plugins:** they are costly to keep working
  across versions. Live bibliography URLs plus Zotero cover the need.
- **Overlap with generic productivity tools:** Notion-style databases,
  supertags, meeting transcription, Heptabase whiteboards, sprints and
  iterations, Dryad and Figshare (once Zenodo exists), and Form 990
  insights.
- **Shown publicly:** an alphaXiv-style public comment layer. It needs
  network effects, and it runs against a private lab server.

---

## 4. Order: stacked phases, one PR each

| Phase | Contents | Why this order |
|---|---|---|
| 1 | §0 OpenAlex key and budget, F2 data layer, retraction flags everywhere, FWCI, TLDR popovers | Fixes a live breakage; everything after reads from F2. **Shipped:** the shared OpenAlex and Semantic Scholar clients, the metrics and summary cache, the local Retraction Watch copy, flags in search, the inbox, screening and the citation picker. **Moved to phase 5:** references, citation contexts and maps from the cache (they ship with their features), and the BibTeX export warning (the manuscript audit already catches cited retractions) |
| 2 | F1 anchors and show-me-where, grounding and abstaining in Ask and drafts, F5 undo and batch edit | Trust before more AI. **Shipped:** anchors and the reader's exact-words highlight, verified quotes and `NOT_FOUND` in Ask, the draft support check, links from citation contexts and reader selections, the journal with undo, redo, history and batch edit. **Kept as is:** claim evidence already points at highlights, which are exact. **Moved:** cite-from-PDF in the editor to phase 4; anchored matrix cells and reference check stay in phase 6 |
| 3 | Meta-analysis methods (REML, HKSJ, prediction intervals, funnel and tests, subgroups, leave-one-out, MH/Peto), GRADE and Summary of findings, QUADAS-2, ROBINS-I V2, PRISMA-S log, fuzzy deduplication | Self-contained; closes the gaps an editor would flag. **Shipped:** all of these, plus summary bars weighted by meta-analysis weight. **Moved:** prioritised screening and AI second reviewer stay in phase 6; the fuzzy match is used for review imports, not yet for the library's duplicate finder |
| 4 | Writing quick wins: full CSL, SyncTeX, word count, browser grammar, error explanation, arXiv bundle improvements, live `.bib` URLs, paste-a-reference | High value, small pieces |
| 5 | F3 unified watches, then seed maps, prior and derivative works, path finder, collection recommendations, open funding calls, GtR and CORDIS | One scheduler for every monitor |
| 6 | F4 agent runtime: investigate, threads, reference check, AI screening suggestions and matrix extraction, audio overviews | Needs F1, F2 and F5 |
| 7 | Multi-file manuscripts, then F6 live co-editing and suggestions, then a Git remote and template zips | Largest change; multi-file first so CRDT documents are per file |
| 8 | Reader: EPUB and snapshots, ink, annotation types and search, note templates, read-aloud improvements, skimming, FSRS | Independent; can run alongside 6–7 |
| 9 | Lab: Zenodo deposit, outputs per grant, CV formats, two-way vault, OSF link, timeline, ELN links | Small and independent |

**New settings,** all declared in `settings_registry` and each switch
listed on the outbound-services page:

- **Keys and budgets:**
  - `openalex_api_key`
  - `openalex_daily_budget_cents`
  - `semantic_scholar_api_key`
- **Switches for outside services:**
  - `retraction_mirror_enabled` (Crossref GitLab)
  - `global_citation_context_enabled`
  - `funding_calls_enabled` (Grants.gov, EU portal)
  - `funding_awards_intl_enabled` (GtR, CORDIS)
  - `zenodo_enabled`, with a sandbox/production choice
- **Optional local or admin-run services:**
  - `languagetool_url` (optional)
  - `live_editing_enabled` (default on)
  - `screening_prioritisation_enabled`
  - `agent_runs_enabled`, with `agent_max_steps`

Personal tokens (Zenodo, and later Elicit, Consensus or Undermind) live
on the member's Connections page next to their AI connection.

**Dependencies:**
- Required: citeproc-py (BSD) and the CSL styles data (CC BY-SA, shipped
  as data).
- Optional extras:
  - `[realtime]`: pycrdt (MIT);
  - `[git]`: dulwich (Apache-2.0);
  - `[ml]`: scikit-learn.
- Front end: y-codemirror.next and yjs (MIT), epub.js (BSD), and Harper
  WASM (Apache-2.0).

**Risks:**
- **F6** touches the editor's whole save path. It needs a migration of
  existing content into Yjs state, a fallback to the current save path
  when WebSockets are blocked, and careful browser testing with two
  sessions editing at once.
- **F4** can be expensive on a member's own key. Cap the number of steps,
  and show the number of calls and an estimated cost before each run.
- **Global citation context** sends DOIs to Semantic Scholar. It is
  covered by its own switch, which is off by default when
  `semantic_scholar_enabled` is off.

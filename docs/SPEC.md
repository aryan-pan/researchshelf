# ResearchShelf — Architecture & Product Spec

A self-hosted, server-first library for research papers: one server owns the
library, any browser is a client. Zotero-adjacent, but built around four
things Zotero can't do well:

1. **Team libraries on your own hardware.** Zotero groups route through
   zotero.org (300MB free storage, files on their servers). ResearchShelf
   makes a shared lab library a first-class, self-hosted concept with
   per-library roles.
2. **A researcher workflow, not just filing.** The loop a researcher lives is
   *discover → triage → read → take notes → cite*. Reading states, a
   triage-first library view, per-paper notes that assemble into a literature
   review, and one-click citekeys serve that loop directly.
3. **Projects with a discovery inbox.** A project is a workspace around one
   research question: its own papers, a written brief, and an inbox that
   fills with newly published matches to watch keywords — accepted or
   dismissed like an email inbox.
4. **Agent access as a first-class API.** Any LLM agent holding a bearer
   token can read a project's full context as Markdown and post paper
   suggestions back, idempotently. The server doesn't embed an LLM; it gives
   one a well-shaped place to work.

## Design principles

- **Filesystem is the source of truth for files.** A library points at a
  folder of PDFs; the server scans and indexes it in place. Metadata lives
  in the database, files stay portable. Deleting
  ResearchShelf leaves a folder of PDFs.
- **Zero-config core, optional sidecars.** The core is one container with
  SQLite. GROBID, Meilisearch, and an LLM runtime are optional add-ons the
  server detects and uses when present.
- **API-first.** Everything the UI does goes through the REST API, so
  Obsidian plugins, CI jobs pulling a `.bib`, and agents are all first-class.
- **Every feature works on a phone.** The web UI is a responsive SPA; there
  is no capability that requires a desktop.
- **Don't fight Zotero's moats — interoperate.** Capture: implement the
  Zotero connector's local HTTP protocol so the official browser extension
  can save into ResearchShelf. Word-processor cite-while-you-write: punt;
  serve BibTeX/CSL-JSON/RIS and let pandoc/Word+Zotero handle those
  documents. Writing itself, however, is native — LaTeX or rich text, both
  citing straight from the shelf; see Manuscripts.

## Multi-user model

- **Users**: the first registered user becomes admin; after that, admins
  create accounts (self-registration is off by default, toggleable in
  server settings), or people sign in through the institution's identity
  provider (below).
- **Libraries**: each library maps to one folder on disk and has members.
- **Roles** per library:
  - `viewer` — read papers, search, export, keep private reading state/notes.
  - `editor` — everything above, plus scan, edit metadata, manage collections.
  - `owner` — everything above, plus manage members and library settings.
  - Server admins implicitly have owner rights everywhere.
- **Per-user state on shared papers**: reading status/progress and notes are
  always per-user. The library activity feed ("team pulse") shows papers
  added, members' reading milestones, and shared highlights and comments;
  notes never appear in it.
- **Projects are personal** to their creator today; shared projects are on
  the roadmap.

### Single sign-on (OpenID Connect)

With `sso_enabled`, an issuer URL and a client ID (plus a secret for
confidential clients), the sign-in page shows a button that runs the
OpenID Connect authorization-code flow with PKCE, `state` and `nonce`
against Keycloak, Authentik, Google Workspace, Microsoft Entra ID, Okta
or any compliant provider. The redirect address to register is
`<public_url>/api/auth/sso/callback`.

- The provider's discovery document is cached for an hour and must name
  the configured issuer. The ID token's signature is checked against its
  JWKS (RS256 or ES256; anything else is refused), along with issuer,
  audience, expiry and nonce.
- Accounts are found by provider identity (`oidc_identities`: issuer +
  subject), so a changed email at the provider still finds the same
  account; a first sign-in links to the account with the same verified
  email, or creates one when `sso_create_accounts` is on.
  `sso_allowed_domains` limits which email domains may sign in this way.
  An unverified email is refused.
- A login attempt (`oidc_logins`) lives ten minutes and works once. The
  callback never puts a token in a URL: it redirects to the sign-in page
  with a one-time code that page trades for a session
  (`POST /api/auth/sso/exchange`), which then works like any other
  sign-in (sessions list, expiry, sign-out).
- Password sign-in keeps working alongside, so an admin is never locked
  out by a misconfigured provider. Errors return to the sign-in page in
  plain words.

```
GET  /api/auth/sso/start?next=/path          redirect to the provider
GET  /api/auth/sso/callback                  the provider's redirect back
POST /api/auth/sso/exchange                  one-time code → session token
```

### Public share links

Handing a reading list to a student, a collaborator, or a reviewer should
not require giving them an account. An owner can mint an unguessable link
to one **library, collection, or project**; anyone holding it gets a
chrome-less read-only page with no login.

A share is a *capability*, not an identity. The token never resolves to a
user, so it carries no role and reaches nothing but the papers of its own
scope: no other library, no writes, no admin or account endpoints, and none
of the per-user layer (notes, highlights, comments, tags, reading state,
member names) that belongs to people who never opted in. Only bibliographic
metadata crosses the boundary.

Defaults are conservative: sharing is off until a link is minted, **PDF
downloads are opt-in per share** (titles and abstracts are bibliographic
facts; the PDF files themselves are often licensed to the sharer alone),
expiry is optional, and revoking a link deletes it — the token stops
resolving on the next request. Only the token's sha256 is stored, so the
link is shown once at creation; the owner sees each live link with its
scope, download setting, expiry, and how many times it has been opened.
Invalid, revoked, and expired tokens are answered identically with 404.

A link also lives only as long as the ownership that minted it: the check
that gated creation is re-run on every read, so deleting the target,
demoting its creator, or deleting their account all retire the link.

## Projects and the discovery inbox

A project carries:

- a **brief** (Markdown): the research intent, scope, what counts as relevant;
- **keywords**: comma-separated terms the built-in discovery watches;
- **papers**: links to papers in any library the owner can access;
- an **inbox** of suggestions with `pending / accepted / dismissed` status.

Suggestions arrive from two sources:

- **Built-in discovery**: `POST /api/projects/{id}/refresh` starts a
  background job (`202 JobOut`, report `SuggestionBatchResult`) that
  searches arXiv and OpenAlex for the keywords (no API keys needed;
  OpenAlex covers journals and conferences beyond preprints) and fetches
  the project's feeds. The web UI starts one when a project is opened and
  its last refresh is older than `discovery_stale_hours`, and a server
  scheduler (`inbox.py`, switch `discovery_scheduled`) refreshes every
  project with keywords or feeds on the same window, so inboxes fill even
  when nobody opens them. Refreshes of one project are serialized, so the
  scheduler and a member never file the same result twice. Additional
  built-in sources (Crossref alerts) follow the same insert path.
- **Feeds**: RSS/Atom subscriptions per project (journal alert feeds,
  conference pages, lab blogs). Subscribing only saves the URL; the next
  refresh fetches it and fills in its title. Entries are parsed for
  DOI/arXiv ids where present; items without either are deduplicated by URL. Feeds count as
  built-in discovery: while an admin has it switched off, subscriptions
  are saved but never fetched.
- **Agents**: any process holding a user token can post suggestions.

Deduplication is by DOI / arXiv id against both existing suggestions and
papers already in the project, which makes posting idempotent. Accepting a
suggestion files it into the project: a copy already in one of the
accepter's libraries is linked; otherwise, given a `library_id` the accepter
can edit, the paper is added there from the suggestion's own metadata and a
background job (`inbox-pdf`) fetches its legal open-access PDF when there is
one (respecting `open_access_download_enabled`). The response
(`SuggestionDecision`) says which happened (`linked` / `added` / `none`),
names the library, and carries the PDF job. The inbox remembers the chosen
library per project in the browser.

### Agent contract

`GET /api/projects/{id}/brief` returns the whole project as Markdown — name,
keywords, brief, every collected paper with metadata/abstract and the owner's
notes — followed by instructions for posting suggestions back
(`POST /api/projects/{id}/suggestions`, JSON array, `reason` field for a
one-sentence relevance justification). A typical loop for Claude or any
tool-using LLM:

1. read the brief;
2. search external sources (arXiv, OpenAlex, Semantic Scholar);
3. post candidates with reasons — duplicates are ignored server-side;
4. the researcher triages them in the project inbox.

Agents can also supply reference lists (`PUT /api/papers/{id}/references`),
which feed the citation graphs — the same ingestion path the GROBID pass
uses.

The **MCP server** wraps this contract as tools, a thin client over the
REST API that touches no database. It runs two ways:

- **Served at `/mcp`** (Streamable HTTP, stateless, JSON responses). Each
  request must carry an API key or sign-in token as `Authorization: Bearer`
  (401 otherwise); every tool call is made with that token in process, so
  the agent sees and does exactly what the key's owner can. Links the tools
  return use `public_url`, or the address the request came to. Admins can
  turn it off (`mcp_http_enabled`, on by default); the REST API is
  unaffected.
- **`researchshelf-mcp`**, a stdio program run where the agent runs, for
  clients that only start local programs.

Tools:

- finding: `list_libraries`, `search_papers` (metadata + full text with
  snippets), `search_everything`, `semantic_search`, `similar_papers`,
  `get_paper`, `get_paper_summary`, `ask_papers` (follows the job to its
  answer; verified quotes come with reader links), `read_paper_text` (the
  extracted text by page, in chunks), `get_paper_facts` (FWCI, percentile,
  TL;DR, open-access link, retraction and correction notices; fetched if
  missing), `link_to_passage` (a reader link to exact words);
- editing, all in the library's edit history: `update_paper`,
  `batch_edit_papers`, `list_edit_history`, `undo_edit`;
- reading: `list_highlights`, `comment_on_highlight`, `read_note`/
  `write_note`, `set_reading_status`, `set_paper_tags`,
  `get_paper_references`/`set_paper_references`, `add_flashcards`;
- projects: `list_projects`, `get_project_brief`, `get_reading_order`,
  `list_project_inbox`, `suggest_papers`, `add_paper_to_project`,
  `get_citation_gaps`, `list_claims`/`add_claim`/`add_claim_evidence`,
  `get_literature_matrix`/`set_matrix_cell`, `list_notebook`/
  `add_notebook_entry`; project tasks: `list_project_tasks`, `add_project_task`; meta-analysis data: `list_meta_analyses`, `set_meta_study`;
- writing: `list_manuscripts`, `get_manuscript`, `update_manuscript`
  (the old text stays in version history), `suggest_citations`,
  `audit_manuscript`;
- adding and keeping up: `add_paper_by_identifier`, `create_paper_entry`,
  `get_for_you`. API error messages
(like the resolver's no-OA-PDF guidance) are surfaced as tool errors, since
agents act on the text they see. The REST contract stays simple enough to
use without it.

### Team tools: tasks, milestones, reading group, wiki

Four optional tools per project, kept out of the tab bar until the
project uses one; editors add them from the **＋** menu after the tabs.
Members read everything; editors create and change; viewers can still
answer reading-group invitations and move tasks assigned to them.

- **Tasks** (`project_tasks`): a three-column board (to do, doing, done)
  with an assignee, a due date and an optional linked paper. Assigning a
  task notifies the assignee.
- **Milestones** (`project_milestones`): a timeline for thesis chapters,
  proposals and defences. The milestone's owner submits it for sign-off;
  the named reviewer, or else any project owner, signs it off or sends it
  back with feedback (required). Nobody signs off their own milestone.
  Submitting and deciding notify the other side.
- **Reading group** (`reading_sessions`, `reading_session_rsvps`):
  journal-club sessions on a paper with a time, place or video link,
  presenter, agenda, RSVPs and takeaways afterwards. Scheduling notifies
  the members; the paper's group highlights and comments carry the
  discussion.
- **Wiki** (`wiki_pages`, `wiki_revisions`): Markdown pages with pinning
  (an onboarding reading list, lab conventions, how-tos) and the last 50
  earlier versions of each page to restore from.

Linked paper titles show only to members who can read the paper's
library. Everything goes with the project when it is deleted; duplicate
merges move links to the surviving paper. Notifications use the `team`
kind.

```
GET    /api/projects/{id}/team                       which tools are in use (counts) and members
GET    /api/projects/{id}/tasks                      POST to add; PATCH/DELETE /api/project-tasks/{id}
GET    /api/projects/{id}/milestones                 POST to add; PATCH/DELETE /api/project-milestones/{id}
POST   /api/project-milestones/{id}/submit           owner hands it in
POST   /api/project-milestones/{id}/decision         {approve, feedback}
GET    /api/projects/{id}/sessions                   POST to schedule; PATCH/DELETE /api/reading-sessions/{id}
PUT    /api/reading-sessions/{id}/rsvp               {answer: going|maybe|no}
GET    /api/projects/{id}/wiki                       POST to add a page
GET/PUT/DELETE /api/projects/{id}/wiki/{slug}        one page; /history for earlier versions
```

### Evidence synthesis: meta-analysis and risk of bias

Two more project tools behind the **＋** menu. Both draw on the review's
included papers when the project runs a systematic review with
inclusions, otherwise on all the project's papers; titles of papers a
member can't read are withheld. Viewers read, editors enter data.

- **Meta-analysis** (`meta_analyses`, `meta_studies`): one outcome per
  analysis with an effect measure: mean difference, Hedges' g,
  odds ratio, risk ratio, or "other" (estimates only). Each study is
  either raw group data (mean/SD/N, or events/N) or a reported estimate
  with its 95% CI (ratios on the log scale; SE from the CI width). Zero
  cells get a 0.5 correction; double-zero studies are not estimable.
  Pooling (`metastats`, pure Python, tested against scipy, statsmodels
  and metafor's published values) is inverse variance with a fixed or
  random-effects model; τ² by REML, Paule–Mandel or DerSimonian–Laird;
  optionally the Hartung–Knapp–Sidik–Jonkman interval (t, k − 1 df, when
  τ² > 0 and k ≥ 3); and, for fixed-effect odds and risk ratios from raw
  counts, Mantel–Haenszel or Peto. The method choice is stored per
  analysis (`meta_analysis_methods`): new analyses default to REML with
  HKSJ; an analysis without a row keeps pooling as DerSimonian–Laird with
  a normal interval and inverse variance, so stored results don't change.
  Results carry Q (χ² p-value), I² (τ²/(τ² + s²), which equals (Q − df)/Q
  for DerSimonian–Laird), τ² and, for random effects with k ≥ 3, a 95%
  prediction interval (t, k − 2 df, using the interval's standard error).
  A study whose numbers can't give an effect shows why and is left out.
  The forest plot is SVG (squares sized by weight, the pooled diamond, the
  prediction interval, the method, each study's overall risk of bias when
  assessed), downloadable as SVG; the data as CSV.
  *Checks and sensitivity* (collapsed until opened): a funnel plot with
  pseudo 95% limits; a small-study test only when k ≥ 10 (Harbord for odds
  ratios from counts, Egger otherwise; p < 0.10 flagged); leave-one-out;
  the analysis without studies at high risk of bias (high, serious or
  critical, from the final judgments of any tool); and subgroups, named
  per study (stored as `inputs.subgroup`), each pooled with the analysis's
  methods, with a χ² test for differences between them.
- **GRADE and Summary of findings** (`grade_assessments`, one per
  analysis): the starting level (randomised trials high, observational
  low) and a rating per domain: risk of bias, inconsistency,
  indirectness, imprecision, publication bias, and the three upgrades.
  Unrated domains take a suggestion with its reason, shown as
  "Suggested": risk of bias from the share of the weight at high risk or
  with some concerns; inconsistency from I² (≥ 50%) and a prediction
  interval that includes no effect; imprecision from an interval that
  includes no effect and a total below 300 events or 400 participants;
  publication bias from the small-study test; a large effect for
  observational ratios beyond 2 (or 5). Certainty is High, Moderate, Low
  or Very low. The Summary of findings table, with one row per analysis,
  gives the outcome, absolute effects per 1000 for ratio outcomes (the
  comparator's pooled risk and the corresponding risk), the relative
  effect, participants and studies, certainty, and the reasons. It is
  exported as HTML, or as .docx when python-docx is installed.
- **Risk of bias** (`rob_assessments`, `rob_consensus`): RoB 2 (five
  domains; low / some concerns / high), ROBINS-I (seven domains; low /
  moderate / serious / critical), ROBINS-I V2 (`robins_i_v2`, the 2024
  domain order, with "low, except for concerns about uncontrolled
  confounding"; V1 assessments stay as they are), or QUADAS-2 (four
  risk-of-bias domains and three applicability concerns; low / unclear /
  high; applicability is shown but not part of the overall judgment). Every editor assesses independently, with
  optional support text per domain; others' judgments stay hidden from a
  reviewer until they have made their own. The overall judgment defaults
  to the worst domain and can be overridden. Where reviewers differ, the
  disagreeing domains are marked and anyone with editor rights records a
  consensus. A study's final judgment is the consensus, or the
  assessments when they all agree. Shown as a traffic-light table and a
  summary bar chart, optionally weighted by a meta-analysis's study
  weights; exported as CSV.

```
GET    /api/projects/{id}/meta-analyses        analyses with studies and pooled results, eligible papers, measures
POST   /api/projects/{id}/meta-analyses        editor: {name, outcome, measure, model, group1, group2}
PATCH/DELETE /api/meta-analyses/{id}
PUT/DELETE   /api/meta-analyses/{id}/studies/{paper_id}   editor: {label, inputs}
GET    /api/meta-analyses/{id}/studies.csv
GET/PUT /api/meta-analyses/{id}/grade              editor PUT: {start, ratings: {domain: {change, note}}, importance, comment}
GET    /api/projects/{id}/summary-of-findings      rows; also .html and .docx
GET    /api/projects/{id}/risk-of-bias?tool=rob2|robins_i|robins_i_v2|quadas2  rows with mine / others (once mine exists) / consensus / final
PUT    /api/projects/{id}/risk-of-bias/{paper_id}           editor: {tool, judgments, notes, overall}
PUT    /api/projects/{id}/risk-of-bias/{paper_id}/consensus editor: {tool, judgments, overall}
GET    /api/projects/{id}/risk-of-bias.csv?tool=
```

### Grants, calendar feed, and ORCID publications

- **💰 Grants** (`grants`), another project tool behind the **＋** menu:
  each application's funder, programme, amount and currency, status
  (idea → drafting → submitted → awarded / declined / withdrawn),
  deadline, expected decision date, lead (a project member), link to the
  call and notes. Viewers read, editors edit; totals show what is under
  review and what has been awarded, per currency. **Who funds work like
  this?** (folded away, prefilled from the project's keywords) searches
  funded awards in NIH RePORTER and the NSF award database and offers to
  track an application to the same funder (`funding.py`; the
  `funding_search_enabled` privacy switch, on by default).
- **Calendar feed** (`calendar_feeds`): from Settings › Notifications a
  member gets a private iCalendar address listing, across their
  projects, milestone due dates, reading-group sessions, open grant
  deadlines and the tasks assigned to them. Calendar apps can't send
  headers, so the address carries a secret (stored hashed, shown once,
  rotatable and revocable), like a share link; each item links back to
  its project tab.
- **Your publications** (`user_orcids`): on the Profile page a member
  enters their ORCID iD and a library; their public ORCID record's works
  are filed there as metadata-only papers tagged `my-publications`
  (authors from Crossref when it is on), re-run to pick up new ones
  without duplicates. The publication list downloads as Markdown in any
  citation style, grouped by year, or as BibTeX (the `orcid_enabled`
  privacy switch).

```
GET    /api/projects/{id}/grants              grants, totals, statuses, whether funding search is on
POST   /api/projects/{id}/grants              editor
PATCH/DELETE /api/grants/{id}                 editor
GET    /api/projects/{id}/funding?q=          funded awards from NIH RePORTER and NSF
GET/POST/DELETE /api/me/calendar              feed status / new address (shown once) / turn off
GET    /api/calendar/{secret}.ics             the feed (no sign-in; the secret is the credential)
GET/PUT/DELETE /api/me/orcid                  {orcid, library_id}
POST   /api/me/orcid/import                   202 job → added / duplicates
GET    /api/me/cv.md?style=  /api/me/cv.bib   the publication list
```

### Claim ledger

A project's Claims tab holds its assertions ("warmup stabilizes early
training"), each linked to evidence: a highlight (`annotation_id`) or a
whole paper (`paper_id`), with a stance — supports or contradicts — and an
optional note. Tables: `project_claims` and `claim_evidence`. Viewers read
the ledger; editors write it. Linking evidence needs read access to its
library, and a collaborator who lacks that access still sees the link and
its stance, but not the quote, page or file details (`openable: false`);
an unreadable paper's title shows only if the paper is in the project. The
agent brief renders the ledger under the same rule. Deleting a project or
a highlight deletes its links, and a duplicate merge moves whole-paper
links to the keeper (highlight links follow their annotation).

```
GET/POST /api/projects/{id}/claims
PATCH/DELETE /api/projects/{id}/claims/{claim_id}
POST /api/projects/{id}/claims/{claim_id}/evidence
PATCH/DELETE /api/projects/{id}/claims/{claim_id}/evidence/{evidence_id}
```

### Project domains

A project picks its field (`domains.py`): general, computer science &
engineering, biomedical & health, psychology & behavioural science, social
sciences, physical sciences & mathematics, or humanities. The choice is a
preset of defaults, never a gate — every tool works for every field. It
decides which sources fill the inbox (arXiv for CS, physics and general;
**PubMed** via NCBI E-utilities for biomedical and psychology, behind its
own `discovery_pubmed_enabled` switch; OpenAlex for all), the literature
matrix columns offered as "suggested", the default screening exclusion
reasons, the suggested citation style, and whether a new project opens on
the Review tab (biomedical, psychology). Stored in `project_domains`; no
row is "general", so existing projects keep arXiv + OpenAlex.

### Systematic review

Any project can run a systematic review (Review tab;
`/api/projects/{id}/review|screening|prisma`, `review.py`):

- **Protocol**: question, PICO, inclusion and exclusion criteria, the
  exclusion reasons screeners choose from, single or dual screening, and
  the PRISMA counts that come from outside (duplicates removed before
  screening, records from other sources).
- **Screening** in two stages over the project's papers — title &
  abstract, then full text for what the first stage included. Editors
  record include / exclude (with a reason) / maybe. With single screening
  a decision settles the paper (a "maybe" leaves it open); with **dual
  screening** it takes two reviewers who agree, and anything else is a
  conflict. Reviewers are blind: a reviewer sees others' decisions on a
  paper only after recording their own, or once it is in conflict or
  resolved. Any editor can resolve (or reopen) a paper; a resolution
  overrides the votes. Agreement over double-screened papers is reported
  as percent agreement and Cohen's κ.
- **PRISMA 2020** flow counts (identified, duplicates removed, screened,
  excluded, full texts assessed, excluded with reasons, included) as the
  review stands, downloadable as an SVG diagram; the screening log (every
  paper, stage, status, reason and vote) exports as CSV.
- **Search log (PRISMA-S)** (`review_searches`): each database, register
  or other source searched, with platform, the exact search, date, limits
  and counts. A search is logged by hand or imported from its export
  (RIS, BibTeX or CSL-JSON, as a job): records go into a chosen library
  and the project; exact duplicates of records already in the review (DOI,
  arXiv id, normalized title, or a repeat within the file) are removed and
  counted; probable duplicates (title similarity ≥ 0.90 over character
  pairs, year within one, same first-author surname, no conflicting DOI)
  are held in `review_duplicate_candidates` for someone to mark as a
  duplicate (counted as removed) or a separate record (filed). PRISMA adds
  the log's duplicates to the protocol's, lists records per source, counts
  "other" sources in the other-sources arm, reports pending decisions, and
  names the deduplication method; the UI flags a log whose records exceed
  what reached the review. The log exports as CSV with the method.

### Literature matrix

A per-project extraction table (Matrix tab, `matrix_columns` /
`matrix_cells`): one row per project paper, columns of type text, number,
choice or yes/no, added by hand or from the domain's suggestions
(e.g. study design, sample size, risk of bias for biomedical; task,
datasets, metrics, code available for CS). Editors fill cells inline,
saved as they go; viewers read. Narrow to the papers the review included,
reorder or rename columns, export CSV. Project delete removes the review
and matrix; duplicate merges move votes, resolutions and cells to the kept
paper.

## Shared highlights & comments

The reader is built directly on pdf.js (the engine Firefox ships) rather
than wrapping a third-party viewer: shared annotations require owning the
annotation layer, and pdf.js's `TextLayer` gives real text selection while
keeping the reader lightweight. Selecting text offers a color highlight or a
comment; highlights are stored as normalized page-relative rects plus the
quoted text, so they render correctly at any zoom or screen size.

Annotations are **group-wide by design** (the Google-Docs model): every
library member sees every highlight and can reply in its thread; authors
(and admins) delete their own. Clicking a highlight in the page opens its
thread; clicking a thread in the panel jumps to the passage. Tables:
`annotations` (paper, author, page, rects, quote, color) and
`annotation_comments` (threaded replies).

While a reader is open, annotations sync live: the client polls every five
seconds (only while the tab is visible), compares a fingerprint of ids,
colors, and comment ids, and redraws only on change — reply drafts and
scroll position are untouched. Polling over SSE/WebSockets is a deliberate
minimalism choice at lab scale; the endpoint shape doesn't preclude a push
channel later.

Highlights also flow into the per-library notes export: each paper's
section carries the user's quotes as blockquotes with page numbers,
followed by the thread comments, next to their Markdown notes.

```
GET/POST /api/papers/{id}/annotations
POST /api/annotations/{id}/comments
DELETE /api/annotations/{id}
DELETE /api/annotations/{id}/comments/{cid}
```

Highlights and comments also surface in the team activity feed. Roadmap:
private-until-shared toggle.

**Area highlights** mark a figure, table or equation that has no
selectable text: the reader's ▭ mode drags a box on the page, saved as an
annotation with one rect plus an `annotation_areas` row. The reader crops
that region from the rendered page and uploads it as a PNG snapshot
(`data_dir/annotations/area-{id}.png`, at most 5 MB, author only), shown
in the thread panel. Area highlights export as PDF square annotations in
the highlighted PDF and as "*Area highlight* (p.N)" in the notes export;
deleting the highlight removes the snapshot.

```
PUT  /api/annotations/{id}/image             author: the area's PNG snapshot
GET  /api/annotations/{id}/image             the snapshot (anyone who can see the highlight)
```

## Reader extras: text view, transcription, side by side

- **Text view**: `GET /api/papers/{id}/text` returns the paper's text as
  paragraphs per page (lines rejoined, hyphenated breaks healed), from the
  same per-page extraction the passage index uses, falling back to OCR
  text. It is cached under `data_dir/text/` keyed by the file's hash, so a
  changed file is re-extracted, and removed when a duplicate is merged
  away. Typeface, size, spacing and tint are per-member preferences
  (`reader_text_*`).
- **Area transcription**: `POST /api/papers/{id}/transcribe` (multipart:
  a PNG `file` cropped in the browser from the rendered page, at most
  5 MB, and `target` `latex` or `csv`) is a job that asks the caller's
  model, image attached, for LaTeX or CSV only, and reports `{text}` or a
  readable error. Images go to every provider in its own format
  (Anthropic image blocks, OpenAI `image_url` data URLs, Ollama
  `images`, Responses `input_image` for a ChatGPT plan).
- **Side by side**: `/compare/{a}/{b}` shows two reader panes (iframes of
  the reader with `?pane=1`, which hides the way back), entered from a
  resolved citation's popover.

## Citation context

`POST /api/papers/{id}/citation-contexts {classify}` is a job over the
other papers with a file in the paper's library (those whose stored
references match it first; at most 500). For each it uses the parsed
bibliography (`bibliography.build` when missing, cached by file hash),
resolves entries to this paper with `resolve_entries` scoped to the
library, and keeps the sentences of the body text (before the references
heading) whose numeric or author–year markers map to those entries — up
to six per paper. With `classify` and a model available, one request
labels every sentence supports, contrasts or mentions; an unusable answer
leaves them unlabelled. Report: `{items: [{paper, sentences: [{text,
stance}]}], classified}`. The paper page shows it in a collapsed “How
it's cited in this library” section.

## Web clipping

The browser button is a bookmarklet built by the SPA for its own origin
(Library → Fetch paper). On the visited page it reads citation / Open
Graph / Dublin Core metadata, the selection and the readable text
(`article`, `main`, or the body), opens `/clip` on the server, and
`postMessage`s them to that window once it announces it is ready; `/clip`
only accepts the message from its opener. A page with a DOI (metadata,
or in the URL) or an arXiv address is added through `/resolve`; any
other page goes to `POST /api/libraries/{id}/clips`: a `webpage` item
(URL, access date, site as venue), the text as a Markdown snapshot
attachment that is also full-text indexed, the selection as the caller's
note, optional tags; 409 when the address is already saved in that
library. The server never fetches the page.

## AI models and “Explain this”

Every AI feature (explanations, summaries, flashcards, questions, drafts)
goes through one client (`llm.py`). The server's model is set under
Settings → Server → AI & writing assistant: Ollama, any OpenAI-compatible
endpoint (llama.cpp, vLLM, LM Studio, OpenRouter), OpenAI with an API key,
or Claude with an API key (the official Anthropic SDK; default model
`claude-opus-5-5`, adaptive reasoning with an optional effort setting,
streamed, with the server-side refusal fallback on models that take it).
Embeddings always come from the server's own Ollama or OpenAI-compatible
endpoint; Claude offers none, so semantic search says how to enable it.

When the admin allows it (`ai_member_connections`, on by default), each
member may connect their own model under Settings → AI connection, used
for their requests only (`ai_connections`, one row per member):

- **Claude API key** or **OpenAI API key**, billed to their account.
- **ChatGPT plan** (`ai_chatgpt_enabled`): OpenAI's Sign in with ChatGPT
  for open-source apps. OAuth with PKCE against `auth.openai.com`; the
  first sign-in registers this server as an agent for the member
  (`dynamic_agent_client` → an issued client id kept with a stable host
  id). The callback must be a loopback address, so the member pastes the
  address the browser lands on back into the page and the server finishes
  the exchange; the attempt (`chatgpt_logins`) is bound to that member
  and lives fifteen minutes. The ID token is verified against OpenAI's
  JWKS, plan usage (`chatgpt.tokens.use.direct`) must be granted, tokens
  refresh before expiry (serialized per member) and are revoked on
  disconnect. Requests go to the Responses API (streamed, `store: false`)
  and count against the member's plan; a usage-limit failure links to
  ChatGPT's usage settings. The page shows “You're using your ChatGPT
  plan” once and keeps a “Manage usage” link.

Claude subscriptions (Pro/Max) cannot be connected: Anthropic does not
allow third-party apps to offer claude.ai sign-in; a Claude API key is the
supported route.

**Explain this**: selecting text in the reader offers ✨ Explain when a
model is available to the reader (it is not shown otherwise). A small card
explains, defines, simplifies or translates the selection, grounded in the
text of its page and the neighbouring pages; answers are not stored.

```
GET    /api/me/ai                        what powers my AI features, what I may connect, my connection
PUT    /api/me/ai                        connect a Claude or OpenAI API key ({kind, api_key, model})
PATCH  /api/me/ai                        change my model; dismiss the ChatGPT welcome
DELETE /api/me/ai                        disconnect (revokes a ChatGPT sign-in)
POST   /api/me/ai/chatgpt/start          {url, redirect_uri} to open for the ChatGPT sign-in
POST   /api/me/ai/chatgpt/finish         {url}: the address the sign-in ended on
GET    /api/me/ai/chatgpt/models         models my plan may use
POST   /api/papers/{id}/explain          202 job: {text, mode, page, language} → {answer}
GET    /api/papers/{id}/text             reflowable text: {pages: [{page, paragraphs}]}
POST   /api/papers/{id}/citation-contexts  202 job: {classify} → {items, classified}
POST   /api/libraries/{id}/clips         editor: save a web page {url, title, text, selection, …}
POST   /api/papers/{id}/transcribe       202 job: multipart {file: PNG, target: latex|csv} → {text}
```

## Study tools: summaries and flashcards

When the writing assistant is configured, a paper page offers
**Summarize this paper**: a background job sends the paper's own
page-tagged passages to the chat model and stores a structured Markdown
summary (TL;DR, contributions, methods, results, limitations, page
references) in `paper_summaries`, one per paper, shared with everyone
who can read it and labelled with the model and who asked for it. A
failed rewrite keeps the earlier summary; editors can delete it.

**Flashcards** are personal (`flashcards`, one row per card and member):

- **From my highlights**: each of your text highlights on the paper
  becomes a fill-in-the-blank card (a number is blanked first, else the
  longest uncommon word), once per highlight; the back keeps the quote
  and page.
- **Write cards for me**: a background job asks the chat model for cards
  from the paper's text, favouring passages you highlighted.
- By hand, on a paper or on their own.

`/study` reviews due cards one at a time (Space reveals, 1–4 grades)
with SM-2 scheduling: *again* relearns today, *hard* / *good* / *easy*
grow the interval by the card's ease. Home shows how many are due, and
**Export for Anki** downloads them as tab-separated front/back/paper.
Duplicate merges move cards to the surviving paper. Nothing is sent
anywhere unless the writing assistant is set up; a remote endpoint is
named next to the button.

```
GET  /api/papers/{id}/summary                the summary, model readiness and endpoint disclosure
POST /api/papers/{id}/summary                202 job: write or rewrite it
DELETE /api/papers/{id}/summary              editor: remove it
GET  /api/me/flashcards                      my cards (?paper_id, ?due=true oldest due first)
GET  /api/me/flashcards/stats                due, total, learned (interval ≥ 21 days), reviewed today
POST /api/me/flashcards                      add a card (optionally on a paper)
PATCH/DELETE /api/me/flashcards/{id}         edit or delete one of my cards
POST /api/me/flashcards/{id}/review          grade again|hard|good|easy; rescheduled
GET  /api/me/flashcards/export.tsv           Anki-importable TSV
POST /api/papers/{id}/flashcards/from-highlights   cloze cards from my highlights
POST /api/papers/{id}/flashcards/generate    202 job: model-written cards ({count})
```

## Manuscripts — writing with your shelf

Manuscripts come in two modes, chosen when the draft is created: **rich
text** (Markdown, the default) and **LaTeX**. The mode lives in its own
table (`manuscript_formats`, keyed by manuscript id) because the schema is
additive-only — no row means LaTeX, so every manuscript written before
rich text existed keeps its exact behaviour.

### LaTeX mode

An Overleaf-style LaTeX editor (CodeMirror + stex highlighting) with
compile-on-demand and a PDF preview pane. Compilation is a background job
in a scratch directory holding exactly two files: `main.tex` and a
`references.bib` **generated from every library the owner can access**, in
a stable order so citekey collision suffixes never move between compiles.
The editor's cite picker searches libraries and inserts `\cite{<citekey>}`
using the same deterministic map (`GET /api/manuscripts/citekeys`), so
citations resolve without any .bib management. The engine is auto-detected
— tectonic (recommended: single self-contained binary), latexmk, or a bare
pdflatex+bibtex loop — with shell-escape disabled and a hard timeout.
Manuscript sources are untrusted, so a compile can only read and write its
own scratch directory and the engine's packages: TeX Live runs in kpathsea's
paranoid mode (`openin_any=p`/`openout_any=p`, covering bibtex too) and
latexmk ignores rc files; tectonic runs with `--untrusted` inside a
bubblewrap (`bwrap`) sandbox, and is skipped when bubblewrap is missing
because its own file layer still opens absolute and `..` paths.
LaTeX errors are a normal outcome delivered in the job report's log tail,
not a job failure, and missing packages/files are parsed out of the log
into `missing_files` so the UI can name them with install guidance.

### Starting points and submitting

A LaTeX manuscript can start from a venue's document class instead of the
plain article (`templates.py`): a thesis or report with chapters, IEEE
(IEEEtran), ACM (acmart), Elsevier (elsarticle), APS/AIP (REVTeX), AMS
(amsart), Beamer slides and a tikzposter poster, each with the
bibliography style the venue expects and a cite that resolves against the
generated `references.bib`. The choice appears in the New manuscript
dialog only once LaTeX is picked; templates whose class the server's TeX
Live lacks are listed as not installed (tectonic fetches any class).

The **Check draft** dialog ends with two submission tools:

- **Overlap with your libraries** (a job): the draft's prose, markup and
  math removed, is compared on 8-word shingles with the full-text index of
  the caller's libraries; candidates come from phrase probes into FTS5, so
  the cost stays bounded. Each source shows its share of the draft and the
  shared passages, before a journal's similarity check finds them.
- **Submission source**: a flat zip of `main.tex` (rich text converted;
  comments stripped by default because arXiv publishes the source), the
  bibliography, the last successful compile's `main.bbl` (kept as
  `manuscripts/ms-{id}.bbl`, since arXiv doesn't run BibTeX) and the
  manuscript's files, with preflight warnings for missing figures and
  inputs, folder paths in a flat bundle, an absent `.bbl`, awkward file
  names and arXiv's 50 MB limit.

### Rich-text mode

The same editor surface without the TeX: a Markdown document with a
formatting toolbar (heading, bold, italic, bullet and numbered lists,
quote, link) and a live preview beside it. The cite picker inserts
`[@citekey]`, rendered in the preview as the author-year label the export
will use (`GET /api/manuscripts/citations`), and the reference list is
generated at export time — the citekeys are `bibtex._citekey`'s, shared
with LaTeX mode and with library BibTeX export.

Export runs as a background job in two directions from one parsed
document:

- **PDF** — the Markdown is converted to a complete LaTeX document
  (`POST /api/manuscripts/{id}/compile`, same endpoint as LaTeX mode) and
  run through the existing compile path, so PDF export needs no dependency
  the LaTeX editor did not already need. `GET /api/manuscripts/{id}/latex`
  exposes the generated `.tex` for anyone moving a draft into a journal
  template.
- **Word** — `POST /api/manuscripts/{id}/docx` renders a `.docx` through
  the optional `researchshelf[docx]` extra (python-docx), with in-text
  citations resolved to author-year and a *References* heading appended;
  `GET /api/manuscripts/{id}/docx` downloads it. Without the extra the
  endpoint answers 422 with install guidance rather than failing a job.

Word export needs no LaTeX engine, so rich-text writing stays fully usable
on a server that has none — the editor only disables the PDF button and
says why.

**Project files**: each manuscript has an upload area
(`GET/POST /api/manuscripts/{id}/files`, `DELETE .../files/{name}`) whose
contents are copied into the compile scratch dir — figures, custom
`.sty`/`.cls`, extra `.tex` includes. An uploaded `references.bib`
replaces the generated bibliography; `main.tex` always comes from the
editor. In rich-text mode the rail inserts `![alt](figure.png)`, and the
same files are embedded into the `.docx`. Package availability is the
engine's: tectonic fetches any package on demand (the Overleaf-like
experience), TeX Live serves what's installed. Compiled PDFs, Word
exports, logs, and project files are derived data under the data directory
(`manuscripts/ms-{id}.pdf|.docx|.log`, `manuscripts/ms-{id}/`); table
`manuscripts` holds the source. Roadmap: collaborative editing.

### Related-work drafting

An optional writing assistant drafts a related-work passage from papers
the writer picks — by default the ones the draft already cites, plus the
manuscript's project papers as opt-in extras
(`GET/POST /api/manuscripts/{id}/draft-related-work`, editor role, a
background job). The model sees, per paper, the metadata and abstract and
the requesting writer's **own** note and highlights (never a colleague's),
capped to a fixed character budget, and is told to cite only those keys.

Grounding is enforced after generation rather than trusted: every
`\cite{…}` and `[@…]` in the output is parsed with the audit's and the
rich-text renderer's parsers, keys outside the chosen set are stripped and
listed in `removed_citations`, kept keys are rewritten into the
manuscript's own notation (`\cite` for LaTeX, `[@key]` for rich text), and
a draft left citing nothing comes back `grounded: false` so the editor asks
before inserting it. Citekeys come from `latex.papers_with_citekeys`, so a
drafted citation resolves exactly like a picked one.

Each cited sentence is then checked against the cited paper (`support` in
the report): the closest passage by shared content words, among the
paper's text and the writer's own highlights on it, is linked ("Show in
paper", through an anchor or the highlight), and a sentence with nothing
close is flagged "check that it says this". The dialog labels these as the
closest passage, not as a quote from the model. When the material supports
nothing the writer asked for, the model replies `NOT_FOUND` and the draft
reports that instead of writing around it.

Providers (`llm_provider`): off by default; **ollama** (recommended, runs
on the server) or **openai_compatible** (llama.cpp server, vLLM, LM Studio,
or a hosted API; optional key, masked whenever it is read back). When the
endpoint is neither loopback nor a private-network address, the Settings
form, the setup checklist, and the drafting dialog all state that the
selected papers' abstracts and the writer's notes and highlights are sent
to that host. An unreachable or misconfigured model is reported in plain
language in the job report, not as a job failure.

### Citation styles

Rich-text manuscripts pick a citation style (`manuscript_styles`; no row
means the original author–year format, so older drafts render
unchanged): APA 7th, Chicago author–date, Harvard, IEEE or Vancouver. The
style drives the preview's in-text labels, the Word export's labels and
ordered reference list, and the natbib options and `.bst` a PDF compile
uses (`ieeetr`/`unsrtnat` with `[numbers]` for numeric styles). Numeric
styles number works by first citation; the editor renumbers live as the
text changes. A manuscript started in a project whose domain prescribes a
style (biomedical → Vancouver, CS → IEEE, …) starts in it. LaTeX
manuscripts keep their own `\bibliographystyle`.

### Version history

Every save records the text (`manuscript_versions`). Saves by the same
writer closer together than `manuscript_version_gap_minutes` fold into one
version, so history follows writing sessions rather than keystrokes; a
manuscript's first edit records the text it replaces. Automatic versions
past `manuscript_versions_kept` are pruned; **named** versions, the
version a submission sent, and the safety copy taken before a restore are
kept. The History dialog shows a line diff between any version and the
current text; restoring keeps the replaced text as a named version, so a
restore can itself be undone.

### Review comments

Anyone who can read a manuscript (its author, and the members of the
project it belongs to — viewers included) can comment, optionally on a
quoted passage (select text, then open Comments); clicking the quote
selects it in the editor. Threads have one level of replies; the
commenter or anyone who can edit resolves them, and a new reply reopens a
resolved thread. Commenters edit only their own words; the manuscript's
author may delete any comment. Project viewers open the editor
read-only. New comments notify the author and everyone already in the
discussion (`manuscript` notification kind).

### Submissions and peer review

Each manuscript keeps a list of submissions (`manuscript_submissions`):
venue, manuscript number, submission-system link, notes and a status
(planned → submitted → under review → revisions requested → resubmitted →
accepted/rejected/withdrawn/published). Every status change is logged with
a date and note (`submission_events`); sending or resending keeps a named
version of exactly what was sent, linked from the submission. Reviewer
comments are pasted per reviewer and round and split into points
(numbered or bulleted items, else paragraphs; `reviewer_points`), each
with a status and the authors' response, and the **response-to-reviewers
letter** is generated from them as Markdown (all rounds or one).

## Listening — text-to-speech narration

Any paper with a PDF can be narrated and played like an audiobook from its
paper page. Generation is a background job: extract the text, drop the
bibliography (nobody wants citation strings read aloud), join
wrap-hyphenation, split into sentence chunks, synthesize, and store one
audio file under the data directory (`audio/paper-{id}` — derived data,
never in the user's library folder). The `paper_audio` table tracks one
narration per paper (provider, voice, size); regeneration replaces it.

Providers, chosen for natural voices (deliberately no espeak/robotic tier):

- **kokoro** — open-weights 82M model running on the server itself
  (CPU is faster than realtime; `pip install "researchshelf[tts]"` plus the
  `espeak-ng` system package). Nothing leaves the machine. Output is WAV.
- **openai** / **elevenlabs** — API keys in server settings; paper text is
  sent to the provider and billed per character. MP3 segments concatenate
  into one stream.

The player is the native `<audio>` element with speed chips (1–2×) and a
per-device resume position. Streaming (`GET /api/papers/{id}/audio/file`)
accepts the token as a query parameter — `<audio>` cannot send an
Authorization header, and seeking depends on the element issuing its own
range requests.

The reader has a listen bar with **click-to-jump**: click any sentence in
the PDF (or select text → "🎧 From here") and narration resumes from that
passage. The generation job saves its exact transcript as a sidecar
(`GET .../audio/transcript`); the client normalizes the clicked text and
the transcript to bare alphanumerics — pdf.js and pypdf disagree on
spacing and ligatures — locates the passage, and seeks to that fraction of
the audio's duration. Speech pace is near-constant across a document, so
proportional mapping lands within a couple of seconds without any
per-chunk timing metadata.

## Capture via the Zotero connector

`researchshelf-connector` is a small relay that implements the Zotero
connector's local HTTP protocol (127.0.0.1:23119) — ping/handshake,
`saveItems`, `saveAttachment`, `saveStandaloneAttachment`, `updateSession`,
`sessionProgress` — and forwards captures to a ResearchShelf server over the
normal REST API with a bearer token. The official browser extension therefore
works unmodified: the PDF is uploaded through `/upload`, then the
translator's metadata (title, creators, date, DOI, venue, abstract, tags,
arXiv id from the URL) overwrites the extracted metadata, and tags added in
the connector popup are merged in via `updateSession`. Snapshot HTML is
acknowledged but not stored. Items whose translator entry lists no PDF
attachment (abstract-only or paywalled pages) become metadata-only entries
— the attachment list is the deterministic signal, since `sessionProgress`
is polled while PDFs are still uploading.

## Full-text search

PDF text is extracted at ingest time (scan, upload, Zotero import; a scan
backfills papers that predate the index) into a SQLite FTS5 table, capped
per paper. The papers search endpoint combines metadata matching with FTS —
terms are individually quoted and ANDed so user input can't break the query
syntax — and full-text hits carry a match snippet in the response.

## Semantic search and asking questions

Each paper is cut into page-tagged passages (`paper_chunks`): its title and
abstract, then ~1,100-character windows of its text (OCR text when the PDF
has none), rebuilt when the file changes. Two capabilities sit on top:

- **Semantic search and similar papers** need an embedding model
  (`embedding_model`, served by the writing assistant's endpoint — Ollama
  `/api/embed` or OpenAI-compatible `/embeddings`). Passages get vectors;
  each paper gets one normalized vector (`paper_vectors`, the title/abstract
  passage weighted equally with the body mean). A library's editors start
  an index as a job; with `semantic_auto_index` a background indexer embeds
  new papers every `semantic_poll_seconds`. Search ranks the caller's
  readable papers by cosine and returns the best-matching passage; the
  search dialog shows these under "Related by meaning" after literal hits.
  Off by default: indexing sends every paper's text to the endpoint.
- **Ask a paper / ask a project** needs only the chat model. Retrieval
  picks the `ask_max_passages` most relevant passages — by meaning when the
  papers are embedded with the current model, otherwise BM25-style keyword
  overlap — and the model answers from those numbered passages only.
  It must back each claim with a short quote, written `[n: "words"]`; the
  server keeps a quote only when it finds it in passage `n` (see quote
  anchors below), shows it as the words the paper prints, and stores it as
  an anchor, so "Show in paper" opens the reader at those words. A claim
  whose quote isn't in the passage keeps its citation as `[n?]` and the
  answer says how many quotes were dropped. Citations to passages it wasn't
  given are removed; an answer with no citation is flagged as ungrounded;
  when nothing in the passages answers the question the model replies
  `NOT_FOUND` and the panel says "Not found in this paper" instead of
  guessing. Project questions use only project papers the asker can read.
  Asking runs as a user-scoped job; remote endpoints are disclosed.

### Quote anchors: "show me where"

An anchor (`anchors`) is a quote verified against a paper's text, with its
page. Matching compares letters and digits only (so hyphenation, ligatures,
curly quotes and spacing don't matter), exactly first and then by
similarity (at least 0.85); a near match may drop a word but never change
a number. Anchors come from Ask (`source` "ask"), draft support ("draft")
and "🔗 Link" on a reader selection ("link", `POST
/api/papers/{id}/anchors`, 404 when the selection isn't in the extracted
text). `GET /api/anchors/{id}` needs read access to the paper's library.
`GET /api/papers/{id}/locate?quote=&page=` finds a quote without storing
it; citation-context sentences link through it.

The reader takes `?anchor=ID` or `?quote=…[&page=N]`: it opens on the
page and highlights exactly the quoted characters in the PDF's text
layer (or the paragraph in the text view), with a note when the text
layer splits the words too differently to match. A duplicate merge drops
the merged paper's anchors (its PDF becomes an attachment).

### Edit history and undo

Edits to a library's records go into an operation journal (`operations`):
metadata, item type and fields, tags, collection membership, accepting a
published version, batch edits, and merges (history only). Each keeps the
fields it changed, before and after. Undo restores "before" only if every
field still holds "after"; otherwise nothing changes and the reason comes
back (409), so an undo never overwrites a colleague's later edit.

- `GET /api/libraries/{id}/operations` (members) lists recent edits.
- `POST /api/libraries/{id}/undo` and `/redo` (editors) undo the caller's
  latest edit and redo their latest undone one, until they edit again.
- `POST /api/operations/{id}/undo|redo` (editors) for any edit in the
  history.
- `POST /api/libraries/{id}/papers/batch` sets the venue, year or item
  type, adds or removes a tag, or adds to or removes from a collection on
  many papers as one edit. Tag and collection changes made through
  `POST /api/papers/bulk` are journaled the same way, one edit per library.
- Deleting a paper can't be undone, and retires undo and redo for every
  earlier edit that touched it: a deleted paper's id can be reused, and an
  undo must never write into another paper. History still lists them.

In the web app an edit shows a toast with Undo; in the library Ctrl+Z and
Ctrl+Shift+Z undo and redo, ☑ turns on the select mode, whose bar offers
"Change field…" (venue, year, item type, tags, collections, all undoable)
next to the reading status, add to project and delete actions, and 🕘
opens the history.

## Tags, stats, and connections

- **Tags** are per-library (`tags` + `paper_tags`), replace-set semantics via
  `PUT /api/papers/{id}/tags`, filterable in the papers list, imported from
  Zotero, and settable by the connector relay and agents.
- **Library stats** (`GET /api/libraries/{id}/stats`) aggregate papers by
  year, top venues/authors, and the caller's reading breakdown — the web
  UI's insights strip.
- **Paper connections** (`GET /api/papers/{id}/links`) resolve a paper's
  stored references against its library (cites / cited-by / external count),
  the list-form complement of the citation graph.

## Deleting and bulk editing

- **Deleting a paper** (`DELETE /api/papers/{id}`, library editors) removes
  it with everything that describes it: highlights and their threads,
  notes, reading states, tags, collection and project links, references,
  claim evidence, integrity findings, narration and OCR output, and
  notifications that link to it. Inbox suggestions that pointed at it are
  unlinked. In a managed library the PDF and attachments are deleted; in a
  folder the user chose, files stay on disk untouched, and their hashes go
  into `removed_files` so folder scans, watch folders and Zotero syncs don't
  re-import them. Uploading or attaching the same file again clears that
  entry.
- **Bulk actions** (`POST /api/papers/bulk`): one action over many papers
  in a single transaction: `delete`, `set_status` (the caller's own reading
  status), `add_tags` / `remove_tags`, `add_to_collection` /
  `remove_from_collection`, `add_to_project` / `remove_from_project`. Every
  paper must exist and allow the action or nothing changes. A project
  editor may remove papers from their project even from libraries they
  can't open, but only papers that are in that project.
- **Inbox decisions in bulk** (`POST /api/projects/{id}/suggestions/bulk`)
  accept or dismiss many suggestions with the same rules as one, and fetch
  the accepted papers' open-access PDFs in a single job.
- **In the web UI**, library, project and inbox lists have a Select mode:
  click or Space to pick, Shift-click for a range, Select all, and a bar
  that sticks to the bottom of the screen with the actions. Accepting with
  no library to add papers to asks to create one first.

## Citation graphs

References are stored per paper as raw DOI/arXiv identifiers and resolved to
edges at query time by matching against the papers in scope — so edges
appear retroactively as the library grows. Two scopes:

- **Library graph** (`GET /api/libraries/{id}/graph`): every interconnection
  in the collection.
- **Project graph** (`GET /api/projects/{id}/graph`): how the papers
  collected for one research question relate to each other.

Reference lists come from Semantic Scholar's Graph API
(`POST .../citations/refresh`, keyed by DOI or arXiv id, no API key), from
a **GROBID sidecar** parsing the PDFs' bibliographies when the admin sets
its URL (fully offline, and covers papers without identifiers — TEI
`biblStruct` entries are reduced to DOI/arXiv/title/year), or from agents.
S2 is tried first per paper; GROBID picks up the papers S2 fails on. A
refresh makes one request per paper, so it runs as a background job. The
UI renders the graph with a dependency-free SVG force layout, computed in
the browser: papers are grouped into **clusters** by Louvain community
detection over the citation links, each colored and named by the title
words that set it apart (or colored by the viewer's reading status
instead), sized by in-set citation count on a square-root scale, with
arrows pointing at the cited paper. The view zooms (wheel, pinch, buttons,
keys) and pans; circle sizes follow on-screen spacing, and labels are
placed without overlaps, most-cited first, growing longer as you zoom in.
Hovering a paper highlights its links; clicking a cluster focuses it.
Papers with no links sit on a grid beside the clusters, hidden by default
when any links exist.

**Reading order** (`GET /api/projects/{id}/reading-order`, the "Where to
start" panel on a project's Papers tab) uses the same project graph to rank
the caller's unread papers. A paper cited inside the project comes after
nothing it builds on: citation loops are collapsed into strongly connected
components and read together, and the condensed graph is ordered
prerequisites-first. Among papers whose prerequisites are covered, the most
urgent goes next, urgency being the highest in-project citation count among
the paper and every queued paper that builds on it, so the groundwork for a
heavily cited paper is pulled up with it. Every entry carries a one-line
reason ("Cited by 6 of this project's papers", "Groundwork for …"). Papers
in progress are offered as "continue" and papers already read are set
aside. With no reference lists stored the queue is oldest first, and the
response says that fetching citations would improve it. It reads stored
rows only and stays synchronous (about 170 ms for 300 papers with 11k
reference rows).

## Research integrity signals

Three related checks, all on-demand (never on page load) from a library's
**Integrity** panel, each a background job that sweeps the whole library
and caches its result with a source and timestamp:

- **Retraction watch** (`POST /api/libraries/{id}/retractions/check`).
  Every paper with a DOI is checked against Crossref's `update-to`
  relationships — the field that also carries the Retraction Watch
  dataset, distributed through Crossref. A retracted paper gets an
  unmissable badge everywhere it appears (library lists, the paper page,
  citation graph nodes) with factual wording — "Marked as retracted —
  verify before citing" — and a link to the retraction notice. Coverage is
  only as good as Crossref's metadata: a clean result means "no retraction
  found," not "confirmed never retracted," and very recent retractions can
  lag before they're indexed. The paper is never hidden or deleted.
- **Preprint → published detection**
  (`POST /api/libraries/{id}/preprints/check`). DOI-less arXiv papers are
  matched by title against Crossref's search API; a peer-reviewed type
  (journal-article/proceedings-article/book-chapter) with strong title
  overlap is offered on the paper page as an update to accept — filling in
  DOI, venue, and year — or dismiss. Nothing is written without that
  explicit action, and a dismissed suggestion isn't re-offered on the next
  sweep.
- **External cited-by counts**
  (`POST /api/libraries/{id}/citation-metrics/refresh`). OpenAlex's
  `cited_by_count` for papers with a DOI or arXiv id, cached and shown on
  the paper page, in library lists, and as a citation-graph node signal.

All three respect the `research_integrity_enabled` server setting (an
admin kill switch, on by default) and the `contact_email` polite-pool
convention already used for OpenAlex; a lookup failure is logged and
counted in the job report, never raised into the request.

**The local Retraction Watch copy** (`retraction_mirror_enabled`, off by
default). Crossref publishes the Retraction Watch database as a CSV on
GitLab (about 70 MB, updated every working day). With the copy on, a
scheduler downloads it when its ETag changes (every
`retraction_mirror_hours`), replaces the `retraction_notices` table, and
checks every paper's DOI against it on the server — no DOIs leave the
server. Retractions flag papers (source "Retraction Watch") and notify
their libraries' members; a later reinstatement clears a flag the copy set;
new expressions of concern notify; corrections are shown but don't notify.
The paper page shows each notice with its date, the reasons Retraction
Watch records, and a link. The library sweep consults the copy first and
asks Crossref only for papers it doesn't list as retracted. The admin's
outbound-services page shows the copy's size and date.

**Where the flag shows.** Library lists, the paper page, citation graph
nodes, reading order, the manuscript audit, shelf search, Find papers
results and project inbox suggestions (by DOI against the local copy;
OpenAlex already leaves retracted works out of its lists), screening
records, and the manuscript editor's citation picker, which asks before
citing a retracted paper.

### Paper metrics and one-line summaries

Open data about a work is cached once per identifier in
`scholarly_records`, shared by every library (it is public data):

- **OpenAlex**: cited-by count, field-weighted citation impact (FWCI:
  citations relative to works of the same field, type and year; 1.0 is
  average), the citation percentile among similar works (top 1% / 10%),
  the open-access link, primary topic and field, and OpenAlex's retraction
  flag. Governed by `integrity_cited_by_enabled`; the cited-by sweep fills
  it as a side effect.
- **Semantic Scholar**: the one-sentence TL;DR and the influential-citation
  count. Governed by `semantic_scholar_summaries_enabled` (needs
  `semantic_scholar_enabled`).

`GET /api/scholarly?doi=|arxiv_id=` returns what is cached plus how the
work sits on the caller's shelf (`paper_id` of the paper holding it,
`cited_by_yours`: how many of their papers cite it) and `pending`, the
sources a refresh would ask. It never calls out. `POST
/api/scholarly/refresh` runs those lookups as a job (OpenAlex records live
14 days, Semantic Scholar's 30, misses 7). The paper page shows the TL;DR
and FWCI / top-percent / influential-citation chips, and a "Free copy" link
when the paper has no file; the reader's citation popover shows the cited
work's TL;DR, "cited by N of your papers" and OpenAlex's retraction flag.
Nothing shows until there is something to show.

### OpenAlex keys and the daily budget

Since 2026 OpenAlex needs a free API key for regular use and meters calls
per key per UTC day: one-record lookups are free, list/filter calls cost
$0.0001 and searches $0.001; a key gets $1 a day, keyless use a tenth of
that. Every OpenAlex call (discovery, Find papers, alerts, integrity, the
metrics cache) goes through one client (`openalex.get`) that sends
`openalex_api_key` as a bearer token, totals the day's cost from
OpenAlex's `X-RateLimit-Credits-Used` header (estimated when absent),
refuses paid calls once `openalex_daily_budget_cents` is spent, waits and
retries once on a per-second 429, and pauses until midnight UTC when
OpenAlex reports the daily budget exhausted. The setup checklist asks for
a key while anything uses OpenAlex, and the outbound-services page shows
today's calls and spend. `semantic_scholar_api_key` is sent as
`x-api-key`; with a key, calls are spaced at least a second apart.

## For you: followed authors, citation alerts, recommendations

Each member has a personal feed (`/alerts`, `alert_items`) filled from
OpenAlex (`alerts.openalex_get` is the only network call):

- **Followed authors** (`author_follows`): members search OpenAlex authors
  by name (the paper page links each author to that search) and follow
  one; new works by them arrive as *author* items.
- **Citation watches** (`citation_watches`): "Watch for citations" on a
  paper with a DOI or arXiv id; the work is resolved to its OpenAlex id
  once, and new works citing it arrive as *citation* items.
- **Recommendations**: OpenAlex's related-works links of the member's
  most recently read, highlighted or annotated papers, ranked by how many
  of them point to the same work (`alerts_recommendations_enabled`).

A refresh looks back 120 days the first time and a week past the last
check after that. Works already in any library the member can read never
appear (matched by `citations.match_keys`); an item found again keeps its
state, so dismissing is permanent. Items are filed into a library through
the resolver (open-access PDF where legal), falling back to a
metadata-only entry. Refreshes run on demand as a user-scoped job and in
the background for every member with follows, watches or reading history
(`alerts_interval_hours`, checked every `alerts_poll_seconds`); new
author and citation items raise one `alerts` notification per member,
updated in place. Off switch: `alerts_enabled` (privacy section; the
outbound-services overview lists what is sent).

## Notifications

Members hear about seven kinds of events, each of which they can mute in
Settings › Notifications (`Prefs.muted_notifications`; a muted kind is
never created, in the app or anywhere else):

- **inbox**: new papers in a project's inbox, for every project member
  except whoever ran the refresh. One unread notification per project is
  updated in place ("7 papers waiting in …") rather than stacking a row per
  refresh, via the notification's `key`.
- **reply**: a comment on a highlight, for its author and everyone already
  in the thread who can still open the paper; links into the reader at the
  highlight.
- **membership**: being added to a library or project.
- **integrity**: a paper in your library newly marked retracted, or a
  published version found for a preprint (once per finding).
- **notebook**: a new notebook entry shared with one of your projects
  (one unread notification per project, updated in place).
- **manuscript**: a review comment on a manuscript you wrote or are
  discussing (one unread notification per manuscript, updated in place).
- **alerts**: new papers in your For you feed from followed authors or
  citing watched papers (one unread notification, updated in place).

Events call `notify.notify()` inside their own transaction. The bell in
the top bar polls the unread count every minute (and when the tab becomes
visible), lists recent notifications, and marks them read on click.

**Delivery** beyond the app is per member, on channels they add, each
instant or a daily/weekly digest (at most one message per period, only
unread items, only when something is new):

- **email**: always to the account's own address, through the SMTP server
  an admin configures (Settings › Notification delivery). With no mail
  server configured, email channels can't be added.
- **ntfy**: a topic URL on ntfy.sh or a self-hosted ntfy server, published
  as JSON (UTF-8 safe), with an optional access token for protected topics.
- **webhook**: a JSON POST carrying `text` (Slack, Mattermost, Matrix
  hookshot), `content` (Discord), and a structured `items` list for Home
  Assistant, n8n and similar.
- **browser**: Web Push to a browser the member turned notifications on
  in (one channel per browser, labelled from its User-Agent; subscribing
  again updates it). The server signs with a VAPID key (RFC 8292) kept in
  `vapid_keys`, so backups carry it and existing subscriptions survive a
  restore, and encrypts each message for the browser (RFC 8291
  `aes128gcm`), so the browser maker's push service relays text it cannot
  read. Endpoints must be on a known push service (Google, Mozilla, Apple,
  Microsoft): members cannot point the server anywhere else, so browser
  channels need no admin permission. A push service answering 404/410
  switches the channel off. The service worker shows the notification and
  opens its link on click. Off switch: `notify_browser_enabled`; push
  services are told how to reach the admin through `push_contact` (else
  the `https` public address, else a placeholder).

A home server usually has no mail server, so push channels are the
zero-setup path, and the in-app bell needs nothing at all. Because ntfy and
webhook channels make the server POST to a member-chosen URL (including
local-network hosts), they are admin-only unless `notify_push_members` is
on, and all of them stop with `notify_push_enabled`. A scheduler thread
(`notify_poll_seconds`) delivers and prunes notifications older than
`notify_retention_days`. A failed delivery is recorded on the channel
(`last_error`, shown in Settings) and retried next period. Links in
messages need the `public_url` setting; without it, messages carry none.
"Test" sends a sample through a channel as a background job.

## Everyday extras

- **Reading goal** (`Prefs.reading_goal_per_week`, 0 = off): once set in
  Preferences › Reader, Home shows this week's papers marked read
  against the goal and the last eight weeks
  (`GET /api/me/reading-goal`; weeks start Monday, UTC, counted from
  reading-state changes to *read*).
- **Scan pages** (the add dialog in a library): photos from the phone
  camera or files, reordered, rotated and optionally cleaned up
  (greyscale with stretched contrast), become one PDF built in the
  browser (`web/src/scanpdf.js`: each page a JPEG image, which PDF reads
  natively) and go through the ordinary upload; the OCR fallback makes the
  text searchable when installed.
- **Notes vault** (`vault.py`, an option of the personal export): `vault/`
  holds one Markdown note per paper the member has notes or highlights on
  or collected in a project, named by citekey, with YAML properties
  Obsidian and Logseq both read, highlights as quotes with page numbers
  and threads, `[[citekey]]` links to the vault papers it cites (stored
  references resolved with `match_keys`), a note per project, and the
  notebook by day with `/papers/<id>` links rewritten as wikilinks.

## Install and offline reading

The web app is installable (a web app manifest with icons and shortcuts
to Study, For you and Notebook), so it opens in its own window on
desktops and from the home screen on phones and tablets. A service worker
(`/sw.js`, served with `no-cache` so updates arrive on the next visit):

- keeps the app shell: pages load network-first and fall back to the
  cached shell offline; hashed `/assets/*` files are cached on first use;
- caches the small start-up responses (`/api/me`, `/api/auth/status`,
  `/api/me/prefs`) so the app opens offline;
- answers other API requests from the offline cache only when the network
  fails.

**Save offline** on a paper's page stores its details, reading state,
highlights and PDF (without range headers, so the reader takes it whole)
in the browser's cache, plus the reader's code and the PDF engine. Saved
papers are listed on Home and open in the reader with no connection; a
banner says changes won't save until the connection returns. Signing out
deletes everything saved in that browser. Nothing changes on the server:
offline copies are per browser and per account.

## Zotero import

Three entry points, one importer:

- **Folder upload from the browser** (the default in the UI): the member
  picks their Zotero data folder with the browser's folder picker; the page
  sends only `zotero.sqlite` and the PDFs under `storage/<KEY>/` (no
  caches, no prefs) in batches of ≤50 files / 40 MB to a staging folder
  under `<data_dir>/uploads/` (`POST .../import/zotero-folder` → upload id,
  `POST .../{upload_id}/files` with a `paths` field per file, then
  `POST .../{upload_id}/finish` → import job). Paths are checked against
  `zotero.sqlite | storage/<8-char key>/<name>.pdf` and confined to the
  staging folder; a staging folder belongs to whoever started it, on that
  library only, and is removed after the import or within a day.
- `POST /api/libraries/{id}/import/zotero` reads a Zotero **data directory**
  in place — `zotero.sqlite` plus `storage/` — the same on-disk data that
  Zotero itself and tools like [zotsite](https://github.com/plandes/zotsite)
  walk, so no export step is needed.
- `POST /api/libraries/{id}/import/zotero-archive` accepts an **uploaded
  zip** of that folder, for servers that don't share a filesystem with the
  Zotero machine (extraction guards against path traversal).

Items with PDF attachments become papers (title, creators, year, venue,
DOI, arXiv id from the `extra` field, abstract), child notes become the
importing user's private notes (HTML converted to text), and the collection
hierarchy is preserved and browsable as a filter in the library view. The
database is snapshotted before reading, so a running Zotero holding its
lock is fine. Everything dedupes by file sha256, making re-imports no-ops —
across every entry point.

## Reference-file import

`POST /api/libraries/{id}/import/references` takes a **BibTeX**, **RIS** or
**CSL-JSON** file — the exports of Mendeley, EndNote, Paperpile, JabRef,
Zotero and hand-kept `.bib` files — and files its entries as metadata-only
papers (`metadata_source` `import-bibtex|ris|csl-json`), as a background
job. The BibTeX reader (`refimport.py`, no dependency) handles `@string`
macros and `#` concatenation, nested braces, month macros, LaTeX accents
and `{Protected}` words; arXiv ids come only from fields that hold one
(`eprint`, `arxivid`) or name arXiv explicitly, so a DOI is never misread.
Keywords become tags; `annote`/`N1` notes become the importer's private
note. Entries already in the library by DOI, arXiv id or normalized title
are skipped, so importing the same file twice adds nothing. Entry types
(`@book`, `@incollection`, `@phdthesis`, RIS `TY`, CSL `type`) and their
fields come along — see Item types.

## Item types

Not everything researchers cite is a journal article. An entry can be a
journal article, conference paper, preprint, book, book chapter, thesis,
report, dataset, software, web page, talk, or other. `itemtypes.py` is the
one table: each type's label, the label of its venue field (Journal, Book
title, University, Repository, Website…), the extra fields it has
(publisher, place, edition, ISBN, editors, degree, report number, version,
URL, accessed date, volume/issue/pages), and how it maps to and from
BibTeX, CSL-JSON, RIS, Zotero and Crossref types.

The type and extra fields live in `paper_details` (one row per paper,
created only when a paper gets a non-article type or an extra field), so
existing libraries are untouched and export byte-for-byte as before; an
entry without a row is a journal article. Citekeys never depend on the
type. Types arrive from every way in: Crossref's `type` when adding by DOI
(a book DOI becomes a Book with its publisher and ISBN), arXiv adds are
preprints, reference files and Zotero keep theirs, and Zotero items
without a PDF (books, web pages, datasets) import as metadata-only
entries by default. An ISBN a person types (creating an entry by hand
or editing one) is checked before anything is saved: ISBN-10 or ISBN-13,
spaces and hyphens allowed, the check digit verified, stored as compact
digits with a final `X` upper-cased; a bad one is a 422 on `details.isbn`
and nothing in that request is saved. Only a changed value is checked, so
ISBNs that imports keep as their source gave them (Zotero and publishers
can list several) still save through unrelated edits. Exports follow the type: `@book`/`@incollection`/
`@phdthesis`/`@mastersthesis`/`@techreport`/`@misc` with the venue in the
field that type uses (`booktitle`, `school`, `institution`,
`howpublished`), CSL types `book`/`chapter`/`thesis`/`dataset`/
`software`/`webpage`/`speech`, RIS `BOOK`/`CHAP`/`THES`/`DATA`/`COMP`/
`ELEC`/`SLIDE`. In the UI, entries without a DOI can be added by hand
(Fetch paper → "No DOI? Enter the details by hand"), the paper page edits
the type with its fields, list rows carry a type badge, and the library
filters by type.

## Research notebook

A dated log next to the shelf (`/notebook`): Markdown entries of five
kinds — note, reading log, experiment, meeting, idea — each kind starting
from a light template. An entry is private to its author, or shared with a
project (writing into a project takes editor rights there), where every
member reads it in the project's Notebook tab and is notified
(`notebook` kind, bumped per project). Only the author edits; the author
or the project owner deletes. Deleting a project makes its entries private
to their authors again.

Entries link papers with ordinary Markdown links to `/papers/<id>` ("Link
paper" searches the shelf and inserts one). The links are kept in
`notebook_papers` in step with the body, only for papers the author can
read, and show as backlinks on the paper page ("In the notebook"), where
"Write about this" opens a reading-log entry already linking it. A reader
sees a linked paper's title only if they could open it anyway (their
library, or a paper of the entry's project). Duplicate merges re-point
links, including in the text. Entries are in the shelf search, export as
Markdown (`/api/notebook/export.md`, filtered like the list), and go into
the personal data export as `notebook.md`.

## Getting data out

- **Personal export** (Settings › Your data; `POST /api/me/export`, a job):
  one zip with, for every library the member belongs to, BibTeX and
  CSL-JSON (the library's own citekeys), their notes and highlights as
  Markdown and JSON (highlights with their whole threads), optionally the
  PDFs; every project's brief; every manuscript they own with its files;
  and their profile and preferences. Kept under `<data_dir>/exports/` for a
  week, replaced by the next export, downloadable only by its owner.
- **Server backups** (Settings › Backups; `/api/admin/backups`): a zip
  holding a consistent SQLite snapshot (the online backup API, safe while
  serving), the manuscript project files, restore steps, and — with
  `backup_include_files` — the managed library folders. Taken every
  `backup_interval_hours` (24 by default; 0 = off) and on demand, the
  newest `backup_keep` kept, written to `backup_dir` (default
  `<data_dir>/backups/`; point it at a second disk or a NAS mount).
  Libraries in admin-chosen folders are never copied: their files stay
  where they are and are found again by path after a restore.

## Data model

| Table | Purpose |
|---|---|
| `users` | account, password hash (scrypt), admin flag |
| `auth_tokens` | opaque bearer tokens (sha256-stored), expiry |
| `libraries` | name, folder path, created_by |
| `library_members` | (library, user, role) |
| `papers` | title, authors (JSON), year, venue, DOI, arXiv id, abstract, relative file path, file sha256, metadata source |
| `paper_files` | supplementary attachments per paper (filename, relative path, sha256) |
| `notebook_entries` / `notebook_papers` | research-notebook entries (author, optional project, kind, date, Markdown) and the papers they link |
| `project_domains` | a project's field preset (no row = general) |
| `review_protocols` / `screening_decisions` / `screening_resolutions` | systematic-review protocol, per-reviewer screening votes per stage, and settled conflicts |
| `matrix_columns` / `matrix_cells` | literature-matrix columns (type, options, order) and values per paper |
| `paper_details` | item type (book, thesis, dataset, …) and type-specific fields as JSON; no row = journal article |
| `collections` / `collection_papers` | virtual folders within a library (DB-level, never moves files) |
| `reading_states` | (user, paper) → status unread/reading/read, page |
| `notes` | (user, paper) → private Markdown note |
| `tags` / `paper_tags` | per-library tags and their paper links |
| `paper_fts` | FTS5 virtual table with extracted PDF text |
| `projects` | name, brief, keywords, owner, last_refreshed_at |
| `project_papers` | (project, paper) |
| `project_suggestions` | external paper metadata + source + reason + status |
| `paper_references` | outgoing references per paper as raw DOI/arXiv identifiers |
| `paper_audio` | one TTS narration per paper: file path under the data dir, provider, voice |
| `manuscripts` | LaTeX sources: owner, optional project, content, compile timestamp |
| `manuscript_styles` | a rich-text manuscript's citation style (no row = author–year) |
| `manuscript_versions` | saved texts: auto (session-folded, pruned) or named, author, timestamps |
| `manuscript_comments` | review threads: author, optional quoted passage, replies (`parent_id`), resolved by/at |
| `manuscript_submissions` / `submission_events` / `reviewer_points` | submissions (venue, status, dates, sent version), their status timeline, and reviewer points with responses |
| `saved_searches` | per-user named library searches (query, status, tag, collection) |
| `project_feeds` | RSS/Atom subscriptions feeding project inboxes |
| `paper_retractions` | one row per checked paper: retracted/clear, source, source URL, checked_at |
| `paper_published_updates` | detected peer-reviewed version of an arXiv paper: DOI/venue/year, status pending/accepted/dismissed |
| `paper_citation_metrics` | cached OpenAlex cited-by count per paper, checked_at |
| `shares` | public read-only links: token sha256, scope (library/collection/project), target id, downloads flag, optional expiry, view counter |
| `notifications` | one row per notification per member: kind, title, body, SPA link, collapse key + count, read_at; pruned after `notify_retention_days` |
| `notification_channels` | a member's delivery targets: kind (email/ntfy/webhook/browser), URL or push endpoint, token or subscription keys, cadence, enabled, last sent, last error |
| `oidc_identities` | an account's identity at the sign-on provider (issuer + subject, unique) |
| `project_tasks` | task-board cards: status, assignee, due date, linked paper |
| `project_milestones` | milestones with owner, reviewer, status and sign-off feedback |
| `reading_sessions` / `reading_session_rsvps` | reading-group sessions and members' answers |
| `wiki_pages` / `wiki_revisions` | project wiki pages and their recent earlier versions |
| `meta_analyses` / `meta_studies` | a project's meta-analyses and each study's raw data or reported estimate |
| `rob_assessments` / `rob_consensus` | per-reviewer risk-of-bias judgments and the agreed ones |
| `meta_analysis_methods` | an analysis's τ² estimator, HKSJ switch and pooling method (absent: the original DerSimonian–Laird pooling) |
| `grade_assessments` | GRADE starting level and per-domain ratings for an analysis's outcome |
| `review_searches` | the review's search log: source, platform, search string, date, limits, records, duplicates, records added |
| `review_duplicate_candidates` | imported records held back as probable duplicates until someone decides |
| `grants` | a project's funding applications |
| `calendar_feeds` | a member's calendar-feed secret (hashed) |
| `user_orcids` | a member's ORCID iD and the library their publications are filed in |
| `ai_connections` | a member's own AI model: kind, model, API key or ChatGPT-plan tokens, client and host ids |
| `chatgpt_logins` | ChatGPT-plan sign-ins in flight (state, nonce, PKCE verifier, member); fifteen-minute lifetime |
| `oidc_logins` | sign-on attempts in flight (state, nonce, PKCE verifier) and one-time exchange codes; ten-minute lifetime |
| `vapid_keys` | the server's Web Push signing key (one row, made on first use) |
| `removed_files` | hashes of PDFs whose papers were deleted from a library, so scans and syncs skip them; cleared when the file is added again on purpose |
| `paper_chunks` / `paper_vectors` | derived: page-tagged passages (with embeddings when on) and one normalized vector per paper and model; removed with the paper |
| `author_follows` / `citation_watches` | a member's followed OpenAlex authors and the papers they watch for new citations, with last-checked times |
| `alert_items` / `alert_checks` | a member's For you feed (kind, identity key, work metadata, reason, state new/seen/dismissed/added) and when it was last refreshed |
| `annotation_areas` | marks an annotation as an area highlight, with its PNG snapshot path under `data_dir`; removed with the annotation |
| `paper_summaries` | one model-written summary per paper (content, model, who asked, when) |
| `flashcards` | a member's cards (front, back, paper, source highlight, origin manual/highlight/generated) and SM-2 state (due date, interval, ease, reps, lapses) |
| `session_infos` | one row per sign-in session (`auth_tokens` row): started, last used (refreshed at most once a minute), User-Agent; removed with its token |

Papers are deduplicated within a library by file sha256; DOI/arXiv id are the
cross-version identity keys used by enrichment, suggestion dedup, and
suggestion→paper matching.

## Customization & transparency

- **Per-user preferences** (`GET/PUT /api/me/prefs`, validated enums): theme
  auto/light/dark, five accent palettes, comfortable/compact density, and
  the default library view (list or graph). Stored server-side so they
  follow the user across devices; the SPA applies them as `html.dark` +
  `data-accent`/`data-density` attributes (a localStorage cache prevents
  theme flash), and every component color derives from the design tokens so
  accents apply everywhere at once. Beyond appearance, prefs carry
  per-user defaults the app honors live: reader (default zoom, reopen at
  the last-read page, clickable citation markers, default highlight
  color, show teammates' highlights — display only), editor (mode for new
  manuscripts, font size, line wrapping, autosave delay 0.3–5 s),
  citation suggestions (panel open, auto-suggest on sentence end),
  narration (speed, skip back/forward seconds), Find papers (include
  arXiv/OpenAlex by default, still subject to the server switch), and
  library lists (sort order, default triage filter). Prefs are one JSON
  blob per user: `PUT` is a partial update, keys saved before a field
  existed take its default, and a stored value that stops validating is
  dropped on its own.
- **Account self-service** (`/api/me`): change display name; change email
  (current password required, unique, 409 on clash); change password
  (current password required, same 8-character minimum as registration),
  which signs out every other session of the account and keeps the
  current one; list sign-in sessions (started, last used, expiry, a coarse
  client label from the User-Agent, which one is "this session"), revoke
  one, or sign out everywhere else. API keys are separate credentials and
  are never touched by session revocation. An admin password reset also
  ends all of that user's sessions. Login answers unknown emails and wrong
  passwords identically (same message, same scrypt cost), and failed
  password checks are throttled in memory: 5 per account (or per email at
  one client address for login) and 30 per client address in 15 minutes,
  then 429 with `Retry-After`. Session length comes from the
  `session_ttl_days` server setting when set, else
  `RESEARCHSHELF_TOKEN_TTL_DAYS`.
- **Admin server settings** (`GET/PUT /api/server-settings`): every
  setting is declared once in a registry (type, default, section, help,
  bounds, unit, advanced flag, whether it sends data off the server,
  dependencies) and `GET /api/server-settings/schema` serves it grouped by
  section (general, privacy, integrations, library, ocr, listening,
  writing, latex, sharing, jobs) so the Settings UI renders forms
  generically, with power-user knobs flagged `advanced`. Writes are
  validated per field (422 names it); every API key is masked on read and
  kept when the mask is sent back. Levers cover one switch per outbound
  service (Crossref, arXiv and OpenAlex as sources, project discovery and
  Find papers separately, feeds, Semantic Scholar, open-access downloads,
  each integrity check), timeouts and result counts, OCR languages/page
  cap, narration spend cap and provider models, writing-assistant
  timeout/context/temperature/prompt budgets and whether the writer's
  notes and highlights may be sent, the preferred LaTeX engine and compile
  limits, public share links on/off (off suspends existing links without
  deleting them), share downloads and default expiry, session length,
  upload size, job history, scheduler intervals, and ranking/parsing
  tunables. `GET /api/auth/status` exposes the public subset.
- **Admin overviews**: `GET /api/admin/external-services` (every outbound
  integration: hosts, purpose, data sent, controlling settings, enabled
  now), `GET/DELETE /api/admin/shares` (every public link on the server,
  revocable), `GET /api/admin/automation` (every watch folder and Zotero
  sync with interval, last run and last error).
- **Transparency**: `GET /api/server-info` (admin) reports version, data
  directory, database size, content counts, and runtime;
  `GET /api/jobs` lists recent background jobs with status and errors —
  both rendered in the settings console. Code style is enforced with ruff
  (config in pyproject).

## Storage, jobs, and administration

- **Managed library folders**: creating a library without a path gives it a
  folder under `<data_dir>/libraries/<slug>`, so users never need to know
  server paths. Naming a server path (a library's custom folder, moving
  it, a Zotero data-dir import or auto-sync) is reserved for server admins,
  since it lets the server read whatever lives there; everyone else gets a
  403 and a managed folder, and the UI only offers path fields to admins.
  Uploaded Zotero archives only import PDFs stored inside the archive. A
  custom path that doesn't exist triggers a create-it? prompt in the UI
  (422 with a `FOLDER_MISSING` marker); library names are editable by
  owners afterwards, folders by admins.
- **Background jobs**: scans and Zotero imports run in worker threads with
  their own sessions (`POST` returns 202 + a job id; poll
  `GET /api/jobs/{id}`). The UI shows a progress banner, resumes tracking
  when you come back to the library, and work continues if you navigate
  away. Imports commit in batches so completed work persists.
- **SQLite hardening**: WAL journal mode plus a 10s busy timeout, so reads
  proceed during long imports; extracted PDF text is scrubbed of lone
  surrogates/NULs before FTS indexing, and indexing failures never abort an
  ingest.
- **Settings console** (`/settings/<page>`): pages grouped under
  Account (profile, password, sessions, API keys — named, shown once,
  revocable — agent connection snippets, links to each library's and
  project's own settings), Preferences (appearance, reader, editor,
  narration, search & library; saved instantly), and, for admins, Server:
  an overview (setup checklist linking to the page that fixes each item,
  server details, what needs attention), one page per registry section
  rendered from the schema with a per-page save bar, the outbound-services
  table, share-link and automation overviews, user management (the first
  account is the root admin), and an Advanced page holding every
  `advanced` setting grouped by section. A search box finds any page or
  setting by label, help text, key or section.

## Ingestion pipeline

```
folder scan ──► hash/dedup ──► local extract ──► enrichment ──► index
                               pypdf title +     Crossref by    SQL LIKE
                               DOI/arXiv regex   DOI            (Meilisearch later)
```

Current: recursive PDF scan, sha256 dedup, title/author from PDF metadata,
DOI + arXiv id regex over the first pages, optional Crossref lookup by DOI
(title/authors/year/venue/abstract); failures degrade gracefully to local
extraction. Scans and Zotero imports run as background jobs.

**Fetch by identifier** (`POST /api/libraries/{id}/resolve`) is the reverse
direction: paste a DOI, arXiv id, or a URL containing one; metadata comes
from arXiv or Crossref — falling back to publisher APIs (Elsevier,
Springer, IEEE) when the admin has added API keys — and the PDF is
downloaded from a legal open-access source only: arXiv directly, otherwise
Unpaywall's best OA location (the admin's contact email is sent along, as
those services ask). Paywalled papers resolve their metadata and can be
kept as fileless entries (`allow_fileless`); the message also points at the
browser connector (which uses your institutional access in the browser) or
direct upload. Publisher APIs never serve subscription PDFs, by design;
ResearchGate has no public API and credential scraping violates its terms,
so it is out of scope.

**Fileless (metadata-only) entries** carry `file_path=""` and a placeholder
content hash — no schema change, so existing databases upgrade in place.
They come from the resolver (paywalled papers), the connector (captures
whose translator item lists no PDF attachment), or directly via
`POST /api/libraries/{id}/papers` (deduplicated by DOI/arXiv id). They are
first-class for metadata, tags, notes, BibTeX, and graphs;
`POST /api/papers/{id}/file` attaches the PDF later, indexing it for
full-text search.

**Watch folders**: `PUT /api/libraries/{id}/watch` turns on background
rescanning at an admin-set interval (a daemon thread polls every 60s and
runs any due watch, modeled on the Zotero auto-sync scheduler); disabled
by default, opt-in per library, owner-only to configure.
`POST /api/libraries/{id}/watch/run` scans immediately as a job.

**OCR fallback**: scanned PDFs carry no extractable text and are
invisible to full-text search. `POST /api/papers/{id}/ocr` rasterizes the
PDF and runs Tesseract (`researchshelf[ocr]` extra, plus the
`tesseract-ocr`/`poppler-utils` system packages) as a background job; the
recognized text is written to a sidecar file under the data directory and
indexed through the same `fts` helpers as born-digital text, so search
and snippets behave identically either way.
`POST /api/libraries/{id}/ocr` runs it over every text-less paper in a
library in one job. Both endpoints fail with a specific, actionable
message (never a stack trace) when the OCR pieces aren't installed.

## API surface

```
POST /api/auth/register        first user only → admin
POST /api/auth/login           → bearer token
POST /api/auth/logout          end this session (an API key keeps working)
GET  /api/auth/status          setup_required flag for first-run UI
GET  /api/me
PATCH /api/me                  own name / email (email needs current_password)
POST /api/me/password          change own password; ends other sessions
GET  /api/me/sessions          own sign-in sessions (current flagged)
DELETE /api/me/sessions/{id}   revoke one session
POST /api/me/sessions/revoke-others   sign out everywhere else
GET/PUT /api/me/prefs          per-user preferences (PUT is partial)
GET  /api/me/people            accounts to pick when adding members (all, or only
                               co-members when `member_directory` is off; admins: all)
GET  /api/project-domains                    domain presets (sources, matrix columns, reasons, style)
PUT  /api/projects/{id}/domain               editor: set the project's domain
GET/PUT /api/projects/{id}/review            review overview / protocol (editor; partial)
GET  /api/projects/{id}/screening?stage=ta|ft  records with my vote, others' (blind under dual), status, agreement
PUT  /api/projects/{id}/screening/{paper}    editor: my decision (null withdraws)
PUT  /api/projects/{id}/screening/{paper}/resolve  editor: settle or reopen
GET  /api/projects/{id}/prisma               PRISMA flow counts, per-source records, pending duplicates
GET/POST /api/projects/{id}/searches         the search log; editor POST logs one by hand
PATCH/DELETE /api/projects/{id}/searches/{s} editor
POST /api/projects/{id}/searches/import      editor, multipart (file, library_id, source, kind, platform, query, searched_on, limits) → 202 job
GET  /api/projects/{id}/searches.csv         the log as PRISMA-S reports it
GET  /api/projects/{id}/duplicate-candidates probable duplicates awaiting a decision (matches in unreadable libraries withheld)
PUT  /api/projects/{id}/duplicate-candidates/{c}  editor: {decision: duplicate|keep}
GET  /api/projects/{id}/screening/export.csv screening log
GET  /api/projects/{id}/matrix[.csv]         literature matrix (?included_only)
POST /api/projects/{id}/matrix/columns[/suggested]  editor: add a column / the domain's
PATCH/DELETE /api/projects/{id}/matrix/columns/{c}  editor: rename, retype, move / delete
PUT  /api/projects/{id}/matrix/cells         editor: set one cell (empty clears)
GET/POST /api/notebook         notebook entries I can read (?scope=mine|private, ?project_id, ?q, ?kind) / new entry
GET/PATCH/DELETE /api/notebook/{id}   one entry (author edits; author or project owner deletes)
GET  /api/notebook/export.md   the listed entries as Markdown
GET  /api/papers/{id}/notebook entries I can read that link this paper
GET  /api/semantic/status      what semantic search / asking can do here, index coverage
GET  /api/search/semantic?q=   my readable papers ranked by meaning (?library_id, ?limit)
GET  /api/papers/{id}/similar  closest papers by meaning across my shelves
POST /api/libraries/{id}/semantic-index  editor: embed unindexed papers (job)
POST /api/papers/{id}/ask      answer a question from this paper (job; cited passages + pages)
POST /api/projects/{id}/ask    answer from the project's papers I can read (job)
GET/POST/DELETE /api/me/export      my data export: status / build (job) / discard
GET  /api/me/export/file       download it
GET/POST /api/admin/backups    admin: list / back up now (job)
GET/DELETE /api/admin/backups/{name}   admin: download / delete one
GET  /api/me/notifications     my notifications + unread count (?unread_only, limit)
GET  /api/me/notifications/unread   unread count (the bell polls this)
POST /api/me/notifications/read     mark {ids} or {all} read
DELETE /api/me/notifications/{id}
GET/POST /api/me/notification-channels     my delivery channels; what the server allows (incl. the push key)
PATCH/DELETE /api/me/notification-channels/{id}   cadence, enabled, URL, token
POST /api/me/notification-channels/{id}/test      202 job: send a test message
GET  /api/me/reading           continue-reading list across libraries
POST /api/users                admin: create user

GET/POST /api/libraries
GET  /api/libraries/{id}                     members + stats
POST /api/libraries/{id}/members             owner: add/update role
POST /api/libraries/{id}/scan                editor: scan folder → report
GET  /api/libraries/{id}/papers?q=&status=   search + triage filter
GET  /api/libraries/{id}/activity            team pulse feed
GET  /api/libraries/{id}/collections         collections (Zotero import fills these)
GET  /api/libraries/{id}/tags                tags with counts
GET  /api/libraries/{id}/stats               insights: years, venues, authors, reading
POST /api/libraries/{id}/upload              editor: upload PDFs as new papers
POST /api/libraries/{id}/resolve             editor: add by DOI/arXiv id (OA PDF fetch)
POST /api/libraries/{id}/papers              editor: metadata-only entry (no PDF yet; item_type + details)
GET  /api/item-types                         the item types with their venue label and fields
GET  /api/libraries/{id}/graph               citation graph across the library
POST /api/libraries/{id}/citations/refresh   editor: fetch references from S2 (job)
POST /api/libraries/{id}/import/zotero       editor + server admin: import a Zotero data dir path
POST /api/libraries/{id}/import/zotero-archive  editor: import an uploaded zip
POST /api/libraries/{id}/import/zotero-folder   editor: start a browser folder upload
POST /api/libraries/{id}/import/zotero-folder/{u}/files   one batch (files + paths)
POST /api/libraries/{id}/import/zotero-folder/{u}/finish  202 job: import
DELETE /api/libraries/{id}/import/zotero-folder/{u}       cancel
POST /api/libraries/{id}/import/references   editor: BibTeX / RIS / CSL-JSON (job)
GET/POST /api/libraries/{id}/searches        my saved searches (DELETE .../{sid})
GET  /api/libraries/{id}/export.bib          always-current BibTeX
GET  /api/libraries/{id}/export.csl.json     CSL-JSON (pandoc/citeproc)
GET  /api/libraries/{id}/export.ris          RIS (EndNote et al.)
GET  /api/libraries/{id}/duplicates          probable-duplicate groups
POST /api/libraries/{id}/duplicates/merge    editor: merge into one entry
POST /api/libraries/{id}/collections         editor: create collection
PATCH/DELETE /api/collections/{id}           editor: rename / delete (children move up)
PUT/DELETE /api/collections/{id}/papers/{pid}  editor: collection membership
GET  /api/collections/{id}/export.bib        one collection's BibTeX (same citekeys)
GET  /api/libraries/{id}/notes/export.md     my notes as a review document

GET    /api/papers/{id}
PATCH  /api/papers/{id}                      editor: fix metadata
DELETE /api/papers/{id}                      editor: delete with everything attached
POST   /api/papers/bulk                      one action over many papers (all or nothing)
GET    /api/papers/{id}/file                 stream the PDF
POST   /api/papers/{id}/file                 editor: attach the PDF to a fileless entry
POST   /api/papers/{id}/audio                editor: narrate with TTS (202 job)
GET    /api/papers/{id}/audio                narration info, or null
GET    /api/papers/{id}/audio/file           stream narration (?token= for <audio>)
GET    /api/papers/{id}/audio/transcript     narrated text (click-to-jump mapping)
DELETE /api/papers/{id}/audio                editor: remove narration
GET    /api/papers/{id}/export.bib
GET/PUT /api/papers/{id}/note                private Markdown note
GET/PUT /api/papers/{id}/reading-state       per-user status/page
GET/PUT /api/papers/{id}/references          reference list (agents/GROBID feed)
GET/PUT /api/papers/{id}/tags                replace-set tag editing
GET  /api/papers/{id}/links                  cites / cited-by within the library
GET/POST /api/papers/{id}/attachments        supplementary files on the entry
GET  /api/attachments/{id}/file              download an attachment
DELETE /api/attachments/{id}

GET/POST /api/projects
GET/PATCH/DELETE /api/projects/{id}
GET  /api/projects/{id}/papers               papers from libraries the caller can't read: openable=false, no library_id/file_path/tags
PUT/DELETE /api/projects/{id}/papers/{pid}
GET  /api/projects/{id}/brief                Markdown project context for agents
GET  /api/projects/{id}/graph                citation graph among project papers
GET  /api/projects/{id}/reading-order        papers ranked for the caller to read, each with a reason
POST /api/projects/{id}/citations/refresh    editor: fetch references from S2 (job)
GET  /api/projects/{id}/suggestions?status_filter=
POST /api/projects/{id}/suggestions          agents: propose papers (idempotent)
POST /api/projects/{id}/suggestions/{sid}/status   accept/dismiss; {library_id} adds new papers there
POST /api/projects/{id}/suggestions/bulk     accept/dismiss many at once
POST /api/projects/{id}/refresh              discovery refresh job (arXiv, OpenAlex, feeds)

GET/POST/DELETE /api/projects/{id}/feeds     RSS/Atom subscriptions → inbox
GET  /api/projects/{id}/export.bib           project BibTeX (same citekeys)

GET  /api/shares?scope=&target_id=           owner: live share links on a target
POST /api/shares                             owner: mint a link (token shown once)
DELETE /api/shares/{id}                      owner: revoke a link

GET  /api/public/shares/{token}              no auth: the shared reading list
GET  /api/public/shares/{token}/export.bib   no auth: that list as BibTeX
GET  /api/public/shares/{token}/papers/{pid}/file   no auth: PDF, if allowed

GET/POST /api/manuscripts                    my manuscripts (mode: rich|latex, template)
GET  /api/manuscripts/templates              starter documents, each marked available
GET/PATCH/DELETE /api/manuscripts/{id}
POST /api/manuscripts/{id}/compile           202 job → PDF; errors land in the log
GET  /api/manuscripts/{id}/pdf               compiled PDF
GET  /api/manuscripts/{id}/log               last compile log
GET  /api/manuscripts/{id}/latex             the LaTeX a rich-text draft compiles to
GET  /api/manuscripts/{id}/bundle            submission bundle: files + preflight warnings
GET  /api/manuscripts/{id}/bundle.zip        flat source zip (strip=false keeps comments)
POST /api/manuscripts/{id}/overlap           202 job → passages shared with your libraries
POST /api/manuscripts/{id}/docx              202 job → Word export (docx extra)
GET  /api/manuscripts/{id}/docx              download the Word export
GET  /api/manuscripts/citekeys               paper id → citekey map
GET  /api/manuscripts/citations              citekey → author-year label
GET  /api/manuscripts/bibliography.bib       the generated references.bib
GET  /api/citation-styles                    the citation styles a manuscript can use
GET  /api/me/alerts/status                   For you: on/off, follows, watches, new counts, last check
GET  /api/me/alerts                          feed (?kind=author|citation|recommended, ?state=inbox|added|dismissed)
PATCH /api/me/alerts/{id}                    mark new / seen / dismissed
POST /api/me/alerts/seen                     mark all (or one ?kind) seen
POST /api/me/alerts/{id}/add                 file it in a library (resolver, else metadata-only)
POST /api/me/alerts/refresh                  202 job: check authors, watches, recommendations now
GET  /api/authors/search?q=                  OpenAlex author candidates to follow
GET/POST /api/me/follows                     followed authors / follow one (DELETE .../{id})
GET  /api/me/citation-watches                papers I watch for citations
GET/PUT/DELETE /api/papers/{id}/citation-watch   my watch on this paper (needs a DOI or arXiv id)
GET  /api/manuscripts/{id}/citations         in-text labels in the manuscript's style
PUT  /api/manuscripts/{id}/style             editor: set the citation style
GET/POST /api/manuscripts/{id}/versions      history (newest first) / name the current text
GET/PATCH/DELETE /api/manuscripts/{id}/versions/{v}  one version with its text / (re)name / delete (owner; not a sent version)
POST /api/manuscripts/{id}/versions/{v}/restore      editor: make it the text (keeps the replaced text)
GET/POST /api/manuscripts/{id}/comments      review threads / comment or reply (any reader)
PATCH/DELETE /api/manuscripts/{id}/comments/{c}      edit own; resolve/reopen; delete
GET/POST /api/manuscripts/{id}/submissions   submissions with timeline and points / add (editor)
PATCH/DELETE /api/manuscripts/{id}/submissions/{s}   edit, change status (logged; sending keeps the version)
POST /api/manuscripts/{id}/submissions/{s}/points     reviewer points (split=true parses a pasted review)
PATCH/DELETE /api/manuscripts/{id}/submissions/{s}/points/{p}   response / status
GET  /api/manuscripts/{id}/submissions/{s}/response.md   the response-to-reviewers letter (?round=)
```

## Web UI

Vue 3 SPA (Vite, `web/`), built into `researchshelf/static/` and served by
the same FastAPI process; strictly a client of the public API. Design: system
font stack with a serif display face for paper titles, light/dark via
`prefers-color-scheme`, and responsive layouts down to phone widths with all
functionality preserved. The PDF reader is pdf.js with lazy page rendering,
zoom, and reading-progress sync (resume on any device).

## Roadmap

**Done**: library core (auth, team libraries/roles, scan + Crossref
enrichment, search, streaming, reading states, BibTeX), researcher workflow
(triage filters, continue-reading, notes + review export with highlights,
citekey copy, activity feed with annotation events, tags, insights),
projects (workspaces, arXiv + OpenAlex inbox, agent brief/suggestions),
responsive web UI with PDF reader, group highlights & comment threads with
live sync, Zotero import (data directory or uploaded zip, with collections
and tags), Zotero-connector capture relay, add-by-identifier with
open-access PDF fetch (arXiv/Unpaywall) and publisher-API metadata
fallbacks (Elsevier/Springer/IEEE), fileless entries with attach-PDF-later,
paper deletion and bulk editing of library, project and inbox lists,
GROBID reference extraction, full-text search with snippets, citation
graphs (zoomable, with automatic topic clusters) and
per-paper connections, direct PDF upload with drag-and-drop,
per-paper attachments, background jobs, admin console (users, API keys,
server settings, integrations, theming), MCP server for agents
(`researchshelf-mcp`), text-to-speech narration with an embedded player
(Kokoro local / OpenAI / ElevenLabs) with click-in-text resume,
CSL-JSON/RIS export, native collections, duplicate merge, the
in-browser LaTeX manuscript editor with compile/preview and
cite-from-shelf, Zotero auto-sync (a library follows a Zotero folder on an interval),
project-bound manuscripts, a guided setup checklist and first-run
onboarding for non-technical admins, one search box over the whole shelf
(papers, full text, notes, highlights, projects, drafts) alongside
external search (arXiv + OpenAlex) with one-click add-to-library, shared
projects with viewer/editor/owner roles spanning papers, the discovery
inbox, and co-authored manuscripts, watch folders (background rescan on
an interval so dropped-in PDFs appear without a manual scan), an OCR
fallback (Tesseract, optional extra) for scanned PDFs feeding the FTS
index, research integrity signals (retraction watch,
preprint→published detection, external OpenAlex cited-by counts), and
in-browser writing in both LaTeX and rich text (Markdown) with
compile/preview, cite-from-shelf, and PDF/Word export, and public
read-only share links (library, collection, or project) with scoped
BibTeX export, and a project citation-gap finder (works several of a
project's papers cite that no accessible library holds, ranked by how
many cite them and added by identifier in one click).

- Server settings registry: every admin setting declared once with type,
  bounds, help and section; a schema endpoint for generic forms; every
  hard-coded tunable and environment-only option exposed (advanced ones
  flagged); per-service privacy switches; admin overviews of outbound
  services, share links and automation.

- Settings redesign: route-addressable pages under Account, Preferences
  and Server; every server setting rendered generically from the
  registry schema (switches, segmented choices, bounded numbers with
  units, masked secrets with change/remove, environment-following values
  with explicit override, reset to default, dependency greying, outbound
  host notes); per-page save of changed keys only with field-level
  errors and an unsaved-changes guard; an Advanced tab; settings search;
  outbound-services, share-link and automation overviews.

- Account self-service: change your own name, email, and password
  (changing it signs out your other sessions), review and revoke sign-in
  sessions, sign out everywhere else; brute-force throttling on password
  checks. Expanded per-user preferences for the reader, editor, citation
  suggestions, narration, Find papers, and library lists, honored live
  across the app.

- Pre-submission manuscript audit: one check from the editor that names
  cite keys resolving to nothing, cited papers that have been retracted or
  superseded by a published version, and project reading the draft never
  used.
- Inline citation suggestions while writing: the passage under the cursor
  is ranked against the shelf on relevance, co-citation with the draft's
  current references, and the writer's own reading, every suggestion
  carrying the reason it surfaced and papers already cited left out.

- Cite from your own reading: search your highlights and notes from the
  manuscript editor and insert the passage with its citation
  (`GET /api/evidence`).
- Reading order for a project: "Where to start" ranks the caller's unread
  papers prerequisites-first and most-cited-first from in-project citation
  links, each with its reason, with in-progress and already-read papers set
  apart (`GET /api/projects/{id}/reading-order`, MCP `get_reading_order`).

- Claim ledger per project: assertions backed by highlights and whole
  papers that support or contradict them, attached from the project's
  Claims tab or from a highlight in the reader, and included in the agent
  brief (`/api/projects/{id}/claims`).

- Clickable in-text citations in the reader: a background job parses the
  PDF's own bibliography into a cached entry list (`paper_bibliographies`,
  keyed to the PDF's hash); clicking `[14]` or `[3, 7–9]` opens the cited
  entries — in your library (open it), identified by DOI/arXiv (add it
  through the resolver), or the raw entry text. Numbered styles map by
  entry number; author–year markers resolve only on a unique
  surname + year match, and superscript markers are not linked
  (`GET /api/papers/{id}/bibliography/lookup`).

- Single sign-on with OpenID Connect (PKCE, signed ID tokens checked
  against the provider's keys, account creation and domain limits), and
  an MCP server that covers the whole product: semantic search and
  cited answers, highlights, claims, the literature matrix, the notebook,
  manuscripts, flashcards and the For you feed.

- Installable app and offline reading: a web app manifest and service
  worker, papers saved for offline reading (PDF, highlights, reading
  state), and browser push notifications as a delivery channel (VAPID,
  end-to-end encrypted payloads, known push services only).

- Synthesis methods: REML (default for new analyses), Paule–Mandel and
  DerSimonian–Laird; HKSJ intervals; prediction intervals; Mantel–Haenszel
  and Peto pooling; funnel plots and small-study tests from ten studies;
  subgroups with a test for differences; leave-one-out and the analysis
  without high-risk studies; GRADE with suggestions from the project's
  data and a Summary of findings table; QUADAS-2 and ROBINS-I V2; summary
  bars weighted by meta-analysis weight; a PRISMA-S search log that
  imports database exports with exact and fuzzy deduplication, and feeds
  per-source counts into the PRISMA flow.

- Agent tools served at `/mcp` (Streamable HTTP with an API key, nothing
  to install), plus tools to read a paper's text, get its metrics and
  notices, link to exact passages, and edit metadata undoably.

- Trust and reversibility: quote-level grounding in Ask (verified quotes,
  unverified claims marked, "Not found" instead of a guess), quote anchors
  with "show me where" links that highlight the exact words in the reader,
  a support check for drafted related work, and an edit journal with undo,
  redo, history and batch edits in the library.

- Open scholarly data: an OpenAlex key and daily budget for every
  OpenAlex call, an optional Semantic Scholar key, a local Retraction Watch
  copy (corrections and expressions of concern too, with reasons, checked
  on the server), retraction flags in search, the inbox, screening and the
  citation picker, and cached paper metrics (FWCI, citation percentile,
  influential citations) with one-line summaries on paper pages and in the
  reader's citation popover.

- Everyday extras: a weekly reading goal on Home (hidden until set),
  scanning pages with a phone camera into a PDF, and a notes vault for
  Obsidian or Logseq in the personal export.

- Grants and funding: a project grant tracker with deadlines and
  totals, a search of funded NIH and NSF awards like the project's work,
  a private calendar feed of every dated item, and a member's own
  publications from ORCID with a downloadable publication list.

- Publishing: journal, thesis, slide and poster starting points for
  LaTeX manuscripts; an arXiv/journal source bundle with preflight checks
  and the compiled bibliography; an overlap check against the full text
  of your libraries.

- Team tools in projects, hidden until used: a task board, milestones
  with supervisor sign-off, a reading group (journal club) with RSVPs,
  and a wiki with page history.

- Evidence synthesis in projects, hidden until used: meta-analyses
  (mean difference, Hedges' g, odds and risk ratios, or reported
  estimates; fixed or random effects; heterogeneity) with an SVG forest
  plot, and RoB 2 / ROBINS-I risk of bias by independent reviewers with
  consensus, a traffic-light table and a summary chart.

- How a paper is cited: the sentences in which other papers of its
  library cite it, labelled supports / contrasts / mentions by the
  member's model; and saving any web page (or the paper it describes)
  with a browser button that sends what the browser shows.

- Reader extras: a reflowable text view with reading-comfort options
  (typeface incl. an easier-to-read one, size, spacing, tint), equations
  to LaTeX and tables to CSV from an area box, and reading a cited paper
  side by side.

- AI connections and Explain this: Claude and OpenAI API keys for the
  server's model, members' own Claude or OpenAI keys or ChatGPT plan
  (Sign in with ChatGPT), and explain, define, simplify or translate a
  selection in the reader.

- Study tools: area highlights for figures and equations (snapshot,
  exported as PDF square annotations), model-written paper summaries,
  and flashcards from highlights, by hand or by the model, reviewed with
  spaced repetition at `/study` and exported for Anki.

- For you: follow authors, get alerts when new work cites papers you
  watch, and recommendations from what you read, in a personal feed with
  one-click filing into a library.

- Manuscripts: citation styles (APA, Chicago, Harvard, IEEE, Vancouver)
  for rich text, version history with diffs and restore, review comments
  on passages with resolve, and submission tracking with a status
  timeline, the version sent, reviewer points and a generated
  response-to-reviewers letter.

- Semantic search, similar papers, and asking questions of a paper or a
  whole project, answered from retrieved passages with page-level
  citations (embeddings optional; keyword retrieval without them).

- Systematic review for any project: protocol (PICO, criteria, reasons),
  two-stage screening with blind dual review, conflicts and Cohen's κ,
  PRISMA 2020 counts and SVG, screening log; a literature matrix with
  typed columns; per-project domain presets (PubMed for biomedical and
  psychology, suggested columns and reasons).

- Research notebook: dated Markdown entries (notes, reading logs,
  experiments, meetings, ideas), private or shared with a project, linking
  papers with backlinks on the paper page, in search and exports.

- Item types: books, chapters, theses, reports, datasets, software, web
  pages and talks, with their own fields, exported as the right BibTeX,
  CSL-JSON and RIS types, and added by hand when there's no DOI.

- Imports and exports: pick the Zotero folder in the browser (no zip),
  BibTeX/RIS/CSL-JSON import (Mendeley, EndNote, Paperpile, JabRef),
  "download all my data", and automatic server backups.

- Notifications: an in-app bell (new inbox papers, replies on highlights,
  being added to a library or project, retractions and published
  versions), per-kind muting, and delivery to email (admin SMTP), ntfy or
  webhooks, instantly or as daily/weekly digests.

- Project discovery as a background job, plus a server scheduler that
  refreshes stale project inboxes without anyone opening them
  (`discovery_scheduled`, `discovery_poll_seconds`).

- Grounded related-work drafting in the manuscript editor with a
  self-hostable model (Ollama, or any OpenAI-compatible endpoint; off by
  default): citations outside the chosen papers are stripped and reported,
  and remote endpoints are disclosed before anything is sent.

**Then — research intelligence**
More discovery sources (Crossref); EPUB books in the text view; an
email-in address for forwarding PDFs and alerts into a library; stylus
ink in the reader; depositing a project's datasets and code to Zenodo for
a DOI; a topic map across a whole shelf.

**Later — collaboration**
SAML for institutions without OpenID Connect.

## Stack

- **Backend**: Python 3.11+, FastAPI, SQLAlchemy 2 + SQLite (WAL). Postgres
  can be offered later behind the same ORM. Python is chosen for the
  GROBID/pdf/embeddings ecosystem the roadmap depends on.
- **Frontend**: Vue 3 + Vite + pdf.js, no CSS framework — a small hand-rolled
  design system in `web/src/style.css`.
- **Deployment**: single Docker image (multi-stage: Node builds the SPA,
  Python serves it); docker-compose ships an optional `grobid` profile
  (`meilisearch`, `ollama` may follow). Also runs bare on Linux, macOS, and
  Windows — release wheels bundle the built UI.

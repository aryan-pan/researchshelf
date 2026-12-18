# Changelog

Each release has a section here headed by its version. The release
workflow publishes that section as the release notes, and refuses a tag
that doesn't match the version in `researchshelf/__init__.py`.

## 0.11.0

The largest release so far: ResearchShelf grows from a shared paper
library into a place to read, review, write and listen, and most of it can
now be set up from the Settings page without a terminal.

### Reading
- **Reader**: a reflowed text view with typeface, spacing and tint options;
  equations and tables lifted out of a PDF as LaTeX or CSV; two papers side
  by side; area highlights for figures; resizable panes.
- **In-text citations** resolve from the reader: click a marker to see the
  cited work and open it if it is on your shelf.
- **Explain this**: explain, define, simplify or translate a selection or a
  boxed figure with the model you connect.
- **Paper summaries**, and **how a paper is cited**: the sentences that
  cite it, optionally labelled as supporting, contrasting or mentioning.
- **Item types**: books, chapters, theses, datasets, software, web pages
  and talks, with the right fields and export mappings.
- **Web clips**: a browser button saves a page as an item with a text
  snapshot.
- **OCR** for scanned PDFs, installable from Settings with no system
  packages.

### Listening
- **A real player**: one bar that stays across pages, keeps playing with
  the screen locked, answers lock-screen and headset controls, and resumes
  on another device from where you stopped.
- **Local narration in one click**: Kokoro installs from Settings, uses an
  NVIDIA GPU when there is one, and saves MP3.
- **GPU voice models**: Chatterbox and Chatterbox Turbo as selectable
  narration models on a server with an NVIDIA GPU or Apple silicon.
- **Your own speech server**: any server that speaks OpenAI's speech API.
- Scanned papers that have been made searchable can be narrated.

### Finding
- **Search page**: full-page results grouped by kind with the searched
  words marked, alongside the quick finder.
- **Semantic search**, similar papers, and questions answered from a paper
  or a whole project with checked quotes and links to the passages.
- **For you**: follow authors, watch a paper for new citations, and get
  recommendations from recent reading.
- **Scholarly facts**: an OpenAlex key and daily budget, cached metrics and
  summaries, and a local Retraction Watch copy that flags retracted work.
- **Citation graph**: zoom and pan, topic clusters, adaptive sizing and
  labels; opening it fetches citations on its own.
- **Citation gaps** and a **suggested reading order** for a project.

### Projects and review
- **One library by default**, with projects as its subsets: add papers by
  DOI, link or PDF straight into a project.
- **Project tools as tabs**, with starting templates so a new project shows
  only what it needs.
- **Fields**: presets for discovery sources, matrix columns, screening
  reasons and citation style.
- **Systematic review**: single or dual blind screening, conflicts and
  resolutions, agreement statistics, a PRISMA flow, a search log with
  deduplicated imports, and a literature matrix.
- **Evidence synthesis**: meta-analysis with forest plots and several
  pooling methods, risk of bias (RoB 2, ROBINS-I, QUADAS-2), GRADE and a
  Summary of findings table.
- **Claim ledger**: claims with supporting and contrasting evidence linked
  to highlights.
- **Research notebook**: dated entries, shared with a project, with
  backlinks from the papers they mention.
- **Discovery** runs in the background and refreshes stale inboxes.

### Writing
- **Rich text or LaTeX** manuscripts, with citation suggestions while you
  write, citing from your own highlights and notes, and grounded
  related-work drafts.
- **Citation styles**, version history, review comments, submission
  tracking with reviewer points and a response letter.
- **Pre-submission audit**: unresolved keys, cited retractions, uncited
  project papers.
- **Compiling on a Mac** with tectonic, and a one-click tectonic install
  where no LaTeX engine is present.

### Accounts, sharing and agents
- **Home**: a greeting with search, reading counts, Continue reading and
  recently added papers.
- **Settings rebuilt** as sectioned pages with search; every server
  setting is declared in one registry.
- **Install it for me**: narration, OCR, tectonic, GPU voices and GROBID
  install from Settings, with progress that survives leaving the page.
- **Single sign-on** with OpenID Connect; sessions you can review and end;
  accounts an admin can deactivate.
- **Notifications**: an in-app bell, muting, and delivery by email, ntfy,
  webhook or browser push.
- **Installable app** with offline reading.
- **AI connections**: Claude, OpenAI, a ChatGPT plan, or a self-hosted
  model, per member or for the server.
- **Agents**: the MCP tools cover the whole product and are also served by
  the server itself at `/mcp`.
- **Undo** for edits to papers, with a history and batch edit.
- **Import and export**: Zotero folders and auto-sync, BibTeX, RIS and
  CSL-JSON import, personal data export, scheduled server backups.
- **Deleting things**: libraries, library members, projects and
  manuscripts can be removed.

### Fixes and hardening
- Closed security holes in LaTeX file reads, server paths and project file
  access, and fixed cross-user leaks found in a correctness pass.
- Long work runs as background jobs; external lookups fail soft and are
  gated by the admin's settings.
- Fixed stranded spinners, blank pages, silent failures and request races.

### Upgrading
Databases upgrade in place: this release only adds tables. Rebuild the web
app after updating (`cd web && npm run build`) if you run from source.

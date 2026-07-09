# ResearchShelf — Architecture & Product Spec

A self-hosted, server-first library for research papers. Think Audiobookshelf /
Plex for PDFs of papers: one server owns the library, any browser is a client.
Zotero-adjacent, but built around three things Zotero can't do well:

1. **Team libraries on your own hardware.** Zotero groups route through
   zotero.org (300MB free storage, files on their servers). ResearchShelf
   makes a shared lab library a first-class, self-hosted concept with
   per-library roles.
2. **Server-side intelligence.** Full-text search, GROBID metadata extraction,
   embeddings/RAG — compute that can't be assumed on every laptop but is fine
   as a docker-compose sidecar.
3. **Automated acquisition.** Subscribe to arXiv queries / OpenAlex alerts and
   triage new papers in an inbox — "Sonarr for papers."

## Design principles

- **Filesystem is the source of truth for files.** A library points at a
  folder of PDFs; the server scans and indexes it (like Plex scanning a media
  folder). Metadata lives in the database, files stay portable. Users are
  never locked in — deleting ResearchShelf leaves a folder of PDFs.
- **Zero-config core, optional sidecars.** The core is one container with
  SQLite. GROBID, Meilisearch, and an LLM runtime are optional add-ons the
  server detects and uses when present.
- **API-first.** Everything the UI does goes through the REST API, so
  Obsidian plugins, CI jobs pulling a `.bib`, and scripts are all first-class.
- **Don't fight Zotero's moats — interoperate.** Capture: implement the
  Zotero connector's local HTTP protocol so the official browser extension
  can save into ResearchShelf. Cite-while-you-write: punt; serve
  BibTeX/CSL-JSON and let pandoc/LaTeX/Zotero handle documents.

## Multi-user model (the wedge feature)

- **Users**: the first registered user becomes admin; after that, only admins
  create accounts (a self-hosted server should not have open registration).
- **Libraries**: each library maps to one folder on disk and has members.
  A personal library has one member; a team library has many.
- **Roles** per library:
  - `viewer` — read papers, search, export, keep private reading state.
  - `editor` — everything above, plus scan, edit metadata, manage collections.
  - `owner` — everything above, plus manage members and library settings.
  - Server admins implicitly have owner rights everywhere.
- **Per-user state on shared papers**: reading status/progress and (later)
  private annotations are always per-user; annotations can be explicitly
  shared with the library ("reading group" mode).

## Data model (v1)

| Table | Purpose |
|---|---|
| `users` | account, password hash (scrypt), admin flag |
| `auth_tokens` | opaque bearer tokens (sha256-stored), expiry |
| `libraries` | name, folder path, created_by |
| `library_members` | (library, user, role) |
| `papers` | title, authors (JSON), year, venue, DOI, arXiv id, abstract, relative file path, file sha256, metadata source |
| `collections` / `collection_papers` | virtual folders within a library (DB-level, never moves files) |
| `reading_states` | (user, paper) → status unread/reading/read, page |

Papers are deduplicated within a library by file sha256; DOI/arXiv id are the
cross-version identity keys used by later enrichment and dedup passes.

## Ingestion pipeline

```
folder scan ──► hash/dedup ──► local extract ──► enrichment ──► index
 (v1)            (v1)          pypdf title +     Crossref by    SQL LIKE (v1)
                               DOI regex (v1)    DOI (v1)       Meilisearch (v2)
                                                 GROBID (v2)
                                                 OpenAlex/S2 (v2)
```

- **v1 (this scaffold)**: recursive PDF scan, sha256 dedup, title from PDF
  metadata, DOI regex over the first pages, optional Crossref lookup by DOI
  (title/authors/year/venue). Scan is synchronous.
- **v2**: GROBID sidecar for robust header + reference extraction (references
  feed the citation graph), OCR fallback (ocrmypdf) for scanned papers,
  background job queue for scans, watch-folder auto-import.

## API surface (v1)

```
POST /api/auth/register        first user only → admin
POST /api/auth/login           → bearer token
GET  /api/me
POST /api/users                admin: create user

GET/POST /api/libraries
GET  /api/libraries/{id}                     members + stats
POST /api/libraries/{id}/members             owner: add/update role
POST /api/libraries/{id}/scan                editor: scan folder → report
GET  /api/libraries/{id}/papers?q=           search title/authors/doi/venue
GET  /api/libraries/{id}/export.bib          always-current BibTeX

GET    /api/papers/{id}
PATCH  /api/papers/{id}                      editor: fix metadata
GET    /api/papers/{id}/file                 stream the PDF
PUT    /api/papers/{id}/reading-state        per-user status/page
```

## Roadmap

**Phase 1 — library core (this scaffold)**
Auth, team libraries with roles, folder scan + Crossref enrichment, search,
PDF streaming, reading state, BibTeX export.

**Phase 2 — reading & capture**
Web PDF reader (PDF.js) with server-side highlights/notes, Markdown/Obsidian
annotation export, Zotero connector protocol endpoint (port 23119 relay) so
the official browser extension saves into ResearchShelf, Zotero library
import, watch folders, GROBID + full-text search (Meilisearch sidecar).

**Phase 3 — research intelligence**
- Acquisition feeds: arXiv category/query and OpenAlex author/keyword
  subscriptions → per-user or per-library triage inbox.
- Citation graph from GROBID references: what in your library cites what;
  external cited-by counts.
- Retraction watch (Crossref retraction data) and preprint→published version
  detection. Flag affected papers prominently.
- Embeddings: semantic search, "more like this", RAG chat over the corpus
  with page-level citations (Ollama or API key; strictly optional).

**Phase 4 — collaboration polish**
Reading groups (shared annotation threads), per-collection BibTeX with stable
citekeys (Better-BibTeX-style), public read-only shares, OIDC/SSO for
institutional deployments.

## Stack

- **Backend**: Python 3.11+, FastAPI, SQLAlchemy 2 + SQLite (WAL). Postgres
  can be offered later behind the same ORM if team deployments need it.
  Python is chosen for the Phase 2/3 ecosystem (GROBID clients, pdf tooling,
  embeddings).
- **Frontend (Phase 2)**: Vue 3 SPA served by the same container; the v1
  scaffold ships API-only with a placeholder page.
- **Deployment**: single Docker image; docker-compose with optional
  `grobid`, `meilisearch`, `ollama` profiles.

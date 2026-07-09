# ResearchShelf

Self-hosted, server-first library for research papers — Audiobookshelf/Plex
for PDFs, Zotero-adjacent but built for your own hardware. Point it at a
folder of papers, and it indexes, enriches, and serves them to your whole
team from any browser.

**Why not just Zotero?** Zotero is a great desktop client, but shared group
libraries route through zotero.org (storage quotas, your files on their
servers), and its sync server isn't practically self-hostable. ResearchShelf
is the opposite shape: one server you own is the source of truth, browsers
are the clients, and a shared lab library with per-user roles is the core
primitive — not an add-on.

See [docs/SPEC.md](docs/SPEC.md) for the full architecture, multi-user
model, and roadmap (web reader, Zotero-connector capture, arXiv/OpenAlex
subscription feeds, citation graph, semantic search).

## Status: v1 core (API-only)

- First-user-is-admin auth with bearer tokens; admins create further accounts
- Team libraries mapped to folders on disk, with `viewer`/`editor`/`owner` roles
- Folder scanning: sha256 dedup, title/author from PDF metadata, DOI + arXiv
  id detection, optional Crossref enrichment
- Search, PDF streaming, metadata editing, per-user reading state
- Always-current BibTeX export per library (`/api/libraries/{id}/export.bib`)

The filesystem stays the source of truth for files — delete ResearchShelf and
you still have your folder of PDFs.

## Quickstart

### Docker

```sh
docker compose up --build
# then open http://localhost:8340/docs
```

Mount your paper folders into the container (see `docker-compose.yml`) and
reference the mounted path when creating a library.

### From source

```sh
uv venv && uv pip install -e '.[dev]'
.venv/bin/researchshelf          # serves on :8340
.venv/bin/pytest                 # run the test suite
```

### First steps against the API

```sh
# 1. Bootstrap the admin account (only works while no users exist)
curl -s localhost:8340/api/auth/register -H 'content-type: application/json' \
  -d '{"email":"you@lab.edu","name":"You","password":"changeme123"}'

# 2. Log in
TOKEN=$(curl -s localhost:8340/api/auth/login -H 'content-type: application/json' \
  -d '{"email":"you@lab.edu","password":"changeme123"}' | jq -r .token)

# 3. Create a library pointing at a folder of PDFs and scan it
curl -s localhost:8340/api/libraries -H "authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' \
  -d '{"name":"Lab Library","folder_path":"/papers"}'
curl -s -X POST localhost:8340/api/libraries/1/scan -H "authorization: Bearer $TOKEN"

# 4. Browse, search, export
curl -s 'localhost:8340/api/libraries/1/papers?q=transformer' -H "authorization: Bearer $TOKEN"
curl -s localhost:8340/api/libraries/1/export.bib -H "authorization: Bearer $TOKEN"
```

Interactive API docs live at `/docs`.

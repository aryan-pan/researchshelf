# Administration

Everything is done from the UI at **/settings**. The first account
created on a server is the **root admin**.

## Users, roles, and permissions

- **Server admins** manage users (create, promote, password reset) and
  hold owner rights in every library. Members lists badge admins
  distinctly from library owners.
- **Library roles**, per member: `viewer` (read, search, export, private
  notes and reading state), `editor` (adds scanning, uploading, metadata
  editing, collections), `owner` (adds member management and library
  settings). Non-members cannot see that a library exists.
- **Projects and manuscripts** are personal to their creator today;
  shared projects are on the roadmap.

## API keys

Named, long-lived tokens for integrations — the Zotero connector relay,
MCP agents, scripts pulling BibTeX. Shown once at creation, revocable
any time, and each key acts as the user who created it. The settings
page generates ready-to-paste commands with a fresh key filled in.

## Server settings

- **Identity**: server name (rebrands the header and sign-in page),
  open/closed self-registration.
- **External calls**, each toggleable: Crossref enrichment, arXiv +
  OpenAlex discovery. A **contact email** joins OpenAlex/Unpaywall
  requests for their faster "polite" pools.
- **Integrations**: GROBID URL for offline reference extraction;
  publisher metadata API keys (Elsevier, Springer Nature, IEEE Xplore —
  each field links to the portal that issues the key); text-to-speech
  provider and voice.
- **Transparency**: server info (data directory, database size,
  contents) and a live background-job history.

## Data layout

- **Library folders** — your PDFs and attachments; never modified beyond
  adding files you upload. Portable.
- **Data directory** (`RESEARCHSHELF_DATA_DIR`) — the SQLite database
  plus derived files: narrations (`audio/`), compiled manuscripts and
  project files (`manuscripts/`), managed library folders (`libraries/`).
  Database migrations are additive-only: upgrading the package never
  requires touching your data.

## Backups

The server backs itself up every 24 hours by default (Settings ›
Backups): a consistent copy of the database plus manuscript files,
zipped with restore steps inside, the newest 7 kept. Turn on **Include
library PDFs** to also copy managed library folders, and point **Backup
folder** (Advanced) at a second disk or NAS mount so a failed disk doesn't
take the backups with it. **Back up now** takes one immediately; each can
be downloaded from the same page. To restore: stop the server, unzip a
backup into an empty data directory, and start it with
`RESEARCHSHELF_DATA_DIR` pointing there.

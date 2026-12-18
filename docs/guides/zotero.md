# Zotero: import, sync, and capture

ResearchShelf interoperates with Zotero rather than fighting it. Three
integration points, from one-off to always-on.

## One-time import

From **Library → Import**:

- **Choose Zotero folder** — pick your Zotero data folder, the one
  containing `zotero.sqlite` and `storage/` (in Zotero: Settings →
  Advanced → Files and Folders → Show Data Directory; usually `~/Zotero`
  on Linux/macOS or `C:\Users\you\Zotero` on Windows). Nothing to zip:
  the page uploads just the database and your PDFs, with progress, and the
  import starts when they're in. Works from any computer.
- **A zip** of that folder, under "Other ways to import", if you already
  have one.
- **Server path** (admins) — if the Zotero folder is on (or mounted into)
  the server, just enter its path.

PDFs, metadata, item types (books, chapters, theses, web pages…), your
Zotero notes, tags, and the collection hierarchy all come along — items
without a PDF arrive as metadata-only entries you can attach a file to
later. Zotero can stay running — the database is snapshotted
before reading. Imports run as background jobs; leave the page freely.

## Automatic sync

Instead of re-importing by hand, keep a library following Zotero: in the
Import dialog, enter the server path and press **Keep in sync
automatically**. The server re-imports every hour (configurable via the
API), and imports are idempotent — only new items land, nothing
duplicates. "Sync now" forces a pass; "Stop syncing" turns it off.

Requirements: the Zotero folder must be readable by the server process —
same machine, a network mount, or a Docker volume mount. Sync is
one-way (Zotero → ResearchShelf).

## Capture from the browser

The official [Zotero Connector](https://www.zotero.org/download/connectors)
browser extension can save into ResearchShelf directly. The extension
always talks to `localhost:23119`; normally the Zotero desktop app
listens there, and ResearchShelf ships a small **relay** that takes its
place and forwards captures to your server.

Step by step:

1. In ResearchShelf, **Settings → API keys → Create key** (name it e.g.
   `connector`).
2. **Quit the Zotero desktop app** — both listen on port 23119.
3. On the machine where your browser runs (not necessarily the server):

   ```sh
   researchshelf-connector --server http://your-server:8340 \
     --token <your API key> --library <library id>
   ```

   The Settings page shows this command pre-filled with a fresh key.
   There is nothing to configure in the extension itself.
4. Browse to any paper page and click the Zotero button. The PDF, the
   translator's clean metadata (title, authors, venue, DOI, tags), and a
   snapshot of the page land in your library. Pages without a PDF become
   metadata-only entries you can attach a file to later.

```{note}
The API key travels only in the relay command on your own machine; your
browser never authenticates against ResearchShelf, and ResearchShelf
never sees your publisher logins — the browser downloads the PDF with
your institutional access, and the relay files it.
```

## Which PDFs ResearchShelf downloads itself

Only legal open-access copies: arXiv, and the open-access locations
Unpaywall indexes. For paywalled papers your institution covers, the
connector is the supported route, since your browser is already signed in
and the publisher serves the PDF to you. Publisher API keys (Elsevier,
Springer Nature, IEEE Xplore) add metadata and abstracts only; they never
serve subscription PDFs. ResearchGate has no public API and forbids
scraping, so it isn't supported.

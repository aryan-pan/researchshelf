# ResearchShelf

**A self-hosted home for research papers: collect, read, annotate, write and
collaborate, from any browser.**

One server you own holds the library. Your lab signs in from laptops and
phones, shares highlights and notes, and writes manuscripts that cite
straight from the shelf. Nothing leaves your hardware unless you switch it on.

![Home: continue reading, projects and libraries](https://raw.githubusercontent.com/aryan-pan/researchshelf/main/docs/screenshots/home-desktop.png)

## Quick start

```sh
uv tool install researchshelf     # or: pipx install researchshelf
researchshelf
```

Open <http://localhost:8340> and create the first account; it becomes the
admin. Then create a library and upload some PDFs, or
[import your Zotero library][zotero].

No terminal? Download the **desktop app** from the
[latest release](https://github.com/aryan-pan/researchshelf/releases/latest):
a `.dmg` for macOS (Apple silicon), an installer for Windows, an AppImage
for Linux. It runs ResearchShelf from the menu bar or system tray and opens
it in your browser. It keeps its own library in your user folder, separate
from any server you run another way.

The apps aren't signed yet, so the first launch needs one extra step:

- **macOS**: drag the app to Applications and open it. When macOS blocks it,
  go to **System Settings → Privacy & Security**, scroll down, and choose
  **Open Anyway**.
- **Windows**: choose **More info → Run anyway**.

Prefer containers or a checkout? See [Install](#install).

## What it does

### Collect

- **Add papers any way**: upload or drag in PDFs, paste a DOI or arXiv id,
  scan or watch a folder, or save from a publisher page with the Zotero
  Connector.
- **Bring what you have**: a Zotero library with its collections, notes and
  tags, or BibTeX, RIS and CSL-JSON from any other manager.
- **More than papers**: books, chapters, theses, datasets, software, web
  pages and talks, each exported as the right reference type.
- **Stay organized**: tags, nested collections, saved searches, duplicate
  merge, and bulk edits.
- **Undo anything**: every change to details, tags and collections can be
  undone (Ctrl+Z), with an edit history per library.
- **Find anything**: search inside the PDFs, with OCR for scanned ones.
- **Save any web page**, or the paper on it, with a browser button.

### Read

- **A reader in the browser** that syncs your page across devices, with a
  reflowable text view and a cited paper side by side.
- **Shared highlights and comment threads** that update live for everyone
  in the library, plus boxed figures, tables and equations.
- **Private notes** per paper, exported as one literature-review document.
- **Listen**: narrate a paper and start from any sentence, with a local
  voice or an API one.
- **Summaries** with page references, written by a model you choose.
- **Explain this**: select a passage to have it explained, a term defined,
  or the wording simplified or translated; box a figure to have it explained.
- **Copy out equations and tables** from the PDF as LaTeX or CSV.
- **Install it like an app** on your phone or desktop, and save papers to
  read offline.

### Write

- **Rich text or LaTeX**, with a live PDF preview beside the editor.
- **Cite from the shelf**: search your libraries from the editor; the
  bibliography is generated for you in APA, Chicago, Harvard, IEEE or
  Vancouver.
- **Export** manuscripts to PDF or Word, and libraries to BibTeX, CSL-JSON
  and RIS.
- **See it through review**: version history with diffs, comments on
  passages, and submission tracking with a response-to-reviewers letter.

### Discover

- **Projects with an inbox** that fills with new work matching your
  keywords from arXiv, OpenAlex and any RSS feed.
- **For you**: new papers from authors you follow, new citations of your
  papers, and recommendations from what you read.
- **Citation graphs** with automatic topic clusters, and the papers your
  project cites most but doesn't hold yet.
- **Integrity signals**: retractions and published versions of preprints,
  optionally checked against a local copy of the Retraction Watch
  database, plus citation metrics from OpenAlex.
- **See how a paper is cited**: the sentences where your other papers cite
  it, labelled supporting, contrasting or mentioning.
- **Ask your papers**: question a paper or a whole project and get answers
  backed by quotes checked against the text, each opening the reader at
  the exact words; search by meaning with an embedding model.

### Work as a team

- **Libraries and projects with roles** (viewer, editor, owner), an
  activity feed, and public read-only share links.
- **Notifications** in the app, in your browser, by email,
  [ntfy](https://ntfy.sh) or a Slack, Discord or Matrix webhook, right away
  or as a digest.
- **Systematic reviews**: protocol, blind two-reviewer screening, a PRISMA
  diagram and a literature matrix.
- **Evidence synthesis**: meta-analyses with forest plots, dual-reviewer
  risk of bias (RoB 2, ROBINS-I, QUADAS-2), GRADE certainty ratings and a
  PRISMA-S search log.
- **A research notebook** and a claim ledger that link back to the papers
  and highlights behind them.

### Own it

- **Your files stay yours**: PDFs live in folders you choose, everything
  exports as one zip, and the server backs itself up on a schedule.
- **AI is optional and yours to pick**: run a local model, use the lab's
  Claude or OpenAI key, your own key or a ChatGPT plan, or leave it off. Every outbound service is listed in Settings with its
  own switch.
- **Built for agents**: an MCP server and a documented REST API, scoped to
  what each API key's owner can see.
- **Sign in with your institution's account** through OpenID Connect
  (Keycloak, Authentik, Google Workspace, Entra ID, Okta), alongside
  passwords.
- **Settings for everything**, from themes to server tuning, in the app.

<details>
<summary>More screenshots</summary>

![Library with insights, tags and full-text search](https://raw.githubusercontent.com/aryan-pan/researchshelf/main/docs/screenshots/library-insights.png)

![Shared highlights and comment threads in the reader](https://raw.githubusercontent.com/aryan-pan/researchshelf/main/docs/screenshots/reader-annotations.png)

![Library citation graph](https://raw.githubusercontent.com/aryan-pan/researchshelf/main/docs/screenshots/library-graph-desktop.png)

![Project inbox with suggestions](https://raw.githubusercontent.com/aryan-pan/researchshelf/main/docs/screenshots/project-inbox-desktop.png)

<p>
  <img src="https://raw.githubusercontent.com/aryan-pan/researchshelf/main/docs/screenshots/library-mobile.png" width="32%" alt="Library on a phone" />
  <img src="https://raw.githubusercontent.com/aryan-pan/researchshelf/main/docs/screenshots/paper-mobile.png" width="32%" alt="Paper page with notes on a phone" />
</p>

</details>

## Install

ResearchShelf runs on Linux, macOS and Windows with Python 3.11 or newer.

### PyPI

The web app is bundled in the package, so there is nothing else to build:

```sh
uv tool install researchshelf     # or: pipx install researchshelf
researchshelf
```

### Docker

```sh
git clone https://github.com/aryan-pan/researchshelf && cd researchshelf
docker compose up --build
```

Data is kept in `./data`. To use existing folders of papers, mount them in
`docker-compose.yml` and give the mounted path when creating a library.

### From source

```sh
uv venv && uv pip install -e ".[dev]"
cd web && npm install && npm run build && cd ..
.venv/bin/researchshelf
```

See [CONTRIBUTING.md][contributing] for the development workflow.

### Configuration

Almost everything is set in the app under **Settings**. A few things are
set before the server starts:

| Environment variable | Default | What it sets |
|---|---|---|
| `RESEARCHSHELF_HOST` | `0.0.0.0` | Address to listen on |
| `RESEARCHSHELF_PORT` | `8340` | Port |
| `RESEARCHSHELF_DATA_DIR` | `./data` | Database, managed libraries and generated files |

Some features need extra software on the server. Settings → Overview shows
what is missing and how to add it.

| Feature | Needs |
|---|---|
| Compiling LaTeX manuscripts | tectonic (the server can install it), latexmk or pdflatex |
| OCR for scanned PDFs | Install from Settings → Overview, or `researchshelf[ocr]` with Tesseract and poppler |
| Word export | `researchshelf[docx]` |
| Local narration | Install from Settings → Overview, or `researchshelf[tts]` and `espeak-ng` |
| References read from PDFs | a GROBID instance (`docker compose --profile grobid up`) |
| Summaries, Ask, semantic search | a chat or embedding model (local or by API key) |

## Connect your tools

### Save from the browser

The official [Zotero Connector](https://www.zotero.org/download/connectors)
extension can save papers straight into ResearchShelf. Run the relay on the
computer your browser is on, with an API key from Settings:

```sh
researchshelf-connector --server http://your-server:8340 \
  --token $API_KEY --library 1
```

Your browser downloads the PDF with your own institutional access, so no
publisher login ever reaches the server. The [Zotero guide][zotero] covers
import, sync and capture.

### AI agents

The MCP server gives Claude, or any MCP client, tools across the whole
product: search and ask your libraries, read a paper's text, link to exact
passages, read project briefs, suggest papers, fill the literature matrix,
fix metadata (undoably), and write notes and manuscripts.

ResearchShelf serves it at `/mcp`, so there is nothing to install. Create
an API key in Settings and connect:

```sh
claude mcp add --transport http researchshelf http://your-server:8340/mcp \
  --header "Authorization: Bearer $API_KEY"
```

Clients that can only start local programs can run the bundled
`researchshelf-mcp` command instead.

The [agents guide][agents] has example prompts and the plain REST
equivalent. Interactive API docs are served at `/docs`.

## Why not just Zotero?

Zotero is an excellent desktop app, and ResearchShelf imports from it and
works with its browser extension. The difference is shape: Zotero's shared
libraries sync through zotero.org, with storage quotas and your files on
their servers. Here the server you run is the source of truth, browsers are
the clients, and a shared lab library with per-member roles is the starting
point.

## Documentation

- [Getting started][start]
- Guides: [library][library] · [reading][reading] · [projects][projects] ·
  [writing][writing] · [Zotero][zotero] · [agents][agents] ·
  [administration][admin]
- [Architecture and roadmap][spec] · [development][dev]

## Contributing

Bug reports and pull requests are welcome. Start with
[CONTRIBUTING.md][contributing].

## License

[AGPL-3.0](https://github.com/aryan-pan/researchshelf/blob/main/LICENSE):
free to use, self-host, modify and share. Anyone who runs a modified
version as a service must make their changes available under the same
license.

[start]: https://github.com/aryan-pan/researchshelf/blob/main/docs/getting-started.md
[library]: https://github.com/aryan-pan/researchshelf/blob/main/docs/guides/library.md
[reading]: https://github.com/aryan-pan/researchshelf/blob/main/docs/guides/reading.md
[projects]: https://github.com/aryan-pan/researchshelf/blob/main/docs/guides/projects.md
[writing]: https://github.com/aryan-pan/researchshelf/blob/main/docs/guides/writing.md
[zotero]: https://github.com/aryan-pan/researchshelf/blob/main/docs/guides/zotero.md
[agents]: https://github.com/aryan-pan/researchshelf/blob/main/docs/guides/agents.md
[admin]: https://github.com/aryan-pan/researchshelf/blob/main/docs/guides/admin.md
[spec]: https://github.com/aryan-pan/researchshelf/blob/main/docs/SPEC.md
[dev]: https://github.com/aryan-pan/researchshelf/blob/main/docs/DEVELOPMENT.md
[contributing]: https://github.com/aryan-pan/researchshelf/blob/main/CONTRIBUTING.md

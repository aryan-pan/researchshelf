# Getting started

## Install

ResearchShelf is a single Python package with the web UI bundled — no
Node, no database server. Python 3.11+ on Linux, macOS, or Windows.

```sh
uv tool install researchshelf        # recommended: isolated, on your PATH
# or: pipx install researchshelf
# or: pip install researchshelf
```

**Optional extras** add capability — with `uv tool`, extras must be part
of the install command (there is no venv to `uv pip install` into
afterwards):

```sh
uv tool install --force "researchshelf[tts,mcp]"
```

- `tts` — local Kokoro narration (also needs the `espeak-ng` system
  package: `apt install espeak-ng` / `brew install espeak-ng`)
- `mcp` — the MCP server for connecting Claude and other agents

```{note}
If you see `error: No virtual environment found` from `uv pip install`,
you are trying to add packages globally. Either reinstall the tool with
the extra (`uv tool install --force "researchshelf[tts]"`) or, for a
manual setup, create a venv first (`uv venv && uv pip install ...`).
```

Other runtime add-ons, all optional and auto-detected:

- **LaTeX engine** for manuscripts —
  [tectonic](https://tectonic-typesetting.github.io) (recommended: a
  single binary that fetches any LaTeX package on demand; on Linux it
  also needs bubblewrap, `apt install bubblewrap`, which confines compiles
  to the manuscript's own files, while on macOS `brew install tectonic` is
  enough) or TeX Live
- **GROBID** for offline reference extraction —
  `docker compose --profile grobid up`

### Docker

```sh
git clone https://github.com/aryan-pan/researchshelf && cd researchshelf
docker compose up --build
```

Mount your paper folders and (for auto-sync) your Zotero data directory
into the container — see `docker-compose.yml`.

## First run

```sh
researchshelf
```

Open `http://localhost:8340`. The first account you create is the **root
admin**. Environment variables override the defaults:
`RESEARCHSHELF_HOST` (0.0.0.0), `RESEARCHSHELF_PORT` (8340),
`RESEARCHSHELF_DATA_DIR` (./data — holds the database and derived files
like narrations and compiled manuscripts).

## The five-minute tour

1. **Create a library** (Home → New library). Leave the folder empty and
   ResearchShelf manages one for you, or (as a server admin) point at an
   existing folder of PDFs and hit **Scan**.
2. **Add papers**: drag-and-drop PDFs, **Fetch paper** with a DOI/arXiv
   id, [import from Zotero](guides/zotero.md), or hit **Search** in the
   top bar (or press <kbd>/</kbd>) to find new papers on arXiv and
   OpenAlex and add them straight to a library.
3. **Read**: open a paper → Read. Select text to highlight or start a
   comment thread — everyone in the library sees them live.
4. **Make a project** for a research question, give it keywords, and let
   the inbox surface new arXiv/OpenAlex matches.
5. **Write**: the project's Write tab opens a LaTeX editor that cites
   straight from your shelf.

## One box for everything

**Search** in the top bar — or <kbd>/</kbd> or <kbd>⌘K</kbd> from
anywhere — searches your whole shelf at once: papers (metadata *and* full
text), your notes, your highlights (jumping straight to the page),
projects, and manuscript drafts. The same box also surfaces new papers
from arXiv and OpenAlex you can add in one click, so finding something
never means guessing which page to visit.

## Backup

Everything lives in two places: your library folders (your PDFs — always
yours, portable, untouched) and the data directory (SQLite database +
derived files). Back up both; that is the whole state.

For version upgrades, see [Upgrading ResearchShelf](guides/upgrading.md).

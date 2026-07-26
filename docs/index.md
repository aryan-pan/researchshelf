# ResearchShelf

A self-hosted, server-first library for research papers — Audiobookshelf/Plex
for PDFs, Zotero-adjacent but built for your own hardware. One server owns
the library; any browser is a client; every feature works on a phone.

What lives here:

- **Team libraries** with roles, folder scanning, full-text search,
  tags, collections, duplicate merge, and citation graphs
- **Reading**: an annotation-first PDF reader with Google-Docs-style group
  highlights, plus audiobook-style narration with click-to-listen-from-here
- **Projects**: workspaces with a discovery inbox (arXiv, OpenAlex, RSS
  feeds), a per-project citation graph, and manuscripts
- **Writing**: rich text with a formatting toolbar, or an Overleaf-style
  LaTeX editor — both citing straight from your shelf, exporting to PDF
  and Word
- **Agents**: an MCP server and a clean REST contract so Claude (or any
  LLM tool) can search your library and scout papers for your projects
- **Zotero interop**: one-time import, automatic sync, and capture through
  the official browser extension

```{toctree}
:maxdepth: 2
:caption: Using ResearchShelf

getting-started
guides/library
guides/reading
guides/projects
guides/writing
guides/zotero
guides/agents
guides/admin
```

```{toctree}
:maxdepth: 1
:caption: Internals

SPEC
DEVELOPMENT
```

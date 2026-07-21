# Connecting agents (Claude, MCP, REST)

ResearchShelf treats LLM agents as first-class users: everything the UI
can do goes through the same REST API, and an MCP server packages the
research workflow as native tools. Every agent action is scoped to what
its API key's user can already see and do.

## The 2-minute setup (MCP)

MCP is the plug-and-play route for Claude Code, Claude Desktop, and any
MCP-capable tool.

1. In ResearchShelf: **Settings → API keys → Create key** (e.g.
   `claude-agent`). Copy it — it is shown once.
2. On the machine where the agent runs:

   ```sh
   uv tool install "researchshelf[mcp]"   # or pip install "researchshelf[mcp]"
   claude mcp add researchshelf -- researchshelf-mcp \
     --server http://your-server:8340 --token <api key>
   ```

   (The Settings page shows this command pre-filled.) For Claude Desktop,
   add the same command to `claude_desktop_config.json` under
   `mcpServers`.
3. Ask for things:

   - *"Search my libraries for papers about state-space models and
     summarize what I've highlighted."*
   - *"Read project 1's brief and suggest five recent papers it's
     missing."* — suggestions land in the project inbox for you to
     accept or dismiss, deduplicated automatically.
   - *"Add 10.1038/nature14539 to library 2."*

The tools: `list_libraries`, `search_papers` (metadata + full text),
`get_paper`, `get_paper_references` / `set_paper_references`,
`read_note` / `write_note`, `list_projects`, `get_project_brief`,
`suggest_papers`, `add_paper_by_identifier`, `create_paper_entry`.

## The project loop

A **project brief** is the unit of agent context: `Agent brief` on any
project page shows the exact Markdown an agent receives — the research
intent, keywords, every collected paper with abstract, and your notes,
followed by instructions for posting suggestions back. The loop:

1. agent reads the brief;
2. searches external sources (it has its own web access, or uses arXiv /
   OpenAlex / Semantic Scholar);
3. posts candidates with a one-sentence reason each;
4. you triage them in the inbox like email.

## Plain REST

No MCP runtime? Two curl calls do the same loop; interactive API docs
live at `/docs` on your server.

```sh
curl -s http://your-server:8340/api/projects/1/brief \
  -H "authorization: Bearer $API_KEY"

curl -s -X POST http://your-server:8340/api/projects/1/suggestions \
  -H "authorization: Bearer $API_KEY" -H 'content-type: application/json' \
  -d '[{"title":"Reformer","arxiv_id":"2001.04451","source":"my-agent",
        "reason":"LSH attention is directly in scope."}]'
```

Agents can also supply reference lists (`PUT /api/papers/{id}/references`)
that feed the citation graphs, and pull always-current exports
(`export.bib`, `export.csl.json`, `export.ris`) for CI pipelines.

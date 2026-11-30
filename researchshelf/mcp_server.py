"""MCP server exposing ResearchShelf to LLM agents.

A thin client over the REST API (the same philosophy as the connector
relay): it runs wherever the agent runs, authenticates with an API key
from Settings → API keys, and needs no database access. Connect it to
Claude or any MCP-capable tool:

    researchshelf-mcp --server http://your-server:8340 --token <api key>

Every action is scoped to what the key's user can already see and do.
"""

import argparse
import os

import httpx

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:  # pragma: no cover - exercised only without the extra
    FastMCP = None

MISSING_MCP = (
    "The MCP extra is not installed. Run: pip install 'researchshelf[mcp]'"
)


def build_server(
    server_url: str,
    token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> "FastMCP":
    if FastMCP is None:
        raise RuntimeError(MISSING_MCP)
    mcp = FastMCP(
        "researchshelf",
        instructions=(
            "A self-hosted research-paper library. Use list_libraries and "
            "search_papers to find papers; list_projects and "
            "get_project_brief to understand a research project; "
            "suggest_papers to propose new papers for its inbox."
        ),
    )
    client = httpx.AsyncClient(
        base_url=server_url,
        headers={"Authorization": f"Bearer {token}"},
        timeout=120,
        transport=transport,
    )

    def check(resp: httpx.Response) -> httpx.Response:
        """Surface the API's message (e.g. resolver guidance) instead of a
        bare status code — agents act on the text they see."""
        if resp.status_code >= 400:
            try:
                detail = resp.json()["detail"]
            except Exception:
                detail = resp.text[:300]
            raise RuntimeError(f"ResearchShelf returned {resp.status_code}: {detail}")
        return resp

    async def get(path: str, **params) -> object:
        resp = await client.get(path, params={k: v for k, v in params.items() if v})
        return check(resp).json()

    @mcp.tool()
    async def list_libraries() -> list[dict]:
        """List the paper libraries this account can access, with ids,
        names, paper counts, and the account's role in each."""
        return await get("/api/libraries")

    @mcp.tool()
    async def search_papers(
        library_id: int, query: str = "", tag: str = "", status: str = ""
    ) -> list[dict]:
        """Search a library's papers. query matches metadata and the full
        text inside the PDFs (matching snippets are returned); tag filters
        by tag name; status filters by the account's reading status
        (unread/reading/read). Empty arguments list everything."""
        papers = await get(
            f"/api/libraries/{library_id}/papers", q=query, tag=tag, status=status
        )
        return [
            {k: p[k] for k in (
                "id", "title", "authors", "year", "venue", "doi", "arxiv_id",
                "tags", "reading_status", "snippet",
            ) if k in p}
            for p in papers
        ]

    @mcp.tool()
    async def get_paper(paper_id: int) -> dict:
        """Full metadata for one paper, including its abstract."""
        return await get(f"/api/papers/{paper_id}")

    @mcp.tool()
    async def get_paper_references(paper_id: int) -> list[dict]:
        """The paper's stored reference list (DOI/arXiv id/title/year per
        entry), as used by the citation graphs."""
        return await get(f"/api/papers/{paper_id}/references")

    @mcp.tool()
    async def set_paper_references(paper_id: int, references: list[dict]) -> dict:
        """Replace a paper's reference list. Each entry may carry doi,
        arxiv_id, title, and year; entries feed the citation graphs."""
        resp = await client.put(f"/api/papers/{paper_id}/references", json=references)
        return check(resp).json()

    @mcp.tool()
    async def read_note(paper_id: int) -> str:
        """The account's private Markdown note on a paper ('' if none)."""
        note = await get(f"/api/papers/{paper_id}/note")
        return (note or {}).get("content_md", "")

    @mcp.tool()
    async def write_note(paper_id: int, content_md: str) -> dict:
        """Replace the account's private Markdown note on a paper. Read it
        first — this overwrites."""
        resp = await client.put(
            f"/api/papers/{paper_id}/note", json={"content_md": content_md}
        )
        check(resp)
        return {"saved": True}

    @mcp.tool()
    async def list_projects() -> list[dict]:
        """List the account's research projects (workspaces with a brief,
        keywords, collected papers, and a suggestion inbox)."""
        return await get("/api/projects")

    @mcp.tool()
    async def get_project_brief(project_id: int) -> str:
        """The whole project rendered as Markdown: brief, keywords, every
        collected paper with metadata/abstract and the owner's notes. Read
        this before scouting papers for the project."""
        resp = await client.get(f"/api/projects/{project_id}/brief")
        return check(resp).text

    @mcp.tool()
    async def get_reading_order(project_id: int) -> dict:
        """Where to start reading in a project: its papers ranked so that
        prerequisites come before the papers citing them and the most-cited
        foundations come first, each with a reason. Papers the account is
        reading or has read are listed separately. When note mentions
        missing reference lists, the order is only by year."""
        return await get(f"/api/projects/{project_id}/reading-order")

    @mcp.tool()
    async def suggest_papers(project_id: int, suggestions: list[dict]) -> dict:
        """Propose papers for a project's inbox. Each suggestion needs a
        title plus ideally doi or arxiv_id, and a one-sentence reason why
        it's relevant; source names the proposing agent. Duplicates (by
        DOI/arXiv id) are ignored, so posting is idempotent."""
        resp = await client.post(
            f"/api/projects/{project_id}/suggestions", json=suggestions
        )
        return check(resp).json()

    @mcp.tool()
    async def add_paper_by_identifier(
        library_id: int, identifier: str, allow_fileless: bool = False
    ) -> dict:
        """Add a paper to a library by DOI, arXiv id, or a URL containing
        one. Metadata is resolved and the PDF fetched from open-access
        sources; with allow_fileless a paywalled paper is kept as a
        metadata-only entry."""
        resp = await client.post(
            f"/api/libraries/{library_id}/resolve",
            json={"query": identifier, "allow_fileless": allow_fileless},
        )
        if resp.status_code == 404 and not allow_fileless:
            return {"added": False, "detail": resp.json()["detail"]}
        return check(resp).json()

    @mcp.tool()
    async def create_paper_entry(
        library_id: int,
        title: str,
        authors: list[str] = [],  # noqa: B006 - schema default, never mutated
        year: int | None = None,
        venue: str = "",
        doi: str = "",
        arxiv_id: str = "",
        abstract: str = "",
        tags: list[str] = [],  # noqa: B006
    ) -> dict:
        """Create a metadata-only entry (no PDF) in a library, deduplicated
        by DOI/arXiv id. Use when no open-access PDF exists."""
        resp = await client.post(
            f"/api/libraries/{library_id}/papers",
            json={
                "title": title,
                "authors": authors,
                "year": year,
                "venue": venue or None,
                "doi": doi or None,
                "arxiv_id": arxiv_id or None,
                "abstract": abstract or None,
                "tags": tags,
            },
        )
        if resp.status_code == 409:
            return {"added": False, "detail": resp.json()["detail"]}
        return check(resp).json()

    return mcp


def run() -> None:
    if FastMCP is None:
        raise SystemExit(MISSING_MCP)
    parser = argparse.ArgumentParser(
        description="Expose a ResearchShelf server to MCP agents over stdio."
    )
    parser.add_argument(
        "--server",
        default=os.environ.get("RESEARCHSHELF_URL", "http://127.0.0.1:8340"),
        help="ResearchShelf server URL",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("RESEARCHSHELF_TOKEN"),
        required=os.environ.get("RESEARCHSHELF_TOKEN") is None,
        help="API key from Settings → API keys (or a login token)",
    )
    args = parser.parse_args()
    build_server(args.server, args.token).run()

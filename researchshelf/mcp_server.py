"""MCP server exposing ResearchShelf to LLM agents.

A thin client over the REST API (the same philosophy as the connector
relay): it runs wherever the agent runs, authenticates with an API key
from Settings → API keys, and needs no database access. Connect it to
Claude or any MCP-capable tool:

    researchshelf-mcp --server http://your-server:8340 --token <api key>

The server also serves these tools itself at ``/mcp`` (Streamable HTTP;
see ``mcp_http``), so an MCP client can connect with a URL and an API key
and nothing installed.

Every action is scoped to what the key's user can already see and do.
"""

import argparse
import asyncio
import os
from collections.abc import Callable

import httpx

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:  # pragma: no cover - exercised only without the extra
    FastMCP = None

MISSING_MCP = (
    "The MCP extra is not installed. Run: pip install 'researchshelf[mcp]'"
)


INSTRUCTIONS = (
    "A self-hosted research-paper library. Use search_everything, "
    "search_papers or semantic_search to find papers, notes, highlights "
    "and manuscripts; read_paper_text to read a paper itself; "
    "get_paper_facts for its citation impact, one-line summary and "
    "retraction or correction notices; list_projects and get_project_brief "
    "to understand a research project; ask_papers for answers backed by "
    "quotes checked against the papers; link_to_passage to give the user a "
    "link that opens the reader at exact words; suggest_papers to propose "
    "new papers for a project's inbox; claims, the literature matrix and "
    "the notebook to record findings. Edits to papers (update_paper, "
    "set_paper_tags, batch_edit_papers) are kept in the library's edit "
    "history and can be undone with undo_edit. Read before you overwrite: "
    "write_note and update_manuscript replace text."
)


class _Bearer(httpx.Auth):
    """The caller's token, read per request (the hosted endpoint passes on
    the token each MCP request arrived with)."""

    def __init__(self, token_getter: Callable[[], str]):
        self.token_getter = token_getter

    def auth_flow(self, request: httpx.Request):
        request.headers["Authorization"] = f"Bearer {self.token_getter()}"
        yield request


def build_server(
    server_url: str,
    token: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    token_getter: Callable[[], str] | None = None,
    public_url: Callable[[], str] | None = None,
    **fastmcp_options,
) -> "FastMCP":
    """The tools, talking to the REST API at ``server_url``. ``token`` is
    a fixed API key (the command-line server); ``token_getter`` reads it per
    request instead. ``public_url`` gives the address users open the web
    app at, for links (default: ``server_url``)."""
    if FastMCP is None:
        raise RuntimeError(MISSING_MCP)
    mcp = FastMCP("researchshelf", instructions=INSTRUCTIONS, **fastmcp_options)
    client = httpx.AsyncClient(
        base_url=server_url,
        auth=_Bearer(token_getter or (lambda: token or "")),
        timeout=120,
        transport=transport,
    )

    def link(path: str) -> str:
        base = (public_url() if public_url else "") or server_url
        return base.rstrip("/") + path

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
        resp = await client.get(
            path, params={k: v for k, v in params.items() if v not in (None, "", [])}
        )
        return check(resp).json()

    async def send(method: str, path: str, body: object = None) -> object:
        resp = check(await client.request(method, path, json=body))
        return None if resp.status_code == 204 or not resp.content else resp.json()

    async def wait(job: dict, limit: float = 300) -> object:
        """Follow a background job (202 + poll) to its report."""
        waited = 0.0
        while True:
            current = await get(f"/api/jobs/{job['id']}")
            if current["status"] == "done":
                return current.get("report")
            if current["status"] == "failed":
                raise RuntimeError(f"ResearchShelf job failed: {current.get('error')}")
            if waited >= limit:
                raise RuntimeError("The job is still running; try again later")
            await asyncio.sleep(1.0)
            waited += 1.0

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

    # ------------------------------------------------------------ finding

    @mcp.tool()
    async def search_everything(query: str) -> list[dict]:
        """One search across everything the account can see: papers
        (metadata and full text), its own notes, highlights, projects and
        manuscripts. Each hit says what kind of thing it is and links to it."""
        return await get("/api/search/mine", q=query)

    @mcp.tool()
    async def semantic_search(
        query: str, library_id: int | None = None, limit: int = 15
    ) -> list[dict]:
        """Papers ranked by meaning rather than shared words, each with the
        passage that matched best. Needs the server's embedding model; only
        papers already indexed are found."""
        return await get("/api/search/semantic", q=query, library_id=library_id, limit=limit)

    @mcp.tool()
    async def similar_papers(paper_id: int, limit: int = 8) -> list[dict]:
        """Papers on the account's shelves closest in meaning to this one."""
        return await get(f"/api/papers/{paper_id}/similar", limit=limit)

    @mcp.tool()
    async def ask_papers(
        question: str, paper_id: int | None = None, project_id: int | None = None
    ) -> dict:
        """Answer a question from one paper's text (paper_id) or across a
        project's papers (project_id). Claims cite passages as [n]; each
        citation lists the quotes the server found word for word in that
        passage, with a link that opens the reader at them. [n?] marks a
        claim whose quote was not in the passage: treat it as unverified.
        abstained: true means the papers don't answer the question. Uses the
        server's writing-assistant model."""
        if (paper_id is None) == (project_id is None):
            raise RuntimeError("Give exactly one of paper_id or project_id")
        path = (
            f"/api/papers/{paper_id}/ask" if paper_id is not None
            else f"/api/projects/{project_id}/ask"
        )
        report = await wait(await send("POST", path, {"question": question}))
        for cite in (report or {}).get("citations", []):
            for quote in cite.get("quotes", []):
                if quote.get("anchor_id"):
                    quote["link"] = link(
                        f"/papers/{cite['paper_id']}/read?anchor={quote['anchor_id']}"
                    )
        return report

    @mcp.tool()
    async def read_paper_text(
        paper_id: int, first_page: int = 1, last_page: int | None = None,
        max_chars: int = 30000,
    ) -> dict:
        """The paper's text extracted from its PDF, page by page (paragraphs
        rejoined), from first_page to last_page. Long papers are cut at
        max_chars: continue from next_page. Figures, tables and equations
        are only in the PDF."""
        pages = (await get(f"/api/papers/{paper_id}/text"))["pages"]
        out, used, next_page = [], 0, None
        for entry in pages:
            number = entry.get("page") or 1
            if number < first_page or (last_page is not None and number > last_page):
                continue
            text = "\n\n".join(entry["paragraphs"])
            if out and used + len(text) > max_chars:
                next_page = number
                break
            out.append(f"--- page {number} ---\n{text[:max_chars]}")
            used += len(text)
        return {
            "paper_id": paper_id,
            "pages": len(pages),
            "text": "\n\n".join(out) or "(No extractable text on these pages.)",
            "next_page": next_page,
        }

    @mcp.tool()
    async def link_to_passage(paper_id: int, quote: str, page: int | None = None) -> dict:
        """Find exact words in a paper and return a link that opens the
        reader at them, highlighted — for pointing the user to evidence.
        The quote must be in the paper's text (small differences in
        spacing, hyphenation and punctuation are fine; numbers must match)."""
        body = {"quote": quote}
        if page:
            body["page"] = page
        anchor = await send("POST", f"/api/papers/{paper_id}/anchors", body)
        return {
            "page": anchor["page"], "quote": anchor["quote"],
            "link": link(f"/papers/{paper_id}/read?anchor={anchor['id']}"),
        }

    @mcp.tool()
    async def get_paper_facts(paper_id: int) -> dict:
        """Open data about a paper, fetched if not yet known: citation count,
        field-weighted citation impact (FWCI, 1.0 = average for its field
        and year), citation percentile, Semantic Scholar's one-line summary,
        influential citations, a free full-text link, and every retraction,
        correction or expression of concern on record."""
        paper = await get(f"/api/papers/{paper_id}")
        facts: dict = {
            "retracted": paper.get("retracted", False),
            "notices": paper.get("notices", []),
        }
        ids = {"doi": paper.get("doi"), "arxiv_id": paper.get("arxiv_id")}
        if not (ids["doi"] or ids["arxiv_id"]):
            facts["note"] = "No DOI or arXiv id, so there is no open data to look up."
            return facts
        work = await get("/api/scholarly", **ids)
        if work.get("pending"):
            try:
                await wait(await send("POST", "/api/scholarly/refresh",
                                      {k: v for k, v in ids.items() if v}), limit=60)
                work = await get("/api/scholarly", **ids)
            except RuntimeError as exc:
                facts["note"] = str(exc)
        facts.update({k: v for k, v in work.items() if k not in ("pending",)})
        return facts

    @mcp.tool()
    async def get_paper_summary(paper_id: int) -> dict:
        """The paper's stored model-written summary (TL;DR, contributions,
        methods, results, limitations), or summary: null if none yet."""
        status = await get(f"/api/papers/{paper_id}/summary")
        return {k: status.get(k) for k in ("summary", "model", "created_at")}

    # ------------------------------------------------------------ reading

    @mcp.tool()
    async def list_highlights(paper_id: int) -> list[dict]:
        """Everyone's highlights on a paper: page, quoted text, author,
        color, and the comment thread on each."""
        rows = await get(f"/api/papers/{paper_id}/annotations")
        return [
            {
                "id": a["id"], "page": a["page"], "quote": a.get("quote", ""),
                "kind": a.get("kind", "text"), "color": a.get("color"),
                "author": a["user"]["name"],
                "comments": [
                    {"author": c["user"]["name"], "content": c["content"]}
                    for c in a.get("comments", [])
                ],
            }
            for a in rows
        ]

    @mcp.tool()
    async def comment_on_highlight(annotation_id: int, content: str) -> dict:
        """Reply in a highlight's comment thread (visible to everyone who
        can see the paper)."""
        await send("POST", f"/api/annotations/{annotation_id}/comments", {"content": content})
        return {"commented": True}

    @mcp.tool()
    async def set_reading_status(paper_id: int, status: str) -> dict:
        """Set the account's reading status for a paper: unread, reading or read."""
        return await send("PUT", f"/api/papers/{paper_id}/reading-state", {"status": status})

    @mcp.tool()
    async def set_paper_tags(paper_id: int, tags: list[str]) -> dict:
        """Replace a paper's tags (read them with get_paper first). Undoable
        with undo_edit."""
        return await send("PUT", f"/api/papers/{paper_id}/tags", {"tags": tags})

    # ------------------------------------------------------------ editing

    @mcp.tool()
    async def update_paper(
        paper_id: int,
        title: str | None = None,
        authors: list[str] | None = None,
        year: int | None = None,
        venue: str | None = None,
        doi: str | None = None,
        arxiv_id: str | None = None,
        abstract: str | None = None,
        item_type: str | None = None,
    ) -> dict:
        """Correct a paper's details; only the arguments given change. The
        change goes into the library's edit history and can be undone with
        undo_edit. item_type is one of article, conference, preprint, book,
        chapter, thesis, report, dataset, software, webpage, talk, other."""
        body = {k: v for k, v in {
            "title": title, "authors": authors, "year": year, "venue": venue, "doi": doi,
            "arxiv_id": arxiv_id, "abstract": abstract, "item_type": item_type,
        }.items() if v is not None}
        if not body:
            raise RuntimeError("Give at least one field to change")
        return await send("PATCH", f"/api/papers/{paper_id}", body)

    @mcp.tool()
    async def batch_edit_papers(
        library_id: int,
        paper_ids: list[int],
        venue: str | None = None,
        year: int | None = None,
        item_type: str | None = None,
        add_tags: list[str] | None = None,
        remove_tags: list[str] | None = None,
        add_to_collection: int | None = None,
        remove_from_collection: int | None = None,
    ) -> dict:
        """Change many papers of one library at once, as a single edit that
        undo_edit reverses in one step: set the venue, year or item type,
        add or remove tags, add to or remove from a collection (by id)."""
        values = {k: v for k, v in {"venue": venue, "year": year, "item_type": item_type}
                  .items() if v is not None}
        body = {"paper_ids": paper_ids, "set": values,
                "add_tags": add_tags or [], "remove_tags": remove_tags or [],
                "add_to_collection": add_to_collection,
                "remove_from_collection": remove_from_collection}
        return await send("POST", f"/api/libraries/{library_id}/papers/batch", body)

    @mcp.tool()
    async def list_edit_history(library_id: int, limit: int = 20) -> list[dict]:
        """Recent edits to a library's papers (details, tags, collections,
        batch edits, merges), newest first, with who made them and whether
        each can still be undone or redone."""
        return await get(f"/api/libraries/{library_id}/operations", limit=limit)

    @mcp.tool()
    async def undo_edit(library_id: int, operation_id: int | None = None) -> dict:
        """Undo an edit: this account's latest in the library, or the one
        with operation_id from list_edit_history. Refused, with the reason,
        when someone has changed those fields since."""
        path = (f"/api/operations/{operation_id}/undo" if operation_id
                else f"/api/libraries/{library_id}/undo")
        return await send("POST", path)

    @mcp.tool()
    async def add_flashcards(paper_id: int, cards: list[dict]) -> dict:
        """Add study flashcards on a paper for the account; each card is
        {"front": question, "back": answer}. They join its spaced-repetition
        reviews."""
        made = 0
        for card in cards:
            await send("POST", "/api/me/flashcards", {
                "front": card.get("front", ""), "back": card.get("back", ""),
                "paper_id": paper_id,
            })
            made += 1
        return {"created": made}

    # ------------------------------------------------------------ projects

    @mcp.tool()
    async def add_paper_to_project(project_id: int, paper_id: int) -> dict:
        """Collect a paper (already in a library) into a project."""
        await send("PUT", f"/api/projects/{project_id}/papers/{paper_id}")
        return {"added": True}

    @mcp.tool()
    async def list_project_inbox(project_id: int, status: str = "pending") -> list[dict]:
        """A project's suggested papers: pending (the inbox), accepted or dismissed."""
        return await get(f"/api/projects/{project_id}/suggestions", status_filter=status)

    @mcp.tool()
    async def get_citation_gaps(project_id: int) -> list[dict]:
        """Works the project's papers cite that none of the account's
        libraries hold yet, most-cited first: candidates to read next."""
        return await get(f"/api/projects/{project_id}/gaps")

    @mcp.tool()
    async def list_claims(project_id: int) -> list[dict]:
        """The project's claim ledger: each claim with the highlights and
        papers that support or contradict it."""
        return await get(f"/api/projects/{project_id}/claims")

    @mcp.tool()
    async def add_claim(project_id: int, text: str) -> dict:
        """Record a claim (an assertion the project is testing) in its ledger."""
        return await send("POST", f"/api/projects/{project_id}/claims", {"text": text})

    @mcp.tool()
    async def add_claim_evidence(
        project_id: int, claim_id: int, stance: str,
        paper_id: int | None = None, annotation_id: int | None = None,
    ) -> dict:
        """Link evidence to a claim: a whole paper (paper_id) or a
        highlight (annotation_id), with stance supports or contradicts."""
        return await send(
            "POST", f"/api/projects/{project_id}/claims/{claim_id}/evidence",
            {"stance": stance, "paper_id": paper_id, "annotation_id": annotation_id},
        )

    @mcp.tool()
    async def get_literature_matrix(project_id: int) -> dict:
        """The project's literature matrix: columns (what is compared) and
        one row per paper with its cell values."""
        return await get(f"/api/projects/{project_id}/matrix")

    @mcp.tool()
    async def set_matrix_cell(project_id: int, paper_id: int, column_id: int, value: str) -> dict:
        """Fill one cell of the literature matrix (e.g. a paper's dataset or
        sample size). Read the matrix first for column ids."""
        await send("PUT", f"/api/projects/{project_id}/matrix/cells",
                   {"paper_id": paper_id, "column_id": column_id, "value": value})
        return {"saved": True}

    # ------------------------------------------------------------ notebook

    @mcp.tool()
    async def list_notebook(project_id: int | None = None, query: str = "") -> list[dict]:
        """Research-notebook entries the account can read, newest first:
        one project's (project_id) or the account's own; query filters text."""
        return await get("/api/notebook", project_id=project_id, q=query,
                         scope=None if project_id else "mine")

    @mcp.tool()
    async def add_notebook_entry(
        body_md: str, title: str = "", kind: str = "note", project_id: int | None = None,
    ) -> dict:
        """Write a notebook entry (kind: note, reading, experiment, meeting
        or idea). With project_id it is shared with that project's members.
        Link papers as /papers/<id> to make them show up on the paper."""
        return await send("POST", "/api/notebook", {
            "title": title, "body_md": body_md, "kind": kind, "project_id": project_id,
        })

    @mcp.tool()
    async def list_project_tasks(project_id: int) -> list[dict]:
        """The project's task board: each task's title, status (todo, doing,
        done), assignee, due date and linked paper."""
        return await get(f"/api/projects/{project_id}/tasks")

    @mcp.tool()
    async def add_project_task(
        project_id: int, title: str, notes: str = "", due: str = "",
        paper_id: int | None = None,
    ) -> dict:
        """Add a task to the project's board (due as YYYY-MM-DD). Needs
        editor rights on the project."""
        return await send("POST", f"/api/projects/{project_id}/tasks", {
            "title": title, "notes": notes, "due": due, "paper_id": paper_id,
        })

    @mcp.tool()
    async def list_meta_analyses(project_id: int) -> dict:
        """The project's meta-analyses: measure, groups, each study's inputs
        and effect (or what is missing), the pooled result, and the papers
        that can be added as studies."""
        return await get(f"/api/projects/{project_id}/meta-analyses")

    @mcp.tool()
    async def set_meta_study(
        analysis_id: int, paper_id: int, inputs: dict, label: str = "",
    ) -> dict:
        """Enter one study's data in a meta-analysis (needs editor rights).
        inputs, by the analysis's measure: continuous (md, smd) mean1, sd1,
        n1, mean2, sd2, n2; binary (or, rr) events1, n1, events2, n2; or a
        reported effect with its 95% CI: mode="estimate", estimate, lower,
        upper (ratios as ratios). Group 1 is the analysis's group1."""
        return await send("PUT", f"/api/meta-analyses/{analysis_id}/studies/{paper_id}", {
            "label": label, "inputs": inputs,
        })

    # ------------------------------------------------------------ writing

    @mcp.tool()
    async def list_manuscripts() -> list[dict]:
        """The account's manuscripts (LaTeX or rich-text drafts)."""
        return await get("/api/manuscripts")

    @mcp.tool()
    async def get_manuscript(manuscript_id: int) -> dict:
        """A manuscript's text and settings."""
        return await get(f"/api/manuscripts/{manuscript_id}")

    @mcp.tool()
    async def update_manuscript(manuscript_id: int, content: str) -> dict:
        """Replace a manuscript's text. Read it first — this overwrites; the
        previous text stays in the manuscript's version history."""
        result = await send("PATCH", f"/api/manuscripts/{manuscript_id}", {"content": content})
        return {"saved": True, "updated_at": (result or {}).get("updated_at")}

    @mcp.tool()
    async def suggest_citations(manuscript_id: int, passage: str, limit: int = 8) -> dict:
        """Papers worth citing in a passage of the manuscript, each with its
        citekey and why it surfaced."""
        return await send("POST", f"/api/manuscripts/{manuscript_id}/suggest-citations",
                          {"text": passage, "limit": limit})

    @mcp.tool()
    async def audit_manuscript(manuscript_id: int) -> dict:
        """Pre-submission check: unresolved citation keys, cited papers that
        were retracted or superseded, and project papers never cited."""
        return await get(f"/api/manuscripts/{manuscript_id}/audit")

    # ------------------------------------------------------------ keeping up

    @mcp.tool()
    async def get_for_you(kind: str = "") -> list[dict]:
        """The account's For you feed: new work by followed authors
        (author), papers citing watched papers (citation) and
        recommendations (recommended). kind filters; empty lists all."""
        return await get("/api/me/alerts", kind=kind)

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

"""Zotero connector relay.

The official Zotero browser extension talks to a local HTTP server on
127.0.0.1:23119. This relay implements enough of that protocol to receive
captures — item metadata via /connector/saveItems, PDF bytes via
/connector/saveAttachment — and forwards them into a ResearchShelf library
over its normal REST API. Run it on the machine where the browser runs:

    researchshelf-connector --server http://your-server:8340 \
        --token <bearer token> --library <library id>

Captures without a PDF attachment become metadata-only entries (attach the
PDF later from the paper page); snapshot HTML is acknowledged but not
stored.
"""

import argparse
import contextlib
import json
import os
import re
import uuid

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

ZOTERO_VERSION = "5.0.156"
API_VERSION = "3"

ARXIV_URL_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})", re.IGNORECASE)
YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")


def build_app(
    server: str,
    token: str,
    library_id: int,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    app = FastAPI(title="ResearchShelf Zotero Connector Relay")
    app.state.sessions = {}
    client = httpx.AsyncClient(
        base_url=server,
        headers={"Authorization": f"Bearer {token}"},
        timeout=60,
        transport=transport,
    )

    @app.middleware("http")
    async def zotero_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Zotero-Version"] = ZOTERO_VERSION
        response.headers["X-Zotero-Connector-API-Version"] = API_VERSION
        return response

    def session(session_id: str) -> dict:
        return app.state.sessions.setdefault(
            session_id or uuid.uuid4().hex, {"items": {}, "tags": [], "papers": {}}
        )

    @app.get("/connector/ping")
    async def ping_get() -> HTMLResponse:
        return HTMLResponse(
            "<html><body>ResearchShelf connector relay is running.</body></html>"
        )

    @app.post("/connector/ping")
    async def ping_post() -> JSONResponse:
        return JSONResponse(
            {
                "prefs": {
                    "automaticSnapshots": False,
                    "downloadAssociatedFiles": True,
                    "reportActiveURL": False,
                }
            }
        )

    @app.post("/connector/getSelectedCollection")
    async def get_selected_collection() -> JSONResponse:
        name = "ResearchShelf"
        try:
            resp = await client.get(f"/api/libraries/{library_id}")
            resp.raise_for_status()
            name = resp.json()["name"]
        except Exception:
            pass
        return JSONResponse(
            {
                "libraryID": library_id,
                "libraryName": name,
                "libraryEditable": True,
                "filesEditable": True,
                "editable": True,
                "id": None,
                "name": name,
                "targets": [
                    {
                        "id": f"L{library_id}",
                        "name": name,
                        "level": 0,
                        "filesEditable": True,
                    }
                ],
            }
        )

    @app.post("/connector/saveItems")
    async def save_items(request: Request) -> JSONResponse:
        body = await request.json()
        state = session(body.get("sessionID", ""))
        for index, item in enumerate(body.get("items", [])):
            state["items"][str(item.get("id", index))] = item
        return JSONResponse({}, status_code=201)

    @app.post("/connector/saveAttachment")
    async def save_attachment(request: Request) -> JSONResponse:
        metadata = json.loads(request.headers.get("X-Metadata", "{}"))
        content = await request.body()
        content_type = request.headers.get("Content-Type", "")
        if "pdf" not in content_type.lower() and not content.startswith(b"%PDF"):
            return JSONResponse({}, status_code=201)  # ignore non-PDF attachments

        state = session(metadata.get("sessionID", ""))
        item = state["items"].get(str(metadata.get("parentItemID", "")))
        paper = await _upload_pdf(client, library_id, content, metadata, item)
        if paper is not None and item is not None:
            state["papers"][str(metadata.get("parentItemID"))] = paper["id"]
            await _apply_item_metadata(client, paper, item, state["tags"])
        return JSONResponse({}, status_code=201)

    @app.post("/connector/saveStandaloneAttachment")
    async def save_standalone_attachment(request: Request) -> JSONResponse:
        metadata = json.loads(request.headers.get("X-Metadata", "{}"))
        content = await request.body()
        if not content.startswith(b"%PDF"):
            return JSONResponse({"canRecognize": False}, status_code=201)
        await _upload_pdf(client, library_id, content, metadata, None)
        return JSONResponse({"canRecognize": False}, status_code=201)

    @app.post("/connector/saveSnapshot")
    @app.post("/connector/saveSingleFile")
    async def save_snapshot(request: Request) -> JSONResponse:
        """Page snapshots become an attachment on the captured paper — the
        page as you saw it, next to the PDF. Best effort: a snapshot that
        arrives before its paper exists is skipped."""
        body = await request.json()
        state = session(body.get("sessionID", ""))
        html = body.get("snapshotContent") or ""
        paper_id = None
        for key, item in state["items"].items():
            if item.get("url") == body.get("url") and key in state["papers"]:
                paper_id = state["papers"][key]
                break
        if paper_id is None and len(state["papers"]) == 1:
            paper_id = next(iter(state["papers"].values()))
        if html and paper_id is not None:
            with contextlib.suppress(Exception):
                await client.post(
                    f"/api/papers/{paper_id}/attachments",
                    files={"files": ("snapshot.html", html.encode(), "text/html")},
                )
        return JSONResponse({}, status_code=201)

    @app.post("/connector/updateSession")
    async def update_session(request: Request) -> JSONResponse:
        body = await request.json()
        state = session(body.get("sessionID", ""))
        tags = body.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        state["tags"] = tags
        for item_key, paper_id in state["papers"].items():
            item = state["items"].get(item_key, {})
            await _put_tags(client, paper_id, _item_tags(item) + tags)
        return JSONResponse({})

    @app.post("/connector/sessionProgress")
    async def session_progress(request: Request) -> JSONResponse:
        body = await request.json()
        state = session(body.get("sessionID", ""))
        # Items that declare no PDF attachment (abstract-only pages,
        # paywalled captures) become metadata-only entries rather than
        # being dropped. Items expecting a PDF are left for saveAttachment
        # — sessionProgress is polled while attachments are still in
        # flight, so guessing earlier would create duplicates.
        done = state.setdefault("fileless_done", set())
        for key, item in state["items"].items():
            if key in state["papers"] or key in done or _expects_pdf(item):
                continue
            done.add(key)
            paper_id = await _create_fileless(client, library_id, item)
            if paper_id is not None:
                state["papers"][key] = paper_id
                tags = _item_tags(item) + state["tags"]
                if tags:
                    await _put_tags(client, paper_id, tags)
        items = [
            {
                "id": key,
                "title": item.get("title", ""),
                "itemType": item.get("itemType", "journalArticle"),
                "progress": 100,
            }
            for key, item in state["items"].items()
        ]
        return JSONResponse({"items": items, "done": True})

    @app.post("/connector/hasAttachmentResolvers")
    async def has_attachment_resolvers() -> JSONResponse:
        return JSONResponse(False)

    @app.post("/connector/getRecognizedItem")
    async def get_recognized_item() -> Response:
        return Response(status_code=204)

    @app.post("/connector/delaySync")
    async def delay_sync() -> JSONResponse:
        return JSONResponse({})

    @app.post("/connector/proxies")
    @app.post("/connector/getClientHostnames")
    async def empty_list() -> JSONResponse:
        return JSONResponse([])

    return app


async def _upload_pdf(
    client: httpx.AsyncClient,
    library_id: int,
    content: bytes,
    metadata: dict,
    item: dict | None,
) -> dict | None:
    """Upload PDF bytes as a new paper; returns the paper or None (duplicate
    or failure)."""
    title = (item or {}).get("title") or metadata.get("title") or "capture"
    filename = re.sub(r"[^\w.\- ]", "_", title)[:120].strip() or "capture"
    resp = await client.post(
        f"/api/libraries/{library_id}/upload",
        files={"files": (f"{filename}.pdf", content, "application/pdf")},
    )
    resp.raise_for_status()
    report = resp.json()
    return report["added"][0] if report["added"] else None


def _expects_pdf(item: dict) -> bool:
    return any(
        "pdf" in (att.get("mimeType") or "").lower()
        for att in item.get("attachments", [])
    )


async def _create_fileless(
    client: httpx.AsyncClient, library_id: int, item: dict
) -> int | None:
    """Create a metadata-only entry from a translator item. Returns the
    paper id, or None (duplicate or failure)."""
    if not item.get("title"):
        return None
    authors = [
        " ".join(p for p in (c.get("firstName"), c.get("lastName")) if p)
        for c in item.get("creators", [])
    ]
    year_match = YEAR_RE.search(item.get("date") or "")
    arxiv_match = ARXIV_URL_RE.search(item.get("url") or "")
    try:
        resp = await client.post(
            f"/api/libraries/{library_id}/papers",
            json={
                "title": item["title"],
                "authors": [a for a in authors if a],
                "year": int(year_match.group()) if year_match else None,
                "venue": item.get("publicationTitle")
                or item.get("proceedingsTitle")
                or item.get("conferenceName"),
                "doi": item.get("DOI") or None,
                "arxiv_id": arxiv_match.group(1) if arxiv_match else None,
                "abstract": item.get("abstractNote") or None,
            },
        )
        if resp.status_code == 409:
            return None
        resp.raise_for_status()
        return resp.json()["id"]
    except Exception:
        return None


def _item_tags(item: dict) -> list[str]:
    tags = []
    for entry in item.get("tags", []):
        name = entry.get("tag") if isinstance(entry, dict) else entry
        if name:
            tags.append(str(name))
    return tags


async def _apply_item_metadata(
    client: httpx.AsyncClient, paper: dict, item: dict, session_tags: list[str]
) -> None:
    """Overwrite extracted metadata with what the connector's translator
    captured — translator metadata is usually the cleaner source."""
    authors = [
        " ".join(p for p in (c.get("firstName"), c.get("lastName")) if p)
        for c in item.get("creators", [])
    ]
    year_match = YEAR_RE.search(item.get("date") or "")
    arxiv_match = ARXIV_URL_RE.search(item.get("url") or "")
    patch = {
        "title": item.get("title") or paper["title"],
        "authors": [a for a in authors if a] or paper["authors"],
        "year": int(year_match.group()) if year_match else paper["year"],
        "venue": item.get("publicationTitle")
        or item.get("proceedingsTitle")
        or item.get("conferenceName")
        or paper["venue"],
        "doi": item.get("DOI") or paper["doi"],
        "arxiv_id": arxiv_match.group(1) if arxiv_match else paper["arxiv_id"],
        "abstract": item.get("abstractNote") or paper["abstract"],
    }
    await client.patch(f"/api/papers/{paper['id']}", json=patch)
    tags = _item_tags(item) + session_tags
    if tags:
        await _put_tags(client, paper["id"], tags)


async def _put_tags(client: httpx.AsyncClient, paper_id: int, tags: list[str]) -> None:
    with contextlib.suppress(Exception):
        await client.put(f"/api/papers/{paper_id}/tags", json={"tags": tags})


def run() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(
        description="Relay Zotero browser-connector captures into ResearchShelf."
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
        help="Bearer token from POST /api/auth/login",
    )
    parser.add_argument(
        "--library",
        type=int,
        default=int(os.environ.get("RESEARCHSHELF_LIBRARY", "0")) or None,
        required=os.environ.get("RESEARCHSHELF_LIBRARY") is None,
        help="Target library id",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=23119)
    args = parser.parse_args()

    app = build_app(args.server, args.token, args.library)
    uvicorn.run(app, host=args.host, port=args.port)

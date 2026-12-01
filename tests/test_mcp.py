import json
from pathlib import Path

import httpx
import pytest
from conftest import make_text_pdf
from fastapi.testclient import TestClient

from researchshelf import mcp_server
from researchshelf.config import Settings
from researchshelf.main import create_app

# The sidecar degrades to a friendly error without the mcp extra; the suite
# skips rather than failing, the same way the LaTeX tests skip without an
# engine.
pytestmark = pytest.mark.skipif(
    mcp_server.FastMCP is None, reason="the mcp extra is not installed"
)


@pytest.fixture
def mcp_setup(tmp_path: Path):
    server_app = create_app(Settings(data_dir=tmp_path / "data", crossref_enabled=False))
    server = TestClient(server_app)
    server.post(
        "/api/auth/register",
        json={"email": "a@lab.edu", "name": "A", "password": "secret123"},
    )
    token = server.post(
        "/api/auth/login", json={"email": "a@lab.edu", "password": "secret123"}
    ).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    folder = tmp_path / "papers"
    make_text_pdf(
        folder / "reformer.pdf", "Reformer", "LSH attention reduces the quadratic cost."
    )
    library = server.post(
        "/api/libraries",
        json={"name": "Agent Library", "folder_path": str(folder)},
        headers=headers,
    ).json()
    job = server.post(f"/api/libraries/{library['id']}/scan", headers=headers).json()
    from conftest import wait_job

    wait_job(server, token, job)

    mcp = mcp_server.build_server(
        "http://testserver", token, transport=httpx.ASGITransport(app=server_app)
    )
    return mcp, server, headers, library["id"]


def unwrap(result):
    """FastMCP returns (content blocks, structured result); prefer the
    structured value, which round-trips lists and dicts intact."""
    if isinstance(result, tuple):
        content, structured = result
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]
        if structured:
            return structured
        result = content
    text = "".join(block.text for block in result)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


@pytest.mark.anyio
async def test_tools_cover_library_workflow(mcp_setup):
    mcp, server, headers, library_id = mcp_setup

    tools = {t.name for t in await mcp.list_tools()}
    assert {
        "list_libraries", "search_papers", "get_paper", "get_project_brief",
        "suggest_papers", "add_paper_by_identifier", "create_paper_entry",
        "read_note", "write_note", "set_paper_references",
    } <= tools

    libraries = unwrap(await mcp.call_tool("list_libraries", {}))
    assert [lib["name"] for lib in libraries] == ["Agent Library"]

    papers = unwrap(
        await mcp.call_tool(
            "search_papers", {"library_id": library_id, "query": "quadratic"}
        )
    )
    assert len(papers) == 1
    paper_id = papers[0]["id"]
    assert "quadratic" in (papers[0].get("snippet") or "")

    unwrap(await mcp.call_tool(
        "write_note", {"paper_id": paper_id, "content_md": "Compare against Linformer."}
    ))
    assert unwrap(await mcp.call_tool("read_note", {"paper_id": paper_id})) == (
        "Compare against Linformer."
    )

    result = unwrap(await mcp.call_tool(
        "set_paper_references",
        {"paper_id": paper_id, "references": [{"doi": "10.5555/attention", "title": "Attention"}]},
    ))
    assert result == {"stored": 1}


@pytest.mark.anyio
async def test_tools_cover_project_workflow(mcp_setup):
    mcp, server, headers, library_id = mcp_setup
    project = server.post(
        "/api/projects",
        json={"name": "Efficient Attention", "keywords": "sparse attention",
              "description_md": "Survey of sub-quadratic attention."},
        headers=headers,
    ).json()

    brief = unwrap(await mcp.call_tool("get_project_brief", {"project_id": project["id"]}))
    assert "Efficient Attention" in brief
    assert "sparse attention" in brief

    report = unwrap(await mcp.call_tool(
        "suggest_papers",
        {"project_id": project["id"], "suggestions": [
            {"title": "Linformer", "arxiv_id": "2006.04768",
             "source": "claude", "reason": "Linear attention is in scope."},
        ]},
    ))
    assert report["added"] == 1
    # Idempotent: same suggestion again is a duplicate.
    report = unwrap(await mcp.call_tool(
        "suggest_papers",
        {"project_id": project["id"], "suggestions": [
            {"title": "Linformer", "arxiv_id": "2006.04768", "source": "claude"},
        ]},
    ))
    assert report == {"added": 0, "duplicates": 1}


@pytest.mark.anyio
async def test_fileless_creation_and_friendly_resolver_errors(mcp_setup):
    mcp, server, headers, library_id = mcp_setup

    entry = unwrap(await mcp.call_tool(
        "create_paper_entry",
        {"library_id": library_id, "title": "Paywalled Classic",
         "authors": ["Grace Hopper"], "doi": "10.9999/closed", "tags": ["classics"]},
    ))
    assert entry["file_path"] == ""
    duplicate = unwrap(await mcp.call_tool(
        "create_paper_entry",
        {"library_id": library_id, "title": "Same", "doi": "10.9999/closed"},
    ))
    assert duplicate["added"] is False

    # Bad identifier surfaces the API's message as a tool error, not a crash.
    with pytest.raises(Exception) as excinfo:
        await mcp.call_tool(
            "add_paper_by_identifier",
            {"library_id": library_id, "identifier": "not an identifier"},
        )
    assert "DOI" in str(excinfo.value)


@pytest.mark.anyio
async def test_reading_order_tool(mcp_setup):
    mcp, server, headers, library_id = mcp_setup
    paper = server.get(f"/api/libraries/{library_id}/papers", headers=headers).json()[0]
    project = server.post("/api/projects", json={"name": "Order"}, headers=headers).json()
    server.put(f"/api/projects/{project['id']}/papers/{paper['id']}", headers=headers)

    result = unwrap(await mcp.call_tool("get_reading_order", {"project_id": project["id"]}))
    assert [item["title"] for item in result["queue"]] == ["Reformer"]
    assert result["basis"] == "year"
    assert result["suggest_fetch"] is True

    with pytest.raises(Exception) as excinfo:
        await mcp.call_tool("get_reading_order", {"project_id": 9999})
    assert "404" in str(excinfo.value)


@pytest.fixture
def anyio_backend():
    return "asyncio"

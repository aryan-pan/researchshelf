import json
from pathlib import Path

import httpx
import pytest
from conftest import make_text_pdf
from fastapi.testclient import TestClient

from researchshelf import llm, mcp_server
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


@pytest.mark.anyio
async def test_research_tools(mcp_setup, monkeypatch):
    mcp, server, headers, library_id = mcp_setup
    tools = {t.name for t in await mcp.list_tools()}
    assert {
        "search_everything", "semantic_search", "similar_papers", "ask_papers",
        "list_highlights", "comment_on_highlight", "list_claims", "add_claim_evidence",
        "get_literature_matrix", "set_matrix_cell", "add_notebook_entry",
        "update_manuscript", "audit_manuscript", "get_for_you", "add_flashcards",
    } <= tools
    paper = server.get(f"/api/libraries/{library_id}/papers", headers=headers).json()[0]
    pid = paper["id"]

    hits = unwrap(await mcp.call_tool("search_everything", {"query": "quadratic"}))
    assert any(h.get("title") == "Reformer" for h in hits)

    unwrap(await mcp.call_tool("set_reading_status", {"paper_id": pid, "status": "reading"}))
    unwrap(await mcp.call_tool("set_paper_tags", {"paper_id": pid, "tags": ["attention"]}))
    assert server.get(f"/api/papers/{pid}/tags", headers=headers).json() == ["attention"]

    annotation = server.post(f"/api/papers/{pid}/annotations", json={
        "page": 1, "rects": [[0.1, 0.1, 0.5, 0.2]], "quote": "LSH attention",
    }, headers=headers).json()
    unwrap(await mcp.call_tool("comment_on_highlight", {
        "annotation_id": annotation["id"], "content": "Hashing trades accuracy for speed.",
    }))
    [mark] = unwrap(await mcp.call_tool("list_highlights", {"paper_id": pid}))
    assert mark["quote"] == "LSH attention" and mark["comments"][0]["author"] == "A"

    project = server.post("/api/projects", json={"name": "Attention"}, headers=headers).json()
    unwrap(await mcp.call_tool("add_paper_to_project", {"project_id": project["id"], "paper_id": pid}))
    claim = unwrap(await mcp.call_tool("add_claim", {
        "project_id": project["id"], "text": "LSH attention is sub-quadratic.",
    }))
    unwrap(await mcp.call_tool("add_claim_evidence", {
        "project_id": project["id"], "claim_id": claim["id"], "stance": "supports",
        "annotation_id": annotation["id"],
    }))
    [ledger] = unwrap(await mcp.call_tool("list_claims", {"project_id": project["id"]}))
    unwrap(await mcp.call_tool("add_project_task", {
        "project_id": project["id"], "title": "Benchmark LSH", "paper_id": pid,
    }))
    [task] = unwrap(await mcp.call_tool("list_project_tasks", {"project_id": project["id"]}))
    assert task["title"] == "Benchmark LSH" and task["paper"]["id"] == pid
    analysis = server.post(f"/api/projects/{project['id']}/meta-analyses",
                           json={"name": "Speed", "measure": "md"}, headers=headers).json()
    unwrap(await mcp.call_tool("set_meta_study", {
        "analysis_id": analysis["id"], "paper_id": pid,
        "inputs": {"mean1": 2, "sd1": 1, "n1": 20, "mean2": 1, "sd2": 1, "n2": 20},
    }))
    [meta] = unwrap(await mcp.call_tool("list_meta_analyses",
                                        {"project_id": project["id"]}))["analyses"]
    assert meta["studies"][0]["estimate"] == 1 and meta["pooled"]["k"] == 1
    assert ledger["text"] == "LSH attention is sub-quadratic." and len(ledger["evidence"]) == 1

    column = server.post(f"/api/projects/{project['id']}/matrix/columns",
                         json={"name": "Complexity"}, headers=headers).json()
    unwrap(await mcp.call_tool("set_matrix_cell", {
        "project_id": project["id"], "paper_id": pid, "column_id": column["id"],
        "value": "O(n log n)",
    }))
    matrix = unwrap(await mcp.call_tool("get_literature_matrix", {"project_id": project["id"]}))
    assert "O(n log n)" in json.dumps(matrix)

    entry = unwrap(await mcp.call_tool("add_notebook_entry", {
        "body_md": f"Compared [Reformer](/papers/{pid}) with Linformer.", "title": "Day 1",
        "project_id": project["id"],
    }))
    assert entry["title"] == "Day 1"
    listed = unwrap(await mcp.call_tool("list_notebook", {"project_id": project["id"]}))
    assert [e["title"] for e in listed] == ["Day 1"]

    manuscript = server.post("/api/manuscripts", json={"name": "Survey"}, headers=headers).json()
    unwrap(await mcp.call_tool("update_manuscript", {
        "manuscript_id": manuscript["id"], "content": "Hashing helps \\cite{missing2020}.",
    }))
    assert "Hashing helps" in unwrap(await mcp.call_tool(
        "get_manuscript", {"manuscript_id": manuscript["id"]}))["content"]
    audit = unwrap(await mcp.call_tool("audit_manuscript", {"manuscript_id": manuscript["id"]}))
    assert "missing2020" in json.dumps(audit)

    made = unwrap(await mcp.call_tool("add_flashcards", {"paper_id": pid, "cards": [
        {"front": "What does LSH attention reduce?", "back": "The quadratic cost."},
    ]}))
    assert made == {"created": 1}
    assert unwrap(await mcp.call_tool("get_for_you", {})) == []

    server.put("/api/server-settings", json={"llm_provider": "ollama", "llm_model": "m"},
               headers=headers)
    monkeypatch.setattr(llm, "complete", lambda conf, system, prompt: "It cuts cost [1].")
    answer = unwrap(await mcp.call_tool("ask_papers", {
        "question": "What does LSH attention reduce?", "paper_id": pid,
    }))
    assert answer["answer"].startswith("It cuts cost") and answer["grounded"] is True
    with pytest.raises(Exception, match="exactly one"):
        await mcp.call_tool("ask_papers", {"question": "Both?"})


@pytest.fixture
def anyio_backend():
    return "asyncio"

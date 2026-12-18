import hashlib
from pathlib import Path

from conftest import auth, make_text_pdf, scan, wait_job
from fastapi.testclient import TestClient
from test_api import create_library, create_member

from researchshelf import llm, semantic

VOCAB = ["sleep", "memory", "insomnia", "transformer", "attention", "language", "protein",
         "folding", "graph", "neural"]


def fake_embed(conf, texts):
    """Bag-of-topic-words vectors: texts about the same things point the same way."""
    out = []
    for text in texts:
        lower = text.lower()
        vec = [float(lower.count(word)) for word in VOCAB]
        digest = hashlib.sha256(lower.encode()).digest()
        vec.append(digest[0] / 2550)  # a little noise so no vector is all zeros
        out.append(vec)
    return out


class FakeChat:
    def __init__(self, reply):
        self.reply = reply
        self.prompts = []

    def __call__(self, conf, system, prompt):
        self.prompts.append(prompt)
        return self.reply


def _configure(client, admin, **values):
    conf = {"llm_provider": "ollama", "llm_model": "llama3.1:8b", **values}
    resp = client.put("/api/server-settings", json=conf, headers=auth(admin))
    assert resp.status_code == 200, resp.text


def _library(client, token, tmp_path):
    folder = tmp_path / "lib"
    folder.mkdir()
    make_text_pdf(folder / "sleep.pdf", "Sleep and Memory Consolidation",
                  "Sleep spindles predict memory consolidation in adults. Insomnia impairs "
                  "overnight memory gains by 23 percent.")
    make_text_pdf(folder / "attn.pdf", "Attention Is All You Need",
                  "The transformer relies on attention for language modelling without "
                  "recurrence. Attention heads attend to language structure.")
    make_text_pdf(folder / "fold.pdf", "Protein Folding with Neural Networks",
                  "Graph neural networks predict protein folding from sequence.")
    library_id = create_library(client, token, folder)
    scan(client, token, library_id)
    papers = client.get(f"/api/libraries/{library_id}/papers", headers=auth(token)).json()
    return library_id, {p["title"]: p["id"] for p in papers}


def test_status_and_chunking(client: TestClient, admin_token: str, tmp_path: Path):
    status = client.get("/api/semantic/status", headers=auth(admin_token)).json()
    assert status["search_ready"] is False and status["ask_ready"] is False
    assert "writing assistant" in status["ask_reason"]
    _configure(client, admin_token)
    status = client.get("/api/semantic/status", headers=auth(admin_token)).json()
    assert status["ask_ready"] is True and status["search_ready"] is False
    assert "embedding model" in status["search_reason"]

    text = ("Sentence one is here. " * 120).strip()
    parts = semantic.split_passages(text, size=300, overlap=50)
    assert len(parts) > 5 and all(len(p) <= 300 for p in parts)
    assert semantic.split_passages("short") == ["short"]


def test_index_search_similar(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(llm, "embed", fake_embed)
    library_id, ids = _library(client, admin_token, tmp_path)
    assert client.get(
        "/api/search/semantic", params={"q": "sleep"}, headers=auth(admin_token)
    ).status_code == 422
    _configure(client, admin_token, embedding_model="nomic-embed-text")

    job = client.post(f"/api/libraries/{library_id}/semantic-index", headers=auth(admin_token))
    assert job.status_code == 202, job.text
    report = wait_job(client, admin_token, job.json())
    assert report["indexed"] == 3 and report["failed"] == 0
    status = client.get("/api/semantic/status", headers=auth(admin_token)).json()
    assert (status["indexed"], status["total"]) == (3, 3)

    hits = client.get(
        "/api/search/semantic", params={"q": "how does insomnia affect memory"},
        headers=auth(admin_token),
    ).json()
    assert hits[0]["title"] == "Sleep and Memory Consolidation"
    assert "Insomnia" in hits[0]["passage"] or "memory" in hits[0]["passage"]

    similar = client.get(
        f"/api/papers/{ids['Attention Is All You Need']}/similar", headers=auth(admin_token)
    ).json()
    assert ids["Attention Is All You Need"] not in [s["paper_id"] for s in similar]
    assert len(similar) == 2

    # Re-indexing is a no-op; members of other libraries see nothing.
    again = wait_job(client, admin_token, client.post(
        f"/api/libraries/{library_id}/semantic-index", headers=auth(admin_token)
    ).json())
    assert again["total"] == 0
    stranger = create_member(client, admin_token, "s@lab.org")
    assert client.get(
        "/api/search/semantic", params={"q": "memory"}, headers=auth(stranger)
    ).json() == []
    assert client.get(
        f"/api/papers/{ids['Attention Is All You Need']}/similar", headers=auth(stranger)
    ).status_code == 404

    # Background indexing picks up new papers.
    new = client.post(
        f"/api/libraries/{library_id}/papers",
        json={"title": "Memory in sleep-deprived mice", "abstract": "Sleep loss and memory."},
        headers=auth(admin_token),
    ).json()
    sessionmaker = client.app.state.sessionmaker
    assert semantic.run_pending(sessionmaker, tmp_path) == 1
    hits = client.get(
        "/api/search/semantic", params={"q": "sleep memory"}, headers=auth(admin_token)
    ).json()
    assert new["id"] in [h["paper_id"] for h in hits[:2]]


def test_ask_paper_keyword_retrieval(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    _, ids = _library(client, admin_token, tmp_path)
    _configure(client, admin_token)
    prompts = []

    def chat(conf, system, prompt):
        prompts.append(prompt)
        n = next(
            block.split("]")[0].lstrip("[")
            for block in prompt.split("\n\n[")
            if "23 percent" in block
        )
        return f"Insomnia cuts overnight memory gains by 23 percent [{n}]. Also [9]."

    monkeypatch.setattr(llm, "complete", chat)
    paper_id = ids["Sleep and Memory Consolidation"]
    job = client.post(
        f"/api/papers/{paper_id}/ask", json={"question": "How much does insomnia hurt memory?"},
        headers=auth(admin_token),
    )
    assert job.status_code == 202, job.text
    report = wait_job(client, admin_token, job.json())
    assert report["method"] == "keyword" and report["grounded"] is True
    assert "[9]" not in report["answer"]
    [cite] = report["citations"]
    assert cite["paper_id"] == paper_id and cite["page"] == 1
    assert "23 percent" in cite["text"]
    assert "Attention" not in prompts[0]

    # Not configured → 422; stranger → 404.
    stranger = create_member(client, admin_token, "s2@lab.org")
    assert client.post(
        f"/api/papers/{paper_id}/ask", json={"question": "what?"}, headers=auth(stranger)
    ).status_code == 404


def test_ask_project_semantic(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(llm, "embed", fake_embed)
    library_id, ids = _library(client, admin_token, tmp_path)
    _configure(client, admin_token, embedding_model="emb")
    wait_job(client, admin_token, client.post(
        f"/api/libraries/{library_id}/semantic-index", headers=auth(admin_token)
    ).json())
    project_id = client.post(
        "/api/projects", json={"name": "P"}, headers=auth(admin_token)
    ).json()["id"]
    for pid in ids.values():
        client.put(f"/api/projects/{project_id}/papers/{pid}", headers=auth(admin_token))
    chat = FakeChat("Transformers use attention [1].")
    monkeypatch.setattr(llm, "complete", chat)
    report = wait_job(client, admin_token, client.post(
        f"/api/projects/{project_id}/ask",
        json={"question": "What does the transformer rely on for language?"},
        headers=auth(admin_token),
    ).json())
    assert report["method"] == "semantic" and report["scope"] == "project"
    assert report["citations"][0]["title"] == "Attention Is All You Need"

    def failing(conf, system, prompt):
        raise llm.LLMError("model down")

    monkeypatch.setattr(llm, "complete", failing)
    report = wait_job(client, admin_token, client.post(
        f"/api/projects/{project_id}/ask", json={"question": "anything at all?"},
        headers=auth(admin_token),
    ).json())
    assert report["error"] == "model down" and report["answer"] == ""


def test_embed_wire_formats(monkeypatch):
    calls = []

    def fake_post(url, payload, headers, timeout):
        calls.append((url, payload, headers))
        if url.endswith("/api/embed"):
            return {"embeddings": [[1, 2], [3, 4]]}
        return {"data": [{"embedding": [5, 6]}]}

    monkeypatch.setattr(llm, "_post_json", fake_post)
    conf = {"llm_provider": "ollama", "llm_model": "m", "embedding_model": "e",
            "llm_timeout": "30"}
    assert llm.embed(conf, ["a", "b"]) == [[1.0, 2.0], [3.0, 4.0]]
    conf = {"llm_provider": "openai_compatible", "llm_base_url": "http://h:1/v1",
            "llm_model": "m", "embedding_model": "e", "llm_api_key": "k", "llm_timeout": "30"}
    assert llm.embed(conf, ["a"]) == [[5.0, 6.0]]
    assert calls[1][0] == "http://h:1/v1/embeddings"
    assert calls[1][2]["Authorization"] == "Bearer k"


def test_deleting_a_paper_removes_its_passages_and_vectors(
    client: TestClient, admin_token: str, tmp_path: Path
):
    from researchshelf.models import PaperChunk, PaperVector

    _, ids = _library(client, admin_token, tmp_path)
    gone = ids["Sleep and Memory Consolidation"]
    with client.app.state.sessionmaker() as db:
        db.add(PaperChunk(paper_id=gone, idx=0, page=1, text="Sleep spindles."))
        db.add(PaperVector(paper_id=gone, model="m", vector=b"\x00\x00\x80?"))
        db.commit()
    assert client.delete(f"/api/papers/{gone}", headers=auth(admin_token)).status_code == 204
    with client.app.state.sessionmaker() as db:
        for model in (PaperChunk, PaperVector):
            assert db.query(model).filter(model.paper_id == gone).count() == 0, model.__name__

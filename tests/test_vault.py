import io
import zipfile
from pathlib import Path

from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_gaps import seed

from researchshelf.models import PaperReference


def test_vault_export(client: TestClient, admin_token: str, library_dir: Path):
    h = auth(admin_token)
    library_id, cited = seed(client, admin_token, library_dir)
    upload = client.post(f"/api/libraries/{library_id}/upload", files=[(
        "files", ("b.pdf", b"%PDF-1.4\n%%EOF", "application/pdf"))], headers=h).json()
    citing = upload["added"][0] if upload.get("added") else None
    if citing is None:
        citing = client.get(f"/api/libraries/{library_id}/papers", headers=h).json()[0]
    client.patch(f"/api/papers/{citing['id']}", json={
        "title": "Sparse: Attention [Revisited]", "authors": ["Kim Lee"], "year": 2024},
        headers=h)
    client.put(f"/api/papers/{citing['id']}/note", json={"content_md": "Builds on attention."},
               headers=h)
    client.post(f"/api/papers/{citing['id']}/annotations", json={
        "page": 3, "rects": [[0, 0, 1, 0.1]], "quote": "we sparsify\nthe heads",
        "comment": "key idea"}, headers=h)
    with client.app.state.sessionmaker() as db:
        db.add(PaperReference(paper_id=citing["id"], doi="10.5555/attention",
                              title="Attention Is All You Need"))
        db.commit()
    project = client.post("/api/projects", json={"name": "Efficient: attention",
                          "keywords": "sparsity, attention"}, headers=h).json()
    client.put(f"/api/projects/{project['id']}/papers/{cited['id']}", headers=h)
    client.post("/api/notebook", json={"title": "Reading", "entry_date": "2026-11-30",
                "body_md": f"Read [it](/papers/{citing['id']})."}, headers=h)

    report = wait_job(client, admin_token, client.post(
        "/api/me/export", json={"vault": True}, headers=h).json())
    assert report["vault_notes"] == 2
    archive = zipfile.ZipFile(io.BytesIO(client.get("/api/me/export/file", headers=h).content))
    names = archive.namelist()
    keys = client.get("/api/manuscripts/citekeys", headers=h).json()
    citing_key, cited_key = keys[str(citing["id"])], keys[str(cited["id"])]
    note = archive.read(f"vault/Papers/{citing_key}.md").decode()
    assert note.startswith("---\ntitle: \"Sparse: Attention [Revisited]\"\n")
    assert f"citekey: \"{citing_key}\"" in note and "  - \"Kim Lee\"" in note
    assert "## Notes\n\nBuilds on attention." in note
    assert "> we sparsify\n> the heads\n> — p. 3" in note and "**Admin:** key idea" in note
    assert f"## Cites\n\n- [[{cited_key}]]" in note
    cited_note = archive.read(f"vault/Papers/{cited_key}.md").decode()
    assert "Projects: [[Efficient attention]]" in cited_note
    project_note = archive.read("vault/Projects/Efficient attention.md").decode()
    assert f"- [[{cited_key}]]" in project_note and "  - \"sparsity\"" in project_note
    day = archive.read("vault/Notebook/2026-11-30.md").decode()
    assert f"Read [[{citing_key}|it]]." in day
    assert "vault/README.md" in names

    plain = wait_job(client, admin_token, client.post(
        "/api/me/export", json={}, headers=h).json())
    assert "vault_notes" not in plain

import io
import zipfile
from pathlib import Path

from conftest import auth, make_pdf, scan, wait_job
from fastapi.testclient import TestClient
from test_api import create_library, create_member
from test_zotero_import import build_zotero_dir

from researchshelf import refimport

BIB = r"""
% A comment line Mendeley adds
@string{neurips = "Advances in Neural Information Processing Systems"}

@inproceedings{vaswani2017,
  title     = {Attention Is {All} You Need},
  author    = {Vaswani, Ashish and Shazeer, Noam and others},
  booktitle = neurips,
  year      = 2017,
  month     = dec,
  keywords  = {transformers, attention},
  annote    = {Read for the reading group.},
}

@article{goedel,
  title   = "{\"U}ber formal unentscheidbare S{\"a}tze",
  author  = {G{\"o}del, Kurt},
  journal = {Monatshefte f{\"u}r Mathematik},
  year    = {1931},
  doi     = {https://doi.org/10.1007/BF01700692},
}

@misc{kaplan2020scaling,
  title         = {Scaling Laws for Neural Language Models},
  author        = {Jared Kaplan and Sam McCandlish},
  year          = {2020},
  eprint        = {2001.08361},
  archivePrefix = {arXiv},
}

@comment{ignored = {yes}}
"""

RIS = """TY  - JOUR
TI  - Deep Residual Learning for Image Recognition
AU  - He, Kaiming
AU  - Zhang, Xiangyu
PY  - 2016/06/01
JO  - CVPR
DO  - 10.1109/CVPR.2016.90
KW  - vision
KW  - resnets
N1  - Skip connections.
AB  - Deeper networks are harder to train.
ER  -

TY  - BOOK
TI  - Pattern Recognition and Machine Learning
AU  - Bishop, Christopher M.
PY  - 2006
PB  - Springer
ER  -
"""

CSL = """[
  {"id": "a", "type": "article-journal", "title": "Neural ODEs",
   "author": [{"given": "Ricky", "family": "Chen"}],
   "issued": {"date-parts": [[2018, 6]]}, "container-title": "NeurIPS",
   "URL": "https://arxiv.org/abs/1806.07366"}
]"""


def test_parse_bibtex():
    entries = refimport.parse_bibtex(BIB)
    assert [e.entry_type for e in entries] == ["inproceedings", "article", "misc"]
    vaswani, goedel, kaplan = entries
    assert vaswani.title == "Attention Is All You Need"
    assert vaswani.authors == ["Ashish Vaswani", "Noam Shazeer"]
    assert vaswani.venue == "Advances in Neural Information Processing Systems"
    assert vaswani.year == 2017
    assert vaswani.tags == ["transformers", "attention"]
    assert vaswani.note == "Read for the reading group."
    assert goedel.title == "Über formal unentscheidbare Sätze"
    assert goedel.authors == ["Kurt Gödel"]
    assert goedel.venue == "Monatshefte für Mathematik"
    assert goedel.doi == "10.1007/bf01700692"
    assert kaplan.arxiv_id == "2001.08361"
    assert kaplan.venue == "arXiv"


def test_parse_ris_and_csl():
    resnet, bishop = refimport.parse_ris(RIS)
    assert resnet.title == "Deep Residual Learning for Image Recognition"
    assert resnet.authors == ["Kaiming He", "Xiangyu Zhang"]
    assert resnet.year == 2016
    assert resnet.doi == "10.1109/cvpr.2016.90"
    assert resnet.tags == ["vision", "resnets"]
    assert resnet.note == "Skip connections."
    assert bishop.entry_type == "book" and bishop.venue == "Springer"

    (ode,) = refimport.parse_csl_json(CSL)
    assert ode.authors == ["Ricky Chen"] and ode.year == 2018
    assert ode.arxiv_id == "1806.07366"


def test_doi_is_not_mistaken_for_an_arxiv_id():
    (entry,) = refimport.parse_bibtex(
        "@article{x, title={T}, url={https://doi.org/10.1234/5678.12345}}"
    )
    assert entry.arxiv_id is None


def test_detect_format():
    assert refimport.detect_format("refs.bib", BIB) == "bibtex"
    assert refimport.detect_format("export.txt", RIS) == "ris"
    assert refimport.detect_format("library.json", CSL) == "csl-json"
    assert refimport.detect_format("mystery", "hello") is None


def _import(client: TestClient, token: str, library_id: int, name: str, body: str):
    resp = client.post(
        f"/api/libraries/{library_id}/import/references",
        files={"file": (name, body.encode(), "application/octet-stream")},
        headers=auth(token),
    )
    return resp


def test_reference_import_creates_entries_once(
    client: TestClient, admin_token: str, library_dir: Path
):
    library_id = create_library(client, admin_token, library_dir)
    resp = _import(client, admin_token, library_id, "refs.bib", BIB)
    assert resp.status_code == 202, resp.text
    report = wait_job(client, admin_token, resp.json())
    assert report == {"format": "bibtex", "added": 3, "duplicates": 0, "skipped": 0,
                      "error": ""}

    papers = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()
    vaswani = next(p for p in papers if p["title"].startswith("Attention"))
    assert vaswani["has_note"] is True
    assert sorted(vaswani["tags"]) == ["attention", "transformers"]
    assert all(p["metadata_source"] == "import-bibtex" for p in papers)

    # Importing the same file again adds nothing.
    again = wait_job(
        client, admin_token, _import(client, admin_token, library_id, "refs.bib", BIB).json()
    )
    assert again["added"] == 0 and again["duplicates"] == 3


def test_reference_import_rejects_other_files_and_viewers(
    client: TestClient, admin_token: str, library_dir: Path
):
    library_id = create_library(client, admin_token, library_dir)
    resp = _import(client, admin_token, library_id, "notes.txt", "just some text")
    assert resp.status_code == 422
    viewer = create_member(client, admin_token, "v@lab.edu")
    client.post(
        f"/api/libraries/{library_id}/members",
        json={"email": "v@lab.edu", "role": "viewer"}, headers=auth(admin_token),
    )
    assert _import(client, viewer, library_id, "refs.bib", BIB).status_code == 403


def test_zotero_folder_upload_imports_in_batches(
    client: TestClient, admin_token: str, tmp_path: Path
):
    zotero_dir = build_zotero_dir(tmp_path)
    library_dir = tmp_path / "papers"
    library_dir.mkdir()
    library_id = create_library(client, admin_token, library_dir)
    base = f"/api/libraries/{library_id}/import/zotero-folder"

    upload = client.post(base, headers=auth(admin_token))
    assert upload.status_code == 201
    upload_id = upload.json()["upload_id"]

    # Finishing before zotero.sqlite arrives explains what to pick.
    early = client.post(f"{base}/{upload_id}/finish", headers=auth(admin_token))
    assert early.status_code == 400

    batches = [
        ["zotero.sqlite"],
        [p.relative_to(zotero_dir).as_posix() for p in (zotero_dir / "storage").rglob("*.pdf")],
    ]
    for batch in batches:
        resp = client.post(
            f"{base}/{upload_id}/files",
            files=[("files", (Path(rel).name, (zotero_dir / rel).read_bytes())) for rel in batch],
            data={"paths": batch},
            headers=auth(admin_token),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"received": len(batch)}

    job = client.post(f"{base}/{upload_id}/finish", headers=auth(admin_token))
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json())
    assert report["imported"] == 1 and report["notes_imported"] == 1
    # The staging folder is gone once the import ran.
    assert client.post(f"{base}/{upload_id}/finish", headers=auth(admin_token)).status_code == 404


def test_zotero_folder_upload_refuses_other_paths_and_people(
    client: TestClient, admin_token: str, library_dir: Path
):
    library_id = create_library(client, admin_token, library_dir)
    base = f"/api/libraries/{library_id}/import/zotero-folder"
    upload_id = client.post(base, headers=auth(admin_token)).json()["upload_id"]
    for bad in ("../../evil.pdf", "storage/ABCDEFGH/../../../x.pdf", "prefs.js",
                "storage/ABCDEFGH/notes.txt"):
        resp = client.post(
            f"{base}/{upload_id}/files",
            files=[("files", ("x", b"data"))], data={"paths": [bad]},
            headers=auth(admin_token),
        )
        assert resp.status_code == 422, bad
    other = create_member(client, admin_token, "o@lab.edu")
    client.post(
        f"/api/libraries/{library_id}/members",
        json={"email": "o@lab.edu", "role": "editor"}, headers=auth(admin_token),
    )
    assert client.post(
        f"{base}/{upload_id}/finish", headers=auth(other)
    ).status_code == 404
    assert client.delete(f"{base}/{upload_id}", headers=auth(admin_token)).status_code == 204


def test_personal_export_zip(client: TestClient, admin_token: str, library_dir: Path):
    make_pdf(library_dir / "paper.pdf", title="Exported Paper")
    library_id = create_library(client, admin_token, library_dir)
    scan(client, admin_token, library_id)
    paper = client.get(f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json()[0]
    client.put(
        f"/api/papers/{paper['id']}/note", json={"content_md": "Key insight."},
        headers=auth(admin_token),
    )
    client.post(
        f"/api/papers/{paper['id']}/annotations",
        json={"page": 1, "rects": [[0, 0, 1, 0.1]], "quote": "a quote", "comment": "hm"},
        headers=auth(admin_token),
    )
    client.post("/api/projects", json={"name": "My Project"}, headers=auth(admin_token))
    client.post(
        "/api/manuscripts", json={"name": "Draft", "mode": "rich"}, headers=auth(admin_token)
    )

    assert client.get("/api/me/export", headers=auth(admin_token)).json()["ready"] is False
    job = client.post("/api/me/export", json={"include_pdfs": True}, headers=auth(admin_token))
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json())
    assert report["libraries"] == 1 and report["pdfs"] == 1
    assert report["projects"] == 1 and report["manuscripts"] == 1

    info = client.get("/api/me/export", headers=auth(admin_token)).json()
    assert info["ready"] is True and info["bytes"] > 0
    download = client.get("/api/me/export/file", headers=auth(admin_token))
    assert download.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(download.content)).namelist()
    assert "README.md" in names and "account.json" in names
    assert "libraries/lab-library/references.bib" in names
    assert "libraries/lab-library/pdfs/paper.pdf" in names
    assert any(n.startswith("projects/my-project-") for n in names)
    assert any(n.startswith("manuscripts/draft-") and n.endswith("main.md") for n in names)
    archive = zipfile.ZipFile(io.BytesIO(download.content))
    assert "Key insight." in archive.read("libraries/lab-library/notes.md").decode()
    assert "a quote" in archive.read("libraries/lab-library/highlights.json").decode()

    # Another member cannot fetch it, and has none of their own.
    other = create_member(client, admin_token, "o@lab.edu")
    assert client.get("/api/me/export/file", headers=auth(other)).status_code == 404
    client.delete("/api/me/export", headers=auth(admin_token))
    assert client.get("/api/me/export", headers=auth(admin_token)).json()["ready"] is False


def test_server_backups(client: TestClient, admin_token: str, library_dir: Path):
    member = create_member(client, admin_token, "m@lab.edu")
    assert client.get("/api/admin/backups", headers=auth(member)).status_code == 403
    assert client.post("/api/admin/backups", json={}, headers=auth(member)).status_code == 403

    client.put("/api/server-settings", json={"backup_keep": "2"}, headers=auth(admin_token))
    names = []
    for _ in range(3):
        job = client.post("/api/admin/backups", json={}, headers=auth(admin_token))
        assert job.status_code == 202
        names.append(wait_job(client, admin_token, job.json())["name"])
        import time

        time.sleep(1.05)  # backup names carry the second they were taken
    listed = client.get("/api/admin/backups", headers=auth(admin_token)).json()
    assert [b["name"] for b in listed["backups"]] == [names[2], names[1]]
    assert listed["keep"] == 2

    download = client.get(f"/api/admin/backups/{names[2]}", headers=auth(admin_token))
    archive = zipfile.ZipFile(io.BytesIO(download.content))
    assert "researchshelf.db" in archive.namelist() and "RESTORE.md" in archive.namelist()
    import sqlite3
    import tempfile

    with tempfile.TemporaryDirectory() as scratch:
        db_path = Path(scratch) / "r.db"
        db_path.write_bytes(archive.read("researchshelf.db"))
        conn = sqlite3.connect(db_path)
        assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 2
        conn.close()

    assert client.get("/api/admin/backups/../researchshelf.db",
                      headers=auth(admin_token)).status_code == 404
    assert client.get("/api/admin/backups/nope.zip", headers=auth(admin_token)).status_code == 404
    assert client.delete(f"/api/admin/backups/{names[1]}", headers=auth(admin_token)).status_code == 204
    listed = client.get("/api/admin/backups", headers=auth(admin_token)).json()
    assert [b["name"] for b in listed["backups"]] == [names[2]]

import io
import textwrap
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from researchshelf import citations, discovery, integrity
from researchshelf.config import Settings
from researchshelf.main import create_app


@pytest.fixture(autouse=True)
def no_external_lookups(monkeypatch):
    """Tests must never reach arXiv/OpenAlex/Semantic Scholar/Crossref — CI
    runners have open egress and real results would leak into refresh
    counts. Individual tests monkeypatch these again with canned data."""
    monkeypatch.setattr(discovery, "fetch_arxiv", lambda *a, **kw: [])
    monkeypatch.setattr(discovery, "fetch_openalex", lambda *a, **kw: [])
    monkeypatch.setattr(citations, "fetch_references_s2", lambda *a, **kw: None)
    monkeypatch.setattr(integrity, "crossref_work", lambda *a, **kw: None)
    monkeypatch.setattr(integrity, "crossref_title_search", lambda *a, **kw: None)
    monkeypatch.setattr(integrity, "openalex_work", lambda *a, **kw: None)


def make_text_pdf(path: Path, title: str, body: str) -> None:
    """A one-page PDF whose body text is extractable (for full-text search)."""

    def esc(s: str) -> str:
        return s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")

    lines = [f"BT /F1 11 Tf 72 700 Td 15 TL ({esc(title)}) Tj T*"]
    for line in textwrap.wrap(body, width=80)[:30]:
        lines.append(f"({esc(line)}) Tj T*")
    stream = (" ".join(lines) + " ET").encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, obj in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n")
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    )
    raw = out.getvalue()

    reader = PdfReader(io.BytesIO(raw))
    writer = PdfWriter()
    writer.append(reader)
    writer.add_metadata({"/Title": title})
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        writer.write(fh)


def make_pdf(path: Path, title: str | None = None, author: str | None = None) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    meta = {}
    if title:
        meta["/Title"] = title
    if author:
        meta["/Author"] = author
    if meta:
        writer.add_metadata(meta)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        writer.write(fh)


@pytest.fixture
def library_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "papers"
    folder.mkdir()
    return folder


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    settings = Settings(data_dir=tmp_path / "data", crossref_enabled=False)
    return TestClient(create_app(settings))


@pytest.fixture
def admin_token(client: TestClient) -> str:
    resp = client.post(
        "/api/auth/register",
        json={"email": "admin@lab.edu", "name": "Admin", "password": "secret123"},
    )
    assert resp.status_code == 201, resp.text
    resp = client.post(
        "/api/auth/login", json={"email": "admin@lab.edu", "password": "secret123"}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def wait_job(client: TestClient, token: str, job: dict, timeout: float = 30.0) -> dict:
    """Poll a background job until it finishes; return its report."""
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = client.get(f"/api/jobs/{job['id']}", headers=auth(token)).json()
        if current["status"] == "done":
            return current["report"]
        if current["status"] == "failed":
            raise AssertionError(f"job failed: {current['error']}")
        time.sleep(0.05)
    raise TimeoutError(f"job {job['id']} did not finish")


def scan(client: TestClient, token: str, library_id: int) -> dict:
    resp = client.post(f"/api/libraries/{library_id}/scan", headers=auth(token))
    assert resp.status_code == 202, resp.text
    return wait_job(client, token, resp.json())

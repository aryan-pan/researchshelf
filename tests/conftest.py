import io
import textwrap
from pathlib import Path

import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from researchshelf import (
    addons,
    alerts,
    chatgpt,
    citations,
    discovery,
    grobid,
    integrity,
    llm,
    metadata,
    notify,
    oidc,
    openalex,
    publishers,
    resolver,
    retractionwatch,
    semscholar,
    texinstall,
    tts,
    upgrade,
    webpush,
)
from researchshelf.config import Settings
from researchshelf.main import create_app


class NetworkBlocked(RuntimeError):
    pass


def _blocked(*args, **kwargs):
    raise NetworkBlocked("tests must not reach the network; stub the fetcher instead")


def _none(*args, **kwargs):
    return None


def _empty(*args, **kwargs):
    return []


# Every function in product code that performs an HTTP request, with the
# stub that stands in for it: each stub returns the fetcher's own
# "lookup failed" value.
NETWORK_ENTRY_POINTS = [
    (discovery, "fetch_arxiv", _empty),
    (discovery, "fetch_openalex", _empty),
    (discovery, "fetch_pubmed", _empty),
    (discovery, "fetch_feed", lambda *a, **kw: ("", [])),
    (citations, "fetch_references_s2", _none),
    (grobid, "extract_references", _none),
    (metadata, "crossref_work", _none),
    (integrity, "crossref_work", _none),
    (integrity, "crossref_title_search", _none),
    (integrity, "openalex_work", _none),
    (alerts, "openalex_get", _none),
    (resolver, "crossref_work", _none),
    (resolver, "_arxiv_metadata", _none),
    (resolver, "_unpaywall_pdf_url", _none),
    (resolver, "_download_pdf", _none),
    (publishers, "_elsevier", _none),
    (publishers, "_springer", _none),
    (publishers, "_ieee", _none),
    (tts, "_openai_chunk", _blocked),
    (tts, "_elevenlabs_chunk", _blocked),
    (llm, "_post_json", _blocked),
    (llm, "_anthropic_message", _blocked),
    (chatgpt, "_post_form", _none),
    (chatgpt, "_get_json", _none),
    (chatgpt, "_stream", lambda *a, **kw: [{"type": "unreachable"}]),
    (notify, "_send_email", _blocked),
    (notify, "_post_ntfy", _blocked),
    (notify, "_post_webhook", _blocked),
    (webpush, "_post", _blocked),
    (oidc, "_get_json", _none),
    (oidc, "_post_form", _none),
    (openalex, "_http_get", _none),
    (semscholar, "_http_get", _none),
    (retractionwatch, "_download", _none),
    (texinstall, "_download", _blocked),
    (addons, "_pip", _blocked),
    (addons, "_fetch", _blocked),
    (addons, "_docker", _blocked),
    (addons, "_make_venv", _blocked),
    (addons, "_pip_venv", _blocked),
    (addons, "_run", _blocked),
    (upgrade, "_index", dict),
    (upgrade, "_run", _blocked),
    # Its thread would outlive the test and look for versions during others.
    (upgrade, "start_scheduler", _none),
]
_REAL = {(module, name): getattr(module, name) for module, name, _ in NETWORK_ENTRY_POINTS}


def use_real_fetcher(monkeypatch, module, name: str) -> None:
    """Restore a real fetcher for a test that drives it against a fake
    HTTP layer (a monkeypatched `httpx.get`)."""
    monkeypatch.setattr(module, name, _REAL[(module, name)])


@pytest.fixture(autouse=True)
def no_external_lookups(monkeypatch):
    """Tests must never reach external services — CI runners have open
    egress and real results would leak into counts. Every network entry
    point is stubbed, and httpx's real network transports refuse and
    record any request, so a fetcher added later without a stub here fails
    the test instead of quietly going online. Individual tests monkeypatch these again with
    canned data."""
    attempts: list[str] = []

    def block_request(transport, request):
        attempts.append(str(request.url))
        _blocked()

    async def block_async_request(transport, request):
        block_request(transport, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", block_request)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", block_async_request)
    # The Anthropic SDK has its own HTTP stack.
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", block_request)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", block_async_request)
    for module, name, stub in NETWORK_ENTRY_POINTS:
        monkeypatch.setattr(module, name, stub)
    openalex.reset()
    yield
    # Product code fails soft and would swallow the error, so check here.
    assert not attempts, f"test attempted network requests: {attempts}"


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


def refresh_inbox(client: TestClient, token: str, project: dict) -> dict:
    """Run a project's discovery refresh job; return its batch result."""
    resp = client.post(f"/api/projects/{project['id']}/refresh", headers=auth(token))
    assert resp.status_code == 202, resp.text
    return wait_job(client, token, resp.json())


def scan(client: TestClient, token: str, library_id: int) -> dict:
    resp = client.post(f"/api/libraries/{library_id}/scan", headers=auth(token))
    assert resp.status_code == 202, resp.text
    return wait_job(client, token, resp.json())

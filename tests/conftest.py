from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from researchshelf.config import Settings
from researchshelf.main import create_app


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

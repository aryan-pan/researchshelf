from pathlib import Path

import pytest
from conftest import auth
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from test_api import create_library, create_member

from researchshelf.isbn import normalize_isbn
from researchshelf.models import Base, Paper, PaperIsbn


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("", None),
        ("  ", None),
        ("0-306-40615-2", "0306406152"),
        ("0-8044-2957-x", "080442957X"),
        ("978-0-306-40615-7", "9780306406157"),
        (" 978 0 306 40615 7 ", "9780306406157"),
        ("9791090636071", "9791090636071"),
    ],
)
def test_normalize_isbn(value, expected):
    assert normalize_isbn(value) == expected


@pytest.mark.parametrize(
    "value",
    ["0306406153", "9780306406158", "1234567890128", "123", "X804429570", "978030640615X", "---"],
)
def test_reject_invalid_isbn(value):
    with pytest.raises(ValueError, match="valid ISBN"):
        normalize_isbn(value)


def test_isbn_create_edit_clear_and_preserve(client, admin_token, library_dir):
    headers = auth(admin_token)
    library_id = create_library(client, admin_token, library_dir)
    response = client.post(
        f"/api/libraries/{library_id}/papers",
        headers=headers,
        json={"title": "Test book", "isbn": "978-0-306-40615-7"},
    )
    assert response.status_code == 201, response.text
    paper = response.json()
    assert paper["isbn"] == "9780306406157"
    path = f"/api/papers/{paper['id']}"

    # A fresh request/session must read the stored value, including in lists.
    assert client.get(path, headers=headers).json()["isbn"] == "9780306406157"
    listed = client.get(f"/api/libraries/{library_id}/papers", headers=headers).json()
    assert listed[0]["isbn"] == "9780306406157"
    response = client.patch(path, headers=headers, json={"title": "Updated book"})
    assert response.json()["isbn"] == "9780306406157"

    response = client.patch(path, headers=headers, json={"isbn": "0-8044-2957-x"})
    assert response.status_code == 200, response.text
    assert response.json()["isbn"] == "080442957X"

    response = client.patch(
        path, headers=headers, json={"isbn": "invalid", "title": "Must not be saved"}
    )
    assert response.status_code == 422
    stored = client.get(path, headers=headers).json()
    assert stored["isbn"] == "080442957X"
    assert stored["title"] == "Updated book"

    for empty in ("", None):
        client.patch(path, headers=headers, json={"isbn": "0306406152"})
        response = client.patch(path, headers=headers, json={"isbn": empty})
        assert response.status_code == 200, response.text
        assert client.get(path, headers=headers).json()["isbn"] is None
    with client.app.state.sessionmaker() as db:
        assert db.get(PaperIsbn, paper["id"]) is None


def test_isbn_optional_and_invalid_creation(client, admin_token, library_dir):
    headers = auth(admin_token)
    library_id = create_library(client, admin_token, library_dir)
    path = f"/api/libraries/{library_id}/papers"
    response = client.post(path, headers=headers, json={"title": "No ISBN"})
    assert response.status_code == 201
    assert response.json()["isbn"] is None
    response = client.post(path, headers=headers, json={"title": "Bad ISBN", "isbn": "123"})
    assert response.status_code == 422
    assert len(client.get(path, headers=headers).json()) == 1


def test_isbn_respects_library_roles(client, admin_token, library_dir):
    headers = auth(admin_token)
    library_id = create_library(client, admin_token, library_dir)
    paper = client.post(
        f"/api/libraries/{library_id}/papers",
        headers=headers,
        json={"title": "Private book", "isbn": "0306406152"},
    ).json()
    member = create_member(client, admin_token, "isbn-viewer@lab.edu")
    path = f"/api/papers/{paper['id']}"
    assert client.get(path, headers=auth(member)).status_code == 404
    assert client.patch(path, headers=auth(member), json={"isbn": None}).status_code == 404
    response = client.post(
        f"/api/libraries/{library_id}/members",
        headers=headers,
        json={"email": "isbn-viewer@lab.edu", "role": "viewer"},
    )
    assert response.status_code == 204, response.text
    assert client.get(path, headers=auth(member)).json()["isbn"] == "0306406152"
    assert client.patch(path, headers=auth(member), json={"isbn": None}).status_code == 403
    response = client.post(
        f"/api/libraries/{library_id}/papers",
        headers=auth(member),
        json={"title": "Not allowed", "isbn": "0306406152"},
    )
    assert response.status_code == 403
    response = client.post(
        f"/api/libraries/{library_id}/members",
        headers=headers,
        json={"email": "isbn-viewer@lab.edu", "role": "editor"},
    )
    assert response.status_code == 204, response.text
    response = client.patch(path, headers=auth(member), json={"isbn": "080442957X"})
    assert response.status_code == 200, response.text
    assert client.get(path, headers=headers).json()["isbn"] == "080442957X"


def test_isbn_upgrade_only_adds_table(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'upgrade.db'}")
    old_tables = [table for table in Base.metadata.sorted_tables if table.name != "paper_isbns"]
    Base.metadata.create_all(engine, tables=old_tables)
    query = "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'papers'"
    with engine.connect() as connection:
        before = connection.exec_driver_sql(query).scalar_one()
    with Session(engine) as db:
        paper = Paper(
            library_id=1, title="Existing entry", file_path="", file_sha256="fileless:old"
        )
        db.add(paper)
        db.commit()

    Base.metadata.create_all(engine)
    with engine.connect() as connection:
        assert connection.exec_driver_sql(query).scalar_one() == before
    with Session(engine) as db:
        paper = db.scalar(select(Paper))
        assert paper.title == "Existing entry"
        assert paper.isbn is None
        paper.isbn = "0306406152"
        db.commit()
        db.delete(paper)
        db.commit()
        assert db.scalar(select(PaperIsbn)) is None
    engine.dispose()


@pytest.mark.parametrize("keeper_isbn", [None, "080442957X"])
def test_merge_preserves_isbn(client, admin_token, library_dir, keeper_isbn):
    headers = auth(admin_token)
    library_id = create_library(client, admin_token, library_dir)
    papers = []
    for metadata in (
        {"title": "Keeper", "isbn": keeper_isbn},
        {"title": "Other", "isbn": "0306406152"},
    ):
        response = client.post(
            f"/api/libraries/{library_id}/papers", headers=headers, json=metadata
        )
        assert response.status_code == 201
        papers.append(response.json())
    response = client.post(
        f"/api/libraries/{library_id}/duplicates/merge",
        headers=headers,
        json={"keep_id": papers[0]["id"], "merge_ids": [papers[1]["id"]]},
    )
    assert response.status_code == 200, response.text
    stored = client.get(f"/api/papers/{papers[0]['id']}", headers=headers).json()
    assert stored["isbn"] == (keeper_isbn or "0306406152")
    with client.app.state.sessionmaker() as db:
        assert db.get(PaperIsbn, papers[1]["id"]) is None

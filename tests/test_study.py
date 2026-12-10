import io
from datetime import date, timedelta
from pathlib import Path

from conftest import auth, make_text_pdf, scan, wait_job
from fastapi.testclient import TestClient
from pypdf import PdfReader
from test_api import create_library, create_member

from researchshelf import llm, study
from researchshelf.models import Flashcard

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _paper(client, token, tmp_path):
    folder = tmp_path / "lib"
    folder.mkdir()
    make_text_pdf(folder / "sleep.pdf", "Sleep and Memory",
                  "Sleep spindles predict memory consolidation in adults. Insomnia reduces "
                  "overnight memory gains by 23 percent across 120 participants.")
    library_id = create_library(client, token, folder)
    scan(client, token, library_id)
    [paper] = client.get(f"/api/libraries/{library_id}/papers", headers=auth(token)).json()
    return library_id, paper


def _llm_on(client, token):
    client.put("/api/server-settings", json={"llm_provider": "ollama", "llm_model": "m"},
               headers=auth(token))


def test_area_highlights(client: TestClient, admin_token: str, tmp_path: Path):
    library_id, paper = _paper(client, admin_token, tmp_path)
    assert client.post(f"/api/papers/{paper['id']}/annotations", json={
        "page": 1, "rects": [[0.1, 0.1, 0.5, 0.3], [0.1, 0.4, 0.5, 0.5]], "kind": "area",
    }, headers=auth(admin_token)).status_code == 422
    area = client.post(f"/api/papers/{paper['id']}/annotations", json={
        "page": 1, "rects": [[0.1, 0.1, 0.6, 0.4]], "kind": "area", "color": "blue",
    }, headers=auth(admin_token)).json()
    assert area["kind"] == "area" and area["has_image"] is False
    text = client.post(f"/api/papers/{paper['id']}/annotations", json={
        "page": 1, "rects": [[0.1, 0.5, 0.9, 0.55]], "quote": "Sleep spindles predict",
    }, headers=auth(admin_token)).json()
    assert text["kind"] == "text"
    assert client.put(f"/api/annotations/{text['id']}/image", files={"file": ("a.png", PNG)},
                      headers=auth(admin_token)).status_code == 422
    assert client.put(f"/api/annotations/{area['id']}/image",
                      files={"file": ("a.png", b"GIF89a....")},
                      headers=auth(admin_token)).status_code == 422
    uploaded = client.put(f"/api/annotations/{area['id']}/image", files={"file": ("a.png", PNG)},
                          headers=auth(admin_token))
    assert uploaded.status_code == 200 and uploaded.json()["has_image"] is True
    image = client.get(f"/api/annotations/{area['id']}/image", headers=auth(admin_token))
    assert image.status_code == 200 and image.content == PNG
    stranger = create_member(client, admin_token, "s@lab.org")
    assert client.get(f"/api/annotations/{area['id']}/image",
                      headers=auth(stranger)).status_code == 404

    listed = client.get(f"/api/papers/{paper['id']}/annotations", headers=auth(admin_token)).json()
    assert {a["kind"] for a in listed} == {"area", "text"}

    pdf = client.get(f"/api/papers/{paper['id']}/export.pdf", headers=auth(admin_token))
    assert pdf.status_code == 200, pdf.text
    subtypes = {
        str(a.get_object()["/Subtype"])
        for a in PdfReader(io.BytesIO(pdf.content)).pages[0]["/Annots"]
    }
    assert {"/Square", "/Highlight"} <= subtypes
    notes = client.get(f"/api/libraries/{library_id}/notes/export.md", headers=auth(admin_token))
    assert "*Area highlight* (p.1)" in notes.text

    snapshot = client.app.state.settings.data_dir / "annotations" / f"area-{area['id']}.png"
    assert snapshot.is_file()
    client.delete(f"/api/annotations/{area['id']}", headers=auth(admin_token))
    assert not snapshot.exists()


def test_summary(client: TestClient, admin_token: str, tmp_path: Path, monkeypatch):
    _, paper = _paper(client, admin_token, tmp_path)
    status = client.get(f"/api/papers/{paper['id']}/summary", headers=auth(admin_token)).json()
    assert status["summary"] is None and status["ready"] is False
    assert client.post(f"/api/papers/{paper['id']}/summary",
                       headers=auth(admin_token)).status_code == 422
    _llm_on(client, admin_token)
    prompts = []

    def fake(conf, system, prompt):
        prompts.append(prompt)
        return "**TL;DR** Sleep helps memory (p. 1)."

    monkeypatch.setattr(llm, "complete", fake)
    report = wait_job(client, admin_token, client.post(
        f"/api/papers/{paper['id']}/summary", headers=auth(admin_token)).json())
    assert report == {"ok": True, "error": ""}
    assert "[p. 1]" in prompts[0] and "23 percent" in prompts[0]
    status = client.get(f"/api/papers/{paper['id']}/summary", headers=auth(admin_token)).json()
    assert status["summary"].startswith("**TL;DR**") and status["model"] == "m"
    assert status["created_by_name"]

    def failing(conf, system, prompt):
        raise llm.LLMError("model down")

    monkeypatch.setattr(llm, "complete", failing)
    report = wait_job(client, admin_token, client.post(
        f"/api/papers/{paper['id']}/summary", headers=auth(admin_token)).json())
    assert report == {"ok": False, "error": "model down"}
    # The earlier summary survives a failed rewrite.
    assert client.get(f"/api/papers/{paper['id']}/summary",
                      headers=auth(admin_token)).json()["summary"]


def test_flashcards(client: TestClient, admin_token: str, tmp_path: Path, monkeypatch):
    _, paper = _paper(client, admin_token, tmp_path)
    client.post(f"/api/papers/{paper['id']}/annotations", json={
        "page": 1, "rects": [[0.1, 0.5, 0.9, 0.55]],
        "quote": "Insomnia reduces overnight memory gains by 23 percent across participants.",
    }, headers=auth(admin_token))
    made = client.post(f"/api/papers/{paper['id']}/flashcards/from-highlights",
                       headers=auth(admin_token)).json()
    assert len(made) == 1
    assert "_____" in made[0]["front"] and made[0]["back"].startswith("23")
    again = client.post(f"/api/papers/{paper['id']}/flashcards/from-highlights",
                        headers=auth(admin_token)).json()
    assert len(again) == 1

    _llm_on(client, admin_token)
    monkeypatch.setattr(llm, "complete", lambda conf, system, prompt: (
        'Here you go: [{"q": "What predicts memory consolidation?", "a": "Sleep spindles"},'
        ' {"q": "Effect of insomnia?", "a": "-23% overnight gains"}]'
    ))
    report = wait_job(client, admin_token, client.post(
        f"/api/papers/{paper['id']}/flashcards/generate", json={"count": 5},
        headers=auth(admin_token)).json())
    assert report == {"created": 2, "error": ""}

    manual = client.post("/api/me/flashcards", json={"front": "What is SM-2?", "back": "A scheduler"},
                         headers=auth(admin_token)).json()
    stats = client.get("/api/me/flashcards/stats", headers=auth(admin_token)).json()
    assert stats == {"due": 4, "total": 4, "learned": 0, "reviewed_today": 0}

    reviewed = client.post(f"/api/me/flashcards/{manual['id']}/review", json={"grade": "good"},
                           headers=auth(admin_token)).json()
    assert reviewed["interval"] == 1
    assert reviewed["due"] == (date.today() + timedelta(days=1)).isoformat()
    assert client.get("/api/me/flashcards/stats",
                      headers=auth(admin_token)).json()["reviewed_today"] == 1
    due = client.get("/api/me/flashcards", params={"due": True}, headers=auth(admin_token)).json()
    assert manual["id"] not in [c["id"] for c in due] and len(due) == 3

    tsv = client.get("/api/me/flashcards/export.tsv", headers=auth(admin_token)).text
    assert "What is SM-2?\tA scheduler" in tsv

    other = create_member(client, admin_token, "o@lab.org")
    assert client.post(f"/api/me/flashcards/{manual['id']}/review", json={"grade": "easy"},
                       headers=auth(other)).status_code == 404
    assert client.post("/api/me/flashcards", json={"front": "x", "paper_id": paper["id"]},
                       headers=auth(other)).status_code == 404


def test_scheduling_and_parsing():
    card = Flashcard(front="q", back="a", due=study.today(), interval=0, ease=2.5, reps=0,
                     lapses=0)
    intervals = []
    for grade in ("good", "good", "good", "easy"):
        study.review(card, grade)
        intervals.append(card.interval)
    assert intervals[0] == 1 and intervals[1] == 6 and intervals[2] > 6
    assert intervals[3] > intervals[2]
    study.review(card, "again")
    assert card.interval == 0 and card.lapses == 1 and card.due == study.today()
    assert card.ease >= 1.3

    assert study.parse_cards("Q: One?\nA: Yes.\nQ: Two?\nA: No.") == [
        ("One?", "Yes."), ("Two?", "No."),
    ]
    assert study.cloze("short") is None
    assert study.cloze("Spindles replace recurrence entirely with attention.")[1] == "recurrence"


def test_deleting_a_paper_clears_study_data(client: TestClient, admin_token: str, tmp_path: Path):
    """Summaries and area snapshots go with the paper; a member's own cards
    stay, unlinked, since they wrote them."""
    from researchshelf.models import AnnotationArea, PaperSummary

    _, paper = _paper(client, admin_token, tmp_path)
    area = client.post(f"/api/papers/{paper['id']}/annotations", json={
        "page": 1, "rects": [[0.1, 0.1, 0.6, 0.4]], "kind": "area",
    }, headers=auth(admin_token)).json()
    client.put(f"/api/annotations/{area['id']}/image", files={"file": ("a.png", PNG)},
               headers=auth(admin_token))
    snapshot = client.app.state.settings.data_dir / "annotations" / f"area-{area['id']}.png"
    assert snapshot.is_file()
    with client.app.state.sessionmaker() as db:
        db.add(PaperSummary(paper_id=paper["id"], content="A summary."))
        db.add(Flashcard(user_id=1, paper_id=paper["id"], annotation_id=area["id"],
                         front="Q", back="A", due=date.today().isoformat()))
        db.commit()

    assert client.delete(f"/api/papers/{paper['id']}", headers=auth(admin_token)).status_code == 204
    assert not snapshot.exists()
    with client.app.state.sessionmaker() as db:
        assert db.query(PaperSummary).filter(PaperSummary.paper_id == paper["id"]).count() == 0
        assert db.query(AnnotationArea).filter(
            AnnotationArea.annotation_id == area["id"]).count() == 0
        card = db.query(Flashcard).one()
        assert (card.paper_id, card.annotation_id, card.front) == (None, None, "Q")

from pathlib import Path

from conftest import auth, make_text_pdf, scan, wait_job
from fastapi.testclient import TestClient
from test_api import create_library, create_member
from test_semantic import _configure, _library

from researchshelf import anchors, llm


def test_find_tolerates_extraction_noise_but_not_changed_numbers():
    text = ("We show that the trans- former model achieves 28.4 BLEU on the WMT 2014 "
            "English-to-German task, improving over the best results by over 2 BLEU.")
    start, end, score = anchors.find(text, "the Transformer model achieves 28.4 BLEU")
    assert score == 1.0 and text[start:end] == "the trans- former model achieves 28.4 BLEU"
    near = anchors.find(text, "model achieves 28.4 BLEU on WMT 2014 English-to-German task")
    assert near and 0.85 <= near[2] < 1.0
    assert anchors.find(text, "model achieves 28.4 BLEU on the WMT 2015 English-to-German") is None
    assert anchors.find(text, "cats are wonderful animals indeed") is None
    assert anchors.find(text, "BLEU") is None  # too short to place


def _ask(client, token, paper_id, reply, monkeypatch, question="How much does insomnia hurt?"):
    def chat(conf, system, prompt):
        n = next(block.split("]")[0].lstrip("[") for block in prompt.split("\n\n[")
                 if "23 percent" in block)
        return reply.replace("{n}", n)

    monkeypatch.setattr(llm, "complete", chat)
    job = client.post(f"/api/papers/{paper_id}/ask", json={"question": question},
                      headers=auth(token))
    assert job.status_code == 202, job.text
    return wait_job(client, token, job.json())


def test_ask_keeps_only_quotes_found_in_the_passage(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    _, ids = _library(client, admin_token, tmp_path)
    _configure(client, admin_token)
    paper_id = ids["Sleep and Memory Consolidation"]
    report = _ask(client, admin_token, paper_id,
                  'Insomnia cuts memory gains by 23 percent [{n}: "Insomnia impairs overnight '
                  'memory gains by 23 percent"]. Sleep cures everything '
                  '[{n}: "sleep cures every disease known"].', monkeypatch)
    assert report["grounded"] and not report["abstained"]
    assert report["dropped_quotes"] == 1
    [cite] = report["citations"]
    assert '"' not in report["answer"]
    assert report["answer"].endswith(f"Sleep cures everything [{cite['n']}?].")
    [quote] = cite["quotes"]
    assert quote["text"] == "Insomnia impairs overnight memory gains by 23 percent"

    anchor = client.get(f"/api/anchors/{quote['anchor_id']}", headers=auth(admin_token)).json()
    assert anchor == {"id": quote["anchor_id"], "paper_id": paper_id, "page": 1,
                      "quote": quote["text"], "source": "ask"}
    stranger = create_member(client, admin_token, "stranger@lab.org")
    assert client.get(f"/api/anchors/{quote['anchor_id']}",
                      headers=auth(stranger)).status_code == 404

    # A changed figure is not a quote.
    report = _ask(client, admin_token, paper_id,
                  'By 32 percent [{n}: "Insomnia impairs overnight memory gains by 32 percent"].',
                  monkeypatch)
    assert report["dropped_quotes"] == 1 and report["citations"][0]["quotes"] == []


def test_ask_abstains_when_nothing_supports_an_answer(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    _, ids = _library(client, admin_token, tmp_path)
    _configure(client, admin_token)
    report = _ask(client, admin_token, ids["Sleep and Memory Consolidation"], "NOT_FOUND",
                  monkeypatch, question="What is the boiling point of insomnia?")
    assert report["abstained"] is True and report["answer"] == "" and report["citations"] == []
    assert report["error"] == ""


def test_locate_and_link_a_passage(client: TestClient, admin_token: str, tmp_path: Path):
    _, ids = _library(client, admin_token, tmp_path)
    paper_id = ids["Attention Is All You Need"]
    found = client.get(f"/api/papers/{paper_id}/locate",
                       params={"quote": "the Transformer relies on attention for language"},
                       headers=auth(admin_token))
    assert found.status_code == 200, found.text
    assert found.json()["page"] == 1
    assert found.json()["quote"] == "The transformer relies on attention for language"
    assert client.get(f"/api/papers/{paper_id}/locate", params={"quote": "protein folding"},
                      headers=auth(admin_token)).status_code == 404
    made = client.post(f"/api/papers/{paper_id}/anchors",
                       json={"quote": "attention heads attend to language structure"},
                       headers=auth(admin_token))
    assert made.status_code == 201, made.text
    assert made.json()["source"] == "link" and made.json()["page"] == 1
    assert client.post(f"/api/papers/{paper_id}/anchors", json={"quote": "nothing like it here"},
                       headers=auth(admin_token)).status_code == 404


def test_merge_drops_the_merged_papers_anchors(
    client: TestClient, admin_token: str, tmp_path: Path
):
    folder = tmp_path / "dups"
    folder.mkdir()
    for name in ("a.pdf", "b.pdf"):
        make_text_pdf(folder / name, "Same Paper Title Here",
                      f"Copy {name} of a paper about sleep spindles and memory consolidation.")
    library_id = create_library(client, admin_token, folder)
    scan(client, admin_token, library_id)
    keep, gone = sorted(p["id"] for p in client.get(
        f"/api/libraries/{library_id}/papers", headers=auth(admin_token)).json())
    made = client.post(f"/api/papers/{gone}/anchors",
                       json={"quote": "a paper about sleep spindles and memory"},
                       headers=auth(admin_token)).json()
    resp = client.post(f"/api/libraries/{library_id}/duplicates/merge",
                       json={"keep_id": keep, "merge_ids": [gone]}, headers=auth(admin_token))
    assert resp.status_code == 200, resp.text
    assert client.get(f"/api/anchors/{made['id']}", headers=auth(admin_token)).status_code == 404


def test_deleting_a_paper_drops_its_anchors(client: TestClient, admin_token: str, tmp_path: Path):
    _, ids = _library(client, admin_token, tmp_path)
    paper_id = ids["Attention Is All You Need"]
    made = client.post(f"/api/papers/{paper_id}/anchors",
                       json={"quote": "attention heads attend to language structure"},
                       headers=auth(admin_token))
    assert made.status_code == 201, made.text
    assert client.delete(f"/api/papers/{paper_id}", headers=auth(admin_token)).status_code == 204
    assert client.get(f"/api/anchors/{made.json()['id']}",
                      headers=auth(admin_token)).status_code == 404

from pathlib import Path

import httpx
import pytest
from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_api import create_member
from test_workflow import seed_library

from researchshelf import llm
from researchshelf.drafting import ground


def _by_title(papers: list[dict]) -> dict[str, dict]:
    return {p["title"]: p for p in papers}


def _keys(client: TestClient, token: str) -> dict[int, str]:
    raw = client.get("/api/manuscripts/citekeys", headers=auth(token)).json()
    return {int(pid): key for pid, key in raw.items()}


def _manuscript(client: TestClient, token: str, content: str, **extra) -> dict:
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Draft", **extra}, headers=auth(token)
    ).json()
    resp = client.patch(
        f"/api/manuscripts/{manuscript['id']}", json={"content": content}, headers=auth(token)
    )
    assert resp.status_code == 200, resp.text
    return manuscript


def _configure(client: TestClient, admin_token: str, **values) -> dict:
    conf = {"llm_provider": "ollama", "llm_model": "llama3.1:8b", **values}
    resp = client.put("/api/server-settings", json=conf, headers=auth(admin_token))
    assert resp.status_code == 200, resp.text
    return resp.json()


class FakeModel:
    """Stands in for the HTTP call; records what would have been sent."""

    def __init__(self, reply: str = "", error: Exception | None = None):
        self.reply = reply
        self.error = error
        self.calls: list[dict] = []

    def __call__(self, url, payload, headers, timeout):
        self.calls.append({"url": url, "payload": payload, "headers": headers})
        if self.error:
            raise self.error
        if url.endswith("/api/chat"):
            return {"message": {"role": "assistant", "content": self.reply}}
        return {"choices": [{"message": {"role": "assistant", "content": self.reply}}]}

    @property
    def prompt(self) -> str:
        return self.calls[-1]["payload"]["messages"][-1]["content"]


def _draft(client: TestClient, token: str, manuscript: dict, **body) -> dict:
    resp = client.post(
        f"/api/manuscripts/{manuscript['id']}/draft-related-work",
        json=body,
        headers=auth(token),
    )
    assert resp.status_code == 202, resp.text
    return wait_job(client, token, resp.json())


# ---- grounding ----------------------------------------------------------


def test_invented_latex_keys_are_stripped_and_reported():
    raw = (
        r"Scaling helps \citep[see][p.~4]{alpha,invented2021}. "
        r"Others disagree \cite{ghost}. Retrieval [@alpha; @nope2020] too."
    )
    result = ground(raw, {"alpha"}, rich=False)
    assert r"\citep[see][p.~4]{alpha}" in result["text"]
    assert "ghost" not in result["text"]
    assert "invented2021" not in result["text"]
    assert r"Retrieval \cite{alpha} too." in result["text"]
    assert "disagree." in result["text"]  # no dangling space before the period
    assert result["removed_citations"] == ["invented2021", "ghost", "nope2020"]
    assert result["citations_used"] == ["alpha"]
    assert result["grounded"] is True


def test_rich_text_drafts_get_pandoc_citations_only():
    raw = (
        "Attention scales \\cite{alpha,fake}. **Retrieval [@madeup]** "
        "helps [@beta; @x] on 40% of tasks ([@ghost]).\n\n<think>ignore</think>"
    )
    result = ground(raw, {"alpha", "beta"}, rich=True)
    assert "Attention scales [@alpha]." in result["text"]
    assert "**Retrieval**" in result["text"]
    assert "helps [@beta] on 40% of tasks." in result["text"]  # Markdown keeps a bare %
    assert "\\cite" not in result["text"] and "think" not in result["text"]
    assert result["removed_citations"] == ["fake", "madeup", "x", "ghost"]
    assert result["citations_used"] == ["alpha", "beta"]


def test_latex_percent_is_escaped_so_it_cannot_comment_out_a_citation():
    result = ground(r"Gains of 40% \cite{alpha}.", {"alpha"}, rich=False)
    assert result["text"] == r"Gains of 40\% \cite{alpha}."
    assert result["citations_used"] == ["alpha"]


def test_output_citing_nothing_valid_is_flagged_ungrounded():
    result = ground("Prior work [@invented] shows a lot.", {"alpha"}, rich=True)
    assert result["grounded"] is False
    assert result["citations_used"] == []
    assert result["removed_citations"] == ["invented"]
    assert "invented" not in result["text"]

    plain = ground("Prior work shows a lot.", {"alpha"}, rich=False)
    assert plain["grounded"] is False and plain["removed_citations"] == []


# ---- endpoint -----------------------------------------------------------


def test_default_paper_set_is_what_the_manuscript_cites(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = _by_title(seed_library(client, admin_token, library_dir, ["Alpha", "Beta", "Gamma"]))
    client.patch(
        f"/api/papers/{papers['Alpha']['id']}",
        json={"abstract": "We show that attention scales.", "venue": "NeurIPS", "year": 2017},
        headers=auth(admin_token),
    )
    keys = _keys(client, admin_token)
    alpha, beta, gamma = (keys[papers[t]["id"]] for t in ("Alpha", "Beta", "Gamma"))
    manuscript = _manuscript(client, admin_token, rf"Intro \cite{{{alpha}}} and \citep{{{beta}}}.")
    _configure(client, admin_token)
    fake = FakeModel(rf"Alpha \cite{{{alpha}}} contrasts with \cite{{{beta},made2020}}.")
    monkeypatch.setattr(llm, "_post_json", fake)

    status = client.get(
        f"/api/manuscripts/{manuscript['id']}/draft-related-work", headers=auth(admin_token)
    ).json()
    assert status["ready"] is True and status["remote"] is False
    assert [p["citekey"] for p in status["papers"]] == [alpha, beta]

    report = _draft(client, admin_token, manuscript, instruction="emphasize methods")
    assert fake.calls[0]["url"] == "http://localhost:11434/api/chat"
    assert fake.calls[0]["payload"]["model"] == "llama3.1:8b"
    prompt = fake.prompt
    assert f"[{alpha}] Alpha" in prompt and f"[{beta}] Beta" in prompt
    assert gamma not in prompt
    assert "We show that attention scales." in prompt and "NeurIPS" in prompt
    assert "emphasize methods" in prompt

    assert report["grounded"] is True
    assert report["citations_used"] == [alpha, beta]
    assert report["removed_citations"] == ["made2020"]
    assert report["text"] == rf"Alpha \cite{{{alpha}}} contrasts with \cite{{{beta}}}."
    assert report["model"] == "llama3.1:8b"
    assert report["error"] is None
    assert report["mode"] == "latex"


def test_rich_manuscript_draft_uses_bracket_citations(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = _by_title(seed_library(client, admin_token, library_dir, ["Alpha", "Beta"]))
    keys = _keys(client, admin_token)
    alpha = keys[papers["Alpha"]["id"]]
    manuscript = client.post(
        "/api/manuscripts", json={"name": "Rich", "mode": "rich"}, headers=auth(admin_token)
    ).json()
    client.patch(
        f"/api/manuscripts/{manuscript['id']}",
        json={"content": f"# Intro\n\nAs shown [@{alpha}]."},
        headers=auth(admin_token),
    )
    _configure(client, admin_token)
    fake = FakeModel(rf"Alpha \cite{{{alpha}}} is relevant [@other2019].")
    monkeypatch.setattr(llm, "_post_json", fake)

    report = _draft(client, admin_token, manuscript)
    assert "[@key]" in fake.calls[0]["payload"]["messages"][0]["content"]
    assert report["text"] == f"Alpha [@{alpha}] is relevant."
    assert report["removed_citations"] == ["other2019"]
    assert report["mode"] == "rich"


def test_explicit_paper_ids_may_add_uncited_project_papers(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = _by_title(seed_library(client, admin_token, library_dir, ["Alpha", "Beta"]))
    keys = _keys(client, admin_token)
    project = client.post("/api/projects", json={"name": "Survey"}, headers=auth(admin_token)).json()
    for paper in papers.values():
        client.put(
            f"/api/projects/{project['id']}/papers/{paper['id']}", headers=auth(admin_token)
        )
    alpha, beta = keys[papers["Alpha"]["id"]], keys[papers["Beta"]["id"]]
    manuscript = _manuscript(client, admin_token, rf"\cite{{{alpha}}}", project_id=project["id"])

    status = client.get(
        f"/api/manuscripts/{manuscript['id']}/draft-related-work", headers=auth(admin_token)
    ).json()
    assert [(p["citekey"], p["cited"]) for p in status["papers"]] == [
        (alpha, True), (beta, False)
    ]

    _configure(client, admin_token)
    fake = FakeModel(rf"Beta \cite{{{beta}}}; Alpha \cite{{{alpha}}}.")
    monkeypatch.setattr(llm, "_post_json", fake)
    report = _draft(client, admin_token, manuscript, paper_ids=[papers["Beta"]["id"]])
    # Only the chosen paper may be cited, even though the draft cites Alpha.
    assert report["citations_used"] == [beta]
    assert report["removed_citations"] == [alpha]


def test_nothing_cited_and_nothing_chosen_is_refused(
    client: TestClient, admin_token: str, library_dir: Path
):
    seed_library(client, admin_token, library_dir, ["Alpha"])
    manuscript = _manuscript(client, admin_token, "No citations yet.")
    _configure(client, admin_token)
    resp = client.post(
        f"/api/manuscripts/{manuscript['id']}/draft-related-work",
        json={},
        headers=auth(admin_token),
    )
    assert resp.status_code == 422
    assert "choose the papers" in resp.json()["detail"]


def test_not_configured_explains_how_to_enable(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    key = _keys(client, admin_token)[papers[0]["id"]]
    manuscript = _manuscript(client, admin_token, rf"\cite{{{key}}}")

    status = client.get(
        f"/api/manuscripts/{manuscript['id']}/draft-related-work", headers=auth(admin_token)
    ).json()
    assert status["ready"] is False
    assert "Settings → Server → AI & writing assistant" in status["reason"]
    resp = client.post(
        f"/api/manuscripts/{manuscript['id']}/draft-related-work",
        json={},
        headers=auth(admin_token),
    )
    assert resp.status_code == 422
    assert "AI features are off" in resp.json()["detail"]


def test_unreachable_model_fails_soft_with_a_plain_message(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    key = _keys(client, admin_token)[papers[0]["id"]]
    manuscript = _manuscript(client, admin_token, rf"\cite{{{key}}}")
    _configure(client, admin_token, llm_base_url="http://127.0.0.1:9")
    monkeypatch.setattr(
        llm, "_post_json", FakeModel(error=httpx.ConnectError("connection refused"))
    )
    report = _draft(client, admin_token, manuscript)
    assert report["error"].startswith("Couldn't reach the model at http://127.0.0.1:9")
    assert report["text"] == "" and report["grounded"] is False


# ---- access and context -------------------------------------------------


def test_access_needs_editor_role_on_the_manuscript(
    client: TestClient, admin_token: str, library_dir: Path
):
    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    key = _keys(client, admin_token)[papers[0]["id"]]
    project = client.post("/api/projects", json={"name": "Shared"}, headers=auth(admin_token)).json()
    manuscript = _manuscript(client, admin_token, rf"\cite{{{key}}}", project_id=project["id"])
    _configure(client, admin_token)
    viewer = create_member(client, admin_token, "viewer@lab.edu")
    stranger = create_member(client, admin_token, "stranger@lab.edu")
    client.put(
        f"/api/projects/{project['id']}/members",
        json={"email": "viewer@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    url = f"/api/manuscripts/{manuscript['id']}/draft-related-work"
    assert client.post(url, json={}, headers=auth(viewer)).status_code == 403
    assert client.get(url, headers=auth(viewer)).status_code == 403
    assert client.post(url, json={}, headers=auth(stranger)).status_code == 404
    assert client.get(url, headers=auth(stranger)).status_code == 404


def test_only_readable_papers_and_the_callers_own_reading_are_sent(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    shared = _by_title(seed_library(client, admin_token, tmp_path / "shared", ["Shared Paper"]))
    hidden = _by_title(seed_library(client, admin_token, tmp_path / "hidden", ["Hidden Paper"]))
    shared_paper, hidden_paper = shared["Shared Paper"], hidden["Hidden Paper"]

    mira = create_member(client, admin_token, "mira@lab.edu")
    resp = client.post(
        f"/api/libraries/{shared_paper['library_id']}/members",
        json={"email": "mira@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    assert resp.status_code == 204

    # Both users read the shared paper; only Mira's reading may reach her prompt.
    for token, note, quote in (
        (admin_token, "ADMIN PRIVATE NOTE", "admin highlighted this"),
        (mira, "Mira thinks the ablation is weak", "mira highlighted this"),
    ):
        client.put(
            f"/api/papers/{shared_paper['id']}/note", json={"content_md": note}, headers=auth(token)
        )
        assert client.post(
            f"/api/papers/{shared_paper['id']}/annotations",
            json={"page": 3, "rects": [[0.1, 0.2, 0.9, 0.24]], "quote": quote},
            headers=auth(token),
        ).status_code == 201

    _configure(client, admin_token)
    mira_keys = _keys(client, mira)
    assert hidden_paper["id"] not in mira_keys
    manuscript = _manuscript(client, mira, "Draft")
    fake = FakeModel(rf"See \cite{{{mira_keys[shared_paper['id']]}}}.")
    monkeypatch.setattr(llm, "_post_json", fake)

    report = _draft(
        client, mira, manuscript, paper_ids=[shared_paper["id"], hidden_paper["id"]]
    )
    assert report["skipped_papers"] == 1
    assert [p["paper_id"] for p in report["papers"]] == [shared_paper["id"]]
    prompt = fake.prompt
    assert "Hidden Paper" not in prompt
    assert "Mira thinks the ablation is weak" in prompt
    assert '"mira highlighted this" (p. 3)' in prompt
    assert "ADMIN PRIVATE NOTE" not in prompt
    assert "admin highlighted this" not in prompt

    resp = client.post(
        f"/api/manuscripts/{manuscript['id']}/draft-related-work",
        json={"paper_ids": [hidden_paper["id"]]},
        headers=auth(mira),
    )
    assert resp.status_code == 422


# ---- settings, readiness, disclosure ------------------------------------


@pytest.mark.parametrize(
    ("url", "remote"),
    [
        ("http://localhost:11434", False),
        ("http://127.0.0.1:8080/v1", False),
        ("http://[::1]:8080/v1", False),
        ("http://10.0.4.2:8000/v1", False),
        ("http://192.168.1.20:1234/v1", False),
        ("http://ollama:11434", False),
        ("http://gpu-box.local:8000/v1", False),
        ("https://api.example.com/v1", True),
        ("http://8.8.8.8:8000/v1", True),
    ],
)
def test_remote_endpoint_detection(url: str, remote: bool):
    conf = {"llm_provider": "openai_compatible", "llm_base_url": url, "llm_model": "m"}
    assert llm.is_remote(conf) is remote


def test_readiness_reports_what_is_missing():
    assert llm.readiness({"llm_provider": ""})[0] is False
    ready, reason = llm.readiness({"llm_provider": "openai_compatible", "llm_model": "m"})
    assert not ready and "base URL" in reason
    ready, reason = llm.readiness({"llm_provider": "ollama"})
    assert not ready and "model" in reason
    assert llm.readiness({"llm_provider": "ollama", "llm_model": "qwen2.5"}) == (True, "")
    assert llm.readiness(
        {"llm_provider": "openai_compatible", "llm_base_url": "http://x:8080/v1", "llm_model": "m"}
    ) == (True, "")


def _drafting_item(client: TestClient, admin_token: str) -> dict:
    items = client.get("/api/setup-status", headers=auth(admin_token)).json()["items"]
    return next(i for i in items if i["key"] == "drafting")


def test_setup_checklist_tracks_readiness_and_discloses_remote_endpoints(
    client: TestClient, admin_token: str, library_dir: Path
):
    item = _drafting_item(client, admin_token)
    assert item["ready"] is False and "Off" in item["summary"]

    _configure(client, admin_token, llm_model="")
    item = _drafting_item(client, admin_token)
    assert item["ready"] is False and "model" in item["action"]

    _configure(client, admin_token)
    item = _drafting_item(client, admin_token)
    assert item["ready"] is True
    assert "nothing leaves your network" in item["summary"]

    _configure(
        client, admin_token, llm_provider="openai_compatible",
        llm_base_url="https://api.example.com/v1", llm_model="big-model",
    )
    item = _drafting_item(client, admin_token)
    assert item["ready"] is True
    assert "api.example.com" in item["summary"]
    assert "abstracts" in item["summary"] and "notes and highlights" in item["summary"]

    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    key = _keys(client, admin_token)[papers[0]["id"]]
    manuscript = _manuscript(client, admin_token, rf"\cite{{{key}}}")
    status = client.get(
        f"/api/manuscripts/{manuscript['id']}/draft-related-work", headers=auth(admin_token)
    ).json()
    assert status["remote"] is True and status["endpoint_host"] == "api.example.com"


def test_api_key_is_masked_for_the_browser_but_used_for_requests(
    client: TestClient, admin_token: str, library_dir: Path, monkeypatch
):
    saved = _configure(
        client, admin_token, llm_provider="openai_compatible",
        llm_base_url="http://127.0.0.1:8080/v1", llm_api_key="sk-local-abcdef123456",
    )
    assert saved["llm_api_key"] != "sk-local-abcdef123456"
    assert saved["llm_api_key"].endswith("3456")
    got = client.get("/api/server-settings", headers=auth(admin_token)).json()
    assert got["llm_api_key"] == saved["llm_api_key"]

    # Saving the form as-is sends the mask back; the stored key survives.
    client.put("/api/server-settings", json=got, headers=auth(admin_token))

    papers = seed_library(client, admin_token, library_dir, ["Alpha"])
    key = _keys(client, admin_token)[papers[0]["id"]]
    manuscript = _manuscript(client, admin_token, rf"\cite{{{key}}}")
    fake = FakeModel(rf"\cite{{{key}}}")
    monkeypatch.setattr(llm, "_post_json", fake)
    _draft(client, admin_token, manuscript)
    assert fake.calls[0]["url"] == "http://127.0.0.1:8080/v1/chat/completions"
    assert fake.calls[0]["headers"]["Authorization"] == "Bearer sk-local-abcdef123456"
    assert fake.calls[0]["payload"]["max_tokens"] == 1200

    # Clearing the field removes the key.
    client.put("/api/server-settings", json={"llm_api_key": ""}, headers=auth(admin_token))
    assert client.get("/api/server-settings", headers=auth(admin_token)).json()["llm_api_key"] == ""


def test_draft_sentences_link_to_their_closest_passage(
    client: TestClient, admin_token: str, tmp_path: Path, monkeypatch
):
    from conftest import make_text_pdf, scan
    from test_api import create_library

    folder = tmp_path / "support"
    folder.mkdir()
    make_text_pdf(folder / "a.pdf", "Spindles Paper",
                  "Sleep spindles predict overnight memory consolidation in older adults. "
                  "Results replicate across three cohorts.")
    make_text_pdf(folder / "b.pdf", "Graph Paper", "Graph neural networks fold proteins.")
    library_id = create_library(client, admin_token, folder)
    scan(client, admin_token, library_id)
    papers = _by_title(client.get(f"/api/libraries/{library_id}/papers",
                                  headers=auth(admin_token)).json())
    keys = _keys(client, admin_token)
    a, b = keys[papers["Spindles Paper"]["id"]], keys[papers["Graph Paper"]["id"]]
    manuscript = _manuscript(client, admin_token, rf"See \cite{{{a}}} and \cite{{{b}}}.")
    _configure(client, admin_token)
    monkeypatch.setattr(llm, "_post_json", FakeModel(
        rf"Sleep spindles predict memory consolidation in older adults \cite{{{a}}}. "
        rf"Transformers dominate machine translation benchmarks \cite{{{b}}}."))
    report = _draft(client, admin_token, manuscript)
    first, second = report["support"]
    assert first["citekey"] == a and first["supported"] and first["kind"] == "text"
    assert "Sleep spindles predict overnight memory consolidation" in first["quote"]
    anchor = client.get(f"/api/anchors/{first['anchor_id']}", headers=auth(admin_token)).json()
    assert anchor["page"] == 1 and anchor["source"] == "draft"
    assert second["citekey"] == b and not second["supported"] and second["quote"] is None

    monkeypatch.setattr(llm, "_post_json", FakeModel("NOT_FOUND"))
    report = _draft(client, admin_token, manuscript)
    assert report["text"] == "" and "don't support" in report["error"]
    assert report["support"] == []

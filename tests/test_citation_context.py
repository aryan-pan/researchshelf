import re
from pathlib import Path

from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_api import create_member
from test_reader_references import seed

from researchshelf import citecontext, llm

RESNET = "Deep Residual Learning for Image Recognition"


def run(client, token, paper_id, classify=True):
    resp = client.post(f"/api/papers/{paper_id}/citation-contexts",
                       json={"classify": classify}, headers=auth(token))
    assert resp.status_code == 202, resp.text
    return wait_job(client, token, resp.json())


def test_sentences_follow_numbered_markers():
    entries = [{"number": n, "text": f"Ref {n}", "first_author": "", "year": None,
                "year_suffix": ""} for n in (1, 2, 3)]
    text = ("Intro. Attention [1] works well. Depth helps [2, 3]. Nothing here [4].\n"
            "References\n[1] A. 2017.")
    found = citecontext.citing_sentences(text, "numbered", entries, {1})
    assert found == ["Depth helps [2, 3]."]


def test_author_year_markers():
    entries = [
        {"number": None, "text": "He, K. et al. 2016. Deep residual learning.",
         "first_author": "he", "year": 2016, "year_suffix": ""},
        {"number": None, "text": "Vaswani, A. 2017. Attention.",
         "first_author": "vaswani", "year": 2017, "year_suffix": ""},
    ]
    text = ("Residual links (He et al., 2016) ease training. Unlike He et al. (2016), we "
            "find no gain. Attention (Vaswani, 2017) is different.")
    found = citecontext.citing_sentences(text, "author_year", entries, {0})
    assert len(found) == 2 and found[1].startswith("Unlike He")


def test_parse_labels():
    assert citecontext.parse_labels('["supports", "mentions"]', 2) == ["supports", "mentions"]
    assert citecontext.parse_labels("1. contrasts\n2. Mentions", 2) == ["contrasts", "mentions"]
    assert citecontext.parse_labels('["supports"]', 2) is None
    assert citecontext.parse_labels('["agrees", "mentions"]', 2) is None


def test_citation_contexts_job(client: TestClient, admin_token: str, tmp_path: Path,
                               monkeypatch):
    library, papers = seed(client, admin_token, tmp_path / "lib")
    resnet = papers[RESNET]

    report = run(client, admin_token, resnet["id"])
    assert report["classified"] is False
    [item] = report["items"]
    assert item["paper"]["title"] == "Deep Networks Revisited"
    texts = [s["text"] for s in item["sentences"]]
    assert any("[2]" in t for t in texts) and all(s["stance"] is None for s in item["sentences"])

    client.put("/api/server-settings",
               json={"llm_provider": "anthropic", "llm_api_key": "sk-ant-test"},
               headers=auth(admin_token))
    prompts = []

    def fake(chat, params, timeout):
        prompts.append(params["messages"][0]["content"])
        count = len(re.findall(r"^\d+\. ", params["messages"][0]["content"], re.M))
        return {"text": str(["supports"] * count).replace("'", '"'), "stop_reason": "end_turn"}

    monkeypatch.setattr(llm, "_anthropic_message", fake)
    report = run(client, admin_token, resnet["id"])
    assert report["classified"] is True and RESNET in prompts[0]
    assert {s["stance"] for s in report["items"][0]["sentences"]} == {"supports"}
    assert run(client, admin_token, resnet["id"], classify=False)["classified"] is False

    # Nothing cites the citing paper itself.
    citing = papers["Deep Networks Revisited"]
    assert run(client, admin_token, citing["id"])["items"] == []

    outsider = create_member(client, admin_token, "out@lab.edu")
    resp = client.post(f"/api/papers/{resnet['id']}/citation-contexts", json={},
                       headers=auth(outsider))
    assert resp.status_code == 404

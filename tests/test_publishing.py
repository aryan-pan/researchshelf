import io
import zipfile
from pathlib import Path

import pytest
from conftest import auth, make_text_pdf, scan, wait_job
from fastapi.testclient import TestClient
from test_api import create_library, create_member
from test_gaps import seed
from test_latex import needs_engine

from researchshelf import bundle, overlap, templates
from researchshelf.latex import detect_engine


def _new(client, token, **body):
    resp = client.post("/api/manuscripts", json={"name": "Survey", **body}, headers=auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_templates(client: TestClient, admin_token: str):
    listed = client.get("/api/manuscripts/templates", headers=auth(admin_token)).json()
    ids = [t["id"] for t in listed]
    assert ids[0] == "article" and {"ieee", "acm", "slides", "poster", "thesis"} <= set(ids)
    assert all("available" in t for t in listed)

    plain = _new(client, admin_token)
    assert _new(client, admin_token, template="article")["content"] == plain["content"]
    assert _new(client, admin_token, template="nope")["content"] == plain["content"]
    ieee = _new(client, admin_token, template="ieee", name="On {Braces} \\x")["content"]
    assert ieee.startswith("\\documentclass[conference]{IEEEtran}")
    assert "\\title{On Braces x}" in ieee and "\\bibliographystyle{IEEEtran}" in ieee
    for template in templates.TEMPLATES:
        body = templates.render(template.id, "T")
        assert "{title}" not in body and "{intro}" not in body
        assert "\\bibliography{references}" in body
    rich = _new(client, admin_token, mode="rich", template="ieee")
    assert "documentclass" not in rich["content"]


@needs_engine
@pytest.mark.parametrize("template", [t.id for t in templates.TEMPLATES])
def test_templates_compile(client: TestClient, admin_token: str, library_dir: Path, template):
    engine = detect_engine()
    info = {t["id"]: t for t in templates.listing(engine)}[template]
    if not info["available"]:
        pytest.skip(f"{info['document_class']} is not installed")
    seed(client, admin_token, library_dir)
    manuscript = _new(client, admin_token, template=template)
    content = manuscript["content"].replace(
        "lands here.", "lands here~\\cite{vaswani2017attention}.", 1)
    client.patch(f"/api/manuscripts/{manuscript['id']}", json={"content": content},
                 headers=auth(admin_token))
    job = client.post(f"/api/manuscripts/{manuscript['id']}/compile", headers=auth(admin_token))
    report = wait_job(client, admin_token, job.json(), timeout=240)
    assert report["ok"] is True, report["log_tail"]
    checked = client.get(f"/api/manuscripts/{manuscript['id']}/bundle",
                         headers=auth(admin_token)).json()
    assert "main.bbl" in [f["name"] for f in checked["files"]]


def test_strip_comments():
    tex = ("% preamble note\n\\documentclass{article}\nA 50\\% rise % why\n"
           "B\\\\% newline then comment\n\\begin{verbatim}\n% kept\n\\end{verbatim}\n")
    assert bundle.strip_comments(tex) == (
        "\\documentclass{article}\nA 50\\% rise%\nB\\\\%\n"
        "\\begin{verbatim}\n% kept\n\\end{verbatim}\n")


def test_bundle(client: TestClient, admin_token: str, library_dir: Path):
    seed(client, admin_token, library_dir)
    manuscript = _new(client, admin_token)
    mid = manuscript["id"]
    content = manuscript["content"].replace(
        "\\section{Introduction}",
        "% TODO tighten\n\\section{Introduction}\n\\includegraphics{figs/plot}\n\\input{extra}\n"
        "See~\\cite{vaswani2017attention}.")
    client.patch(f"/api/manuscripts/{mid}", json={"content": content}, headers=auth(admin_token))
    client.post(f"/api/manuscripts/{mid}/files",
                files=[("files", ("plot.pdf", b"%PDF-1.4 fake", "application/pdf")),
                       ("files", ("my notes.txt", b"x", "text/plain"))],
                headers=auth(admin_token))

    checked = client.get(f"/api/manuscripts/{mid}/bundle", headers=auth(admin_token)).json()
    names = [f["name"] for f in checked["files"]]
    assert {"main.tex", "references.bib", "plot.pdf"} <= set(names)
    messages = " ".join(w["message"] for w in checked["warnings"])
    assert "\\input{extra}: no such file" in messages
    assert "points into a folder" in messages and "main.bbl" in messages
    assert "my notes.txt" in messages

    resp = client.get(f"/api/manuscripts/{mid}/bundle.zip", headers=auth(admin_token))
    assert resp.status_code == 200 and resp.headers["content-type"] == "application/zip"
    assert 'filename="survey-source.zip"' in resp.headers["content-disposition"]
    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    main = zf.read("main.tex").decode()
    assert "TODO tighten" not in main and "vaswani2017attention" in main
    assert b"vaswani2017attention" in zf.read("references.bib")
    kept = client.get(f"/api/manuscripts/{mid}/bundle.zip?strip=false", headers=auth(admin_token))
    assert b"TODO tighten" in zipfile.ZipFile(io.BytesIO(kept.content)).read("main.tex")

    data_dir = Path(client.app.state.settings.data_dir)
    bundle.bbl_path(data_dir, mid).write_text("\\begin{thebibliography}{1}\\end{thebibliography}")
    checked = client.get(f"/api/manuscripts/{mid}/bundle", headers=auth(admin_token)).json()
    assert "main.bbl" in [f["name"] for f in checked["files"]]
    assert not any("main.bbl" in w["message"] for w in checked["warnings"])

    outsider = create_member(client, admin_token, "out@lab.edu")
    assert client.get(f"/api/manuscripts/{mid}/bundle.zip",
                      headers=auth(outsider)).status_code == 404
    client.delete(f"/api/manuscripts/{mid}", headers=auth(admin_token))
    assert not bundle.bbl_path(data_dir, mid).exists()


SOURCE = ("Transformers replace recurrence with attention so that every token attends to "
          "every other token in the sequence at once, which makes training highly parallel "
          "and lets the model capture long range dependencies without vanishing gradients.")


def test_plain_text():
    tex = ("\\documentclass{article}\\begin{document}\\section{Intro} Hello $x^2$ world "
           "\\cite{a,b} % hidden\n\\begin{equation}E=mc^2\\end{equation}"
           "\\bibliography{references}\\end{document}")
    assert overlap.words(overlap.plain_text(tex, True)) == ["intro", "hello", "world"]
    md = "# Title\n\nSome **bold** text [@key] and `code` $y$."
    assert overlap.words(overlap.plain_text(md, False)) == [
        "title", "some", "bold", "text", "and", "code"]


def test_overlap_check(client: TestClient, admin_token: str, tmp_path: Path):
    folder = tmp_path / "lib"
    folder.mkdir()
    make_text_pdf(folder / "source.pdf", "Attention Paper", SOURCE)
    make_text_pdf(folder / "other.pdf", "Unrelated", "Graph neural networks pass messages "
                  "between neighbouring nodes in each layer of the network.")
    library_id = create_library(client, admin_token, folder)
    scan(client, admin_token, library_id)

    manuscript = _new(client, admin_token, mode="rich")
    body = ("# Background\n\nIn short, transformers replace recurrence with attention so that "
            "every token attends to every other token in the sequence at once, which makes "
            "training highly parallel. We study something else entirely here, with our own "
            "words and a fresh framing of the problem at hand.")
    client.patch(f"/api/manuscripts/{manuscript['id']}", json={"content": body},
                 headers=auth(admin_token))
    job = client.post(f"/api/manuscripts/{manuscript['id']}/overlap", headers=auth(admin_token))
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json())
    [source] = report["sources"]
    assert source["paper"]["title"] == "Attention Paper"
    assert source["matched_words"] >= 20 and 20 < report["percent"] < 80
    passage = source["passages"][0]
    assert passage["text"].startswith("transformers replace recurrence")
    assert "attention" in passage["context"]

    outsider = create_member(client, admin_token, "out@lab.edu")
    theirs = _new(client, outsider, mode="rich")
    client.patch(f"/api/manuscripts/{theirs['id']}", json={"content": body},
                 headers=auth(outsider))
    job = client.post(f"/api/manuscripts/{theirs['id']}/overlap", headers=auth(outsider))
    assert wait_job(client, outsider, job.json())["sources"] == []

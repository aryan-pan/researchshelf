from pathlib import Path

import pytest
from conftest import auth, wait_job
from fastapi.testclient import TestClient
from test_gaps import seed

from researchshelf import richtext
from researchshelf.latex import detect_engine

needs_engine = pytest.mark.skipif(
    detect_engine() is None, reason="no LaTeX engine installed"
)

SAMPLE = """# Findings

Transformers changed everything [@vaswani2017attention]. Some **bold** text,
some *emphasis*, a `snippet`, and a [link](https://example.org).

## Details

- first item
- second item with 100% & $signs

1. step one
2. step two

> A quotation worth keeping.

```
raw code & symbols
```

---

![A figure](plot.png)
"""


def test_parse_blocks_covers_the_toolbar():
    kinds = [b["type"] for b in richtext.parse_blocks(SAMPLE)]
    assert kinds == [
        "heading", "para", "heading", "list", "list", "quote", "code", "rule", "image",
    ]
    blocks = richtext.parse_blocks(SAMPLE)
    assert blocks[3]["items"] == ["first item", "second item with 100% & $signs"]
    assert blocks[4]["ordered"] is True
    assert blocks[6]["text"] == "raw code & symbols"
    assert blocks[8] == {"type": "image", "alt": "A figure", "src": "plot.png"}


def test_markdown_to_latex_escapes_and_cites():
    tex = richtext.markdown_to_latex(SAMPLE, "My 100% Draft")
    assert tex.startswith("\\documentclass")
    assert "\\title{My 100\\% Draft}" in tex
    assert "\\section{Findings}" in tex
    assert "\\subsection{Details}" in tex
    assert "\\citep{vaswani2017attention}" in tex
    assert "100\\% \\& \\$signs" in tex
    assert "\\textbf{bold}" in tex and "\\emph{emphasis}" in tex
    assert "\\href{https://example.org}{link}" in tex
    assert "\\begin{itemize}" in tex and "\\begin{enumerate}" in tex
    assert "\\begin{verbatim}\nraw code & symbols\n\\end{verbatim}" in tex
    assert "\\includegraphics" in tex
    assert "\\bibliography{references}" in tex
    assert tex.rstrip().endswith("\\end{document}")


def test_typographic_characters_survive_pdflatex():
    """Word/web punctuation aborts pdflatex unless it is translated."""
    tex = richtext.markdown_to_latex(
        "Patients aged 30–40 improved — “markedly” — at "
        "37°C with 5 µg (p ≤ 0.05).\n",
        "Trial",
    )
    body = tex.split("\\maketitle")[1]
    assert body.isascii(), body
    assert "30--40" in body
    assert "``markedly''" in body
    assert "\\textdegree{}" in body and "$\\mu$" in body and "$\\leq$" in body


def test_starter_template_is_pdflatex_safe():
    assert richtext.markdown_to_latex(richtext.RICH_TEMPLATE, "Draft").isascii()


def test_unsupported_characters_are_named_from_the_log():
    from researchshelf.latex import unsupported_characters

    log = "! LaTeX Error: Unicode character ❝ (U+275D)\n not set up for use.\n"
    assert unsupported_characters(log) == ["❝"]
    assert unsupported_characters("nothing wrong here") == []


def test_no_bibliography_without_citations():
    tex = richtext.markdown_to_latex("# Solo\n\nNo citations here.\n", "Solo")
    assert "\\bibliography{references}" not in tex


def test_cited_keys_ignores_code_and_bad_keys():
    md = "Real [@smith2020thing] and [@a; @b] but `[@notacite]`\n\n```\n[@nope]\n```\n"
    assert richtext.cited_keys(md) == ["smith2020thing", "a", "b"]
    assert richtext.cited_keys("A bracket [not a cite] stays text.") == []


def test_create_rich_manuscript_and_labels(
    client: TestClient, admin_token: str, library_dir: Path
):
    seed(client, admin_token, library_dir)
    created = client.post(
        "/api/manuscripts",
        json={"name": "Cohort Study", "mode": "rich"},
        headers=auth(admin_token),
    ).json()
    assert created["mode"] == "rich"
    assert created["content"].startswith("# Introduction")
    assert "\\documentclass" not in created["content"]

    detail = client.get(f"/api/manuscripts/{created['id']}", headers=auth(admin_token)).json()
    assert detail["mode"] == "rich"
    listed = client.get("/api/manuscripts", headers=auth(admin_token)).json()
    assert listed[0]["mode"] == "rich"

    labels = client.get("/api/manuscripts/citations", headers=auth(admin_token)).json()
    assert labels["vaswani2017attention"] == "Vaswani, 2017"

    body = "# Aim\n\nPrior work [@vaswani2017attention] helps.\n"
    client.patch(
        f"/api/manuscripts/{created['id']}",
        json={"content": body},
        headers=auth(admin_token),
    )
    tex = client.get(
        f"/api/manuscripts/{created['id']}/latex", headers=auth(admin_token)
    ).text
    assert "\\citep{vaswani2017attention}" in tex
    assert "\\section{Aim}" in tex


def test_latex_mode_is_untouched(client: TestClient, admin_token: str):
    created = client.post(
        "/api/manuscripts", json={"name": "TeX Draft"}, headers=auth(admin_token)
    ).json()
    assert created["mode"] == "latex"
    assert "\\bibliography{references}" in created["content"]
    tex = client.get(
        f"/api/manuscripts/{created['id']}/latex", headers=auth(admin_token)
    ).text
    assert tex == created["content"]


def test_docx_export_roundtrip(client: TestClient, admin_token: str, library_dir: Path):
    seed(client, admin_token, library_dir)
    created = client.post(
        "/api/manuscripts",
        json={"name": "Word Draft", "mode": "rich"},
        headers=auth(admin_token),
    ).json()
    client.patch(
        f"/api/manuscripts/{created['id']}",
        json={"content": SAMPLE},
        headers=auth(admin_token),
    )
    assert client.get(
        f"/api/manuscripts/{created['id']}/docx", headers=auth(admin_token)
    ).status_code == 404

    job = client.post(
        f"/api/manuscripts/{created['id']}/docx", headers=auth(admin_token)
    )
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json())
    assert report["ok"] is True and report["bytes"] > 0

    downloaded = client.get(
        f"/api/manuscripts/{created['id']}/docx", headers=auth(admin_token)
    )
    assert downloaded.status_code == 200
    assert downloaded.content[:2] == b"PK"
    detail = client.get(f"/api/manuscripts/{created['id']}", headers=auth(admin_token)).json()
    assert detail["has_docx"] is True and detail["docx_available"] is True


def test_docx_contains_resolved_citations_and_references():
    docx = pytest.importorskip("docx")
    data = richtext.render_docx(
        "# Aim\n\nPrior work [@k1] matters.\n",
        "Draft",
        {"k1": "Vaswani, 2017"},
        {"k1": "Vaswani, A. (2017). Attention is all you need. NeurIPS."},
    )
    from io import BytesIO

    text = "\n".join(p.text for p in docx.Document(BytesIO(data)).paragraphs)
    assert "(Vaswani, 2017)" in text
    assert "References" in text
    assert "Attention is all you need" in text


def test_docx_without_the_extra_is_friendly(
    client: TestClient, admin_token: str, monkeypatch
):
    from researchshelf.routers import manuscripts as router_module

    created = client.post(
        "/api/manuscripts",
        json={"name": "No Extra", "mode": "rich"},
        headers=auth(admin_token),
    ).json()
    monkeypatch.setattr(router_module, "docx_available", lambda: False)
    resp = client.post(
        f"/api/manuscripts/{created['id']}/docx", headers=auth(admin_token)
    )
    assert resp.status_code == 422
    assert "python-docx" in resp.json()["detail"]
    assert "researchshelf[docx]" in resp.json()["detail"]


def test_rich_mode_survives_delete_and_cleans_derived_files(
    client: TestClient, admin_token: str, tmp_path: Path
):
    created = client.post(
        "/api/manuscripts",
        json={"name": "Temporary", "mode": "rich"},
        headers=auth(admin_token),
    ).json()
    wait_job(
        client,
        admin_token,
        client.post(
            f"/api/manuscripts/{created['id']}/docx", headers=auth(admin_token)
        ).json(),
    )
    exported = tmp_path / "data" / "manuscripts" / f"ms-{created['id']}.docx"
    assert exported.is_file()
    client.delete(f"/api/manuscripts/{created['id']}", headers=auth(admin_token))
    assert not exported.exists()
    assert client.get("/api/manuscripts", headers=auth(admin_token)).json() == []


@needs_engine
def test_rich_manuscript_compiles_to_pdf(
    client: TestClient, admin_token: str, library_dir: Path
):
    seed(client, admin_token, library_dir)
    created = client.post(
        "/api/manuscripts",
        json={"name": "Rich Compile", "mode": "rich"},
        headers=auth(admin_token),
    ).json()
    client.patch(
        f"/api/manuscripts/{created['id']}",
        json={"content": "# Aim\n\nTransformers [@vaswani2017attention] matter.\n"},
        headers=auth(admin_token),
    )
    job = client.post(
        f"/api/manuscripts/{created['id']}/compile", headers=auth(admin_token)
    )
    assert job.status_code == 202
    report = wait_job(client, admin_token, job.json(), timeout=180)
    assert report["ok"] is True, report["log_tail"]
    pdf = client.get(f"/api/manuscripts/{created['id']}/pdf", headers=auth(admin_token))
    assert pdf.content.startswith(b"%PDF")

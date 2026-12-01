import io
from pathlib import Path

from conftest import auth, make_pdf, scan, wait_job
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from sqlalchemy import func, select
from test_api import create_member

from researchshelf import bibliography
from researchshelf.models import PaperBibliography

BODY = [
    "Deep Networks Revisited",
    "Attention models [1] replaced recurrence, and residual",
    "connections [2] made depth trainable [1, 2-4].",
]
# The scanner reads identifiers off the first two pages; keep the
# bibliography past them so the citing paper does not adopt one.
DISCUSSION = ["Discussion", "Further results are left for future work."]
REFERENCES = [
    "References",
    "[1] A. Vaswani, N. Shazeer, and N. Parmar. Attention is all you need.",
    "In NeurIPS, 2017. arXiv:1706.03762.",
    "[2] K. He, X. Zhang, S. Ren, and J. Sun. Deep residual learning for image",
    "recognition. In CVPR, 2016.",
    "[3] J. Doe. An obscure workshop note on [12] things, 2011.",
    "[4] S. Ioffe and C. Szegedy. Batch normalization: accelerating deep network",
    "training by reducing internal covariate shift. In ICML, 2015.",
]


def make_paper_pdf(path: Path, pages: list[list[str]], title: str) -> None:
    """A multi-page PDF with extractable text, one string per line."""

    def esc(s: str) -> str:
        return s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")

    streams = []
    for lines in pages:
        ops = ["BT /F1 10 Tf 60 740 Td 14 TL"] + [f"({esc(line)}) Tj T*" for line in lines]
        streams.append((" ".join(ops) + " ET").encode())
    count = len(pages)
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [%s] /Count %d >>"
        % (b" ".join(b"%d 0 R" % (4 + 2 * i) for i in range(count)), count),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, stream in enumerate(streams):
        objs.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % (5 + 2 * i)
        )
        objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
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
    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(out.getvalue())))
    writer.add_metadata({"/Title": title})
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        writer.write(fh)


def seed(client: TestClient, token: str, folder: Path) -> tuple[dict, dict]:
    """A library with the citing paper and a copy of reference [2]."""
    make_paper_pdf(folder / "citing.pdf", [BODY, DISCUSSION, REFERENCES], "Deep Networks Revisited")
    make_pdf(folder / "resnet.pdf", title="Deep Residual Learning for Image Recognition")
    library = client.post(
        "/api/libraries",
        json={"name": "Lab", "folder_path": str(folder)},
        headers=auth(token),
    ).json()
    scan(client, token, library["id"])
    papers = client.get(f"/api/libraries/{library['id']}/papers", headers=auth(token)).json()
    return library, {p["title"]: p for p in papers}


def parse(client: TestClient, token: str, paper: dict) -> dict:
    resp = client.post(f"/api/papers/{paper['id']}/bibliography", headers=auth(token))
    assert resp.status_code == 202, resp.text
    wait_job(client, token, resp.json())
    resp = client.get(f"/api/papers/{paper['id']}/bibliography", headers=auth(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


def lookup(client: TestClient, token: str, paper: dict, marker: str, **params) -> list[dict]:
    resp = client.get(
        f"/api/papers/{paper['id']}/bibliography/lookup",
        params={"marker": marker, **params},
        headers=auth(token),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_numeric_markers_expand_lists_and_ranges():
    assert bibliography.parse_numeric_marker("[14]") == [14]
    assert bibliography.parse_numeric_marker("[3, 7–9]") == [3, 7, 8, 9]
    assert bibliography.parse_numeric_marker("[1-3,5]") == [1, 2, 3, 5]
    assert bibliography.parse_numeric_marker("[2; 4]") == [2, 4]
    assert bibliography.parse_numeric_marker("[9-3]") == []  # reversed range
    assert bibliography.parse_numeric_marker("[1-500]") == []  # implausible span
    assert bibliography.parse_numeric_marker("[a]") == []


def test_numbered_bibliography_is_split_in_sequence():
    text = "\n".join(BODY + REFERENCES + ["Appendix A. Proofs", "[5] not an entry"])
    parsed = bibliography.parse_bibliography(text)
    assert parsed["style"] == "numbered"
    entries = parsed["entries"]
    assert [e["number"] for e in entries] == [1, 2, 3, 4]
    # A bracketed number inside an entry does not start a new one.
    assert "[12] things" in entries[2]["text"]
    assert entries[0]["arxiv_id"] == "1706.03762"
    assert entries[3]["text"].endswith("In ICML, 2015.")

    picked = bibliography.entries_for_marker("numbered", entries, "[1, 3-4]")
    assert [e["number"] for e in picked] == [1, 3, 4]
    # Out-of-range numbers map to nothing rather than a neighbour.
    assert bibliography.entries_for_marker("numbered", entries, "[9]") == []


def test_dot_numbered_bibliography():
    text = "Intro.\nREFERENCES\n1. A. One. First work title, 2001.\n2. B. Two. Second, 2002.\n" \
        "3. C. Three. Third work, 2003.\n"
    parsed = bibliography.parse_bibliography(text)
    assert parsed["style"] == "numbered"
    assert [e["first_author"] for e in parsed["entries"]] == ["one", "two", "three"]


def test_author_year_resolves_only_unique_matches():
    text = "\n".join(
        [
            "Body.",
            "References",
            "Vaswani, A., Shazeer, N., and Parmar, N. (2017). Attention is all you",
            "need. In NeurIPS.",
            "Smith, J. and Jones, K. (2019a). Smoothing operators for graphs.",
            "Smith, J. (2019b). A second paper. Another Journal.",
            "van der Maaten, L. and Hinton, G. (2008). Visualizing data using t-SNE.",
        ]
    )
    parsed = bibliography.parse_bibliography(text)
    assert parsed["style"] == "author_year"
    entries = parsed["entries"]

    def hits(marker, context=""):
        found = bibliography.entries_for_marker("author_year", entries, marker, context)
        return [e["text"][:12] for e in found]

    assert hits("(Vaswani et al., 2017)") == ["Vaswani, A.,"]
    assert hits("(2019a)", "as shown by Smith and Jones ") == ["Smith, J. an"]
    assert hits("(see Smith, 2019b; van der Maaten and Hinton, 2008)") == [
        "Smith, J. (2",
        "van der Maat",
    ]
    # Two Smith 2019 entries and no suffix: ambiguous, so nothing.
    assert hits("(Smith, 2019)") == []
    assert hits("(Nobody, 2017)") == []


def test_lookup_resolves_library_external_and_unresolved(
    client: TestClient, admin_token: str, library_dir: Path
):
    _library, papers = seed(client, admin_token, library_dir)
    citing = papers["Deep Networks Revisited"]
    resnet = papers["Deep Residual Learning for Image Recognition"]

    before = client.get(f"/api/papers/{citing['id']}/bibliography", headers=auth(admin_token))
    assert before.json()["status"] == "missing"
    assert lookup(client, admin_token, citing, "[1]") == []

    # A stored reference supplies the identifier the entry text lacks.
    client.put(
        f"/api/papers/{citing['id']}/references",
        json=[
            {
                "doi": "10.5555/bn",
                "title": "Batch Normalization: Accelerating Deep Network Training "
                "by Reducing Internal Covariate Shift",
                "year": 2015,
            }
        ],
        headers=auth(admin_token),
    )

    bib = parse(client, admin_token, citing)
    assert bib["status"] == "ready" and bib["style"] == "numbered"
    assert [e["number"] for e in bib["entries"]] == [1, 2, 3, 4]

    targets = lookup(client, admin_token, citing, "[1, 2-4]")
    assert [t["number"] for t in targets] == [1, 2, 3, 4]
    first, second, third, fourth = targets

    assert first["status"] == "external"
    assert first["arxiv_id"] == "1706.03762"

    assert second["status"] == "library"
    assert second["paper_id"] == resnet["id"]
    assert second["title"] == "Deep Residual Learning for Image Recognition"
    assert second["library_name"] == "Lab"

    assert third["status"] == "unresolved"
    assert third["text"] == "J. Doe. An obscure workshop note on [12] things, 2011."

    assert fourth["status"] == "external"
    assert fourth["doi"] == "10.5555/bn"
    assert fourth["title"].startswith("Batch Normalization")


def test_library_hint_only_considers_readable_libraries(
    client: TestClient, admin_token: str, tmp_path: Path
):
    member = create_member(client, admin_token, "reader@lab.edu")
    library, papers = seed(client, admin_token, tmp_path / "shared")
    client.post(
        f"/api/libraries/{library['id']}/members",
        json={"email": "reader@lab.edu", "role": "viewer"},
        headers=auth(admin_token),
    )
    # Reference [1] is held only in a library the member cannot read.
    private = tmp_path / "private"
    make_pdf(private / "attn.pdf", title="Attention Is All You Need")
    hidden = client.post(
        "/api/libraries",
        json={"name": "Private", "folder_path": str(private)},
        headers=auth(admin_token),
    ).json()
    scan(client, admin_token, hidden["id"])

    citing = papers["Deep Networks Revisited"]
    parse(client, member, citing)

    assert lookup(client, admin_token, citing, "[1]")[0]["status"] == "library"
    as_member = lookup(client, member, citing, "[1]")[0]
    assert as_member["status"] == "external"
    assert as_member["paper_id"] is None and as_member["library_name"] is None


def test_non_members_get_404(client: TestClient, admin_token: str, library_dir: Path):
    outsider = create_member(client, admin_token, "outsider@lab.edu")
    _library, papers = seed(client, admin_token, library_dir)
    citing = papers["Deep Networks Revisited"]
    parse(client, admin_token, citing)
    base = f"/api/papers/{citing['id']}/bibliography"
    assert client.get(base, headers=auth(outsider)).status_code == 404
    assert client.post(base, headers=auth(outsider)).status_code == 404
    resp = client.get(f"{base}/lookup", params={"marker": "[1]"}, headers=auth(outsider))
    assert resp.status_code == 404


def test_cache_for_a_different_pdf_is_ignored(
    client: TestClient, admin_token: str, library_dir: Path
):
    """A row whose file hash doesn't match the paper (a reused row id, or a
    replaced PDF) is never served."""
    _library, papers = seed(client, admin_token, library_dir)
    citing = papers["Deep Networks Revisited"]
    with client.app.state.sessionmaker() as db:
        db.add(
            PaperBibliography(
                paper_id=citing["id"],
                file_sha256="someone-elses-pdf",
                style="numbered",
                entries_json='[{"number": 1, "text": "leaked"}]',
            )
        )
        db.commit()
    resp = client.get(f"/api/papers/{citing['id']}/bibliography", headers=auth(admin_token))
    assert resp.json()["status"] == "missing"
    assert lookup(client, admin_token, citing, "[1]") == []


def test_merge_removes_the_merged_papers_bibliography(
    client: TestClient, admin_token: str, library_dir: Path
):
    title = "Deep Networks Revisited Once More"
    make_paper_pdf(library_dir / "a.pdf", [BODY, REFERENCES], title)
    make_paper_pdf(library_dir / "b.pdf", [BODY, REFERENCES, ["Extra page"]], title)
    library = client.post(
        "/api/libraries",
        json={"name": "Dupes", "folder_path": str(library_dir)},
        headers=auth(admin_token),
    ).json()
    scan(client, admin_token, library["id"])
    keep, merged = client.get(
        f"/api/libraries/{library['id']}/papers", headers=auth(admin_token)
    ).json()
    parse(client, admin_token, keep)
    parse(client, admin_token, merged)

    resp = client.post(
        f"/api/libraries/{library['id']}/duplicates/merge",
        json={"keep_id": keep["id"], "merge_ids": [merged["id"]]},
        headers=auth(admin_token),
    )
    assert resp.status_code == 200, resp.text
    with client.app.state.sessionmaker() as db:
        left = db.scalar(
            select(func.count(PaperBibliography.id)).where(
                PaperBibliography.paper_id == merged["id"]
            )
        )
        assert left == 0
    kept = client.get(f"/api/papers/{keep['id']}/bibliography", headers=auth(admin_token))
    assert kept.json()["status"] == "ready"


def test_ocr_text_changes_invalidate_the_cache(
    client: TestClient, admin_token: str, library_dir: Path
):
    from researchshelf import ocr
    from researchshelf.models import Paper

    _library, papers = seed(client, admin_token, library_dir)
    citing = papers["Deep Networks Revisited"]
    parse(client, admin_token, citing)
    data_dir = client.app.state.settings.data_dir
    with client.app.state.sessionmaker() as db:
        paper = db.get(Paper, citing["id"])
        ocr._store_ocr_text(db, paper, "recognized text " * 10, data_dir)
    resp = client.get(f"/api/papers/{citing['id']}/bibliography", headers=auth(admin_token))
    assert resp.json()["status"] == "missing"

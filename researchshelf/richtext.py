"""Rich-text manuscripts: Markdown in, submission-ready documents out.

The average researcher writes prose, not TeX. A rich-text manuscript stores
Markdown in ``Manuscript.content`` and cites the shelf with ``[@citekey]``,
the same citekeys ``bibtex._citekey`` gives every paper. Export goes two
ways from one parsed document: Markdown → LaTeX → the existing compile path
(so PDF needs no dependency the LaTeX editor did not already need), and
Markdown → ``.docx`` through the optional ``python-docx`` extra. Neither
route is required for the other, so rich text stays useful on a server with
no LaTeX engine at all.
"""

import re
from io import BytesIO
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from .latex import MANUSCRIPTS_DIR, papers_with_citekeys
from .models import Manuscript, ManuscriptFormat, Paper, User

MODE_RICH = "rich"
MODE_LATEX = "latex"
MODES = (MODE_LATEX, MODE_RICH)

DOCX_MISSING = (
    "Word export needs the optional python-docx package. Install it on the "
    "server with `pip install \"researchshelf[docx]\"` (or `pip install "
    "python-docx`) and restart ResearchShelf. Your draft is safe — you can "
    "export a PDF or copy the Markdown in the meantime."
)

RICH_TEMPLATE = """# Introduction

Write here in plain language. **Bold**, *italic*, lists and headings are
all you need, and the toolbar above adds them for you.

Cite anything on your shelf with the Cite button; it drops a marker into
the text, and the reference list is built for you when you export to PDF
or Word.

## Methods

## Results

## Discussion
"""

_LATEX_ESCAPES = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "$": r"\$",
    "&": r"\&",
    "#": r"\#",
    "^": r"\textasciicircum{}",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "%": r"\%",
}

# Typographic characters a word processor or a web page hands people, mapped
# to what every LaTeX engine understands. pdflatex aborts on the rest, so the
# common ones are translated rather than passed through.
_UNICODE_TO_LATEX = {
    " ": "~", " ": "~",
    " ": r"\,", " ": r"\,", " ": r"\,",
    " ": " ", " ": " ", " ": " ", " ": " ",
    " ": " ", " ": " ", " ": " ", " ": " ",
    " ": " ", "　": " ",
    "​": "", "‌": "", "‍": "", "﻿": "",
    "‐": "-", "‑": "-", "‒": "--", "–": "--", "—": "---",
    "―": "---", "−": "$-$",
    "‘": "`", "’": "'", "‚": ",", "“": "``", "”": "''",
    "„": ",,", "′": "$'$", "″": "$''$",
    "❝": "``", "❞": "''", "«": "<<", "»": ">>",
    "…": r"\ldots{}", "•": r"\textbullet{}", "·": r"\textperiodcentered{}",
    "°": r"\textdegree{}", "™": r"\texttrademark{}",
    "©": r"\textcopyright{}", "®": r"\textregistered{}",
    "×": r"$\times$", "÷": r"$\div$", "±": r"$\pm$",
    "≤": r"$\leq$", "≥": r"$\geq$", "≈": r"$\approx$",
    "≠": r"$\neq$", "∞": r"$\infty$", "∑": r"$\sum$",
    "√": r"$\sqrt{\ }$", "→": r"$\rightarrow$", "←": r"$\leftarrow$",
    "↔": r"$\leftrightarrow$", "⇒": r"$\Rightarrow$",
    "½": r"$\frac{1}{2}$", "¼": r"$\frac{1}{4}$", "¾": r"$\frac{3}{4}$",
    "†": r"\dag{}", "‡": r"\ddag{}", "§": r"\S{}", "¶": r"\P{}",
    "α": r"$\alpha$", "β": r"$\beta$", "γ": r"$\gamma$",
    "δ": r"$\delta$", "ε": r"$\varepsilon$", "θ": r"$\theta$",
    "λ": r"$\lambda$", "μ": r"$\mu$", "µ": r"$\mu$",
    "π": r"$\pi$", "ρ": r"$\rho$", "σ": r"$\sigma$",
    "τ": r"$\tau$", "φ": r"$\phi$", "χ": r"$\chi$",
    "ω": r"$\omega$", "Δ": r"$\Delta$", "Ω": r"$\Omega$",
    "Σ": r"$\Sigma$",
}

_SECTIONS = ("section", "subsection", "subsubsection", "paragraph", "subparagraph")

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET_RE = re.compile(r"^[-*+]\s+(.*)$")
_ORDERED_RE = re.compile(r"^\d+[.)]\s+(.*)$")
_RULE_RE = re.compile(r"^(-{3,}|\*{3,}|_{3,})$")
_FENCE_RE = re.compile(r"^```")
_CITEKEY_RE = re.compile(r"^[A-Za-z0-9:._-]+$")
_IMAGE_ONLY_RE = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+)\)$")

_INLINE_RE = re.compile(
    r"!\[(?P<ialt>[^\]]*)\]\((?P<isrc>[^)\s]+)\)"
    r"|\[(?P<cite>@[^\]]+)\]"
    r"|\[(?P<ltext>[^\]]+)\]\((?P<lurl>[^)\s]+)\)"
    r"|\*\*(?P<bold>.+?)\*\*"
    r"|__(?P<bold2>.+?)__"
    r"|(?<!\w)\*(?P<italic>[^*\n]+)\*"
    r"|(?<!\w)_(?P<italic2>[^_\n]+)_"
    r"|`(?P<code>[^`]+)`"
)


def latex_escape(value: str) -> str:
    return "".join(
        _LATEX_ESCAPES.get(ch) or _UNICODE_TO_LATEX.get(ch, ch) for ch in value
    )


def get_mode(db: Session, manuscript_id: int) -> str:
    row = (
        db.query(ManuscriptFormat)
        .filter(ManuscriptFormat.manuscript_id == manuscript_id)
        .one_or_none()
    )
    return row.mode if row and row.mode in MODES else MODE_LATEX


def mode_map(db: Session, manuscript_ids: list[int]) -> dict[int, str]:
    if not manuscript_ids:
        return {}
    rows = (
        db.query(ManuscriptFormat)
        .filter(ManuscriptFormat.manuscript_id.in_(manuscript_ids))
        .all()
    )
    modes = {r.manuscript_id: r.mode for r in rows if r.mode in MODES}
    return {mid: modes.get(mid, MODE_LATEX) for mid in manuscript_ids}


def set_mode(db: Session, manuscript_id: int, mode: str) -> None:
    """Record the editing mode. LaTeX is the absence of a row, so existing
    manuscripts need no migration."""
    row = (
        db.query(ManuscriptFormat)
        .filter(ManuscriptFormat.manuscript_id == manuscript_id)
        .one_or_none()
    )
    if mode == MODE_LATEX:
        if row is not None:
            db.delete(row)
        return
    if row is None:
        db.add(ManuscriptFormat(manuscript_id=manuscript_id, mode=mode))
    else:
        row.mode = mode


def clear_mode(db: Session, manuscript_id: int) -> None:
    set_mode(db, manuscript_id, MODE_LATEX)


def _cite_keys(raw: str) -> list[str]:
    keys = []
    for part in raw.split(";"):
        key = part.strip().lstrip("@").strip()
        if key and _CITEKEY_RE.match(key):
            keys.append(key)
    return keys


def inline_tokens(text: str) -> list[tuple]:
    """Split a line of Markdown into ("text"|"bold"|"italic"|"code"|"link"|
    "image"|"cite", …) tokens. Unrecognized markup stays literal text."""
    tokens: list[tuple] = []
    pos = 0
    for match in _INLINE_RE.finditer(text):
        groups = match.groupdict()
        if groups["cite"] is not None:
            keys = _cite_keys(groups["cite"])
            if not keys:
                continue
        if match.start() > pos:
            tokens.append(("text", text[pos : match.start()]))
        pos = match.end()
        if groups["ialt"] is not None:
            tokens.append(("image", groups["ialt"], groups["isrc"]))
        elif groups["cite"] is not None:
            tokens.append(("cite", _cite_keys(groups["cite"])))
        elif groups["ltext"] is not None:
            tokens.append(("link", groups["ltext"], groups["lurl"]))
        elif groups["bold"] is not None or groups["bold2"] is not None:
            tokens.append(("bold", groups["bold"] or groups["bold2"]))
        elif groups["italic"] is not None or groups["italic2"] is not None:
            tokens.append(("italic", groups["italic"] or groups["italic2"]))
        else:
            tokens.append(("code", groups["code"]))
    if pos < len(text):
        tokens.append(("text", text[pos:]))
    return tokens


def parse_blocks(markdown: str) -> list[dict[str, Any]]:
    """Markdown → a flat list of blocks. Deliberately a small subset:
    headings, paragraphs, quotes, fenced code, flat bullet/number lists,
    rules and images — everything the toolbar can produce."""
    blocks: list[dict[str, Any]] = []
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if not stripped:
            index += 1
            continue
        if _FENCE_RE.match(stripped):
            index += 1
            code: list[str] = []
            while index < len(lines) and not _FENCE_RE.match(lines[index].strip()):
                code.append(lines[index])
                index += 1
            index += 1
            blocks.append({"type": "code", "text": "\n".join(code)})
            continue
        if _RULE_RE.match(stripped):
            blocks.append({"type": "rule"})
            index += 1
            continue
        heading = _HEADING_RE.match(stripped)
        if heading:
            blocks.append(
                {
                    "type": "heading",
                    "level": len(heading.group(1)),
                    "text": heading.group(2).strip(),
                }
            )
            index += 1
            continue
        if stripped.startswith(">"):
            quote: list[str] = []
            while index < len(lines) and lines[index].strip().startswith(">"):
                quote.append(lines[index].strip().lstrip(">").strip())
                index += 1
            blocks.append({"type": "quote", "text": " ".join(quote).strip()})
            continue
        bullet, ordered = _BULLET_RE.match(stripped), _ORDERED_RE.match(stripped)
        if bullet or ordered:
            is_ordered = ordered is not None
            items: list[str] = []
            while index < len(lines):
                current = lines[index].strip()
                match = _ORDERED_RE.match(current) if is_ordered else _BULLET_RE.match(current)
                if not match:
                    break
                items.append(match.group(1).strip())
                index += 1
            blocks.append({"type": "list", "ordered": is_ordered, "items": items})
            continue
        image = _IMAGE_ONLY_RE.match(stripped)
        if image:
            blocks.append({"type": "image", "alt": image.group(1), "src": image.group(2)})
            index += 1
            continue
        para: list[str] = []
        while index < len(lines):
            current = lines[index].strip()
            if (
                not current
                or _HEADING_RE.match(current)
                or _BULLET_RE.match(current)
                or _ORDERED_RE.match(current)
                or _RULE_RE.match(current)
                or _FENCE_RE.match(current)
                or current.startswith(">")
            ):
                break
            para.append(current)
            index += 1
        blocks.append({"type": "para", "text": " ".join(para)})
    return blocks


def cited_keys(markdown: str) -> list[str]:
    """Citekeys referenced by the document, in first-appearance order."""
    keys: list[str] = []
    for block in parse_blocks(markdown):
        texts = block.get("items", []) if block["type"] == "list" else [block.get("text", "")]
        if block["type"] == "code":
            continue
        for text in texts:
            for token in inline_tokens(text):
                if token[0] == "cite":
                    for key in token[1]:
                        if key not in keys:
                            keys.append(key)
    return keys


def _author_label(paper: Paper) -> str:
    def surname(name: str) -> str:
        parts = name.replace(",", " ").split()
        return parts[-1] if parts else name
    authors = [a for a in paper.authors if a.strip()]
    if not authors:
        return "Anonymous"
    if len(authors) == 1:
        return surname(authors[0])
    if len(authors) == 2:
        return f"{surname(authors[0])} & {surname(authors[1])}"
    return f"{surname(authors[0])} et al."


def _citation_label(paper: Paper) -> str:
    return f"{_author_label(paper)}, {paper.year if paper.year else 'n.d.'}"


def _reference_entry(paper: Paper) -> str:
    parts = [", ".join(paper.authors) or "Anonymous"]
    parts.append(f"({paper.year})" if paper.year else "(n.d.)")
    parts.append((paper.title or "Untitled").rstrip("."))
    if paper.venue:
        parts.append(paper.venue.rstrip("."))
    if paper.doi:
        parts.append(f"https://doi.org/{paper.doi}")
    elif paper.arxiv_id:
        parts.append(f"arXiv:{paper.arxiv_id}")
    return ". ".join(p for p in parts if p) + "."


def citation_labels(db: Session, owner: User) -> dict[str, str]:
    """citekey → the in-text label rich text shows, e.g. "Vaswani et al.,
    2017". Backs the editor preview and the .docx export."""
    return {key: _citation_label(paper) for paper, key in papers_with_citekeys(db, owner)}


def reference_entries(db: Session, owner: User) -> dict[str, str]:
    """citekey → a formatted reference-list line."""
    return {key: _reference_entry(paper) for paper, key in papers_with_citekeys(db, owner)}


def _latex_inline(text: str) -> str:
    out: list[str] = []
    for token in inline_tokens(text):
        kind = token[0]
        if kind == "text":
            out.append(latex_escape(token[1]))
        elif kind == "bold":
            out.append(rf"\textbf{{{latex_escape(token[1])}}}")
        elif kind == "italic":
            out.append(rf"\emph{{{latex_escape(token[1])}}}")
        elif kind == "code":
            out.append(rf"\texttt{{{latex_escape(token[1])}}}")
        elif kind == "cite":
            out.append(rf"\citep{{{','.join(token[1])}}}")
        elif kind == "link":
            out.append(rf"\href{{{token[2]}}}{{{latex_escape(token[1])}}}")
        elif kind == "image":
            out.append(
                r"\includegraphics[width=\linewidth,keepaspectratio]{%s}" % token[2]
            )
    return "".join(out)


def markdown_to_latex(
    markdown: str, title: str, bibstyle: str = "plainnat", numeric: bool = False
) -> str:
    """A complete LaTeX document, ready for ``latex.compile_manuscript``."""
    body: list[str] = []
    for block in parse_blocks(markdown):
        kind = block["type"]
        if kind == "heading":
            level = min(block["level"], len(_SECTIONS)) - 1
            body.append(rf"\{_SECTIONS[level]}{{{_latex_inline(block['text'])}}}")
        elif kind == "para":
            body.append(_latex_inline(block["text"]))
        elif kind == "quote":
            body.append(
                "\\begin{quote}\n%s\n\\end{quote}" % _latex_inline(block["text"])
            )
        elif kind == "code":
            body.append("\\begin{verbatim}\n%s\n\\end{verbatim}" % block["text"])
        elif kind == "rule":
            body.append(r"\par\noindent\hrulefill\par")
        elif kind == "image":
            body.append(
                "\\begin{figure}[htbp]\n\\centering\n"
                "\\includegraphics[width=\\linewidth,keepaspectratio]{%s}\n"
                "%s\\end{figure}"
                % (
                    block["src"],
                    (
                        f"\\caption{{{latex_escape(block['alt'])}}}\n"
                        if block["alt"]
                        else ""
                    ),
                )
            )
        elif kind == "list":
            env = "enumerate" if block["ordered"] else "itemize"
            items = "\n".join(rf"\item {_latex_inline(i)}" for i in block["items"])
            body.append(f"\\begin{{{env}}}\n{items}\n\\end{{{env}}}")
    bibliography = ""
    if cited_keys(markdown):
        bibliography = f"\n\\bibliographystyle{{{bibstyle}}}\n\\bibliography{{references}}\n"
    return (
        "\\documentclass[11pt]{article}\n"
        "\\usepackage[utf8]{inputenc}\n"
        "\\usepackage[T1]{fontenc}\n"
        "\\usepackage{textcomp}\n"
        "\\usepackage[margin=1in]{geometry}\n"
        "\\usepackage{graphicx}\n"
        + ("\\usepackage[numbers]{natbib}\n" if numeric else "\\usepackage{natbib}\n")
        + "\\usepackage{hyperref}\n"
        "\\setlength{\\parskip}{0.6em}\n\n"
        f"\\title{{{latex_escape(title)}}}\n"
        "\\author{}\n\\date{\\today}\n\n"
        "\\begin{document}\n\\maketitle\n\n"
        + "\n\n".join(body)
        + "\n"
        + bibliography
        + "\\end{document}\n"
    )


def docx_available() -> bool:
    try:
        import docx  # noqa: F401
    except ImportError:
        return False
    return True


def _docx_hyperlink(paragraph, text: str, url: str) -> None:
    from docx.oxml.ns import qn
    from docx.oxml.shared import OxmlElement

    part = paragraph.part
    rel_id = part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), rel_id)
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    for tag, value in (("w:color", "0563C1"), ("w:u", "single")):
        element = OxmlElement(tag)
        element.set(qn("w:val"), value)
        props.append(element)
    run.append(props)
    node = OxmlElement("w:t")
    node.text = text
    run.append(node)
    link.append(run)
    paragraph._p.append(link)


def _docx_runs(
    paragraph, text: str, labels: dict[str, str], wrap: tuple[str, str, str] = ("(", ")", "; ")
) -> None:
    for token in inline_tokens(text):
        kind = token[0]
        if kind == "link":
            _docx_hyperlink(paragraph, token[1], token[2])
        elif kind == "cite":
            shown = wrap[2].join(labels.get(k, k) for k in token[1])
            paragraph.add_run(f"{wrap[0]}{shown}{wrap[1]}")
        elif kind == "image":
            paragraph.add_run(token[1] or token[2])
        else:
            run = paragraph.add_run(token[1])
            run.bold = kind == "bold"
            run.italic = kind == "italic"
            if kind == "code":
                run.font.name = "Consolas"


def render_docx(
    markdown: str,
    title: str,
    labels: dict[str, str],
    references: dict[str, str] | list[str],
    assets_dir: Path | None = None,
    wrap: tuple[str, str, str] = ("(", ")", "; "),
) -> bytes:
    """The manuscript as a .docx byte stream, with in-text citations resolved
    to author-year (or the labels and brackets given) and a generated reference
    list: ``references`` is citekey → entry (sorted alphabetically) or the
    already ordered entries. Raises RuntimeError with
    install guidance when python-docx is absent."""
    try:
        from docx import Document
        from docx.shared import Inches
    except ImportError as exc:
        raise RuntimeError(DOCX_MISSING) from exc

    document = Document()
    document.add_heading(title, 0)
    for block in parse_blocks(markdown):
        kind = block["type"]
        if kind == "heading":
            document.add_heading("", min(block["level"], 4))
            _docx_runs(document.paragraphs[-1], block["text"], labels, wrap)
        elif kind == "para":
            _docx_runs(document.add_paragraph(), block["text"], labels, wrap)
        elif kind == "quote":
            _docx_runs(document.add_paragraph(style="Quote"), block["text"], labels, wrap)
        elif kind == "code":
            run = document.add_paragraph().add_run(block["text"])
            run.font.name = "Consolas"
        elif kind == "rule":
            document.add_paragraph("―" * 24)
        elif kind == "list":
            style = "List Number" if block["ordered"] else "List Bullet"
            for item in block["items"]:
                _docx_runs(document.add_paragraph(style=style), item, labels, wrap)
        elif kind == "image":
            path = (assets_dir / Path(block["src"]).name) if assets_dir else None
            if path is not None and path.is_file():
                try:
                    document.add_picture(str(path), width=Inches(6))
                except Exception:
                    document.add_paragraph(f"[image: {block['src']}]")
            else:
                document.add_paragraph(f"[image: {block['src']}]")
            if block["alt"]:
                document.add_paragraph(block["alt"], style="Caption")
    keys = cited_keys(markdown)
    if isinstance(references, dict):
        entries = sorted(references.get(key, key) for key in keys)
    else:
        entries = list(references) if keys else []
    if entries:
        document.add_heading("References", 1)
        for entry in entries:
            document.add_paragraph(entry)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def docx_path(data_dir: Path, manuscript: Manuscript) -> Path:
    return data_dir / MANUSCRIPTS_DIR / f"ms-{manuscript.id}.docx"

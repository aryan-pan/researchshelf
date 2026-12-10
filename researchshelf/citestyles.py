"""Citation styles for rich-text manuscripts: in-text labels and the
reference list for the preview and Word export, plus the BibTeX style a
PDF compile uses. ``author-year`` is the original format and the default
for manuscripts without a chosen style.

Numeric styles number works in order of first citation; author–date
styles sort the reference list alphabetically.
"""

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ManuscriptStyle, Paper

DEFAULT_STYLE = "author-year"


@dataclass(frozen=True)
class Style:
    key: str
    label: str
    numeric: bool
    open: str
    close: str
    separator: str
    natbib: str
    in_text: Callable[[Paper], str]
    entry: Callable[[Paper, int], str]
    example: str


def _split(name: str) -> tuple[str, list[str]]:
    """(surname, given names) from "First M. Last" or "Last, First M."."""
    name = " ".join(name.split())
    if "," in name:
        last, _, given = name.partition(",")
        return last.strip(), given.split()
    parts = name.split()
    if len(parts) == 1:
        return parts[0], []
    particles = {"van", "von", "de", "der", "den", "da", "di", "del", "la", "le"}
    i = len(parts) - 1
    while i > 1 and parts[i - 1].lower() in particles:
        i -= 1
    return " ".join(parts[i:]), parts[:i]


def _initials(given: list[str], dots: bool = True, spaced: bool = True) -> str:
    letters = []
    for word in given:
        for piece in word.split("-"):
            if piece and piece[0].isalpha():
                letters.append(piece[0].upper() + ("." if dots else ""))
    return (" " if spaced else "").join(letters)


def _authors(paper: Paper) -> list[str]:
    return [a for a in paper.authors if a.strip()]


def _year(paper: Paper) -> str:
    return str(paper.year) if paper.year else "n.d."


def _title(paper: Paper) -> str:
    return (paper.title or "Untitled").strip().rstrip(".")


def _link(paper: Paper, prefix: str = "https://doi.org/") -> str:
    if paper.doi:
        return f"{prefix}{paper.doi}"
    if paper.arxiv_id:
        return f"arXiv:{paper.arxiv_id}"
    return ""


def _surname_label(paper: Paper, joiner: str, et_al: str = "et al.") -> str:
    names = [_split(a)[0] for a in _authors(paper)]
    if not names:
        return "Anonymous"
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} {joiner} {names[1]}"
    return f"{names[0]} {et_al}"


def _join(items: list[str], last: str, comma_before_last: bool = True) -> str:
    if len(items) <= 1:
        return "".join(items)
    if len(items) == 2:
        return f"{items[0]}{',' if comma_before_last and last != '&' else ''} {last} {items[1]}"
    return ", ".join(items[:-1]) + ("," if comma_before_last else "") + f" {last} {items[-1]}"


# ------------------------------------------------------------------ styles


def _legacy_label(paper: Paper) -> str:
    def surname(name: str) -> str:
        parts = name.replace(",", " ").split()
        return parts[-1] if parts else name

    authors = _authors(paper)
    if not authors:
        who = "Anonymous"
    elif len(authors) == 1:
        who = surname(authors[0])
    elif len(authors) == 2:
        who = f"{surname(authors[0])} & {surname(authors[1])}"
    else:
        who = f"{surname(authors[0])} et al."
    return f"{who}, {_year(paper)}"


def _legacy_entry(paper: Paper, _n: int) -> str:
    parts = [", ".join(paper.authors) or "Anonymous", f"({paper.year})" if paper.year else "(n.d.)"]
    parts.append(_title(paper))
    if paper.venue:
        parts.append(paper.venue.rstrip("."))
    if paper.doi:
        parts.append(f"https://doi.org/{paper.doi}")
    elif paper.arxiv_id:
        parts.append(f"arXiv:{paper.arxiv_id}")
    return ". ".join(p for p in parts if p) + "."


def _apa_entry(paper: Paper, _n: int) -> str:
    names = []
    for a in _authors(paper)[:20]:
        last, given = _split(a)
        names.append(f"{last}, {_initials(given)}".rstrip(", "))
    who = _join(names, "&") if names else _title(paper)
    out = f"{who} ({_year(paper)}). "
    if names:
        out += f"{_title(paper)}. "
    if paper.venue:
        out += f"{paper.venue.rstrip('.')}. "
    return (out + _link(paper)).strip()


def _chicago_entry(paper: Paper, _n: int) -> str:
    names = []
    for i, a in enumerate(_authors(paper)[:10]):
        last, given = _split(a)
        names.append(f"{last}, {' '.join(given)}".rstrip(", ") if i == 0 else a.strip())
    who = _join(names, "and") if names else "Anonymous"
    out = f"{who}. {_year(paper)}. “{_title(paper)}.”"
    if paper.venue:
        out += f" {paper.venue.rstrip('.')}."
    link = _link(paper)
    return f"{out} {link}." if link else out


def _harvard_entry(paper: Paper, _n: int) -> str:
    names = []
    for a in _authors(paper):
        last, given = _split(a)
        names.append(f"{last}, {_initials(given, spaced=False)}".rstrip(", "))
    who = _join(names, "and", comma_before_last=False) if names else "Anonymous"
    out = f"{who} ({_year(paper)}) ‘{_title(paper)}’"
    if paper.venue:
        out += f", {paper.venue.rstrip('.')}"
    link = _link(paper, "doi:")
    return f"{out}. {link}." if link else f"{out}."


def _ieee_entry(paper: Paper, n: int) -> str:
    names = []
    for a in _authors(paper):
        last, given = _split(a)
        names.append(f"{_initials(given)} {last}".strip())
    if len(names) > 6:
        names = [names[0] + " et al."]
    who = _join(names, "and") if names else ""
    parts = [f"[{n}]"]
    if who:
        parts.append(f"{who},")
    parts.append(f"“{_title(paper)},”")
    tail = [paper.venue.rstrip(".")] if paper.venue else []
    tail.append(_year(paper))
    out = " ".join(parts) + " " + ", ".join(tail)
    link = _link(paper, "doi: ")
    return f"{out}, {link}." if link else f"{out}."


def _vancouver_entry(paper: Paper, n: int) -> str:
    names = []
    for a in _authors(paper):
        last, given = _split(a)
        names.append(f"{last} {_initials(given, dots=False, spaced=False)}".strip())
    who = ", ".join(names[:6]) + (", et al" if len(names) > 6 else "")
    out = f"{n}. " + (f"{who}. " if who else "") + f"{_title(paper)}. "
    if paper.venue:
        out += f"{paper.venue.rstrip('.')}. "
    out += f"{_year(paper)}."
    link = _link(paper, "doi:")
    return f"{out} {link}" if link else out


STYLES: dict[str, Style] = {
    s.key: s
    for s in (
        Style(
            "author-year", "Author–year (simple)", False, "(", ")", "; ", "plainnat",
            _legacy_label, _legacy_entry,
            "(Vaswani et al., 2017)",
        ),
        Style(
            "apa", "APA 7th", False, "(", ")", "; ", "apalike",
            lambda p: f"{_surname_label(p, '&')}, {_year(p)}", _apa_entry,
            "(Vaswani et al., 2017)",
        ),
        Style(
            "chicago", "Chicago (author–date)", False, "(", ")", "; ", "plainnat",
            lambda p: f"{_surname_label(p, 'and')} {_year(p)}", _chicago_entry,
            "(Vaswani et al. 2017)",
        ),
        Style(
            "harvard", "Harvard", False, "(", ")", "; ", "plainnat",
            lambda p: f"{_surname_label(p, 'and')} {_year(p)}", _harvard_entry,
            "(Vaswani et al. 2017)",
        ),
        Style(
            "ieee", "IEEE", True, "[", "]", ", ", "ieeetr",
            lambda p: "", _ieee_entry, "[1], [2]",
        ),
        Style(
            "vancouver", "Vancouver", True, "(", ")", ", ", "unsrtnat",
            lambda p: "", _vancouver_entry, "(1, 2)",
        ),
    )
}


def get(key: str | None) -> Style:
    return STYLES.get(key or DEFAULT_STYLE, STYLES[DEFAULT_STYLE])


def style_of(db: Session, manuscript_id: int) -> Style:
    row = db.scalar(select(ManuscriptStyle).where(ManuscriptStyle.manuscript_id == manuscript_id))
    return get(row.style if row else None)


def set_style(db: Session, manuscript_id: int, key: str) -> None:
    row = db.scalar(select(ManuscriptStyle).where(ManuscriptStyle.manuscript_id == manuscript_id))
    if row is None:
        row = ManuscriptStyle(manuscript_id=manuscript_id, style=key)
        db.add(row)
    row.style = key


def clear_style(db: Session, manuscript_id: int) -> None:
    row = db.scalar(select(ManuscriptStyle).where(ManuscriptStyle.manuscript_id == manuscript_id))
    if row is not None:
        db.delete(row)


def labels(style: Style, papers: dict[str, Paper], cited: list[str]) -> dict[str, str]:
    """citekey → in-text label. Numeric styles number the cited keys in
    order of first citation."""
    if style.numeric:
        return {key: str(n) for n, key in enumerate(cited, start=1) if key in papers}
    return {key: style.in_text(paper) for key, paper in papers.items()}


def references(style: Style, papers: dict[str, Paper], cited: list[str]) -> list[str]:
    """The reference list for the cited keys, formatted and ordered."""
    keys = [k for k in cited if k in papers]
    if style.numeric:
        return [style.entry(papers[k], n) for n, k in enumerate(keys, start=1)]
    return sorted((style.entry(papers[k], 0) for k in keys), key=str.casefold)


def wrap(style: Style, shown: list[str]) -> str:
    return f"{style.open}{style.separator.join(shown)}{style.close}"


def catalog() -> list[dict]:
    return [
        {"key": s.key, "label": s.label, "numeric": s.numeric, "example": s.example,
         "open": s.open, "close": s.close, "separator": s.separator}
        for s in STYLES.values()
    ]

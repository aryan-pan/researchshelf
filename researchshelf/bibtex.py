"""Minimal BibTeX generation for library export."""

import re

from .models import Paper

_ESCAPES = {"&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_"}


def _escape(value: str) -> str:
    return "".join(_ESCAPES.get(ch, ch) for ch in value)


def _citekey(paper: Paper, used: set[str]) -> str:
    authors = paper.authors
    first = authors[0].split()[-1].lower() if authors and authors[0].split() else "anon"
    first = re.sub(r"[^a-z0-9]", "", first) or "anon"
    year = str(paper.year) if paper.year else ""
    title_word = ""
    for word in re.findall(r"[a-zA-Z]{4,}", paper.title):
        title_word = word.lower()
        break
    base = f"{first}{year}{title_word}" or f"paper{paper.id}"
    key, suffix = base, ord("a")
    while key in used:
        key = f"{base}{chr(suffix)}"
        suffix += 1
    used.add(key)
    return key


def paper_to_bibtex(paper: Paper, used_keys: set[str]) -> str:
    fields = {
        "title": paper.title,
        "author": " and ".join(paper.authors),
        "year": str(paper.year) if paper.year else "",
        "journal": paper.venue or "",
        "doi": paper.doi or "",
        "eprint": paper.arxiv_id or "",
    }
    body = ",\n".join(
        f"  {name} = {{{_escape(value)}}}" for name, value in fields.items() if value
    )
    return f"@article{{{_citekey(paper, used_keys)},\n{body}\n}}"


def library_to_bibtex(papers: list[Paper]) -> str:
    used_keys: set[str] = set()
    return "\n\n".join(paper_to_bibtex(p, used_keys) for p in papers) + "\n"

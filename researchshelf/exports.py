"""CSL-JSON and RIS export — the interchange formats the wider
citation-tool world (Zotero, pandoc, citeproc, EndNote) speaks."""

import json

from .bibtex import _citekey
from .models import Paper


def _split_name(name: str) -> dict:
    parts = name.split()
    if len(parts) >= 2:
        return {"family": parts[-1], "given": " ".join(parts[:-1])}
    return {"family": name} if name else {}


def paper_to_csl(paper: Paper, used_keys: set[str]) -> dict:
    item = {
        "id": _citekey(paper, used_keys),
        "type": "article-journal",
        "title": paper.title,
    }
    authors = [_split_name(a) for a in paper.authors if a]
    if authors:
        item["author"] = authors
    if paper.year:
        item["issued"] = {"date-parts": [[paper.year]]}
    if paper.venue:
        item["container-title"] = paper.venue
    if paper.doi:
        item["DOI"] = paper.doi
    if paper.arxiv_id:
        item["URL"] = f"https://arxiv.org/abs/{paper.arxiv_id}"
    if paper.abstract:
        item["abstract"] = paper.abstract
    return item


def library_to_csl_json(papers: list[Paper]) -> str:
    used_keys: set[str] = set()
    return json.dumps(
        [paper_to_csl(p, used_keys) for p in papers], indent=2, ensure_ascii=False
    )


def paper_to_ris(paper: Paper) -> str:
    lines = ["TY  - JOUR", f"TI  - {paper.title}"]
    lines += [f"AU  - {a}" for a in paper.authors if a]
    if paper.year:
        lines.append(f"PY  - {paper.year}")
    if paper.venue:
        lines.append(f"JO  - {paper.venue}")
    if paper.doi:
        lines.append(f"DO  - {paper.doi}")
    if paper.arxiv_id:
        lines.append(f"UR  - https://arxiv.org/abs/{paper.arxiv_id}")
    if paper.abstract:
        lines.append(f"AB  - {paper.abstract}")
    lines.append("ER  - ")
    return "\n".join(lines)


def library_to_ris(papers: list[Paper]) -> str:
    return "\n\n".join(paper_to_ris(p) for p in papers) + "\n"

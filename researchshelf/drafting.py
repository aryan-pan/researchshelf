"""Grounded related-work drafting for the manuscript editor.

The writer picks papers (by default, the ones the draft already cites); the
model sees each paper's metadata and abstract plus the writer's *own* note
and highlights on it, and may cite only those papers' keys. Grounding is
enforced after generation, not trusted: every citation in the output is
parsed with the same parsers the audit and the rich-text renderer use, keys
outside the provided set are stripped and reported, and a draft left citing
nothing is flagged as ungrounded.

Citekeys come only from ``latex.papers_with_citekeys`` for the requesting
user, so a key in a draft is exactly the key the compiled bibliography uses.
"""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import llm
from .latex import papers_with_citekeys
from .manuscript_audit import _CITE_RE, cited_keys, manuscript_source
from .models import Annotation, Manuscript, Note, Paper, ProjectPaper, User
from .richtext import _INLINE_RE, _cite_keys
from .richtext import cited_keys as markdown_cited_keys
from .server_settings import DEFAULTS, conf_value

MAX_AUTHORS = 6

DEFAULT_INSTRUCTION = (
    "Write a concise related-work section of two to four paragraphs that "
    "groups these papers by theme and says how they relate to each other."
)

_REMOVED = "\x00"
_THINK_RE = re.compile(r"<think>.*?</think>", re.S | re.I)
_WRAPPING_FENCE_RE = re.compile(r"^```[A-Za-z]*\n(.*)\n```$", re.S)
_UNESCAPED_PERCENT_RE = re.compile(r"(?<!\\)%")
_NESTED_GROUPS = ("bold", "bold2", "italic", "italic2", "ltext")


def _clip(text: str | None, limit: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def candidates(db: Session, user: User, manuscript: Manuscript) -> list[dict]:
    """Papers a draft can be grounded in: everything the manuscript cites
    (in citation order), then its project's papers it doesn't cite yet."""
    citable = papers_with_citekeys(db, user)
    by_key = {key: paper for paper, key in citable}
    out: list[dict] = []
    seen: set[int] = set()
    for key in cited_keys(manuscript_source(db, manuscript)):
        paper = by_key.get(key)
        if paper is not None and paper.id not in seen:
            seen.add(paper.id)
            out.append(_candidate(paper, key, cited=True))
    if manuscript.project_id is not None:
        member_ids = set(
            db.scalars(
                select(ProjectPaper.paper_id).where(
                    ProjectPaper.project_id == manuscript.project_id
                )
            )
        )
        for paper, key in citable:
            if paper.id in member_ids and paper.id not in seen:
                seen.add(paper.id)
                out.append(_candidate(paper, key, cited=False))
    return out


def _candidate(paper: Paper, key: str, cited: bool) -> dict:
    return {
        "paper_id": paper.id,
        "citekey": key,
        "title": paper.title,
        "authors": paper.authors,
        "year": paper.year,
        "cited": cited,
        "has_abstract": bool((paper.abstract or "").strip()),
    }


def select_papers(
    db: Session,
    user: User,
    manuscript: Manuscript,
    paper_ids: list[int] | None,
    conf: dict[str, str] = DEFAULTS,
) -> tuple[list[tuple[Paper, str]], int]:
    """The (paper, citekey) pairs to draft from, and how many requested ids
    were dropped because the caller can't read them. No ids → the papers
    the manuscript already cites."""
    limit = conf_value(conf, "drafting_max_papers")
    citable = papers_with_citekeys(db, user)
    if paper_ids is None:
        by_key = {key: paper for paper, key in citable}
        chosen = []
        for key in cited_keys(manuscript_source(db, manuscript)):
            if key in by_key:
                chosen.append((by_key[key], key))
        return chosen[:limit], 0
    by_id = {paper.id: (paper, key) for paper, key in citable}
    wanted = list(dict.fromkeys(paper_ids))
    chosen = [by_id[pid] for pid in wanted if pid in by_id]
    return chosen[:limit], len(wanted) - len(chosen)


def paper_context(
    db: Session,
    user: User,
    chosen: list[tuple[Paper, str]],
    conf: dict[str, str] = DEFAULTS,
) -> list[str]:
    """One text block per paper: metadata, abstract, and the requesting
    user's own note and highlights — never anyone else's, and only as far
    as the admin's privacy switches allow."""
    ids = [paper.id for paper, _ in chosen]
    notes: dict[int, str] = {}
    if conf_value(conf, "drafting_include_notes"):
        notes = {
            n.paper_id: n.content_md
            for n in db.scalars(
                select(Note).where(Note.user_id == user.id, Note.paper_id.in_(ids))
            )
        }
    highlights: dict[int, list[Annotation]] = {}
    if conf_value(conf, "drafting_include_highlights"):
        for ann in db.scalars(
            select(Annotation)
            .where(Annotation.user_id == user.id, Annotation.paper_id.in_(ids))
            .order_by(Annotation.paper_id, Annotation.page, Annotation.id)
        ):
            if ann.quote.strip():
                highlights.setdefault(ann.paper_id, []).append(ann)

    abstract_chars = conf_value(conf, "drafting_abstract_chars")
    note_chars = conf_value(conf, "drafting_note_chars")
    highlight_chars = conf_value(conf, "drafting_highlight_chars")
    max_highlights = conf_value(conf, "drafting_max_highlights")
    share = max(
        conf_value(conf, "drafting_min_paper_chars"),
        conf_value(conf, "drafting_context_chars") // max(1, len(chosen)),
    )
    blocks = []
    for paper, key in chosen:
        authors = paper.authors[:MAX_AUTHORS]
        byline = ", ".join(authors) + (" et al." if len(paper.authors) > MAX_AUTHORS else "")
        lines = [f"[{key}] {_clip(paper.title, 300)}"]
        if byline:
            lines.append(f"Authors: {byline}")
        where = "; ".join(
            part for part in (str(paper.year) if paper.year else "", paper.venue or "") if part
        )
        if where:
            lines.append(f"Published: {_clip(where, 200)}")
        if (paper.abstract or "").strip():
            lines.append(f"Abstract: {_clip(paper.abstract, abstract_chars)}")
        if (notes.get(paper.id) or "").strip():
            lines.append(f"Author's own note: {_clip(notes[paper.id], note_chars)}")
        quotes = highlights.get(paper.id, [])[:max_highlights]
        if quotes:
            lines.append("Author's own highlights:")
            lines += [f'- "{_clip(a.quote, highlight_chars)}" (p. {a.page})' for a in quotes]
        block = "\n".join(lines)
        blocks.append(block if len(block) <= share else block[: share - 1].rstrip() + "…")
    return blocks


def build_prompt(
    blocks: list[str],
    rich: bool,
    instruction: str,
    manuscript_name: str,
    conf: dict[str, str] = DEFAULTS,
) -> tuple[str, str]:
    if rich:
        syntax = "[@key] — several at once as [@key1; @key2]"
        form = "Write plain Markdown paragraphs."
    else:
        syntax = r"\cite{key} — several at once as \cite{key1,key2}"
        form = "Write LaTeX paragraphs; escape special characters such as % and &."
    system = (
        "You help an academic draft the related-work section of their own "
        "manuscript. Use only the papers provided: their abstracts and the "
        "author's own notes and highlights. Cite a paper only by its exact key "
        f"in square brackets above it, written as {syntax}. Never cite any "
        "other work, never invent keys, authors, findings or papers, and do "
        "not add a reference list. Leave out any claim the material does not "
        f"support. {form} Return only the section text, ready to paste — no "
        "preamble and no heading unless the author asks for one."
    )
    default = conf_value(conf, "drafting_instruction").strip() or DEFAULT_INSTRUCTION
    prompt = (
        f"Manuscript: {manuscript_name}\n"
        f"Author's instruction: {instruction.strip() or default}\n\n"
        "Papers you may cite (cite only these keys):\n\n" + "\n\n".join(blocks)
    )
    return system, prompt


def ground(raw: str, allowed: set[str], rich: bool) -> dict:
    """Keep citations of allowed keys (rewritten into the manuscript's own
    syntax), strip every other citation, and report what was removed."""
    removed: list[str] = []

    def keep(keys: list[str]) -> list[str]:
        valid: list[str] = []
        for key in keys:
            if key in allowed:
                if key not in valid:
                    valid.append(key)
            elif key not in removed:
                removed.append(key)
        return valid

    def render(keys: list[str]) -> str:
        if rich:
            return "[" + "; ".join(f"@{k}" for k in keys) + "]"
        return "\\cite{" + ",".join(keys) + "}"

    def latex_cite(match: re.Match) -> str:
        keys = [k.strip() for k in match.group(1).split(",") if k.strip()]
        valid = keep(keys)
        if not valid:
            return _REMOVED
        if rich:
            return render(valid)
        whole, offset = match.group(0), match.start()
        return whole[: match.start(1) - offset] + ",".join(valid) + whole[match.end(1) - offset :]

    def markdown_cite(match: re.Match) -> str:
        if match.group("cite") is not None:
            keys = _cite_keys(match.group("cite"))
            if not keys:  # looks like a citation, names nothing citable
                removed.append(match.group("cite").lstrip("@").strip())
                return _REMOVED
            valid = keep(keys)
            return render(valid) if valid else _REMOVED
        for name in _NESTED_GROUPS:
            if match.group(name) is not None:
                whole, offset = match.group(0), match.start()
                inner = _INLINE_RE.sub(markdown_cite, match.group(name))
                return whole[: match.start(name) - offset] + inner + whole[match.end(name) - offset :]
        return match.group(0)

    text = _THINK_RE.sub("", raw.replace(_REMOVED, "")).strip()
    fence = _WRAPPING_FENCE_RE.match(text)
    if fence:
        text = fence.group(1).strip()
    text = _CITE_RE.sub(latex_cite, text)
    text = _INLINE_RE.sub(markdown_cite, text)
    text = re.sub(r"[ \t]*\x00", "", text)
    text = re.sub(r"[ \t]*\(\s*[,;]?\s*\)", "", text)  # "( )" left by a stripped cite
    if not rich:
        text = _UNESCAPED_PERCENT_RE.sub(r"\\%", text)

    found = markdown_cited_keys(text) if rich else cited_keys(text)
    used = [key for key in found if key in allowed]
    return {
        "text": text,
        "citations_used": used,
        "removed_citations": removed,
        "grounded": bool(used),
    }


def draft(conf: dict[str, str], system: str, prompt: str, allowed: set[str], rich: bool) -> dict:
    """Run the model and ground its output. Expected failures (unreachable
    endpoint, bad model name) come back in the report, not as exceptions."""
    base = {"model": (conf.get("llm_model") or "").strip(), "provider": conf.get("llm_provider")}
    try:
        raw = llm.complete(conf, system, prompt)
    except llm.LLMError as exc:
        return {
            **base,
            "text": "",
            "citations_used": [],
            "removed_citations": [],
            "grounded": False,
            "error": str(exc),
        }
    return {**base, **ground(raw, allowed, rich), "error": None}

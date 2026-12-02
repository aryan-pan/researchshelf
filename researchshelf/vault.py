"""A notes vault for Obsidian or Logseq: one Markdown note per paper the
member has worked with (their notes or highlights, or a paper in one of
their projects), YAML properties both apps read, [[citekey]] links from
each paper to the vault papers it cites, a note per project linking its
papers, and the notebook by day. Written into the personal export zip."""

import re
import zipfile

from sqlalchemy import select
from sqlalchemy.orm import Session

from .citations import identifier_index, resolve_reference
from .deps import accessible_library_ids, accessible_project_ids
from .latex import citekey_map
from .models import (
    Annotation,
    AnnotationComment,
    Library,
    Note,
    NotebookEntry,
    Paper,
    PaperReference,
    PaperTag,
    Project,
    ProjectPaper,
    Tag,
    User,
)

README = """# ResearchShelf vault

Open this folder as a vault in Obsidian (Open folder as vault) or as a
graph in Logseq (Add a graph). Each paper is a note named by its citekey —
the same key you cite with — so `[[vaswani2017attention]]` links to it from
anywhere. Notes, highlights and comments are copies: edits here don't flow
back to ResearchShelf.

- `Papers/` — one note per paper you've annotated or collected in a project
- `Projects/` — one note per project, linking its papers
- `Notebook/` — your notebook entries, one note per day
"""


_LINK = re.compile(r"\[([^\]]*)\]\(/papers/(\d+)\)")


def _yaml(value) -> str:
    if value is None or value == "":
        return '""'
    if isinstance(value, int):
        return str(value)
    text = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{text}"'


def _front(props: dict) -> str:
    lines = ["---"]
    for key, value in props.items():
        if isinstance(value, list):
            if not value:
                continue
            lines.append(f"{key}:")
            lines += [f"  - {_yaml(v)}" for v in value]
        elif value not in (None, ""):
            lines.append(f"{key}: {_yaml(value)}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def _file_name(text: str, fallback: str) -> str:
    """A note name safe on every file system and in a [[link]]."""
    clean = re.sub(r'[\\/:*?"<>|#^\[\]]+', " ", text or "")
    clean = " ".join(clean.split())[:120].strip(" .")
    return clean or fallback


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" if line.strip() else ">" for line in text.strip().splitlines())


def write_vault(zf: zipfile.ZipFile, db: Session, user: User, base_url: str,
                prefix: str = "vault/") -> int:
    """Write the vault under ``prefix``; returns how many paper notes."""
    library_ids = accessible_library_ids(db, user)
    in_reach = select(Paper.id) if library_ids is None else select(Paper.id).where(
        Paper.library_id.in_(library_ids))
    notes = dict(db.execute(select(Note.paper_id, Note.content_md).where(
        Note.user_id == user.id, Note.content_md != "", Note.paper_id.in_(in_reach))).all())
    marks: dict[int, list[Annotation]] = {}
    for annotation in db.scalars(select(Annotation).where(
            Annotation.user_id == user.id, Annotation.paper_id.in_(in_reach))
            .order_by(Annotation.page, Annotation.id)):
        marks.setdefault(annotation.paper_id, []).append(annotation)
    projects = db.scalars(select(Project).where(
        Project.id.in_(accessible_project_ids(db, user))).order_by(Project.id)).all()
    project_papers: dict[int, list[int]] = {}
    for project_id, paper_id in db.execute(select(ProjectPaper.project_id, ProjectPaper.paper_id)
                                           .where(ProjectPaper.project_id.in_(
                                               [p.id for p in projects]),
                                               ProjectPaper.paper_id.in_(in_reach))):
        project_papers.setdefault(project_id, []).append(paper_id)

    wanted = set(notes) | set(marks) | {pid for ids in project_papers.values() for pid in ids}
    papers = db.scalars(select(Paper).where(Paper.id.in_(wanted)).order_by(
        Paper.library_id, Paper.id)).all() if wanted else []
    keys = citekey_map(db, user)
    names = {p.id: _file_name(keys.get(p.id, ""), f"paper-{p.id}") for p in papers}
    libraries = dict(db.execute(select(Library.id, Library.name)).all())
    tags: dict[int, list[str]] = {}
    if papers:
        for paper_id, tag in db.execute(select(PaperTag.paper_id, Tag.name).join(
                Tag, Tag.id == PaperTag.tag_id).where(PaperTag.paper_id.in_(wanted))):
            tags.setdefault(paper_id, []).append(tag)
    index = identifier_index(papers)
    cites: dict[int, set[int]] = {}
    if papers:
        for ref in db.scalars(select(PaperReference).where(PaperReference.paper_id.in_(wanted))):
            target = resolve_reference(ref, index)
            if target is not None and target != ref.paper_id:
                cites.setdefault(ref.paper_id, set()).add(target)
    in_projects: dict[int, list[str]] = {}
    project_names = {p.id: _file_name(p.name, f"project-{p.id}") for p in projects}
    for project_id, ids in project_papers.items():
        for pid in ids:
            in_projects.setdefault(pid, []).append(project_names[project_id])

    zf.writestr(f"{prefix}README.md", README)
    for paper in papers:
        props = {
            "title": paper.title, "aliases": [paper.title] if paper.title else [],
            "authors": list(paper.authors or []), "year": paper.year, "venue": paper.venue,
            "doi": paper.doi, "arxiv": paper.arxiv_id, "citekey": keys.get(paper.id),
            "library": libraries.get(paper.library_id), "tags": sorted(
                re.sub(r"\s+", "-", t) for t in tags.get(paper.id, [])),
            "researchshelf": f"{base_url}/papers/{paper.id}",
        }
        body = [_front(props), f"# {paper.title or 'Untitled'}\n"]
        byline = ", ".join(paper.authors or [])
        if byline or paper.year:
            body.append(" · ".join(x for x in (byline, str(paper.year or "")) if x) + "\n")
        if paper.id in in_projects:
            body.append("Projects: " + ", ".join(
                f"[[{name}]]" for name in sorted(in_projects[paper.id])) + "\n")
        if notes.get(paper.id, "").strip():
            body.append("## Notes\n\n" + notes[paper.id].strip() + "\n")
        if marks.get(paper.id):
            body.append("## Highlights\n")
            for annotation in marks[paper.id]:
                quote = (annotation.quote or "").strip() or "(area highlight)"
                body.append(_quote(quote) + f"\n> — p. {annotation.page}\n")
                for comment in db.scalars(select(AnnotationComment).where(
                        AnnotationComment.annotation_id == annotation.id).order_by(
                        AnnotationComment.created_at, AnnotationComment.id)):
                    body.append(f"- **{comment.user.name}:** {comment.content.strip()}")
                body.append("")
        linked = sorted(names[t] for t in cites.get(paper.id, ()) if t in names)
        if linked:
            body.append("## Cites\n\n" + "\n".join(f"- [[{n}]]" for n in linked) + "\n")
        zf.writestr(f"{prefix}Papers/{names[paper.id]}.md", "\n".join(body).rstrip() + "\n")

    for project in projects:
        ids = project_papers.get(project.id, [])
        props = {"keywords": [k.strip() for k in (project.keywords or "").split(",")
                              if k.strip()],
                 "researchshelf": f"{base_url}/projects/{project.id}"}
        body = [_front(props), f"# {project.name}\n"]
        if (project.description_md or "").strip():
            body.append(project.description_md.strip() + "\n")
        if ids:
            body.append("## Papers\n\n" + "\n".join(
                f"- [[{names[pid]}]]" for pid in sorted(ids, key=lambda i: names.get(i, ""))
                if pid in names) + "\n")
        zf.writestr(f"{prefix}Projects/{project_names[project.id]}.md",
                    "\n".join(body).rstrip() + "\n")

    days: dict[str, list[NotebookEntry]] = {}
    for entry in db.scalars(select(NotebookEntry).where(NotebookEntry.user_id == user.id)
                            .order_by(NotebookEntry.entry_date, NotebookEntry.id)):
        days.setdefault(str(entry.entry_date), []).append(entry)
    for day, entries in days.items():
        text = "\n\n".join(
            (f"## {e.title}\n\n" if e.title else "") + (e.body_md or "").strip() for e in entries)
        text = _LINK.sub(lambda m: f"[[{names[int(m.group(2))]}|{m.group(1)}]]"
                         if int(m.group(2)) in names else m.group(0), text)
        zf.writestr(f"{prefix}Notebook/{_file_name(day, 'day')}.md", text.strip() + "\n")
    return len(papers)

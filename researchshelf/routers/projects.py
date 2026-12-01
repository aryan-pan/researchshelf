from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import discovery
from ..bibtex import scoped_bibtex
from ..citations import build_graph, refresh_papers
from ..claims import claims_markdown, delete_project_claims
from ..deps import (
    accessible_library_ids,
    accessible_project_ids,
    get_current_user,
    get_db,
    get_library_with_role,
    get_project_with_role,
    project_role,
)
from ..gaps import citation_gaps
from ..models import (
    LibraryMember,
    Manuscript,
    Note,
    Paper,
    Project,
    ProjectFeed,
    ProjectMember,
    ProjectPaper,
    ProjectSuggestion,
    ReadingState,
    Role,
    Share,
    ShareScope,
    SuggestionStatus,
    User,
)
from ..reading_order import reading_order
from ..schemas import (
    CitationGapOut,
    CitationRefreshReport,
    FeedCreate,
    FeedOut,
    GraphOut,
    JobOut,
    MemberOut,
    MemberUpsert,
    PaperListItem,
    ProjectCreate,
    ProjectOut,
    ProjectPatch,
    ReadingOrderOut,
    SuggestionBatchResult,
    SuggestionIn,
    SuggestionOut,
    SuggestionStatusIn,
)
from ..server_settings import discovery_enabled, get_bool, get_float, get_int, get_setting
from .libraries import _tags_for_papers

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _get_project(
    db: Session, user: User, project_id: int, minimum: Role = Role.viewer
) -> Project:
    return get_project_with_role(db, user, project_id, minimum)


def _discovery_fields(db: Session) -> dict:
    return {
        "discovery_enabled": discovery_enabled(db),
        "discovery_stale_seconds": get_int(db, "discovery_stale_hours") * 3600,
    }


def _project_out(db: Session, project: Project, user: User) -> ProjectOut:
    out = ProjectOut.model_validate(project).model_copy(update=_discovery_fields(db))
    out.paper_count = (
        db.scalar(
            select(func.count(ProjectPaper.id)).where(ProjectPaper.project_id == project.id)
        )
        or 0
    )
    out.pending_count = (
        db.scalar(
            select(func.count(ProjectSuggestion.id)).where(
                ProjectSuggestion.project_id == project.id,
                ProjectSuggestion.status == SuggestionStatus.pending,
            )
        )
        or 0
    )
    out.my_role = project_role(db, user, project)
    out.shared = (
        db.scalar(
            select(func.count(ProjectMember.id)).where(ProjectMember.project_id == project.id)
        )
        or 0
    ) > 0
    return out


def _keywords(project: Project) -> list[str]:
    return [kw.strip() for kw in project.keywords.split(",") if kw.strip()]


@router.get("", response_model=list[ProjectOut])
def list_projects(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    projects = db.scalars(
        select(Project)
        .where(Project.id.in_(accessible_project_ids(db, user)))
        .order_by(Project.created_at.desc())
    ).all()
    ids = [p.id for p in projects]
    if not ids:
        return []
    papers = dict(
        db.execute(
            select(ProjectPaper.project_id, func.count(ProjectPaper.id))
            .where(ProjectPaper.project_id.in_(ids))
            .group_by(ProjectPaper.project_id)
        ).all()
    )
    pending = dict(
        db.execute(
            select(ProjectSuggestion.project_id, func.count(ProjectSuggestion.id))
            .where(
                ProjectSuggestion.project_id.in_(ids),
                ProjectSuggestion.status == SuggestionStatus.pending,
            )
            .group_by(ProjectSuggestion.project_id)
        ).all()
    )
    member_counts = dict(
        db.execute(
            select(ProjectMember.project_id, func.count(ProjectMember.id))
            .where(ProjectMember.project_id.in_(ids))
            .group_by(ProjectMember.project_id)
        ).all()
    )
    my_roles = dict(
        db.execute(
            select(ProjectMember.project_id, ProjectMember.role).where(
                ProjectMember.project_id.in_(ids), ProjectMember.user_id == user.id
            )
        ).all()
    )
    out = []
    discovery_fields = _discovery_fields(db)
    for project in projects:
        item = ProjectOut.model_validate(project).model_copy(update=discovery_fields)
        item.paper_count = papers.get(project.id, 0)
        item.pending_count = pending.get(project.id, 0)
        item.shared = member_counts.get(project.id, 0) > 0
        item.my_role = (
            Role.owner
            if user.is_admin or project.created_by == user.id
            else my_roles.get(project.id)
        )
        out.append(item)
    return out


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(
    req: ProjectCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = Project(
        name=req.name,
        description_md=req.description_md,
        keywords=req.keywords,
        created_by=user.id,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return _project_out(db, project, user)


@router.get("/{project_id}", response_model=ProjectOut)
def get_project(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return _project_out(db, _get_project(db, user, project_id), user)


@router.patch("/{project_id}", response_model=ProjectOut)
def patch_project(
    project_id: int,
    req: ProjectPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _get_project(db, user, project_id, Role.editor)
    for field, value in req.model_dump(exclude_unset=True).items():
        setattr(project, field, value)
    db.commit()
    db.refresh(project)
    return _project_out(db, project, user)


@router.delete("/{project_id}", status_code=204)
def delete_project(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _get_project(db, user, project_id, Role.owner)
    # Unbind manuscripts first. SQLite reuses row ids, so a manuscript left
    # pointing at a deleted project id becomes readable and writable by
    # whoever is handed that id next.
    for manuscript in db.scalars(
        select(Manuscript).where(Manuscript.project_id == project.id)
    ):
        manuscript.project_id = None
    # Public links die with their target rather than reviving on a reused id.
    for share in db.scalars(
        select(Share).where(
            Share.scope == ShareScope.project, Share.target_id == project.id
        )
    ):
        db.delete(share)
    delete_project_claims(db, project.id)
    for model in (ProjectPaper, ProjectSuggestion, ProjectFeed, ProjectMember):
        for row in db.scalars(select(model).where(model.project_id == project.id)):
            db.delete(row)
    db.delete(project)
    db.commit()


@router.get("/{project_id}/members", response_model=list[MemberOut])
def list_members(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _get_project(db, user, project_id)
    creator = db.get(User, project.created_by)
    members = [MemberOut(user=creator, role=Role.owner)] if creator else []
    rows = db.scalars(
        select(ProjectMember).where(ProjectMember.project_id == project.id)
    ).all()
    members += [MemberOut.model_validate(r) for r in rows]
    return members


@router.put("/{project_id}/members", response_model=MemberOut)
def upsert_member(
    project_id: int,
    req: MemberUpsert,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Add or update a collaborator by email. Owner-only. The creator's
    ownership is implicit and can't be reassigned here."""
    project = _get_project(db, user, project_id, Role.owner)
    target = db.scalar(select(User).where(User.email == req.email))
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No user with that email")
    if target.id == project.created_by:
        raise HTTPException(status.HTTP_409_CONFLICT, "That user is the project owner")
    member = db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == target.id
        )
    )
    if member is None:
        member = ProjectMember(project_id=project.id, user_id=target.id, role=req.role)
        db.add(member)
    else:
        member.role = req.role
    db.commit()
    db.refresh(member)
    return MemberOut(user=target, role=member.role)


@router.delete("/{project_id}/members/{user_id}", status_code=204)
def remove_member(
    project_id: int,
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _get_project(db, user, project_id, Role.owner)
    member = db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == user_id
        )
    )
    if member is not None:
        db.delete(member)
        db.commit()


@router.get("/{project_id}/papers", response_model=list[PaperListItem])
def list_project_papers(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _get_project(db, user, project_id)
    rows = db.execute(
        select(Paper, ReadingState, Note.id)
        .join(ProjectPaper, ProjectPaper.paper_id == Paper.id)
        .outerjoin(
            ReadingState,
            (ReadingState.paper_id == Paper.id) & (ReadingState.user_id == user.id),
        )
        .outerjoin(Note, (Note.paper_id == Paper.id) & (Note.user_id == user.id))
        .where(ProjectPaper.project_id == project.id)
        .order_by(ProjectPaper.added_at.desc())
    )
    readable = accessible_library_ids(db, user)
    items = []
    for paper, state, note_id in rows:
        item = PaperListItem.model_validate(paper)
        if readable is not None and paper.library_id not in readable:
            # A collaborator sees what the project collected, but not where
            # it lives or anything only the library's members may open.
            item.library_id = None
            item.file_path = ""
            item.file_size = 0
            item.openable = False
        if state:
            item.reading_status = state.status
            item.reading_page = state.page
        item.has_note = note_id is not None
        items.append(item)
    tags_by_paper = _tags_for_papers(db, [item.id for item in items if item.openable])
    for item in items:
        item.tags = tags_by_paper.get(item.id, [])
    return items


@router.put("/{project_id}/papers/{paper_id}", status_code=204)
def add_project_paper(
    project_id: int,
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _get_project(db, user, project_id, Role.editor)
    paper = db.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper not found")
    get_library_with_role(db, user, paper.library_id, Role.viewer)
    exists = db.scalar(
        select(ProjectPaper).where(
            ProjectPaper.project_id == project.id, ProjectPaper.paper_id == paper.id
        )
    )
    if not exists:
        db.add(ProjectPaper(project_id=project.id, paper_id=paper.id))
        db.commit()


@router.delete("/{project_id}/papers/{paper_id}", status_code=204)
def remove_project_paper(
    project_id: int,
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _get_project(db, user, project_id, Role.editor)
    link = db.scalar(
        select(ProjectPaper).where(
            ProjectPaper.project_id == project.id, ProjectPaper.paper_id == paper_id
        )
    )
    if link:
        db.delete(link)
        db.commit()


def _existing_identifiers(
    db: Session, project: Project
) -> tuple[set[str], set[str], set[str]]:
    """DOIs, arXiv ids, and URLs already present in the project's
    suggestions or papers. URLs matter for feed items, which often carry
    neither identifier."""
    dois: set[str] = set()
    arxiv_ids: set[str] = set()
    urls: set[str] = set()
    for doi, arxiv_id, url in db.execute(
        select(
            ProjectSuggestion.doi, ProjectSuggestion.arxiv_id, ProjectSuggestion.url
        ).where(ProjectSuggestion.project_id == project.id)
    ):
        if doi:
            dois.add(doi.lower())
        if arxiv_id:
            arxiv_ids.add(arxiv_id)
        if url:
            urls.add(url)
    for doi, arxiv_id in db.execute(
        select(Paper.doi, Paper.arxiv_id)
        .join(ProjectPaper, ProjectPaper.paper_id == Paper.id)
        .where(ProjectPaper.project_id == project.id)
    ):
        if doi:
            dois.add(doi.lower())
        if arxiv_id:
            arxiv_ids.add(arxiv_id)
    return dois, arxiv_ids, urls


def _insert_suggestions(
    db: Session, project: Project, incoming: list[SuggestionIn]
) -> SuggestionBatchResult:
    dois, arxiv_ids, urls = _existing_identifiers(db, project)
    added = duplicates = 0
    for item in incoming:
        doi = item.doi.lower() if item.doi else None
        identified = doi or item.arxiv_id
        if (
            (doi and doi in dois)
            or (item.arxiv_id and item.arxiv_id in arxiv_ids)
            or (not identified and item.url and item.url in urls)
        ):
            duplicates += 1
            continue
        suggestion = ProjectSuggestion(
            project_id=project.id,
            **item.model_dump(exclude={"authors"}),
        )
        suggestion.authors = item.authors
        db.add(suggestion)
        if doi:
            dois.add(doi)
        if item.arxiv_id:
            arxiv_ids.add(item.arxiv_id)
        if item.url:
            urls.add(item.url)
        added += 1
    db.commit()
    return SuggestionBatchResult(added=added, duplicates=duplicates)


@router.get("/{project_id}/suggestions", response_model=list[SuggestionOut])
def list_suggestions(
    project_id: int,
    status_filter: SuggestionStatus = SuggestionStatus.pending,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _get_project(db, user, project_id)
    return db.scalars(
        select(ProjectSuggestion)
        .where(
            ProjectSuggestion.project_id == project.id,
            ProjectSuggestion.status == status_filter,
        )
        .order_by(ProjectSuggestion.created_at.desc())
    ).all()


@router.post("/{project_id}/suggestions", response_model=SuggestionBatchResult, status_code=201)
def post_suggestions(
    project_id: int,
    incoming: list[SuggestionIn],
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _get_project(db, user, project_id, Role.editor)
    return _insert_suggestions(db, project, incoming)


@router.post("/{project_id}/suggestions/{suggestion_id}/status", response_model=SuggestionOut)
def set_suggestion_status(
    project_id: int,
    suggestion_id: int,
    req: SuggestionStatusIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _get_project(db, user, project_id, Role.editor)
    suggestion = db.get(ProjectSuggestion, suggestion_id)
    if suggestion is None or suggestion.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Suggestion not found")
    suggestion.status = req.status
    if req.status == SuggestionStatus.accepted and suggestion.paper_id is None:
        suggestion.paper_id = _match_library_paper(db, user, suggestion)
        if suggestion.paper_id:
            exists = db.scalar(
                select(ProjectPaper).where(
                    ProjectPaper.project_id == project.id,
                    ProjectPaper.paper_id == suggestion.paper_id,
                )
            )
            if not exists:
                db.add(ProjectPaper(project_id=project.id, paper_id=suggestion.paper_id))
    db.commit()
    db.refresh(suggestion)
    return suggestion


def _match_library_paper(db: Session, user: User, suggestion: ProjectSuggestion) -> int | None:
    """If the suggested paper already exists in a library the user can access,
    link it so accepting also files it into the project."""
    query = select(Paper.id, Paper.library_id)
    if suggestion.doi and suggestion.arxiv_id:
        query = query.where(
            (Paper.doi == suggestion.doi) | (Paper.arxiv_id == suggestion.arxiv_id)
        )
    elif suggestion.doi:
        query = query.where(Paper.doi == suggestion.doi)
    elif suggestion.arxiv_id:
        query = query.where(Paper.arxiv_id == suggestion.arxiv_id)
    else:
        return None
    if not user.is_admin:
        query = query.join(
            LibraryMember,
            (LibraryMember.library_id == Paper.library_id)
            & (LibraryMember.user_id == user.id),
        )
    row = db.execute(query).first()
    return row[0] if row else None


@router.post("/{project_id}/refresh", response_model=SuggestionBatchResult)
def refresh_project(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run built-in discovery (arXiv and OpenAlex keyword search, plus the
    project's feeds) and file new results into the project inbox. A no-op
    when the admin has disabled discovery."""
    project = _get_project(db, user, project_id, Role.editor)
    if not discovery_enabled(db):
        return SuggestionBatchResult(added=0, duplicates=0)
    keywords = _keywords(project)
    email = get_setting(db, "contact_email")
    max_results = get_int(db, "discovery_max_results")
    timeout = get_float(db, "external_timeout")
    results: list[dict] = []
    if get_bool(db, "discovery_arxiv_enabled"):
        results += discovery.fetch_arxiv(keywords, max_results=max_results, timeout=timeout)
    if get_bool(db, "discovery_openalex_enabled"):
        results += discovery.fetch_openalex(
            keywords, email, max_results=max_results, timeout=timeout
        )
    if get_bool(db, "discovery_feeds_enabled"):
        for feed in db.scalars(
            select(ProjectFeed).where(ProjectFeed.project_id == project.id)
        ):
            feed_title, entries = discovery.fetch_feed(feed.url, timeout=timeout)
            if feed_title and feed.title != feed_title:
                feed.title = feed_title
            results += entries
    outcome = _insert_suggestions(
        db, project, [SuggestionIn(**item) for item in results]
    )
    project.last_refreshed_at = datetime.now(timezone.utc)
    db.commit()
    return outcome


@router.get("/{project_id}/feeds", response_model=list[FeedOut])
def list_feeds(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _get_project(db, user, project_id)
    return db.scalars(
        select(ProjectFeed).where(ProjectFeed.project_id == project.id).order_by(ProjectFeed.id)
    ).all()


@router.post("/{project_id}/feeds", response_model=FeedOut, status_code=201)
def add_feed(
    project_id: int,
    req: FeedCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Subscribe the project inbox to an RSS/Atom feed — journal alert
    feeds, conference pages, lab blogs. New entries arrive on refresh. While
    the admin has disabled discovery the subscription is saved but the feed
    is not fetched."""
    project = _get_project(db, user, project_id, Role.editor)
    feed_title, entries = "", []
    if discovery_enabled(db) and get_bool(db, "discovery_feeds_enabled"):
        feed_title, entries = discovery.fetch_feed(
            req.url, timeout=get_float(db, "external_timeout")
        )
    feed = ProjectFeed(project_id=project.id, url=req.url, title=feed_title)
    db.add(feed)
    if entries:
        _insert_suggestions(db, project, [SuggestionIn(**item) for item in entries])
    db.commit()
    db.refresh(feed)
    return feed


@router.delete("/{project_id}/feeds/{feed_id}", status_code=204)
def remove_feed(
    project_id: int,
    feed_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = _get_project(db, user, project_id, Role.editor)
    feed = db.get(ProjectFeed, feed_id)
    if feed is None or feed.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Feed not found")
    db.delete(feed)
    db.commit()


def _project_papers(db: Session, project: Project) -> list[Paper]:
    return db.scalars(
        select(Paper)
        .join(ProjectPaper, ProjectPaper.paper_id == Paper.id)
        .where(ProjectPaper.project_id == project.id)
    ).all()


@router.get("/{project_id}/graph", response_model=GraphOut)
def project_graph(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Citation graph restricted to this project's papers — how the collected
    work relates internally."""
    project = _get_project(db, user, project_id)
    return build_graph(db, _project_papers(db, project), user.id)


@router.get("/{project_id}/gaps", response_model=list[CitationGapOut])
def project_gaps(
    project_id: int,
    min_shared: int = Query(2, ge=1, le=50),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Works this project's papers cite that no library the caller can read
    holds — the citation chains a literature review is otherwise walked by
    hand. Reads stored reference rows only; run "fetch citations" first to
    fill them."""
    project = _get_project(db, user, project_id)
    return citation_gaps(db, user, project, min_shared)


@router.post("/{project_id}/citations/refresh", response_model=JobOut, status_code=202)
def refresh_project_citations(
    project_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Fetch reference lists for the project's papers with none stored yet.
    Background job scoped to the caller; poll GET /api/jobs/{id} for a
    CitationRefreshReport."""
    project = _get_project(db, user, project_id, Role.editor)
    project_id = project.id
    # Only papers the caller can read: GROBID would otherwise parse a private
    # PDF on behalf of a collaborator who cannot open it.
    readable = accessible_library_ids(db, user)

    def work(job_db: Session) -> dict:
        project = job_db.get(Project, project_id)
        papers = [
            p for p in (_project_papers(job_db, project) if project else [])
            if readable is None or p.library_id in readable
        ]
        report = refresh_papers(job_db, papers)
        return CitationRefreshReport(**report).model_dump()

    return request.app.state.jobs.start("citations-refresh", 0, work, user_id=user.id)


@router.get("/{project_id}/export.bib", response_class=PlainTextResponse)
def export_project_bibtex(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """BibTeX for this project's papers, with the citekeys their libraries'
    exports give them — a scoped export never shifts a \\cite key."""
    project = _get_project(db, user, project_id)
    paper_ids = [p.id for p in _project_papers(db, project)]
    return PlainTextResponse(
        scoped_bibtex(db, paper_ids), media_type="application/x-bibtex"
    )


@router.get("/{project_id}/brief", response_class=PlainTextResponse)
def project_brief(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The whole project rendered as Markdown for LLM/agent consumption:
    intent, keywords, collected papers with the owner's notes, and
    instructions for posting suggestions back."""
    project = _get_project(db, user, project_id)
    rows = db.execute(
        select(Paper, Note.content_md)
        .join(ProjectPaper, ProjectPaper.paper_id == Paper.id)
        .outerjoin(Note, (Note.paper_id == Paper.id) & (Note.user_id == user.id))
        .where(ProjectPaper.project_id == project.id)
        .order_by(ProjectPaper.added_at)
    ).all()

    lines = [f"# Project: {project.name}\n"]
    if project.keywords:
        lines.append(f"Keywords: {project.keywords}\n")
    if project.description_md.strip():
        lines.append(f"{project.description_md.strip()}\n")
    lines.append(f"## Papers in this project ({len(rows)})\n")
    for paper, note_md in rows:
        authors = ", ".join(paper.authors)
        ids = " · ".join(
            part
            for part in (
                f"doi:{paper.doi}" if paper.doi else None,
                f"arXiv:{paper.arxiv_id}" if paper.arxiv_id else None,
            )
            if part
        )
        header = f"### {paper.title}" + (f" ({paper.year})" if paper.year else "")
        meta = " — ".join(part for part in (authors, paper.venue, ids) if part)
        lines.append(f"{header}\n\n{meta}\n")
        if paper.abstract:
            lines.append(f"Abstract: {paper.abstract}\n")
        if note_md and note_md.strip():
            lines.append(f"Owner's notes:\n\n{note_md.strip()}\n")
    lines.extend(claims_markdown(db, user, project))
    lines.append(
        "## For agents\n\n"
        "To propose papers for this project, POST a JSON array to "
        f"`/api/projects/{project.id}/suggestions` using the same bearer token. "
        "Each item: `{title, authors[], year?, venue?, doi?, arxiv_id?, "
        "abstract?, url?, source, reason}`. Set `reason` to one sentence on why "
        "the paper fits this brief. Duplicates by DOI/arXiv id are ignored, so "
        "posting is idempotent and safe to repeat.\n"
    )
    return PlainTextResponse("\n".join(lines), media_type="text/markdown")


@router.get("/{project_id}/reading-order", response_model=ReadingOrderOut)
def project_reading_order(
    project_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The project's papers ranked for the caller to read: prerequisites
    before the papers that cite them, the most-cited foundations first, each
    with a one-line reason. Papers in progress and already read are set
    apart. Reads stored reference rows only; with none, oldest first."""
    project = _get_project(db, user, project_id)
    return reading_order(db, user, project)

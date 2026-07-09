from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..bibtex import library_to_bibtex
from ..config import Settings
from ..deps import (
    get_current_user,
    get_db,
    get_library_with_role,
    get_settings_dep,
)
from ..models import (
    Library,
    LibraryMember,
    Note,
    Paper,
    ReadingState,
    ReadingStatus,
    Role,
    User,
)
from ..citations import build_graph, refresh_papers
from ..scanner import scan_library
from ..schemas import (
    ActivityEvent,
    CitationRefreshReport,
    GraphOut,
    LibraryCreate,
    LibraryDetailOut,
    LibraryOut,
    MemberUpsert,
    PaperListItem,
    ScanReport,
    ZoteroImportReport,
    ZoteroImportRequest,
)
from ..zotero import import_zotero

router = APIRouter(prefix="/api/libraries", tags=["libraries"])


def _paper_count(db: Session, library_id: int) -> int:
    return db.scalar(select(func.count(Paper.id)).where(Paper.library_id == library_id)) or 0


def _my_role(db: Session, user: User, library_id: int) -> Role | None:
    membership = db.scalar(
        select(LibraryMember).where(
            LibraryMember.library_id == library_id, LibraryMember.user_id == user.id
        )
    )
    if membership:
        return membership.role
    return Role.owner if user.is_admin else None


@router.get("", response_model=list[LibraryOut])
def list_libraries(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.is_admin:
        libraries = db.scalars(select(Library)).all()
    else:
        libraries = db.scalars(
            select(Library)
            .join(LibraryMember)
            .where(LibraryMember.user_id == user.id)
        ).all()
    return [
        LibraryOut(
            id=lib.id,
            name=lib.name,
            folder_path=lib.folder_path,
            paper_count=_paper_count(db, lib.id),
            my_role=_my_role(db, user, lib.id),
        )
        for lib in libraries
    ]


@router.post("", response_model=LibraryOut, status_code=201)
def create_library(
    req: LibraryCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = Library(name=req.name, folder_path=req.folder_path, created_by=user.id)
    library.members.append(LibraryMember(user_id=user.id, role=Role.owner))
    db.add(library)
    db.commit()
    db.refresh(library)
    return LibraryOut(
        id=library.id,
        name=library.name,
        folder_path=library.folder_path,
        my_role=Role.owner,
    )


@router.get("/{library_id}", response_model=LibraryDetailOut)
def get_library(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    return LibraryDetailOut(
        id=library.id,
        name=library.name,
        folder_path=library.folder_path,
        paper_count=_paper_count(db, library.id),
        my_role=_my_role(db, user, library.id),
        members=[{"user": m.user, "role": m.role} for m in library.members],
    )


@router.post("/{library_id}/members", status_code=204)
def upsert_member(
    library_id: int,
    req: MemberUpsert,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.owner)
    member_user = db.scalar(select(User).where(User.email == req.email))
    if member_user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No user with that email")
    membership = db.scalar(
        select(LibraryMember).where(
            LibraryMember.library_id == library.id,
            LibraryMember.user_id == member_user.id,
        )
    )
    if membership:
        membership.role = req.role
    else:
        db.add(LibraryMember(library_id=library.id, user_id=member_user.id, role=req.role))
    db.commit()


@router.post("/{library_id}/scan", response_model=ScanReport)
def scan(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    library = get_library_with_role(db, user, library_id, Role.editor)
    try:
        return scan_library(db, library, settings)
    except FileNotFoundError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.post("/{library_id}/import/zotero", response_model=ZoteroImportReport)
def zotero_import(
    library_id: int,
    req: ZoteroImportRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Import a Zotero library from its data directory on the server
    (the folder containing zotero.sqlite and storage/). Items with PDF
    attachments become papers; their child notes become the importing
    user's notes; collections are preserved."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    try:
        return import_zotero(db, library, Path(req.zotero_dir), user.id)
    except FileNotFoundError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/{library_id}/papers", response_model=list[PaperListItem])
def list_papers(
    library_id: int,
    q: str | None = None,
    status: ReadingStatus | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    query = (
        select(Paper, ReadingState, Note.id)
        .outerjoin(
            ReadingState,
            (ReadingState.paper_id == Paper.id) & (ReadingState.user_id == user.id),
        )
        .outerjoin(Note, (Note.paper_id == Paper.id) & (Note.user_id == user.id))
        .where(Paper.library_id == library.id)
    )
    if q:
        pattern = f"%{q}%"
        query = query.where(
            or_(
                Paper.title.ilike(pattern),
                Paper.authors_json.ilike(pattern),
                Paper.venue.ilike(pattern),
                Paper.doi.ilike(pattern),
            )
        )
    if status == ReadingStatus.unread:
        query = query.where(
            or_(ReadingState.status.is_(None), ReadingState.status == status)
        )
    elif status is not None:
        query = query.where(ReadingState.status == status)

    items = []
    for paper, state, note_id in db.execute(query.order_by(Paper.added_at.desc())):
        item = PaperListItem.model_validate(paper)
        if state:
            item.reading_status = state.status
            item.reading_page = state.page
        item.has_note = note_id is not None
        items.append(item)
    return items


@router.get("/{library_id}/activity", response_model=list[ActivityEvent])
def activity(
    library_id: int,
    limit: int = 30,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Team pulse: recently added papers and members' reading milestones.
    Notes stay private and never appear here."""
    library = get_library_with_role(db, user, library_id, Role.viewer)
    events = [
        ActivityEvent(type="added", paper_id=p.id, paper_title=p.title, at=p.added_at)
        for p in db.scalars(
            select(Paper)
            .where(Paper.library_id == library.id)
            .order_by(Paper.added_at.desc())
            .limit(limit)
        )
    ]
    reading = db.execute(
        select(ReadingState, User.name, Paper)
        .join(Paper, ReadingState.paper_id == Paper.id)
        .join(User, ReadingState.user_id == User.id)
        .where(
            Paper.library_id == library.id,
            ReadingState.status != ReadingStatus.unread,
        )
        .order_by(ReadingState.updated_at.desc())
        .limit(limit)
    )
    events += [
        ActivityEvent(
            type=state.status.value,
            paper_id=paper.id,
            paper_title=paper.title,
            user_name=user_name,
            at=state.updated_at,
        )
        for state, user_name, paper in reading
    ]
    events.sort(key=lambda e: e.at, reverse=True)
    return events[:limit]


@router.get("/{library_id}/notes/export.md", response_class=PlainTextResponse)
def export_notes(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The requesting user's notes across the library, assembled into a single
    literature-review Markdown document."""
    library = get_library_with_role(db, user, library_id, Role.viewer)
    rows = db.execute(
        select(Note, Paper)
        .join(Paper, Note.paper_id == Paper.id)
        .where(Paper.library_id == library.id, Note.user_id == user.id, Note.content_md != "")
        .order_by(Paper.year.desc().nulls_last(), Paper.title)
    ).all()
    sections = [f"# Notes — {library.name}\n"]
    for note, paper in rows:
        authors = ", ".join(paper.authors)
        heading = f"## {paper.title}" + (f" ({paper.year})" if paper.year else "")
        meta = " — ".join(part for part in (authors, paper.venue, paper.doi) if part)
        sections.append(f"{heading}\n\n{meta}\n\n{note.content_md.strip()}\n")
    return PlainTextResponse("\n".join(sections), media_type="text/markdown")


@router.get("/{library_id}/graph", response_model=GraphOut)
def library_graph(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    papers = db.scalars(select(Paper).where(Paper.library_id == library.id)).all()
    return build_graph(db, papers, user.id)


@router.post("/{library_id}/citations/refresh", response_model=CitationRefreshReport)
def refresh_citations(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Fetch reference lists from Semantic Scholar for papers that have a
    DOI/arXiv id but no stored references yet."""
    library = get_library_with_role(db, user, library_id, Role.editor)
    papers = db.scalars(select(Paper).where(Paper.library_id == library.id)).all()
    return refresh_papers(db, papers)


@router.get("/{library_id}/export.bib", response_class=PlainTextResponse)
def export_bibtex(
    library_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    papers = db.scalars(
        select(Paper).where(Paper.library_id == library.id).order_by(Paper.id)
    ).all()
    return PlainTextResponse(
        library_to_bibtex(papers), media_type="application/x-bibtex"
    )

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
from ..models import Library, LibraryMember, Paper, Role, User
from ..scanner import scan_library
from ..schemas import (
    LibraryCreate,
    LibraryDetailOut,
    LibraryOut,
    MemberUpsert,
    PaperOut,
    ScanReport,
)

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


@router.get("/{library_id}/papers", response_model=list[PaperOut])
def list_papers(
    library_id: int,
    q: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    library = get_library_with_role(db, user, library_id, Role.viewer)
    query = select(Paper).where(Paper.library_id == library.id)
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
    return db.scalars(query.order_by(Paper.added_at.desc())).all()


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

"""Public read-only share links.

A share token is a capability, never an identity. It is deliberately kept
off the ``deps.resolve_token`` path that mints user sessions: resolving a
share yields a :class:`Share` row and nothing else, so a share request can
only ever read the papers of its own scope. Everything a visitor sees is
assembled here, from bibliographic metadata alone — no notes, highlights,
reading states, tags, members, file paths, or server settings.

Unknown, revoked, and expired tokens all answer 404, the same way
non-membership does, so a link never reveals that it once existed.
"""

from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .deps import get_library_with_role, get_project_with_role
from .models import (
    Collection,
    CollectionPaper,
    LibraryMember,
    Paper,
    ProjectPaper,
    Role,
    Share,
    ShareScope,
    User,
)
from .schemas import PublicPaperOut
from .security import hash_token
from .server_settings import get_bool

NOT_FOUND = "This share link is not valid (it may have been revoked or expired)."
DISABLED = (
    "Public share links are turned off on this server. An admin can turn "
    "them back on under Settings → Server → Sharing."
)
DOWNLOADS_DISABLED = "PDF downloads through share links are turned off on this server."


def sharing_enabled(db: Session) -> bool:
    return get_bool(db, "shares_enabled")


def downloads_enabled(db: Session, share: Share) -> bool:
    """A share offers PDFs only when its owner allowed it and the server does."""
    return share.allow_downloads and get_bool(db, "shares_allow_downloads")


def is_expired(share: Share) -> bool:
    if share.expires_at is None:
        return False
    expires = share.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return expires < datetime.now(timezone.utc)


def authorize_target(db: Session, user: User, scope: ShareScope, target_id: int) -> str:
    """Only someone who owns the thing may publish it. Returns the target's
    display name; missing or inaccessible targets answer 404."""
    if scope == ShareScope.library:
        return get_library_with_role(db, user, target_id, Role.owner).name
    if scope == ShareScope.collection:
        collection = db.get(Collection, target_id)
        if collection is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Collection not found")
        get_library_with_role(db, user, collection.library_id, Role.owner)
        return collection.name
    # Via get_project_with_role so admins (and co-owners) can audit and revoke
    # a leaking link, which a bare created_by check silently forbade.
    return get_project_with_role(db, user, target_id, Role.owner).name


def resolve_share(db: Session, token: str) -> Share:
    """The share behind a raw token. Unknown, malformed, and expired tokens
    are indistinguishable to the caller, and so is every token while the
    admin has sharing switched off (the rows stay, and answer again once it
    is back on)."""
    share = None
    if token and sharing_enabled(db):
        share = db.scalar(select(Share).where(Share.token_hash == hash_token(token)))
    if share is None or is_expired(share):
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
    return share


def target_name(db: Session, share: Share) -> str | None:
    """The shared thing's name, or None if the link is no longer legitimate.

    A share lives exactly as long as its creator's ownership of the target:
    the same check that gated minting is re-run on every read. So a deleted
    account, a revoked owner role, or a deleted target all kill the link —
    and an id that SQLite later hands to a different library's collection
    cannot revive it, because the creator does not own that one.
    """
    author = db.get(User, share.created_by)
    if author is None:
        return None
    try:
        return authorize_target(db, author, share.scope, share.target_id)
    except HTTPException:
        return None


def share_papers(db: Session, share: Share) -> list[Paper]:
    """Exactly the papers in the share's scope, in a stable order."""
    if share.scope == ShareScope.library:
        query = select(Paper).where(Paper.library_id == share.target_id)
    elif share.scope == ShareScope.collection:
        query = (
            select(Paper)
            .join(CollectionPaper, CollectionPaper.paper_id == Paper.id)
            .where(CollectionPaper.collection_id == share.target_id)
        )
    else:
        # A project may collect papers from any library its creator can merely
        # *read*, so publishing it verbatim would republish someone else's
        # library. Minting a library or collection share requires owning that
        # library; a project share holds itself to the same bar and carries
        # only the papers whose library the sharer owns. The share's
        # paper_count reflects the filtered total, so the sharer sees what
        # actually went out.
        query = (
            select(Paper)
            .join(ProjectPaper, ProjectPaper.paper_id == Paper.id)
            .where(
                ProjectPaper.project_id == share.target_id,
                Paper.library_id.in_(_owned_library_ids(db, share.created_by)),
            )
        )
    return db.scalars(query.order_by(Paper.library_id, Paper.id)).all()


def _owned_library_ids(db: Session, user_id: int):
    """Libraries this user owns — the only content they may publish."""
    return select(LibraryMember.library_id).where(
        LibraryMember.user_id == user_id, LibraryMember.role == Role.owner
    )


def public_paper(paper: Paper) -> PublicPaperOut:
    return PublicPaperOut(
        id=paper.id,
        title=paper.title,
        authors=paper.authors,
        year=paper.year,
        venue=paper.venue,
        doi=paper.doi,
        arxiv_id=paper.arxiv_id,
        abstract=paper.abstract,
        has_file=bool(paper.file_path),
    )


def record_view(db: Session, share: Share) -> None:
    """So the owner can see whether a link has actually been opened."""
    share.view_count += 1
    share.last_viewed_at = datetime.now(timezone.utc)
    db.commit()

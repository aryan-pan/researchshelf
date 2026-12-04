import enum
import json
from datetime import datetime, timezone

from sqlalchemy import (
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Role(str, enum.Enum):
    viewer = "viewer"
    editor = "editor"
    owner = "owner"


ROLE_ORDER = {Role.viewer: 0, Role.editor: 1, Role.owner: 2}


class ReadingStatus(str, enum.Enum):
    unread = "unread"
    reading = "reading"
    read = "read"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(String(512))
    is_admin: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    memberships: Mapped[list["LibraryMember"]] = relationship(back_populates="user")


class AuthToken(Base):
    __tablename__ = "auth_tokens"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)

    user: Mapped[User] = relationship()


class UserPref(Base):
    """Per-user UI preferences (theme, accent, density, layout) — stored
    server-side so they follow the user across devices."""

    __tablename__ = "user_prefs"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    prefs_json: Mapped[str] = mapped_column(Text, default="{}")


class ServerSetting(Base):
    """Admin-editable server configuration, overriding environment defaults."""

    __tablename__ = "server_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class ApiKey(Base):
    """Long-lived named token for agents and integrations, managed from the
    settings UI. Shown once at creation; only the hash is stored."""

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    user: Mapped[User] = relationship()


class Library(Base):
    __tablename__ = "libraries"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    folder_path: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    members: Mapped[list["LibraryMember"]] = relationship(
        back_populates="library", cascade="all, delete-orphan"
    )
    papers: Mapped[list["Paper"]] = relationship(
        back_populates="library", cascade="all, delete-orphan"
    )


class LibraryMember(Base):
    __tablename__ = "library_members"
    __table_args__ = (UniqueConstraint("library_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.viewer)

    library: Mapped[Library] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="memberships")


class Paper(Base):
    __tablename__ = "papers"
    __table_args__ = (UniqueConstraint("library_id", "file_sha256"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id"), index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    authors_json: Mapped[str] = mapped_column(Text, default="[]")
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    venue: Mapped[str | None] = mapped_column(Text, nullable=True)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    arxiv_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_path: Mapped[str] = mapped_column(Text)  # relative to library folder
    file_sha256: Mapped[str] = mapped_column(String(64), index=True)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    metadata_source: Mapped[str] = mapped_column(String(32), default="scan")
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    library: Mapped[Library] = relationship(back_populates="papers")

    @property
    def authors(self) -> list[str]:
        return json.loads(self.authors_json)

    @authors.setter
    def authors(self, value: list[str]) -> None:
        self.authors_json = json.dumps(value)


class Collection(Base):
    __tablename__ = "collections"

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("collections.id"), nullable=True
    )


class CollectionPaper(Base):
    __tablename__ = "collection_papers"
    __table_args__ = (UniqueConstraint("collection_id", "paper_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    collection_id: Mapped[int] = mapped_column(ForeignKey("collections.id"), index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)


class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("library_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))


class PaperTag(Base):
    __tablename__ = "paper_tags"
    __table_args__ = (UniqueConstraint("paper_id", "tag_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id"), index=True)


class PaperFile(Base):
    """A supplementary attachment on a paper (supplement, slides, data, code
    archive). The paper's primary PDF stays on the papers row."""

    __tablename__ = "paper_files"
    __table_args__ = (UniqueConstraint("paper_id", "file_sha256"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    file_path: Mapped[str] = mapped_column(Text)  # relative to library folder
    file_sha256: Mapped[str] = mapped_column(String(64))
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PaperAudio(Base):
    """Generated text-to-speech narration for a paper. The audio file is
    derived data and lives under the server's data directory (not the
    library folder, which holds only the user's own files)."""

    __tablename__ = "paper_audio"

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), unique=True, index=True)
    file_path: Mapped[str] = mapped_column(Text)  # relative to the data directory
    provider: Mapped[str] = mapped_column(String(32))
    voice: Mapped[str] = mapped_column(String(64), default="")
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    text_chars: Mapped[int] = mapped_column(Integer, default=0)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PaperReference(Base):
    """One outgoing reference from a paper, stored as raw identifiers.
    Graph edges are resolved at query time by matching DOI/arXiv id against
    papers in scope, so edges appear as the library grows."""

    __tablename__ = "paper_references"

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    arxiv_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="agent")


class SuggestionStatus(str, enum.Enum):
    pending = "pending"
    accepted = "accepted"
    dismissed = "dismissed"


class Project(Base):
    """A personal research workspace: a brief describing intent, papers pulled
    from any accessible library, and an inbox of suggested papers."""

    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    description_md: Mapped[str] = mapped_column(Text, default="")
    keywords: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ProjectMember(Base):
    """Collaborators on a shared project. The creator is the implicit owner;
    rows here add viewers/editors/co-owners who see the same papers, inbox,
    and project-bound manuscripts."""

    __tablename__ = "project_members"
    __table_args__ = (UniqueConstraint("project_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.viewer)

    user: Mapped[User] = relationship()


class ProjectPaper(Base):
    __tablename__ = "project_papers"
    __table_args__ = (UniqueConstraint("project_id", "paper_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ProjectSuggestion(Base):
    """An externally-proposed paper waiting in a project's inbox. Posted by
    the built-in arXiv discovery or by any agent via the API."""

    __tablename__ = "project_suggestions"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(Text)
    authors_json: Mapped[str] = mapped_column(Text, default="[]")
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    venue: Mapped[str | None] = mapped_column(Text, nullable=True)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    arxiv_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(64), default="agent")
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[SuggestionStatus] = mapped_column(
        Enum(SuggestionStatus), default=SuggestionStatus.pending
    )
    paper_id: Mapped[int | None] = mapped_column(ForeignKey("papers.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    @property
    def authors(self) -> list[str]:
        return json.loads(self.authors_json)

    @authors.setter
    def authors(self, value: list[str]) -> None:
        self.authors_json = json.dumps(value)


class LibrarySync(Base):
    """Automatic Zotero re-import: point a library at a Zotero data
    directory once and the server re-imports on an interval — imports are
    idempotent, so only new items land."""

    __tablename__ = "library_syncs"

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(
        ForeignKey("libraries.id"), unique=True, index=True
    )
    zotero_dir: Mapped[str] = mapped_column(Text)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=60)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_report: Mapped[str] = mapped_column(Text, default="")


class SavedSearch(Base):
    """A named library search a user returns to — query plus filters."""

    __tablename__ = "saved_searches"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    query: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="")
    tag: Mapped[str] = mapped_column(String(100), default="")
    collection_id: Mapped[int | None] = mapped_column(
        ForeignKey("collections.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ProjectFeed(Base):
    """An RSS/Atom feed (journal alerts, lab blogs) whose new entries land
    in the project's suggestion inbox on refresh."""

    __tablename__ = "project_feeds"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Manuscript(Base):
    """A LaTeX document edited and compiled in the browser. The
    bibliography is generated from the owner's libraries at compile time,
    so \\cite works with ResearchShelf citekeys. Compiled PDFs are derived
    data under the data directory."""

    __tablename__ = "manuscripts"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    content: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    compiled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Annotation(Base):
    """A highlight on a page of a paper, shared with everyone who can see the
    paper. Rects are normalized (0..1) relative to the page so they survive
    any zoom level or screen size."""

    __tablename__ = "annotations"

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    page: Mapped[int] = mapped_column(Integer)
    rects_json: Mapped[str] = mapped_column(Text, default="[]")
    quote: Mapped[str] = mapped_column(Text, default="")
    color: Mapped[str] = mapped_column(String(16), default="yellow")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    user: Mapped["User"] = relationship()

    @property
    def rects(self) -> list[list[float]]:
        return json.loads(self.rects_json)

    @rects.setter
    def rects(self, value: list[list[float]]) -> None:
        self.rects_json = json.dumps(value)


class AnnotationComment(Base):
    __tablename__ = "annotation_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    annotation_id: Mapped[int] = mapped_column(ForeignKey("annotations.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    user: Mapped["User"] = relationship()


class Note(Base):
    """One private Markdown note per user per paper — the unit that library-wide
    literature-review export is assembled from."""

    __tablename__ = "notes"
    __table_args__ = (UniqueConstraint("user_id", "paper_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    content_md: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ReadingState(Base):
    __tablename__ = "reading_states"
    __table_args__ = (UniqueConstraint("user_id", "paper_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    status: Mapped[ReadingStatus] = mapped_column(
        Enum(ReadingStatus), default=ReadingStatus.unread
    )
    page: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class LibraryWatch(Base):
    """Automatic folder watching: rescan a library's folder on an interval
    so PDFs dropped in appear without pressing Scan. Reuses the same
    idempotent scan a manual scan runs, so nothing duplicates."""

    __tablename__ = "library_watches"

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(
        ForeignKey("libraries.id"), unique=True, index=True
    )
    enabled: Mapped[bool] = mapped_column(default=True)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=15)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    last_scanned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_report: Mapped[str] = mapped_column(Text, default="")


class PaperOcr(Base):
    """OCR record for a paper whose PDF carried no extractable text. The
    recognized text is written to a sidecar file under the server's data
    directory (derived data, removed with this row) and fed into the FTS
    index the same way born-digital text is."""

    __tablename__ = "paper_ocr"

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), unique=True, index=True)
    file_path: Mapped[str] = mapped_column(Text)  # relative to the data directory
    char_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RetractionStatus(str, enum.Enum):
    clear = "clear"
    retracted = "retracted"


class PaperRetraction(Base):
    """The result of checking a paper's DOI against retraction data
    (Crossref's update-to relationships, which also carry the Retraction
    Watch dataset). One row per paper, refreshed by a library-wide sweep
    job — never deleted, so the check history (source + timestamp) is
    always visible next to the badge."""

    __tablename__ = "paper_retractions"

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), unique=True, index=True)
    status: Mapped[RetractionStatus] = mapped_column(Enum(RetractionStatus))
    source: Mapped[str] = mapped_column(String(32), default="crossref")
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PaperPublishedUpdate(Base):
    """A detected peer-reviewed version of an arXiv preprint (matched by
    title against Crossref), offered to the user as an update to accept —
    the paper's DOI/venue/year are never overwritten without consent."""

    __tablename__ = "paper_published_updates"

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), unique=True, index=True)
    doi: Mapped[str] = mapped_column(String(255))
    venue: Mapped[str | None] = mapped_column(Text, nullable=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="crossref")
    status: Mapped[SuggestionStatus] = mapped_column(
        Enum(SuggestionStatus), default=SuggestionStatus.pending
    )
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PaperCitationMetric(Base):
    """Cached external cited-by count (OpenAlex), refreshed on demand — never
    fetched on ordinary page loads."""

    __tablename__ = "paper_citation_metrics"

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), unique=True, index=True)
    cited_by_count: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(32), default="openalex")
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ManuscriptFormat(Base):
    """Which editor a manuscript uses: ``rich`` (Markdown) or ``latex``.

    Manuscripts predate this table and the schema is additive-only, so the
    mode lives here rather than on ``manuscripts``. A missing row means
    ``latex`` — every manuscript written before rich text keeps behaving
    exactly as it did.
    """

    __tablename__ = "manuscript_formats"
    __table_args__ = (UniqueConstraint("manuscript_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    manuscript_id: Mapped[int] = mapped_column(ForeignKey("manuscripts.id"), index=True)
    mode: Mapped[str] = mapped_column(String(16), default="latex")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ShareScope(str, enum.Enum):
    library = "library"
    collection = "collection"
    project = "project"


class Share(Base):
    """A public read-only link to one library, collection, or project.

    The token is a capability, not an identity: it never resolves to a user
    account, so it reaches nothing beyond the papers in its own scope. Only
    the token's sha256 is stored (as with ApiKey) and the link is shown once
    at creation. Shares are off until minted, revoked by deleting the row,
    and PDF downloads are opt-in per share.
    """

    __tablename__ = "shares"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    scope: Mapped[ShareScope] = mapped_column(Enum(ShareScope))
    target_id: Mapped[int] = mapped_column(Integer, index=True)
    label: Mapped[str] = mapped_column(String(255), default="")
    allow_downloads: Mapped[bool] = mapped_column(default=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_viewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    view_count: Mapped[int] = mapped_column(Integer, default=0)


class ClaimStance(str, enum.Enum):
    supports = "supports"
    contradicts = "contradicts"


class ProjectClaim(Base):
    """One assertion in a project's claim ledger ("X increases Y under Z"),
    backed by evidence links to highlights and papers."""

    __tablename__ = "project_claims"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    text: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    author: Mapped[User] = relationship()


class ClaimEvidence(Base):
    """A link from a claim to the evidence for or against it: exactly one of
    a highlight (`annotation_id`) or a whole paper (`paper_id`). A highlight
    link reaches its paper through the annotation, so it follows the
    highlight wherever a duplicate merge moves it."""

    __tablename__ = "claim_evidence"
    __table_args__ = (
        UniqueConstraint("claim_id", "annotation_id"),
        UniqueConstraint("claim_id", "paper_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("project_claims.id"), index=True)
    annotation_id: Mapped[int | None] = mapped_column(
        ForeignKey("annotations.id"), nullable=True, index=True
    )
    paper_id: Mapped[int | None] = mapped_column(
        ForeignKey("papers.id"), nullable=True, index=True
    )
    stance: Mapped[ClaimStance] = mapped_column(Enum(ClaimStance))
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PaperBibliography(Base):
    """A paper's own bibliography, parsed from its text by a background job
    so the reader can resolve in-text citations without re-reading the PDF
    per click. `file_sha256` records which PDF it was parsed from — a cache
    for a different file is treated as missing. Derived data: removed with
    its paper."""

    __tablename__ = "paper_bibliographies"

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), unique=True, index=True)
    file_sha256: Mapped[str] = mapped_column(String(64), default="")
    style: Mapped[str] = mapped_column(String(16), default="none")
    entries_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class SessionInfo(Base):
    """Bookkeeping for one sign-in session (an `AuthToken`): when it started,
    when it was last used and which client opened it, so a user can review
    and revoke their sessions. Removed together with its token. Sessions
    that predate this table get a row on first use, with no start time."""

    __tablename__ = "session_infos"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    user_agent: Mapped[str] = mapped_column(String(255), default="")


class Notification(Base):
    """Something a member should hear about: new inbox papers, a reply on a
    highlight, being added to a library or project, an integrity finding.
    Shown in the in-app inbox and delivered to the member's channels.
    ``key`` collapses repeats (one unread "new papers" entry per project
    whose count grows instead of a new row each refresh)."""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str] = mapped_column(String(500), default="")
    key: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    count: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class NotificationChannel(Base):
    """Where a member's notifications are delivered beyond the in-app inbox:
    ``email`` (always their account address, through the server's SMTP),
    ``ntfy`` (a topic URL on ntfy.sh or a self-hosted ntfy/Gotify-style
    server) or ``webhook`` (a JSON POST, Slack/Discord/Matrix-compatible).
    ``cadence`` is instant, daily or weekly; a digest sends at most one
    message per period, and only when something new arrived."""

    __tablename__ = "notification_channels"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    target: Mapped[str] = mapped_column(String(500), default="")
    secret: Mapped[str] = mapped_column(String(500), default="")
    cadence: Mapped[str] = mapped_column(String(16), default="instant")
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="")


class RemovedFile(Base):
    """A PDF whose paper was deleted from a library. Folder scans, watch
    folders and Zotero syncs skip these hashes so the paper doesn't come back
    on its own; adding the same file deliberately (upload, attach, fetch)
    clears the entry."""

    __tablename__ = "removed_files"
    __table_args__ = (UniqueConstraint("library_id", "file_sha256"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id"), index=True)
    file_sha256: Mapped[str] = mapped_column(String(64))
    removed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PaperDetail(Base):
    """What kind of item an entry is (book, chapter, thesis, dataset, …) and
    the fields only some kinds have (publisher, ISBN, edition, version,
    URL…), as a JSON object keyed by ``itemtypes.FIELDS``. A paper with no
    row is a journal article. Removed with its paper."""

    __tablename__ = "paper_details"

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), unique=True, index=True)
    item_type: Mapped[str] = mapped_column(String(24), default="article")
    fields_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class NotebookEntry(Base):
    """A research-notebook entry: a dated Markdown page — a reading log, an
    experiment, a meeting, an idea. Private to its author unless it belongs
    to a project, where every project member can read it. Only the author
    edits it."""

    __tablename__ = "notebook_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(20), default="note")
    title: Mapped[str] = mapped_column(String(300), default="")
    body_md: Mapped[str] = mapped_column(Text, default="")
    entry_date: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class NotebookPaper(Base):
    """A paper an entry links to (``/papers/<id>`` in its Markdown), kept in
    step with the body on every save; drives backlinks on the paper page."""

    __tablename__ = "notebook_papers"
    __table_args__ = (UniqueConstraint("entry_id", "paper_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("notebook_entries.id"), index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)


class ProjectDomain(Base):
    """The research field a project is in (``domains.DOMAINS``). A preset
    only: it picks the discovery sources, suggested matrix columns and
    citation style, and whether the systematic-review tools are offered
    up front. No row means "general"."""

    __tablename__ = "project_domains"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), unique=True, index=True)
    domain: Mapped[str] = mapped_column(String(24), default="general")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ReviewProtocol(Base):
    """A project's systematic-review protocol: the question (PICO), the
    criteria, the exclusion reasons screeners pick from, whether screening
    takes two independent reviewers, and the PRISMA counts that come from
    outside ResearchShelf."""

    __tablename__ = "review_protocols"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), unique=True, index=True)
    enabled: Mapped[bool] = mapped_column(default=True)
    question: Mapped[str] = mapped_column(Text, default="")
    population: Mapped[str] = mapped_column(Text, default="")
    intervention: Mapped[str] = mapped_column(Text, default="")
    comparison: Mapped[str] = mapped_column(Text, default="")
    outcome: Mapped[str] = mapped_column(Text, default="")
    inclusion_md: Mapped[str] = mapped_column(Text, default="")
    exclusion_md: Mapped[str] = mapped_column(Text, default="")
    exclusion_reasons_json: Mapped[str] = mapped_column(Text, default="[]")
    dual_screening: Mapped[bool] = mapped_column(default=False)
    records_other_sources: Mapped[int] = mapped_column(Integer, default=0)
    duplicates_removed: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ScreeningDecision(Base):
    """One reviewer's decision on one project paper at one stage
    (``ta`` title/abstract, ``ft`` full text)."""

    __tablename__ = "screening_decisions"
    __table_args__ = (UniqueConstraint("project_id", "paper_id", "stage", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    stage: Mapped[str] = mapped_column(String(4))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    decision: Mapped[str] = mapped_column(String(10))  # include | exclude | maybe
    reason: Mapped[str] = mapped_column(String(200), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ScreeningResolution(Base):
    """The settled decision on a paper at a stage where reviewers disagreed
    (or where someone settles it directly); overrides the votes."""

    __tablename__ = "screening_resolutions"
    __table_args__ = (UniqueConstraint("project_id", "paper_id", "stage"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    stage: Mapped[str] = mapped_column(String(4))
    decision: Mapped[str] = mapped_column(String(10))
    reason: Mapped[str] = mapped_column(String(200), default="")
    resolved_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class MatrixColumn(Base):
    """A column of a project's literature matrix (extraction table)."""

    __tablename__ = "matrix_columns"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(10), default="text")  # text|number|choice|yesno
    options_json: Mapped[str] = mapped_column(Text, default="[]")
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MatrixCell(Base):
    __tablename__ = "matrix_cells"
    __table_args__ = (UniqueConstraint("column_id", "paper_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    column_id: Mapped[int] = mapped_column(ForeignKey("matrix_columns.id"), index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class PaperChunk(Base):
    """A passage of a paper's text (page-tagged), the unit questions are
    answered from, with its embedding when semantic search is on. Rebuilt
    when the paper's file changes (``source_sha``). Derived data, removed
    with its paper."""

    __tablename__ = "paper_chunks"

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    text: Mapped[str] = mapped_column(Text)
    source_sha: Mapped[str] = mapped_column(String(80), default="")
    model: Mapped[str] = mapped_column(String(200), default="")
    vector: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)


class PaperVector(Base):
    """One normalized vector per paper and embedding model (the mean of its
    passages), for semantic search and similar papers."""

    __tablename__ = "paper_vectors"
    __table_args__ = (UniqueConstraint("paper_id", "model"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    model: Mapped[str] = mapped_column(String(200))
    vector: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ManuscriptStyle(Base):
    """The citation style a manuscript's preview, Word export and PDF use
    (see ``citestyles.py``). No row means the original author–year format."""

    __tablename__ = "manuscript_styles"
    __table_args__ = (UniqueConstraint("manuscript_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    manuscript_id: Mapped[int] = mapped_column(ForeignKey("manuscripts.id"), index=True)
    style: Mapped[str] = mapped_column(String(40))


class ManuscriptVersion(Base):
    """A saved state of a manuscript's text. ``auto`` versions follow
    editing sessions (one per author per quiet gap) and are pruned past the
    retention count; ``named`` versions (and ones made at submission) are
    kept until deleted."""

    __tablename__ = "manuscript_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    manuscript_id: Mapped[int] = mapped_column(ForeignKey("manuscripts.id"), index=True)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(16), default="auto")
    label: Mapped[str] = mapped_column(String(200), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ManuscriptComment(Base):
    """A review comment on a manuscript, optionally anchored to a quoted
    passage, with one level of replies. Resolving closes the thread."""

    __tablename__ = "manuscript_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    manuscript_id: Mapped[int] = mapped_column(ForeignKey("manuscripts.id"), index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("manuscript_comments.id"), nullable=True, index=True
    )
    quote: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class ManuscriptSubmission(Base):
    """One submission of a manuscript to a venue, with its status and the
    version of the text that was sent."""

    __tablename__ = "manuscript_submissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    manuscript_id: Mapped[int] = mapped_column(ForeignKey("manuscripts.id"), index=True)
    venue: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(32), default="planned")
    submitted_on: Mapped[str] = mapped_column(String(10), default="")
    decision_on: Mapped[str] = mapped_column(String(10), default="")
    reference: Mapped[str] = mapped_column(String(200), default="")
    url: Mapped[str] = mapped_column(String(1000), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    version_id: Mapped[int | None] = mapped_column(
        ForeignKey("manuscript_versions.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SubmissionEvent(Base):
    """A status change in a submission's timeline."""

    __tablename__ = "submission_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int] = mapped_column(
        ForeignKey("manuscript_submissions.id"), index=True
    )
    status: Mapped[str] = mapped_column(String(32))
    on: Mapped[str] = mapped_column(String(10))
    note: Mapped[str] = mapped_column(Text, default="")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ReviewerPoint(Base):
    """One point a peer reviewer raised on a submission, and the authors'
    response to it (for the response-to-reviewers letter)."""

    __tablename__ = "reviewer_points"

    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int] = mapped_column(
        ForeignKey("manuscript_submissions.id"), index=True
    )
    round: Mapped[int] = mapped_column(Integer, default=1)
    reviewer: Mapped[str] = mapped_column(String(100), default="Reviewer 1")
    position: Mapped[int] = mapped_column(Integer, default=0)
    comment: Mapped[str] = mapped_column(Text)
    response: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="open")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuthorFollow(Base):
    """An author a member follows (an OpenAlex author id); their new works
    arrive in the member's alerts feed."""

    __tablename__ = "author_follows"
    __table_args__ = (UniqueConstraint("user_id", "openalex_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    openalex_id: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(300))
    orcid: Mapped[str] = mapped_column(String(40), default="")
    institution: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class CitationWatch(Base):
    """A paper a member wants to hear about when new work cites it."""

    __tablename__ = "citation_watches"
    __table_args__ = (UniqueConstraint("user_id", "paper_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    openalex_id: Mapped[str] = mapped_column(String(40), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AlertItem(Base):
    """A work in a member's alerts feed: by a followed author, citing a
    watched paper, or recommended from what they read. ``key`` is the
    work's strongest identity key (see ``citations.match_keys``)."""

    __tablename__ = "alert_items"
    __table_args__ = (UniqueConstraint("user_id", "kind", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    key: Mapped[str] = mapped_column(String(500))
    source_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(Text)
    authors_json: Mapped[str] = mapped_column(Text, default="[]")
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    venue: Mapped[str] = mapped_column(String(500), default="")
    doi: Mapped[str] = mapped_column(String(255), default="")
    arxiv_id: Mapped[str] = mapped_column(String(64), default="")
    url: Mapped[str] = mapped_column(String(1000), default="")
    abstract: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    published: Mapped[str] = mapped_column(String(10), default="")
    state: Mapped[str] = mapped_column(String(16), default="new")
    added_paper_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    found_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AlertCheck(Base):
    """When a member's alerts were last refreshed."""

    __tablename__ = "alert_checks"
    __table_args__ = (UniqueConstraint("user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    report_json: Mapped[str] = mapped_column(Text, default="{}")


class AnnotationArea(Base):
    """Marks a highlight as an area (a box around a figure, table or
    equation) rather than text. ``image_path`` is the snapshot the reader
    captured, relative to the data directory (derived data)."""

    __tablename__ = "annotation_areas"
    __table_args__ = (UniqueConstraint("annotation_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    annotation_id: Mapped[int] = mapped_column(ForeignKey("annotations.id"), index=True)
    image_path: Mapped[str] = mapped_column(String(500), default="")


class PaperSummary(Base):
    """A model-written summary of a paper, shared with everyone who can read
    it; regenerated on request."""

    __tablename__ = "paper_summaries"
    __table_args__ = (UniqueConstraint("paper_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    content: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Flashcard(Base):
    """A member's study card (front/back), optionally from a paper or one of
    their highlights, scheduled by spaced repetition (SM-2)."""

    __tablename__ = "flashcards"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    paper_id: Mapped[int | None] = mapped_column(
        ForeignKey("papers.id"), nullable=True, index=True
    )
    annotation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    front: Mapped[str] = mapped_column(Text)
    back: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(16), default="manual")
    due: Mapped[str] = mapped_column(String(10))
    interval: Mapped[int] = mapped_column(Integer, default=0)
    ease: Mapped[float] = mapped_column(default=2.5)
    reps: Mapped[int] = mapped_column(Integer, default=0)
    lapses: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class VapidKey(Base):
    """The server's Web Push signing key (P-256, PEM). One row, made on
    first use; kept in the database so backups carry it."""

    __tablename__ = "vapid_keys"

    id: Mapped[int] = mapped_column(primary_key=True)
    private_pem: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class OidcIdentity(Base):
    """An account's identity at a single sign-on provider (issuer + subject)."""

    __tablename__ = "oidc_identities"
    __table_args__ = (UniqueConstraint("issuer", "subject"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    issuer: Mapped[str] = mapped_column(String(500))
    subject: Mapped[str] = mapped_column(String(255))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class OidcLogin(Base):
    """A single sign-on attempt in flight (state, nonce, PKCE verifier);
    once the provider confirms it, a one-time code the browser exchanges
    for a session. Rows live minutes."""

    __tablename__ = "oidc_logins"

    state: Mapped[str] = mapped_column(String(64), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(64))
    verifier: Mapped[str] = mapped_column(String(128))
    redirect_uri: Mapped[str] = mapped_column(String(500))
    return_to: Mapped[str] = mapped_column(String(500), default="/")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    exchange_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AiConnection(Base):
    """A member's own AI model: a Claude or OpenAI API key, or their ChatGPT
    plan (OAuth tokens from OpenAI's Sign in with ChatGPT). One per member;
    used for their AI requests in place of the server's model."""

    __tablename__ = "ai_connections"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))  # anthropic | openai | chatgpt
    model: Mapped[str] = mapped_column(String(200), default="")
    api_key: Mapped[str] = mapped_column(Text, default="")
    # ChatGPT plan only.
    account_email: Mapped[str] = mapped_column(String(255), default="")
    subject: Mapped[str] = mapped_column(String(255), default="")
    client_id: Mapped[str] = mapped_column(String(200), default="")
    host_id: Mapped[str] = mapped_column(String(100), default="")
    access_token: Mapped[str] = mapped_column(Text, default="")
    refresh_token: Mapped[str] = mapped_column(Text, default="")
    id_token: Mapped[str] = mapped_column(Text, default="")
    scopes: Mapped[str] = mapped_column(Text, default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    welcomed: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ChatgptLogin(Base):
    """A ChatGPT-plan sign-in in flight: PKCE verifier, state and nonce for
    one member. Rows live minutes."""

    __tablename__ = "chatgpt_logins"

    state: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    nonce: Mapped[str] = mapped_column(String(64))
    verifier: Mapped[str] = mapped_column(String(128))
    client_id: Mapped[str] = mapped_column(String(200))
    host_id: Mapped[str] = mapped_column(String(100))
    redirect_uri: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ProjectTask(Base):
    """A card on a project's task board."""

    __tablename__ = "project_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    notes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(10), default="todo")  # todo | doing | done
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    due: Mapped[str] = mapped_column(String(10), default="")  # YYYY-MM-DD or ""
    paper_id: Mapped[int | None] = mapped_column(ForeignKey("papers.id"), nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ProjectMilestone(Base):
    """A milestone (thesis chapter, proposal, defence…) that its owner
    submits and a reviewer (a project owner or the named reviewer) signs
    off or sends back."""

    __tablename__ = "project_milestones"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    notes: Mapped[str] = mapped_column(Text, default="")
    due: Mapped[str] = mapped_column(String(10), default="")
    # planned | submitted | approved | changes
    status: Mapped[str] = mapped_column(String(12), default="planned")
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    feedback: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ReadingSession(Base):
    """A reading-group (journal club) meeting on one paper."""

    __tablename__ = "reading_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    paper_id: Mapped[int | None] = mapped_column(ForeignKey("papers.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(300), default="")
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    place: Mapped[str] = mapped_column(String(500), default="")
    presenter_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    agenda: Mapped[str] = mapped_column(Text, default="")
    takeaways: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SessionRsvp(Base):
    __tablename__ = "reading_session_rsvps"

    session_id: Mapped[int] = mapped_column(ForeignKey("reading_sessions.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    answer: Mapped[str] = mapped_column(String(8))  # going | maybe | no


class WikiPage(Base):
    """A page of a project's wiki (Markdown)."""

    __tablename__ = "wiki_pages"
    __table_args__ = (UniqueConstraint("project_id", "slug"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    slug: Mapped[str] = mapped_column(String(120))
    title: Mapped[str] = mapped_column(String(200))
    body_md: Mapped[str] = mapped_column(Text, default="")
    pinned: Mapped[bool] = mapped_column(default=False)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class WikiRevision(Base):
    """An earlier text of a wiki page (the latest few are kept)."""

    __tablename__ = "wiki_revisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("wiki_pages.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body_md: Mapped[str] = mapped_column(Text, default="")
    edited_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    edited_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MetaAnalysis(Base):
    """A meta-analysis in a project: one outcome, one effect measure, one
    pooling model; its studies are `meta_studies`."""

    __tablename__ = "meta_analyses"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    outcome: Mapped[str] = mapped_column(String(300), default="")
    measure: Mapped[str] = mapped_column(String(20), default="smd")
    model: Mapped[str] = mapped_column(String(10), default="random")
    group1: Mapped[str] = mapped_column(String(80), default="")
    group2: Mapped[str] = mapped_column(String(80), default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MetaStudy(Base):
    """One paper's data in a meta-analysis: raw group numbers or a reported
    estimate with its 95% CI (`inputs_json`)."""

    __tablename__ = "meta_studies"
    __table_args__ = (UniqueConstraint("analysis_id", "paper_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    analysis_id: Mapped[int] = mapped_column(ForeignKey("meta_analyses.id"), index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    label: Mapped[str] = mapped_column(String(120), default="")
    inputs_json: Mapped[str] = mapped_column(Text, default="{}")
    position: Mapped[int] = mapped_column(default=0)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class RobAssessment(Base):
    """One reviewer's risk-of-bias judgments for a paper with one tool."""

    __tablename__ = "rob_assessments"
    __table_args__ = (UniqueConstraint("project_id", "paper_id", "tool", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    tool: Mapped[str] = mapped_column(String(20))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    judgments_json: Mapped[str] = mapped_column(Text, default="{}")
    notes_json: Mapped[str] = mapped_column(Text, default="{}")
    overall: Mapped[str | None] = mapped_column(String(20), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class RobConsensus(Base):
    """The agreed risk-of-bias judgments for a paper after reviewers differ."""

    __tablename__ = "rob_consensus"
    __table_args__ = (UniqueConstraint("project_id", "paper_id", "tool"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    tool: Mapped[str] = mapped_column(String(20))
    judgments_json: Mapped[str] = mapped_column(Text, default="{}")
    overall: Mapped[str | None] = mapped_column(String(20), nullable=True)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class MetaAnalysisMethod(Base):
    """How a meta-analysis pools: the between-study variance estimator, the
    Hartung–Knapp–Sidik–Jonkman interval, and inverse-variance, Mantel–
    Haenszel or Peto pooling. An analysis without a row pools as it always
    has: DerSimonian–Laird, normal interval, inverse variance."""

    __tablename__ = "meta_analysis_methods"

    id: Mapped[int] = mapped_column(primary_key=True)
    analysis_id: Mapped[int] = mapped_column(
        ForeignKey("meta_analyses.id"), unique=True, index=True
    )
    tau2_method: Mapped[str] = mapped_column(String(10), default="reml")
    hksj: Mapped[bool] = mapped_column(default=True)
    pooling: Mapped[str] = mapped_column(String(10), default="iv")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class GradeAssessment(Base):
    """GRADE certainty for one meta-analysis's outcome: the starting level
    and the reviewers' rating of each reason to downgrade or upgrade
    (`ratings_json`: domain → {"change": int, "note": str}). Domains left
    unrated take the suggestion computed from the analysis."""

    __tablename__ = "grade_assessments"

    id: Mapped[int] = mapped_column(primary_key=True)
    analysis_id: Mapped[int] = mapped_column(
        ForeignKey("meta_analyses.id"), unique=True, index=True
    )
    start: Mapped[str] = mapped_column(String(10), default="high")
    ratings_json: Mapped[str] = mapped_column(Text, default="{}")
    importance: Mapped[str] = mapped_column(String(20), default="")
    comment: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ReviewSearch(Base):
    """One search for a systematic review, as PRISMA-S asks it to be
    reported: where (source and platform), the exact search, when, the
    limits, how many records it found, and how many were duplicates."""

    __tablename__ = "review_searches"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="database")
    source: Mapped[str] = mapped_column(String(200))
    platform: Mapped[str] = mapped_column(String(200), default="")
    query: Mapped[str] = mapped_column(Text, default="")
    searched_on: Mapped[str] = mapped_column(String(20), default="")
    limits: Mapped[str] = mapped_column(Text, default="")
    records: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    imported: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ReviewDuplicateCandidate(Base):
    """A record from an imported search that probably duplicates a paper
    already in the review, held back until someone decides: a duplicate
    (counted as removed) or a separate record (imported)."""

    __tablename__ = "review_duplicate_candidates"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    search_id: Mapped[int] = mapped_column(ForeignKey("review_searches.id"), index=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id"))
    entry_json: Mapped[str] = mapped_column(Text, default="{}")
    match_paper_id: Mapped[int | None] = mapped_column(ForeignKey("papers.id"), nullable=True)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    reasons: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(10), default="pending")
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Grant(Base):
    """A funding application tracked in a project: funder, call, amount,
    deadline and where it stands."""

    __tablename__ = "grants"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    funder: Mapped[str] = mapped_column(String(200), default="")
    programme: Mapped[str] = mapped_column(String(300), default="")
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    # idea | drafting | submitted | awarded | declined | withdrawn
    status: Mapped[str] = mapped_column(String(12), default="idea")
    deadline: Mapped[str] = mapped_column(String(10), default="")  # YYYY-MM-DD or ""
    decision_date: Mapped[str] = mapped_column(String(10), default="")
    lead_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    link: Mapped[str] = mapped_column(String(1000), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class CalendarFeed(Base):
    """A member's private calendar subscription: the feed URL carries a
    secret whose hash is kept here; rotating replaces it."""

    __tablename__ = "calendar_feeds"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class UserOrcid(Base):
    """A member's ORCID iD and the library their publications are filed in."""

    __tablename__ = "user_orcids"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    orcid: Mapped[str] = mapped_column(String(19))
    name: Mapped[str] = mapped_column(String(300), default="")
    library_id: Mapped[int | None] = mapped_column(ForeignKey("libraries.id"), nullable=True)
    imported_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ScholarlyRecord(Base):
    """A cached slice of an open scholarly source's record for one work —
    OpenAlex metrics or Semantic Scholar's summary — keyed by the source and
    the identifier it was asked for (``doi:…`` / ``arxiv:…``). ``found`` is
    false when the source answered that it has no such work, so misses are
    cached too. Shared by every library: it holds public data only."""

    __tablename__ = "scholarly_records"
    __table_args__ = (UniqueConstraint("source", "ident"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(16))
    ident: Mapped[str] = mapped_column(String(300), index=True)
    found: Mapped[bool] = mapped_column(default=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RetractionNotice(Base):
    """One entry of the local Retraction Watch copy: a notice (retraction,
    correction, expression of concern, reinstatement) about the work with
    ``original_doi``. Replaced wholesale on each refresh."""

    __tablename__ = "retraction_notices"

    id: Mapped[int] = mapped_column(primary_key=True)
    record_id: Mapped[int] = mapped_column(Integer)
    original_doi: Mapped[str] = mapped_column(String(255), index=True)
    nature: Mapped[str] = mapped_column(String(40))
    reasons: Mapped[str] = mapped_column(Text, default="")
    notice_doi: Mapped[str] = mapped_column(String(255), default="")
    notice_date: Mapped[str] = mapped_column(String(10), default="")


class RetractionMirror(Base):
    """State of the local Retraction Watch copy (a single row)."""

    __tablename__ = "retraction_mirror"

    id: Mapped[int] = mapped_column(primary_key=True)
    etag: Mapped[str] = mapped_column(String(200), default="")
    entries: Mapped[int] = mapped_column(Integer, default=0)
    refreshed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")


class Anchor(Base):
    """A verified quote in a paper: the words as they appear on the page,
    and the page. "Show me where" links open the reader at it."""

    __tablename__ = "anchors"

    id: Mapped[int] = mapped_column(primary_key=True)
    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), index=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(32), default="")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Operation(Base):
    """One edit to a library's records, kept so it can be undone and
    audited: ``changes_json`` lists {paper_id, field, before, after}."""

    __tablename__ = "operations"

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(32))
    summary: Mapped[str] = mapped_column(Text, default="")
    changes_json: Mapped[str] = mapped_column(Text, default="[]")
    undoable: Mapped[bool] = mapped_column(default=True)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

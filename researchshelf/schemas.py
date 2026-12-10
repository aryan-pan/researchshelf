from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from .models import ReadingStatus, Role, ShareScope, SuggestionStatus
from .settings_registry import ServerSettingsIn, ServerSettingsOut  # noqa: F401


class RegisterRequest(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1)
    password: str = Field(min_length=8)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    token: str
    expires_at: datetime


class UserOut(BaseModel):
    id: int
    email: str
    name: str
    is_admin: bool

    model_config = {"from_attributes": True}


class LibraryCreate(BaseModel):
    name: str = Field(min_length=1)
    folder_path: str | None = None
    create_folder: bool = False


class LibraryPatch(BaseModel):
    name: str | None = None
    folder_path: str | None = None
    create_folder: bool = False


class JobOut(BaseModel):
    id: str
    kind: str
    library_id: int
    status: str
    report: dict | None = None
    error: str | None = None
    started_at: str
    finished_at: str | None = None


class PersonOut(BaseModel):
    id: int
    name: str
    email: str

    model_config = {"from_attributes": True}


class MemberOut(BaseModel):
    user: UserOut
    role: Role

    model_config = {"from_attributes": True}


class MemberUpsert(BaseModel):
    email: EmailStr
    role: Role


class LibraryOut(BaseModel):
    id: int
    name: str
    folder_path: str
    paper_count: int = 0
    my_role: Role | None = None


class LibraryDetailOut(LibraryOut):
    members: list[MemberOut] = []


class ScanReport(BaseModel):
    added: int
    skipped: int
    errors: list[str] = []


class UploadReport(BaseModel):
    added: list["PaperOut"] = []
    duplicates: int = 0
    invalid: list[str] = []


class PaperFileOut(BaseModel):
    id: int
    filename: str
    file_size: int
    added_at: datetime

    model_config = {"from_attributes": True}


class CollectionOut(BaseModel):
    id: int
    name: str
    parent_id: int | None
    paper_count: int = 0


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    parent_id: int | None = None


class MergeRequest(BaseModel):
    keep_id: int
    merge_ids: list[int] = Field(min_length=1)


class FeedCreate(BaseModel):
    url: str = Field(min_length=8, max_length=2000)


class FeedOut(BaseModel):
    id: int
    url: str
    title: str

    model_config = {"from_attributes": True}


class SavedSearchIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    query: str = ""
    status: str = ""
    tag: str = ""
    collection_id: int | None = None


class SavedSearchOut(SavedSearchIn):
    id: int

    model_config = {"from_attributes": True}


class ManuscriptCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    project_id: int | None = None
    # Rich text (Markdown) or LaTeX; the mode lives in its own table, so
    # manuscripts written before rich text existed stay LaTeX.
    mode: Literal["rich", "latex"] = "latex"
    # A starter document for LaTeX manuscripts (see templates.TEMPLATES).
    template: str = Field(default="article", max_length=40)


class BundleFile(BaseModel):
    name: str
    size: int


class BundleWarning(BaseModel):
    level: Literal["error", "warn"]
    message: str


class BundleCheck(BaseModel):
    files: list[BundleFile]
    warnings: list[BundleWarning]


class ManuscriptPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    content: str | None = None
    project_id: int | None = None


class ManuscriptOut(BaseModel):
    id: int
    name: str
    project_id: int | None
    updated_at: datetime
    compiled_at: datetime | None
    has_pdf: bool = False
    has_docx: bool = False
    mode: Literal["rich", "latex"] = "latex"

    model_config = {"from_attributes": True}


class ManuscriptDetail(ManuscriptOut):
    content: str
    engine: str | None = None  # LaTeX engine available on the server, if any
    docx_available: bool = False  # optional python-docx extra installed
    role: Literal["viewer", "editor", "owner"] = "owner"  # the caller's access


class ManuscriptFileOut(BaseModel):
    name: str
    size: int


class ManuscriptFileRename(BaseModel):
    new_name: str = Field(min_length=1, max_length=150)


class CitationSuggestRequest(BaseModel):
    """The passage being written — a paragraph or a selection, not the
    whole draft."""

    text: str = ""
    limit: int = Field(default=8, ge=1, le=25)


class CitationSuggestion(BaseModel):
    paper_id: int
    library_id: int
    citekey: str
    title: str
    authors: list[str]
    year: int | None = None
    reason: str  # why this paper surfaced; never empty
    score: float


class CitationSuggestionsOut(BaseModel):
    terms: list[str]  # the salient terms the passage was searched with
    excluded: int  # papers skipped because the draft already cites them
    suggestions: list[CitationSuggestion]


class AnnotationUser(BaseModel):
    id: int
    name: str

    model_config = {"from_attributes": True}


class AnnotationCommentOut(BaseModel):
    id: int
    content: str
    user: AnnotationUser
    created_at: datetime

    model_config = {"from_attributes": True}


class AnnotationIn(BaseModel):
    page: int = Field(ge=1)
    rects: list[list[float]] = Field(min_length=1)
    quote: str = ""
    color: str = Field(default="yellow", max_length=16)
    comment: str | None = None
    kind: Literal["text", "area"] = "text"


class AnnotationOut(BaseModel):
    id: int
    page: int
    rects: list[list[float]]
    quote: str
    color: str
    user: AnnotationUser
    created_at: datetime
    comments: list[AnnotationCommentOut] = []
    kind: Literal["text", "area"] = "text"
    has_image: bool = False

    model_config = {"from_attributes": True}


class AnnotationCommentIn(BaseModel):
    content: str = Field(min_length=1)


class TagOut(BaseModel):
    name: str
    paper_count: int = 0


class TagsPut(BaseModel):
    tags: list[str]


class PaperLinks(BaseModel):
    references: list["PaperOut"] = []
    cited_by: list["PaperOut"] = []
    external_reference_count: int = 0


class YearCount(BaseModel):
    year: int
    count: int


class NameCount(BaseModel):
    name: str
    count: int


class ReadingBreakdown(BaseModel):
    unread: int = 0
    reading: int = 0
    read: int = 0


class LibraryStats(BaseModel):
    paper_count: int
    papers_by_year: list[YearCount] = []
    top_venues: list[NameCount] = []
    top_authors: list[NameCount] = []
    reading: ReadingBreakdown = ReadingBreakdown()


class ZoteroImportRequest(BaseModel):
    zotero_dir: str = Field(min_length=1)
    # Also bring in items without a PDF (books, web pages…) as metadata-only.
    include_fileless: bool = True


class SyncIn(BaseModel):
    zotero_dir: str = Field(min_length=1)
    interval_minutes: int = Field(default=60, ge=5, le=24 * 60)


class SyncOut(SyncIn):
    id: int
    last_synced_at: datetime | None = None
    last_report: str = ""

    model_config = {"from_attributes": True}


class ZoteroImportReport(BaseModel):
    imported: int
    duplicates: int
    no_pdf: int
    missing_files: int
    notes_imported: int
    collections_created: int


class NoticeOut(BaseModel):
    """A Retraction Watch notice about a paper (from the local copy)."""

    nature: str
    date: str | None = None
    reasons: list[str] = []
    url: str | None = None


class ScholarlyOut(BaseModel):
    """Cached open data about one work, and where it sits on the caller's
    shelf. ``pending`` names the sources a refresh would ask."""

    doi: str | None = None
    arxiv_id: str | None = None
    cited_by_count: int | None = None
    fwci: float | None = None
    percentile: float | None = None
    top_1_percent: bool = False
    top_10_percent: bool = False
    is_retracted: bool = False
    oa_url: str | None = None
    topic: str | None = None
    field: str | None = None
    tldr: str | None = None
    influential_citations: int | None = None
    fetched_at: datetime | None = None
    pending: list[str] = []
    paper_id: int | None = None
    cited_by_yours: int = 0


class ScholarlyRefresh(BaseModel):
    doi: str | None = Field(None, max_length=255)
    arxiv_id: str | None = Field(None, max_length=64)


class PaperOut(BaseModel):
    id: int
    library_id: int
    title: str
    authors: list[str]
    year: int | None
    venue: str | None
    doi: str | None
    arxiv_id: str | None
    abstract: str | None
    file_path: str
    file_size: int
    metadata_source: str
    added_at: datetime
    retracted: bool = False
    retraction_source_url: str | None = None
    retraction_checked_at: datetime | None = None
    retraction_source: str | None = None
    notices: list[NoticeOut] = []
    cited_by_count: int | None = None
    cited_by_checked_at: datetime | None = None
    item_type: str = "article"
    details: dict[str, str] = {}

    model_config = {"from_attributes": True}


class PaperListItem(PaperOut):
    """Paper plus the requesting user's own reading state, note flag, tags,
    and (for full-text hits) a matching snippet. In a project listing, a
    paper from a library the caller can't read has ``openable`` false and
    no ``library_id``, file path or tags."""

    library_id: int | None
    openable: bool = True
    reading_status: ReadingStatus = ReadingStatus.unread
    reading_page: int = 0
    has_note: bool = False
    tags: list[str] = []
    snippet: str | None = None


class ContinueReadingItem(BaseModel):
    paper: PaperOut
    library_name: str
    page: int
    updated_at: datetime


class ActivityEvent(BaseModel):
    type: str  # "added" | "reading" | "read" | "highlighted" | "commented"
    paper_id: int
    paper_title: str
    user_name: str | None = None
    at: datetime


class NoteIn(BaseModel):
    content_md: str


class NoteOut(NoteIn):
    updated_at: datetime

    model_config = {"from_attributes": True}


class AuthStatus(BaseModel):
    setup_required: bool
    server_name: str = "ResearchShelf"
    registration_open: bool = False
    sso_enabled: bool = False
    sso_label: str = ""


class Prefs(BaseModel):
    theme: Literal["auto", "light", "dark"] = "auto"
    accent: Literal["indigo", "teal", "crimson", "forest", "violet"] = "indigo"
    density: Literal["comfortable", "compact"] = "comfortable"
    default_library_view: Literal["list", "graph"] = "list"
    # Reader
    reader_zoom: Literal["fit_width", "fit_page", "100", "125", "150"] = "fit_width"
    reader_reopen_last_page: bool = True
    reader_citation_markers: bool = True
    reader_highlight_color: Literal["yellow", "green", "blue", "pink"] = "yellow"
    reader_show_others_highlights: bool = True
    # The reflowable text view
    reader_text_size: int = Field(default=18, ge=12, le=32)
    reader_text_font: Literal["serif", "sans", "readable"] = "serif"
    reader_text_spacing: Literal["normal", "wide"] = "normal"
    reader_text_tint: Literal["none", "sepia", "blue", "green"] = "none"
    # Papers to finish a week; 0 = no goal (nothing shown).
    reading_goal_per_week: int = Field(default=0, ge=0, le=50)
    # Manuscript editor
    editor_default_mode: Literal["rich", "latex"] = "rich"
    editor_font_size: Literal["small", "default", "large", "x-large"] = "default"
    editor_line_wrap: bool = True
    editor_autosave_seconds: float = Field(default=0.9, ge=0.3, le=5.0)
    # Citation suggestions beside the editor
    cite_panel_open: bool = True
    cite_auto_suggest: bool = True
    # Narration
    narration_speed: float = Field(default=1.0, ge=0.5, le=3.0)
    narration_skip_back_seconds: int = Field(default=15, ge=5, le=120)
    narration_skip_forward_seconds: int = Field(default=30, ge=5, le=120)
    # Find papers
    search_include_external: bool = True
    # Library paper lists
    library_sort: Literal[
        "added_desc", "added_asc", "title", "author", "year_desc", "year_asc"
    ] = "added_desc"
    library_default_filter: Literal["all", "unread", "reading", "read"] = "all"
    # Notifications: kinds this member never wants, in-app or delivered
    muted_notifications: list[
        Literal[
            "inbox", "reply", "membership", "integrity", "notebook", "manuscript", "alerts",
            "team",
        ]
    ] = []


# Generated from the settings registry, so the API can't drift from it:
# writes are validated per field, reads are plain strings.
ServerSettingsModel = ServerSettingsIn


class ResolveRequest(BaseModel):
    query: str = Field(min_length=3)
    allow_fileless: bool = False  # keep the entry even when no OA PDF exists


class PaperAudioOut(BaseModel):
    paper_id: int
    provider: str
    voice: str
    file_size: int
    text_chars: int
    generated_at: datetime
    media_type: str = "audio/mpeg"

    model_config = {"from_attributes": True}


class ClipIn(BaseModel):
    """A web page sent by the browser button."""

    url: str = Field(min_length=8, max_length=2000, pattern=r"^https?://")
    title: str = Field(default="", max_length=500)
    authors: list[str] = Field(default=[], max_length=50)
    year: int | None = Field(default=None, ge=1000, le=3000)
    site: str = Field(default="", max_length=300)
    description: str = Field(default="", max_length=5000)
    selection: str = Field(default="", max_length=20000)
    text: str = Field(default="", max_length=2_000_000)
    tags: list[str] = Field(default=[], max_length=30)


class PaperCreate(BaseModel):
    """A metadata-only entry — no PDF yet; attach one later."""

    title: str = Field(min_length=1)
    authors: list[str] = []
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    abstract: str | None = None
    tags: list[str] = []
    item_type: str = "article"
    details: dict[str, str] = {}


class SearchResult(BaseModel):
    """A paper found by external search (arXiv/OpenAlex), ready to add."""

    title: str
    authors: list[str] = []
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    abstract: str | None = None
    url: str | None = None
    source: str
    retracted: bool = False


class MineHit(BaseModel):
    """One match from the user's own shelf — a paper, note, highlight,
    project, or manuscript — with the SPA route that opens it."""

    kind: str
    id: int
    title: str
    subtitle: str = ""
    snippet: str = ""
    path: str
    retracted: bool = False


class ServerInfo(BaseModel):
    version: str
    data_dir: str
    database_bytes: int
    users: int
    libraries: int
    papers: int
    annotations: int
    platform: str
    # Crossref enrichment as set by RESEARCHSHELF_CROSSREF, which applies
    # while the admin hasn't overridden it.
    crossref_env_enabled: bool = True


class SetupItem(BaseModel):
    key: str
    title: str
    ready: bool
    summary: str
    action: str | None = None
    link: str | None = None
    link_text: str | None = None
    # Where the Settings page fixes it: a page id (a settings-registry
    # section, or "api-keys") and, optionally, the setting to jump to.
    section: str | None = None
    setting: str | None = None


class SetupStatus(BaseModel):
    items: list[SetupItem]


class UserPatch(BaseModel):
    is_admin: bool | None = None
    password: str | None = Field(default=None, min_length=8)


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ApiKeyOut(BaseModel):
    id: int
    name: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ApiKeyCreated(ApiKeyOut):
    token: str


class ReferenceIn(BaseModel):
    doi: str | None = None
    arxiv_id: str | None = None
    title: str = ""
    year: int | None = None

    model_config = {"from_attributes": True}


class ReferencesPutResult(BaseModel):
    stored: int


class CitationRefreshReport(BaseModel):
    papers_updated: int
    references_added: int
    failed: int


class GraphNode(BaseModel):
    id: int
    title: str
    year: int | None
    reading_status: str
    has_references: bool
    retracted: bool = False
    cited_by_count: int | None = None


class GraphEdge(BaseModel):
    source: int
    target: int


class GraphOut(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class GapCitingPaper(BaseModel):
    id: int
    title: str


class CitationGapOut(BaseModel):
    """A work the project's papers cite that no accessible library holds.
    Reference rows carry no author list, so the record is what the
    bibliographies gave us plus who cited it."""

    key: str
    title: str
    year: int | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    citing_count: int
    citing_papers: list[GapCitingPaper]


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1)
    description_md: str = ""
    keywords: str = ""


class ProjectPatch(BaseModel):
    name: str | None = None
    description_md: str | None = None
    keywords: str | None = None


class ProjectOut(BaseModel):
    id: int
    name: str
    description_md: str
    keywords: str
    created_at: datetime
    last_refreshed_at: datetime | None
    paper_count: int = 0
    pending_count: int = 0
    my_role: Role | None = None
    shared: bool = False
    # Discovery as this server runs it: whether refreshing does anything, and
    # how old the last refresh may be before opening the project refreshes.
    discovery_enabled: bool = True
    discovery_stale_seconds: int = 6 * 60 * 60

    model_config = {"from_attributes": True}


class SuggestionIn(BaseModel):
    title: str = Field(min_length=1)
    authors: list[str] = []
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    abstract: str | None = None
    url: str | None = None
    source: str = "agent"
    reason: str = ""


class SuggestionOut(SuggestionIn):
    id: int
    status: SuggestionStatus
    paper_id: int | None
    created_at: datetime
    retracted: bool = False

    model_config = {"from_attributes": True}


class SuggestionBatchResult(BaseModel):
    added: int
    duplicates: int


class SuggestionStatusIn(BaseModel):
    status: SuggestionStatus
    # Where an accepted paper that isn't in any of the caller's libraries yet
    # gets added. Without it, accepting only links papers already on a shelf.
    library_id: int | None = None


class SuggestionBulkIn(BaseModel):
    suggestion_ids: list[int] = Field(min_length=1, max_length=1000)
    status: SuggestionStatus
    library_id: int | None = None


class SuggestionBulkResult(BaseModel):
    """`linked`: already on one of the caller's shelves; `added`: new entries
    in `library_name`; `not_filed`: accepted with nowhere to add them."""

    count: int
    linked: int = 0
    added: int = 0
    not_filed: int = 0
    library_name: str | None = None
    pdf_job: JobOut | None = None


class SuggestionDecision(SuggestionOut):
    """An accepted suggestion: whether it was linked from a library or newly
    added to one, and the job fetching its open-access PDF, if any."""

    outcome: Literal["linked", "added", "none"] = "none"
    library_id: int | None = None
    library_name: str | None = None
    pdf_job: JobOut | None = None


class PaperPatch(BaseModel):
    title: str | None = None
    authors: list[str] | None = None
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    abstract: str | None = None
    item_type: str | None = None
    # Merged into the stored fields; an empty value removes that field.
    details: dict[str, str | None] | None = None


class PaperBulkIn(BaseModel):
    """One action applied to many papers at once. All papers must allow it,
    or nothing changes."""

    paper_ids: list[int] = Field(min_length=1, max_length=2000)
    action: Literal[
        "delete",
        "set_status",
        "add_tags",
        "remove_tags",
        "add_to_collection",
        "remove_from_collection",
        "add_to_project",
        "remove_from_project",
    ]
    status: ReadingStatus | None = None
    tags: list[str] = []
    collection_id: int | None = None
    project_id: int | None = None


class PaperBulkResult(BaseModel):
    action: str
    count: int


class ReadingStateIn(BaseModel):
    status: ReadingStatus
    page: int = Field(default=0, ge=0)


class ReadingStateOut(ReadingStateIn):
    updated_at: datetime

    model_config = {"from_attributes": True}


class WatchIn(BaseModel):
    enabled: bool = True
    interval_minutes: int = Field(default=15, ge=1, le=24 * 60)


class WatchOut(WatchIn):
    id: int
    last_scanned_at: datetime | None = None
    last_report: str = ""

    model_config = {"from_attributes": True}


class PaperOcrOut(BaseModel):
    paper_id: int
    char_count: int
    created_at: datetime

    model_config = {"from_attributes": True}


class ShareCreate(BaseModel):
    scope: ShareScope
    target_id: int
    label: str = Field(default="", max_length=255)
    allow_downloads: bool = False
    # None uses the server's default expiry; 0 never expires.
    expires_in_days: int | None = Field(default=None, ge=0, le=3650)


class ShareOut(BaseModel):
    id: int
    scope: ShareScope
    target_id: int
    label: str
    allow_downloads: bool
    created_at: datetime
    expires_at: datetime | None
    last_viewed_at: datetime | None
    view_count: int
    paper_count: int = 0

    model_config = {"from_attributes": True}


class OcrStatusOut(BaseModel):
    has_text: bool
    ocr: PaperOcrOut | None = None
    available: bool
    reason: str = ""


class LibraryOcrReport(BaseModel):
    processed: int
    skipped: int
    errors: list[str] = []


class PublishedUpdateOut(BaseModel):
    """A detected peer-reviewed version of an arXiv preprint, waiting on the
    user's decision — never applied without it."""

    doi: str
    venue: str | None = None
    year: int | None = None
    source: str
    status: SuggestionStatus
    checked_at: datetime

    model_config = {"from_attributes": True}


class ShareCreated(ShareOut):
    """The plaintext token and its path, returned only at creation."""

    token: str
    path: str


class PublicPaperOut(BaseModel):
    """Bibliographic metadata only — no file paths, hashes, library ids,
    tags, notes, highlights, or reading state ever cross a share."""

    id: int
    title: str
    authors: list[str]
    year: int | None
    venue: str | None
    doi: str | None
    arxiv_id: str | None
    abstract: str | None
    has_file: bool


class PublicShareOut(BaseModel):
    title: str
    kind: ShareScope
    label: str
    allow_downloads: bool
    paper_count: int
    papers: list[PublicPaperOut]


class AuditedPaper(BaseModel):
    """A cited (or pointedly uncited) paper, with enough to render a row."""

    paper_id: int
    library_id: int
    title: str
    authors: list[str]
    year: int | None
    citekey: str


class RetractedCitation(AuditedPaper):
    source: str
    source_url: str | None
    checked_at: datetime


class SupersededCitation(AuditedPaper):
    published_doi: str
    published_venue: str | None
    published_year: int | None


class ManuscriptAudit(BaseModel):
    """What a draft cites and what is wrong with it, before submission."""

    manuscript_id: int
    cited_count: int
    cites_everything: bool
    unresolved: list[str]
    retracted: list[RetractedCitation]
    superseded: list[SupersededCitation]
    uncited_project_papers: list[AuditedPaper]


class EvidenceHit(BaseModel):
    """One of the caller's own highlights or notes, with everything a
    sentence needs: the passage, the paper, the page, and the citekey the
    generated bibliography gives that paper."""

    kind: str
    paper_id: int
    title: str
    authors: list[str] = []
    year: int | None = None
    citekey: str
    page: int | None = None
    passage: str
    annotation_id: int | None = None  # set for highlights


class ReadingOrderItem(BaseModel):
    """One project paper in a reading order, with why it sits where it does.
    Papers from libraries the caller can't read are listed without
    ``library_id`` or file details, as in the project paper list."""

    id: int
    title: str
    authors: list[str] = []
    year: int | None = None
    venue: str | None = None
    openable: bool = True
    library_id: int | None = None
    has_file: bool = False
    reading_status: str
    reading_page: int = 0
    cited_by: int
    builds_on: list[int] = []
    has_references: bool
    retracted: bool = False
    reason: str


class ReadingOrderOut(BaseModel):
    """Where to start in a project. ``basis`` is "citations" when the queue
    follows in-project citation links and "year" when none are stored yet;
    ``suggest_fetch`` means fetching citations would improve the order."""

    basis: str
    paper_count: int
    papers_with_references: int
    link_count: int
    suggest_fetch: bool
    note: str | None = None
    continue_reading: list[ReadingOrderItem]
    queue: list[ReadingOrderItem]
    read: list[ReadingOrderItem]


class ClaimIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


class ClaimEvidenceIn(BaseModel):
    """Link a highlight or a whole paper — exactly one of the two ids."""

    annotation_id: int | None = None
    paper_id: int | None = None
    stance: Literal["supports", "contradicts"]
    note: str = Field(default="", max_length=500)


class ClaimEvidencePatch(BaseModel):
    stance: Literal["supports", "contradicts"] | None = None
    note: str | None = Field(default=None, max_length=500)


class ClaimEvidenceOut(BaseModel):
    """One evidence link. When the caller cannot read the library the
    evidence lives in, the link and its stance still show, but the quote,
    page and file details do not (`openable` false), and the paper's
    bibliographic details only if the paper is in the project anyway."""

    id: int
    kind: str  # "highlight" or "paper"
    stance: Literal["supports", "contradicts"]
    note: str = ""
    annotation_id: int | None = None
    paper_id: int | None = None
    library_id: int | None = None
    title: str = ""
    authors: list[str] = []
    year: int | None = None
    page: int | None = None
    quote: str = ""
    color: str = ""
    openable: bool = True
    added_by: str = ""
    created_at: datetime


class ClaimOut(BaseModel):
    id: int
    project_id: int
    text: str
    created_by: int
    author: str = ""
    created_at: datetime
    updated_at: datetime
    evidence: list[ClaimEvidenceOut] = []




class BibliographyEntryKey(BaseModel):
    """What the reader needs to decide which in-text markers are clickable."""

    number: int | None = None
    first_author: str = ""
    year: int | None = None


class BibliographyOut(BaseModel):
    """A paper's parsed bibliography. `status` is "ready" once parsed (with
    `style` "numbered", "author_year", or "none" when no reference section
    was recognized), or "missing" when it has not been parsed yet."""

    status: Literal["ready", "missing"]
    style: str = "none"
    entries: list[BibliographyEntryKey] = []


class CitationTarget(BaseModel):
    """One work an in-text citation points at. `status` is "library" (the
    caller already holds it: `paper_id`), "external" (identified by DOI or
    arXiv id, addable through the resolver), or "unresolved" (only the raw
    bibliography entry `text` is known)."""

    number: int | None = None
    text: str
    status: Literal["library", "external", "unresolved"]
    title: str | None = None
    authors: list[str] = []
    year: int | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    paper_id: int | None = None
    library_id: int | None = None
    library_name: str | None = None
    has_file: bool = False


class RelatedWorkRequest(BaseModel):
    """Papers to ground the draft in (default: those the manuscript cites)
    and an optional steer from the writer."""

    paper_ids: list[int] | None = None
    instruction: str = Field(default="", max_length=500)


class DraftCandidate(BaseModel):
    paper_id: int
    citekey: str
    title: str
    authors: list[str] = []
    year: int | None = None
    cited: bool
    has_abstract: bool


class DraftingStatus(BaseModel):
    """Whether drafting is available to this writer, where the context goes,
    and which papers the draft can be grounded in."""

    ready: bool
    reason: str = ""
    provider: str = ""
    model: str = ""
    endpoint_host: str = ""
    remote: bool = False
    mode: str
    papers: list[DraftCandidate] = []
    # What a draft's prompt may carry from the writer's own reading.
    includes_notes: bool = True
    includes_highlights: bool = True


class ProfilePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    email: EmailStr | None = None
    # Required when the email changes.
    current_password: str | None = None


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8)


class PasswordChanged(BaseModel):
    other_sessions_ended: int
    detail: str


class SessionOut(BaseModel):
    id: int
    current: bool
    client: str
    user_agent: str
    created_at: datetime | None
    last_used_at: datetime | None
    expires_at: datetime


class SessionsEnded(BaseModel):
    ended: int


class ExternalServiceOut(BaseModel):
    """One outbound integration: where it goes, why, what it sends, which
    settings control it, and whether it would make calls right now."""

    id: str
    name: str
    hosts: list[str]
    used_for: str
    sends: str
    settings: list[str]
    # The on/off settings that must all be on for it to run; empty when it
    # runs whenever it is configured (a key, URL or provider is set).
    switches: list[str] = []
    enabled: bool
    configured: bool
    remote: bool | None = None
    # Live usage, for services metered per day (OpenAlex).
    note: str | None = None


class AdminShareCreator(BaseModel):
    id: int
    name: str
    email: str


class AdminShareOut(BaseModel):
    """A public share link as the server admin sees it. The token is never
    recoverable; status is "active", "expired", "orphaned" (its creator no
    longer owns the target) or "disabled" (sharing is off server-wide)."""

    id: int
    scope: ShareScope
    target_id: int
    target_name: str | None
    label: str
    created_by: AdminShareCreator | None
    created_at: datetime
    expires_at: datetime | None
    allow_downloads: bool
    view_count: int
    last_viewed_at: datetime | None
    status: str


class AutomationRun(BaseModel):
    library_id: int
    library_name: str
    enabled: bool
    interval_minutes: int
    created_by: str | None
    last_run_at: datetime | None
    next_run_at: datetime | None
    last_report: dict | None
    last_error: str | None
    zotero_dir: str | None = None


class AutomationOut(BaseModel):
    """Everything the server runs on its own: watched folders and Zotero
    syncs across every library, and how often the scheduler checks them."""

    watch_poll_seconds: int
    sync_poll_seconds: int
    watches: list[AutomationRun]
    syncs: list[AutomationRun]


class NotificationOut(BaseModel):
    id: int
    kind: str
    title: str
    body: str
    link: str
    count: int
    created_at: datetime
    read_at: datetime | None

    model_config = {"from_attributes": True}


class NotificationList(BaseModel):
    unread: int
    items: list[NotificationOut]


class UnreadCount(BaseModel):
    unread: int


class NotificationsRead(BaseModel):
    """Mark the given notifications read, or every one with ``all``."""

    ids: list[int] = []
    all: bool = False


class ChannelIn(BaseModel):
    kind: Literal["email", "ntfy", "webhook", "browser"]
    target: str = Field(default="", max_length=500)
    secret: str = Field(default="", max_length=500)
    cadence: Literal["instant", "daily", "weekly"] = "instant"
    # Browser channels: the PushSubscription's keys (base64url).
    p256dh: str = Field(default="", max_length=200)
    auth: str = Field(default="", max_length=100)


class ChannelPatch(BaseModel):
    target: str | None = Field(default=None, max_length=500)
    secret: str | None = Field(default=None, max_length=500)
    cadence: Literal["instant", "daily", "weekly"] | None = None
    enabled: bool | None = None


class ChannelOut(BaseModel):
    id: int
    kind: str
    target: str
    has_secret: bool
    cadence: str
    enabled: bool
    created_at: datetime
    last_sent_at: datetime | None
    last_error: str
    label: str = ""


class NotificationKind(BaseModel):
    id: str
    label: str


class ChannelsOverview(BaseModel):
    """A member's channels and what this server lets them add."""

    channels: list[ChannelOut]
    kinds: list[NotificationKind]
    email_available: bool
    email_address: str
    push_allowed: bool
    links_included: bool
    browser_allowed: bool = False
    browser_key: str = ""


class ZoteroUploadOut(BaseModel):
    upload_id: str


class ZoteroUploadBatch(BaseModel):
    received: int


class ReadingWeek(BaseModel):
    week_start: str
    read: int


class ReadingGoalOut(BaseModel):
    goal: int
    read_this_week: int
    weeks: list[ReadingWeek]


class ExportRequest(BaseModel):
    include_pdfs: bool = False
    # Also write vault/: Markdown notes for Obsidian or Logseq.
    vault: bool = False


class ExportInfo(BaseModel):
    """The member's latest personal export, if one is waiting."""

    ready: bool
    created_at: datetime | None = None
    bytes: int = 0


class BackupOut(BaseModel):
    name: str
    bytes: int
    created_at: datetime


class BackupList(BaseModel):
    folder: str
    interval_hours: int
    keep: int
    backups: list[BackupOut]


class BackupRequest(BaseModel):
    include_files: bool | None = None


class ItemFieldOut(BaseModel):
    key: str
    label: str
    placeholder: str


class ItemTypeOut(BaseModel):
    id: str
    label: str
    venue_label: str
    fields: list[ItemFieldOut]


NotebookKind = Literal["note", "reading", "experiment", "meeting", "idea"]


class NotebookEntryIn(BaseModel):
    title: str = Field(default="", max_length=300)
    body_md: str = Field(default="", max_length=500_000)
    kind: NotebookKind = "note"
    entry_date: date | None = None
    project_id: int | None = None


class NotebookEntryPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    body_md: str | None = Field(default=None, max_length=500_000)
    kind: NotebookKind | None = None
    entry_date: date | None = None
    # Move into a project (or 0 to make it private again).
    project_id: int | None = None


class NotebookPaperRef(BaseModel):
    id: int
    title: str


class NotebookEntryOut(BaseModel):
    id: int
    kind: str
    title: str
    body_md: str
    entry_date: str
    project_id: int | None
    project_name: str | None = None
    author_id: int
    author_name: str
    can_edit: bool
    papers: list[NotebookPaperRef] = []
    created_at: datetime
    updated_at: datetime


ScreeningStage = Literal["ta", "ft"]
ScreeningChoice = Literal["include", "exclude", "maybe"]


class DomainColumnOut(BaseModel):
    name: str
    kind: str
    options: list[str]


class DomainOut(BaseModel):
    id: str
    label: str
    sources: list[str]
    columns: list[DomainColumnOut]
    citation_style: str
    review_first: bool
    exclusion_reasons: list[str]


class ProjectDomainIn(BaseModel):
    domain: str


class ProtocolIn(BaseModel):
    enabled: bool | None = None
    question: str | None = Field(default=None, max_length=5000)
    population: str | None = Field(default=None, max_length=5000)
    intervention: str | None = Field(default=None, max_length=5000)
    comparison: str | None = Field(default=None, max_length=5000)
    outcome: str | None = Field(default=None, max_length=5000)
    inclusion_md: str | None = Field(default=None, max_length=50_000)
    exclusion_md: str | None = Field(default=None, max_length=50_000)
    exclusion_reasons: list[str] | None = Field(default=None, max_length=50)
    dual_screening: bool | None = None
    records_other_sources: int | None = Field(default=None, ge=0, le=10_000_000)
    duplicates_removed: int | None = Field(default=None, ge=0, le=10_000_000)


class ProtocolOut(BaseModel):
    enabled: bool
    question: str
    population: str
    intervention: str
    comparison: str
    outcome: str
    inclusion_md: str
    exclusion_md: str
    exclusion_reasons: list[str]
    dual_screening: bool
    records_other_sources: int
    duplicates_removed: int
    exists: bool


class ReviewOverview(BaseModel):
    domain: DomainOut
    protocol: ProtocolOut
    my_role: str
    can_screen: bool


class ScreeningVoteIn(BaseModel):
    stage: ScreeningStage
    decision: ScreeningChoice | None  # None withdraws my decision
    reason: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=5000)


class ScreeningResolveIn(BaseModel):
    stage: ScreeningStage
    decision: ScreeningChoice | None  # None reopens the paper
    reason: str = Field(default="", max_length=200)


class ScreeningVoteOut(BaseModel):
    user_id: int
    user_name: str
    decision: str
    reason: str
    note: str


class ScreeningMine(BaseModel):
    decision: str
    reason: str
    note: str


class ScreeningRecord(BaseModel):
    paper_id: int
    title: str
    authors: list[str]
    year: int | None
    venue: str | None
    doi: str | None
    abstract: str | None
    has_pdf: bool
    retracted: bool = False
    status: str
    final: str | None
    final_reason: str
    resolved: bool
    vote_count: int
    mine: ScreeningMine | None
    votes: list[ScreeningVoteOut]


class Agreement(BaseModel):
    pairs: int
    percent_agreement: float | None
    kappa: float | None


class ScreeningList(BaseModel):
    stage: str
    dual: bool
    records: list[ScreeningRecord]
    agreement: Agreement


class ReasonCount(BaseModel):
    reason: str
    count: int


class PrismaOut(BaseModel):
    identified: int
    from_other_sources: int
    duplicates_removed: int
    screened: int
    screen_excluded: int
    screen_pending: int
    fulltext_assessed: int
    fulltext_excluded: int
    fulltext_pending: int
    fulltext_exclusion_reasons: list[ReasonCount]
    included: int
    conflicts: dict[str, int]
    sources: list[dict] = []
    pending_duplicates: int = 0
    dedupe_method: str = ""


MatrixKind = Literal["text", "number", "choice", "yesno"]


class MatrixColumnIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: MatrixKind = "text"
    options: list[str] = Field(default=[], max_length=50)


class MatrixColumnPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: MatrixKind | None = None
    options: list[str] | None = Field(default=None, max_length=50)
    position: int | None = None


class MatrixColumnOut(BaseModel):
    id: int
    name: str
    kind: str
    options: list[str]
    position: int


class MatrixCellIn(BaseModel):
    paper_id: int
    column_id: int
    value: str = Field(default="", max_length=20_000)


class MatrixRow(BaseModel):
    paper_id: int
    title: str
    authors: list[str]
    year: int | None
    included: bool | None
    cells: dict[str, str]


class MatrixOut(BaseModel):
    columns: list[MatrixColumnOut]
    rows: list[MatrixRow]


class SemanticStatus(BaseModel):
    """What semantic search and asking can do on this server for the caller."""

    search_ready: bool
    search_reason: str
    ask_ready: bool
    ask_reason: str
    remote: bool
    endpoint_host: str
    model: str
    indexed: int
    total: int


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)


class SemanticHit(BaseModel):
    paper_id: int
    title: str
    authors: list[str]
    year: int | None
    venue: str | None
    library_id: int
    score: float
    passage: str = ""


class CitationStyleOut(BaseModel):
    key: str
    label: str
    numeric: bool
    example: str
    open: str
    close: str
    separator: str


class ManuscriptCitations(BaseModel):
    """In-text labels in the manuscript's citation style. Numeric styles
    number keys in order of first citation, which the editor recomputes as
    the text changes; ``labels`` then holds the saved text's numbering."""

    style: str
    numeric: bool
    open: str
    close: str
    separator: str
    labels: dict[str, str]


class StyleIn(BaseModel):
    style: str


class VersionOut(BaseModel):
    id: int
    kind: str
    label: str
    author_name: str
    created_at: datetime
    updated_at: datetime
    words: int
    submitted_to: str = ""


class VersionDetail(VersionOut):
    content: str


class VersionCreate(BaseModel):
    label: str = Field(min_length=1, max_length=200)


class VersionPatch(BaseModel):
    label: str = Field(max_length=200)


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=20000)
    quote: str = Field(default="", max_length=2000)
    parent_id: int | None = None


class CommentPatch(BaseModel):
    body: str | None = Field(default=None, min_length=1, max_length=20000)
    resolved: bool | None = None


class CommentOut(BaseModel):
    id: int
    parent_id: int | None
    author_id: int
    author_name: str
    quote: str
    body: str
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    resolved_by_name: str = ""
    can_edit: bool
    can_resolve: bool
    replies: list["CommentOut"] = []


SubmissionStatus = Literal[
    "planned", "submitted", "under_review", "revision", "resubmitted", "accepted",
    "rejected", "withdrawn", "published",
]


class SubmissionIn(BaseModel):
    venue: str = Field(min_length=1, max_length=300)
    status: SubmissionStatus = "planned"
    submitted_on: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    reference: str = Field(default="", max_length=200)
    url: str = Field(default="", max_length=1000)
    notes: str = Field(default="", max_length=20000)


class SubmissionPatch(BaseModel):
    venue: str | None = Field(default=None, min_length=1, max_length=300)
    status: SubmissionStatus | None = None
    status_on: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    status_note: str = Field(default="", max_length=2000)
    submitted_on: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    decision_on: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    reference: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=20000)


class SubmissionEventOut(BaseModel):
    status: str
    on: str
    note: str
    user_name: str


class ReviewerPointIn(BaseModel):
    comment: str = Field(min_length=1, max_length=50000)
    reviewer: str = Field(default="Reviewer 1", min_length=1, max_length=100)
    round: int = Field(default=1, ge=1, le=20)
    split: bool = False


class ReviewerPointPatch(BaseModel):
    comment: str | None = Field(default=None, min_length=1, max_length=50000)
    response: str | None = Field(default=None, max_length=50000)
    status: Literal["open", "addressed", "declined"] | None = None
    reviewer: str | None = Field(default=None, min_length=1, max_length=100)
    round: int | None = Field(default=None, ge=1, le=20)
    position: int | None = None


class ReviewerPointOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    round: int
    reviewer: str
    position: int
    comment: str
    response: str
    status: str


class SubmissionOut(BaseModel):
    id: int
    venue: str
    status: str
    status_label: str
    submitted_on: str
    decision_on: str
    reference: str
    url: str
    notes: str
    version_id: int | None
    version_label: str
    created_at: datetime
    updated_at: datetime
    events: list[SubmissionEventOut]
    points: list[ReviewerPointOut]


class AuthorCandidate(BaseModel):
    openalex_id: str
    name: str
    orcid: str = ""
    institution: str = ""
    works_count: int = 0
    cited_by_count: int = 0
    topics: list[str] = []


class FollowIn(BaseModel):
    openalex_id: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z]\d+$")
    name: str = Field(min_length=1, max_length=300)
    orcid: str = Field(default="", max_length=40)
    institution: str = Field(default="", max_length=300)


class FollowOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    openalex_id: str
    name: str
    orcid: str
    institution: str
    created_at: datetime
    checked_at: datetime | None


class CitationWatchOut(BaseModel):
    id: int
    paper_id: int
    title: str
    found: bool
    checked_at: datetime | None


class AlertItemOut(BaseModel):
    id: int
    kind: str
    title: str
    authors: list[str]
    year: int | None
    venue: str
    doi: str | None
    arxiv_id: str | None
    url: str
    abstract: str
    reason: str
    published: str
    state: str
    added_paper_id: int | None
    found_at: datetime


class AlertItemPatch(BaseModel):
    state: Literal["new", "seen", "dismissed"]


class AlertAddIn(BaseModel):
    library_id: int


class AlertsStatus(BaseModel):
    enabled: bool
    recommendations: bool
    follows: int
    watches: int
    new: dict[str, int]
    checked_at: datetime | None


class SummaryStatus(BaseModel):
    summary: str | None
    model: str = ""
    created_at: datetime | None = None
    created_by_name: str = ""
    ready: bool
    reason: str = ""
    remote: bool = False
    endpoint_host: str = ""


class FlashcardIn(BaseModel):
    front: str = Field(min_length=1, max_length=2000)
    back: str = Field(default="", max_length=5000)
    paper_id: int | None = None


class FlashcardPatch(BaseModel):
    front: str | None = Field(default=None, min_length=1, max_length=2000)
    back: str | None = Field(default=None, max_length=5000)


class FlashcardOut(BaseModel):
    id: int
    paper_id: int | None
    paper_title: str
    annotation_id: int | None
    front: str
    back: str
    source: str
    due: str
    interval: int
    reps: int
    lapses: int
    created_at: datetime


class FlashcardReview(BaseModel):
    grade: Literal["again", "hard", "good", "easy"]


class FlashcardStats(BaseModel):
    due: int
    total: int
    learned: int
    reviewed_today: int


class GenerateCardsIn(BaseModel):
    count: int = Field(default=8, ge=1, le=30)


class AiConnectionOut(BaseModel):
    kind: str
    label: str
    model: str = ""
    key_hint: str = ""
    account_email: str = ""
    needs_sign_in: bool = False
    welcomed: bool = True
    manage_url: str = ""


class AiStatus(BaseModel):
    """What powers this member's AI features, and what they may connect."""

    ready: bool
    reason: str = ""
    provider_label: str = ""
    model: str = ""
    endpoint_host: str = ""
    remote: bool = False
    own: bool = False
    connections_allowed: bool = False
    chatgpt_allowed: bool = False
    connection: AiConnectionOut | None = None


class AiKeyIn(BaseModel):
    kind: Literal["anthropic", "openai"]
    api_key: str = Field(min_length=8, max_length=500)
    model: str = Field(default="", max_length=200)


class AiConnectionPatch(BaseModel):
    model: str | None = Field(default=None, max_length=200)
    welcomed: bool | None = None


class ChatgptStartOut(BaseModel):
    url: str
    redirect_uri: str


class ChatgptFinishIn(BaseModel):
    url: str = Field(min_length=10, max_length=8000)


class AiModelOut(BaseModel):
    slug: str
    name: str


class CitationContextIn(BaseModel):
    classify: bool = True


class MetaAnalysisIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    outcome: str = Field(default="", max_length=300)
    measure: Literal["md", "smd", "or", "rr", "generic"] = "smd"
    model: Literal["random", "fixed"] = "random"
    group1: str = Field(default="", max_length=80)
    group2: str = Field(default="", max_length=80)
    tau2_method: Literal["reml", "pm", "dl"] = "reml"
    hksj: bool = True
    pooling: Literal["iv", "mh", "peto"] = "iv"


class MetaAnalysisPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    outcome: str | None = Field(default=None, max_length=300)
    measure: Literal["md", "smd", "or", "rr", "generic"] | None = None
    model: Literal["random", "fixed"] | None = None
    group1: str | None = Field(default=None, max_length=80)
    group2: str | None = Field(default=None, max_length=80)
    tau2_method: Literal["reml", "pm", "dl"] | None = None
    hksj: bool | None = None
    pooling: Literal["iv", "mh", "peto"] | None = None


class GradeIn(BaseModel):
    start: Literal["high", "low"] = "high"
    ratings: dict[str, dict] = Field(default={}, max_length=20)
    importance: Literal["critical", "important", "not_important", ""] = ""
    comment: str = Field(default="", max_length=2000)


class ReviewSearchIn(BaseModel):
    kind: Literal["database", "register", "other"] = "database"
    source: str = Field(min_length=1, max_length=200)
    platform: str = Field(default="", max_length=200)
    query: str = Field(default="", max_length=20000)
    searched_on: str = Field(default="", max_length=20)
    limits: str = Field(default="", max_length=2000)
    records: int = Field(default=0, ge=0)
    notes: str = Field(default="", max_length=2000)


class ReviewSearchPatch(BaseModel):
    kind: Literal["database", "register", "other"] | None = None
    source: str | None = Field(default=None, min_length=1, max_length=200)
    platform: str | None = Field(default=None, max_length=200)
    query: str | None = Field(default=None, max_length=20000)
    searched_on: str | None = Field(default=None, max_length=20)
    limits: str | None = Field(default=None, max_length=2000)
    records: int | None = Field(default=None, ge=0)
    notes: str | None = Field(default=None, max_length=2000)


class DuplicateDecisionIn(BaseModel):
    decision: Literal["duplicate", "keep"]


class MetaStudyIn(BaseModel):
    label: str = Field(default="", max_length=120)
    inputs: dict[str, str | float | int | None] = Field(default={}, max_length=20)


class RobAssessmentIn(BaseModel):
    tool: str = "rob2"
    judgments: dict[str, str] = {}
    notes: dict[str, str] = {}
    overall: str | None = None


class RobConsensusIn(BaseModel):
    tool: str = "rob2"
    judgments: dict[str, str] = {}
    overall: str | None = None


class ExplainIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    mode: Literal["explain", "define", "simplify", "translate"] = "explain"
    page: int | None = None
    language: str = Field(default="", max_length=60)


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    notes: str = Field(default="", max_length=20000)
    status: Literal["todo", "doing", "done"] = "todo"
    assignee_id: int | None = None
    due: str = Field(default="", max_length=10)
    paper_id: int | None = None


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    notes: str | None = Field(default=None, max_length=20000)
    status: Literal["todo", "doing", "done"] | None = None
    assignee_id: int | None = None
    due: str | None = Field(default=None, max_length=10)
    paper_id: int | None = None
    position: int | None = None


class MilestoneIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    notes: str = Field(default="", max_length=20000)
    due: str = Field(default="", max_length=10)
    owner_id: int | None = None
    reviewer_id: int | None = None


class MilestonePatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    notes: str | None = Field(default=None, max_length=20000)
    due: str | None = Field(default=None, max_length=10)
    owner_id: int | None = None
    reviewer_id: int | None = None
    position: int | None = None


class MilestoneDecision(BaseModel):
    approve: bool
    feedback: str = Field(default="", max_length=20000)


class ReadingSessionIn(BaseModel):
    starts_at: datetime
    title: str = Field(default="", max_length=300)
    place: str = Field(default="", max_length=500)
    paper_id: int | None = None
    presenter_id: int | None = None
    agenda: str = Field(default="", max_length=20000)


class ReadingSessionPatch(BaseModel):
    starts_at: datetime | None = None
    title: str | None = Field(default=None, max_length=300)
    place: str | None = Field(default=None, max_length=500)
    paper_id: int | None = None
    presenter_id: int | None = None
    agenda: str | None = Field(default=None, max_length=20000)
    takeaways: str | None = Field(default=None, max_length=50000)


class RsvpIn(BaseModel):
    answer: Literal["going", "maybe", "no"]


class WikiPageIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body_md: str = Field(default="", max_length=200000)
    pinned: bool | None = None


_DATE = r"^(\d{4}-\d{2}-\d{2})?$"


class GrantIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    funder: str = Field(default="", max_length=200)
    programme: str = Field(default="", max_length=300)
    amount: float | None = Field(default=None, ge=0, le=1e12)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    status: Literal["idea", "drafting", "submitted", "awarded", "declined", "withdrawn"] = "idea"
    deadline: str = Field(default="", pattern=_DATE)
    decision_date: str = Field(default="", pattern=_DATE)
    lead_id: int | None = None
    link: str = Field(default="", max_length=1000)
    notes: str = Field(default="", max_length=20000)


class GrantPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    funder: str | None = Field(default=None, max_length=200)
    programme: str | None = Field(default=None, max_length=300)
    amount: float | None = Field(default=None, ge=0, le=1e12)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    status: Literal["idea", "drafting", "submitted", "awarded", "declined", "withdrawn"] | None = None
    deadline: str | None = Field(default=None, pattern=_DATE)
    decision_date: str | None = Field(default=None, pattern=_DATE)
    lead_id: int | None = None
    link: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=20000)


class OrcidIn(BaseModel):
    orcid: str = Field(min_length=1, max_length=100)
    library_id: int

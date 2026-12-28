"""Every admin-editable server setting, declared once.

Storage is a string key/value table (`models.ServerSetting`); this registry
is its schema. Everything else derives from it: `server_settings.DEFAULTS`,
the request and response models of ``/api/server-settings``, validation,
the typed accessors, the ``/api/server-settings/schema`` listing the
Settings page renders its forms from, and the admin's overview of outbound
services.

Wire format: values travel and are stored as strings. Booleans are ``"1"``
(on) and ``"0"`` (off); numbers are plain decimals in the setting's unit.
An empty string means "the default" — or, for a setting backed by an
environment variable, "follow the environment". A write may also send JSON
booleans and numbers; they are stored in the canonical string form.
"""

import ipaddress
import math
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, create_model, field_validator

TYPES = ("bool", "int", "float", "string", "enum", "secret", "url", "email", "text")

SECRET_MASK = "••••••••"


def mask_secret(value: str) -> str:
    """What the browser sees of a stored key: enough to recognize it."""
    if not value:
        return ""
    return SECRET_MASK + value[-4:] if len(value) > 8 else SECRET_MASK


def is_masked(value: str) -> bool:
    return isinstance(value, str) and value.startswith(SECRET_MASK)


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    description: str


@dataclass(frozen=True)
class Choice:
    value: str
    label: str


@dataclass(frozen=True)
class Setting:
    """One server setting.

    ``default`` is in wire format. ``depends_on`` names a setting that must
    be on (a bool) or non-empty (anything else) for this one to matter.
    ``env``/``env_attr`` mark a setting whose empty value follows an
    environment variable (read through ``config.Settings.<env_attr>``).
    ``inherits`` makes a never-saved setting take another setting's stored
    value, so a new switch splitting an old one upgrades without flipping.
    ``external`` means turning it on or filling it in sends data off the
    server; ``help`` says what goes where.
    """

    key: str
    type: str
    default: str
    section: str
    label: str
    help: str
    advanced: bool = False
    min: float | None = None
    max: float | None = None
    choices: tuple[Choice, ...] = ()
    unit: str | None = None
    external: bool = False
    depends_on: str | None = None
    restart_required: bool = False
    env: str | None = None
    env_attr: str | None = None
    inherits: str | None = None
    placeholder: str = ""
    pattern: str | None = None
    max_length: int | None = None
    link: str | None = None
    link_text: str | None = None

    @property
    def secret(self) -> bool:
        return self.type == "secret"


@dataclass(frozen=True)
class ExternalService:
    """An outbound integration. It is enabled when every key in
    ``switches`` is on, every key in ``requires`` is non-empty, and every
    ``match`` key holds the given value; ``configured`` covers ``requires``
    and ``match`` only. ``host_from`` names a URL setting whose host the
    service talks to."""

    id: str
    name: str
    hosts: tuple[str, ...]
    used_for: str
    sends: str
    settings: tuple[str, ...]
    switches: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    match: dict = field(default_factory=dict)
    host_from: str | None = None


SECTIONS: tuple[Section, ...] = (
    Section("general", "General", "The server's name, who may sign up, and sign-in sessions."),
    Section(
        "sso",
        "Single sign-on",
        "Signing in with your institution's identity provider over OpenID Connect: "
        "Keycloak, Authentik, Google Workspace, Microsoft Entra ID, Okta and others.",
    ),
    Section(
        "privacy",
        "External services & privacy",
        "Every switch here controls a call from this server to a service on the "
        "internet. Turn them all off and ResearchShelf works fully offline.",
    ),
    Section(
        "integrations",
        "Integrations",
        "Optional services you run or hold keys for: GROBID and publisher metadata APIs.",
    ),
    Section(
        "library",
        "Library & search",
        "Upload limits, the full-text index, and how a paper's own reference list is read.",
    ),
    Section(
        "ocr",
        "Scanned PDFs (OCR)",
        "Turning scanned PDFs into searchable text with Tesseract, on this server.",
    ),
    Section("listening", "Listening", "Narrating papers aloud with a text-to-speech provider."),
    Section(
        "writing",
        "AI & writing assistant",
        "The model behind every AI feature (explanations, summaries, questions, "
        "drafts), whether members may connect their own, what it may see, and the "
        "editor's citation suggestions and evidence search.",
    ),
    Section("latex", "Manuscripts", "How manuscripts compile to PDF and keep their history."),
    Section("sharing", "Sharing", "Public read-only links to libraries, collections and projects."),
    Section(
        "delivery",
        "Notification delivery",
        "How members hear about new papers, replies and integrity findings outside "
        "the app: email through your mail server, ntfy, or webhooks.",
    ),
    Section(
        "backups",
        "Backups",
        "Automatic snapshots of the database and manuscript files, kept on this "
        "server for restoring after a mistake or a corrupted disk.",
    ),
    Section(
        "jobs",
        "Jobs & automation",
        "Background work: watched folders and Zotero sync run on their own on a timer.",
    ),
)

_ON_OFF_HELP = "Off stops every call to it at once."

SETTINGS: tuple[Setting, ...] = (
    # ---------------- general ----------------
    Setting(
        "server_name", "string", "", "general", "Server name",
        "Shown on the sign-in page and in the browser tab. Leave empty for "
        "“ResearchShelf”.",
        placeholder="ResearchShelf", max_length=80,
    ),
    Setting(
        "registration_open", "bool", "0", "general", "Open registration",
        "Anyone who can reach this server may create an account (as a regular "
        "member, never an admin). Off means only admins create accounts.",
    ),
    Setting(
        "session_ttl_days", "int", "", "general", "Session length",
        "How long a sign-in lasts before the browser must sign in again. Applies "
        "to new sign-ins. Empty or 0 follows the RESEARCHSHELF_TOKEN_TTL_DAYS "
        "environment variable (30 days if unset). API keys never expire.",
        min=0, max=3650, unit="days",
        env="RESEARCHSHELF_TOKEN_TTL_DAYS", env_attr="token_ttl_days",
    ),
    Setting(
        "member_directory", "bool", "1", "general", "Members can pick any account",
        "When adding someone to a library or project, members choose from every "
        "account's name and email. Off: they see only people they already share "
        "a library or project with, and type anyone else's email. Admins always "
        "see everyone.",
    ),
    Setting(
        "mcp_http_enabled", "bool", "1", "general", "Agent tools at /mcp",
        "Serve ResearchShelf's tools for AI agents (the Model Context Protocol) "
        "at /mcp on this server, so Claude and other MCP clients connect with a "
        "URL and an API key. An agent can see and do only what the key's owner "
        "can. Off leaves the REST API and the command-line MCP server.",
        advanced=True,
    ),
    Setting(
        "auto_upgrade_enabled", "bool", "0", "general", "Install new versions by itself",
        "When a new version of ResearchShelf is out, install it and restart while "
        "nobody is using the server. The database is backed up first, and a "
        "version that doesn't start is undone. Off: you upgrade from Overview "
        "when it suits you.",
        depends_on="update_check_enabled",
    ),
    Setting(
        "public_url", "url", "", "general", "Server address",
        "The address members open ResearchShelf at, such as "
        "https://shelf.your-lab.edu. Used for links inside notification emails "
        "and pushes; empty sends them without links.",
        placeholder="https://shelf.your-lab.edu",
    ),
    Setting(
        "upload_max_mb", "int", "0", "general", "Maximum upload size",
        "Largest PDF or attachment a member may upload, in megabytes. 0 means no "
        "limit. Manuscript project files have their own limit under LaTeX.",
        min=0, max=10240, unit="MB",
    ),
    Setting(
        "job_history_size", "int", "200", "general", "Job history size",
        "How many finished background jobs (scans, imports, narrations, "
        "compiles) the server remembers for the job list. Running jobs are "
        "always kept; history is in memory and clears on restart.",
        min=10, max=5000, unit="jobs", advanced=True,
    ),
    # ---------------- privacy: external services ----------------
    Setting(
        "update_check_enabled", "bool", "1", "privacy", "Look for new versions",
        "Asks pypi.org once a day whether a newer ResearchShelf is out, and tells "
        "the admins. Nothing about this server or its papers is sent. A git "
        "checkout asks the repository it came from instead.",
        external=True,
    ),
    Setting(
        "crossref_enabled", "bool", "", "privacy", "Crossref metadata",
        "Completes titles, authors, venues and abstracts when papers are scanned, "
        "uploaded or added by DOI. Sends each paper's DOI to api.crossref.org. "
        "Empty follows the RESEARCHSHELF_CROSSREF environment variable (on "
        "unless set to 0).",
        external=True, env="RESEARCHSHELF_CROSSREF", env_attr="crossref_enabled",
    ),
    Setting(
        "crossref_timeout", "float", "", "privacy", "Crossref timeout",
        "How long to wait for Crossref, Unpaywall and publisher APIs before "
        "giving up on a lookup. Empty follows RESEARCHSHELF_CROSSREF_TIMEOUT "
        "(10 seconds if unset).",
        min=1, max=120, unit="seconds", depends_on="crossref_enabled",
        env="RESEARCHSHELF_CROSSREF_TIMEOUT", env_attr="crossref_timeout", advanced=True,
    ),
    Setting(
        "contact_email", "email", "", "privacy", "Contact email",
        "Sent with requests to Unpaywall and OpenAlex so they place this server in "
        "their faster “polite” pools and can reach you if something "
        "misbehaves. Never shown to members.",
        placeholder="librarian@your-lab.edu", external=True,
    ),
    Setting(
        "openalex_api_key", "secret", "", "privacy", "OpenAlex API key",
        "OpenAlex needs a free key for regular use and meters calls per key: a key "
        "gets $1 of usage a day, without one only a tenth of that. Discovery, Find "
        "papers, alerts, cited-by counts and paper metrics all use it. Sent to "
        "api.openalex.org with every OpenAlex call.",
        external=True, link="https://help.openalex.org/api-reference/authentication",
        link_text="Get a free key",
    ),
    Setting(
        "openalex_daily_budget_cents", "int", "100", "privacy", "OpenAlex daily budget",
        "The most this server spends on OpenAlex each day (UTC). Searches cost a "
        "tenth of a cent and list calls a hundredth; looking up one paper is free. "
        "Once it's spent, paid calls wait for midnight UTC.",
        min=1, max=100000, unit="cents", advanced=True,
    ),
    Setting(
        "semantic_scholar_api_key", "secret", "", "privacy", "Semantic Scholar API key",
        "Optional. Without a key, calls share Semantic Scholar's public pool, which "
        "is throttled when busy; a key gives this server its own allowance of one "
        "call a second. Sent to api.semanticscholar.org.",
        external=True, link="https://www.semanticscholar.org/product/api",
        link_text="Request a key",
    ),
    Setting(
        "discovery_enabled", "bool", "1", "privacy", "Project inbox discovery",
        "Projects look for new papers matching their keywords and subscribed "
        "feeds. Sends project keywords to the sources switched on below and "
        "fetches each feed URL a project adds. " + _ON_OFF_HELP,
        external=True,
    ),
    Setting(
        "external_search_enabled", "bool", "1", "privacy", "Find papers",
        "The “Find papers” search box queries the sources switched on "
        "below. Sends what a member types to them. Searching your own shelf "
        "never leaves the server.",
        external=True, inherits="discovery_enabled",
    ),
    Setting(
        "discovery_arxiv_enabled", "bool", "1", "privacy", "arXiv as a source",
        "Use arXiv (export.arxiv.org) for project discovery and Find papers. "
        "Sends keywords and search text to arXiv.",
        external=True,
    ),
    Setting(
        "discovery_openalex_enabled", "bool", "1", "privacy", "OpenAlex as a source",
        "Use OpenAlex (api.openalex.org) for project discovery and Find papers. "
        "Sends keywords, search text and the contact email to OpenAlex.",
        external=True,
    ),
    Setting(
        "discovery_pubmed_enabled", "bool", "1", "privacy", "PubMed as a source",
        "Search PubMed (eutils.ncbi.nlm.nih.gov) for projects whose domain is "
        "biomedical or psychology. Sends those projects' keywords and the "
        "contact email to the NCBI.",
        external=True, depends_on="discovery_enabled",
    ),
    Setting(
        "discovery_feeds_enabled", "bool", "1", "privacy", "RSS/Atom feeds",
        "Fetch the journal-alert and blog feeds projects subscribe to. Each fetch "
        "contacts the feed's own host; nothing about your projects is sent.",
        external=True, depends_on="discovery_enabled",
    ),
    Setting(
        "discovery_max_results", "int", "15", "privacy", "Results per discovery source",
        "How many recent papers each source returns per project refresh. More "
        "finds more but fills inboxes faster.",
        min=1, max=100, unit="papers", depends_on="discovery_enabled",
    ),
    Setting(
        "discovery_stale_hours", "int", "6", "privacy", "Refresh inbox after",
        "Opening a project refreshes its inbox when the last refresh is older "
        "than this, and so does the background check below. Longer means fewer "
        "calls to arXiv and OpenAlex.",
        min=1, max=720, unit="hours", depends_on="discovery_enabled",
    ),
    Setting(
        "discovery_scheduled", "bool", "1", "privacy", "Refresh inboxes in the background",
        "Check every project's keywords and feeds on the schedule above, even when "
        "nobody opens the project, so new papers are waiting (and can be announced) "
        "when members come back. Sends the same keywords to the same sources as "
        "opening a project does.",
        external=True, depends_on="discovery_enabled",
    ),
    Setting(
        "search_max_results", "int", "12", "privacy", "Find papers results per source",
        "How many results each source returns for one Find papers search.",
        min=1, max=50, unit="papers", depends_on="external_search_enabled", advanced=True,
    ),
    Setting(
        "arxiv_metadata_enabled", "bool", "1", "privacy", "arXiv lookups when adding by id",
        "“Add by DOI or arXiv id” reads an arXiv paper's title, authors "
        "and abstract from export.arxiv.org. Sends the arXiv id.",
        external=True,
    ),
    Setting(
        "open_access_download_enabled", "bool", "1", "privacy", "Download open-access PDFs",
        "When a paper is added by identifier, download its PDF from arXiv or the "
        "open-access copy Unpaywall points to. Sends the DOI and contact email "
        "to api.unpaywall.org and fetches the PDF from wherever it is hosted. "
        "Off keeps such papers as metadata-only entries.",
        external=True,
    ),
    Setting(
        "max_download_mb", "int", "80", "privacy", "Largest PDF to download",
        "Open-access downloads larger than this are abandoned.",
        min=1, max=2048, unit="MB", depends_on="open_access_download_enabled", advanced=True,
    ),
    Setting(
        "download_timeout", "float", "60", "privacy", "PDF download timeout",
        "How long one open-access PDF download may take.",
        min=5, max=600, unit="seconds", depends_on="open_access_download_enabled",
        advanced=True,
    ),
    Setting(
        "semantic_scholar_enabled", "bool", "1", "privacy", "Semantic Scholar references",
        "“Fetch citations” reads each paper's reference list from "
        "api.semanticscholar.org. Sends the paper's DOI or arXiv id. Off leaves "
        "GROBID (if configured) as the only source.",
        external=True,
    ),
    Setting(
        "semantic_scholar_pause", "float", "0.15", "privacy",
        "Pause between Semantic Scholar calls",
        "A short wait between papers keeps a large refresh under Semantic "
        "Scholar's rate limit.",
        min=0, max=10, unit="seconds", depends_on="semantic_scholar_enabled", advanced=True,
    ),
    Setting(
        "research_integrity_enabled", "bool", "1", "privacy", "Research integrity checks",
        "Master switch for the three checks below. Off turns all of them off "
        "regardless of their own switches.",
        external=True,
    ),
    Setting(
        "integrity_retractions_enabled", "bool", "1", "privacy", "Retraction watch",
        "Checks papers against Crossref's retraction notices (which carry the "
        "Retraction Watch data). Sends DOIs to api.crossref.org, even when "
        "Crossref metadata is off, because a retraction is a safety warning.",
        external=True, depends_on="research_integrity_enabled",
    ),
    Setting(
        "integrity_preprints_enabled", "bool", "1", "privacy", "Preprint → published",
        "Looks for a peer-reviewed version of arXiv papers by searching Crossref "
        "for their titles. Sends paper titles to api.crossref.org.",
        external=True, depends_on="research_integrity_enabled",
    ),
    Setting(
        "integrity_cited_by_enabled", "bool", "1", "privacy", "Cited-by counts",
        "Reads how often each paper is cited from OpenAlex, with its "
        "field-weighted citation impact (citations relative to similar papers of "
        "the same field, type and year). Sends DOIs or arXiv ids and the contact "
        "email to api.openalex.org.",
        external=True, depends_on="research_integrity_enabled",
    ),
    Setting(
        "retraction_mirror_enabled", "bool", "0", "privacy", "Retraction Watch copy",
        "Keeps a local copy of the Retraction Watch database (about 70 MB, updated "
        "every working day by Crossref) and checks every paper against it on the "
        "server. Catches corrections and expressions of concern as well as "
        "retractions, shows the reasons, and sends no DOIs anywhere: the download "
        "is the only request, to gitlab.com.",
        external=True, depends_on="research_integrity_enabled",
    ),
    Setting(
        "retraction_mirror_hours", "int", "24", "privacy", "Refresh the copy every",
        "How often to check for a newer Retraction Watch file. Unchanged files are "
        "not downloaded again.",
        min=6, max=720, unit="hours", depends_on="retraction_mirror_enabled",
        advanced=True,
    ),
    Setting(
        "semantic_scholar_summaries_enabled", "bool", "1", "privacy",
        "One-line summaries",
        "Shows Semantic Scholar's one-sentence summary (TL;DR) and influential-"
        "citation count on paper pages and citation popovers. Sends the paper's "
        "DOI or arXiv id to api.semanticscholar.org when a page is opened.",
        external=True, depends_on="semantic_scholar_enabled",
    ),
    Setting(
        "alerts_enabled", "bool", "1", "privacy", "Author and citation alerts",
        "Lets members follow authors and watch papers for new citations; new "
        "works appear in their For you feed. Sends followed OpenAlex author ids, "
        "the DOIs or arXiv ids of watched papers, and the contact email to "
        "api.openalex.org.",
        external=True,
    ),
    Setting(
        "alerts_recommendations_enabled", "bool", "1", "privacy", "Recommendations",
        "Suggests papers related to what each member has been reading, from "
        "OpenAlex's related-works links. Sends the DOIs or arXiv ids of recently "
        "read papers to api.openalex.org.",
        external=True, depends_on="alerts_enabled",
    ),
    Setting(
        "alerts_interval_hours", "int", "24", "privacy", "Alerts check interval",
        "How often each member's feed is refreshed in the background.",
        min=1, max=720, unit="hours", depends_on="alerts_enabled", advanced=True,
    ),
    Setting(
        "integrity_title_threshold", "float", "0.8", "privacy", "Preprint title match",
        "How closely a Crossref title must match (word overlap, 0–1) before it "
        "is offered as a paper's published version. Lower finds more and risks "
        "wrong matches.",
        min=0.5, max=1.0, depends_on="integrity_preprints_enabled", advanced=True,
    ),
    Setting(
        "external_timeout", "float", "15", "privacy", "Lookup timeout",
        "How long to wait for arXiv, OpenAlex, Semantic Scholar, feeds and the "
        "integrity checks before treating a lookup as failed.",
        min=1, max=120, unit="seconds", advanced=True,
    ),
    # ---------------- integrations ----------------
    Setting(
        "grobid_url", "url", "", "integrations", "GROBID URL",
        "A GROBID server that reads reference lists straight from PDFs (offline, "
        "and covers papers Semantic Scholar doesn't know). Each PDF is uploaded "
        "to it whole, so run it on this server or your own network.",
        placeholder="http://localhost:8070", external=True,
        link="https://github.com/kermitt2/grobid", link_text="About GROBID",
    ),
    Setting(
        "grobid_timeout", "float", "120", "integrations", "GROBID timeout",
        "How long GROBID may take on one PDF.",
        min=5, max=1800, unit="seconds", depends_on="grobid_url", advanced=True,
    ),
    Setting(
        "elsevier_api_key", "secret", "", "integrations", "Elsevier API key",
        "Fallback metadata and abstracts for Elsevier DOIs when Crossref has "
        "none. Sends the DOI and this key to api.elsevier.com.",
        external=True, link="https://dev.elsevier.com/apikey/manage", link_text="Get a key",
    ),
    Setting(
        "springer_api_key", "secret", "", "integrations", "Springer Nature API key",
        "Fallback metadata for Springer DOIs. Sends the DOI and this key to "
        "api.springernature.com.",
        external=True, link="https://dev.springernature.com/", link_text="Get a key",
    ),
    Setting(
        "ieee_api_key", "secret", "", "integrations", "IEEE Xplore API key",
        "Fallback metadata for IEEE DOIs. Sends the DOI and this key to "
        "ieeexploreapi.ieee.org.",
        external=True, link="https://developer.ieee.org/", link_text="Get a key",
    ),
    # ---------------- library ----------------
    Setting(
        "fts_max_chars", "int", "300000", "library", "Full-text index size per paper",
        "How much of each PDF's text goes into full-text search. Longer books "
        "become fully searchable at the cost of a larger database. Applies to "
        "papers indexed from now on; rescan to re-index.",
        min=10000, max=5000000, unit="characters", advanced=True,
    ),
    Setting(
        "bibliography_max_entries", "int", "600", "library", "Reference list entries read",
        "The most entries read from one paper's own reference section.",
        min=50, max=5000, unit="entries", advanced=True,
    ),
    Setting(
        "bibliography_max_entry_chars", "int", "700", "library", "Reference entry length",
        "Longest single reference entry kept, in characters.",
        min=100, max=5000, unit="characters", advanced=True,
    ),
    Setting(
        "bibliography_max_range", "int", "60", "library", "Citation range span",
        "The widest numeric citation range expanded in the reader (e.g. [3–12]); "
        "wider ranges are treated as not a citation.",
        min=5, max=1000, unit="entries", advanced=True,
    ),
    Setting(
        "evidence_max_results", "int", "50", "library", "Evidence search results",
        "The most highlights and notes one evidence search returns.",
        min=5, max=500, unit="results", advanced=True,
    ),
    Setting(
        "evidence_snippet_chars", "int", "260", "library", "Evidence note excerpt",
        "How much of a matching note an evidence result quotes.",
        min=80, max=2000, unit="characters", advanced=True,
    ),
    # ---------------- ocr ----------------
    Setting(
        "ocr_enabled", "bool", "1", "ocr", "OCR",
        "Members may run “Make searchable” on scanned PDFs. Runs "
        "on this server; nothing leaves it. OCR is CPU-heavy: roughly a few "
        "seconds per page.",
    ),
    Setting(
        "ocr_languages", "string", "eng", "ocr", "Languages",
        "Tesseract language codes joined with +, e.g. eng or eng+deu. Each needs "
        "its language pack installed on the server (tesseract-ocr-deu, …).",
        placeholder="eng", pattern=r"^[A-Za-z0-9_]{2,32}(\+[A-Za-z0-9_]{2,32}){0,9}$",
        max_length=200, depends_on="ocr_enabled",
    ),
    Setting(
        "ocr_max_pages", "int", "200", "ocr", "Page limit",
        "Pages beyond this are skipped, so one scanned book can't occupy the "
        "server for hours.",
        min=1, max=5000, unit="pages", depends_on="ocr_enabled",
    ),
    Setting(
        "ocr_dpi", "int", "200", "ocr", "Scan resolution",
        "Resolution pages are rendered at before recognition. Higher reads small "
        "print better and is slower.",
        min=72, max=600, unit="dpi", depends_on="ocr_enabled", advanced=True,
    ),
    Setting(
        "ocr_min_chars", "int", "40", "ocr", "Minimum recognized text",
        "Below this many characters, OCR is reported as finding nothing readable.",
        min=1, max=5000, unit="characters", depends_on="ocr_enabled", advanced=True,
    ),
    # ---------------- listening ----------------
    Setting(
        "tts_provider", "enum", "", "listening", "Narration provider",
        "Kokoro runs on this server and sends nothing out. OpenAI and ElevenLabs "
        "Kokoro and Chatterbox run on this server and send nothing out: Kokoro "
        "is fast anywhere, Chatterbox sounds more natural and wants a GPU "
        "(NVIDIA or Apple silicon), Turbo is its faster variant. OpenAI and "
        "ElevenLabs receive the full text of every paper narrated and bill per "
        "character. Your own speech server is for a model you host yourself.",
        choices=(
            Choice("", "Off"),
            Choice("kokoro", "Kokoro (local, fast)"),
            Choice("chatterbox", "Chatterbox (local, GPU)"),
            Choice("chatterbox_turbo", "Chatterbox Turbo (local, GPU)"),
            Choice("server", "Your own speech server"),
            Choice("openai", "OpenAI"),
            Choice("elevenlabs", "ElevenLabs"),
        ),
        external=True,
    ),
    Setting(
        "tts_voice", "string", "", "listening", "Voice",
        "Provider-specific voice id. Empty uses the provider's default (Kokoro "
        "af_heart, OpenAI alloy, ElevenLabs Rachel; a speech server gets alloy).",
        max_length=100, depends_on="tts_provider",
    ),
    Setting(
        "tts_kokoro_device", "enum", "", "listening", "Kokoro runs on",
        "Automatic uses an NVIDIA GPU when the server has one and the processor "
        "otherwise. “Any GPU” also tries Apple and other graphics chips, which "
        "can be faster or slower than the processor depending on the machine. "
        "If the GPU can't be used, narration falls back to the processor.",
        choices=(
            Choice("", "Automatic"),
            Choice("cpu", "Processor only"),
            Choice("gpu", "Any GPU"),
        ),
        depends_on="tts_provider",
    ),
    Setting(
        "tts_server_url", "url", "", "listening", "Speech server address",
        "A server that speaks OpenAI's speech API (POST …/v1/audio/speech), such "
        "as one running a larger voice model on your own GPU. The full text of "
        "each narrated paper is sent to it. Set the voice above to one it offers.",
        placeholder="http://localhost:8880/v1", external=True, depends_on="tts_provider",
    ),
    Setting(
        "tts_server_model", "string", "", "listening", "Speech server model",
        "The model name the speech server expects, if it needs one.",
        max_length=100, depends_on="tts_server_url",
    ),
    Setting(
        "tts_server_key", "secret", "", "listening", "Speech server key",
        "Only if the speech server asks for one. Sent to it with each paper's text.",
        external=True, depends_on="tts_server_url",
    ),
    Setting(
        "openai_api_key", "secret", "", "listening", "OpenAI API key",
        "Used only for OpenAI narration. Sent to api.openai.com with each paper's text.",
        external=True, depends_on="tts_provider",
        link="https://platform.openai.com/api-keys", link_text="Get a key",
    ),
    Setting(
        "elevenlabs_api_key", "secret", "", "listening", "ElevenLabs API key",
        "Used only for ElevenLabs narration. Sent to api.elevenlabs.io with each "
        "paper's text.",
        external=True, depends_on="tts_provider",
        link="https://elevenlabs.io/app/settings/api-keys", link_text="Get a key",
    ),
    Setting(
        "tts_max_chars", "int", "150000", "listening", "Narration length cap",
        "The most text narrated per paper, in characters; the rest is skipped. "
        "About 37,500 characters make an hour of audio, so the default 150,000 "
        "is roughly 4 hours. With a paid provider this caps the spend per paper.",
        min=1000, max=2000000, unit="characters", depends_on="tts_provider",
    ),
    Setting(
        "tts_chunk_chars", "int", "3500", "listening", "Request size",
        "Text is sent to the provider in pieces of at most this many characters, "
        "split at sentence ends. Must stay under the provider's per-request "
        "limit (OpenAI: 4096).",
        min=200, max=4096, unit="characters", depends_on="tts_provider", advanced=True,
    ),
    Setting(
        "tts_openai_model", "string", "gpt-4o-mini-tts", "listening", "OpenAI speech model",
        "The OpenAI text-to-speech model, e.g. gpt-4o-mini-tts, tts-1 or tts-1-hd.",
        pattern=r"^[A-Za-z0-9._:\-]+$", max_length=100, depends_on="openai_api_key",
        advanced=True,
    ),
    Setting(
        "tts_elevenlabs_model", "string", "eleven_multilingual_v2", "listening",
        "ElevenLabs model",
        "The ElevenLabs model id, e.g. eleven_multilingual_v2 or eleven_turbo_v2_5.",
        pattern=r"^[A-Za-z0-9._:\-]+$", max_length=100, depends_on="elevenlabs_api_key",
        advanced=True,
    ),
    Setting(
        "tts_request_timeout", "float", "300", "listening", "Provider timeout",
        "How long one request to OpenAI or ElevenLabs may take.",
        min=10, max=1800, unit="seconds", depends_on="tts_provider", advanced=True,
    ),
    # ---------------- writing ----------------
    Setting(
        "llm_provider", "enum", "", "writing", "Model provider",
        "The server's model for every AI feature. Ollama on this server keeps "
        "unpublished work in-house; an OpenAI-compatible endpoint can be local "
        "(llama.cpp, vLLM, LM Studio) or hosted (OpenRouter and others); Claude "
        "and OpenAI use the lab's API key and bill its account.",
        choices=(
            Choice("", "Off"),
            Choice("ollama", "Ollama"),
            Choice("openai_compatible", "OpenAI-compatible endpoint"),
            Choice("anthropic", "Claude (API key)"),
            Choice("openai", "OpenAI (API key)"),
        ),
        external=True, link="https://ollama.com", link_text="Get Ollama",
    ),
    Setting(
        "llm_base_url", "url", "", "writing", "Base URL",
        "The endpoint's API root. Empty means http://localhost:11434 for Ollama, "
        "and the official API for Claude and OpenAI. "
        "If it is not on this server or its network, each draft sends the "
        "chosen papers' metadata and abstracts, and (if allowed below) the "
        "writer's notes and highlights, to it.",
        placeholder="http://localhost:8080/v1", external=True, depends_on="llm_provider",
    ),
    Setting(
        "llm_model", "string", "", "writing", "Model",
        "The model name the endpoint knows, e.g. llama3.1:8b. Empty with "
        "Claude means claude-opus-5-5.",
        placeholder="llama3.1:8b", max_length=200, depends_on="llm_provider",
    ),
    Setting(
        "llm_api_key", "secret", "", "writing", "API key",
        "Required for Claude and OpenAI; optional for an OpenAI-compatible endpoint.",
        external=True, depends_on="llm_provider",
        link="https://platform.claude.com/settings/keys", link_text="Get a Claude API key",
    ),
    Setting(
        "llm_effort", "enum", "", "writing", "Reasoning effort",
        "How hard Claude thinks before answering. Lower is faster and cheaper; "
        "higher suits long drafts. Applies to Claude only.",
        choices=(
            Choice("", "Model default"),
            Choice("low", "Low"),
            Choice("medium", "Medium"),
            Choice("high", "High"),
        ),
        depends_on="llm_provider", advanced=True,
    ),
    Setting(
        "ai_member_connections", "bool", "1", "writing", "Members may connect their own AI",
        "Each member may use their own Claude or OpenAI API key, or their "
        "ChatGPT plan, for their AI requests instead of the server's model. "
        "Their requests then send the passages and notes involved to that "
        "provider, billed to them. Off uses only the server's model.",
        external=True,
    ),
    Setting(
        "ai_chatgpt_enabled", "bool", "1", "writing", "Allow ChatGPT plans",
        "Members may sign in with ChatGPT and use their plan's allowance "
        "(OpenAI's Sign in with ChatGPT for open-source apps).",
        external=True, depends_on="ai_member_connections",
    ),
    Setting(
        "llm_max_tokens", "int", "1200", "writing", "Maximum draft length",
        "The longest draft the model may write, in tokens (about ¾ of a word each).",
        min=100, max=8000, unit="tokens", depends_on="llm_provider",
    ),
    Setting(
        "llm_temperature", "float", "0.3", "writing", "Temperature",
        "Lower keeps drafts close to the sources; higher varies the wording more.",
        min=0, max=2, depends_on="llm_provider", advanced=True,
    ),
    Setting(
        "llm_timeout", "float", "300", "writing", "Request timeout",
        "How long one draft may take. Local models on a CPU are slow.",
        min=10, max=3600, unit="seconds", depends_on="llm_provider",
    ),
    Setting(
        "llm_context_tokens", "int", "8192", "writing", "Ollama context window",
        "The prompt window requested from Ollama. Its own default silently cuts "
        "long prompts; larger windows need more memory.",
        min=1024, max=262144, unit="tokens", depends_on="llm_provider", advanced=True,
    ),
    Setting(
        "embedding_model", "string", "", "writing", "Embedding model",
        "Turns on semantic search, similar papers and meaning-based passage "
        "retrieval for questions: the model on the same endpoint that turns text "
        "into vectors (for example nomic-embed-text with Ollama, or "
        "text-embedding-3-small). Indexing sends the text of every paper to that "
        "endpoint. Leave empty to keep it off; asking questions still works by "
        "keyword retrieval.",
        placeholder="nomic-embed-text", max_length=200, external=True,
        depends_on="llm_provider",
    ),
    Setting(
        "semantic_auto_index", "bool", "1", "writing", "Index new papers automatically",
        "Embed papers in the background as they arrive, so semantic search and "
        "similar papers cover the whole shelf without anyone starting an index.",
        depends_on="embedding_model",
    ),
    Setting(
        "ask_max_passages", "int", "8", "writing", "Passages per question",
        "How many passages from the papers a question is answered from. More "
        "context covers more but makes answers slower.",
        min=2, max=30, unit="passages", depends_on="llm_provider", advanced=True,
    ),
    Setting(
        "drafting_include_notes", "bool", "1", "writing", "Include the writer's notes",
        "Drafts may draw on the writer's own private notes on each paper. Off "
        "keeps notes out of every prompt.",
        depends_on="llm_provider",
    ),
    Setting(
        "drafting_include_highlights", "bool", "1", "writing",
        "Include the writer's highlights",
        "Drafts may quote the writer's own highlights. Off keeps highlights out "
        "of every prompt.",
        depends_on="llm_provider",
    ),
    Setting(
        "drafting_instruction", "text", "", "writing", "Default instruction",
        "What the model is asked to write when the writer gives no instruction. "
        "Empty uses the built-in: “Write a concise related-work section of two "
        "to four paragraphs that groups these papers by theme and says how they "
        "relate to each other.”",
        max_length=2000, depends_on="llm_provider", advanced=True,
    ),
    Setting(
        "drafting_max_papers", "int", "40", "writing", "Papers per draft",
        "The most papers one draft is grounded in.",
        min=1, max=200, unit="papers", depends_on="llm_provider", advanced=True,
    ),
    Setting(
        "drafting_context_chars", "int", "20000", "writing", "Prompt budget",
        "Characters of paper context shared across one prompt. Larger needs a "
        "larger context window.",
        min=2000, max=500000, unit="characters", depends_on="llm_provider", advanced=True,
    ),
    Setting(
        "drafting_min_paper_chars", "int", "700", "writing", "Minimum per paper",
        "Each paper gets at least this much of the budget, however many are chosen.",
        min=100, max=20000, unit="characters", depends_on="llm_provider", advanced=True,
    ),
    Setting(
        "drafting_abstract_chars", "int", "1500", "writing", "Abstract length",
        "Longest abstract excerpt per paper.",
        min=100, max=20000, unit="characters", depends_on="llm_provider", advanced=True,
    ),
    Setting(
        "drafting_note_chars", "int", "1200", "writing", "Note length",
        "Longest note excerpt per paper.",
        min=100, max=20000, unit="characters", depends_on="drafting_include_notes",
        advanced=True,
    ),
    Setting(
        "drafting_highlight_chars", "int", "300", "writing", "Highlight length",
        "Longest single highlight quoted.",
        min=50, max=5000, unit="characters", depends_on="drafting_include_highlights",
        advanced=True,
    ),
    Setting(
        "drafting_max_highlights", "int", "8", "writing", "Highlights per paper",
        "The most highlights quoted from one paper.",
        min=0, max=100, unit="highlights", depends_on="drafting_include_highlights",
        advanced=True,
    ),
    Setting(
        "suggest_title_weight", "float", "3", "writing", "Suggestions: title match weight",
        "Score for a passage term found in a paper's title.",
        min=0, max=20, advanced=True,
    ),
    Setting(
        "suggest_abstract_weight", "float", "2", "writing",
        "Suggestions: abstract match weight",
        "Score for a passage term found in a paper's abstract.",
        min=0, max=20, advanced=True,
    ),
    Setting(
        "suggest_body_weight", "float", "1", "writing", "Suggestions: full-text match weight",
        "Score for a passage term found only in a paper's full text.",
        min=0, max=20, advanced=True,
    ),
    Setting(
        "suggest_phrase_bonus", "float", "1.5", "writing", "Suggestions: phrase bonus",
        "Multiplier for two-word phrases over single words.",
        min=1, max=10, advanced=True,
    ),
    Setting(
        "suggest_cocitation_weight", "float", "2.5", "writing", "Suggestions: co-citation weight",
        "Score per current reference of the draft that cites the paper.",
        min=0, max=20, advanced=True,
    ),
    Setting(
        "suggest_max_cociting", "int", "3", "writing", "Suggestions: co-citation cap",
        "Co-citing references counted at most, so one hub can't dominate.",
        min=0, max=50, advanced=True,
    ),
    Setting(
        "suggest_engagement_cap", "float", "2.5", "writing", "Suggestions: reading boost cap",
        "The most a paper's score can gain from the writer having read or "
        "highlighted it.",
        min=0, max=20, advanced=True,
    ),
    Setting(
        "suggest_recent_days", "int", "21", "writing", "Suggestions: recent reading window",
        "Reading and highlighting within this many days counts as recent and "
        "boosts more.",
        min=1, max=365, unit="days", advanced=True,
    ),
    Setting(
        "suggest_max_terms", "int", "8", "writing", "Suggestions: words per passage",
        "The most salient words taken from the passage being written.",
        min=1, max=50, unit="words", advanced=True,
    ),
    Setting(
        "suggest_max_phrases", "int", "4", "writing", "Suggestions: phrases per passage",
        "The most two-word phrases taken from the passage.",
        min=0, max=20, unit="phrases", advanced=True,
    ),
    # ---------------- latex ----------------
    Setting(
        "latex_engine", "enum", "auto", "latex", "Preferred engine",
        "Which installed engine compiles manuscripts. Auto picks tectonic, then "
        "latexmk, then pdflatex. Tectonic only runs inside a sandbox that "
        "confines a compile to the manuscript's own files (bubblewrap on Linux, "
        "built in on macOS); if the chosen engine can't run, the next usable one does. "
        "Tectonic downloads missing TeX packages from its bundle host.",
        choices=(
            Choice("auto", "Auto"),
            Choice("tectonic", "tectonic"),
            Choice("latexmk", "latexmk"),
            Choice("pdflatex", "pdflatex"),
        ),
    ),
    Setting(
        "manuscript_version_gap_minutes", "int", "20", "latex", "Version history granularity",
        "Edits by the same writer closer together than this fold into one version "
        "in a manuscript's history; a longer pause starts a new one.",
        min=1, max=1440, unit="minutes", advanced=True,
    ),
    Setting(
        "manuscript_versions_kept", "int", "200", "latex", "Automatic versions kept",
        "How many automatic versions each manuscript keeps; older ones are pruned. "
        "Named versions and versions recorded at submission are always kept.",
        min=10, max=5000, unit="versions", advanced=True,
    ),
    Setting(
        "latex_compile_timeout", "int", "180", "latex", "Compile timeout",
        "A compile running longer than this is stopped.",
        min=10, max=1800, unit="seconds",
    ),
    Setting(
        "latex_max_file_mb", "int", "25", "latex", "Project file size",
        "Largest figure, style or include file a manuscript may upload.",
        min=1, max=1024, unit="MB",
    ),
    Setting(
        "latex_max_files", "int", "40", "latex", "Project files per manuscript",
        "The most uploaded files one manuscript may hold.",
        min=1, max=1000, unit="files",
    ),
    Setting(
        "latex_log_tail_chars", "int", "6000", "latex", "Log shown after a compile",
        "How much of the end of the LaTeX log a compile reports.",
        min=1000, max=200000, unit="characters", advanced=True,
    ),
    # ---------------- sharing ----------------
    Setting(
        "shares_enabled", "bool", "1", "sharing", "Public share links",
        "Owners may publish a read-only link to a library, collection or project "
        "that anyone holding it can open without an account. Off refuses new "
        "links and makes existing ones stop answering until it is back on; "
        "nothing is deleted.",
    ),
    Setting(
        "shares_allow_downloads", "bool", "1", "sharing", "PDF downloads through links",
        "A link's owner may let visitors download the PDFs. Off hides downloads "
        "on every link, whatever its own setting.",
        depends_on="shares_enabled",
    ),
    Setting(
        "share_default_expiry_days", "int", "0", "sharing", "Default link expiry",
        "New links expire after this many days unless their owner picks another "
        "expiry. 0 means links don't expire by default.",
        min=0, max=3650, unit="days", depends_on="shares_enabled",
    ),
    # ---------------- jobs ----------------
    # ---------------- notifications ----------------
    Setting(
        "smtp_host", "string", "", "delivery", "Mail server",
        "The SMTP server notification emails are sent through, such as "
        "smtp.gmail.com or your institution's relay. Empty turns email off. "
        "Emails go only to members' own account addresses and carry paper "
        "titles, project names and comment text.",
        placeholder="smtp.your-lab.edu", external=True, max_length=255,
    ),
    Setting(
        "smtp_port", "int", "587", "delivery", "Mail server port",
        "587 for STARTTLS, 465 for SSL, 25 for an unencrypted local relay.",
        min=1, max=65535, depends_on="smtp_host",
    ),
    Setting(
        "smtp_security", "enum", "starttls", "delivery", "Encryption",
        "How the connection to the mail server is secured.",
        choices=(
            Choice("starttls", "STARTTLS"),
            Choice("ssl", "SSL/TLS"),
            Choice("none", "None (local relay only)"),
        ),
        depends_on="smtp_host",
    ),
    Setting(
        "smtp_username", "string", "", "delivery", "Mail username",
        "The account to sign in to the mail server with. Empty sends without "
        "signing in (a local relay).",
        depends_on="smtp_host", max_length=255,
    ),
    Setting(
        "smtp_password", "secret", "", "delivery", "Mail password",
        "The mail account's password. For Gmail, Fastmail or Outlook use an app "
        "password, not your normal one.",
        depends_on="smtp_host", external=True,
    ),
    Setting(
        "smtp_from", "email", "", "delivery", "From address",
        "The sender notification emails show. Empty uses the mail username.",
        depends_on="smtp_host", placeholder="shelf@your-lab.edu",
    ),
    Setting(
        "notify_push_enabled", "bool", "1", "delivery", "ntfy and webhook channels",
        "Members can have notifications pushed to an ntfy topic or a webhook "
        "(Slack, Discord, Matrix, Home Assistant…). Each channel sends paper "
        "titles, project names and comment text to the URL its owner enters, "
        "which may be any host, including ones on your local network. "
        + _ON_OFF_HELP,
        external=True,
    ),
    Setting(
        "notify_push_members", "bool", "0", "delivery", "Everyone may add push channels",
        "Off lets only admins add ntfy and webhook channels, so members cannot "
        "make this server send requests to addresses of their choosing. Turn on "
        "when you trust every member.",
        depends_on="notify_push_enabled",
    ),
    Setting(
        "notify_browser_enabled", "bool", "1", "delivery", "Browser notifications",
        "Members can get notifications as system notifications from their "
        "browser, even with ResearchShelf closed. Messages go through the push "
        "service of each member's browser (Google, Mozilla, Apple or Microsoft), "
        "end-to-end encrypted so that service cannot read them; it sees only "
        "when a message is sent. " + _ON_OFF_HELP,
        external=True,
    ),
    Setting(
        "push_contact", "string", "", "delivery", "Contact for push services",
        "A mailto: address or https:// page that browser push services can "
        "use to reach whoever runs this server if its messages cause trouble. "
        "Empty uses the public address above, or a placeholder.",
        depends_on="notify_browser_enabled", placeholder="mailto:admin@your-lab.edu",
        max_length=300, advanced=True,
    ),
    Setting(
        "notify_retention_days", "int", "90", "delivery", "Keep notifications for",
        "Notifications older than this are deleted, read or not.",
        min=7, max=3650, unit="days", advanced=True,
    ),
    Setting(
        "notify_poll_seconds", "int", "60", "jobs", "Notification delivery check",
        "How often the server looks for notifications to deliver to email, ntfy "
        "and webhook channels. Digests still send at most once per period. "
        "Takes effect after the current wait.",
        min=15, max=3600, unit="seconds", advanced=True,
    ),
    # ---------------- single sign-on ----------------
    Setting(
        "sso_enabled", "bool", "0", "sso", "Sign in with an identity provider",
        "Adds a sign-in button that sends people to your identity provider. "
        "Signing in contacts the provider's server; it learns who signed in to "
        "this server and when. Password sign-in keeps working alongside. "
        + _ON_OFF_HELP,
        external=True,
    ),
    Setting(
        "sso_issuer", "url", "", "sso", "Issuer URL",
        "The provider's OpenID Connect issuer, the address its "
        "/.well-known/openid-configuration lives under. Register this server "
        "with the provider using the redirect address "
        "<server address>/api/auth/sso/callback.",
        depends_on="sso_enabled", placeholder="https://login.your-uni.edu/realms/lab",
    ),
    Setting(
        "sso_client_id", "string", "", "sso", "Client ID",
        "The client (application) ID the provider gave this server.",
        depends_on="sso_enabled", max_length=300,
    ),
    Setting(
        "sso_client_secret", "secret", "", "sso", "Client secret",
        "The client secret, for providers that issue one (confidential clients). "
        "Leave empty for a public client; sign-in always uses PKCE.",
        depends_on="sso_enabled", external=True,
    ),
    Setting(
        "sso_button_label", "string", "", "sso", "Button text",
        "What the sign-in button says. Empty shows “Sign in with SSO”.",
        depends_on="sso_enabled", placeholder="Sign in with your university account",
        max_length=80,
    ),
    Setting(
        "sso_create_accounts", "bool", "1", "sso", "Create accounts on first sign-in",
        "Someone the provider vouches for gets an account the first time they "
        "sign in. Off allows only people whose account an admin already created "
        "(matched by email).",
        depends_on="sso_enabled",
    ),
    Setting(
        "sso_allowed_domains", "string", "", "sso", "Allowed email domains",
        "Comma-separated email domains that may sign in this way, such as "
        "your-uni.edu. Empty allows any verified email the provider sends.",
        depends_on="sso_enabled", placeholder="your-uni.edu, lab.your-uni.edu",
        max_length=500,
    ),
    Setting(
        "sso_scopes", "string", "openid email profile", "sso", "Scopes",
        "The OpenID Connect scopes requested. The email scope is required.",
        depends_on="sso_enabled", max_length=300, advanced=True,
    ),
    # ---------------- backups ----------------
    Setting(
        "backup_interval_hours", "int", "24", "backups", "Back up every",
        "How often the server snapshots its database and manuscript files. 0 "
        "turns automatic backups off; you can still take one by hand.",
        min=0, max=720, unit="hours",
    ),
    Setting(
        "backup_keep", "int", "7", "backups", "Backups to keep",
        "Older backups beyond this many are deleted after each new one.",
        min=1, max=365, unit="backups",
    ),
    Setting(
        "backup_include_files", "bool", "0", "backups", "Include library PDFs",
        "Also copy the PDFs of libraries whose folders the server manages. "
        "Backups then grow with your libraries; libraries in folders you chose "
        "yourself are never included.",
    ),
    Setting(
        "backup_dir", "string", "", "backups", "Backup folder",
        "Where backups are written, as a path on the server — a second disk or a "
        "mounted NAS share protects against losing this one. Empty uses "
        "backups/ inside the data directory.",
        placeholder="/mnt/nas/researchshelf-backups", max_length=500, advanced=True,
    ),
    Setting(
        "watch_poll_seconds", "int", "60", "jobs", "Watched folders check",
        "How often the server looks for watched folders that are due a rescan. "
        "Each library's own interval still decides when it rescans. Takes effect "
        "after the current wait.",
        min=10, max=3600, unit="seconds", advanced=True,
    ),
    Setting(
        "alerts_poll_seconds", "int", "1800", "jobs", "Alerts scheduler",
        "How often the server looks for members whose alerts are due a refresh.",
        min=60, max=86400, unit="seconds", advanced=True,
    ),
    Setting(
        "semantic_poll_seconds", "int", "300", "jobs", "Semantic indexing interval",
        "How often the background indexer looks for papers without embeddings.",
        min=30, max=86400, unit="seconds", advanced=True,
    ),
    Setting(
        "discovery_poll_seconds", "int", "900", "jobs", "Background discovery check",
        "How often the server looks for project inboxes that are due a refresh. "
        "The staleness window still decides when each project refreshes. Takes "
        "effect after the current wait.",
        min=60, max=86400, unit="seconds", advanced=True,
    ),
    Setting(
        "sync_poll_seconds", "int", "60", "jobs", "Zotero sync check",
        "How often the server looks for Zotero syncs that are due. Each "
        "library's own interval still decides when it syncs. Takes effect after "
        "the current wait.",
        min=10, max=3600, unit="seconds", advanced=True,
    ),
)

SERVICES: tuple[ExternalService, ...] = (
    ExternalService(
        "updates", "New versions", ("pypi.org", "files.pythonhosted.org"),
        "Finding out that a newer ResearchShelf is out, and installing it when you "
        "upgrade.",
        "Nothing beyond the request itself.",
        ("update_check_enabled", "auto_upgrade_enabled"),
        switches=("update_check_enabled",),
    ),
    ExternalService(
        "notify_email", "Email (SMTP)", (),
        "Delivering members' notification emails and digests.",
        "Members' email addresses, paper titles, project names and comment text.",
        ("smtp_host", "smtp_port", "smtp_security", "smtp_username", "smtp_password",
         "smtp_from"),
        requires=("smtp_host",),
    ),
    ExternalService(
        "notify_push", "ntfy and webhooks", (),
        "Pushing members' notifications to the ntfy topics and webhooks they add.",
        "Paper titles, project names and comment text; hosts are whatever URLs "
        "members enter.",
        ("notify_push_enabled", "notify_push_members"),
        switches=("notify_push_enabled",),
    ),
    ExternalService(
        "notify_browser", "Browser push services",
        ("fcm.googleapis.com", "push.services.mozilla.com", "push.apple.com",
         "notify.windows.com"),
        "Showing members' notifications as system notifications in the browsers "
        "they turned them on in.",
        "End-to-end encrypted notification text the push service cannot read; "
        "it sees the timing and size of each message.",
        ("notify_browser_enabled", "push_contact"),
        switches=("notify_browser_enabled",),
    ),
    ExternalService(
        "sso", "Single sign-on provider", (),
        "Signing members in with your institution's identity provider.",
        "Who is signing in, when, and this server's address; the provider "
        "returns their name and email.",
        ("sso_enabled", "sso_issuer", "sso_client_id", "sso_client_secret"),
        switches=("sso_enabled",), requires=("sso_issuer", "sso_client_id"),
        host_from="sso_issuer",
    ),
    ExternalService(
        "crossref_metadata", "Crossref metadata", ("api.crossref.org",),
        "Completing metadata when papers are scanned, uploaded or added by DOI.",
        "DOIs.", ("crossref_enabled", "crossref_timeout"), switches=("crossref_enabled",),
    ),
    ExternalService(
        "discovery_arxiv", "arXiv (project discovery)", ("export.arxiv.org",),
        "Filling project inboxes with new papers matching their keywords.",
        "Project keywords.",
        ("discovery_enabled", "discovery_arxiv_enabled", "discovery_scheduled"),
        switches=("discovery_enabled", "discovery_arxiv_enabled"),
    ),
    ExternalService(
        "discovery_openalex", "OpenAlex (project discovery)", ("api.openalex.org",),
        "Filling project inboxes with new papers matching their keywords.",
        "Project keywords and the contact email.",
        ("discovery_enabled", "discovery_openalex_enabled", "discovery_scheduled",
         "contact_email",
         "openalex_api_key", "openalex_daily_budget_cents"),
        switches=("discovery_enabled", "discovery_openalex_enabled"),
    ),
    ExternalService(
        "discovery_pubmed", "PubMed (project discovery)", ("eutils.ncbi.nlm.nih.gov",),
        "Filling the inboxes of biomedical and psychology projects.",
        "Those projects' keywords and the contact email.",
        ("discovery_enabled", "discovery_pubmed_enabled", "discovery_scheduled",
         "contact_email"),
        switches=("discovery_enabled", "discovery_pubmed_enabled"),
    ),
    ExternalService(
        "discovery_feeds", "RSS/Atom feeds", (),
        "Project subscriptions to journal alerts and blogs.",
        "Nothing beyond the request for the feed itself; hosts are whatever feeds "
        "projects add.",
        ("discovery_enabled", "discovery_feeds_enabled"),
        switches=("discovery_enabled", "discovery_feeds_enabled"),
    ),
    ExternalService(
        "search_arxiv", "arXiv (Find papers)", ("export.arxiv.org",),
        "The Find papers search box.", "What members type into it.",
        ("external_search_enabled", "discovery_arxiv_enabled"),
        switches=("external_search_enabled", "discovery_arxiv_enabled"),
    ),
    ExternalService(
        "search_openalex", "OpenAlex (Find papers)", ("api.openalex.org",),
        "The Find papers search box.", "What members type into it, and the contact email.",
        ("external_search_enabled", "discovery_openalex_enabled", "contact_email",
         "openalex_api_key", "openalex_daily_budget_cents"),
        switches=("external_search_enabled", "discovery_openalex_enabled"),
    ),
    ExternalService(
        "arxiv_metadata", "arXiv (add by id)", ("export.arxiv.org",),
        "Reading an arXiv paper's metadata when it is added by identifier.",
        "arXiv ids.", ("arxiv_metadata_enabled",), switches=("arxiv_metadata_enabled",),
    ),
    ExternalService(
        "open_access", "Unpaywall and open-access PDF hosts",
        ("api.unpaywall.org", "arxiv.org"),
        "Finding and downloading a legal open-access PDF when a paper is added by "
        "identifier. Downloads come from whichever host Unpaywall names.",
        "DOIs and the contact email (Unpaywall); a plain download request (PDF hosts).",
        ("open_access_download_enabled", "max_download_mb", "contact_email"),
        switches=("open_access_download_enabled",),
    ),
    ExternalService(
        "semantic_scholar", "Semantic Scholar", ("api.semanticscholar.org",),
        "Reading papers' reference lists for the citation graph and gaps.",
        "DOIs and arXiv ids.", ("semantic_scholar_enabled", "semantic_scholar_api_key",
                                "semantic_scholar_pause"),
        switches=("semantic_scholar_enabled",),
    ),
    ExternalService(
        "grobid", "GROBID", (),
        "Reading reference lists from the PDFs themselves.",
        "Whole PDF files.", ("grobid_url", "grobid_timeout"),
        requires=("grobid_url",), host_from="grobid_url",
    ),
    ExternalService(
        "elsevier", "Elsevier", ("api.elsevier.com",),
        "Fallback metadata when adding Elsevier papers by DOI.",
        "DOIs and the API key.", ("elsevier_api_key",), requires=("elsevier_api_key",),
    ),
    ExternalService(
        "springer", "Springer Nature", ("api.springernature.com",),
        "Fallback metadata when adding Springer papers by DOI.",
        "DOIs and the API key.", ("springer_api_key",), requires=("springer_api_key",),
    ),
    ExternalService(
        "ieee", "IEEE Xplore", ("ieeexploreapi.ieee.org",),
        "Fallback metadata when adding IEEE papers by DOI.",
        "DOIs and the API key.", ("ieee_api_key",), requires=("ieee_api_key",),
    ),
    ExternalService(
        "retraction_watch", "Crossref retraction watch", ("api.crossref.org",),
        "Warning when a paper on the shelf has been retracted.", "DOIs.",
        ("research_integrity_enabled", "integrity_retractions_enabled"),
        switches=("research_integrity_enabled", "integrity_retractions_enabled"),
    ),
    ExternalService(
        "retraction_mirror", "Retraction Watch database copy", ("gitlab.com",),
        "A local copy of the Retraction Watch data, checked against every paper on "
        "the server.",
        "Nothing: a plain download of the public file.",
        ("research_integrity_enabled", "retraction_mirror_enabled", "retraction_mirror_hours"),
        switches=("research_integrity_enabled", "retraction_mirror_enabled"),
    ),
    ExternalService(
        "semantic_scholar_summaries", "Semantic Scholar summaries",
        ("api.semanticscholar.org",),
        "One-sentence summaries and influential-citation counts on paper pages.",
        "DOIs and arXiv ids of papers opened.",
        ("semantic_scholar_enabled", "semantic_scholar_summaries_enabled",
         "semantic_scholar_api_key"),
        switches=("semantic_scholar_enabled", "semantic_scholar_summaries_enabled"),
    ),
    ExternalService(
        "preprint_detection", "Crossref title search", ("api.crossref.org",),
        "Finding the peer-reviewed version of an arXiv preprint.", "Paper titles.",
        ("research_integrity_enabled", "integrity_preprints_enabled"),
        switches=("research_integrity_enabled", "integrity_preprints_enabled"),
    ),
    ExternalService(
        "alerts_openalex", "OpenAlex (alerts and recommendations)", ("api.openalex.org",),
        "Following authors, new-citation alerts and recommendations.",
        "Followed author ids, DOIs or arXiv ids of watched and recently read papers, "
        "author names searched for, and the contact email.",
        ("alerts_enabled", "alerts_recommendations_enabled", "alerts_interval_hours",
         "contact_email",
         "openalex_api_key", "openalex_daily_budget_cents"),
        switches=("alerts_enabled",),
    ),
    ExternalService(
        "cited_by", "OpenAlex cited-by counts", ("api.openalex.org",),
        "How often each paper is cited.", "DOIs, arXiv ids and the contact email.",
        ("research_integrity_enabled", "integrity_cited_by_enabled", "contact_email",
         "openalex_api_key", "openalex_daily_budget_cents"),
        switches=("research_integrity_enabled", "integrity_cited_by_enabled"),
    ),
    ExternalService(
        "tts_openai", "OpenAI text-to-speech", ("api.openai.com",),
        "Narrating papers.", "The full text of each narrated paper, and the API key.",
        ("tts_provider", "openai_api_key", "tts_openai_model"),
        requires=("openai_api_key",), match={"tts_provider": "openai"},
    ),
    ExternalService(
        "tts_server", "Your own speech server", (),
        "Narrating papers.", "The full text of each narrated paper, and the key if set.",
        ("tts_provider", "tts_server_url", "tts_server_model", "tts_server_key"),
        requires=("tts_server_url",), match={"tts_provider": "server"},
        host_from="tts_server_url",
    ),
    ExternalService(
        "tts_elevenlabs", "ElevenLabs text-to-speech", ("api.elevenlabs.io",),
        "Narrating papers.", "The full text of each narrated paper, and the API key.",
        ("tts_provider", "elevenlabs_api_key", "tts_elevenlabs_model"),
        requires=("elevenlabs_api_key",), match={"tts_provider": "elevenlabs"},
    ),
    ExternalService(
        "writing_model", "Writing-assistant model", (),
        "Drafting related-work sections and answering questions about papers.",
        "The chosen papers' metadata and abstracts, plus the writer's own notes and "
        "highlights where allowed; for questions, the passages they are answered from.",
        ("llm_provider", "llm_base_url", "llm_model", "llm_api_key",
         "drafting_include_notes", "drafting_include_highlights", "ask_max_passages"),
        requires=("llm_provider",), host_from="llm_base_url",
    ),
    ExternalService(
        "member_ai", "Members' own AI connections",
        ("api.anthropic.com", "api.openai.com", "auth.openai.com"),
        "AI requests of members who connected their own Claude or OpenAI key or "
        "ChatGPT plan.",
        "For that member's requests only: the passages, notes and highlights the "
        "request involves, and their own key or sign-in.",
        ("ai_member_connections", "ai_chatgpt_enabled"),
        switches=("ai_member_connections",),
    ),
    ExternalService(
        "embedding_model", "Embedding model (semantic search)", (),
        "Semantic search, similar papers and passage retrieval.",
        "The text of every paper being indexed, and search queries.",
        ("embedding_model", "semantic_auto_index", "llm_base_url", "llm_api_key"),
        requires=("llm_provider", "embedding_model"), host_from="llm_base_url",
    ),
    ExternalService(
        "tectonic_bundle", "TeX package downloads (tectonic)", ("relay.fullyjustified.net",),
        "Fetching TeX packages the first time a manuscript uses them.",
        "Requests for package files only; no manuscript content.",
        ("latex_engine",), match={"_latex_engine": "tectonic"},
    ),
)

REGISTRY: dict[str, Setting] = {s.key: s for s in SETTINGS}
SECTION_IDS = tuple(section.id for section in SECTIONS)
SECRET_KEYS = tuple(s.key for s in SETTINGS if s.secret)
DEFAULTS: dict[str, str] = {s.key: s.default for s in SETTINGS}

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp(s: Setting, value: float) -> float:
    if s.min is not None:
        value = max(s.min, value)
    if s.max is not None:
        value = min(s.max, value)
    return value


def parse(s: Setting, raw: str | None) -> Any:
    """The typed value of a stored string. Empty or unreadable values fall
    back to the default; numbers are clamped to the setting's bounds. A
    setting whose default is empty and whose value is empty parses to
    None (for env-backed settings: "follow the environment")."""
    text = "" if raw is None else str(raw)
    if s.type == "bool":
        lowered = text.strip().lower()
        if lowered in _TRUE:
            return True
        if lowered in _FALSE:
            return False
        return None if raw == s.default else parse(s, s.default)
    if s.type in ("int", "float"):
        try:
            number = float(text.strip())
            if not math.isfinite(number):
                raise ValueError
        except ValueError:
            return None if raw == s.default else parse(s, s.default)
        number = _clamp(s, number)
        return int(number) if s.type == "int" else number
    if s.type == "enum":
        values = {c.value for c in s.choices}
        return text.strip() if text.strip() in values else s.default
    if s.type in ("secret", "text"):
        return text
    return text.strip()


def default_value(key: str) -> Any:
    """The typed default of a setting."""
    return parse(REGISTRY[key], REGISTRY[key].default)


def _format_number(s: Setting, number: float) -> str:
    if s.type == "int":
        return str(int(number))
    return str(int(number)) if number.is_integer() else repr(number)


def normalize(s: Setting, value: Any) -> str:
    """Validate one incoming value and return its stored string. Raises
    ValueError with a message naming the setting."""
    name = s.label
    if value is None:
        return ""
    if s.type == "bool":
        if isinstance(value, bool):
            return "1" if value else "0"
        if isinstance(value, int) and value in (0, 1):
            return str(value)
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered == "":
                return ""
            if lowered in _TRUE:
                return "1"
            if lowered in _FALSE:
                return "0"
        raise ValueError(f'{name} must be on or off ("1" or "0")')
    if s.type in ("int", "float"):
        if isinstance(value, bool):
            raise ValueError(f"{name} must be a number")
        if isinstance(value, str):
            if not value.strip():
                return ""
            try:
                number = float(value.strip())
            except ValueError:
                raise ValueError(f"{name} must be a number") from None
        elif isinstance(value, (int, float)):
            number = float(value)
        else:
            raise ValueError(f"{name} must be a number")
        if not math.isfinite(number):
            raise ValueError(f"{name} must be a number")
        if s.type == "int" and not number.is_integer():
            raise ValueError(f"{name} must be a whole number")
        low = s.min if s.min is not None else -math.inf
        high = s.max if s.max is not None else math.inf
        if not low <= number <= high:
            unit = f" {s.unit}" if s.unit else ""
            raise ValueError(
                f"{name} must be between {_format_number(s, low)} and "
                f"{_format_number(s, high)}{unit}"
            )
        return _format_number(s, number)
    if not isinstance(value, str):
        raise ValueError(f"{name} must be text")
    if s.type == "enum":
        text = value.strip()
        allowed = [c.value for c in s.choices]
        if text not in allowed:
            shown = ", ".join(f'"{v}"' for v in allowed)
            raise ValueError(f"{name} must be one of {shown}")
        return text
    if s.type == "secret":
        if is_masked(value):
            return value
        text = value.strip()
        if _CONTROL_RE.search(text) or any(c.isspace() for c in text):
            raise ValueError(f"{name} must not contain spaces or control characters")
        if len(text) > (s.max_length or 500):
            raise ValueError(f"{name} is too long")
        return text
    limit = s.max_length or (4000 if s.type == "text" else 500)
    text = value.strip() if s.type != "text" else value.strip("\n\r\t ")
    if len(text) > limit:
        raise ValueError(f"{name} must be at most {limit} characters")
    if _CONTROL_RE.search(text) or (s.type != "text" and "\n" in text):
        raise ValueError(f"{name} must be a single line of plain text")
    if not text:
        return ""
    if s.type == "url":
        parts = urlsplit(text)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(f"{name} must be an http:// or https:// URL")
        return text
    if s.type == "email":
        if not _EMAIL_RE.match(text):
            raise ValueError(f"{name} must be an email address")
        return text
    if s.pattern and not re.fullmatch(s.pattern, text):
        raise ValueError(f"{name} has characters it can't contain")
    return text


def _field_type(s: Setting):
    if s.type == "bool":
        return str | bool | None
    if s.type in ("int", "float"):
        return str | int | float | None
    return str | None


def _normalize_field(cls, value, info):
    return normalize(REGISTRY[info.field_name], value)


ServerSettingsIn: type[BaseModel] = create_model(
    "ServerSettingsIn",
    __doc__="A partial update of server settings: send only the keys to change. "
    "Secrets sent back as their mask keep the stored value; an empty string "
    "resets a setting to its default (or to following the environment).",
    __validators__={
        "normalize": field_validator(*REGISTRY, mode="before")(_normalize_field)
    },
    **{s.key: (_field_type(s), s.default) for s in SETTINGS},
)

ServerSettingsOut: type[BaseModel] = create_model(
    "ServerSettingsOut",
    __doc__="Every server setting in wire format, secrets masked.",
    **{s.key: (str, s.default) for s in SETTINGS},
)


def _wire(s: Setting, value: Any) -> str | None:
    if value is None:
        return None
    if s.type == "bool":
        return "1" if value else "0"
    if s.type in ("int", "float"):
        return _format_number(s, float(value))
    return str(value)


def setting_schema(s: Setting, env_values: dict[str, Any] | None = None) -> dict:
    env_value = None
    if s.env_attr and env_values is not None and s.env_attr in env_values:
        env_value = _wire(s, env_values[s.env_attr])
    return {
        "key": s.key,
        "type": s.type,
        "section": s.section,
        "label": s.label,
        "help": s.help,
        "default": s.default,
        "advanced": s.advanced,
        "secret": s.secret,
        "external": s.external,
        "min": s.min,
        "max": s.max,
        "step": 1 if s.type == "int" else (0.05 if s.type == "float" else None),
        "unit": s.unit,
        "choices": [{"value": c.value, "label": c.label} for c in s.choices] or None,
        "pattern": s.pattern,
        "max_length": s.max_length,
        "placeholder": s.placeholder or None,
        "depends_on": s.depends_on,
        "restart_required": s.restart_required,
        "env_var": s.env,
        "env_value": env_value,
        "link": s.link,
        "link_text": s.link_text,
    }


def schema(env_values: dict[str, Any] | None = None) -> dict:
    """The registry as JSON, grouped by section in display order."""
    return {
        "value_format": {
            "bool": '"1" on, "0" off',
            "int": "decimal string, in the setting's unit",
            "float": "decimal string, in the setting's unit",
            "empty": "an empty string means the default; for a setting with "
            "env_var it means follow that environment variable (env_value)",
            "secret": "reads return a mask ending in the last 4 characters; "
            "sending the mask back keeps the stored value, an empty string clears it",
            "depends_on": "the setting only matters while that setting is on "
            "(bool) or non-empty (anything else)",
        },
        "sections": [
            {
                "id": section.id,
                "title": section.title,
                "description": section.description,
                "settings": [
                    setting_schema(s, env_values) for s in SETTINGS if s.section == section.id
                ],
            }
            for section in SECTIONS
        ],
    }


def url_host(value: str) -> str:
    return urlsplit(value or "").hostname or ""


def is_private_host(host: str) -> bool:
    """True for this machine and private-network hosts."""
    host = (host or "").lower()
    if not host:
        return True
    if host == "localhost" or host.endswith(
        (".localhost", ".local", ".lan", ".internal", ".home.arpa")
    ):
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host
    return addr.is_loopback or addr.is_private or addr.is_link_local

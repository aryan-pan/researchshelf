import mimetypes
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from starlette.routing import Route

from . import (
    __version__,
    addons,
    alerts,
    backup,
    fts,
    inbox,
    mcp_http,
    notify,
    retractionwatch,
    semantic,
    server_settings,
    sync,
    texinstall,
    watch,
)
from .config import Settings, get_settings
from .jobs import JobManager
from .models import Base
from .routers import (
    admin,
    annotations,
    auth,
    bibliography,
    claims,
    data,
    evidence,
    libraries,
    manuscripts,
    me,
    notebook,
    notifications,
    papers,
    projects,
    review,
    search,
    shares,
)
from .routers import ai as ai_router
from .routers import alerts as alerts_router
from .routers import anchors as anchors_router
from .routers import journal as journal_router
from .routers import manuscript_history as manuscript_history_router
from .routers import reader as reader_router
from .routers import scholarly as scholarly_router
from .routers import semantic as semantic_router
from .routers import sso as sso_router
from .routers import study as study_router
from .routers import synthesis as synthesis_router

STATIC_DIR = (Path(__file__).parent / "static").resolve()

# What the web app's files are, stated here because Windows takes these from
# its registry, where another program may have made .js plain text; browsers
# then refuse to run it.
WEB_TYPES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".wasm": "application/wasm",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".json": "application/json",
}

PLACEHOLDER = """<!doctype html>
<title>ResearchShelf</title>
<h1>ResearchShelf</h1>
<p>API is running, but the web UI has not been built into this install.
Build it with <code>cd web && npm run build</code>, or explore the API at
<a href="/docs">/docs</a>.</p>
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    for extension, media_type in WEB_TYPES.items():
        mimetypes.add_type(media_type, extension)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    texinstall.home = addons.home = settings.data_dir / "tools"
    addons.activate()

    engine = create_engine(settings.database_url, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):
        # WAL lets reads proceed while a long import writes; busy_timeout
        # makes concurrent writers wait instead of failing with
        # "database is locked".
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=10000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()

    Base.metadata.create_all(engine)
    fts.ensure_fts(engine)

    app = FastAPI(title="ResearchShelf", version=__version__, lifespan=mcp_http.lifespan)
    app.state.settings = settings
    app.state.sessionmaker = sessionmaker(bind=engine, expire_on_commit=False)
    server_settings.bind(app.state.sessionmaker)
    app.state.jobs = JobManager(
        app.state.sessionmaker,
        history_size=server_settings.reader(app.state.sessionmaker, "job_history_size"),
    )
    sync.start_scheduler(app.state.sessionmaker)
    watch.start_scheduler(app.state.sessionmaker, settings)
    inbox.start_scheduler(app.state.sessionmaker)
    notify.start_scheduler(app.state.sessionmaker)
    backup.start_scheduler(app.state.sessionmaker, settings.data_dir)
    semantic.start_scheduler(app.state.sessionmaker, settings.data_dir)
    alerts.start_scheduler(app.state.sessionmaker)
    retractionwatch.start_scheduler(app.state.sessionmaker, settings.data_dir)

    app.include_router(auth.router)
    app.include_router(libraries.router)
    app.include_router(libraries.collections_router)
    app.include_router(me.router)
    app.include_router(papers.router)
    app.include_router(papers.attachments_router)
    app.include_router(papers.types_router)
    app.include_router(annotations.paper_router)
    app.include_router(annotations.router)
    app.include_router(admin.router)
    app.include_router(projects.router)
    app.include_router(manuscripts.router)
    app.include_router(search.router)
    app.include_router(evidence.router)
    app.include_router(shares.router)
    app.include_router(shares.public_router)
    app.include_router(claims.router)
    app.include_router(bibliography.router)
    app.include_router(notifications.router)
    app.include_router(data.router)
    app.include_router(notebook.router)
    app.include_router(notebook.paper_router)
    app.include_router(review.router)
    app.include_router(review.domains_router)
    app.include_router(semantic_router.router)
    app.include_router(manuscript_history_router.router)
    app.include_router(manuscript_history_router.styles_router)
    app.include_router(alerts_router.router)
    app.include_router(study_router.router)
    app.include_router(ai_router.router)
    app.include_router(reader_router.router)
    app.include_router(synthesis_router.router)
    app.include_router(scholarly_router.router)
    app.include_router(anchors_router.router)
    app.include_router(journal_router.router)
    app.include_router(sso_router.router)

    app.state.mcp, mcp_endpoint = mcp_http.build(app)
    if mcp_endpoint is not None:
        app.router.routes.append(Route(mcp_http.PATH, endpoint=mcp_endpoint))

    @app.get("/api/health", tags=["meta"])
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    if (STATIC_DIR / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            # An unmatched /api/* path is a bad request, not a page: without
            # this it would fall through to index.html and answer 200 HTML,
            # which hides typos from API clients and makes "is this endpoint
            # reachable?" tests silently pass.
            if path.startswith("api/"):
                raise HTTPException(status.HTTP_404_NOT_FOUND, "No such endpoint")
            file = STATIC_DIR / path
            if path and file.is_file() and file.resolve().is_relative_to(STATIC_DIR):
                if path == "sw.js":
                    # Browsers must see a new service worker on the next visit.
                    return FileResponse(file, headers={"Cache-Control": "no-cache"})
                if path.endswith(".webmanifest"):
                    return FileResponse(file, media_type="application/manifest+json")
                return FileResponse(file)
            return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    else:

        @app.get("/", response_class=HTMLResponse, include_in_schema=False)
        def index() -> str:
            return PLACEHOLDER

    return app


def run() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)

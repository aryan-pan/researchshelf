from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from . import __version__
from .config import Settings, get_settings
from .models import Base
from .routers import auth, libraries, papers

PLACEHOLDER = """<!doctype html>
<title>ResearchShelf</title>
<h1>ResearchShelf</h1>
<p>Self-hosted research paper library. The web UI is coming in Phase 2 —
for now, explore the API at <a href="/docs">/docs</a>.</p>
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    engine = create_engine(settings.database_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)

    app = FastAPI(title="ResearchShelf", version=__version__)
    app.state.settings = settings
    app.state.sessionmaker = sessionmaker(bind=engine, expire_on_commit=False)

    app.include_router(auth.router)
    app.include_router(libraries.router)
    app.include_router(papers.router)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index() -> str:
        return PLACEHOLDER

    @app.get("/api/health", tags=["meta"])
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    return app


def run() -> None:
    import uvicorn

    uvicorn.run(create_app(), host="0.0.0.0", port=8340)

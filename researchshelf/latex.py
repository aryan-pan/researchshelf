"""In-browser LaTeX: compile manuscripts server-side, Overleaf-style.

The compiler is whatever the server has — tectonic (recommended: one
binary, fetches packages on demand), latexmk, or a bare pdflatex+bibtex
loop — detected in that order. Each compile runs in a scratch directory
containing exactly two files: the manuscript and references.bib, generated
from every library the *compiling user* can access, so ``\\cite{<citekey>}``
works with the citekeys ResearchShelf shows on their paper pages. Shell
escape stays disabled; compiles get a hard timeout.
"""

import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import select
from sqlalchemy.orm import Session

from .bibtex import _citekey, library_to_bibtex
from .models import Library, LibraryMember, Manuscript, Paper, User

MANUSCRIPTS_DIR = "manuscripts"
COMPILE_TIMEOUT = 180
LOG_TAIL_CHARS = 6_000
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_FILES = 40

# TeX Live reports absent packages/files like this; tectonic fetches
# packages on demand so the pattern rarely fires there.
_MISSING_FILE_RE = re.compile(
    r"! LaTeX Error: File `([^']+)' not found|! I can't find file `([^']+)'"
)

# pdflatex/latexmk refuse characters their font encoding doesn't know;
# tectonic (XeTeX-era Unicode) never hits this.
_UNSUPPORTED_CHAR_RE = re.compile(r"Unicode character (.) \(U\+[0-9A-Fa-f]+\)")


def files_dir(data_dir: Path, manuscript_id: int) -> Path:
    return data_dir / MANUSCRIPTS_DIR / f"ms-{manuscript_id}"


def safe_project_filename(name: str) -> str:
    """Uploaded project files keep their extension (figures, .sty, .cls,
    .tex, .bib) but never traverse paths."""
    name = Path(name or "file").name
    name = re.sub(r"[^\w.\- ]", "_", name).strip().lstrip(".")
    return name[:150] or "file"


def missing_files(log: str) -> list[str]:
    return sorted(
        {a or b for a, b in _MISSING_FILE_RE.findall(log) if (a or b)}
    )


def unsupported_characters(log: str) -> list[str]:
    """Characters this engine can't typeset, named so the UI can point at
    them instead of showing a raw TeX error."""
    return sorted(set(_UNSUPPORTED_CHAR_RE.findall(log)))

TEMPLATE = r"""\documentclass{article}
\usepackage[utf8]{inputenc}
\usepackage{natbib}

\title{%s}
\author{}
\date{\today}

\begin{document}
\maketitle

\section{Introduction}
Cite anything on your shelf: pick a paper with the Cite button and a
\verb|\cite{...}| lands here. The bibliography below is generated from
your libraries at compile time.

\bibliographystyle{plainnat}
\bibliography{references}
\end{document}
"""


def detect_engine() -> str | None:
    for engine in ("tectonic", "latexmk", "pdflatex"):
        if shutil.which(engine):
            return engine
    return None


def _accessible_papers(db: Session, owner: User) -> list[Paper]:
    """Papers from every library the owner can see, in a stable order so
    citekey collision suffixes never move between compiles."""
    if owner.is_admin:
        library_ids = list(db.scalars(select(Library.id).order_by(Library.id)))
    else:
        library_ids = list(
            db.scalars(
                select(LibraryMember.library_id)
                .where(LibraryMember.user_id == owner.id)
                .order_by(LibraryMember.library_id)
            )
        )
    if not library_ids:
        return []
    return db.scalars(
        select(Paper)
        .where(Paper.library_id.in_(library_ids))
        .order_by(Paper.library_id, Paper.id)
    ).all()


def build_bibliography(db: Session, owner: User) -> str:
    return library_to_bibtex(_accessible_papers(db, owner))


def papers_with_citekeys(db: Session, owner: User) -> list[tuple[Paper, str]]:
    """Every paper this owner can cite, paired with the citekey the generated
    bibliography gives it. The single source of citekeys for both editors."""
    used: set[str] = set()
    return [(p, _citekey(p, used)) for p in _accessible_papers(db, owner)]


def citekey_map(db: Session, owner: User) -> dict[int, str]:
    """paper id → the citekey it gets in this owner's bibliography."""
    return {p.id: key for p, key in papers_with_citekeys(db, owner)}


def _run(cmd: list[str], cwd: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, timeout=COMPILE_TIMEOUT
    )


def compile_manuscript(
    db: Session,
    manuscript: Manuscript,
    data_dir: Path,
    source: str | None = None,
    author: User | None = None,
) -> dict:
    """Compile to PDF. Returns {ok, log} — LaTeX errors are a normal
    outcome reported in the log, not a job failure. ``source`` overrides the
    stored document, which is how rich-text manuscripts compile: their
    Markdown is converted to LaTeX and run through this same path."""
    engine = detect_engine()
    if engine is None:
        raise RuntimeError(
            "No LaTeX engine on the server. Install tectonic (recommended — "
            "a single binary from tectonic-typesetting.github.io) or TeX "
            "Live (latexmk/pdflatex) and restart."
        )
    # The bibliography is built from whoever asked for the compile, not the
    # manuscript's owner. A project collaborator can edit a shared manuscript,
    # so building from the owner let them write \nocite{*} and read back the
    # metadata of every library the owner belongs to. This also matches the
    # cite picker, which already offers the requesting user's own citekeys.
    owner = author or db.get(User, manuscript.owner_id)
    log = ""
    with TemporaryDirectory(prefix="researchshelf-latex-") as tmp:
        # Project files first (figures, .sty/.cls, extra .tex, .bib) —
        # then main.tex from the editor always wins, and the generated
        # bibliography steps aside for an uploaded references.bib.
        project_dir = files_dir(data_dir, manuscript.id)
        if project_dir.is_dir():
            for file in project_dir.iterdir():
                if file.is_file():
                    shutil.copyfile(file, Path(tmp) / file.name)
        (Path(tmp) / "main.tex").write_text(
            manuscript.content if source is None else source, encoding="utf-8"
        )
        if not (project_dir / "references.bib").is_file():
            (Path(tmp) / "references.bib").write_text(
                build_bibliography(db, owner), encoding="utf-8"
            )
        try:
            if engine == "tectonic":
                proc = _run(["tectonic", "--keep-logs", "main.tex"], tmp)
                log = proc.stderr + proc.stdout
            elif engine == "latexmk":
                proc = _run(
                    ["latexmk", "-pdf", "-interaction=nonstopmode",
                     "-no-shell-escape", "main.tex"],
                    tmp,
                )
                log = proc.stdout + proc.stderr
            else:  # bare pdflatex + bibtex loop
                args = ["pdflatex", "-interaction=nonstopmode", "-no-shell-escape", "main.tex"]
                proc = _run(args, tmp)
                log = proc.stdout
                if proc.returncode == 0:
                    _run(["bibtex", "main"], tmp)  # no \cite yet is fine
                    _run(args, tmp)
                    proc = _run(args, tmp)
                    log = proc.stdout
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Compile timed out after {COMPILE_TIMEOUT}s."
            ) from exc

        log_file = Path(tmp) / "main.log"
        if log_file.is_file():
            log = log_file.read_text(encoding="utf-8", errors="replace")
        pdf = Path(tmp) / "main.pdf"
        ok = proc.returncode == 0 and pdf.is_file()

        dest_dir = data_dir / MANUSCRIPTS_DIR
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / f"ms-{manuscript.id}.log").write_text(
            log[-LOG_TAIL_CHARS * 4 :], encoding="utf-8"
        )
        if ok:
            shutil.copyfile(pdf, dest_dir / f"ms-{manuscript.id}.pdf")
            manuscript.compiled_at = datetime.now(timezone.utc)
            db.commit()

    return {
        "ok": ok,
        "engine": engine,
        "log_tail": log[-LOG_TAIL_CHARS:],
        "missing_files": missing_files(log),
        "unsupported_characters": unsupported_characters(log),
    }

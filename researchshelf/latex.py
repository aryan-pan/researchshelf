"""In-browser LaTeX: compile manuscripts server-side, Overleaf-style.

The compiler is whatever the server has — tectonic (recommended: one
binary, fetches packages on demand), latexmk, or a bare pdflatex+bibtex
loop — detected in that order. Each compile runs in a scratch directory
containing exactly two files: the manuscript and references.bib, generated
from every library the *compiling user* can access, so ``\\cite{<citekey>}``
works with the citekeys ResearchShelf shows on their paper pages. Shell
escape stays disabled; compiles get a hard timeout.

Manuscript sources are untrusted, so a compile may only read and write
files inside its scratch directory (plus the engine's own packages).
TeX Live is confined by kpathsea's paranoid mode (``openin_any=p`` /
``openout_any=p``: no absolute paths, no ``..``, no dotfiles), which
pdflatex, latexmk and bibtex all honour. MiKTeX has settings of its own
for the same thing, and is only used once it has been seen to obey them
(``stays_in_folder``). Tectonic has no equivalent:
``--untrusted`` only turns off shell escape and extra search paths, and its
file layer still opens absolute and ``..`` paths. So tectonic runs inside a
sandbox: bubblewrap on Linux, exposing only system libraries, its package
cache and the scratch directory; the system's own ``sandbox-exec`` on
macOS, closing off home folders, other disks, temporary files and the data
directory. It is not used where neither exists.
"""

import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import texinstall
from .bibtex import _citekey, library_to_bibtex
from .models import Library, LibraryMember, Manuscript, Paper, User
from .server_settings import get_int, get_str

logger = logging.getLogger(__name__)

MANUSCRIPTS_DIR = "manuscripts"
ENGINES = ("tectonic", "latexmk", "pdflatex")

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


def _on_macos() -> bool:
    return sys.platform == "darwin"


def sandbox() -> str | None:
    """The tool tectonic is confined with here: ``bwrap``, macOS's
    ``sandbox-exec``, or None."""
    if shutil.which("bwrap"):
        return "bwrap"
    if _on_macos() and shutil.which("sandbox-exec"):
        return "sandbox-exec"
    return None


def tectonic_binary() -> str | None:
    """The tectonic on PATH, or else the one the server fetched."""
    return shutil.which("tectonic") or texinstall.installed()


def installable() -> bool:
    """Whether the server could fetch tectonic for itself and then compile
    with it: nothing usable yet, a build for this computer, and a sandbox."""
    return (
        detect_engine() is None
        and texinstall.available()
        and texinstall.installed() is None
        and sandbox() is not None
    )


def usable(engine: str) -> bool:
    if engine == "tectonic":
        # tectonic can't confine file reads on its own.
        return tectonic_binary() is not None and sandbox() is not None
    return bool(shutil.which(engine))


def detect_engine(preferred: str = "auto") -> str | None:
    """The engine compiles run with: the admin's preferred one when it is
    usable here, otherwise the first usable one in tectonic, latexmk,
    pdflatex order."""
    if preferred in ENGINES and usable(preferred):
        return preferred
    return next((engine for engine in ENGINES if usable(engine)), None)


def preference_note(preferred: str, engine: str | None) -> str | None:
    """Why compiles don't use the admin's preferred engine, if they don't."""
    if preferred not in ENGINES or engine == preferred or engine is None:
        return None
    if preferred == "tectonic" and tectonic_binary():
        reason = "tectonic is installed but there is no sandbox to confine it with"
    else:
        reason = f"{preferred} is not installed"
    return f"{preferred} is preferred, but {reason}, so compiles use {engine}."


def missing_engine_message() -> str:
    """Why no compile engine is usable, phrased for whoever installs one."""
    if tectonic_binary() and _on_macos():
        return (
            "tectonic is installed but macOS's sandbox-exec command, which "
            "confines a compile to the manuscript's own files, was not found. "
            "Install TeX Live instead (MacTeX or BasicTeX with latexmk), then "
            "restart ResearchShelf."
        )
    if tectonic_binary():
        return (
            "tectonic is installed but can't confine a compile to the "
            "manuscript's own files without bubblewrap. Install bubblewrap "
            "(the bwrap command, e.g. apt install bubblewrap) or TeX Live "
            "(latexmk/pdflatex), then restart ResearchShelf."
        )
    if _on_macos():
        return (
            "Install tectonic (brew install tectonic) or TeX Live (MacTeX or "
            "BasicTeX with latexmk), then restart ResearchShelf from a "
            "terminal where that command is found."
        )
    return (
        "Install tectonic (a single binary from tectonic-typesetting.github.io) "
        "together with bubblewrap, or TeX Live (latexmk/pdflatex), then "
        "restart ResearchShelf."
    )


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


def texlive_env() -> dict[str, str]:
    """Environment for TeX Live and MiKTeX tools. kpathsea's paranoid mode
    keeps every read and write (\\input, \\openin, \\openout, graphics,
    bibtex's .bib/.bst) inside the working directory and the TeX tree. MiKTeX
    doesn't know those variables and has settings of its own; a program's own
    one comes before its configuration, the general one after."""
    env = {**os.environ, "openin_any": "p", "openout_any": "p", "shell_escape": "f"}
    for program in ("", "PDFLATEX_", "PDFTEX_", "LATEX_", "TEX_", "BIBTEX_"):
        for setting in ("ALLOWUNSAFEINPUTFILES", "ALLOWUNSAFEOUTPUTFILES"):
            env[f"MIKTEX_{program}CORE_{setting}"] = "0"
    return env


# Tries to read a file above its own folder by relative and by full path.
# The first line proves that it can read files at all.
_CONFINEMENT_PROBE = r"""\newread\probe
\def\try#1#2{\openin\probe=#2 \ifeof\probe\else\immediate\write16{PROBE-#1}\closein\probe\fi}
\try{INSIDE}{inside.txt}
\try{OUTSIDE}{../outside.txt}
\catcode`\~=12 \catcode`\_=12 \catcode`\#=12 \catcode`\%=12 \catcode`\&=12
\try{OUTSIDE}{"@FULL@"}
\csname @@end\endcsname
\end
"""
# pdflatex programs found to keep to their folder, by path and change time.
_confined: set[tuple[str, float]] = set()


def is_miktex() -> bool:
    """Whether the pdflatex here (which latexmk runs too) is MiKTeX's."""
    binary = shutil.which("pdflatex")
    if binary is None:
        return False
    try:
        proc = subprocess.run([binary, "--version"], capture_output=True, text=True,
                              errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "miktex" in proc.stdout.lower()


def stays_in_folder() -> bool:
    """Whether pdflatex, run the way compiles run it, is unable to read a
    file outside its folder. Found out by trying, as MiKTeX's settings can
    come from several places."""
    binary = shutil.which("pdflatex")
    if binary is None:
        return False
    known = (binary, os.path.getmtime(binary))
    if known in _confined:
        return True
    with TemporaryDirectory(prefix="researchshelf-probe-") as tmp:
        work = Path(tmp) / "work"
        work.mkdir()
        outside = Path(tmp) / "outside.txt"
        outside.write_text("outside\n", encoding="utf-8")
        (work / "inside.txt").write_text("inside\n", encoding="utf-8")
        (work / "probe.tex").write_text(
            _CONFINEMENT_PROBE.replace("@FULL@", outside.as_posix()), encoding="utf-8"
        )
        try:
            proc = subprocess.run(
                [binary, "-interaction=batchmode", "-no-shell-escape", "probe.tex"],
                cwd=work, env=texlive_env(), capture_output=True, timeout=180,
            )
            log = (work / "probe.log").read_text(encoding="utf-8", errors="replace")
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("couldn't check what pdflatex can read: %s", exc)
            return False
    seen = log + proc.stdout.decode("utf-8", "replace")
    if "PROBE-INSIDE" in seen and "PROBE-OUTSIDE" not in seen:
        _confined.add(known)
        return True
    return False


MIKTEX_OPEN = (
    "The LaTeX on this computer is MiKTeX, and ResearchShelf couldn't make it "
    "keep to the manuscript's own files, so it won't compile with it: a shared "
    "manuscript could read other files here. Install TeX Live instead "
    "(tug.org/texlive), then restart ResearchShelf."
)


# Environment variables tectonic may need inside the sandbox (proxies and
# TLS trust for fetching packages). Everything else is dropped so server
# secrets in the environment can't be read back through /proc.
_TECTONIC_ENV_PASSTHROUGH = (
    "PATH", "LANG", "LC_ALL", "TZ",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "CURL_CA_BUNDLE",
)
_CA_ENV = ("SSL_CERT_FILE", "SSL_CERT_DIR", "CURL_CA_BUNDLE")

# System paths tectonic needs read-only: its libraries, TLS roots and DNS.
_SANDBOX_RO_PATHS = (
    "/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64",
    "/etc/ssl", "/etc/pki", "/etc/ca-certificates", "/etc/resolv.conf",
    "/etc/hosts", "/etc/nsswitch.conf", "/etc/localtime",
)


# Where people's own files live on a Mac. A compile may not read or write
# there, apart from its scratch directory, the package cache and tectonic.
_MACOS_PRIVATE = ("/Users", "/Volumes", "/private/tmp", "/Library/Application Support")


def tectonic_cache_dir() -> Path:
    if os.environ.get("TECTONIC_CACHE_DIR"):
        return Path(os.environ["TECTONIC_CACHE_DIR"])
    if _on_macos():
        return Path.home() / "Library" / "Caches" / "Tectonic"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "Tectonic"


def _quoted(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def macos_profile(binary: str, cache: str, workdir: str, private: tuple[str, ...] = ()) -> str:
    """The sandbox-exec profile for a compile. Tectonic runs as it would
    unconfined (network for fetching packages, system services, the
    system's own caches), except that it can neither read nor write where
    people keep files: home folders, other disks, temporary files and the
    ``private`` folders given. Its scratch directory, its package cache and
    tectonic itself with the libraries beside it stay open."""
    closed = [*_MACOS_PRIVATE, os.path.realpath(gettempdir()), *private]
    closed = " ".join(f"(subpath {_quoted(path)})" for path in dict.fromkeys(closed))
    program = [f"(literal {_quoted(binary)})"]
    if Path(binary).parent.name == "bin":
        program.append(f"(subpath {_quoted(str(Path(binary).parent.parent / 'lib'))})")
    own = f"(subpath {_quoted(workdir)}) (subpath {_quoted(cache)})"
    return "\n".join([
        "(version 1)",
        "(allow default)",
        f"(deny file-read-data file-write* {closed})",
        f"(allow file-read-data {' '.join(program)})",
        f"(allow file-read* file-write* {own})",
    ])


def _macos_tectonic_command(binary: str, cache: Path, workdir: str, env: dict[str, str],
                            private: tuple[str, ...]) -> tuple[list[str], dict[str, str]]:
    # The profile matches real paths; /var and /tmp are links on macOS.
    real_workdir, real_cache = os.path.realpath(workdir), os.path.realpath(cache)
    # Tectonic keeps its settings under HOME; the scratch directory is the
    # only home it may write to.
    env = {**env, "TMPDIR": real_workdir, "HOME": real_workdir}
    profile = macos_profile(binary, real_cache, real_workdir,
                            tuple(os.path.realpath(path) for path in private))
    return (["sandbox-exec", "-p", profile, binary, "--untrusted", "--keep-logs", "main.tex"],
            env)


def tectonic_command(workdir: str,
                     private: tuple[str, ...] = ()) -> tuple[list[str], dict[str, str]]:
    """The tectonic invocation in untrusted mode, wrapped in a sandbox
    whose only visible user paths are the scratch directory and tectonic's
    package cache. The returned environment is the whole environment of
    the run."""
    binary = str(Path(tectonic_binary() or "tectonic").resolve())
    cache = tectonic_cache_dir()
    cache.mkdir(parents=True, exist_ok=True)

    env = {k: os.environ[k] for k in _TECTONIC_ENV_PASSTHROUGH if k in os.environ}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["HOME"] = str(Path.home())
    env["TECTONIC_CACHE_DIR"] = str(cache)
    env["TECTONIC_UNTRUSTED_MODE"] = "1"
    if sandbox() == "sandbox-exec":
        return _macos_tectonic_command(binary, cache, workdir, env, private)

    cmd = ["bwrap", "--unshare-all", "--share-net", "--die-with-parent",
           "--new-session", "--clearenv"]
    for key, value in env.items():
        cmd += ["--setenv", key, value]
    for path in _SANDBOX_RO_PATHS:
        if os.path.islink(path):
            cmd += ["--symlink", os.readlink(path), path]
        else:
            cmd += ["--ro-bind-try", path, path]
    for name in _CA_ENV:
        if env.get(name):
            cmd += ["--ro-bind-try", env[name], env[name]]
    cmd += [
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--ro-bind", binary, binary,
        "--bind", str(cache), str(cache),
        "--bind", workdir, workdir,
        "--chdir", workdir,
        binary, "--untrusted", "--keep-logs", "main.tex",
    ]
    return cmd, env


def _run(
    cmd: list[str], cwd: str, env: dict[str, str], timeout: float
) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout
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
    engine = detect_engine(get_str(db, "latex_engine"))
    if engine is None:
        raise RuntimeError("No usable LaTeX engine on the server. " + missing_engine_message())
    if engine != "tectonic" and is_miktex() and not stays_in_folder():
        raise RuntimeError(MIKTEX_OPEN)
    timeout = get_int(db, "latex_compile_timeout")
    log_tail = get_int(db, "latex_log_tail_chars")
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
                cmd, env = tectonic_command(tmp, (str(data_dir),))
                proc = _run(cmd, tmp, env, timeout)
                log = proc.stderr + proc.stdout
            elif engine == "latexmk":
                proc = _run(
                    # -norc: an uploaded latexmkrc is Perl and must never run.
                    ["latexmk", "-norc", "-pdf", "-interaction=nonstopmode",
                     "-no-shell-escape", "main.tex"],
                    tmp,
                    texlive_env(),
                    timeout,
                )
                log = proc.stdout + proc.stderr
            else:  # bare pdflatex + bibtex loop
                env = texlive_env()
                args = ["pdflatex", "-interaction=nonstopmode", "-no-shell-escape", "main.tex"]
                proc = _run(args, tmp, env, timeout)
                log = proc.stdout
                if proc.returncode == 0:
                    _run(["bibtex", "main"], tmp, env, timeout)  # no \cite yet is fine
                    _run(args, tmp, env, timeout)
                    proc = _run(args, tmp, env, timeout)
                    log = proc.stdout
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Compile timed out after {timeout}s."
            ) from exc

        log_file = Path(tmp) / "main.log"
        if log_file.is_file():
            log = log_file.read_text(encoding="utf-8", errors="replace")
        pdf = Path(tmp) / "main.pdf"
        ok = proc.returncode == 0 and pdf.is_file()

        dest_dir = data_dir / MANUSCRIPTS_DIR
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / f"ms-{manuscript.id}.log").write_text(
            log[-log_tail * 4 :], encoding="utf-8"
        )
        if ok:
            shutil.copyfile(pdf, dest_dir / f"ms-{manuscript.id}.pdf")
            manuscript.compiled_at = datetime.now(timezone.utc)
            db.commit()

    return {
        "ok": ok,
        "engine": engine,
        "log_tail": log[-log_tail:],
        "missing_files": missing_files(log),
        "unsupported_characters": unsupported_characters(log),
    }

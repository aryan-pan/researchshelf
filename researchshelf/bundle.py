"""Submission bundles: a manuscript's source as a zip for arXiv or a
journal's submission system (main.tex, the bibliography, the compiled
main.bbl, project files), with preflight checks for what such systems
reject: missing figures and inputs, an absent .bbl, odd file names, size."""

import io
import re
import zipfile
from pathlib import Path

from .latex import MANUSCRIPTS_DIR, files_dir

MAX_BYTES = 50 * 1024 * 1024
_INCLUDE = re.compile(
    r"\\(includegraphics|input|include|subfile)\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}")
_GRAPHIC_EXTS = (".pdf", ".png", ".jpg", ".jpeg", ".eps")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9._\-+]+$")
_COMMENT = re.compile(r"(?<!\\)(?:\\\\)*(%)")
_VERBATIM_BEGIN = re.compile(r"\\begin\{(verbatim|lstlisting|minted|comment)\}")
_VERBATIM_END = re.compile(r"\\end\{(verbatim|lstlisting|minted|comment)\}")


def bbl_path(data_dir: Path, manuscript_id: int) -> Path:
    return data_dir / MANUSCRIPTS_DIR / f"ms-{manuscript_id}.bbl"


def strip_comments(tex: str) -> str:
    """Drop LaTeX comments: a line that is only a comment goes, a trailing
    comment shrinks to a bare % (which keeps the line-end behaviour).
    Escaped \\% and verbatim-like environments are left alone."""
    out, verbatim = [], False
    for line in tex.splitlines(keepends=True):
        if _VERBATIM_BEGIN.search(line):
            verbatim = True
        if verbatim:
            out.append(line)
            if _VERBATIM_END.search(line):
                verbatim = False
            continue
        match = _COMMENT.search(line)
        if match is None:
            out.append(line)
            continue
        code = line[: match.start(1)]
        if code.strip():
            out.append(code.rstrip(" \t") + "%\n")
    return "".join(out)


def contents(tex: str, data_dir: Path, manuscript_id: int, bibliography: str,
             own_bib: bool) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    project = files_dir(data_dir, manuscript_id)
    if project.is_dir():
        for file in sorted(project.iterdir()):
            if file.is_file():
                files[file.name] = file.read_bytes()
    files["main.tex"] = tex.encode()
    if not own_bib:
        files["references.bib"] = bibliography.encode()
    bbl = bbl_path(data_dir, manuscript_id)
    if bbl.is_file():
        files["main.bbl"] = bbl.read_bytes()
    return files


def check(tex: str, files: dict[str, bytes]) -> list[dict]:
    """Problems a submission system would raise: [{level, message}]."""
    warnings = []
    names = set(files)
    for command, raw in _INCLUDE.findall(tex):
        for target in (t.strip() for t in raw.split(",")):
            if not target or "#" in target:
                continue
            base = target.split("/")[-1]
            if command == "includegraphics":
                found = base in names or any(base + ext in names for ext in _GRAPHIC_EXTS)
            else:
                found = base in names or base + ".tex" in names
            if not found:
                warnings.append({"level": "error",
                                 "message": f"\\{command}{{{target}}}: no such file in the bundle."})
            elif "/" in target:
                warnings.append({"level": "warn", "message": (
                    f"\\{command}{{{target}}} points into a folder; the bundle is flat, "
                    f"so write it as {{{base}}}.")})
    if re.search(r"\\bibliography\s*\{", tex) and "main.bbl" not in names:
        warnings.append({"level": "warn", "message": (
            "No compiled bibliography (main.bbl): arXiv doesn't run BibTeX. Compile the "
            "manuscript once, then download again.")})
    for name in sorted(names):
        if not _SAFE_NAME.match(name):
            warnings.append({"level": "warn", "message": (
                f"“{name}”: spaces or unusual characters in file names often break "
                "submission systems.")})
    total = sum(len(b) for b in files.values())
    if total > MAX_BYTES:
        warnings.append({"level": "warn", "message": (
            f"The bundle is {total / 1e6:.0f} MB; arXiv's limit is 50 MB. Shrink the figures.")})
    return warnings


def zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in sorted(files.items()):
            zf.writestr(name, data)
    return buf.getvalue()

"""OCR fallback for scanned PDFs that carry no extractable text.

Rasterizes each page (via ``pdf2image``, which shells out to poppler's
``pdftoppm``) and runs Tesseract over the images (``pytesseract``). Both
the Python packages (the ``ocr`` extra) and the ``tesseract``/poppler
system binaries are optional — availability is checked at runtime and a
missing piece raises a friendly, actionable ``RuntimeError`` instead of
crashing the job.

The recognized text is written to a sidecar file under the server's data
directory (derived data, deleted with its row) and indexed into full-text
search through the same `fts` helpers as born-digital PDFs, so search and
snippets behave identically either way.
"""

import logging
import shutil
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import bibliography, fts
from .models import Paper, PaperOcr

logger = logging.getLogger(__name__)

OCR_DIR = "ocr"
MAX_PAGES = 200  # guards runaway jobs on huge scanned volumes
MIN_CHARS = 40  # below this, treat the OCR result as "nothing readable"


def ocr_available() -> tuple[bool, str]:
    """(True, "") if OCR can run on this server; otherwise (False, a
    message an admin can act on without reading source code)."""
    try:
        import pdf2image  # noqa: F401
        import pytesseract  # noqa: F401
    except ImportError:
        return False, (
            "OCR needs the ocr extra on the server: pip install "
            "'researchshelf[ocr]' (plus the tesseract-ocr and poppler-utils "
            "system packages)."
        )
    if shutil.which("tesseract") is None:
        return False, (
            "OCR needs the tesseract-ocr system package. Install it (e.g. "
            "`apt install tesseract-ocr poppler-utils` on Debian/Ubuntu) and "
            "restart the server."
        )
    if shutil.which("pdftoppm") is None:
        return False, (
            "OCR needs the poppler-utils system package (used to rasterize "
            "PDF pages). Install it (e.g. `apt install poppler-utils`) and "
            "restart the server."
        )
    return True, ""


def _ocr_pdf_text(pdf_path: Path) -> str:
    import pdf2image
    import pytesseract

    images = pdf2image.convert_from_path(pdf_path, dpi=200)
    chunks = [pytesseract.image_to_string(image) for image in images[:MAX_PAGES]]
    return "\n".join(chunks)


def _store_ocr_text(db: Session, paper: Paper, text: str, data_dir: Path) -> dict:
    cleaned = fts.scrub(text)
    if len(cleaned.strip()) < MIN_CHARS:
        raise RuntimeError(
            "OCR ran but found no readable text in this PDF — it may be a "
            "blank scan or too low-resolution to recognize."
        )

    rel_path = f"{OCR_DIR}/paper-{paper.id}.txt"
    dest = data_dir / rel_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(cleaned, encoding="utf-8")

    fts.index_paper(db, paper.id, cleaned)
    bibliography.remove(db, paper.id)

    record = db.scalar(select(PaperOcr).where(PaperOcr.paper_id == paper.id))
    if record is None:
        record = PaperOcr(paper_id=paper.id)
        db.add(record)
    elif record.file_path != rel_path:
        (data_dir / record.file_path).unlink(missing_ok=True)
    record.file_path = rel_path
    record.char_count = len(cleaned)
    db.commit()
    return {"paper_id": paper.id, "char_count": len(cleaned)}


def run_ocr(db: Session, paper: Paper, data_dir: Path) -> dict:
    """OCR a single paper's PDF and index the result for full-text search.
    Raises RuntimeError with a user-facing message on any expected
    failure (no PDF, OCR unavailable, nothing recognized)."""
    ok, reason = ocr_available()
    if not ok:
        raise RuntimeError(reason)
    if not paper.file_path:
        raise RuntimeError("This paper has no PDF to OCR.")
    pdf_path = Path(paper.library.folder_path) / paper.file_path
    if not pdf_path.is_file():
        raise RuntimeError("File missing from the library folder.")

    text = _ocr_pdf_text(pdf_path)
    return _store_ocr_text(db, paper, text, data_dir)


def run_library_ocr(db: Session, library_id: int, data_dir: Path) -> dict:
    """OCR every paper in the library that has a PDF but no full-text
    index entry yet (i.e. nothing extracted and no prior OCR)."""
    ok, reason = ocr_available()
    if not ok:
        raise RuntimeError(reason)

    indexed = fts.indexed_paper_ids(db)
    papers = db.scalars(select(Paper).where(Paper.library_id == library_id)).all()
    processed, skipped, errors = 0, 0, []
    for paper in papers:
        if paper.id in indexed or not paper.file_path:
            skipped += 1
            continue
        pdf_path = Path(paper.library.folder_path) / paper.file_path
        if not pdf_path.is_file():
            errors.append(f"{paper.title or paper.file_path}: file missing")
            continue
        try:
            text = _ocr_pdf_text(pdf_path)
            _store_ocr_text(db, paper, text, data_dir)
            processed += 1
        except Exception as exc:
            # Leave the session usable for the remaining papers — without this
            # one failure turns every later paper into a PendingRollbackError
            # while its sidecar is already on disk.
            db.rollback()
            logger.warning("library OCR failed for paper %s: %s", paper.id, exc)
            errors.append(f"{paper.title or paper.file_path}: {exc}")

    return {"processed": processed, "skipped": skipped, "errors": errors}


def delete_ocr(db: Session, paper: Paper, data_dir: Path) -> None:
    record = db.scalar(select(PaperOcr).where(PaperOcr.paper_id == paper.id))
    if record is None:
        return
    (data_dir / record.file_path).unlink(missing_ok=True)
    db.delete(record)
    bibliography.remove(db, paper.id)
    fts.index_paper(db, paper.id, "")
    db.commit()

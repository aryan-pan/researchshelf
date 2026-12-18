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

from . import addons, bibliography, fts, readerview
from .models import Paper, PaperOcr
from .server_settings import get_bool, get_int, get_str
from .settings_registry import default_value

logger = logging.getLogger(__name__)

OCR_DIR = "ocr"
MAX_PAGES = default_value("ocr_max_pages")  # guards runaway jobs on huge scanned volumes
MIN_CHARS = default_value("ocr_min_chars")  # below this, "nothing readable"
DISABLED = (
    "OCR is turned off on this server. An admin can turn it on under "
    "Settings → Server → Scanned PDFs (OCR)."
)


def engine() -> str | None:
    """What reads scanned pages here: ``tesseract`` (the ocr extra with the
    tesseract and poppler programs), the copy the server installed for
    itself (``rapidocr``), or None."""
    try:
        import pdf2image  # noqa: F401
        import pytesseract  # noqa: F401
    except ImportError:
        pass
    else:
        if shutil.which("tesseract") and shutil.which("pdftoppm"):
            return "tesseract"
    return "rapidocr" if addons.installed("ocr") else None


def ocr_available() -> tuple[bool, str]:
    """(True, "") if OCR can run on this server; otherwise (False, a
    message an admin can act on without reading source code)."""
    if engine() is not None:
        return True, ""
    return False, (
        "OCR isn't installed on the server. An admin can install it from "
        "Settings → Overview."
    )


def readiness(db: Session) -> tuple[bool, str]:
    """Can members run OCR right now: switched on by the admin and
    installed on the server. One definition for the endpoints and the setup
    checklist."""
    if not get_bool(db, "ocr_enabled"):
        return False, DISABLED
    return ocr_available()


def options(db: Session) -> dict:
    """Recognition options from the admin's settings, read when OCR runs."""
    return {
        "languages": get_str(db, "ocr_languages") or "eng",
        "max_pages": get_int(db, "ocr_max_pages"),
        "dpi": get_int(db, "ocr_dpi"),
    }


def _rapidocr_text(pdf_path: Path, max_pages: int, dpi: int) -> str:
    import pypdfium2
    from rapidocr import RapidOCR

    reader = RapidOCR()
    document = pypdfium2.PdfDocument(str(pdf_path))
    pages = []
    try:
        for index in range(min(len(document), max_pages)):
            image = document[index].render(scale=dpi / 72).to_numpy()
            pages.append("\n".join(reader(image).txts or ()))
    finally:
        document.close()
    return "\n".join(pages)


def _ocr_pdf_text(
    pdf_path: Path, languages: str = "eng", max_pages: int = MAX_PAGES, dpi: int = 200
) -> str:
    if engine() == "rapidocr":
        return _rapidocr_text(pdf_path, max_pages, dpi)
    import pdf2image
    import pytesseract

    images = pdf2image.convert_from_path(pdf_path, dpi=dpi, first_page=1, last_page=max_pages)
    chunks = [pytesseract.image_to_string(image, lang=languages) for image in images[:max_pages]]
    return "\n".join(chunks)


def _store_ocr_text(db: Session, paper: Paper, text: str, data_dir: Path) -> dict:
    cleaned = fts.scrub(text, get_int(db, "fts_max_chars"))
    if len(cleaned.strip()) < get_int(db, "ocr_min_chars"):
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
    readerview.remove_paper(data_dir, paper.id)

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
    ok, reason = readiness(db)
    if not ok:
        raise RuntimeError(reason)
    if not paper.file_path:
        raise RuntimeError("This paper has no PDF to OCR.")
    pdf_path = Path(paper.library.folder_path) / paper.file_path
    if not pdf_path.is_file():
        raise RuntimeError("File missing from the library folder.")

    text = _ocr_pdf_text(pdf_path, **options(db))
    return _store_ocr_text(db, paper, text, data_dir)


def run_library_ocr(db: Session, library_id: int, data_dir: Path) -> dict:
    """OCR every paper in the library that has a PDF but no full-text
    index entry yet (i.e. nothing extracted and no prior OCR)."""
    ok, reason = readiness(db)
    if not ok:
        raise RuntimeError(reason)

    opts = options(db)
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
            text = _ocr_pdf_text(pdf_path, **opts)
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
    readerview.remove_paper(data_dir, paper.id)
    db.commit()

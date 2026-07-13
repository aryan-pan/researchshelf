"""Reference extraction via a GROBID sidecar.

GROBID (https://github.com/kermitt2/grobid) parses a PDF's bibliography into
structured TEI. When an admin sets its URL in server settings, citation
refresh can extract references straight from the files — fully offline, and
covering papers Semantic Scholar doesn't know.
"""

import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

TEI = "{http://www.tei-c.org/ns/1.0}"
ARXIV_RE = re.compile(r"(\d{4}\.\d{4,5})")
YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")


def extract_references(
    pdf_path: Path, grobid_url: str, timeout: float = 120
) -> list[dict] | None:
    """Run the PDF through GROBID's processReferences. Returns reference
    dicts, or None on failure (distinct from a parsed-but-empty list)."""
    try:
        with pdf_path.open("rb") as fh:
            resp = httpx.post(
                grobid_url.rstrip("/") + "/api/processReferences",
                files={"input": (pdf_path.name, fh, "application/pdf")},
                timeout=timeout,
            )
        resp.raise_for_status()
        return parse_tei_references(resp.text)
    except Exception as exc:
        logger.info("grobid extraction failed for %s: %s", pdf_path.name, exc)
        return None


def parse_tei_references(tei_xml: str) -> list[dict]:
    root = ET.fromstring(tei_xml)
    references = []
    for bibl in root.iter(f"{TEI}biblStruct"):
        doi = arxiv_id = None
        for idno in bibl.iter(f"{TEI}idno"):
            kind = (idno.get("type") or "").lower()
            if kind == "doi" and idno.text:
                doi = idno.text.strip()
            elif kind == "arxiv" and idno.text:
                match = ARXIV_RE.search(idno.text)
                arxiv_id = match.group(1) if match else None

        title_el = bibl.find(f"{TEI}analytic/{TEI}title")
        if title_el is None:
            title_el = bibl.find(f"{TEI}monogr/{TEI}title")
        title = " ".join("".join(title_el.itertext()).split()) if title_el is not None else ""

        year = None
        date_el = bibl.find(f".//{TEI}date")
        if date_el is not None:
            match = YEAR_RE.search(date_el.get("when") or date_el.text or "")
            year = int(match.group()) if match else None

        if doi or arxiv_id or title:
            references.append(
                {"doi": doi, "arxiv_id": arxiv_id, "title": title, "year": year}
            )
    return references

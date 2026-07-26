# Libraries

A library is a folder of PDFs plus a team. The filesystem stays the
source of truth: metadata lives in the database, but your files stay
portable — deleting ResearchShelf leaves a folder of PDFs.

## Getting papers in

- **Scan** — index every PDF in the library folder (sha256-deduplicated;
  title/author from PDF metadata; DOI/arXiv detection; optional Crossref
  enrichment). Runs as a background job.
- **Watch folder** — turn a library on to follow its folder: the server
  rescans on an interval you choose and ingests anything new
  automatically, so dropping a PDF into the folder makes it show up here
  without pressing Scan. Off by default; an owner turns it on from the
  **Watch folder** button and can scan immediately or stop watching at
  any time. Uses the same idempotent scan as the manual button, so
  nothing duplicates.
- **Upload** — button or drag-and-drop; same pipeline as a scan.
- **Fetch paper** — paste a DOI, arXiv id, or a link containing one.
  Metadata comes from arXiv/Crossref (with optional publisher-API
  fallbacks); the PDF is downloaded from legal open-access sources only
  (arXiv, Unpaywall). Paywalled papers can be kept as **metadata-only
  entries** ("Add without PDF") and get their file later — from the
  [browser connector](zotero.md#capture-from-the-browser) or one click on
  the paper page.
- **Zotero** — [import, sync, or capture](zotero.md).

## Organizing

- **Tags** with one-click filtering; **collections** (nestable, a paper
  can be in several); **saved searches** — keep any query + filter combo
  as a named chip.
- **Full-text search**: the search box matches metadata *and* the text
  inside the PDFs, with snippets. Older or scanned papers with no
  extractable text won't show up here until OCR'd — the paper page says
  so and offers **Run OCR** (needs the server's optional OCR support;
  see below); a library-wide **OCR scanned PDFs** button on the library
  page catches every text-less paper in one background job.
- **Duplicates** finds entries sharing a DOI, arXiv id, or title (the
  preprint-vs-published case) and merges them — notes, highlights, tags,
  collections, and reading progress all move to the kept entry; a
  distinct PDF survives as an attachment.
- **Attachments** on any paper: supplements, slides, data, code.

## Understanding

- **Insights**: papers-per-year, top venues/authors, team reading
  progress.
- **Citation graph**: references come from Semantic Scholar, from a
  GROBID sidecar parsing the PDFs (offline), or from agents; edges are
  resolved by DOI/arXiv match and densify as the library grows. Every
  paper page shows its in-library connections.
- **Team activity**: papers added, reading milestones, new highlights
  and comments.
- **Research integrity** (**⚑ Integrity**): three on-demand sweeps —
  **retraction watch** flags papers retracted per Crossref's data (which
  also carries the Retraction Watch dataset) with an unmissable badge and
  a link to the notice; **preprint → published** matches DOI-less arXiv
  papers to a peer-reviewed version by title on Crossref and offers to
  fill in the DOI/venue/year (nothing is written until you accept it);
  **cited-by counts** caches each paper's OpenAlex citation count. None of
  these run automatically — trigger them from the panel, and they cache
  their result with a source and timestamp.

## Getting data out

**Export** offers BibTeX, CSL-JSON (pandoc/citeproc), RIS (EndNote), and
your notes+highlights as one Markdown review document. Each paper also
has one-click `\cite{key}` / BibTeX copy, and **⇓ Highlighted PDF**
downloads the PDF with everyone's highlights embedded as standard PDF
annotations.

## OCR requirements

OCR is optional server-side support, not a hard dependency. It needs the
`researchshelf[ocr]` Python extra (`pytesseract`, `pdf2image`) *and* two
system packages — `tesseract-ocr` and `poppler-utils` (Debian/Ubuntu
names; e.g. `apt install tesseract-ocr poppler-utils`). Without them, the
**Run OCR** button explains exactly what's missing instead of failing
silently; nothing else in ResearchShelf is affected.

# Libraries

A library is a folder of PDFs plus a team. The filesystem stays the
source of truth: metadata lives in the database, but your files stay
portable — deleting ResearchShelf leaves a folder of PDFs.

## Getting papers in

Entries don't have to be journal articles: books, chapters, theses,
reports, datasets, software, web pages and talks each have their own
fields (publisher, ISBN, edition, degree, version, URL…) and export as the
right BibTeX/CSL/RIS type. Change an entry's type with **Edit details** on
its page, and filter the library by type.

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
- **From any web page** — Fetch paper → "Save from any web page with a
  browser button" has a button to drag to your bookmarks bar. Click it on
  a journal, arXiv or PubMed page to add that paper; on a blog post,
  documentation or a news article it saves the page as a **Web page**
  entry with its text as a searchable snapshot and your selection as your
  note. Your browser sends what it shows; the server fetches nothing.
- **By hand** — Fetch paper → "No DOI? Enter the details by hand" for a
  book, web page, dataset or anything without an identifier.
- **Zotero** — [import, sync, or capture](zotero.md).
- **Reference files** — Library → Import → "From a reference file" takes a
  BibTeX, RIS or CSL-JSON export from Mendeley, EndNote, Paperpile, JabRef
  or anywhere else. Entries arrive as metadata-only (attach PDFs later),
  keywords become tags and notes in the file become your notes; anything
  already in the library is skipped.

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

**Settings › Your data** builds one zip of everything you've put in:
every library's references (BibTeX, CSL-JSON), your notes and highlights,
project briefs, your manuscripts and their files, and optionally the
PDFs.

## OCR requirements

OCR is optional server-side support, not a hard dependency. It needs the
`researchshelf[ocr]` Python extra (`pytesseract`, `pdf2image`) *and* two
system packages — `tesseract-ocr` and `poppler-utils` (Debian/Ubuntu
names; e.g. `apt install tesseract-ocr poppler-utils`). Without them, the
**Run OCR** button explains exactly what's missing instead of failing
silently; nothing else in ResearchShelf is affected.


Pick a collection in the toolbar and Export adds **BibTeX for that
collection alone**. Its citekeys are identical to the ones in the
library-wide file, so a `\cite{...}` written against either keeps
resolving — narrowing the scope never renumbers a key. Projects have the
same **↓ BibTeX** button on their Papers tab.

## Sharing outside ResearchShelf

**🔗 Share** (library owners) mints a public read-only link to the whole
library or to one collection; projects have the same button. Send the
link to a student, a collaborator, or a reviewer and they see a plain
reading-list page — no account, no password, no login prompt.

What the recipient can see is exactly the papers in that one library,
collection, or project: title, authors, year, venue, abstract,
DOI/arXiv link, and a BibTeX download of the list. What they cannot see
is everything else on the server — your other libraries, anyone's notes,
highlights, comments, tags, or reading progress, and the names of the
library's members.

Two settings, both conservative by default:

- **Let visitors download the PDFs** is *off*. Metadata is bibliographic
  fact and safe to pass around; the PDF files themselves are frequently
  licensed to you rather than to whoever you forward the link to. Turn it
  on deliberately, for preprints and open-access material.
- **Expires** defaults to never, with 7/30/90/365-day options. An expired
  link stops working on its own.

The link is shown once, when you create it — only its fingerprint is
stored, so copy it then. Treat it like a password: anyone who has it, or
who is forwarded it, can open the page. The panel lists every live link
with its scope, whether PDFs are allowed, when it expires, and how many
times it has been opened; **Revoke** kills a link immediately, and
visitors then get a "not valid" page. If you lose a link, revoke it and
make a new one.

Links retire themselves along with the access behind them: delete the
collection, library, or project and its links stop working, as they do
if you lose owner rights or your account is removed.

## For you: authors, citations, recommendations

**✦ For you** in the top bar is your personal feed:

- **Follow authors** — search by name in the sidebar (or click an author
  under a paper's title) and follow the right person; their new papers
  appear in your feed.
- **Watch for citations** — the 🔔 button on a paper's page (it needs a DOI
  or arXiv id) tells you when new work cites it.
- **Recommended** — papers related to what you've been reading lately.

Anything already in your libraries is left out. Add an item to a library
with one click, or dismiss it for good. The feed refreshes in the
background (daily by default) and the bell tells you when something new
arrives; **Check now** refreshes it immediately. This uses OpenAlex, and an
admin can turn it off under Settings → Server → Privacy.

## Scan pages with your camera

For a book chapter, a printout or handwritten notes: in **Fetch a paper**,
open **Scan pages with your camera**, take a photo of each page (or pick
photos you already have), put them in order and rotate any that came out
sideways. **Save as a PDF** turns them into one PDF in the library —
cleaned up to black and white unless you untick it. If the server has OCR
installed, the text becomes searchable like any other paper.

## Take your notes to Obsidian or Logseq

Settings › Your data › tick **Add a notes vault** and prepare an export.
The zip's `vault/` folder opens as an Obsidian vault or a Logseq graph:
one note per paper you've annotated or collected in a project, named by
its citekey, with your notes, highlights (with page numbers) and links to
the papers it cites.

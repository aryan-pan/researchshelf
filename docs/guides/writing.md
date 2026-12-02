# Writing: manuscripts

Write the paper where its sources live. A manuscript is created in one of
two modes, and the choice is made once, in the **New manuscript** dialog:

- **Rich text** — plain prose with a formatting toolbar and a live
  preview. No LaTeX to learn; export a PDF or a Word file when you're
  ready to submit. This is the right choice for most people.
- **LaTeX** — an Overleaf-style editor with syntax highlighting,
  compile-on-demand (Ctrl/⌘-Enter) and the PDF preview beside the text,
  for journals that want `.tex`.

Manuscripts live on the Home page and inside each project's **Write** tab,
and both modes cite straight from your libraries.

## Cite from your shelf

The ❝ **Cite** button searches your libraries and inserts a citation for
the paper you pick — `[@citekey]` in rich text, `\cite{citekey}` in
LaTeX. The citekeys are the ones ResearchShelf shows on paper pages, so
they match your BibTeX exports.

You never maintain a bibliography. Rich-text exports build the reference
list from the papers you actually cited; LaTeX compiles get a
`references.bib` generated from every library you can access. (In LaTeX
mode, uploading your own `references.bib` in the file rail takes over
manually.)

## Rich text

The toolbar covers headings, **bold**, *italic*, bulleted and numbered
lists, quotes and links; the text itself is Markdown, so you can type the
markup directly if you prefer. The preview pane shows the formatted
document with citations rendered the way they will appear —
`(Vaswani et al., 2017)` — and a live word count sits in the toolbar. The
**Preview / PDF / Log** buttons switch what the right-hand pane shows.

Two exports, both background jobs:

- **⤓ PDF** converts the document to LaTeX and typesets it on the server,
  so it needs a LaTeX engine installed (see below). `GET
  /api/manuscripts/{id}/latex` hands you that generated `.tex` if you want
  to finish in a journal's template.
- **⤓ Word** produces a `.docx` with the citations resolved and a
  **References** section appended. It needs the optional `python-docx`
  package on the server:

  ```sh
  pip install "researchshelf[docx]"
  ```

  Until it is installed, the button explains what to install rather than
  failing silently. Word export needs no LaTeX engine at all, so
  rich-text writing works on a server that has none.

Figures uploaded in the file rail (🗎) can be clicked into the text; they
are embedded in both the PDF and the Word export.

## Citation styles

In rich text, pick the style from the menu in the editor's top bar: APA,
Chicago, Harvard, IEEE, Vancouver, or the simple author–year default. The
preview, Word export and PDF follow it; numeric styles number citations
in the order they first appear. Manuscripts started in a project inherit
its field's usual style.

## History, comments and submissions

- **🕘 History** lists versions of the text — one per writing session,
  plus any you name. Pick one to see what changed since, and restore it
  if you need to; the text you replace is kept, so nothing is lost.
- **💬 Comments**: select a passage, then open Comments to discuss it.
  Collaborators in the project — viewers included — can comment, reply
  and resolve threads; you're notified of new ones.
- **📤 Submissions** tracks where the paper has been sent. Marking a
  submission *submitted* keeps the exact text you sent. When reviews come
  back, paste each reviewer's comments — they're split into points — write
  your response under each, and download the response-to-reviewers letter.

## Files

The file rail holds per-manuscript project files. In LaTeX mode they join
the compile next to `main.tex`: figures, custom `.sty`/`.cls`, extra
`.tex` includes. Click a file to insert the right snippet at the cursor
(`\includegraphics`, `\input`, `\usepackage`); rename and delete inline.
In rich-text mode the rail is for figures, inserted as
`![caption](figure.png)`.

## Templates, slides and posters

Choose **LaTeX** in the New manuscript dialog and a **Start from** menu
appears: a plain article, a thesis with chapters, IEEE, ACM, Elsevier,
APS/AIP physics and AMS journal classes, Beamer slides, or an A0 poster.
Each one already cites from your shelf. A template the server can't
compile is shown as not installed (ask your admin for TeX Live's extra
packages, or use tectonic, which fetches them itself).

## Before you submit

**✓ Check draft** flags citations that resolve to nothing or to retracted
work, then offers two more checks at the bottom:

- **Check overlap** compares your text with the papers in your libraries
  and lists every passage of eight or more words you share with one —
  open a source to see the passage. It catches the sentence pasted in
  while reading and never rewritten.
- **Submission source** builds the zip arXiv and most journals ask for:
  `main.tex`, the bibliography, the compiled `main.bbl` and your figures,
  with comments removed. Compile once first so the `.bbl` is included; any
  missing figure or awkward file name is listed before you download.

## Engines and packages

PDF output — for both modes — runs server-side on whichever engine the
server has, tried in order: **tectonic** (recommended: a single binary
that downloads any LaTeX package on demand, the Overleaf-like
experience), latexmk, or pdflatex+bibtex. Install tectonic from
[tectonic-typesetting.github.io](https://tectonic-typesetting.github.io),
or TeX Live via your package manager.

LaTeX errors open the log pane rather than failing silently, and missing
packages/files are named explicitly with install guidance
(`tlmgr install <name>` on TeX Live; automatic on tectonic).

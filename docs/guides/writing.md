# Writing: LaTeX manuscripts

An Overleaf-style editor inside ResearchShelf: syntax highlighting,
compile-on-demand (Ctrl/⌘-Enter), and the PDF preview beside the text.
Manuscripts live on the Home page and inside each project's **Write**
tab.

## Cite from your shelf

The ❝ **Cite** button searches your libraries and inserts
`\cite{citekey}`. At compile time the server generates `references.bib`
from every library you can access, so citations just resolve — you never
maintain a .bib file. (Upload your own `references.bib` in the file rail
to take over manually.)

## Files

The file rail (🗎) holds per-manuscript project files that join the
compile next to `main.tex`: figures, custom `.sty`/`.cls`, extra `.tex`
includes. Click a file to insert the right snippet at the cursor
(`\includegraphics`, `\input`, `\usepackage`); rename and delete inline.

## Engines and packages

Compiles run server-side on whichever engine the server has, tried in
order: **tectonic** (recommended — a single binary that downloads any
LaTeX package on demand, the Overleaf-like experience), latexmk, or
pdflatex+bibtex. Install tectonic from
[tectonic-typesetting.github.io](https://tectonic-typesetting.github.io),
or TeX Live via your package manager.

LaTeX errors open the log pane rather than failing silently, and missing
packages/files are named explicitly with install guidance
(`tlmgr install <name>` on TeX Live; automatic on tectonic).

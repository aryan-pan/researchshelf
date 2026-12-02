"""Starter LaTeX documents for new manuscripts: journal and conference
classes that ship with TeX Live (so tectonic and TeX Live both compile
them), slides and a poster. Each cites from the generated references.bib
with the bibliography style the venue expects. ``{title}`` is filled in."""

import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Template:
    id: str
    label: str
    group: str
    body: str

    @property
    def document_class(self) -> str:
        start = self.body.index("{", self.body.index(r"\documentclass")) + 1
        return self.body[start:self.body.index("}", start)]


_INTRO = r"""Cite anything on your shelf: pick a paper with the Cite button and a
\texttt{\textbackslash cite\{...\}} lands here. The bibliography is generated
from your libraries at compile time."""

TEMPLATES = [
    Template("article", "Plain article", "General", r"""\documentclass{article}
\usepackage[utf8]{inputenc}
\usepackage{natbib}

\title{{title}}
\author{}
\date{\today}

\begin{document}
\maketitle

\section{Introduction}
{intro}

\bibliographystyle{plainnat}
\bibliography{references}
\end{document}
"""),
    Template("thesis", "Thesis or report (chapters)", "General", r"""\documentclass[12pt,a4paper,oneside]{report}
\usepackage[utf8]{inputenc}
\usepackage{natbib}
\usepackage{graphicx}
\usepackage[margin=2.5cm]{geometry}
\usepackage{setspace}
\onehalfspacing

\title{{title}}
\author{}
\date{\today}

\begin{document}
\maketitle
\begin{abstract}
\end{abstract}
\tableofcontents

\chapter{Introduction}
{intro}

\chapter{Literature review}

\chapter{Methods}

\chapter{Results}

\chapter{Discussion}

\bibliographystyle{plainnat}
\bibliography{references}
\end{document}
"""),
    Template("ieee", "IEEE conference (IEEEtran)", "Journals & conferences",
             r"""\documentclass[conference]{IEEEtran}
\usepackage{cite}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}

\begin{document}
\title{{title}}
\author{\IEEEauthorblockN{Author Name}
\IEEEauthorblockA{Affiliation \\ email@example.org}}
\maketitle

\begin{abstract}
\end{abstract}

\begin{IEEEkeywords}
\end{IEEEkeywords}

\section{Introduction}
{intro}

\bibliographystyle{IEEEtran}
\bibliography{references}
\end{document}
"""),
    Template("acm", "ACM (acmart, sigconf)", "Journals & conferences",
             r"""\documentclass[sigconf,nonacm]{acmart}

\begin{document}
\title{{title}}
\author{Author Name}
\affiliation{\institution{Institution}\country{Country}}
\email{email@example.org}

\begin{abstract}
\end{abstract}
\maketitle

\section{Introduction}
{intro}

\bibliographystyle{ACM-Reference-Format}
\bibliography{references}
\end{document}
"""),
    Template("elsevier", "Elsevier journal (elsarticle)", "Journals & conferences",
             r"""\documentclass[preprint,12pt,authoryear]{elsarticle}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}

\journal{Journal Name}

\begin{document}
\begin{frontmatter}
\title{{title}}
\author{Author Name}
\affiliation{organization={Institution},country={Country}}

\begin{abstract}
\end{abstract}

\begin{keyword}
\end{keyword}
\end{frontmatter}

\section{Introduction}
{intro}

\bibliographystyle{elsarticle-harv}
\bibliography{references}
\end{document}
"""),
    Template("aps", "APS / AIP physics (REVTeX)", "Journals & conferences",
             r"""\documentclass[aps,prl,reprint,superscriptaddress]{revtex4-2}
\usepackage{graphicx}
\usepackage{amsmath}

\begin{document}
\title{{title}}
\author{Author Name}
\affiliation{Institution}

\begin{abstract}
\end{abstract}
\maketitle

\section{Introduction}
{intro}

\bibliography{references}
\end{document}
"""),
    Template("ams", "AMS mathematics (amsart)", "Journals & conferences",
             r"""\documentclass{amsart}
\usepackage{amssymb}

\newtheorem{theorem}{Theorem}[section]
\newtheorem{lemma}[theorem]{Lemma}
\theoremstyle{definition}
\newtheorem{definition}[theorem]{Definition}

\begin{document}
\title{{title}}
\author{Author Name}
\address{Institution}
\email{email@example.org}

\begin{abstract}
\end{abstract}
\maketitle

\section{Introduction}
{intro}

\bibliographystyle{amsplain}
\bibliography{references}
\end{document}
"""),
    Template("slides", "Slides (Beamer)", "Talks & posters", r"""\documentclass[aspectratio=169]{beamer}
\usetheme{metropolis}
\usepackage{natbib}
\usepackage{appendixnumberbeamer}

\title{{title}}
\author{}
\date{\today}

\begin{document}
\maketitle

\begin{frame}{Motivation}
  \begin{itemize}
    \item The problem, in one line
    \item Why it matters
  \end{itemize}
\end{frame}

\begin{frame}{Approach}
  {intro}
\end{frame}

\begin{frame}{Takeaways}
  \begin{enumerate}
    \item
  \end{enumerate}
\end{frame}

\appendix
\begin{frame}[allowframebreaks]{References}
  \bibliographystyle{plainnat}
  \bibliography{references}
\end{frame}
\end{document}
"""),
    Template("poster", "Poster (tikzposter, A0)", "Talks & posters",
             r"""\documentclass[25pt,a0paper,portrait]{tikzposter}
\usepackage{natbib}
\usetheme{Simple}

\title{{title}}
\author{Author Name}
\institute{Institution}

\begin{document}
\maketitle

\begin{columns}
  \column{0.5}
  \block{Background}{
    {intro}
  }
  \block{Methods}{
  }
  \column{0.5}
  \block{Results}{
  }
  \block{Conclusions}{
  }
\end{columns}

\block{References}{
  \footnotesize
  \bibliographystyle{plainnat}
  \bibliography{references}
}
\end{document}
"""),
]

BY_ID = {t.id: t for t in TEMPLATES}


def render(template_id: str, title: str) -> str:
    template = BY_ID.get(template_id) or BY_ID["article"]
    clean = title.replace("\\", "").replace("{", "").replace("}", "")
    return template.body.replace("{title}", clean).replace("{intro}", _INTRO)


@lru_cache(maxsize=64)
def _installed(cls: str) -> bool:
    """Whether TeX Live has the class (kpsewhich). Unknown counts as yes."""
    if not shutil.which("kpsewhich"):
        return True
    try:
        found = subprocess.run(["kpsewhich", f"{cls}.cls"], capture_output=True, text=True,
                               timeout=10)
    except (OSError, subprocess.SubprocessError):
        return True
    return bool(found.stdout.strip())


def listing(engine: str | None) -> list[dict]:
    """The templates, each marked available when the server's engine can
    compile it: tectonic fetches any class on demand, TeX Live needs it
    installed."""
    return [
        {"id": t.id, "label": t.label, "group": t.group, "document_class": t.document_class,
         "available": engine == "tectonic" or engine is None or _installed(t.document_class)}
        for t in TEMPLATES
    ]

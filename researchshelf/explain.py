"""“Explain this” in the reader: a passage the reader selected, explained,
defined, simplified or translated by the caller's model, grounded in the
text around it on the same page; or an area they boxed (a figure, a chart,
a diagram), explained from its image and the page's text by a model that
reads images."""

from pathlib import Path

from sqlalchemy.orm import Session

from . import llm, semantic
from .models import Paper

MODES = ("explain", "define", "simplify", "translate")
MAX_SELECTION = 4000
CONTEXT_CHARS = 4000

SYSTEM = (
    "You help a researcher read a paper. You get the passage they selected, the "
    "text around it on the same page, and a task. Answer the task about the "
    "selected passage in plain, precise language, in a few short paragraphs or "
    "a short list at most. Use the surrounding text to resolve symbols, "
    "abbreviations and references; say so when the paper does not define "
    "something and you are using general knowledge. Write mathematics in plain "
    "Unicode (√dₖ, αᵢ, Σ), not LaTeX. No preamble."
)

TASKS = {
    "explain": "Explain what the selected passage says and why it matters here.",
    "define": (
        "Define the term or notation in the selected passage as this paper uses it, "
        "then give one sentence of general background."
    ),
    "simplify": (
        "Rewrite the selected passage for a reader new to the field, keeping every "
        "claim and number."
    ),
    "translate": "Translate the selected passage into {language}. Keep notation as it is.",
}


AREA_MODES = ("explain", "simplify")
AREA_SYSTEM = (
    "You help a researcher read a paper. You get an image of an area they boxed "
    "on a page (a figure, chart, diagram, table or equation), the text of that "
    "page, and a task. Say what the image itself shows, and use the page's text "
    "(the caption, the sentences that discuss it) for what its axes, symbols, "
    "colours and panels mean and what the authors conclude from it. Keep to a few "
    "short paragraphs or a short list. Read values off the image only as "
    "precisely as it allows, and say when something can't be made out or the "
    "text doesn't cover it. Write mathematics in plain Unicode, not LaTeX. No "
    "preamble."
)
AREA_TASKS = {
    "explain": (
        "Explain what this shows, how to read it, and the point the authors make "
        "with it."
    ),
    "simplify": (
        "Explain this to a reader new to the field: what is being shown, and the "
        "one or two things to take away from it."
    ),
}


def page_context(db: Session, paper: Paper, data_dir: Path, page: int | None) -> str:
    """Text of the selection's page and its neighbours, up to the budget."""
    chunks = semantic.ensure_chunks(db, paper, data_dir)
    db.commit()
    if page:
        near = [c for c in chunks if c.page == page] + [
            c for c in chunks if c.page in (page - 1, page + 1)
        ]
    else:
        near = chunks[:4]
    out, total = [], 0
    for chunk in near:
        if total + len(chunk.text) > CONTEXT_CHARS:
            break
        out.append(chunk.text)
        total += len(chunk.text)
    return "\n\n".join(out)


def explain(
    conf: dict, title: str, selection: str, context: str, mode: str, language: str = ""
) -> str:
    task = TASKS[mode].format(language=language.strip() or "English")
    prompt = (
        f"Paper: {title}\n\n"
        + (f"Surrounding text:\n\n{context}\n\n" if context else "")
        + f"Selected passage:\n\n{selection[:MAX_SELECTION]}\n\nTask: {task}"
    )
    return llm.complete(conf, SYSTEM, prompt).strip()


def explain_area(conf: dict, title: str, png: bytes, context: str, mode: str) -> str:
    prompt = (
        f"Paper: {title}\n\n"
        + (f"Text of the page:\n\n{context}\n\n" if context else "")
        + f"Task: {AREA_TASKS[mode]}"
    )
    return llm.complete(conf, AREA_SYSTEM, prompt, image=png).strip()

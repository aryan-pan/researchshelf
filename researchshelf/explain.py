"""“Explain this” in the reader: a passage the reader selected, explained,
defined, simplified or translated by the caller's model, grounded in the
text around it on the same page."""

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

"""Semantic search and question answering over papers.

Every paper is cut into page-tagged passages (``paper_chunks``): its title
and abstract first, then its text. When an embedding model is configured
(``embedding_model``, on the writing assistant's endpoint), passages get
vectors and each paper a normalized mean vector (``paper_vectors``) — the
index behind semantic search and similar papers. Questions about a paper or
a project are answered by the writing-assistant model from the passages
most relevant to them: by meaning when vectors exist, otherwise by keyword
overlap, so asking works with only a chat model configured.

Answers are grounded: the model sees numbered passages and must back each
claim with a quote, as [n: "words"]. A quote is kept (and stored as an
anchor by the caller) only when it is found in that passage; a claim whose
quote isn't is marked [n?]. Citations to passages it wasn't given are
dropped, an answer with none is marked ungrounded, and a model that finds
no answer says NOT_FOUND rather than guessing.
"""

import logging
import math
import re
import threading
from array import array
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from pypdf import PdfReader
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import anchors, fts, llm
from .models import Paper, PaperChunk, PaperOcr, PaperVector
from .server_settings import all_settings, conf_value, get_bool, get_int

logger = logging.getLogger(__name__)

CHUNK_CHARS = 1100
CHUNK_OVERLAP = 150
EMBED_BATCH = 24
MAX_CHUNKS_PER_PAPER = 400
WORD = re.compile(r"[A-Za-z][A-Za-z0-9-]{2,}")
STOPWORDS = frozenset(
    ["the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "which", "these", "those", "their", "there", "have", "has", "been", "not", "but", "can", "its", "also", "our", "into", "than", "then", "they", "them", "such", "using", "use", "used", "what", "when", "where", "who", "why", "how", "does", "did", "about", "over", "under", "more", "most", "other", "some", "any", "all", "each", "paper", "study", "results", "show", "shows", "shown", "between", "within"]
)


# ------------------------------------------------------------------ vectors


def pack(vector: list[float]) -> bytes:
    return array("f", vector).tobytes()


def unpack(blob: bytes) -> array:
    out = array("f")
    out.frombytes(blob)
    return out


def normalize(vector) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


def dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


# ------------------------------------------------------------------ passages


def _page_texts(
    paper: Paper, data_dir: Path, max_chars: int | None = None
) -> list[tuple[int | None, str]]:
    """The paper's text per page (or its OCR text as one unnumbered page),
    up to ``max_chars`` in all: the full-text index size by default, 0 for
    no limit."""
    limit = fts.MAX_CHARS if max_chars is None else max_chars
    pages: list[tuple[int | None, str]] = []
    if paper.file_path:
        path = Path(paper.library.folder_path) / paper.file_path
        try:
            reader = PdfReader(path)
            total = 0
            for number, page in enumerate(reader.pages, start=1):
                try:
                    content = fts.scrub(page.extract_text() or "")
                except Exception:
                    continue
                if content.strip():
                    pages.append((number, content))
                    total += len(content)
                if limit and total >= limit:
                    break
        except Exception as exc:
            logger.info("semantic: unreadable PDF %s: %s", path, exc)
    if not pages:
        db = Session.object_session(paper)
        ocr = db.scalar(select(PaperOcr).where(PaperOcr.paper_id == paper.id)) if db else None
        if ocr is not None:
            try:
                content = (data_dir / ocr.file_path).read_text(errors="replace")
                pages.append((None, fts.scrub(content)))
            except OSError:
                pass
    return pages


def split_passages(text: str, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    text = " ".join(text.split())
    if len(text) <= size:
        return [text] if text else []
    out, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            cut = text.rfind(". ", start + size // 2, end)
            if cut != -1:
                end = cut + 1
        out.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [p for p in out if p]


def build_passages(paper: Paper, data_dir: Path) -> list[tuple[int | None, str]]:
    head = paper.title.strip()
    if paper.abstract:
        head += "\n\n" + paper.abstract.strip()
    passages: list[tuple[int | None, str]] = [(None, head)]
    for page, content in _page_texts(paper, data_dir):
        passages += [(page, chunk) for chunk in split_passages(content)]
        if len(passages) >= MAX_CHUNKS_PER_PAPER:
            break
    return passages[:MAX_CHUNKS_PER_PAPER]


def ensure_chunks(db: Session, paper: Paper, data_dir: Path) -> list[PaperChunk]:
    """The paper's passages, rebuilt when its file (or abstract) changed."""
    source = f"{paper.file_sha256}:{len(paper.abstract or '')}"[:80]
    chunks = list(
        db.scalars(
            select(PaperChunk).where(PaperChunk.paper_id == paper.id).order_by(PaperChunk.idx)
        )
    )
    if chunks and all(c.source_sha == source for c in chunks):
        return chunks
    db.execute(delete(PaperChunk).where(PaperChunk.paper_id == paper.id))
    db.execute(delete(PaperVector).where(PaperVector.paper_id == paper.id))
    chunks = [
        PaperChunk(paper_id=paper.id, idx=i, page=page, text=content, source_sha=source)
        for i, (page, content) in enumerate(build_passages(paper, data_dir))
    ]
    db.add_all(chunks)
    db.flush()
    return chunks


def embed_paper(db: Session, conf: dict, paper: Paper, data_dir: Path) -> bool:
    """Give the paper's passages vectors for the configured model and store
    its paper vector. Returns False when there was nothing to embed."""
    model = llm.embedding_model(conf)
    chunks = ensure_chunks(db, paper, data_dir)
    todo = [c for c in chunks if c.model != model or c.vector is None]
    for start in range(0, len(todo), EMBED_BATCH):
        batch = todo[start:start + EMBED_BATCH]
        vectors = llm.embed(conf, [c.text for c in batch])
        for chunk, vector in zip(batch, vectors, strict=True):
            chunk.model = model
            chunk.vector = pack(normalize(vector))
    vectors = [unpack(c.vector) for c in chunks if c.vector is not None and c.model == model]
    if not vectors:
        return False
    # The title-and-abstract passage weighs as much as the body combined.
    head, body = vectors[0], vectors[1:]
    mean = [0.0] * len(head)
    for v in body:
        for i, x in enumerate(v):
            mean[i] += x
    if body:
        mean = [m / len(body) for m in mean]
        mean = [(h + m) / 2 for h, m in zip(head, mean, strict=True)]
    else:
        mean = list(head)
    row = db.scalar(
        select(PaperVector).where(PaperVector.paper_id == paper.id, PaperVector.model == model)
    )
    if row is None:
        row = PaperVector(paper_id=paper.id, model=model, vector=b"")
        db.add(row)
    row.vector = pack(normalize(mean))
    return True


def unindexed_ids(db: Session, model: str, library_ids: Iterable[int] | None = None) -> list[int]:
    indexed = select(PaperVector.paper_id).where(PaperVector.model == model)
    query = select(Paper.id).where(Paper.id.not_in(indexed)).order_by(Paper.id)
    if library_ids is not None:
        query = query.where(Paper.library_id.in_(list(library_ids)))
    return list(db.scalars(query))


def index_papers(
    db: Session, conf: dict, data_dir: Path, paper_ids: list[int], progress=None
) -> dict:
    indexed = failed = 0
    error = ""
    for n, paper_id in enumerate(paper_ids, start=1):
        paper = db.get(Paper, paper_id)
        if paper is None:
            continue
        try:
            if embed_paper(db, conf, paper, data_dir):
                indexed += 1
            db.commit()
        except llm.LLMError as exc:
            db.rollback()
            failed += 1
            error = str(exc)
            if failed >= 3 and indexed == 0:
                break
        if progress:
            progress(n, len(paper_ids))
    return {"indexed": indexed, "failed": failed, "error": error, "total": len(paper_ids)}


def coverage(db: Session, model: str, library_ids: list[int] | None) -> tuple[int, int]:
    papers = select(Paper.id)
    if library_ids is not None:
        papers = papers.where(Paper.library_id.in_(library_ids))
    ids = set(db.scalars(papers))
    if not model or not ids:
        return 0, len(ids)
    have = set(
        db.scalars(
            select(PaperVector.paper_id).where(
                PaperVector.model == model, PaperVector.paper_id.in_(ids)
            )
        )
    )
    return len(have), len(ids)


# ------------------------------------------------------------------ search


def _vectors(db: Session, model: str, paper_ids: Iterable[int]) -> dict[int, array]:
    ids = list(paper_ids)
    if not ids:
        return {}
    return {
        row.paper_id: unpack(row.vector)
        for row in db.scalars(
            select(PaperVector).where(PaperVector.model == model, PaperVector.paper_id.in_(ids))
        )
    }


def search(db: Session, conf: dict, query: str, paper_ids: Iterable[int], limit: int = 20):
    """Papers ranked by meaning against ``query``: (paper_id, score, best
    passage) for the best ``limit``."""
    model = llm.embedding_model(conf)
    [qvec] = llm.embed(conf, [query])
    qvec = normalize(qvec)
    scored = sorted(
        ((dot(qvec, v), pid) for pid, v in _vectors(db, model, paper_ids).items()),
        reverse=True,
    )[:limit]
    out = []
    for score, pid in scored:
        best = ""
        best_score = -2.0
        for chunk in db.scalars(
            select(PaperChunk).where(PaperChunk.paper_id == pid, PaperChunk.model == model)
        ):
            if chunk.vector is None or chunk.idx == 0:
                continue
            s = dot(qvec, unpack(chunk.vector))
            if s > best_score:
                best, best_score = chunk.text, s
        out.append((pid, round(score, 4), best))
    return out


def similar(db: Session, conf: dict, paper_id: int, candidates: Iterable[int], limit: int = 8):
    model = llm.embedding_model(conf)
    if not model:
        return []
    mine = _vectors(db, model, [paper_id]).get(paper_id)
    if mine is None:
        return []
    others = _vectors(db, model, [c for c in candidates if c != paper_id])
    return sorted(((round(dot(mine, v), 4), pid) for pid, v in others.items()), reverse=True)[
        :limit
    ]


# ------------------------------------------------------------------ asking


def _terms(text: str) -> list[str]:
    return [w.lower() for w in WORD.findall(text) if w.lower() not in STOPWORDS]


def retrieve(
    db: Session, conf: dict, question: str, papers: list[Paper], data_dir: Path, k: int
) -> tuple[list[PaperChunk], str]:
    """The ``k`` passages from ``papers`` most relevant to the question, by
    meaning when the papers are embedded with the current model, otherwise
    by keyword overlap (BM25-style). Returns (passages, method)."""
    chunks: list[PaperChunk] = []
    for paper in papers:
        chunks += ensure_chunks(db, paper, data_dir)
    db.commit()
    if not chunks:
        return [], "none"
    model = llm.embedding_model(conf)
    with_vectors = [c for c in chunks if c.vector is not None and c.model == model]
    if model and len(with_vectors) >= len(chunks) * 0.8:
        try:
            [qvec] = llm.embed(conf, [question])
            qvec = normalize(qvec)
            ranked = sorted(with_vectors, key=lambda c: dot(qvec, unpack(c.vector)), reverse=True)
            return ranked[:k], "semantic"
        except llm.LLMError as exc:
            logger.info("semantic retrieval fell back to keywords: %s", exc)
    query = set(_terms(question))
    docs = [Counter(_terms(c.text)) for c in chunks]
    n = len(docs)
    avg = sum(sum(d.values()) for d in docs) / n or 1
    df = Counter(term for d in docs for term in set(d) if term in query)
    scores = []
    for d in docs:
        length = sum(d.values()) or 1
        score = 0.0
        for term in query:
            tf = d.get(term, 0)
            if not tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / avg))
        scores.append(score)
    order = sorted(range(n), key=lambda i: scores[i], reverse=True)
    picked = [chunks[i] for i in order[:k] if scores[i] > 0]
    if not picked:
        # Nothing matched: answer from each paper's title and abstract.
        picked = [c for c in chunks if c.idx == 0][:k]
    return picked, "keyword"


SYSTEM = (
    "You answer questions about research papers using only the numbered passages "
    "you are given. Back every claim with the passage number and a short exact "
    'quote from that passage in square brackets right after the claim, like '
    '[2: "the exact words from passage 2"]. Copy quoted words exactly as they '
    "appear, at most about 30 words per quote; several sources go side by side, "
    'like [1: "..."][3: "..."]. If the passages don\'t answer the question, reply '
    "with exactly NOT_FOUND and nothing else. Be concise and precise; give numbers "
    "exactly as written."
)
NOT_FOUND = "NOT_FOUND"
# [2] or [2: "quoted words"] (straight or curly quotes).
CITE = re.compile(r"\[(\d{1,3})(?:\s*[:,]\s*[\"\u201c\u201d](.+?)[\"\u201c\u201d]\s*)?\]")


def answer(
    conf: dict, question: str, passages: list[PaperChunk], titles: dict[int, str]
) -> dict:
    """The model's answer with every ``[n: "quote"]`` reduced to ``[n]``.
    A quote is kept only when it is found in passage ``n`` (see
    ``anchors.find``), as the words the paper prints; the rest are dropped
    and counted, and their marker becomes ``[n?]`` so the claim reads as
    unverified. ``abstained`` is set when the model finds no answer."""
    blocks = []
    for n, chunk in enumerate(passages, start=1):
        where = titles.get(chunk.paper_id, "")
        if chunk.page:
            where += f", p. {chunk.page}"
        blocks.append(f"[{n}] ({where})\n{chunk.text}")
    prompt = "Passages:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question.strip()}"
    text = llm.complete(conf, SYSTEM, prompt).strip()
    if not text or text.strip(" .\"'`*") == NOT_FOUND or text.startswith(NOT_FOUND):
        return {"answer": "", "grounded": False, "abstained": True, "citations": [],
                "dropped_quotes": 0}
    used: list[int] = []
    quotes: dict[int, list[str]] = {}
    dropped = 0

    def reduce(match: re.Match) -> str:
        nonlocal dropped
        n = int(match.group(1))
        if not 1 <= n <= len(passages):
            return ""
        if n not in used:
            used.append(n)
        said = (match.group(2) or "").strip()
        if said:
            source = passages[n - 1].text
            hit = anchors.find(source, said)
            if hit is None:
                dropped += 1
                return f"[{n}?]"
            else:
                printed = " ".join(source[hit[0]:hit[1]].split())
                if printed not in quotes.setdefault(n, []):
                    quotes[n].append(printed)
        return f"[{n}]"

    text = CITE.sub(reduce, text)
    return {
        "answer": text,
        "grounded": bool(used),
        "abstained": False,
        "dropped_quotes": dropped,
        "citations": [
            {
                "n": n,
                "paper_id": passages[n - 1].paper_id,
                "title": titles.get(passages[n - 1].paper_id, ""),
                "page": passages[n - 1].page,
                "text": passages[n - 1].text[:600],
                "quotes": [{"text": q, "anchor_id": None} for q in quotes.get(n, [])],
            }
            for n in sorted(used)
        ],
    }


# ------------------------------------------------------------------ lifecycle


def remove_paper(db: Session, paper_id: int) -> None:
    db.execute(delete(PaperChunk).where(PaperChunk.paper_id == paper_id))
    db.execute(delete(PaperVector).where(PaperVector.paper_id == paper_id))


def run_pending(sessionmaker, data_dir: Path, batch: int = 50) -> int:
    """Embed papers that have no vector for the current model yet."""
    with sessionmaker() as db:
        conf = all_settings(db)
        ready, _ = llm.embeddings_ready(conf)
        if not ready or not get_bool(db, "semantic_auto_index"):
            return 0
        ids = unindexed_ids(db, llm.embedding_model(conf))[:batch]
        if not ids:
            return 0
        return index_papers(db, conf, data_dir, ids)["indexed"]


def start_scheduler(sessionmaker, data_dir: Path) -> threading.Thread:
    stop = threading.Event()

    def loop() -> None:
        while True:
            with sessionmaker() as db:
                wait = get_int(db, "semantic_poll_seconds")
            if stop.wait(wait):
                return
            try:
                run_pending(sessionmaker, data_dir)
            except Exception:
                logger.exception("semantic indexing failed")

    thread = threading.Thread(target=loop, name="semantic-index", daemon=True)
    thread.stop = stop  # type: ignore[attr-defined]
    thread.start()
    return thread


def max_passages(conf: dict) -> int:
    return conf_value(conf, "ask_max_passages")

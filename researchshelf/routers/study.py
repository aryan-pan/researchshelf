"""Paper summaries and flashcards with spaced repetition (see ``study.py``)."""

import csv
import io
from datetime import datetime, time, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import llm, study
from ..config import Settings
from ..deps import get_current_user, get_db, get_paper_with_role, get_settings_dep
from ..models import Annotation, Flashcard, Paper, PaperSummary, Role, User
from ..schemas import (
    FlashcardIn,
    FlashcardOut,
    FlashcardPatch,
    FlashcardReview,
    FlashcardStats,
    GenerateCardsIn,
    JobOut,
    SummaryStatus,
)
from ..server_settings import all_settings

router = APIRouter(prefix="/api", tags=["study"])


def _ready(db: Session) -> tuple[dict, bool, str]:
    conf = all_settings(db)
    ready, reason = llm.readiness(conf)
    return conf, ready, reason


# ------------------------------------------------------------------ summaries


@router.get("/papers/{paper_id}/summary", response_model=SummaryStatus)
def get_summary(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    conf, ready, reason = _ready(db)
    row = db.scalar(select(PaperSummary).where(PaperSummary.paper_id == paper.id))
    author = db.get(User, row.created_by) if row and row.created_by else None
    return {
        "summary": row.content if row else None,
        "model": row.model if row else "",
        "created_at": row.created_at if row else None,
        "created_by_name": author.name if author else "",
        "ready": ready, "reason": reason,
        "remote": ready and llm.is_remote(conf),
        "endpoint_host": llm.endpoint_host(conf) if ready else "",
    }


@router.post("/papers/{paper_id}/summary", response_model=JobOut, status_code=202)
def make_summary(
    paper_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Write (or rewrite) the paper's summary with the writing-assistant
    model, from the paper's own text. A background job."""
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    conf, ready, reason = _ready(db)
    if not ready:
        raise HTTPException(422, reason)
    data_dir, user_id, pid = settings.data_dir, user.id, paper.id

    def work(job_db: Session) -> dict:
        job_paper = job_db.get(Paper, pid)
        text = study.paper_text(job_db, job_paper, data_dir, study.SUMMARY_CHARS)
        try:
            content = study.summarize(conf, job_paper.title, text)
        except llm.LLMError as exc:
            return {"ok": False, "error": str(exc)}
        if not content:
            return {"ok": False, "error": "The model returned an empty summary."}
        row = job_db.scalar(select(PaperSummary).where(PaperSummary.paper_id == pid))
        if row is None:
            row = PaperSummary(paper_id=pid, content="")
            job_db.add(row)
        row.content = content
        row.model = conf.get("llm_model") or ""
        row.created_by = user_id
        row.created_at = study.utcnow()
        job_db.commit()
        return {"ok": True, "error": ""}

    return request.app.state.jobs.start("summary", 0, work, user_id=user.id)


@router.delete("/papers/{paper_id}/summary", status_code=204)
def delete_summary(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    paper = get_paper_with_role(db, user, paper_id, Role.editor)
    row = db.scalar(select(PaperSummary).where(PaperSummary.paper_id == paper.id))
    if row is not None:
        db.delete(row)
        db.commit()
    return Response(status_code=204)


# ------------------------------------------------------------------ flashcards


def _titles(db: Session, cards: list[Flashcard]) -> dict[int, str]:
    ids = {c.paper_id for c in cards if c.paper_id}
    if not ids:
        return {}
    return dict(db.execute(select(Paper.id, Paper.title).where(Paper.id.in_(ids))).all())


def _out(db: Session, cards: list[Flashcard]) -> list[dict]:
    titles = _titles(db, cards)
    return [study.card_out(c, titles) for c in cards]


def _get_card(db: Session, user: User, card_id: int) -> Flashcard:
    card = db.get(Flashcard, card_id)
    if card is None or card.user_id != user.id:
        raise HTTPException(404, "Card not found")
    return card


@router.get("/me/flashcards", response_model=list[FlashcardOut])
def list_cards(
    paper_id: int | None = None,
    due: bool = False,
    limit: int = 200,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """My cards — for one paper, or only those due today (oldest due first)."""
    query = select(Flashcard).where(Flashcard.user_id == user.id)
    if paper_id is not None:
        query = query.where(Flashcard.paper_id == paper_id)
    if due:
        query = query.where(Flashcard.due <= study.today()).order_by(Flashcard.due, Flashcard.id)
    else:
        query = query.order_by(Flashcard.created_at.desc(), Flashcard.id.desc())
    return _out(db, list(db.scalars(query.limit(max(1, min(limit, 2000))))))


@router.get("/me/flashcards/stats", response_model=FlashcardStats)
def card_stats(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    mine = select(func.count()).select_from(Flashcard).where(Flashcard.user_id == user.id)
    start = datetime.combine(datetime.now(timezone.utc).date(), time.min)
    return {
        "due": db.scalar(mine.where(Flashcard.due <= study.today())),
        "total": db.scalar(mine),
        "learned": db.scalar(mine.where(Flashcard.interval >= 21)),
        "reviewed_today": db.scalar(mine.where(Flashcard.reviewed_at >= start)),
    }


@router.post("/me/flashcards", response_model=FlashcardOut, status_code=201)
def add_card(
    req: FlashcardIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if req.paper_id is not None:
        get_paper_with_role(db, user, req.paper_id, Role.viewer)
    card = Flashcard(
        user_id=user.id, paper_id=req.paper_id, front=req.front.strip(),
        back=req.back.strip(), source="manual", due=study.today(),
    )
    db.add(card)
    db.commit()
    db.refresh(card)
    return _out(db, [card])[0]


@router.patch("/me/flashcards/{card_id}", response_model=FlashcardOut)
def edit_card(
    card_id: int,
    req: FlashcardPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    card = _get_card(db, user, card_id)
    for field, value in req.model_dump(exclude_unset=True).items():
        setattr(card, field, value.strip())
    db.commit()
    return _out(db, [card])[0]


@router.delete("/me/flashcards/{card_id}", status_code=204)
def delete_card(
    card_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    db.delete(_get_card(db, user, card_id))
    db.commit()
    return Response(status_code=204)


@router.post("/me/flashcards/{card_id}/review", response_model=FlashcardOut)
def review_card(
    card_id: int,
    req: FlashcardReview,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Grade a card (again / hard / good / easy); it is rescheduled."""
    card = _get_card(db, user, card_id)
    study.review(card, req.grade)
    db.commit()
    return _out(db, [card])[0]


@router.get("/me/flashcards/export.tsv", response_class=PlainTextResponse)
def export_cards(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """My cards as tab-separated front/back/source — imports into Anki."""
    cards = list(db.scalars(
        select(Flashcard).where(Flashcard.user_id == user.id).order_by(Flashcard.id)
    ))
    titles = _titles(db, cards)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter="\t", lineterminator="\n")
    for card in cards:
        writer.writerow([
            card.front.replace("\n", "<br>"), card.back.replace("\n", "<br>"),
            titles.get(card.paper_id, ""),
        ])
    return PlainTextResponse(buffer.getvalue(), media_type="text/tab-separated-values")


@router.post("/papers/{paper_id}/flashcards/from-highlights", response_model=list[FlashcardOut])
def cards_from_highlights(
    paper_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Fill-in-the-blank cards from my own highlights on this paper (each
    highlight once)."""
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    study.cards_from_highlights(db, user.id, paper)
    db.commit()
    return list_cards(paper.id, False, 500, db, user)


@router.post("/papers/{paper_id}/flashcards/generate", response_model=JobOut, status_code=202)
def generate_cards(
    paper_id: int,
    req: GenerateCardsIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
):
    """Have the writing-assistant model write cards from the paper's text
    (favouring what I highlighted). A background job."""
    paper = get_paper_with_role(db, user, paper_id, Role.viewer)
    conf, ready, reason = _ready(db)
    if not ready:
        raise HTTPException(422, reason)
    data_dir, user_id, pid, count = settings.data_dir, user.id, paper.id, req.count

    def work(job_db: Session) -> dict:
        job_paper = job_db.get(Paper, pid)
        text = study.paper_text(job_db, job_paper, data_dir, study.CARD_CHARS)
        highlights = [
            a.quote for a in job_db.scalars(
                select(Annotation).where(
                    Annotation.paper_id == pid, Annotation.user_id == user_id
                )
            ) if a.quote.strip()
        ]
        try:
            cards = study.generate_cards(conf, job_paper.title, text, highlights, count)
        except llm.LLMError as exc:
            return {"created": 0, "error": str(exc)}
        for front, back in cards:
            job_db.add(Flashcard(
                user_id=user_id, paper_id=pid, front=front, back=back,
                source="generated", due=study.today(),
            ))
        job_db.commit()
        error = "" if cards else "The model's answer had no cards in it."
        return {"created": len(cards), "error": error}

    return request.app.state.jobs.start("flashcards", 0, work, user_id=user.id)

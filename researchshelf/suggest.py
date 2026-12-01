"""Inline citation suggestions while writing a manuscript.

Full-text searching a paragraph against the shelf on its own is noise:
prose and abstracts rarely share vocabulary, and a bag of words drags in
whatever paper happens to mention "results". Three things keep the panel
worth looking at.

*Ranking uses three signals.* Relevance comes from the passage's salient
terms — LaTeX/Markdown markup stripped, stopwords and academic filler
dropped, adjacent survivors kept as phrases — matched against titles,
abstracts, and the FTS index over the PDFs. Co-citation looks at the
papers the draft already cites and promotes what *they* reference, which
is how a literature actually connects. Engagement nudges papers the
writer has read or highlighted ahead of ones they never opened.

*Every suggestion explains itself.* Each result carries a ``reason``
naming the signals that produced it; a suggestion nobody can account for
is noise.

*Nothing already cited comes back.* Cite keys in the draft (``\\cite{…}``
and rich text's ``[@…]``) are parsed out and their papers excluded.

Everything here is local data — no network calls, which is the point on a
self-hosted server.
"""

import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from .citations import identifier_index, resolve_reference
from .latex import papers_with_citekeys
from .models import (
    Annotation,
    Manuscript,
    Paper,
    PaperReference,
    ReadingState,
    ReadingStatus,
    User,
)
from .richtext import cited_keys
from .server_settings import value
from .settings_registry import default_value

logger = logging.getLogger(__name__)

MAX_REASON_TERMS = 3

# Ranking knobs, each an admin setting (``suggest_<name>``); these are the
# defaults, and `tuning` reads the live values.
TUNING_KEYS = (
    "title_weight",
    "abstract_weight",
    "body_weight",
    "phrase_bonus",
    "cocitation_weight",
    "max_cociting",
    "engagement_cap",
    "recent_days",
    "max_terms",
    "max_phrases",
)
DEFAULT_TUNING = {name: default_value(f"suggest_{name}") for name in TUNING_KEYS}
MAX_UNIGRAMS = DEFAULT_TUNING["max_terms"]
MAX_PHRASES = DEFAULT_TUNING["max_phrases"]


def tuning(db: Session) -> dict:
    """The ranking knobs as the admin has set them."""
    return {name: value(db, f"suggest_{name}") for name in TUNING_KEYS}

_TEX_CITE_RE = re.compile(r"\\[a-zA-Z]*cite[a-zA-Z]*\s*(?:\[[^\]]*\])*\s*\{([^}]*)\}")
_COMMENT_RE = re.compile(r"(?<!\\)%.*")
_MATH_RE = re.compile(r"\$\$.+?\$\$|\$[^$]*\$|\\\[.+?\\\]|\\\(.+?\\\)", re.S)
# Commands whose arguments are machinery, not prose.
_OPAQUE_COMMAND_RE = re.compile(
    r"\\(?:cite[a-zA-Z]*|[a-zA-Z]*cite[a-zA-Z]*|ref|eqref|label|input|include|"
    r"includegraphics|usepackage|documentclass|bibliography|bibliographystyle|"
    r"begin|end)\s*(?:\[[^\]]*\])?\s*(?:\{[^{}]*\})*"
)
_COMMAND_RE = re.compile(r"\\[a-zA-Z]+\*?\s*(?:\[[^\]]*\])?")
_MD_CITE_RE = re.compile(r"\[@[^\]]*\]")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)\s]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)\s]*\)")
_TOKEN_RE = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")

_STOPWORD_WORDS = """
a about above across after again against all almost along already also although always
am among an and another any are as at be because been before being below between both
but by can cannot could did do does doing done down due during each either else enough
etc even ever every few first for from further had has have having he her here hers him
his how however if in into is it its itself just least less like made make many may me
might more most much must my no nor not now of off often on once one only onto or other
others ought our out over own per rather same she should since so some such than that
the their them then there these they this those though through thus to too under until
up upon us use very was we well were what when where whether which while who whom why
will with within without would yet you your
"""

# Academic filler: frequent in prose, useless as a query term.
_FILLER_WORDS = """
according addition analysis approach approaches article author authors based case cases
chapter compared consider considered context contribution demonstrate demonstrated
described discussion effect example experiment experiments figure figures finding
findings framework further furthermore general given hence herein hypothesis
implication implications importance important including indicate indicated introduction
investigate investigated literature method methodology methods moreover note noted
notion novel observation observed obtained overall paper papers particular present
presented previous prior problem procedure process propose proposed provide provided
purpose recent recently reported research respectively result results review section
sections show showed shown shows significant similar specific study studies subsequent
suggest suggested summary table tables technique techniques term terms theory therefore
thereby understanding using various whereas whereby work works
"""

_SKIP = frozenset(_STOPWORD_WORDS.split()) | frozenset(_FILLER_WORDS.split())


def cited_citekeys(content: str) -> set[str]:
    """Cite keys the draft already uses, in either editor's syntax."""
    keys = {key.strip() for key in cited_keys(content)}
    for match in _TEX_CITE_RE.finditer(content):
        keys.update(key.strip() for key in match.group(1).split(","))
    return {key for key in keys if key}


def plain_passage(text: str) -> str:
    """The prose inside a passage: markup, math, and cite keys removed."""
    text = _COMMENT_RE.sub(" ", text)
    text = _MATH_RE.sub(" ", text)
    text = _OPAQUE_COMMAND_RE.sub(" ", text)
    text = _COMMAND_RE.sub(" ", text)
    text = _MD_CITE_RE.sub(" ", text)
    text = _MD_IMAGE_RE.sub(" ", text)
    text = _MD_LINK_RE.sub(r"\1", text)
    return text.replace("{", " ").replace("}", " ")


def salient_terms(
    text: str, max_unigrams: int = MAX_UNIGRAMS, max_phrases: int = MAX_PHRASES
) -> list[str]:
    """The terms worth searching for: the most frequent content words of the
    passage, plus the phrases they form where they sit side by side. A
    paragraph is not a query — this is what turns one into a query."""
    words = _TOKEN_RE.findall(plain_passage(text).lower())
    kept = [w for w in words if len(w) > 2 and w not in _SKIP]
    if not kept:
        return []
    counts = Counter(kept)
    unigrams = [w for w, _ in counts.most_common(max_unigrams)]
    chosen = set(unigrams)

    phrases: Counter[str] = Counter()
    for left, right in zip(kept, kept[1:], strict=False):
        if left in chosen and right in chosen and left != right:
            phrases[f"{left} {right}"] += 1
    ranked = sorted(
        phrases,
        key=lambda p: (-phrases[p], -counts[p.split()[0]] - counts[p.split()[1]], p),
    )
    return ranked[:max_phrases] + unigrams


def _body_matches(db: Session, term: str) -> set[int]:
    """Papers whose indexed PDF text contains this term as a phrase."""
    try:
        rows = db.execute(
            sql_text("SELECT paper_id FROM paper_fts WHERE paper_fts MATCH :q"),
            {"q": '"%s"' % term.replace('"', "")},
        )
        return {row[0] for row in rows}
    except Exception as exc:
        logger.info("citation suggestions: fts query failed for %r: %s", term, exc)
        return set()


def _searchable(paper: Paper) -> tuple[str, str]:
    """Title and abstract as padded token strings, so a phrase is a substring
    test and a word is a whole-token test."""
    title = " %s " % " ".join(_TOKEN_RE.findall((paper.title or "").lower()))
    abstract = " %s " % " ".join(_TOKEN_RE.findall((paper.abstract or "").lower()))
    return title, abstract


def _relevance(
    terms: list[str],
    fields: dict[int, tuple[str, str]],
    body: dict[str, set[int]],
    paper_id: int,
    knobs: dict = DEFAULT_TUNING,
) -> tuple[float, list[tuple[float, str]]]:
    title, abstract = fields[paper_id]
    score = 0.0
    matched: list[tuple[float, str]] = []
    for term in terms:
        padded = f" {term} "
        if padded in title:
            weight = knobs["title_weight"]
        elif padded in abstract:
            weight = knobs["abstract_weight"]
        elif paper_id in body.get(term, ()):
            weight = knobs["body_weight"]
        else:
            continue
        if " " in term:
            weight *= knobs["phrase_bonus"]
        score += weight
        matched.append((weight, term))
    return score, matched


def _cocitations(
    db: Session, cited_ids: list[int], candidates: list[Paper]
) -> dict[int, int]:
    """candidate paper id → how many of the draft's current references cite
    it. Reference rows resolve onto papers the same way the citation graph
    resolves its edges."""
    if not cited_ids:
        return {}
    index = identifier_index(candidates)
    counts: Counter[int] = Counter()
    seen: set[tuple[int, int]] = set()
    for ref in db.scalars(
        select(PaperReference).where(PaperReference.paper_id.in_(cited_ids))
    ):
        target = resolve_reference(ref, index, match_titles=True)
        if target is None or (ref.paper_id, target) in seen:
            continue
        seen.add((ref.paper_id, target))
        counts[target] += 1
    return dict(counts)


def _is_recent(moment: datetime | None, cutoff: datetime) -> bool:
    if moment is None:
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment >= cutoff


def _engagement(
    db: Session, user: User, knobs: dict = DEFAULT_TUNING
) -> dict[int, tuple[float, str]]:
    """paper id → (boost, reason) for papers this user has actually touched."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=knobs["recent_days"])
    highlights: Counter[int] = Counter()
    recent_highlight: set[int] = set()
    for paper_id, created_at in db.execute(
        select(Annotation.paper_id, Annotation.created_at).where(
            Annotation.user_id == user.id
        )
    ):
        highlights[paper_id] += 1
        if _is_recent(created_at, cutoff):
            recent_highlight.add(paper_id)

    out: dict[int, tuple[float, str]] = {}
    for paper_id, count in highlights.items():
        if paper_id in recent_highlight:
            out[paper_id] = (2.0, "You highlighted this recently")
        else:
            plural = "s" if count > 1 else ""
            out[paper_id] = (1.2, f"You made {count} highlight{plural} on this")

    for paper_id, status, updated_at in db.execute(
        select(ReadingState.paper_id, ReadingState.status, ReadingState.updated_at).where(
            ReadingState.user_id == user.id
        )
    ):
        if status == ReadingStatus.unread:
            continue
        recent = _is_recent(updated_at, cutoff)
        if status == ReadingStatus.reading:
            entry = (1.5 if recent else 1.0, "You're reading this")
        else:
            entry = (1.2 if recent else 0.8, "You've read this")
        boost, reason = out.get(paper_id, (0.0, ""))
        out[paper_id] = (
            min(boost + entry[0], knobs["engagement_cap"]),
            reason or entry[1],
        )
    return out


def _reason(
    matched: list[tuple[float, str]], cociting: int, engagement: str
) -> str:
    parts: list[str] = []
    if cociting:
        plural = "s" if cociting > 1 else ""
        parts.append(f"Cited by {cociting} of your current reference{plural}")
    if matched:
        best = sorted(matched, key=lambda m: (-m[0], -len(m[1])))[:MAX_REASON_TERMS]
        parts.append("Matches: " + ", ".join(term for _, term in best))
    if engagement:
        parts.append(engagement)
    return " · ".join(parts)


def suggest_citations(
    db: Session,
    user: User,
    manuscript: Manuscript,
    text: str,
    limit: int = 8,
) -> dict:
    """Papers worth citing in ``text``, ranked and each with its reason.

    Citekeys come from the same source the compiled bibliography uses, so an
    inserted ``\\cite{key}`` always resolves."""
    limit = max(1, limit)
    pairs = papers_with_citekeys(db, user)
    already = cited_citekeys(manuscript.content or "")
    cited_ids = [paper.id for paper, key in pairs if key in already]
    candidates = [paper for paper, key in pairs if key not in already]
    keys = {paper.id: key for paper, key in pairs}
    if not candidates:
        return {"terms": [], "excluded": len(cited_ids), "suggestions": []}

    knobs = tuning(db)
    terms = salient_terms(text or "", knobs["max_terms"], knobs["max_phrases"])
    body = {term: _body_matches(db, term) for term in terms}
    fields = {paper.id: _searchable(paper) for paper in candidates} if terms else {}
    cociting = _cocitations(db, cited_ids, candidates)
    engagement = _engagement(db, user, knobs)

    ranked: list[tuple[float, float, int, dict]] = []
    fallbacks: list[tuple[float, int, dict]] = []
    for paper in candidates:
        relevance, matched = (
            _relevance(terms, fields, body, paper.id, knobs) if terms else (0.0, [])
        )
        co = min(cociting.get(paper.id, 0), knobs["max_cociting"])
        boost, engagement_reason = engagement.get(paper.id, (0.0, ""))
        row = {
            "paper_id": paper.id,
            "library_id": paper.library_id,
            "citekey": keys[paper.id],
            "title": paper.title,
            "authors": paper.authors,
            "year": paper.year,
        }
        if relevance or co:
            score = relevance + co * knobs["cocitation_weight"] + boost
            row["reason"] = _reason(matched, co, engagement_reason)
            row["score"] = round(score, 3)
            ranked.append((-score, -relevance, paper.id, row))
        elif engagement_reason:
            row["reason"] = engagement_reason
            row["score"] = round(boost, 3)
            fallbacks.append((-boost, paper.id, row))

    ranked.sort(key=lambda r: (r[0], r[1], r[2]))
    suggestions = [row for *_, row in ranked[:limit]]
    if len(suggestions) < limit:
        fallbacks.sort(key=lambda r: (r[0], r[1]))
        suggestions += [row for *_, row in fallbacks[: limit - len(suggestions)]]
    return {"terms": terms, "excluded": len(cited_ids), "suggestions": suggestions}

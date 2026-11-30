"""Reading-order suggestions for a project.

Which of a project's papers to read first falls out of how they cite each
other. Edges come from `citations.build_graph` — stored reference rows
matched by `citations.match_keys` — so the order sharpens as reference
lists are fetched, with no external lookups here.

The caller's unread papers form a queue ordered by two rules:

- **Prerequisites first.** When one unread paper cites another, the cited
  one comes earlier. Citation loops (companion papers, preprint versions
  citing each other) are collapsed into strongly connected components and
  read together.
- **Foundations first.** Among papers whose prerequisites are covered, the
  most urgent goes next. A paper's urgency is the highest in-project
  citation count among itself and every queued paper that builds on it, so
  the groundwork for a heavily cited paper is pulled up alongside it.

Papers in progress are offered as "continue"; papers already read are set
aside. With no reference lists stored, the queue falls back to oldest
first and says so.
"""

import heapq

from sqlalchemy import select
from sqlalchemy.orm import Session

from .citations import build_graph
from .deps import accessible_library_ids
from .models import Paper, Project, ProjectPaper, ReadingState, ReadingStatus, User

TITLE_CHARS = 60


def _short(title: str) -> str:
    title = (title or "Untitled").strip()
    if len(title) <= TITLE_CHARS:
        return f"“{title}”"
    return f"“{title[: TITLE_CHARS - 1].rstrip()}…”"


def _components(nodes: list[int], cites: dict[int, set[int]]) -> list[list[int]]:
    """Strongly connected components (iterative Tarjan)."""
    index: dict[int, int] = {}
    low: dict[int, int] = {}
    on_stack: set[int] = set()
    stack: list[int] = []
    components: list[list[int]] = []
    counter = 0
    for root in nodes:
        if root in index:
            continue
        work = [(root, iter(sorted(cites[root])))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            advanced = False
            for child in children:
                if child not in index:
                    index[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(sorted(cites[child]))))
                    advanced = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index[child])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                components.append(component)
    return components


def _order_queue(
    queue: list[int],
    cites: dict[int, set[int]],
    weight: dict[int, int],
    tiebreak: dict[int, tuple],
) -> tuple[list[int], dict[int, int], dict[int, list[int]]]:
    """Prerequisite-respecting order of the queued papers. Returns the order,
    the paper each one's urgency comes from, and each one's loop mates."""
    queued = set(queue)
    sub = {n: {m for m in cites.get(n, ()) if m in queued} for n in queue}
    components = _components(sorted(queue), sub)
    comp_of = {n: i for i, members in enumerate(components) for n in members}

    def rank(n: int) -> tuple:
        return (-weight.get(n, 0), tiebreak[n])

    comp_cites: dict[int, set[int]] = {i: set() for i in range(len(components))}
    comp_citers: dict[int, set[int]] = {i: set() for i in range(len(components))}
    for n, targets in sub.items():
        for m in targets:
            if comp_of[n] != comp_of[m]:
                comp_cites[comp_of[n]].add(comp_of[m])
                comp_citers[comp_of[m]].add(comp_of[n])
    lead = {i: min(members, key=rank) for i, members in enumerate(components)}

    # Urgency flows from citing papers down to what they cite: settle every
    # citer before the papers it cites.
    source = dict(lead)
    pending = {c: len(comp_citers[c]) for c in comp_cites}
    ready = [c for c, count in pending.items() if count == 0]
    while ready:
        c = ready.pop()
        for t in comp_cites[c]:
            if weight.get(source[c], 0) > weight.get(source[t], 0):
                source[t] = source[c]
            pending[t] -= 1
            if pending[t] == 0:
                ready.append(t)

    def priority(c: int) -> tuple:
        return (-weight.get(source[c], 0), rank(lead[c]))

    # A component becomes available once everything it cites is placed;
    # among available ones the most urgent goes next.
    waiting = {c: len(targets) for c, targets in comp_cites.items()}
    heap = [(priority(c), c) for c, count in waiting.items() if count == 0]
    heapq.heapify(heap)
    order: list[int] = []
    while heap:
        _, c = heapq.heappop(heap)
        order.extend(sorted(components[c], key=rank))
        for citer in comp_citers[c]:
            waiting[citer] -= 1
            if waiting[citer] == 0:
                heapq.heappush(heap, (priority(citer), citer))

    source_of = {n: source[comp_of[n]] for n in queue}
    loops = {
        n: [m for m in components[comp_of[n]] if m != n]
        for n in queue
        if len(components[comp_of[n]]) > 1
    }
    return order, source_of, loops


def _cited_by_phrase(count: int, citer_title: str | None) -> str:
    if count == 1 and citer_title:
        return f"cited by {_short(citer_title)} in this project"
    return f"cited by {count} of this project's papers"


def reading_order(db: Session, user: User, project: Project) -> dict:
    papers = db.scalars(
        select(Paper)
        .join(ProjectPaper, ProjectPaper.paper_id == Paper.id)
        .where(ProjectPaper.project_id == project.id)
        .order_by(Paper.id)
    ).all()
    graph = build_graph(db, list(papers), user.id)
    nodes = {node["id"]: node for node in graph["nodes"]}
    by_id = {p.id: p for p in papers}

    cites: dict[int, set[int]] = {p.id: set() for p in papers}
    citers: dict[int, set[int]] = {p.id: set() for p in papers}
    for edge in graph["edges"]:
        cites[edge["source"]].add(edge["target"])
        citers[edge["target"]].add(edge["source"])
    cited_by = {pid: len(ids) for pid, ids in citers.items()}

    states = {
        state.paper_id: state
        for state in db.scalars(
            select(ReadingState).where(
                ReadingState.user_id == user.id,
                ReadingState.paper_id.in_(list(by_id)),
            )
        )
    }
    readable = accessible_library_ids(db, user)

    def status(pid: int) -> ReadingStatus:
        state = states.get(pid)
        return state.status if state else ReadingStatus.unread

    with_refs = sum(1 for node in nodes.values() if node["has_references"])
    basis = "citations" if graph["edges"] else "year"

    def tiebreak(pid: int) -> tuple:
        paper = by_id[pid]
        retracted = nodes[pid]["retracted"]
        year = paper.year if paper.year is not None else 10_000
        return (retracted, year, (paper.title or "").lower(), pid)

    queue_ids = [pid for pid in by_id if status(pid) == ReadingStatus.unread]
    ties = {pid: tiebreak(pid) for pid in by_id}
    if basis == "citations":
        # Retracted papers drop to the bottom of their urgency band.
        strength = {
            pid: (-1 if nodes[pid]["retracted"] else cited_by[pid]) for pid in by_id
        }
        order, source_of, loops = _order_queue(queue_ids, cites, strength, ties)
    else:
        order = sorted(queue_ids, key=lambda pid: ties[pid])
        source_of, loops = {}, {}

    def item(pid: int, reason: str, builds_on: list[int] | None = None) -> dict:
        paper = by_id[pid]
        state = states.get(pid)
        openable = readable is None or paper.library_id in readable
        return {
            "id": pid,
            "title": paper.title,
            "authors": paper.authors,
            "year": paper.year,
            "venue": paper.venue,
            "openable": openable,
            "library_id": paper.library_id if openable else None,
            "has_file": bool(paper.file_path) if openable else False,
            "reading_status": status(pid).value,
            "reading_page": state.page if state else 0,
            "cited_by": cited_by[pid],
            "builds_on": builds_on or [],
            "has_references": nodes[pid]["has_references"],
            "retracted": nodes[pid]["retracted"],
            "reason": reason,
        }

    def citer_title(pid: int) -> str | None:
        only = next(iter(citers[pid]), None)
        return by_id[only].title if only is not None else None

    def compose(clauses: list[str]) -> str:
        text = "; ".join(clause for clause in clauses[:2] if clause)
        return text[:1].upper() + text[1:]

    queue = []
    placed: set[int] = set()
    for pid in order:
        paper = by_id[pid]
        clauses: list[str] = []
        builds_on = [m for m in sorted(cites[pid]) if m in placed]
        if nodes[pid]["retracted"]:
            clauses.append("marked as retracted — verify before relying on it")
        if basis == "year":
            if paper.year is not None:
                clauses.append(f"published {paper.year}: oldest first until citations are fetched")
            else:
                clauses.append("no year on record, so it follows the dated papers")
        else:
            source = source_of.get(pid, pid)
            if source != pid and cited_by[source] > cited_by[pid]:
                clauses.append(
                    f"groundwork for {_short(by_id[source].title)}, which "
                    f"{cited_by[source]} of this project's papers cite"
                )
            elif cited_by[pid]:
                clauses.append(_cited_by_phrase(cited_by[pid], citer_title(pid)))
            if pid in loops:
                mate = by_id[loops[pid][0]].title
                clauses.append(f"cites and is cited by {_short(mate)}: read them together")
            if builds_on:
                clauses.append(
                    f"builds on {_short(by_id[builds_on[0]].title)} above"
                    if len(builds_on) == 1
                    else f"builds on {len(builds_on)} papers above"
                )
            if not clauses:
                if cites[pid]:
                    clauses.append("builds on papers you have already started or read")
                elif nodes[pid]["has_references"]:
                    clauses.append("not cited by the other papers here")
                else:
                    clauses.append("no reference list yet, and none of the others cite it")
        queue.append(item(pid, compose(clauses), builds_on))
        placed.add(pid)

    in_progress = sorted(
        (pid for pid in by_id if status(pid) == ReadingStatus.reading),
        key=lambda pid: states[pid].updated_at,
        reverse=True,
    )
    continue_reading = [
        item(
            pid,
            f"In progress — you're on page {states[pid].page}"
            if states[pid].page
            else "In progress",
        )
        for pid in in_progress
    ]
    already_read = [
        item(
            pid,
            compose([_cited_by_phrase(cited_by[pid], citer_title(pid))])
            if cited_by[pid]
            else "You marked this read",
        )
        for pid in sorted(
            (pid for pid in by_id if status(pid) == ReadingStatus.read),
            key=lambda pid: (-cited_by[pid], ties[pid]),
        )
    ]

    missing = len(papers) - with_refs
    if not papers:
        note = None
    elif with_refs == 0:
        note = (
            "No reference lists are stored for this project yet, so papers are "
            "ordered oldest first. Fetching citations lets the order follow how "
            "these papers cite each other."
        )
    elif not graph["edges"]:
        note = (
            "None of this project's papers cite each other in the reference lists "
            "stored so far, so papers are ordered oldest first."
            + (f" {missing} papers still have no reference list." if missing else "")
        )
    elif missing:
        note = (
            f"{missing} of {len(papers)} papers have no reference list yet; "
            "fetching citations would sharpen this order."
        )
    else:
        note = None

    return {
        "basis": basis,
        "paper_count": len(papers),
        "papers_with_references": with_refs,
        "link_count": len(graph["edges"]),
        "suggest_fetch": bool(papers) and missing > 0,
        "note": note,
        "continue_reading": continue_reading,
        "queue": queue,
        "read": already_read,
    }

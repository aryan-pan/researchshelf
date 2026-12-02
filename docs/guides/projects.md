# Projects: workspaces with a discovery inbox

A project is a workspace around one research question:

- a **brief** (Markdown) stating the intent and scope — also the context
  [agents](agents.md) receive;
- **keywords** the built-in discovery watches;
- **papers** pulled from any of your libraries;
- an **inbox** of suggested papers to accept or dismiss like email;
- **manuscripts** — the Write tab holds LaTeX drafts attached to the
  project.

## The inbox

Suggestions arrive from four sources, deduplicated against each other
and the project's papers:

1. **arXiv** keyword search (refreshed automatically when you open the
   project);
2. **OpenAlex** — journals and conferences beyond preprints;
3. **RSS/Atom feeds** you subscribe in the inbox tab — journal alerts,
   conference pages, lab blogs;
4. **Agents** posting candidates with a reason each.

Accepting a suggestion that matches a paper already in one of your
libraries links it into the project automatically.

## The graph

The project's citation graph shows how the collected papers relate to
each other — same reference data as the library graph, scoped to the
research question.

## Working on a project together

**👥 Collaborators** (on the project page, owner only) invites people by
email:

- **Viewer** — follows the papers, inbox, and manuscripts read-only;
- **Editor** — adds papers, triages the inbox, manages feeds, and
  co-writes the project's manuscripts;
- **Owner** — all of the above plus managing members and deleting the
  project.

Everyone shares the same papers, inbox, and manuscripts, so a shared
project is a shared writing room: co-authors open the Write tab and edit
the same drafts. The creator is always an owner.

## Getting the papers out, and sharing them

**↓ BibTeX** on the Papers tab exports the project's papers with the same
citekeys their libraries' exports use, so `\cite{...}` keys stay stable
however you slice the shelf.

**🔗 Share** mints a public read-only link to the project's papers — a
reading list a supervisor or collaborator can open with no account. It
needs no ResearchShelf account, unlike the collaborator roles above. PDF
downloads are off unless you allow them, expiry is optional, and revoking
the link cuts access immediately. See
[sharing outside ResearchShelf](library.md#sharing-outside-researchshelf)
for exactly what a link does and does not expose.

## Shared notebook

The project's **Notebook** tab collects entries members have shared with
it — reading notes, experiment logs, meeting notes, ideas — newest first.
Write one with **+ New entry** (editors), or from the Notebook page by
choosing the project under "Shared with". Members are notified of new
entries; only the author can edit one, and the project owner can remove
any. Link papers with **Link paper** and the entry shows up on each
paper's page.

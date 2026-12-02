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

## Field

Each project has a field (in **Brief & keywords**, or when creating it):
general, computer science, biomedical, psychology, social sciences,
physical sciences or humanities. It only sets defaults — biomedical and
psychology projects search PubMed for their keywords, each field suggests
its own matrix columns and exclusion reasons — and every feature works in
every field.

## Systematic review

The **Review** tab runs a systematic review over the project's papers:

1. **Protocol** — the question, PICO, inclusion and exclusion criteria,
   and the reasons screeners pick when excluding. Turn on **two
   independent reviewers** for dual screening.
2. **Screening** — title & abstract first, then full text for what was
   included. Choose Include, Exclude (then why) or Maybe on each paper. With
   two reviewers you don't see the other's decision until you've made
   yours; disagreements land under **Conflicts** for anyone to resolve.
   Agreement (and Cohen's κ) shows above the list.
3. **PRISMA** — the flow diagram's numbers as you go, downloadable as an
   SVG, plus the full screening log as CSV.

## Literature matrix

The **Matrix** tab is a table with a row per paper and a column per thing
you extract — method, sample size, findings, risk of bias. Start from
**Suggested columns** for the project's field or add your own (text,
number, choice, yes/no). Cells save as you type; **Only papers the review
included** narrows it to the final set; export it as CSV.


## Team tools

Projects can also run the team around the papers. Open the **＋** after
the project's tabs and pick what you need; a tool's tab stays once it has
something in it.

- **Tasks** — who does what by when. Assign a task and its owner is
  notified; they can move it along the board themselves.
- **Milestones** — chapters, proposals, defences. The student submits a
  milestone for sign-off; the named reviewer (or a project owner) signs
  it off or sends it back with what to change.
- **Reading group** — schedule a journal-club session on one of the
  project's papers, with a place or video link, presenter and agenda.
  Members answer Going / Maybe / Can't; afterwards, note the takeaways.
  Discuss in the paper itself with group highlights and comments.
- **Wiki** — pages for newcomers and conventions, with links to papers
  (`/papers/123`). Pin the page to start from; earlier versions can be
  restored.

## Meta-analysis and risk of bias

For a systematic review, two more tools sit behind the **＋**:

- **∑ Meta-analysis** — create an analysis for one outcome, choose the
  effect measure (mean difference, standardised mean difference, odds or
  risk ratio) and the model (random effects by default), then add the
  included studies and type in each group's numbers. If a paper reports
  only an effect with its confidence interval, tick **reported estimate**
  and enter that instead. The forest plot, pooled effect and
  heterogeneity (I², τ²) update as you type; download the plot as SVG or
  the data as CSV. Agents connected over MCP can fill in study data too.
- **⚖ Risk of bias** — pick RoB 2 (randomised trials) or ROBINS-I
  (non-randomised studies) and **Assess** each study domain by domain.
  Two reviewers judge independently: you see a colleague's judgments only
  after making your own. Where you differ, **Reconcile** records the
  agreed judgment. The agreed overall judgment also appears beside each
  study in the forest plot.

## Grants

**💰 Grants** (behind the **＋**) keeps a project's funding applications in
one place: the funder and call, the amount, the deadline, who leads it
and where it stands. Move an application along with one click (start
drafting, mark submitted, awarded or declined); totals at the top show
what is under review and what has been won.

Fold open **Who funds work like this?** to search funded awards in NIH
RePORTER and the NSF award database — the programmes, amounts and
investigators behind work like yours — and start tracking an application
to the same funder from any result.

Deadlines, milestones, reading-group sessions and your own tasks can
follow you into Google Calendar, Outlook or Apple Calendar: in Settings ›
Notifications choose **Get a calendar address** and subscribe to it.

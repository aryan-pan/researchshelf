# Reading, annotating, listening

## The reader

Built on pdf.js with real text selection, lazy page rendering, zoom, and
reading-progress sync — start on the desktop, continue on your phone
from the same page. Reading states (Inbox / Reading / Read) drive the
library's triage filters.

### Text view

**Aa** in the reader's toolbar reflows the paper's text to fit the
screen, which is easier on a phone. Make the text larger or smaller,
choose a typeface (“Easier to read” is a plain sans-serif with wider
spacing that many dyslexic readers prefer), add wide spacing, or tint
the background to cut glare. Your choices follow you to every paper and
device; they are also under **Settings → Reader**. Figures, tables and
equations stay in the PDF view: press **Aa** again to return to the page
you were on.

### Equations and tables out of the PDF

Draw an area box (**▭**) around an equation and choose **∑ LaTeX**, or
around a table and choose **▦ CSV**. A model that reads images
transcribes it; copy the result, or download the table as `.csv`. Check
it against the paper: models can misread. These buttons appear only
when an AI model is available to you, and the model must accept images
(Claude, the GPT models and vision models in Ollama such as
`llama3.2-vision` do).

### Side by side

When a citation in the text points to a paper in your library, its
popover offers **◫ Side by side**: the two papers open next to each
other (one above the other on a phone), each with its own highlights,
explanations and text view. **⇄ Swap** switches sides; **Second only**
carries on with the cited paper.

## How a paper is cited

On a paper's page, open **How it's cited in this library** to see the
sentences in which other papers in the same library cite it. With an AI
model available, each sentence is labelled **Supports**, **Contrasts** or
**Mentions**, and you can filter by label: a fast way to find who
disagrees with a result. The labels come from a model and can be wrong;
the sentence is always shown.

## Explain this

Select a passage and choose **✨ Explain** to have it explained in plain
language, a term or symbol defined as the paper uses it, the passage
rewritten for a newcomer, or translated. The answer draws on the text
around the selection and isn't saved; Esc closes it. The button appears
only when an AI model is available to you — the server's, or your own.

### Using your own model

Under **Settings → AI connection** you can use your own model for your
requests (if your admin allows it):

- **Continue with ChatGPT** uses the AI allowance in your ChatGPT plan.
  Sign in at ChatGPT and approve ResearchShelf. The tab then ends on a
  page that doesn't load, at an address starting
  `http://127.0.0.1:1455/auth/callback` — that's expected: copy the whole
  address and paste it into the page. Usage counts against your plan;
  “Manage usage” opens ChatGPT's settings.
- **Claude API key** or **OpenAI API key**, billed to that account.
  Claude subscriptions (Pro/Max) can't be used by other apps; an API key
  from the Claude Console works.

Disconnect any time; your features go back to the server's model.

## Ask this paper

The **Ask this paper** card on the paper page answers a question from the
paper's own text — "what sample size?", "what are the limitations?" — and
cites the passages it used; each citation opens the reader at that page.
A project's **✦ Ask** button does the same across the project's papers.
It needs the writing assistant set up by an admin; when its endpoint is
remote the card says where passages are sent.

With an embedding model configured as well, the search dialog adds
**Related by meaning** results, papers get a **Similar papers** card, and
questions retrieve passages by meaning instead of keywords. Editors can
index a library at once with **✦ Semantic index**; new papers are indexed
in the background.

## Group highlights & comments

Select text → pick a highlight color or start a comment thread.
Annotations are **group-wide** (the Google-Docs model): every library
member sees them, replies inline, and clicks a thread to jump to the
passage. Threads update live while the reader is open. Highlights flow
into your notes export, and **⇓ Highlighted PDF** ships them inside the
file as standard PDF annotations.

To mark a figure, table or equation, switch on **▭** in the reader bar
and drag a box around it. The area keeps a snapshot image in the thread
panel, travels into the highlighted PDF as a box, and appears in your
notes export.

Notes, by contrast, are **private**: per paper, per user, Markdown, and
they assemble into a per-library literature-review document.

## Listening (text-to-speech)

Any paper can be narrated like an audiobook: the **Listen** card on the
paper page generates narration (bibliography skipped) and embeds a
player with speed control and per-device resume. In the reader, the 🎧
bar adds **click-to-jump**: click any sentence — or select text →
"🎧 From here" — and narration resumes from that passage.

An admin picks the voice under **Settings → Server → Listening**:

- **Kokoro** — open-weights model running on your server; natural
  voices, nothing leaves the machine. Needs
  `uv tool install --force "researchshelf[tts]"` (or the pip equivalent
  in the server's environment) plus the `espeak-ng` system package.
- **OpenAI** or **ElevenLabs** — API keys; paper text is sent to the
  provider and billed per character.

## Summaries and flashcards

With the writing assistant set up, a paper's page has **✦ Summarize this
paper**: a short summary with TL;DR, contributions, methods, results and
limitations, each claim with its page. Everyone who can read the paper
sees it; check it against the paper.

The **Flashcards** card makes study cards: **From my highlights** turns
each of your highlights into a fill-in-the-blank card, **Write cards for
me** has the assistant write some from the paper, and **+ Card** adds
your own. Study due cards at **/study** (Space shows the answer, 1–4
grades it); cards you know come back less often. **Export for Anki**
downloads them all as a TSV file.

## Reading offline

On a paper's page, **⤓ Save offline** keeps the PDF, your highlights and
your place in this browser. Saved papers are listed on Home and open in
the reader with no connection (on a plane, say); highlights and notes you
make while offline won't save until you reconnect. Signing out removes
the saved copies. To get an app icon, use your browser's **Install** or
**Add to Home Screen**.

## A weekly reading goal

In Settings › Preferences › Reader, set **Weekly reading goal** to the
number of papers you mean to finish each week. Home then shows how far
along you are, and the last eight weeks at a glance; a paper counts when
you mark it read. Set it back to 0 to hide it.

# Reading, annotating, listening

## The reader

Built on pdf.js with real text selection, lazy page rendering, zoom, and
reading-progress sync — start on the desktop, continue on your phone
from the same page. Reading states (Inbox / Reading / Read) drive the
library's triage filters.

## Group highlights & comments

Select text → pick a highlight color or start a comment thread.
Annotations are **group-wide** (the Google-Docs model): every library
member sees them, replies inline, and clicks a thread to jump to the
passage. Threads update live while the reader is open. Highlights flow
into your notes export, and **⇓ Highlighted PDF** ships them inside the
file as standard PDF annotations.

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

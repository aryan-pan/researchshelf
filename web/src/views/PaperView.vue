<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, currentUser } from '../api.js'

const props = defineProps({ id: String })

const paper = ref(null)
const library = ref(null)
const readingState = ref(null)
const note = ref('')
const noteStatus = ref('')
const bibtex = ref('')
const copied = ref('')
const editing = ref(false)
const editForm = ref({})
const editError = ref('')

let noteTimer = null
let savedNote = ''

const canEdit = computed(() =>
  library.value && (['editor', 'owner'].includes(library.value.my_role) || currentUser.value?.is_admin)
)
const citekey = computed(() => {
  const match = bibtex.value.match(/@article\{([^,]+),/)
  return match ? match[1] : ''
})
const citeCommand = computed(() => '\\cite{' + citekey.value + '}')
const statuses = [
  { value: 'unread', label: 'Inbox' },
  { value: 'reading', label: 'Reading' },
  { value: 'read', label: 'Read' },
]

onMounted(async () => {
  paper.value = await api(`/api/papers/${props.id}`)
  const [lib, state, noteData, bib] = await Promise.all([
    api(`/api/libraries/${paper.value.library_id}`),
    api(`/api/papers/${props.id}/reading-state`),
    api(`/api/papers/${props.id}/note`),
    api(`/api/papers/${props.id}/export.bib`, { raw: true }),
  ])
  library.value = lib
  readingState.value = state || { status: 'unread', page: 0 }
  note.value = savedNote = noteData?.content_md || ''
  bibtex.value = bib
})

onBeforeUnmount(() => {
  clearTimeout(noteTimer)
  if (note.value !== savedNote) saveNote()
})

async function setStatus(status) {
  readingState.value = await api(`/api/papers/${props.id}/reading-state`, {
    method: 'PUT',
    body: { status, page: readingState.value.page },
  })
}

function onNoteInput() {
  noteStatus.value = 'unsaved'
  clearTimeout(noteTimer)
  noteTimer = setTimeout(saveNote, 900)
}

async function saveNote() {
  try {
    await api(`/api/papers/${props.id}/note`, { method: 'PUT', body: { content_md: note.value } })
    savedNote = note.value
    noteStatus.value = 'saved'
    setTimeout(() => { if (noteStatus.value === 'saved') noteStatus.value = '' }, 1600)
  } catch {
    noteStatus.value = 'error'
  }
}

async function copy(text, which) {
  await navigator.clipboard.writeText(text)
  copied.value = which
  setTimeout(() => (copied.value = ''), 1400)
}

function startEdit() {
  editForm.value = {
    title: paper.value.title,
    authors: paper.value.authors.join(', '),
    year: paper.value.year,
    venue: paper.value.venue,
    doi: paper.value.doi,
    arxiv_id: paper.value.arxiv_id,
    abstract: paper.value.abstract,
  }
  editError.value = ''
  editing.value = true
}

async function saveEdit() {
  try {
    paper.value = await api(`/api/papers/${props.id}`, {
      method: 'PATCH',
      body: {
        ...editForm.value,
        year: editForm.value.year ? Number(editForm.value.year) : null,
        authors: editForm.value.authors.split(',').map((a) => a.trim()).filter(Boolean),
      },
    })
    bibtex.value = await api(`/api/papers/${props.id}/export.bib`, { raw: true })
    editing.value = false
  } catch (e) {
    editError.value = e.message
  }
}
</script>

<template>
  <div v-if="paper && readingState" class="paper">
    <nav class="breadcrumb small">
      <router-link :to="`/libraries/${paper.library_id}`">← {{ library?.name || 'Library' }}</router-link>
    </nav>

    <template v-if="!editing">
      <h1 class="display title">{{ paper.title }}</h1>
      <p class="muted byline">
        {{ paper.authors.join(', ') }}
        <template v-if="paper.venue"> · {{ paper.venue }}</template>
        <template v-if="paper.year"> · {{ paper.year }}</template>
      </p>
      <p class="ids small">
        <a v-if="paper.doi" :href="`https://doi.org/${paper.doi}`" target="_blank" rel="noopener">doi:{{ paper.doi }}</a>
        <a v-if="paper.arxiv_id" :href="`https://arxiv.org/abs/${paper.arxiv_id}`" target="_blank" rel="noopener">arXiv:{{ paper.arxiv_id }}</a>
      </p>
    </template>

    <form v-else class="card edit-card" @submit.prevent="saveEdit">
      <div><label>Title</label><input v-model="editForm.title" required /></div>
      <div><label>Authors (comma-separated)</label><input v-model="editForm.authors" /></div>
      <div class="edit-row">
        <div><label>Year</label><input v-model="editForm.year" type="number" /></div>
        <div><label>Venue</label><input v-model="editForm.venue" /></div>
      </div>
      <div class="edit-row">
        <div><label>DOI</label><input v-model="editForm.doi" class="mono" /></div>
        <div><label>arXiv id</label><input v-model="editForm.arxiv_id" class="mono" /></div>
      </div>
      <div><label>Abstract</label><textarea v-model="editForm.abstract" rows="4" /></div>
      <p v-if="editError" class="error-text">{{ editError }}</p>
      <div class="edit-actions">
        <button type="button" class="btn btn-ghost" @click="editing = false">Cancel</button>
        <button class="btn btn-primary">Save details</button>
      </div>
    </form>

    <div class="action-bar">
      <router-link :to="`/papers/${id}/read`" class="btn btn-primary">
        ▸ {{ readingState.page > 0 ? `Continue on page ${readingState.page}` : 'Read PDF' }}
      </router-link>
      <div class="chips" role="tablist" aria-label="Reading status">
        <button
          v-for="s in statuses" :key="s.value" class="chip"
          :class="{ active: readingState.status === s.value }"
          @click="setStatus(s.value)"
        >{{ s.label }}</button>
      </div>
      <button v-if="canEdit && !editing" class="btn btn-ghost" @click="startEdit">Edit details</button>
    </div>

    <section v-if="paper.abstract && !editing" class="card block">
      <h2 class="block-title">Abstract</h2>
      <p class="abstract">{{ paper.abstract }}</p>
    </section>

    <section class="card block">
      <div class="block-head">
        <h2 class="block-title">My notes</h2>
        <span class="muted small" aria-live="polite">
          {{ noteStatus === 'saved' ? 'Saved' : noteStatus === 'unsaved' ? 'Saving…' : noteStatus === 'error' ? 'Save failed' : '' }}
        </span>
      </div>
      <textarea
        v-model="note" rows="6" @input="onNoteInput"
        placeholder="Markdown. Private to you — exports into your library-wide notes document."
      />
    </section>

    <section class="card block">
      <div class="block-head">
        <h2 class="block-title">Cite</h2>
        <div class="cite-actions">
          <button v-if="citekey" class="btn small-btn" @click="copy(citeCommand, 'key')">
            {{ copied === 'key' ? 'Copied ✓' : citeCommand }}
          </button>
          <button class="btn small-btn" @click="copy(bibtex, 'bib')">
            {{ copied === 'bib' ? 'Copied ✓' : 'Copy BibTeX' }}
          </button>
        </div>
      </div>
      <pre class="bibtex mono">{{ bibtex.trim() }}</pre>
    </section>
  </div>
</template>

<style scoped>
.paper { max-width: 760px; }
.breadcrumb { margin-bottom: 14px; }
.title { font-size: clamp(22px, 4.5vw, 30px); margin-bottom: 8px; text-wrap: balance; }
.byline { margin-bottom: 4px; }
.ids { display: flex; gap: 14px; margin-bottom: 6px; }

.action-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin: 18px 0 22px;
}
.chips { display: flex; gap: 8px; }

.block { padding: 18px; margin-bottom: 14px; }
.block-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
.block-title { font-size: 13.5px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-2); }
.block > .block-title { margin-bottom: 10px; }
.abstract { line-height: 1.65; }

.cite-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.small-btn { min-height: 32px; padding: 4px 12px; font-size: 13px; }
.bibtex {
  background: var(--surface-2);
  border-radius: var(--radius-sm);
  padding: 12px 14px;
  overflow-x: auto;
  font-size: 12.5px;
  line-height: 1.55;
}

.edit-card { padding: 18px; display: flex; flex-direction: column; gap: 12px; margin-bottom: 6px; }
.edit-row { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.edit-actions { display: flex; justify-content: flex-end; gap: 8px; }
@media (max-width: 520px) {
  .edit-row { grid-template-columns: 1fr; }
}
</style>

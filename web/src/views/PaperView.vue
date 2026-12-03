<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, apiForm, currentUser, downloadBlob, reportError, token } from '../api.js'
import { formatSize } from '../format.js'
import { prefs } from '../prefs.js'
import ItemFields from '../components/ItemFields.vue'
import NotebookCards from '../components/NotebookCards.vue'
import AskPanel from '../components/AskPanel.vue'
import PaperSummary from '../components/PaperSummary.vue'
import ScholarlyFacts from '../components/ScholarlyFacts.vue'
import CitationContexts from '../components/CitationContexts.vue'
import PaperFlashcards from '../components/PaperFlashcards.vue'
import { loadSemanticStatus, semanticStatus } from '../semantic.js'
import { isSaved, offlineSupported, removeOffline, saveOffline } from '../offline.js'
import { loadItemTypes, typeInfo, typeLabel } from '../itemTypes.js'
import { journalTick, offerUndo } from '../undo.js'

const props = defineProps({ id: String })

const retractionReasons = computed(() => {
  const notices = (paper.value?.notices || []).filter((n) => n.nature === 'Retraction')
  return notices.length ? notices[notices.length - 1].reasons : []
})
// Corrections and expressions of concern; a retraction has its own banner,
// and a reinstatement only matters next to the retraction it reverses.
const otherNotices = computed(() => (paper.value?.notices || []).filter(
  (n) => n.nature === 'Expression of concern' || n.nature === 'Correction'
    || (n.nature === 'Reinstatement' && !paper.value.retracted)))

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
const attachments = ref([])
const attachmentInput = ref(null)
const attachmentBusy = ref(false)
const attachmentError = ref('')
const tags = ref([])
const newTag = ref('')
const links = ref(null)
const pdfInput = ref(null)
const pdfBusy = ref(false)
const pdfError = ref('')
const collections = ref([])
const myCollections = ref([])
const addCollectionId = ref('')
const audio = ref(null)
const audioBusy = ref(false)
const audioError = ref('')
const audioPlayer = ref(null)
const playbackRate = ref(prefs.value.narration_speed)
const ocrStatus = ref(null)
const ocrBusy = ref(false)
const ocrError = ref('')
let audioJobTimer = null
let audioPosTimer = 0
let ocrJobTimer = null
let alive = true
const loadError = ref('')
const partialError = ref('')
const noteUnavailable = ref(false)


const publishedUpdate = ref(null)
const publishedUpdateBusy = ref(false)
const publishedUpdateError = ref('')

const RATES = [1, 1.25, 1.5, 2]
const audioSrc = computed(() =>
  audio.value ? `/api/papers/${props.id}/audio/file?token=${encodeURIComponent(token.value)}` : ''
)

let noteTimer = null
let savedNote = ''

const router = useRouter()

async function deletePaper() {
  const ok = window.confirm(
    `Delete “${paper.value.title}”? Its highlights, notes and tags go too, for everyone. ` +
      'A PDF uploaded to the server is deleted; a file in a folder you chose stays on ' +
      "disk and won't be re-imported. This can't be undone.",
  )
  if (!ok) return
  try {
    const libraryId = paper.value.library_id
    await api(`/api/papers/${props.id}`, { method: 'DELETE' })
    router.replace(`/libraries/${libraryId}`)
  } catch (e) {
    reportError(e, "Couldn't delete the paper")
  }
}

const canEdit = computed(() =>
  library.value && (['editor', 'owner'].includes(library.value.my_role) || currentUser.value?.is_admin)
)
const citekey = computed(() => {
  // Any entry type, not just @article — the backend is free to emit others.
  const match = bibtex.value.match(/@\w+\{([^,]+),/)
  return match ? match[1] : ''
})
const citeCommand = computed(() => '\\cite{' + citekey.value + '}')
const statuses = [
  { value: 'unread', label: 'Inbox' },
  { value: 'reading', label: 'Reading' },
  { value: 'read', label: 'Read' },
]

// An undo or redo elsewhere may have changed what this page shows.
watch(journalTick, async () => {
  try {
    const [fresh, freshTags, freshCollections, freshBib] = await Promise.all([
      api(`/api/papers/${props.id}`),
      api(`/api/papers/${props.id}/tags`),
      api(`/api/papers/${props.id}/collections`),
      api(`/api/papers/${props.id}/export.bib`, { raw: true }),
    ])
    paper.value = fresh
    tags.value = freshTags
    myCollections.value = freshCollections
    bibtex.value = freshBib
    editing.value = false
  } catch {
    /* the paper may be gone; the next navigation shows that */
  }
})

onMounted(async () => {
  try {
    paper.value = await api(`/api/papers/${props.id}`)
  } catch (e) {
    loadError.value = e.message
    return
  }
  const results = await Promise.allSettled([
    api(`/api/libraries/${paper.value.library_id}`),
    api(`/api/papers/${props.id}/reading-state`),
    api(`/api/papers/${props.id}/note`),
    api(`/api/papers/${props.id}/export.bib`, { raw: true }),
    api(`/api/papers/${props.id}/attachments`),
    api(`/api/papers/${props.id}/tags`),
    api(`/api/papers/${props.id}/links`),
    api(`/api/papers/${props.id}/audio`),
    api(`/api/papers/${props.id}/published-update`),
    paper.value.file_path ? api(`/api/papers/${props.id}/ocr`) : Promise.resolve(null),
    api(`/api/libraries/${paper.value.library_id}/collections`),
    api(`/api/papers/${props.id}/collections`),
  ])
  const value = (i, fallback) => (results[i].status === 'fulfilled' ? results[i].value : fallback)
  library.value = value(0, null)
  readingState.value = value(1, null) || { status: 'unread', page: 0 }
  // Without the saved note, autosave would overwrite it with an empty one.
  noteUnavailable.value = results[2].status === 'rejected'
  note.value = savedNote = value(2, null)?.content_md || ''
  bibtex.value = value(3, '')
  attachments.value = value(4, [])
  tags.value = value(5, [])
  links.value = value(6, null)
  audio.value = value(7, null)
  publishedUpdate.value = value(8, null)
  ocrStatus.value = value(9, null)
  collections.value = value(10, [])
  myCollections.value = value(11, [])
  const failed = results.find((r) => r.status === 'rejected')
  if (failed) partialError.value = `Parts of this page couldn't load: ${failed.reason.message}`
})

const inCollections = computed(() =>
  collections.value.filter((c) => myCollections.value.includes(c.id))
)
const availableCollections = computed(() =>
  collections.value.filter((c) => !myCollections.value.includes(c.id))
)

async function addToCollection() {
  const id = Number(addCollectionId.value)
  if (!id) return
  try {
    await api(`/api/collections/${id}/papers/${props.id}`, { method: 'PUT' })
    myCollections.value = [...myCollections.value, id]
    offerUndo(paper.value.library_id, `Added to “${collections.value.find((c) => c.id === id)?.name}”.`)
  } catch (e) {
    reportError(e, "Couldn't add to the collection")
  } finally {
    addCollectionId.value = ''
  }
}

async function removeFromCollection(collection) {
  try {
    await api(`/api/collections/${collection.id}/papers/${props.id}`, { method: 'DELETE' })
    myCollections.value = myCollections.value.filter((id) => id !== collection.id)
    offerUndo(paper.value.library_id, `Removed from “${collection.name}”.`)
  } catch (e) {
    reportError(e, "Couldn't remove from the collection")
  }
}

async function addTag() {
  const name = newTag.value.trim()
  if (!name) return
  newTag.value = ''
  try {
    tags.value = await api(`/api/papers/${props.id}/tags`, {
      method: 'PUT',
      body: { tags: [...tags.value, name] },
    })
    offerUndo(paper.value.library_id, `Tagged “${name}”.`)
  } catch (e) {
    newTag.value = name
    reportError(e, "Couldn't add the tag")
  }
}

async function removeTag(name) {
  try {
    tags.value = await api(`/api/papers/${props.id}/tags`, {
      method: 'PUT',
      body: { tags: tags.value.filter((t) => t !== name) },
    })
    offerUndo(paper.value.library_id, `Removed the tag “${name}”.`)
  } catch (e) {
    reportError(e, "Couldn't remove the tag")
  }
}

async function attachPdf(file) {
  if (!file) return
  pdfBusy.value = true
  pdfError.value = ''
  try {
    const form = new FormData()
    form.append('file', file)
    paper.value = await apiForm(`/api/papers/${props.id}/file`, form)
  } catch (e) {
    pdfError.value = e.message
  } finally {
    pdfBusy.value = false
    if (pdfInput.value) pdfInput.value.value = ''
  }
}

async function addAttachments(fileList) {
  if (!fileList?.length) return
  attachmentBusy.value = true
  attachmentError.value = ''
  try {
    const form = new FormData()
    for (const file of fileList) form.append('files', file)
    await apiForm(`/api/papers/${props.id}/attachments`, form)
    attachments.value = await api(`/api/papers/${props.id}/attachments`)
  } catch (e) {
    attachmentError.value = e.message
  } finally {
    attachmentBusy.value = false
    if (attachmentInput.value) attachmentInput.value.value = ''
  }
}

async function removeAttachment(attachment) {
  attachmentError.value = ''
  try {
    await api(`/api/attachments/${attachment.id}`, { method: 'DELETE' })
    attachments.value = attachments.value.filter((a) => a.id !== attachment.id)
  } catch (e) {
    attachmentError.value = e.message
  }
}

onBeforeUnmount(() => {
  alive = false
  clearTimeout(noteTimer)
  clearInterval(audioJobTimer)
  clearInterval(ocrJobTimer)
  saveAudioPosition()
  if (note.value !== savedNote) saveNote()
})

/* ---------- search text (OCR for scanned PDFs) ---------- */

async function runOcr() {
  ocrBusy.value = true
  ocrError.value = ''
  try {
    const job = await api(`/api/papers/${props.id}/ocr`, { method: 'POST' })
    if (!alive) return
    clearInterval(ocrJobTimer)
    ocrJobTimer = setInterval(async () => {
      try {
        const current = await api(`/api/jobs/${job.id}`)
        if (current.status === 'running') return
        clearInterval(ocrJobTimer)
        ocrBusy.value = false
        if (current.status === 'failed') ocrError.value = current.error
        else ocrStatus.value = await api(`/api/papers/${props.id}/ocr`)
      } catch (e) {
        clearInterval(ocrJobTimer)
        ocrBusy.value = false
        ocrError.value = e.message
      }
    }, 1500)
  } catch (e) {
    ocrError.value = e.message
    ocrBusy.value = false
  }
}

async function removeOcr() {
  ocrError.value = ''
  try {
    await api(`/api/papers/${props.id}/ocr`, { method: 'DELETE' })
    ocrStatus.value = await api(`/api/papers/${props.id}/ocr`)
  } catch (e) {
    ocrError.value = e.message
  }
}

/* ---------- listen (text-to-speech narration) ---------- */

async function generateAudio() {
  audioBusy.value = true
  audioError.value = ''
  try {
    const job = await api(`/api/papers/${props.id}/audio`, { method: 'POST' })
    if (!alive) return
    clearInterval(audioJobTimer)
    audioJobTimer = setInterval(async () => {
      try {
        const current = await api(`/api/jobs/${job.id}`)
        if (current.status === 'running') return
        clearInterval(audioJobTimer)
        audioBusy.value = false
        if (current.status === 'failed') audioError.value = current.error
        else audio.value = await api(`/api/papers/${props.id}/audio`)
      } catch (e) {
        clearInterval(audioJobTimer)
        audioBusy.value = false
        audioError.value = e.message
      }
    }, 1500)
  } catch (e) {
    audioError.value = e.message
    audioBusy.value = false
  }
}

async function removeAudio() {
  audioError.value = ''
  try {
    await api(`/api/papers/${props.id}/audio`, { method: 'DELETE' })
    audio.value = null
  } catch (e) {
    audioError.value = e.message
  }
}

function setRate(rate) {
  playbackRate.value = rate
  if (audioPlayer.value) audioPlayer.value.playbackRate = rate
}

watch(() => prefs.value.narration_speed, setRate)

function skip(seconds) {
  const el = audioPlayer.value
  if (!el) return
  el.currentTime = Math.min(Math.max(0, el.currentTime + seconds), el.duration || Infinity)
}

function onAudioLoaded() {
  const saved = Number(localStorage.getItem(`rs-audio-pos-${props.id}`) || 0)
  const el = audioPlayer.value
  if (el && saved > 5 && saved < el.duration - 5) el.currentTime = saved
  if (el) el.playbackRate = playbackRate.value
}

function onAudioTime() {
  const now = Date.now()
  if (now - audioPosTimer > 5000) {
    audioPosTimer = now
    saveAudioPosition()
  }
}

function saveAudioPosition() {
  const el = audioPlayer.value
  if (el && el.currentTime > 5 && el.currentTime < el.duration - 5) {
    localStorage.setItem(`rs-audio-pos-${props.id}`, String(el.currentTime))
  } else if (el && el.duration && el.currentTime >= el.duration - 5) {
    localStorage.removeItem(`rs-audio-pos-${props.id}`)
  }
}

async function acceptPublishedUpdate() {
  publishedUpdateBusy.value = true
  publishedUpdateError.value = ''
  try {
    paper.value = await api(`/api/papers/${props.id}/published-update/accept`, { method: 'POST' })
    bibtex.value = await api(`/api/papers/${props.id}/export.bib`, { raw: true })
    publishedUpdate.value = null
    offerUndo(paper.value.library_id, 'Published version filled in.')
  } catch (e) {
    publishedUpdateError.value = e.message
  } finally {
    publishedUpdateBusy.value = false
  }
}

async function dismissPublishedUpdate() {
  publishedUpdateBusy.value = true
  publishedUpdateError.value = ''
  try {
    await api(`/api/papers/${props.id}/published-update/dismiss`, { method: 'POST' })
    publishedUpdate.value = null
    offerUndo(paper.value.library_id, 'Published version filled in.')
  } catch (e) {
    publishedUpdateError.value = e.message
  } finally {
    publishedUpdateBusy.value = false
  }
}

async function setStatus(status) {
  try {
    readingState.value = await api(`/api/papers/${props.id}/reading-state`, {
      method: 'PUT',
      body: { status, page: readingState.value.page },
    })
  } catch (e) {
    reportError(e, "Couldn't update the reading status")
  }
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
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    reportError("Couldn't copy — the browser blocked clipboard access")
    return
  }
  copied.value = which
  setTimeout(() => (copied.value = ''), 1400)
}

function visibleField(key) {
  return Boolean(typeInfo(editForm.value.item_type)?.fields.some((f) => f.key === key))
}

const detailRows = computed(() => {
  const info = typeInfo(paper.value?.item_type)
  const details = paper.value?.details || {}
  const known = (info?.fields || []).filter((f) => details[f.key])
  return known.map((f) => ({ key: f.key, label: f.label, value: details[f.key] }))
})

onMounted(loadItemTypes)

const backlinks = ref([])
const similar = ref([])
const alertsOn = ref(false)
const offlineBusy = ref(false)

async function toggleOffline() {
  offlineBusy.value = true
  try {
    if (isSaved(paper.value.id)) await removeOffline(paper.value.id)
    else await saveOffline(paper.value)
  } catch (e) {
    reportError(e, "Couldn't save the paper for offline reading")
  } finally {
    offlineBusy.value = false
  }
}
loadSemanticStatus()
const citationWatch = ref(null)
onMounted(async () => {
  const status = await api('/api/me/alerts/status').catch(() => null)
  alertsOn.value = !!status?.enabled
  if (alertsOn.value) {
    citationWatch.value = await api(`/api/papers/${props.id}/citation-watch`).catch(() => null)
  }
})

async function toggleCitationWatch() {
  try {
    if (citationWatch.value) {
      await api(`/api/papers/${props.id}/citation-watch`, { method: 'DELETE' })
      citationWatch.value = null
    } else {
      citationWatch.value = await api(`/api/papers/${props.id}/citation-watch`, { method: 'PUT' })
    }
  } catch (e) {
    reportError(e, "Couldn't change the citation alert")
  }
}
onMounted(async () => {
  backlinks.value = await api(`/api/papers/${props.id}/notebook`).catch(() => [])
})
onMounted(async () => {
  similar.value = await api(`/api/papers/${props.id}/similar`).catch(() => [])
})

function startEdit() {
  editForm.value = {
    title: paper.value.title,
    authors: paper.value.authors.join(', '),
    year: paper.value.year,
    venue: paper.value.venue,
    doi: paper.value.doi,
    arxiv_id: paper.value.arxiv_id,
    abstract: paper.value.abstract,
    item_type: paper.value.item_type || 'article',
    details: { ...(paper.value.details || {}) },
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
        // Fields the old type had and the new one doesn't are cleared.
        details: Object.fromEntries(
          [...new Set([...Object.keys(paper.value.details || {}), ...Object.keys(editForm.value.details)])]
            .map((k) => [k, visibleField(k) ? editForm.value.details[k] || '' : '']),
        ),
        year: editForm.value.year ? Number(editForm.value.year) : null,
        authors: editForm.value.authors.split(',').map((a) => a.trim()).filter(Boolean),
      },
    })
    bibtex.value = await api(`/api/papers/${props.id}/export.bib`, { raw: true })
    editing.value = false
    offerUndo(paper.value.library_id, 'Details saved.')
  } catch (e) {
    editError.value = e.message
  }
}
</script>

<template>
  <div v-if="loadError" class="empty card">
    <span class="glyph">⚠️</span>Couldn't load this paper: {{ loadError }}
  </div>
  <div v-if="paper && readingState" class="paper">
    <nav class="breadcrumb small">
      <router-link :to="`/libraries/${paper.library_id}`">← {{ library?.name || 'Library' }}</router-link>
    </nav>
    <p v-if="partialError" class="error-text small">{{ partialError }}</p>

    <template v-if="!editing">
      <p v-if="paper.item_type && paper.item_type !== 'article'" class="type-label small">
        {{ typeLabel(paper.item_type) }}
      </p>
      <h1 class="display title">{{ paper.title }}</h1>
      <p class="muted byline">
        {{ paper.authors.join(', ') }}
        <template v-if="paper.venue"> · {{ paper.venue }}</template>
        <template v-if="paper.year"> · {{ paper.year }}</template>
      </p>
      <p class="ids small">
        <a v-if="paper.doi" :href="`https://doi.org/${paper.doi}`" target="_blank" rel="noopener">doi:{{ paper.doi }}</a>
        <a v-if="paper.arxiv_id" :href="`https://arxiv.org/abs/${paper.arxiv_id}`" target="_blank" rel="noopener">arXiv:{{ paper.arxiv_id }}</a>
        <span v-if="paper.cited_by_count !== null && paper.cited_by_count !== undefined" class="muted">
          {{ paper.cited_by_count }} citation{{ paper.cited_by_count === 1 ? '' : 's' }} (OpenAlex)
        </span>
      </p>
      <ScholarlyFacts :doi="paper.doi" :arxiv-id="paper.arxiv_id" :has-file="!!paper.file_path" />
      <p v-if="alertsOn" class="follow-row small">
        <button v-if="paper.doi || paper.arxiv_id" class="btn btn-ghost btn-sm"
          :class="{ 'panel-toggle-active': citationWatch }"
          :title="citationWatch ? 'Stop alerts for new citations' : 'Get an alert when new work cites this paper'"
          @click="toggleCitationWatch">
          🔔 {{ citationWatch ? 'Watching for citations' : 'Watch for citations' }}
        </button>
        <span v-if="paper.authors.length" class="muted">Follow:</span>
        <router-link v-for="a in paper.authors.slice(0, 4)" :key="a"
          :to="{ path: '/alerts', query: { follow: a } }" class="follow-author">{{ a }}</router-link>
      </p>
      <dl v-if="detailRows.length" class="details small">
        <template v-for="row in detailRows" :key="row.key">
          <dt class="muted">{{ row.label }}</dt>
          <dd>
            <a v-if="row.key === 'url' && /^https?:\/\//.test(row.value)" :href="row.value" target="_blank" rel="noopener">{{ row.value }}</a>
            <template v-else>{{ row.value }}</template>
          </dd>
        </template>
      </dl>
    </template>

    <form v-else class="card edit-card" @submit.prevent="saveEdit">
      <div><label>Title</label><input v-model="editForm.title" required /></div>
      <div><label>Authors (comma-separated)</label><input v-model="editForm.authors" /></div>
      <div><label>Year</label><input v-model="editForm.year" type="number" class="year-input" /></div>
      <ItemFields :model="editForm" />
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

    <div v-if="paper.retracted" class="retraction-banner" role="alert">
      <span class="retraction-icon">⚠</span>
      <span>
        <strong>Marked as retracted — verify before citing.</strong>
        <template v-if="paper.retraction_source_url">
          <a :href="paper.retraction_source_url" target="_blank" rel="noopener"> View retraction notice ↗</a>
        </template>
        <span v-if="retractionReasons.length" class="small banner-line">Reasons given: {{ retractionReasons.join(' · ') }}</span>
        <span class="muted small banner-line"> Source: {{ paper.retraction_source === 'retraction-watch' ? 'Retraction Watch' : 'Crossref retraction data' }}{{
          paper.retraction_checked_at ? ` · checked ${new Date(paper.retraction_checked_at + (paper.retraction_checked_at.endsWith('Z') ? '' : 'Z')).toLocaleDateString()}` : '' }}.</span>
      </span>
    </div>
    <div v-for="(n, i) in otherNotices" :key="i" class="notice-banner" role="note">
      <span>
        <strong>{{ n.nature }}<template v-if="n.date"> · {{ n.date }}</template></strong>
        <a v-if="n.url" :href="n.url" target="_blank" rel="noopener"> Read the notice ↗</a>
        <span v-if="n.reasons.length" class="muted small banner-line">{{ n.reasons.join(' · ') }}</span>
        <span class="muted small banner-line">Source: Retraction Watch.</span>
      </span>
    </div>

    <div v-if="publishedUpdate" class="published-update-banner">
      <span>
        <strong>A peer-reviewed version may now exist.</strong>
        <span class="muted small banner-line">
          Matched on Crossref: doi:{{ publishedUpdate.doi }}<template v-if="publishedUpdate.venue"> · {{ publishedUpdate.venue }}</template><template v-if="publishedUpdate.year"> · {{ publishedUpdate.year }}</template>.
          Accepting fills in the DOI, venue, and year — nothing changes until you do.
        </span>
        <span v-if="publishedUpdateError" class="error-text small banner-line">{{ publishedUpdateError }}</span>
      </span>
      <div v-if="canEdit" class="published-update-actions">
        <button class="btn btn-primary small-btn" :disabled="publishedUpdateBusy" @click="acceptPublishedUpdate">
          Accept update
        </button>
        <button class="btn btn-ghost small-btn" :disabled="publishedUpdateBusy" @click="dismissPublishedUpdate">
          Dismiss
        </button>
      </div>
    </div>

    <div class="action-bar">
      <router-link v-if="paper.file_path" :to="`/papers/${id}/read`" class="btn btn-primary">
        ▸ {{ readingState.page > 0 ? `Continue on page ${readingState.page}` : 'Read PDF' }}
      </router-link>
      <template v-else>
        <button v-if="canEdit" class="btn btn-primary" :disabled="pdfBusy" @click="pdfInput?.click()">
          {{ pdfBusy ? 'Uploading…' : '⤒ Attach PDF' }}
        </button>
        <input
          ref="pdfInput" type="file" accept=".pdf,application/pdf" class="hidden-input"
          @change="attachPdf($event.target.files[0])"
        />
        <span class="badge">no PDF yet</span>
      </template>
      <div class="chips" role="tablist" aria-label="Reading status">
        <button
          v-for="s in statuses" :key="s.value" class="chip"
          :class="{ active: readingState.status === s.value }"
          @click="setStatus(s.value)"
        >{{ s.label }}</button>
      </div>
      <button v-if="canEdit && !editing" class="btn btn-ghost" @click="startEdit">Edit details</button>
      <button
        v-if="paper.file_path" class="btn btn-ghost"
        title="The PDF with everyone's highlights embedded as standard annotations"
        @click="downloadBlob(`/api/papers/${id}/export.pdf`, `${paper.title.slice(0, 60)}-annotated.pdf`)"
      >⇓ Highlighted PDF</button>
      <button
        v-if="paper.file_path && offlineSupported" class="btn btn-ghost" :disabled="offlineBusy"
        :aria-pressed="isSaved(paper.id)"
        title="Keep the PDF and your highlights in this browser to read without a connection"
        @click="toggleOffline"
      >{{ offlineBusy ? 'Saving…' : isSaved(paper.id) ? '✓ Available offline' : '⤓ Save offline' }}</button>
      <button v-if="canEdit" class="btn btn-ghost danger-text" @click="deletePaper">Delete</button>
    </div>
    <p v-if="pdfError" class="error-text small pdf-error">{{ pdfError }}</p>

    <div class="tags-line">
      <span v-for="t in tags" :key="t" class="badge accent tag-badge">
        # {{ t }}
        <button v-if="canEdit" class="tag-remove" :aria-label="`Remove tag ${t}`"
          @click="removeTag(t)">✕</button>
      </span>
      <form v-if="canEdit" class="tag-form" @submit.prevent="addTag">
        <input v-model="newTag" placeholder="+ tag" class="tag-input" aria-label="Add tag" />
      </form>
    </div>

    <div v-if="inCollections.length || (canEdit && availableCollections.length)" class="tags-line">
      <span v-for="c in inCollections" :key="c.id" class="badge tag-badge">
        🗂 {{ c.name }}
        <button v-if="canEdit" class="tag-remove" :aria-label="`Remove from ${c.name}`"
          @click="removeFromCollection(c)">✕</button>
      </span>
      <select
        v-if="canEdit && availableCollections.length" v-model="addCollectionId"
        class="collection-add" aria-label="Add to collection" @change="addToCollection"
      >
        <option value="">+ collection</option>
        <option v-for="c in availableCollections" :key="c.id" :value="c.id">{{ c.name }}</option>
      </select>
    </div>

    <section v-if="paper.abstract && !editing" class="card block">
      <h2 class="block-title">Abstract</h2>
      <p class="abstract">{{ paper.abstract }}</p>
    </section>

    <section v-if="paper.file_path" class="card block">
      <div class="block-head">
        <h2 class="block-title">Listen</h2>
        <div v-if="audio" class="cite-actions">
          <button
            v-for="r in RATES" :key="r" class="chip rate-chip"
            :class="{ active: playbackRate === r }" @click="setRate(r)"
          >{{ r }}×</button>
          <button v-if="canEdit" class="btn small-btn" :disabled="audioBusy" @click="generateAudio">
            {{ audioBusy ? 'Regenerating…' : '↻' }}
          </button>
          <button v-if="canEdit" class="btn small-btn" @click="removeAudio">✕</button>
        </div>
      </div>
      <template v-if="audio">
        <audio
          ref="audioPlayer" controls preload="metadata" class="audio-player"
          :src="audioSrc" @loadedmetadata="onAudioLoaded"
          @timeupdate="onAudioTime" @pause="saveAudioPosition"
        />
        <div class="cite-actions skip-row">
          <button
            class="btn small-btn" :aria-label="`Back ${prefs.narration_skip_back_seconds} seconds`"
            @click="skip(-prefs.narration_skip_back_seconds)"
          >⟲ {{ prefs.narration_skip_back_seconds }}s</button>
          <button
            class="btn small-btn" :aria-label="`Forward ${prefs.narration_skip_forward_seconds} seconds`"
            @click="skip(prefs.narration_skip_forward_seconds)"
          >{{ prefs.narration_skip_forward_seconds }}s ⟳</button>
        </div>
        <p class="muted small">
          Narrated with {{ audio.provider }} ({{ audio.voice }}) — picks up where
          you left off on this device.
        </p>
      </template>
      <template v-else>
        <p class="muted small listen-intro">
          Turn this paper into an audiobook: the text (minus the bibliography)
          is narrated by the server's text-to-speech voice.
        </p>
        <button v-if="canEdit" class="btn btn-primary" :disabled="audioBusy" @click="generateAudio">
          <span v-if="audioBusy" class="job-spinner"></span>
          {{ audioBusy ? 'Generating narration… you can leave this page' : '▶ Generate narration' }}
        </button>
        <p v-else class="muted small">No narration yet — an editor can generate one.</p>
      </template>
      <p v-if="audioError" class="error-text small listen-error">{{ audioError }}</p>
    </section>

    <section
      v-if="paper.file_path && ocrStatus && (!ocrStatus.has_text || ocrStatus.ocr)"
      class="card block"
    >
      <h2 class="block-title">Search text</h2>
      <template v-if="ocrStatus.ocr">
        <p class="muted small">
          OCR recognized {{ ocrStatus.ocr.char_count.toLocaleString() }} characters
          of text from this scan — it's now included in full-text search.
        </p>
        <button v-if="canEdit" class="btn btn-ghost" @click="removeOcr">Remove OCR text</button>
      </template>
      <template v-else>
        <p class="muted small">
          No extractable text was found in this PDF — it's probably a scanned
          document, so it won't turn up in full-text search yet.
        </p>
        <template v-if="ocrStatus.available">
          <button v-if="canEdit" class="btn btn-primary" :disabled="ocrBusy" @click="runOcr">
            <span v-if="ocrBusy" class="job-spinner"></span>
            {{ ocrBusy ? 'Running OCR… you can leave this page' : '🔎 Run OCR' }}
          </button>
          <p v-else class="muted small">An editor can run OCR to make it searchable.</p>
        </template>
        <p v-else class="muted small">{{ ocrStatus.reason }}</p>
      </template>
      <p v-if="ocrError" class="error-text small listen-error">{{ ocrError }}</p>
    </section>

    <section
      v-if="links && (links.references.length || links.cited_by.length || links.external_reference_count)"
      class="card block"
    >
      <h2 class="block-title">Connections</h2>
      <div class="links-grid">
        <div v-if="links.references.length">
          <h3 class="links-head">Cites, in this library</h3>
          <ul class="links-list">
            <li v-for="p in links.references" :key="p.id">
              <router-link :to="`/papers/${p.id}`">{{ p.title }}</router-link>
              <span v-if="p.year" class="muted small"> ({{ p.year }})</span>
            </li>
          </ul>
        </div>
        <div v-if="links.cited_by.length">
          <h3 class="links-head">Cited by, in this library</h3>
          <ul class="links-list">
            <li v-for="p in links.cited_by" :key="p.id">
              <router-link :to="`/papers/${p.id}`">{{ p.title }}</router-link>
              <span v-if="p.year" class="muted small"> ({{ p.year }})</span>
            </li>
          </ul>
        </div>
      </div>
      <p v-if="links.external_reference_count" class="muted small external-refs">
        + {{ links.external_reference_count }} reference{{ links.external_reference_count === 1 ? '' : 's' }}
        outside this library
      </p>
    </section>

    <CitationContexts :key="paper.id" :paper-id="paper.id"
      :ai-ready="!!semanticStatus?.ask_ready" />

    <section class="card block">
      <div class="block-head">
        <h2 class="block-title">My notes</h2>
        <span class="muted small" aria-live="polite">
          {{ noteStatus === 'saved' ? 'Saved' : noteStatus === 'unsaved' ? 'Saving…' : noteStatus === 'error' ? 'Save failed' : '' }}
        </span>
      </div>
      <p v-if="noteUnavailable" class="error-text small">
        Your note couldn't be loaded — reload the page before editing it.
      </p>
      <textarea
        v-model="note" rows="6" :disabled="noteUnavailable" @input="onNoteInput"
        placeholder="Markdown. Private to you — exports into your library-wide notes document."
      />
    </section>

    <PaperSummary :paper-id="paper.id" :can-edit="canEdit" />
    <PaperFlashcards :paper-id="paper.id" :llm-ready="!!semanticStatus?.ask_ready" />

    <section class="card block">
      <div class="block-head">
        <h2 class="block-title">Ask this paper</h2>
      </div>
      <AskPanel
        :url="`/api/papers/${paper.id}/ask`" scope-label="this paper"
        placeholder="What sample size did they use? What are the limitations?"
      />
    </section>

    <section v-if="similar.length" class="card block">
      <div class="block-head">
        <h2 class="block-title">Similar papers</h2>
        <span class="muted small">by meaning, across your shelves</span>
      </div>
      <ul class="similar-list">
        <li v-for="s in similar" :key="s.paper_id">
          <router-link :to="`/papers/${s.paper_id}`">{{ s.title }}</router-link>
          <span class="muted small">
            {{ s.authors.slice(0, 2).join(', ') }}<template v-if="s.authors.length > 2"> et al.</template>
            <template v-if="s.year"> · {{ s.year }}</template>
          </span>
        </li>
      </ul>
    </section>

    <section class="card block">
      <div class="block-head">
        <h2 class="block-title">In the notebook</h2>
        <router-link class="btn small-btn" :to="`/notebook?new=1&paper=${paper.id}`">+ Write about this</router-link>
      </div>
      <NotebookCards v-if="backlinks.length" :entries="backlinks" />
      <p v-else class="muted small">
        No notebook entries link this paper yet. Entries you write, and those
        shared in your projects, show up here when they link it.
      </p>
    </section>

    <section class="card block">
      <div class="block-head">
        <h2 class="block-title">Attachments</h2>
        <button v-if="canEdit" class="btn small-btn" :disabled="attachmentBusy"
          @click="attachmentInput?.click()">
          {{ attachmentBusy ? 'Uploading…' : '+ Add files' }}
        </button>
        <input
          ref="attachmentInput" type="file" multiple class="hidden-input"
          @change="addAttachments($event.target.files)"
        />
      </div>
      <ul v-if="attachments.length" class="attachment-list">
        <li v-for="a in attachments" :key="a.id">
          <button class="attachment-name" :title="`Download ${a.filename}`"
            @click="downloadBlob(`/api/attachments/${a.id}/file`, a.filename)">
            {{ a.filename }}
          </button>
          <span class="muted small">{{ formatSize(a.file_size) }}</span>
          <button v-if="canEdit" class="btn btn-ghost btn-icon remove-attachment"
            :aria-label="`Delete ${a.filename}`" @click="removeAttachment(a)">✕</button>
        </li>
      </ul>
      <p v-else class="muted small">
        Supplementary files for this entry — supplements, slides, data, code archives.
      </p>
      <p v-if="attachmentError" class="error-text small">{{ attachmentError }}</p>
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
.danger-text { color: var(--danger); }
.paper { max-width: 760px; }
.breadcrumb { margin-bottom: 14px; }
.title { font-size: clamp(22px, 4.5vw, 30px); margin-bottom: 8px; text-wrap: balance; }
.byline { margin-bottom: 4px; }
.ids { display: flex; gap: 14px; margin-bottom: 6px; flex-wrap: wrap; }

.retraction-banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 14px 16px;
  margin: 14px 0;
  background: var(--danger-soft);
  color: var(--danger);
  border-radius: var(--radius);
  border: 1px solid var(--danger);
}
.retraction-banner a { color: inherit; text-decoration: underline; }
.retraction-icon { font-size: 18px; line-height: 1.3; }
.notice-banner {
  margin: 10px 0; padding: 8px 14px; border-radius: var(--radius);
  border: 1px solid var(--border); background: var(--surface-2); font-size: 14px;
}
.notice-banner a { color: inherit; text-decoration: underline; }
.banner-line { display: block; margin-top: 2px; }

.published-update-banner {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 16px;
  margin: 14px 0;
  background: var(--accent-soft);
  color: var(--accent-text);
  border-radius: var(--radius);
}
.published-update-actions { display: flex; gap: 8px; flex: none; }

.action-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin: 18px 0 22px;
}
.pdf-error { margin: -14px 0 16px; }
.chips { display: flex; gap: 8px; }

.tags-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
  margin: -8px 0 16px;
}
.tag-badge { gap: 6px; padding: 3px 10px; }
.tag-remove {
  color: inherit;
  opacity: 0.65;
  font-size: 10px;
  padding: 0 1px;
}
.tag-remove:hover { opacity: 1; }
.tag-input {
  width: 90px;
  min-height: 26px;
  padding: 2px 10px;
  font-size: 13px;
  border-radius: 999px;
  background: transparent;
}
.collection-add {
  width: auto;
  min-height: 26px;
  padding: 2px 10px;
  font-size: 13px;
  border-radius: 999px;
  background: transparent;
}

.links-grid { display: grid; gap: 14px; }
@media (min-width: 640px) {
  .links-grid { grid-template-columns: 1fr 1fr; }
}
.links-head { font-size: 13px; color: var(--text-2); margin-bottom: 6px; font-weight: 600; }
.links-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 5px; }
.external-refs { margin-top: 10px; }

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

.hidden-input { display: none; }
.audio-player { width: 100%; margin-bottom: 8px; }
.rate-chip { min-height: 28px; padding: 2px 10px; font-size: 12.5px; }
.skip-row { margin-bottom: 8px; }
.listen-intro { margin-bottom: 12px; }
.listen-error { margin-top: 8px; }
.job-spinner {
  display: inline-block;
  width: 11px;
  height: 11px;
  margin-right: 7px;
  border: 2px solid var(--accent-soft);
  border-top-color: var(--on-accent);
  border-radius: 50%;
  animation: spin 0.9s linear infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }
.attachment-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.attachment-list li { display: flex; align-items: center; gap: 10px; }
.attachment-name {
  color: var(--accent-text);
  font-weight: 550;
  text-align: left;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.attachment-name:hover { text-decoration: underline; }
.remove-attachment { min-height: 28px; min-width: 28px; padding: 3px; margin-left: auto; }

.edit-card { padding: 18px; display: flex; flex-direction: column; gap: 12px; margin-bottom: 6px; }
.edit-row { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.edit-actions { display: flex; justify-content: flex-end; gap: 8px; }
@media (max-width: 520px) {
  .edit-row { grid-template-columns: 1fr; }
}
.type-label {
  margin: 0 0 0.25rem; color: var(--accent); font-weight: 600;
  text-transform: uppercase; letter-spacing: 0.04em;
}
.details {
  display: grid; grid-template-columns: max-content 1fr; gap: 0.2rem 0.9rem; margin: 0.6rem 0 0;
}
.details dd { margin: 0; overflow-wrap: anywhere; }
.year-input { max-width: 8rem; }
.similar-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.similar-list li { display: flex; flex-direction: column; }
.follow-row { display: flex; flex-wrap: wrap; gap: 6px 10px; align-items: center; margin: 4px 0 8px; }
.follow-author { white-space: nowrap; }
.btn-sm { padding: 3px 10px; font-size: 12.5px; }
</style>

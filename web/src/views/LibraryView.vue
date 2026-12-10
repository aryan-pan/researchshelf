<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, apiForm, currentUser, downloadText, pollJob, reportError } from '../api.js'
import { prefs } from '../prefs.js'
import { itemTypes, loadItemTypes, typeInfo } from '../itemTypes.js'
import { loadSemanticStatus, semanticStatus } from '../semantic.js'
import ItemFields from '../components/ItemFields.vue'
import { clipBookmarklet } from '../clip.js'
import CitationGraph from '../components/CitationGraph.vue'
import PersonPicker from '../components/PersonPicker.vue'
import BulkBar from '../components/BulkBar.vue'
import LibraryInsights from '../components/LibraryInsights.vue'
import Modal from '../components/Modal.vue'
import ScanPages from '../components/ScanPages.vue'
import PaperList from '../components/PaperList.vue'
import SharePanel from '../components/SharePanel.vue'
import {
  journalTick, offerUndo, redoLast, redoOperation, undoKey, undoLast, undoOperation,
} from '../undo.js'

const props = defineProps({ id: String })

const library = ref(null)
const papers = ref([])
const activity = ref([])
const query = ref('')
const statusFilter = ref(prefs.value.library_default_filter === 'all' ? '' : prefs.value.library_default_filter)
const scanReport = ref(null)
const scanning = ref(false)
const showMembers = ref(false)
const showActivity = ref(false)
const memberForm = ref({ email: '', role: 'viewer' })
const memberError = ref('')
const showImport = ref(false)
const importDir = ref('')
const importBusy = ref(false)
const importError = ref('')
const importReport = ref(null)
const router = useRouter()
const route = useRoute()
const viewMode = ref(prefs.value.default_library_view || 'list')
const graph = ref(null)
const citationsBusy = ref(false)
const citationsNote = ref('')
const uploadInput = ref(null)
const uploading = ref(false)
const uploadNote = ref('')
const dropActive = ref(false)
const collections = ref([])
const collectionFilter = ref('')
const importZip = ref(null)
const stats = ref(null)
const libraryTags = ref([])
const tagFilter = ref('')
const typeFilter = ref('')
const jobBanner = ref('')
const showEdit = ref(false)
const editForm = ref({})
const editError = ref('')
const showFetch = ref(false)
const fetchQuery = ref('')
const fetchBusy = ref(false)
const fetchError = ref('')
const fetchedPaper = ref(null)
const bookmarklet = clipBookmarklet(window.location.origin)
const fetchOfferFileless = ref(false)
const showExport = ref(false)
const showDuplicates = ref(false)
const duplicateGroups = ref(null)
const mergeKeep = ref({})
const mergeBusy = ref(false)
const mergeError = ref('')
const showShare = ref(false)
const showCollections = ref(false)
const newCollection = ref('')
const collectionError = ref('')
const savedSearches = ref([])
const syncInfo = ref(null)
const syncBusy = ref(false)
const syncNote = ref('')
const showWatch = ref(false)
const watchInfo = ref(null)
const watchBusy = ref(false)
const watchNote = ref('')
const watchInterval = ref(15)
const ocrBusy = ref(false)
const ocrNote = ref('')


const showIntegrity = ref(false)
const retractionBusy = ref(false)
const retractionNote = ref('')
const preprintBusy = ref(false)
const preprintNote = ref('')
const citationMetricsBusy = ref(false)
const citationMetricsNote = ref('')
const loadError = ref('')
// One poll per job kind, so a scan and an OCR run never share a handle.
const jobTimers = new Map()
let alive = true
const isAlive = () => alive

onBeforeUnmount(() => {
  alive = false
  for (const timer of jobTimers.values()) clearInterval(timer)
  jobTimers.clear()
  window.removeEventListener('keydown', onUndoKey)
})

/* ---------- undo, select mode, batch edit, history ---------- */

const showBatch = ref(false)
const batch = ref({ action: 'venue', value: '' })
const batchBusy = ref(false)
const batchError = ref('')
const showHistory = ref(false)
const history = ref([])
const historyError = ref('')

const BATCH_ACTIONS = [
  { value: 'venue', label: 'Set the venue' },
  { value: 'year', label: 'Set the year' },
  { value: 'item_type', label: 'Set the item type' },
  { value: 'add_tags', label: 'Add a tag' },
  { value: 'remove_tags', label: 'Remove a tag' },
  { value: 'add_to_collection', label: 'Add to a collection' },
  { value: 'remove_from_collection', label: 'Remove from a collection' },
]

function onUndoKey(e) {
  if (!canEdit.value || showBatch.value) return
  const which = undoKey(e)
  if (!which) return
  e.preventDefault()
  if (which === 'undo') undoLast(Number(props.id))
  else redoLast(Number(props.id))
}
onMounted(() => window.addEventListener('keydown', onUndoKey))

watch(journalTick, () => {
  Promise.all([loadPapers(), loadCollections(), loadInsights()]).catch(() => {})
  if (showHistory.value) loadHistory()
})

function openBatch() {
  batch.value = { action: 'venue', value: '' }
  batchError.value = ''
  showBatch.value = true
}

async function applyBatch() {
  const { action, value } = batch.value
  const body = { paper_ids: [...selected.value] }
  if (['venue', 'year', 'item_type'].includes(action)) body.set = { [action]: value }
  else if (action === 'add_tags' || action === 'remove_tags') {
    if (!String(value).trim()) { batchError.value = 'Type a tag.'; return }
    body[action] = [String(value).trim()]
  } else {
    if (!value) { batchError.value = 'Choose a collection.'; return }
    body[action] = Number(value)
  }
  batchBusy.value = true
  batchError.value = ''
  try {
    const result = await api(`/api/libraries/${props.id}/papers/batch`, { method: 'POST', body })
    showBatch.value = false
    if (result.operation) {
      offerUndo(Number(props.id), `${result.operation.summary}.`)
      journalTick.value += 1
    } else {
      offerUndo(Number(props.id), 'Nothing changed: the selected papers already had that.')
    }
  } catch (e) {
    batchError.value = e.message
  } finally {
    batchBusy.value = false
  }
}

async function loadHistory() {
  historyError.value = ''
  try {
    history.value = await api(`/api/libraries/${props.id}/operations`)
  } catch (e) {
    historyError.value = e.message
  }
}
function openHistory() {
  showHistory.value = true
  loadHistory()
}
async function historyStep(op) {
  historyError.value = ''
  try {
    await (op.can_undo ? undoOperation(op.id) : redoOperation(op.id))
  } catch (e) {
    historyError.value = e.message
  }
}

const canEdit = computed(() =>
  library.value && (['editor', 'owner'].includes(library.value.my_role) || currentUser.value?.is_admin)
)
const canOwn = computed(() =>
  library.value && (library.value.my_role === 'owner' || currentUser.value?.is_admin)
)

const SORTS = [
  { value: 'added_desc', label: 'Newest added' },
  { value: 'added_asc', label: 'Oldest added' },
  { value: 'title', label: 'Title' },
  { value: 'author', label: 'First author' },
  { value: 'year_desc', label: 'Year (newest)' },
  { value: 'year_asc', label: 'Year (oldest)' },
]
const sortOrder = ref(prefs.value.library_sort)
watch(() => prefs.value.library_sort, (value) => (sortOrder.value = value))
watch(() => prefs.value.library_default_filter, (value) => {
  statusFilter.value = value === 'all' ? '' : value
})

const byText = (a, b) => (a || '').localeCompare(b || '', undefined, { sensitivity: 'base' })
const SORTERS = {
  added_desc: (a, b) => b.added_at.localeCompare(a.added_at),
  added_asc: (a, b) => a.added_at.localeCompare(b.added_at),
  title: (a, b) => byText(a.title, b.title),
  author: (a, b) => byText(a.authors?.[0], b.authors?.[0]) || byText(a.title, b.title),
  // Papers without a year sort last either way.
  year_desc: (a, b) => (b.year || -Infinity) - (a.year || -Infinity) || byText(a.title, b.title),
  year_asc: (a, b) => (a.year || Infinity) - (b.year || Infinity) || byText(a.title, b.title),
}
const sortedPapers = computed(() =>
  [...papers.value].sort(SORTERS[sortOrder.value] || SORTERS.added_desc)
)

const filters = [
  { value: '', label: 'All' },
  { value: 'unread', label: 'Inbox' },
  { value: 'reading', label: 'Reading' },
  { value: 'read', label: 'Read' },
]

onMounted(load)
onMounted(loadItemTypes)
onMounted(() => loadSemanticStatus())
watch([query, statusFilter, collectionFilter, tagFilter, typeFilter], () =>
  loadPapers().catch((e) => reportError(e, "Couldn't load papers"))
)

async function load() {
  loadError.value = ''
  // Nothing below reads library.value, so none of it needs to wait for it.
  const results = await Promise.allSettled([
    api(`/api/libraries/${props.id}`),
    api(`/api/libraries/${props.id}/watch`),
    loadPapers(),
    loadActivity(),
    loadCollections(),
    loadInsights(),
    loadSearches(),
    api(`/api/libraries/${props.id}/jobs`),
  ])
  const [lib, watchResult, , , , , , jobs] = results
  if (lib.status === 'rejected') {
    loadError.value = lib.reason.message
    return
  }
  library.value = lib.value
  if (watchResult.status === 'fulfilled') {
    watchInfo.value = watchResult.value
    if (watchInfo.value) watchInterval.value = watchInfo.value.interval_minutes
  }
  openRequestedPanel()
  const failed = results.find((r) => r.status === 'rejected')
  if (failed) loadError.value = `Parts of this library couldn't load: ${failed.reason.message}`
  if (viewMode.value === 'graph' && !graph.value) {
    await loadGraph().catch((e) => reportError(e, "Couldn't load the graph"))
  }
  // Resume tracking scans/imports that kept running while we were away.
  if (jobs.status === 'fulfilled') {
    for (const job of jobs.value.filter((j) => j.status === 'running')) {
      if (job.kind === 'citations-refresh') fetchCitations(job)
      else trackJob(job)
    }
  }
}

// ---------- selection & bulk actions ----------
const selecting = ref(false)
const selected = ref([])
const bulkBusy = ref(false)
const bulkNote = ref('')
const myProjects = ref([])

watch(papers, (list) => {
  // Keep only selections that are still visible after a filter or reload.
  const visible = new Set(list.map((p) => p.id))
  selected.value = selected.value.filter((id) => visible.has(id))
})

async function startSelecting() {
  selecting.value = true
  selected.value = []
  bulkNote.value = ''
  if (!myProjects.value.length) {
    try {
      const projects = await api('/api/projects')
      myProjects.value = projects.filter((p) => ['editor', 'owner'].includes(p.my_role))
    } catch {
      myProjects.value = []
    }
  }
}

function stopSelecting() {
  selecting.value = false
  selected.value = []
}

function toggleSelecting() {
  return selecting.value ? stopSelecting() : startSelecting()
}

async function bulk(body, describe) {
  const count = selected.value.length
  if (!count) return
  bulkBusy.value = true
  bulkNote.value = ''
  try {
    await api('/api/papers/bulk', { method: 'POST', body: { paper_ids: selected.value, ...body } })
    bulkNote.value = describe(count)
    if (body.action === 'delete') selected.value = []
    await refreshAfterJob()
  } catch (e) {
    bulkNote.value = e.message
  } finally {
    bulkBusy.value = false
  }
}

const plural = (n) => `${n} paper${n === 1 ? '' : 's'}`

function bulkStatus(event) {
  const status = event.target.value
  event.target.value = ''
  if (!status) return
  bulk({ action: 'set_status', status }, (n) => `Marked ${plural(n)} as ${status}.`)
}

function bulkProject(event) {
  const id = Number(event.target.value)
  event.target.value = ''
  if (!id) return
  const name = myProjects.value.find((p) => p.id === id)?.name
  bulk({ action: 'add_to_project', project_id: id }, (n) => `Added ${plural(n)} to ${name}.`)
}

function bulkDelete() {
  const n = selected.value.length
  const ok = window.confirm(
    `Delete ${plural(n)} from ${library.value.name}? Their highlights, notes and tags ` +
      'go too, for everyone. PDFs uploaded to the server are deleted; files in a folder ' +
      "you chose stay on disk and won't be re-imported. This can't be undone.",
  )
  if (ok) bulk({ action: 'delete' }, (count) => `Deleted ${plural(count)}.`)
}

async function refreshAfterJob() {
  try {
    library.value = await api(`/api/libraries/${props.id}`)
    await Promise.all([loadPapers(), loadActivity(), loadCollections(), loadInsights()])
  } catch (e) {
    reportError(e, "Couldn't refresh the library")
  }
}

function trackJob(job) {
  if (!alive) return
  const kind = job.kind
  applyJobState(job)
  clearInterval(jobTimers.get(kind))
  jobTimers.delete(kind)
  if (job.status !== 'running') return
  const timer = setInterval(async () => {
    let current
    try {
      current = await api(`/api/jobs/${job.id}`)
    } catch (e) {
      current = { ...job, status: 'failed', error: `lost track of the job (${e.message})` }
    }
    // A newer job of the same kind may have replaced this poll meanwhile.
    if (jobTimers.get(kind) !== timer) return
    applyJobState(current)
    if (current.status !== 'running') {
      clearInterval(timer)
      jobTimers.delete(kind)
      await refreshAfterJob()
    }
  }, 1500)
  jobTimers.set(kind, timer)
}

const JOB_LABELS = {
  scan: 'Scan',
  'watch-scan': 'Watch scan',
  'zotero-sync': 'Zotero sync',
  'zotero-import': 'Zotero import',
  'reference-import': 'Reference import',
  'ocr-library': 'OCR',
  'semantic-index': 'Semantic index',
}

function applyJobState(job) {
  const label = JOB_LABELS[job.kind] || 'Zotero import'
  if (job.kind === 'scan' || job.kind === 'watch-scan') scanning.value = job.status === 'running'
  else if (job.kind === 'ocr-library') ocrBusy.value = job.status === 'running'
  else if (job.kind === 'semantic-index') indexBusy.value = job.status === 'running'
  else importBusy.value = job.status === 'running'
  if (job.status === 'running') {
    jobBanner.value = `${label} running — you can leave this page, it continues in the background.`
  } else if (job.status === 'failed') {
    jobBanner.value = `${label} failed: ${job.error}`
    if (!['scan', 'watch-scan', 'ocr-library', 'semantic-index'].includes(job.kind)) {
      importError.value = job.error
    }
  } else if (job.kind === 'scan' || job.kind === 'watch-scan') {
    const r = job.report
    jobBanner.value = `${label} complete — ${r.added} added, ${r.skipped} already indexed` +
      (r.errors?.length ? `, ${r.errors.length} unreadable.` : '.')
    if (job.kind === 'watch-scan') watchInfo.value = { ...watchInfo.value, last_report: JSON.stringify(r) }
  } else if (job.kind === 'ocr-library') {
    const r = job.report
    jobBanner.value = `OCR complete — ${r.processed} recognized, ${r.skipped} already had text` +
      (r.errors?.length ? `, ${r.errors.length} failed.` : '.')
  } else if (job.kind === 'semantic-index') {
    const r = job.report
    jobBanner.value = r.total === 0
      ? 'Semantic index is up to date.'
      : `Semantic index — ${r.indexed} of ${r.total} papers indexed` +
        (r.error ? `. Stopped: ${r.error}` : '.')
    loadSemanticStatus(true)
  } else if (job.report?.error) {
    jobBanner.value = `${label} failed: ${job.report.error}`
    importError.value = job.report.error
  } else if (job.kind === 'reference-import') {
    const r = job.report
    refReport.value = r
    jobBanner.value = `Reference import complete — ${r.added} added` +
      (r.duplicates ? `, ${r.duplicates} already in the library` : '') +
      (r.skipped ? `, ${r.skipped} without a title skipped` : '') + '.'
  } else {
    importReport.value = job.report
    const r = job.report
    jobBanner.value = `Zotero import complete — ${r.imported} imported` +
      (r.duplicates ? `, ${r.duplicates} already in the library` : '') +
      (r.no_pdf ? `, ${r.no_pdf} items had no PDF` : '') + '.'
  }
}

let papersRequest = 0

async function loadPapers() {
  const request = ++papersRequest
  const params = new URLSearchParams()
  if (query.value) params.set('q', query.value)
  if (statusFilter.value) params.set('status', statusFilter.value)
  if (collectionFilter.value) params.set('collection_id', collectionFilter.value)
  if (tagFilter.value) params.set('tag', tagFilter.value)
  if (typeFilter.value) params.set('item_type', typeFilter.value)
  const qs = params.toString()
  const result = await api(`/api/libraries/${props.id}/papers${qs ? '?' + qs : ''}`)
  // A slower, older filter must not overwrite the results of a newer one.
  if (request === papersRequest) papers.value = result
}

async function loadCollections() {
  collections.value = await api(`/api/libraries/${props.id}/collections`)
}

async function loadInsights() {
  const [libStats, tags] = await Promise.all([
    api(`/api/libraries/${props.id}/stats`),
    api(`/api/libraries/${props.id}/tags`),
  ])
  stats.value = libStats
  libraryTags.value = tags
}

async function uploadFiles(fileList) {
  const pdfs = [...fileList].filter((f) => f.name.toLowerCase().endsWith('.pdf'))
  if (!pdfs.length) {
    uploadNote.value = 'Only PDF files can be uploaded as papers.'
    return
  }
  uploading.value = true
  uploadNote.value = ''
  try {
    const form = new FormData()
    for (const file of pdfs) form.append('files', file)
    const report = await apiForm(`/api/libraries/${props.id}/upload`, form)
    const parts = [`${report.added.length} added`]
    if (report.duplicates) parts.push(`${report.duplicates} already in the library`)
    if (report.invalid.length) parts.push(`${report.invalid.length} not valid PDFs`)
    uploadNote.value = `Upload complete — ${parts.join(', ')}.`
    library.value = await api(`/api/libraries/${props.id}`)
    graph.value = null
    await Promise.all([loadPapers(), loadInsights()])
  } catch (e) {
    uploadNote.value = `Upload failed: ${e.message}`
  } finally {
    uploading.value = false
    if (uploadInput.value) uploadInput.value.value = ''
  }
}

async function scanAdded(paper) {
  showFetch.value = false
  router.push(`/papers/${paper.id}`)
}

function onDrop(event) {
  dropActive.value = false
  if (canEdit.value && event.dataTransfer?.files?.length) uploadFiles(event.dataTransfer.files)
}

async function loadActivity() {
  activity.value = await api(`/api/libraries/${props.id}/activity`)
}

async function scan() {
  scanning.value = true
  try {
    trackJob(await api(`/api/libraries/${props.id}/scan`, { method: 'POST' }))
  } catch (e) {
    jobBanner.value = `Scan failed: ${e.message}`
    scanning.value = false
  }
}

function openEdit() {
  editForm.value = { name: library.value.name, folder_path: library.value.folder_path }
  editError.value = ''
  showEdit.value = true
}

async function saveEdit(createFolder = false) {
  editError.value = ''
  try {
    library.value = {
      ...library.value,
      ...(await api(`/api/libraries/${props.id}`, {
        method: 'PATCH',
        body: currentUser.value?.is_admin
          ? { ...editForm.value, create_folder: createFolder }
          : { name: editForm.value.name },
      })),
    }
    showEdit.value = false
  } catch (e) {
    if (e.status === 422 && e.message.startsWith('FOLDER_MISSING: ')) {
      const folder = e.message.slice('FOLDER_MISSING: '.length)
      if (window.confirm(`The folder ${folder} doesn't exist. Create it?`)) {
        await saveEdit(true)
      }
    } else {
      editError.value = e.message
    }
  }
}

async function setViewMode(mode) {
  viewMode.value = mode
  if (mode === 'graph' && !graph.value) {
    await loadGraph().catch((e) => reportError(e, "Couldn't load the graph"))
  }
}

async function loadGraph() {
  graph.value = await api(`/api/libraries/${props.id}/graph`)
}

async function fetchCitations(running = null) {
  citationsBusy.value = true
  citationsNote.value = 'Fetching references in the background — this can take a few minutes.'
  try {
    const job = running || await api(`/api/libraries/${props.id}/citations/refresh`, { method: 'POST' })
    const report = await pollJob(job, 1500, isAlive)
    await loadGraph()
    citationsNote.value = `Fetched references for ${report.papers_updated} papers` +
      (report.failed ? ` (${report.failed} lookups failed)` : '')
  } catch (e) {
    citationsNote.value = e.message
  } finally {
    citationsBusy.value = false
  }
}

async function refreshSignals() {
  await Promise.all([loadPapers(), loadInsights()])
  if (graph.value) await loadGraph()
}

async function checkRetractions() {
  retractionBusy.value = true
  retractionNote.value = ''
  try {
    const job = await api(`/api/libraries/${props.id}/retractions/check`, { method: 'POST' })
    const report = await pollJob(job, 1500, isAlive)
    retractionNote.value = `Checked ${report.checked} papers with a DOI — ` +
      `${report.retracted} flagged as retracted` +
      (report.failed ? `, ${report.failed} lookups failed` : '') + '.'
    await refreshSignals()
  } catch (e) {
    retractionNote.value = e.message
  } finally {
    retractionBusy.value = false
  }
}

async function checkPreprints() {
  preprintBusy.value = true
  preprintNote.value = ''
  try {
    const job = await api(`/api/libraries/${props.id}/preprints/check`, { method: 'POST' })
    const report = await pollJob(job, 1500, isAlive)
    preprintNote.value = `Checked ${report.checked} preprints — ` +
      `${report.found} may now have a published version.`
    await refreshSignals()
  } catch (e) {
    preprintNote.value = e.message
  } finally {
    preprintBusy.value = false
  }
}

async function refreshCitationMetrics() {
  citationMetricsBusy.value = true
  citationMetricsNote.value = ''
  try {
    const job = await api(`/api/libraries/${props.id}/citation-metrics/refresh`, { method: 'POST' })
    const report = await pollJob(job, 1500, isAlive)
    citationMetricsNote.value = `Refreshed ${report.updated} of ${report.checked} papers` +
      (report.failed ? ` (${report.failed} lookups failed)` : '') + '.'
    await refreshSignals()
  } catch (e) {
    citationMetricsNote.value = e.message
  } finally {
    citationMetricsBusy.value = false
  }
}

function openFetch() {
  fetchQuery.value = ''
  fetchError.value = ''
  fetchedPaper.value = null
  fetchOfferFileless.value = false
  showFetch.value = true
}

const manualOpen = ref(false)
const manualError = ref('')
const manualAdded = ref(null)
const blankManual = () => ({ title: '', authors: '', year: '', venue: '', item_type: 'book', details: {} })
const manual = ref(blankManual())

async function createManual() {
  manualError.value = ''
  manualAdded.value = null
  const fields = new Set((typeInfo(manual.value.item_type)?.fields || []).map((f) => f.key))
  try {
    const added = await api(`/api/libraries/${props.id}/papers`, {
      method: 'POST',
      body: {
        title: manual.value.title.trim(),
        authors: manual.value.authors.split(',').map((a) => a.trim()).filter(Boolean),
        year: manual.value.year ? Number(manual.value.year) : null,
        venue: manual.value.venue || null,
        item_type: manual.value.item_type,
        details: Object.fromEntries(
          Object.entries(manual.value.details).filter(([k, v]) => fields.has(k) && v),
        ),
      },
    })
    manualAdded.value = added
    manual.value = { ...blankManual(), item_type: manual.value.item_type }
    loadPapers()
    loadInsights()
  } catch (e) {
    manualError.value = e.message
  }
}

async function fetchPaper(allowFileless = false) {
  fetchBusy.value = true
  fetchError.value = ''
  fetchedPaper.value = null
  fetchOfferFileless.value = false
  try {
    fetchedPaper.value = await api(`/api/libraries/${props.id}/resolve`, {
      method: 'POST',
      body: { query: fetchQuery.value, allow_fileless: allowFileless },
    })
    fetchQuery.value = ''
    library.value = await api(`/api/libraries/${props.id}`)
    graph.value = null
    await Promise.all([loadPapers(), loadInsights()])
  } catch (e) {
    fetchError.value = e.message
    // No OA PDF exists — offer to keep the metadata and attach the PDF later.
    fetchOfferFileless.value = e.status === 404 && e.message.includes('open-access')
  } finally {
    fetchBusy.value = false
  }
}

async function openImport() {
  showImport.value = true
  syncNote.value = ''
  try {
    syncInfo.value = await api(`/api/libraries/${props.id}/sync`)
  } catch (e) {
    syncNote.value = e.message
  }
}

async function enableSync() {
  if (!importDir.value.trim()) {
    syncNote.value = 'Enter the Zotero folder path on the server first.'
    return
  }
  syncBusy.value = true
  syncNote.value = ''
  try {
    syncInfo.value = await api(`/api/libraries/${props.id}/sync`, {
      method: 'PUT',
      body: { zotero_dir: importDir.value.trim(), interval_minutes: 60 },
    })
    trackJob(await api(`/api/libraries/${props.id}/sync/run`, { method: 'POST' }))
  } catch (e) {
    syncNote.value = e.message
  } finally {
    syncBusy.value = false
  }
}

async function syncNow() {
  syncBusy.value = true
  try {
    trackJob(await api(`/api/libraries/${props.id}/sync/run`, { method: 'POST' }))
  } catch (e) {
    syncNote.value = e.message
  } finally {
    syncBusy.value = false
  }
}

async function disableSync() {
  syncNote.value = ''
  try {
    await api(`/api/libraries/${props.id}/sync`, { method: 'DELETE' })
    syncInfo.value = null
  } catch (e) {
    syncNote.value = e.message
  }
}

// Settings → Libraries & projects links straight to a panel: ?open=<panel>.
function openRequestedPanel() {
  const panels = {
    edit: [canOwn, openEdit],
    members: [canOwn, () => (showMembers.value = true)],
    watch: [canOwn, openWatch],
    share: [canOwn, () => (showShare.value = true)],
    import: [canEdit, openImport],
  }
  const [allowed, open] = panels[route.query.open] || []
  if (allowed?.value) open()
}

function openWatch() {
  showWatch.value = true
  watchNote.value = ''
}

async function enableWatch() {
  watchBusy.value = true
  watchNote.value = ''
  try {
    watchInfo.value = await api(`/api/libraries/${props.id}/watch`, {
      method: 'PUT',
      body: { enabled: true, interval_minutes: Number(watchInterval.value) || 15 },
    })
  } catch (e) {
    watchNote.value = e.message
  } finally {
    watchBusy.value = false
  }
}

async function watchScanNow() {
  watchBusy.value = true
  try {
    trackJob(await api(`/api/libraries/${props.id}/watch/run`, { method: 'POST' }))
  } catch (e) {
    watchNote.value = e.message
  } finally {
    watchBusy.value = false
  }
}

async function disableWatch() {
  watchNote.value = ''
  try {
    await api(`/api/libraries/${props.id}/watch`, { method: 'DELETE' })
    watchInfo.value = null
  } catch (e) {
    watchNote.value = e.message
  }
}

const indexBusy = ref(false)

async function indexLibrary() {
  indexBusy.value = true
  try {
    trackJob(await api(`/api/libraries/${props.id}/semantic-index`, { method: 'POST' }))
  } catch (e) {
    jobBanner.value = `Semantic index failed: ${e.message}`
    indexBusy.value = false
  }
}

async function ocrLibrary() {
  ocrBusy.value = true
  ocrNote.value = ''
  try {
    trackJob(await api(`/api/libraries/${props.id}/ocr`, { method: 'POST' }))
  } catch (e) {
    ocrNote.value = e.message
    ocrBusy.value = false
  }
}

const ZOTERO_PDF = /^storage\/[A-Za-z0-9]{8}\/[^/]+\.pdf$/i
const BATCH_BYTES = 40 * 1024 * 1024
const BATCH_FILES = 50
const folderProgress = ref('')
const refFile = ref(null)
const refReport = ref(null)

function relativeToPicked(file) {
  return file.webkitRelativePath.split('/').slice(1).join('/')
}

function batchesOf(files) {
  const batches = []
  let batch = []
  let bytes = 0
  for (const file of files) {
    if (batch.length && (bytes + file.size > BATCH_BYTES || batch.length >= BATCH_FILES)) {
      batches.push(batch)
      batch = []
      bytes = 0
    }
    batch.push(file)
    bytes += file.size
  }
  if (batch.length) batches.push(batch)
  return batches
}

function formatBytes(n) {
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`
  if (n >= 1024 ** 2) return `${Math.round(n / 1024 ** 2)} MB`
  return `${Math.max(1, Math.round(n / 1024))} KB`
}

async function importZoteroFolder(event) {
  const picked = [...(event.target.files || [])]
  event.target.value = ''
  if (!picked.length) return
  importError.value = ''
  importReport.value = null
  const sqlite = picked.find((f) => relativeToPicked(f) === 'zotero.sqlite')
  if (!sqlite) {
    importError.value = 'That folder has no zotero.sqlite. Choose the Zotero data folder itself — ' +
      'in Zotero, Settings → Advanced → Files and Folders → Show Data Directory.'
    return
  }
  const pdfs = picked.filter((f) => ZOTERO_PDF.test(relativeToPicked(f)))
  const total = sqlite.size + pdfs.reduce((sum, f) => sum + f.size, 0)
  importBusy.value = true
  const base = `/api/libraries/${props.id}/import/zotero-folder`
  let uploadId = null
  try {
    uploadId = (await api(base, { method: 'POST' })).upload_id
    let sent = 0
    let sentBytes = 0
    for (const batch of [[sqlite], ...batchesOf(pdfs)]) {
      folderProgress.value = `Uploading ${sent} of ${pdfs.length + 1} files ` +
        `(${formatBytes(sentBytes)} of ${formatBytes(total)})…`
      const form = new FormData()
      for (const file of batch) {
        form.append('files', file, file.name)
        form.append('paths', relativeToPicked(file))
      }
      await apiForm(`${base}/${uploadId}/files`, form)
      sent += batch.length
      sentBytes += batch.reduce((sum, f) => sum + f.size, 0)
    }
    folderProgress.value = ''
    trackJob(await api(`${base}/${uploadId}/finish`, { method: 'POST' }))
  } catch (e) {
    folderProgress.value = ''
    importError.value = e.message
    importBusy.value = false
    if (uploadId) api(`${base}/${uploadId}`, { method: 'DELETE' }).catch(() => {})
  }
}

async function importReferenceFile() {
  const file = refFile.value?.files?.[0]
  if (!file) {
    importError.value = 'Choose a .bib, .ris or .json file first.'
    return
  }
  importError.value = ''
  refReport.value = null
  importBusy.value = true
  try {
    const form = new FormData()
    form.append('file', file)
    trackJob(await apiForm(`/api/libraries/${props.id}/import/references`, form))
    refFile.value.value = ''
  } catch (e) {
    importError.value = e.message
    importBusy.value = false
  }
}

async function importZotero() {
  importBusy.value = true
  importError.value = ''
  importReport.value = null
  try {
    const zipFile = importZip.value?.files?.[0]
    let job
    if (zipFile) {
      const form = new FormData()
      form.append('archive', zipFile)
      job = await apiForm(`/api/libraries/${props.id}/import/zotero-archive`, form)
    } else if (importDir.value) {
      job = await api(`/api/libraries/${props.id}/import/zotero`, {
        method: 'POST',
        body: { zotero_dir: importDir.value },
      })
    } else {
      importError.value = currentUser.value?.is_admin
        ? 'Choose a zip archive or enter a server path.'
        : 'Choose a zip archive of your Zotero folder.'
      importBusy.value = false
      return
    }
    trackJob(job)
  } catch (e) {
    importError.value = e.message
    importBusy.value = false
  }
}

async function loadSearches() {
  savedSearches.value = await api(`/api/libraries/${props.id}/searches`)
}

const selectedCollection = computed(() =>
  collections.value.find((c) => String(c.id) === String(collectionFilter.value))
)

const shareTargets = computed(() => [
  { scope: 'library', id: Number(props.id), label: `Whole library — ${library.value?.name}` },
  ...collections.value.map((c) => ({
    scope: 'collection',
    id: c.id,
    label: `Collection — ${c.name} (${c.paper_count} papers)`,
  })),
])

const hasActiveFilters = computed(() =>
  Boolean(query.value || statusFilter.value || tagFilter.value || collectionFilter.value || typeFilter.value)
)

async function saveCurrentSearch() {
  const name = window.prompt(
    'Name this search',
    query.value || tagFilter.value || 'My search'
  )
  if (!name?.trim()) return
  try {
    await api(`/api/libraries/${props.id}/searches`, {
      method: 'POST',
      body: {
        name: name.trim(),
        query: query.value,
        status: statusFilter.value,
        tag: tagFilter.value,
        collection_id: collectionFilter.value || null,
      },
    })
    await loadSearches()
  } catch (e) {
    reportError(e, "Couldn't save the search")
  }
}

function applySearch(search) {
  query.value = search.query
  statusFilter.value = search.status
  tagFilter.value = search.tag
  collectionFilter.value = search.collection_id || ''
}

async function removeSearch(search) {
  try {
    await api(`/api/libraries/${props.id}/searches/${search.id}`, { method: 'DELETE' })
    savedSearches.value = savedSearches.value.filter((s) => s.id !== search.id)
  } catch (e) {
    reportError(e, "Couldn't delete the saved search")
  }
}

async function openDuplicates() {
  showDuplicates.value = true
  mergeError.value = ''
  duplicateGroups.value = null
  try {
    duplicateGroups.value = await api(`/api/libraries/${props.id}/duplicates`)
  } catch (e) {
    mergeError.value = e.message
    return
  }
  for (const [i, group] of duplicateGroups.value.entries()) {
    mergeKeep.value[i] = (group.find((p) => p.file_path) || group[0]).id
  }
}

async function mergeGroup(index) {
  const group = duplicateGroups.value[index]
  const keepId = mergeKeep.value[index]
  mergeBusy.value = true
  mergeError.value = ''
  try {
    await api(`/api/libraries/${props.id}/duplicates/merge`, {
      method: 'POST',
      body: { keep_id: keepId, merge_ids: group.filter((p) => p.id !== keepId).map((p) => p.id) },
    })
    duplicateGroups.value.splice(index, 1)
    library.value = await api(`/api/libraries/${props.id}`)
    await Promise.all([loadPapers(), loadInsights()])
  } catch (e) {
    mergeError.value = e.message
  } finally {
    mergeBusy.value = false
  }
}

async function createCollection() {
  const name = newCollection.value.trim()
  if (!name) return
  collectionError.value = ''
  try {
    await api(`/api/libraries/${props.id}/collections`, { method: 'POST', body: { name } })
    newCollection.value = ''
    await loadCollections()
  } catch (e) {
    collectionError.value = e.message
  }
}

async function renameCollection(collection) {
  const name = window.prompt('Collection name', collection.name)
  if (!name?.trim()) return
  collectionError.value = ''
  try {
    await api(`/api/collections/${collection.id}`, { method: 'PATCH', body: { name: name.trim() } })
    await loadCollections()
  } catch (e) {
    collectionError.value = e.message
  }
}

async function deleteCollection(collection) {
  if (!window.confirm(`Delete "${collection.name}"? Papers stay in the library.`)) return
  collectionError.value = ''
  try {
    await api(`/api/collections/${collection.id}`, { method: 'DELETE' })
    if (collectionFilter.value === collection.id) collectionFilter.value = ''
    await loadCollections()
  } catch (e) {
    collectionError.value = e.message
  }
}

async function addMember() {
  memberError.value = ''
  try {
    await api(`/api/libraries/${props.id}/members`, { method: 'POST', body: memberForm.value })
    memberForm.value = { email: '', role: 'viewer' }
    library.value = await api(`/api/libraries/${props.id}`)
  } catch (e) {
    memberError.value = e.message
  }
}

function eventLine(event) {
  if (event.type === 'added') return `added to the library`
  if (event.type === 'reading') return `${event.user_name} started reading`
  if (event.type === 'highlighted') return `${event.user_name} highlighted a passage`
  if (event.type === 'commented') return `${event.user_name} commented`
  return `${event.user_name} finished reading`
}

function timeAgo(iso) {
  const seconds = (Date.now() - new Date(iso + (iso.endsWith('Z') ? '' : 'Z')).getTime()) / 1000
  if (seconds < 90) return 'just now'
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h ago`
  return `${Math.round(seconds / 86400)}d ago`
}
</script>

<template>
  <div v-if="!library && loadError" class="empty card">
    <span class="glyph">⚠️</span>Couldn't load this library: {{ loadError }}
  </div>
  <div v-if="library" class="library">
    <header class="page-head">
      <div>
        <h1 class="display page-title">{{ library.name }}</h1>
        <p class="muted small">{{ library.paper_count }} papers · you are
          {{ currentUser?.is_admin ? 'admin' : library.my_role }}</p>
      </div>
      <div class="actions">
        <button v-if="canEdit" class="btn" :disabled="uploading" @click="uploadInput?.click()">
          {{ uploading ? 'Uploading…' : '⤒ Upload PDFs' }}
        </button>
        <input
          ref="uploadInput" type="file" multiple accept=".pdf,application/pdf"
          class="hidden-input" @change="uploadFiles($event.target.files)"
        />
        <button v-if="canEdit" class="btn" :disabled="scanning" @click="scan">
          {{ scanning ? 'Scanning…' : '⟳ Scan folder' }}
        </button>
        <button v-if="canOwn" class="btn" @click="openWatch">
          {{ watchInfo?.enabled ? '👁 Watching' : '👁 Watch folder' }}
        </button>
        <button v-if="canEdit" class="btn" @click="openFetch">＋ Fetch paper</button>
        <button v-if="canEdit" class="btn" @click="openImport">Import</button>
        <button class="btn" @click="showExport = true">↓ Export</button>
        <button v-if="canEdit" class="btn" @click="openDuplicates">⧉ Duplicates</button>
        <button v-if="canEdit" class="btn" :disabled="ocrBusy" @click="ocrLibrary">
          {{ ocrBusy ? 'Running OCR…' : '🔎 OCR scanned PDFs' }}
        </button>
        <button
          v-if="canEdit && semanticStatus?.search_ready" class="btn" :disabled="indexBusy"
          title="Embed this library's papers for semantic search and similar papers"
          @click="indexLibrary"
        >{{ indexBusy ? 'Indexing…' : '✦ Semantic index' }}</button>
        <button v-if="canEdit" class="btn" @click="showIntegrity = true">⚑ Integrity</button>
        <button v-if="canOwn" class="btn" @click="showShare = true">🔗 Share</button>
        <button v-if="canOwn" class="btn" @click="showMembers = true">Members</button>
        <button v-if="canOwn" class="btn" @click="openEdit">Edit</button>
        <button class="btn" @click="showActivity = !showActivity">
          {{ showActivity ? 'Hide activity' : 'Activity' }}
        </button>
      </div>
    </header>

    <p v-if="loadError" class="small scan-report error-text">{{ loadError }}</p>
    <p v-if="jobBanner" class="small scan-report" :class="{ 'error-text': jobBanner.includes('failed') }">
      <span v-if="scanning || importBusy || ocrBusy" class="job-spinner"></span>{{ jobBanner }}
    </p>
    <p v-if="uploadNote" class="small scan-report" :class="{ 'error-text': uploadNote.includes('failed') }">
      {{ uploadNote }}
    </p>
    <p v-if="ocrNote" class="small scan-report error-text">{{ ocrNote }}</p>

    <LibraryInsights v-if="stats && stats.paper_count > 0" :stats="stats" />

    <div class="layout" :class="{ 'with-activity': showActivity }">
      <div
        class="main-col" :class="{ 'drop-active': dropActive }"
        @dragover.prevent="dropActive = canEdit"
        @dragleave="dropActive = false"
        @drop.prevent="onDrop"
      >
        <div class="toolbar">
          <input
            v-model="query" type="search" placeholder="Search title, authors, venue, DOI…"
            class="search" aria-label="Search papers"
          />
          <div class="chips" role="tablist">
            <button
              v-for="f in filters" :key="f.value" class="chip"
              :class="{ active: statusFilter === f.value }"
              @click="statusFilter = f.value"
            >{{ f.label }}</button>
          </div>
          <select v-model="sortOrder" class="collection-select" aria-label="Sort papers">
            <option v-for="o in SORTS" :key="o.value" :value="o.value">{{ o.label }}</option>
          </select>
          <select
            v-if="collections.length" v-model="collectionFilter"
            class="collection-select" aria-label="Collection"
          >
            <option value="">All collections</option>
            <option v-for="c in collections" :key="c.id" :value="c.id">
              {{ c.parent_id ? '– ' : '' }}{{ c.name }} ({{ c.paper_count }})
            </option>
          </select>
          <select v-model="typeFilter" class="collection-select type-select" aria-label="Item type">
            <option value="">All types</option>
            <option v-for="t in itemTypes" :key="t.id" :value="t.id">{{ t.label }}</option>
          </select>
          <span class="tool-icons">
            <button
              v-if="canEdit" class="btn btn-ghost btn-icon" title="Manage collections"
              aria-label="Manage collections" @click="showCollections = true"
            >🗂</button>
            <button
              v-if="viewMode === 'list' && papers.length" class="btn btn-ghost btn-icon"
              :class="{ 'panel-toggle-active': selecting }" :aria-pressed="selecting"
              title="Select papers to change them together" aria-label="Select papers"
              @click="toggleSelecting"
            >☑</button>
            <button
              class="btn btn-ghost btn-icon" title="Edit history (Ctrl+Z undoes your last edit)"
              aria-label="Edit history" @click="openHistory"
            >🕘</button>
          </span>
          <div class="chips view-toggle" role="tablist" aria-label="View">
            <button class="chip" :class="{ active: viewMode === 'list' }" @click="setViewMode('list')">☰ List</button>
            <button class="chip" :class="{ active: viewMode === 'graph' }" @click="setViewMode('graph')">⌬ Graph</button>
          </div>
        </div>

        <div v-if="(savedSearches.length || hasActiveFilters) && viewMode === 'list'" class="chips tag-row">
          <button
            v-for="s in savedSearches" :key="s.id" class="chip saved-chip"
            :title="s.query || s.tag || s.status" @click="applySearch(s)"
          >☆ {{ s.name }}
            <span class="chip-remove" role="button" :aria-label="`Delete saved search ${s.name}`"
              @click.stop="removeSearch(s)">✕</span></button>
          <button v-if="hasActiveFilters" class="chip" @click="saveCurrentSearch">＋ Save this search</button>
        </div>

        <div v-if="libraryTags.length && viewMode === 'list'" class="chips tag-row">
          <button
            v-for="t in libraryTags.slice(0, 12)" :key="t.name" class="chip tag-chip"
            :class="{ active: tagFilter === t.name }"
            @click="tagFilter = tagFilter === t.name ? '' : t.name"
          ># {{ t.name }} <span class="muted">{{ t.paper_count }}</span></button>
        </div>

        <template v-if="viewMode === 'list'">
          <PaperList
            v-if="papers.length" v-model:selected="selected"
            :papers="sortedPapers" :selecting="selecting"
          />
          <BulkBar
            v-if="selecting && papers.length" :count="selected.length" :total="papers.length"
            :busy="bulkBusy" noun="paper"
            @select-all="selected = sortedPapers.map((p) => p.id)" @clear="selected = []"
            @done="stopSelecting"
          >
            <select aria-label="Mark selected as" @change="bulkStatus">
              <option value="">Mark as…</option>
              <option value="unread">Unread</option>
              <option value="reading">Reading</option>
              <option value="read">Read</option>
            </select>
            <button v-if="canEdit" type="button" class="btn" @click="openBatch">Change field…</button>
            <select v-if="myProjects.length" aria-label="Add selected to project" @change="bulkProject">
              <option value="">Add to project…</option>
              <option v-for="p in myProjects" :key="p.id" :value="p.id">{{ p.name }}</option>
            </select>
            <button v-if="canEdit" type="button" class="btn btn-danger" @click="bulkDelete">Delete</button>
          </BulkBar>
          <p v-if="bulkNote" class="small muted bulk-note" role="status">{{ bulkNote }}</p>
          <div v-else class="empty card">
            <span class="glyph">🔍</span>
            <template v-if="query || statusFilter">Nothing matches this filter.</template>
            <template v-else-if="canEdit">No papers yet — drop PDFs into
              <span class="mono">{{ library.folder_path }}</span> and scan.</template>
            <template v-else>No papers yet.</template>
          </div>
        </template>

        <template v-else-if="graph">
          <div class="graph-toolbar">
            <button v-if="canEdit" class="btn" :disabled="citationsBusy" @click="fetchCitations()">
              {{ citationsBusy ? 'Fetching…' : '⇣ Fetch citations' }}
            </button>
            <span v-if="citationsNote" class="muted small">{{ citationsNote }}</span>
          </div>
          <CitationGraph
            v-if="graph.nodes.length"
            :nodes="graph.nodes" :edges="graph.edges"
            @select="(id) => router.push(`/papers/${id}`)"
          />
          <div v-if="graph.nodes.length && !graph.edges.length" class="empty card graph-hint">
            No citation links yet between these papers.
            <template v-if="canEdit">“Fetch citations” pulls reference lists from
              Semantic Scholar for papers with a DOI or arXiv id.</template>
          </div>
          <div v-else-if="!graph.nodes.length" class="empty card">
            <span class="glyph">⌬</span>No papers to graph yet.
          </div>
        </template>
      </div>

      <aside v-if="showActivity" class="activity card">
        <h2 class="activity-title">Team activity</h2>
        <ul v-if="activity.length" class="activity-list">
          <li v-for="(event, i) in activity" :key="i">
            <span class="dot" :class="{ read: event.type === 'read', reading: event.type === 'reading' }"></span>
            <span>
              <router-link :to="`/papers/${event.paper_id}`" class="activity-paper">{{ event.paper_title }}</router-link>
              <span class="muted small"> {{ eventLine(event) }} · {{ timeAgo(event.at) }}</span>
            </span>
          </li>
        </ul>
        <p v-else class="muted small">Nothing yet.</p>
      </aside>
    </div>

    <Modal v-if="showEdit" title="Library settings" @close="showEdit = false">
      <form class="modal-form" @submit.prevent="saveEdit()">
        <div>
          <label for="edit-name">Name</label>
          <input id="edit-name" v-model="editForm.name" required />
        </div>
        <div v-if="currentUser?.is_admin">
          <label for="edit-folder">Folder on server</label>
          <input id="edit-folder" v-model="editForm.folder_path" required class="mono" />
          <p class="muted small hint">
            Papers already indexed keep their paths relative to this folder —
            point it at a folder containing the same files (e.g. after moving
            them), not an unrelated one.
          </p>
        </div>
        <div v-else>
          <label>Folder on server</label>
          <p class="mono small">{{ library.folder_path }}</p>
          <p class="muted small hint">Only a server admin can move a library's folder.</p>
        </div>
        <p v-if="editError" class="error-text">{{ editError }}</p>
        <button class="btn btn-primary">Save</button>
      </form>
    </Modal>

    <Modal v-if="showFetch" title="Fetch a paper" @close="showFetch = false">
      <form class="import-form" @submit.prevent="fetchPaper()">
        <p class="muted small">
          Paste a DOI, an arXiv id, or a link containing one. ResearchShelf
          fetches the metadata and downloads the PDF from arXiv or the paper's
          open-access location.
        </p>
        <div>
          <label for="fetch-query">DOI, arXiv id, or link</label>
          <input
            id="fetch-query" v-model="fetchQuery" required class="mono"
            placeholder="10.1038/nature14539 or arXiv:1706.03762"
          />
        </div>
        <p v-if="fetchError" class="error-text">{{ fetchError }}</p>
        <p v-if="fetchedPaper" class="small import-result">
          Added <router-link :to="`/papers/${fetchedPaper.id}`">{{ fetchedPaper.title }}</router-link><template
            v-if="fetchedPaper.file_path === ''"> without a PDF — attach one from its paper page</template>.
          Fetch another, or close this dialog.
        </p>
        <div class="fetch-actions">
          <button class="btn btn-primary" :disabled="fetchBusy || fetchQuery.length < 3">
            {{ fetchBusy ? 'Fetching…' : 'Fetch paper' }}
          </button>
          <button
            v-if="fetchOfferFileless" type="button" class="btn" :disabled="fetchBusy"
            @click="fetchPaper(true)"
          >Add without PDF</button>
        </div>
      </form>
      <details class="manual-entry" :open="manualOpen" @toggle="manualOpen = $event.target.open">
        <summary>No DOI? Enter the details by hand</summary>
        <form class="import-form" @submit.prevent="createManual()">
          <p class="muted small">
            For books, theses, web pages, datasets, software or talks. Attach a
            file later from the entry's page.
          </p>
          <div><label for="manual-title">Title</label><input id="manual-title" v-model="manual.title" required /></div>
          <div class="manual-row">
            <div><label for="manual-authors">Authors (comma-separated)</label><input id="manual-authors" v-model="manual.authors" /></div>
            <div><label for="manual-year">Year</label><input id="manual-year" v-model="manual.year" type="number" /></div>
          </div>
          <ItemFields :model="manual" />
          <p v-if="manualError" class="error-text">{{ manualError }}</p>
          <p v-if="manualAdded" class="small import-result">
            Added <router-link :to="`/papers/${manualAdded.id}`">{{ manualAdded.title }}</router-link>.
          </p>
          <div class="fetch-actions">
            <button class="btn btn-primary" :disabled="!manual.title.trim()">Add entry</button>
          </div>
        </form>
      </details>
      <details class="manual-entry">
        <summary>Scan pages with your camera</summary>
        <ScanPages :library-id="id" @added="scanAdded" />
      </details>
      <details class="manual-entry">
        <summary>Save from any web page with a browser button</summary>
        <p class="muted small">
          Drag this button to your browser's bookmarks bar:
          <a class="btn bookmarklet" :href="bookmarklet" @click.prevent>＋ ResearchShelf</a>
        </p>
        <p class="muted small">
          On a paper's page (a journal, arXiv, PubMed) it adds the paper with its
          open-access PDF; on any other page — a blog post, documentation, a news
          article — it saves the page with its text as a searchable snapshot, and
          what you selected as your note. It sends the page from your browser; this
          server fetches nothing. Sites that log you in (paywalled PDFs) are better
          served by the Zotero connector relay.
        </p>
      </details>
    </Modal>

    <Modal v-if="showImport" title="Import" @close="showImport = false">
      <div class="import-form">
        <section class="import-option">
          <h3 class="import-heading">From Zotero</h3>
          <p class="muted small">
            Choose your Zotero data folder — the one holding
            <span class="mono">zotero.sqlite</span> and <span class="mono">storage/</span>
            (in Zotero: Settings → Advanced → Files and Folders → Show Data Directory;
            usually <span class="mono">~/Zotero</span>). Only the database and your PDFs
            are sent. Papers, notes, tags and collections come along.
          </p>
          <label class="btn btn-primary file-btn" :class="{ disabled: importBusy }">
            📁 Choose Zotero folder…
            <input type="file" webkitdirectory directory multiple class="visually-hidden"
              :disabled="importBusy" @change="importZoteroFolder" />
          </label>
          <p v-if="folderProgress" class="small" role="status">
            <span class="job-spinner"></span>{{ folderProgress }}
          </p>
          <p v-if="importReport" class="small import-result">
            Imported {{ importReport.imported }} papers
            ({{ importReport.notes_imported }} with notes,
            {{ importReport.collections_created }} collections)<template
              v-if="importReport.duplicates">, {{ importReport.duplicates }} already in the library</template><template
              v-if="importReport.no_pdf">, {{ importReport.no_pdf }} items had no PDF</template><template
              v-if="importReport.missing_files">, {{ importReport.missing_files }} files missing on disk</template>.
          </p>
        </section>

        <section class="import-option">
          <h3 class="import-heading">From a reference file</h3>
          <p class="muted small">
            A BibTeX (.bib), RIS (.ris) or CSL-JSON (.json) export from Mendeley,
            EndNote, Paperpile, JabRef or anywhere else. Entries arrive without PDFs —
            attach them later — and anything already here is skipped.
          </p>
          <form class="ref-row" @submit.prevent="importReferenceFile()">
            <label for="ref-file" class="visually-hidden">Reference file</label>
            <input id="ref-file" ref="refFile" type="file"
              accept=".bib,.bibtex,.ris,.json,.txt,application/x-bibtex,application/json" />
            <button class="btn" :disabled="importBusy">Import file</button>
          </form>
          <p v-if="refReport" class="small import-result">
            Added {{ refReport.added }} entries<template
              v-if="refReport.duplicates">, {{ refReport.duplicates }} already in the library</template><template
              v-if="refReport.skipped">, {{ refReport.skipped }} without a title skipped</template>.
          </p>
        </section>

        <p v-if="importError" class="error-text" role="alert">{{ importError }}</p>

        <details class="import-more">
          <summary class="small">Other ways to import from Zotero</summary>
          <form class="import-form" @submit.prevent="importZotero()">
            <div>
              <label for="zotero-zip">A zip of the Zotero folder</label>
              <input id="zotero-zip" ref="importZip" type="file" accept=".zip,application/zip" />
            </div>
            <div v-if="currentUser?.is_admin">
              <label for="zotero-dir">A folder on the server</label>
              <input id="zotero-dir" v-model="importDir" class="mono"
                placeholder="/home/you/Zotero" />
              <p class="muted small hint">
                For when the Zotero folder is on the same machine. If ResearchShelf
                runs in Docker, mount it into the container first.
              </p>
            </div>
            <button class="btn" :disabled="importBusy">
              {{ importBusy ? 'Importing…' : 'Import' }}
            </button>
        <div v-if="syncInfo || currentUser?.is_admin" class="sync-box">
          <template v-if="syncInfo">
            <p class="small">
              🔄 Auto-sync on — re-imports from
              <span class="mono">{{ syncInfo.zotero_dir }}</span>
              every {{ syncInfo.interval_minutes }} min<template v-if="syncInfo.last_synced_at">;
              last sync {{ timeAgo(syncInfo.last_synced_at) }}</template>.
            </p>
            <div class="sync-actions">
              <button type="button" class="btn" :disabled="syncBusy" @click="syncNow">Sync now</button>
              <button type="button" class="btn btn-ghost" @click="disableSync">Stop syncing</button>
            </div>
          </template>
          <template v-else-if="currentUser?.is_admin">
            <button type="button" class="btn" :disabled="syncBusy" @click="enableSync">
              🔄 Keep in sync automatically
            </button>
            <p class="muted small hint">
              Uses the server path above: re-imports every hour, so new Zotero
              items appear here without manual imports. Imports are
              idempotent — nothing duplicates.
            </p>
          </template>
          <p v-if="syncNote" class="error-text small">{{ syncNote }}</p>
        </div>
          </form>
        </details>
      </div>
    </Modal>

    <Modal v-if="showWatch" title="Watch folder" @close="showWatch = false">
      <div class="import-form">
        <p class="muted small">
          Follow this library's folder: the server rescans it on an interval
          and ingests anything new automatically — drop a PDF in and it
          appears here without pressing Scan. Uses the same idempotent scan,
          so nothing duplicates.
        </p>
        <template v-if="watchInfo?.enabled">
          <p class="small">
            👁 Watching every {{ watchInfo.interval_minutes }} min<template
              v-if="watchInfo.last_scanned_at">; last scan {{ timeAgo(watchInfo.last_scanned_at) }}</template>.
          </p>
          <div class="sync-actions">
            <button type="button" class="btn" :disabled="watchBusy" @click="watchScanNow">Scan now</button>
            <button type="button" class="btn btn-ghost" @click="disableWatch">Stop watching</button>
          </div>
        </template>
        <template v-else>
          <div class="edit-row">
            <div>
              <label for="watch-interval">Check every (minutes)</label>
              <input id="watch-interval" v-model="watchInterval" type="number" min="1" max="1440" />
            </div>
          </div>
          <button type="button" class="btn btn-primary" :disabled="watchBusy" @click="enableWatch">
            👁 Start watching
          </button>
        </template>
        <p v-if="watchNote" class="error-text small">{{ watchNote }}</p>
      </div>
    </Modal>

    <Modal v-if="showExport" title="Export" @close="showExport = false">
      <div class="export-list">
        <button class="btn" @click="downloadText(`/api/libraries/${id}/export.bib`, `${library.name}.bib`)">
          BibTeX <span class="muted small">— LaTeX, pandoc</span>
        </button>
        <button
          v-if="selectedCollection"
          class="btn"
          @click="downloadText(`/api/collections/${selectedCollection.id}/export.bib`, `${selectedCollection.name}.bib`)"
        >
          BibTeX — “{{ selectedCollection.name }}” only
          <span class="muted small">— same citekeys as the full library</span>
        </button>
        <button class="btn" @click="downloadText(`/api/libraries/${id}/export.csl.json`, `${library.name}.csl.json`)">
          CSL-JSON <span class="muted small">— pandoc/citeproc, Zotero</span>
        </button>
        <button class="btn" @click="downloadText(`/api/libraries/${id}/export.ris`, `${library.name}.ris`)">
          RIS <span class="muted small">— EndNote, most reference managers</span>
        </button>
        <button class="btn" @click="downloadText(`/api/libraries/${id}/notes/export.md`, `${library.name}-notes.md`)">
          My notes & highlights <span class="muted small">— Markdown review document</span>
        </button>
      </div>
    </Modal>

    <Modal v-if="showShare" title="Public share links" @close="showShare = false">
      <SharePanel scope="library" :target-id="id" :targets="shareTargets" />
    </Modal>

    <Modal v-if="showDuplicates" title="Duplicates" @close="showDuplicates = false">
      <p v-if="duplicateGroups === null && !mergeError" class="muted small">Scanning for duplicates…</p>
      <p v-else-if="duplicateGroups && !duplicateGroups.length" class="muted small">
        No duplicates found — entries sharing a DOI, arXiv id, or title would
        show up here (the classic case: a preprint and its published version).
      </p>
      <div v-for="(group, i) in duplicateGroups" :key="group[0].id" class="dup-group card">
        <label v-for="p in group" :key="p.id" class="dup-row">
          <input type="radio" :name="`keep-${i}`" :value="p.id" v-model="mergeKeep[i]" />
          <span class="dup-info">
            <span class="dup-title">{{ p.title }}</span>
            <span class="muted small">
              {{ p.year || '—' }} · {{ p.doi || p.arxiv_id || 'no id' }}
              · {{ p.file_path ? 'has PDF' : 'no PDF' }}
            </span>
          </span>
        </label>
        <button class="btn btn-primary merge-btn" :disabled="mergeBusy" @click="mergeGroup(i)">
          Merge into selected
        </button>
        <p class="muted small">
          Notes, highlights, tags, collections, and reading progress all move
          to the kept entry; a distinct PDF is kept as an attachment.
        </p>
      </div>
      <p v-if="mergeError" class="error-text small">{{ mergeError }}</p>
    </Modal>

    <Modal v-if="showIntegrity" title="Research integrity" @close="showIntegrity = false">
      <p class="muted small">
        On-demand sweeps — nothing here runs automatically or on page load.
        Each checks papers in this library against an external source and
        caches the result.
      </p>
      <div class="integrity-row">
        <div class="integrity-info">
          <strong>Retraction watch</strong>
          <p class="muted small">
            Checks every paper with a DOI against Crossref's retraction data
            (which also carries the Retraction Watch dataset). Retracted
            papers get an unmissable badge — verify before citing.
          </p>
          <p v-if="retractionNote" class="small integrity-result">{{ retractionNote }}</p>
        </div>
        <button class="btn" :disabled="retractionBusy" @click="checkRetractions">
          {{ retractionBusy ? 'Checking…' : 'Check retractions' }}
        </button>
      </div>
      <div class="integrity-row">
        <div class="integrity-info">
          <strong>Preprint → published</strong>
          <p class="muted small">
            Looks for a peer-reviewed version of DOI-less arXiv papers, matched
            by title on Crossref. Matches wait on the paper page for you to
            accept or dismiss — nothing is filled in automatically.
          </p>
          <p v-if="preprintNote" class="small integrity-result">{{ preprintNote }}</p>
        </div>
        <button class="btn" :disabled="preprintBusy" @click="checkPreprints">
          {{ preprintBusy ? 'Checking…' : 'Check for published versions' }}
        </button>
      </div>
      <div class="integrity-row">
        <div class="integrity-info">
          <strong>Cited-by counts</strong>
          <p class="muted small">
            Refreshes OpenAlex citation counts for papers with a DOI or arXiv
            id — cached and shown on paper pages, lists, and graph nodes.
          </p>
          <p v-if="citationMetricsNote" class="small integrity-result">{{ citationMetricsNote }}</p>
        </div>
        <button class="btn" :disabled="citationMetricsBusy" @click="refreshCitationMetrics">
          {{ citationMetricsBusy ? 'Refreshing…' : 'Refresh citation counts' }}
        </button>
      </div>
    </Modal>

    <Modal v-if="showBatch" :title="`Change ${selected.length} paper${selected.length === 1 ? '' : 's'}`" @close="showBatch = false">
      <form class="batch-form" @submit.prevent="applyBatch()">
        <label class="small">What to change
          <select v-model="batch.action" @change="batch.value = ''">
            <option v-for="a in BATCH_ACTIONS" :key="a.value" :value="a.value">{{ a.label }}</option>
          </select>
        </label>
        <label v-if="batch.action === 'venue'" class="small">Venue
          <input v-model="batch.value" placeholder="Leave empty to clear it" />
        </label>
        <label v-else-if="batch.action === 'year'" class="small">Year
          <input v-model="batch.value" inputmode="numeric" placeholder="Leave empty to clear it" />
        </label>
        <label v-else-if="batch.action === 'item_type'" class="small">Item type
          <select v-model="batch.value">
            <option v-for="t in itemTypes" :key="t.id" :value="t.id">{{ t.label }}</option>
          </select>
        </label>
        <label v-else-if="batch.action.endsWith('_tags')" class="small">Tag
          <input v-model="batch.value" list="batch-tags" placeholder="Tag name" />
          <datalist id="batch-tags">
            <option v-for="t in libraryTags" :key="t.name" :value="t.name" />
          </datalist>
        </label>
        <label v-else class="small">Collection
          <select v-model="batch.value">
            <option value="" disabled>Choose…</option>
            <option v-for="c in collections" :key="c.id" :value="c.id">{{ c.name }}</option>
          </select>
        </label>
        <p v-if="batch.action.endsWith('collection') && !collections.length" class="muted small">
          This library has no collections yet — create one with 🗂 first.
        </p>
        <p class="muted small">One change for all of them; Undo (or Ctrl+Z) reverses it in one step.</p>
        <p v-if="batchError" class="error-text small">{{ batchError }}</p>
        <div class="batch-actions">
          <button type="button" class="btn btn-ghost" @click="showBatch = false">Cancel</button>
          <button class="btn btn-primary" :disabled="batchBusy || (batch.action === 'item_type' && !batch.value)">
            {{ batchBusy ? 'Changing…' : 'Change' }}
          </button>
        </div>
      </form>
    </Modal>

    <Modal v-if="showHistory" title="Edit history" @close="showHistory = false">
      <p class="muted small">
        Changes to papers' details, tags and collections in this library, newest first.
        <template v-if="canEdit">Ctrl+Z undoes your last one; Ctrl+Shift+Z redoes it.</template>
      </p>
      <p v-if="historyError" class="error-text small">{{ historyError }}</p>
      <ul v-if="history.length" class="history-list">
        <li v-for="op in history" :key="op.id" :class="{ undone: op.undone_at }">
          <span class="history-text">
            {{ op.summary }}
            <span class="muted small">
              — {{ op.user_name || 'someone' }}, {{ timeAgo(op.created_at) }}<template v-if="op.undone_at"> · undone</template>
            </span>
          </span>
          <button
            v-if="canEdit && (op.can_undo || op.can_redo)" class="btn btn-ghost small-btn"
            @click="historyStep(op)"
          >{{ op.can_undo ? 'Undo' : 'Redo' }}</button>
          <span v-else-if="op.kind === 'merge'" class="muted small" title="Merges can't be undone">—</span>
        </li>
      </ul>
      <p v-else-if="!historyError" class="muted small">No edits yet.</p>
    </Modal>

    <Modal v-if="showCollections" title="Collections" @close="showCollections = false">
      <ul v-if="collections.length" class="collection-list">
        <li v-for="c in collections" :key="c.id">
          <span>{{ c.parent_id ? '– ' : '' }}{{ c.name }} <span class="muted small">{{ c.paper_count }}</span></span>
          <span class="collection-actions">
            <button class="btn btn-ghost btn-icon" :aria-label="`Rename ${c.name}`" @click="renameCollection(c)">✎</button>
            <button class="btn btn-ghost btn-icon" :aria-label="`Delete ${c.name}`" @click="deleteCollection(c)">✕</button>
          </span>
        </li>
      </ul>
      <p v-else class="muted small">
        Collections organize papers within the library — like folders, except
        a paper can be in several. Add papers from their paper pages.
      </p>
      <form class="member-row collection-form" @submit.prevent="createCollection">
        <input v-model="newCollection" placeholder="New collection name" aria-label="New collection" />
        <button class="btn btn-primary">Create</button>
      </form>
      <p v-if="collectionError" class="error-text small">{{ collectionError }}</p>
    </Modal>

    <Modal v-if="showMembers" title="Members" @close="showMembers = false">
      <ul class="member-list">
        <li v-for="member in library.members" :key="member.user.id">
          <span>
            {{ member.user.name }}
            <span class="muted small">{{ member.user.email }}</span>
          </span>
          <span class="member-badges">
            <span class="badge">{{ member.role }}</span>
            <span v-if="member.user.is_admin" class="badge accent" title="Server admin — owner rights everywhere">admin</span>
          </span>
        </li>
      </ul>
      <form class="member-form" @submit.prevent="addMember">
        <label for="member-email">Add or update a member</label>
        <div class="member-row">
          <PersonPicker id="member-email" v-model="memberForm.email" />
          <select v-model="memberForm.role" aria-label="Role">
            <option value="viewer">viewer</option>
            <option value="editor">editor</option>
            <option value="owner">owner</option>
          </select>
        </div>
        <p v-if="memberError" class="error-text">{{ memberError }}</p>
        <button class="btn btn-primary">Add member</button>
      </form>
    </Modal>
  </div>
</template>

<style scoped>
.bulk-note { margin-top: 8px; }
.page-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 18px;
}
.page-title { font-size: clamp(22px, 4vw, 28px); }
.actions { display: flex; flex-wrap: wrap; gap: 8px; }

.scan-report { margin-bottom: 12px; color: var(--read); }
.scan-report.error-text { color: var(--danger); }
.job-spinner {
  display: inline-block;
  width: 11px;
  height: 11px;
  margin-right: 7px;
  border: 2px solid var(--accent-soft);
  border-top-color: var(--accent);
  border-radius: 50%;
  animation: spin 0.9s linear infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }

.layout { display: flex; flex-direction: column; gap: 16px; }
@media (min-width: 900px) {
  .layout.with-activity { display: grid; grid-template-columns: 1fr 290px; align-items: start; }
}

.toolbar { display: flex; flex-direction: column; gap: 10px; margin-bottom: 14px; }
.tool-icons { display: flex; gap: 4px; align-items: center; }
.chips { display: flex; gap: 8px; overflow-x: auto; }
@media (min-width: 640px) {
  .toolbar { flex-direction: row; align-items: center; flex-wrap: wrap; }
  .search { max-width: 340px; }
  .view-toggle { margin-left: auto; }
}

.graph-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}
.graph-hint { margin-top: 12px; padding: 20px; }

.hidden-input { display: none; }
.collection-select { width: auto; max-width: 240px; }
.tag-row { margin-bottom: 12px; }
.tag-chip { flex: none; }
.saved-chip { flex: none; display: inline-flex; align-items: center; gap: 6px; }
.chip-remove { opacity: 0.55; font-size: 10px; }
.chip-remove:hover { opacity: 1; }
.main-col { border-radius: var(--radius); }
.main-col.drop-active {
  outline: 2px dashed var(--accent);
  outline-offset: 6px;
}

.activity { padding: 16px; }
.activity-title { font-size: 14px; margin-bottom: 12px; color: var(--text-2); text-transform: uppercase; letter-spacing: 0.05em; }
.activity-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 12px; }
.activity-list li { display: flex; gap: 9px; align-items: baseline; }
.activity-list li > span:last-child { min-width: 0; overflow-wrap: anywhere; }
.activity-list .dot { position: relative; top: -1px; flex: none; }
.activity-paper { color: var(--text); font-weight: 550; margin-right: 4px; }

.import-form { display: flex; flex-direction: column; gap: 14px; }
.fetch-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.import-form .hint { margin-top: 4px; }
.import-option { display: flex; flex-direction: column; gap: 8px; }
.import-option + .import-option { border-top: 1px solid var(--border); padding-top: 14px; }
.import-heading { font-size: 15px; margin: 0; }
.file-btn { align-self: flex-start; cursor: pointer; }
.file-btn.disabled { opacity: 0.6; pointer-events: none; }
.ref-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.ref-row input { flex: 1; min-width: 180px; }
.import-more { border-top: 1px solid var(--border); padding-top: 12px; }
.import-more summary { cursor: pointer; color: var(--text-2); }
.import-more > .import-form { margin-top: 12px; }
.visually-hidden {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden;
  clip: rect(0 0 0 0); white-space: nowrap; border: 0;
}
.sync-box { border-top: 1px solid var(--border); padding-top: 12px; display: flex; flex-direction: column; gap: 8px; }
.sync-actions { display: flex; gap: 8px; }
.import-result { color: var(--read); }

.export-list { display: flex; flex-direction: column; gap: 8px; }
.export-list .btn { justify-content: flex-start; gap: 8px; }

.dup-group { padding: 14px; margin-bottom: 12px; display: flex; flex-direction: column; gap: 10px; }
.dup-row { display: flex; align-items: flex-start; gap: 10px; cursor: pointer; }
.dup-row input { width: auto; margin-top: 4px; }
.dup-info { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.dup-title { font-weight: 550; }
.merge-btn { align-self: flex-start; }

.integrity-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  padding: 12px 0;
  border-top: 1px solid var(--border);
}
.integrity-row:first-of-type { border-top: none; padding-top: 4px; }
.integrity-info { min-width: 0; }
.integrity-info p { margin-top: 3px; }
.integrity-result { color: var(--read); }
.integrity-row .btn { flex: none; }

.collection-list { list-style: none; padding: 0; margin: 0 0 14px; display: flex; flex-direction: column; gap: 8px; }
.collection-list li { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
.collection-actions { display: flex; gap: 4px; }
.collection-form { margin-top: 4px; }

.member-list { list-style: none; padding: 0; margin: 10px 0 18px; display: flex; flex-direction: column; gap: 10px; }
.member-list li { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
.member-list .muted { display: block; }
.member-badges { display: flex; gap: 5px; flex: none; }
.member-form { display: flex; flex-direction: column; gap: 10px; border-top: 1px solid var(--border); padding-top: 16px; }
.member-row { display: flex; gap: 8px; }
.member-row select { width: 110px; flex: none; }
.type-select { width: auto; max-width: 11rem; }
.bookmarklet { cursor: grab; margin-left: 4px; }
.manual-entry { margin-top: 1rem; border-top: 1px solid var(--border); padding-top: 0.75rem; }
.manual-entry summary { cursor: pointer; color: var(--text-2); }
.manual-entry .import-form { margin-top: 0.75rem; }
.manual-row { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 1fr); gap: 0.75rem; }
.panel-toggle-active { background: var(--accent-soft); color: var(--accent); }
.batch-form { display: flex; flex-direction: column; gap: 10px; min-width: min(380px, 80vw); }
.batch-form label { display: flex; flex-direction: column; gap: 4px; }
.batch-actions { display: flex; justify-content: flex-end; gap: 8px; }
.history-list { list-style: none; padding: 0; margin: 8px 0 0; display: flex; flex-direction: column; gap: 6px; max-height: 60vh; overflow-y: auto; }
.history-list li {
  display: flex; align-items: center; gap: 10px; justify-content: space-between;
  padding: 7px 10px; border: 1px solid var(--border); border-radius: var(--radius-sm);
}
.history-list li.undone .history-text { text-decoration: line-through; color: var(--text-2); }
.history-text { overflow-wrap: anywhere; }
.small-btn { min-height: 30px; padding: 4px 10px; font-size: 13px; flex: none; }
</style>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, apiForm, downloadText, pollJob, reportError } from '../api.js'
import { prefs } from '../prefs.js'
import CitationGaps from '../components/CitationGaps.vue'
import CitationGraph from '../components/CitationGraph.vue'
import { shouldFetchUnasked } from '../graphFetch.js'
import PersonPicker from '../components/PersonPicker.vue'
import BulkBar from '../components/BulkBar.vue'
import NotebookCards from '../components/NotebookCards.vue'
import ReviewPanel from '../components/ReviewPanel.vue'
import AskPanel from '../components/AskPanel.vue'
import LiteratureMatrix from '../components/LiteratureMatrix.vue'
import ClaimLedger from '../components/ClaimLedger.vue'
import Modal from '../components/Modal.vue'
import PaperList from '../components/PaperList.vue'
import ReadingOrder from '../components/ReadingOrder.vue'
import SharePanel from '../components/SharePanel.vue'
import MetaAnalysis from '../components/synthesis/MetaAnalysis.vue'
import RiskOfBias from '../components/synthesis/RiskOfBias.vue'

const props = defineProps({ id: String })

const project = ref(null)
let mounted = true
onUnmounted(() => {
  mounted = false
})
const papers = ref([])
const suggestions = ref([])
const route = useRoute()
const initialTab = route.query.tab
// Papers and the inbox are always there; the other tools are tabs only when
// the project has them switched on (its settings) or already uses them.
const TOOL_TABS = {
  graph: '⌬ Graph', write: '✍ Write', notebook: '📓 Notebook', matrix: '▦ Matrix',
  claims: '⚖ Claims', review: '☑ Review', meta: '∑ Meta-analysis', rob: '⚖ Risk of bias',
}
const tab = ref(initialTab === 'inbox' || initialTab in TOOL_TABS ? initialTab : 'papers')
const tools = ref(null) // {enabled, in_use, tools, templates}
const toolCounts = ref({})
const opened = ref(new Set(initialTab in TOOL_TABS ? [initialTab] : []))
const toolsMenu = ref(false)
const shownTools = computed(() => {
  const on = new Set([...(tools.value?.enabled || []), ...(tools.value?.in_use || []), ...opened.value])
  return Object.keys(TOOL_TABS).filter((id) => on.has(id)).map((id) => ({ id, label: TOOL_TABS[id] }))
})
const hiddenTools = computed(() =>
  (tools.value?.tools || []).filter((t) => !shownTools.value.some((shown) => shown.id === t.id)))
const tabCounts = computed(() => ({
  ...toolCounts.value, write: manuscripts.value.length, claims: claimCount.value,
  notebook: notebookEntries.value?.length,
}))
async function loadTools() {
  tools.value = await api(`/api/projects/${props.id}/tools`).catch(() => null)
}
async function saveTools(enabled) {
  tools.value = await api(`/api/projects/${props.id}/tools`, { method: 'PUT', body: { enabled } })
}
async function addTool(id) {
  opened.value = new Set([...opened.value, id])
  toolsMenu.value = false
  setTab(id)
  if (!tools.value) return
  await saveTools([...tools.value.enabled, id]).catch((e) => reportError(e, "Couldn't keep that tool on"))
}
function setCount(id, n) {
  toolCounts.value = { ...toolCounts.value, [id]: n }
}
const orderedTools = computed(() =>
  Object.keys(TOOL_TABS).filter((id) => settingsForm.value?.tools?.includes(id)))
const domainInfo = ref(null)
const showAsk = ref(false)
const domainChoices = ref([])
const reviewKey = ref(0)
const notebookEntries = ref(null)
const claimCount = ref(null)
const manuscripts = ref([])
const showNewManuscript = ref(false)
const newManuscript = ref({ name: '', mode: 'rich' })
const manuscriptBusy = ref(false)
const manuscriptError = ref('')
const router = useRouter()
const graph = ref(null)
const gapsVersion = ref(0)
const citationsBusy = ref(false)
const citationsNote = ref('')
const refreshing = ref(false)
const inboxFilter = ref('')
const sourceFilter = ref('')

const showSettings = ref(false)
const settingsForm = ref({})
const settingsError = ref('')

const showAddPapers = ref(false)
const pickerQuery = ref('')
const pickerResults = ref([])
const pickerLibraries = ref([])

const feeds = ref([])
const newFeedUrl = ref('')
const feedBusy = ref(false)
const feedError = ref('')

const showShare = ref(false)
const showBrief = ref(false)
const briefText = ref('')
const briefCopied = ref(false)

// Where accepted inbox papers go when they aren't on a shelf yet,
// remembered per project in this browser.
const shelves = ref([])
const acceptKey = `rs_accept_library_${props.id}`
const acceptLibrary = ref(readStored(acceptKey))
const acceptNote = ref(null)
watch(acceptLibrary, (id) => {
  try {
    if (id != null) localStorage.setItem(acceptKey, String(id))
  } catch {
    // Storage can be unavailable; the choice just isn't remembered.
  }
})

function readStored(key) {
  try {
    const value = Number(localStorage.getItem(key))
    return Number.isFinite(value) && value > 0 ? value : null
  } catch {
    return null
  }
}

const members = ref([])
const showCollaborators = ref(false)
const newMember = ref({ email: '', role: 'editor' })
const memberError = ref('')
const loadError = ref('')
const canEdit = computed(() => ['editor', 'owner'].includes(project.value?.my_role))
const canOwn = computed(() => project.value?.my_role === 'owner')

// The server says how old an inbox may get before opening the project refreshes it.
const DEFAULT_STALE_SECONDS = 6 * 60 * 60

const sources = computed(() => [...new Set(suggestions.value.map((s) => s.source))])
const visibleSuggestions = computed(() =>
  suggestions.value.filter((s) => {
    if (sourceFilter.value && s.source !== sourceFilter.value) return false
    if (!inboxFilter.value) return true
    const haystack = `${s.title} ${s.authors.join(' ')} ${s.abstract || ''} ${s.reason}`.toLowerCase()
    return haystack.includes(inboxFilter.value.toLowerCase())
  })
)

onMounted(async () => {
  api(`/api/projects/${props.id}/synthesis`).then((t) => (toolCounts.value = t.counts)).catch(() => {})
  loadTools()
  await load()
  if (!project.value) return
  // Settings → Libraries & projects links straight to a panel: ?open=<panel>.
  if (route.query.open === 'settings' && canEdit.value) openSettings()
  else if (route.query.open === 'share' && canOwn.value) showShare.value = true
  if (tab.value === 'graph') {
    await loadGraph().catch((e) => reportError(e, "Couldn't load the graph"))
    fetchCitationsUnasked()
  }
  if (tab.value === 'notebook') loadNotebook()
  loadDomain().catch(() => {})
  autoRefresh()
})

async function load() {
  loadError.value = ''
  const results = await Promise.allSettled([
    api(`/api/projects/${props.id}`),
    api(`/api/projects/${props.id}/papers`),
    api(`/api/projects/${props.id}/suggestions`),
    api(`/api/projects/${props.id}/feeds`),
    api('/api/manuscripts'),
    api('/api/libraries'),
  ])
  const [proj, projPapers, pending, projFeeds, allManuscripts, libraries] = results
  if (proj.status === 'rejected') {
    loadError.value = proj.reason.message
    return
  }
  project.value = proj.value
  if (projPapers.status === 'fulfilled') papers.value = projPapers.value
  if (pending.status === 'fulfilled') suggestions.value = pending.value
  if (projFeeds.status === 'fulfilled') feeds.value = projFeeds.value
  if (libraries.status === 'fulfilled') {
    shelves.value = libraries.value.filter((l) => ['editor', 'owner'].includes(l.my_role))
    if (!shelves.value.some((l) => l.id === acceptLibrary.value)) {
      acceptLibrary.value = shelves.value[0]?.id ?? null
    }
  }
  if (allManuscripts.status === 'fulfilled') {
    manuscripts.value = allManuscripts.value.filter((m) => m.project_id === Number(props.id))
  }
  const failed = results.find((r) => r.status === 'rejected')
  if (failed) loadError.value = `Parts of this project couldn't load: ${failed.reason.message}`
}

function openNewManuscript() {
  newManuscript.value = { name: `${project.value.name} draft`, mode: prefs.value.editor_default_mode }
  manuscriptError.value = ''
  showNewManuscript.value = true
}

async function createManuscript() {
  const name = newManuscript.value.name?.trim()
  if (!name) return
  manuscriptBusy.value = true
  manuscriptError.value = ''
  try {
    const created = await api('/api/manuscripts', {
      method: 'POST',
      body: { name, mode: newManuscript.value.mode, project_id: Number(props.id) },
    })
    router.push(`/manuscripts/${created.id}`)
  } catch (e) {
    manuscriptError.value = e.message
  } finally {
    manuscriptBusy.value = false
  }
}

async function addFeed() {
  const url = newFeedUrl.value.trim()
  if (!url) return
  feedBusy.value = true
  feedError.value = ''
  try {
    const feed = await api(`/api/projects/${props.id}/feeds`, { method: 'POST', body: { url } })
    feeds.value = [...feeds.value, feed]
    newFeedUrl.value = ''
  } catch (e) {
    feedError.value = e.message
  } finally {
    feedBusy.value = false
  }
  if (!feedError.value && project.value?.discovery_enabled !== false) refresh()
}

async function removeFeed(feed) {
  feedError.value = ''
  try {
    await api(`/api/projects/${props.id}/feeds/${feed.id}`, { method: 'DELETE' })
    feeds.value = feeds.value.filter((f) => f.id !== feed.id)
  } catch (e) {
    feedError.value = e.message
  }
}

function autoRefresh() {
  if (!project.value?.keywords || project.value.discovery_enabled === false) return
  const last = project.value.last_refreshed_at
  const staleMs = (project.value.discovery_stale_seconds ?? DEFAULT_STALE_SECONDS) * 1000
  const stale = !last || Date.now() - new Date(last + (last.endsWith('Z') ? '' : 'Z')).getTime() > staleMs
  if (stale) refresh()
}

async function refresh() {
  refreshing.value = true
  try {
    const job = await api(`/api/projects/${props.id}/refresh`, { method: 'POST' })
    await pollJob(job, 1500, () => mounted)
    const [proj, pending, subscribed] = await Promise.all([
      api(`/api/projects/${props.id}`),
      api(`/api/projects/${props.id}/suggestions`),
      api(`/api/projects/${props.id}/feeds`),
    ])
    project.value = proj
    suggestions.value = pending
    feeds.value = subscribed
  } catch (e) {
    if (mounted) reportError(e, "Couldn't check for new papers")
  } finally {
    refreshing.value = false
  }
}

async function setTab(name) {
  tab.value = name
  if (name === 'notebook') loadNotebook()
  if (name === 'graph' && !graph.value) {
    await loadGraph().catch((e) => reportError(e, "Couldn't load the graph"))
    fetchCitationsUnasked()
  }
}

async function loadNotebook() {
  notebookEntries.value = await api(`/api/notebook?project_id=${props.id}`).catch((e) => {
    reportError(e, "Couldn't load the notebook")
    return []
  })
}

async function loadGraph() {
  graph.value = await api(`/api/projects/${props.id}/graph`)
}

function fetchCitationsUnasked() {
  if (tab.value !== 'graph' || !canEdit.value || citationsBusy.value) return
  if (shouldFetchUnasked('project', props.id, graph.value)) fetchCitations()
}

async function fetchCitations() {
  citationsBusy.value = true
  citationsNote.value = ''
  try {
    const job = await api(`/api/projects/${props.id}/citations/refresh`, { method: 'POST' })
    const report = await pollJob(job)
    await loadGraph()
    gapsVersion.value += 1
    citationsNote.value = `Fetched references for ${report.papers_updated} papers` +
      (report.failed ? ` (${report.failed} lookups failed)` : '')
  } catch (e) {
    citationsNote.value = e.message
  } finally {
    citationsBusy.value = false
  }
}

// ---------- creating a library to accept into ----------
const showCreateLibrary = ref(false)
const newLibraryName = ref('')
const libraryBusy = ref(false)
const libraryError = ref('')
const afterLibraryLabel = ref('Create library')
let afterLibrary = null

// Run `then` once there is a library to add accepted papers to, asking the
// user to create one first when they can't edit any.
function withLibrary(then, label = 'Create and accept') {
  if (shelves.value.length) return then()
  afterLibrary = then
  afterLibraryLabel.value = label
  newLibraryName.value = `${project.value.name} papers`
  libraryError.value = ''
  showCreateLibrary.value = true
}

async function createLibraryForInbox() {
  const name = newLibraryName.value.trim()
  if (!name) return
  libraryBusy.value = true
  libraryError.value = ''
  try {
    const created = await api('/api/libraries', { method: 'POST', body: { name } })
    shelves.value = [...shelves.value, created]
    acceptLibrary.value = created.id
    showCreateLibrary.value = false
    const then = afterLibrary
    afterLibrary = null
    if (then) await then()
  } catch (e) {
    libraryError.value = e.message
  } finally {
    libraryBusy.value = false
  }
}

// ---------- selecting suggestions ----------
const selectingInbox = ref(false)
const inboxSelected = ref([])
const inboxBusy = ref(false)

watch(visibleSuggestions, (list) => {
  const visible = new Set(list.map((s) => s.id))
  inboxSelected.value = inboxSelected.value.filter((id) => visible.has(id))
})

function stopSelectingInbox() {
  selectingInbox.value = false
  inboxSelected.value = []
}

function toggleSuggestion(id, on) {
  const chosen = new Set(inboxSelected.value)
  if (on) chosen.add(id)
  else chosen.delete(id)
  inboxSelected.value = visibleSuggestions.value.map((s) => s.id).filter((x) => chosen.has(x))
}

function bulkDecide(status) {
  const run = () => runBulkDecide(status)
  return status === 'accepted' ? withLibrary(run) : run()
}

async function runBulkDecide(status) {
  const ids = [...inboxSelected.value]
  if (!ids.length) return
  inboxBusy.value = true
  try {
    const body = { suggestion_ids: ids, status }
    if (status === 'accepted' && acceptLibrary.value != null) body.library_id = acceptLibrary.value
    const result = await api(`/api/projects/${props.id}/suggestions/bulk`, { method: 'POST', body })
    suggestions.value = suggestions.value.filter((s) => !ids.includes(s.id))
    inboxSelected.value = []
    if (status === 'accepted') {
      graph.value = null
      papers.value = await api(`/api/projects/${props.id}/papers`)
      reportBulkAccepted(result)
    } else {
      acceptNote.value = { bulk: true, text: `Dismissed ${plural(result.count, 'suggestion')}.` }
    }
  } catch (e) {
    reportError(e, status === 'accepted' ? "Couldn't accept those suggestions" : "Couldn't dismiss those suggestions")
  } finally {
    inboxBusy.value = false
  }
}

async function reportBulkAccepted(result) {
  const parts = []
  if (result.added) parts.push(`added ${plural(result.added)} to ${result.library_name}`)
  if (result.linked) parts.push(`linked ${plural(result.linked)} already in your libraries`)
  if (result.not_filed) parts.push(`${plural(result.not_filed)} had no library to go to`)
  const base = `Accepted ${plural(result.count, 'suggestion')}: ${parts.join(', ')}.`
  acceptNote.value = { bulk: true, text: base + (result.pdf_job ? ' Looking for open-access PDFs…' : '') }
  if (!result.pdf_job) return
  try {
    const report = await pollJob(result.pdf_job, 1500)
    const attached = report.results ? report.attached_count : Number(report.attached)
    const total = report.results ? report.results.length : 1
    const found = attached === 0
      ? 'No open-access PDFs found'
      : attached === total
        ? `Found ${attached === 1 ? 'its' : 'all their'} open-access PDF${attached === 1 ? '' : 's'}`
        : `Found open-access PDFs for ${attached} of ${total}`
    const missing = result.added - attached
    acceptNote.value = {
      bulk: true,
      text: `${base} ${found}.` +
        (missing ? ` Upload the missing PDF${missing === 1 ? '' : 's'} from each paper's page.` : ''),
    }
  } catch {
    // The papers are in place either way; only the PDF summary is missing.
  }
}

async function decide(suggestion, status) {
  if (status === 'accepted' && !shelves.value.length) {
    return withLibrary(() => decide(suggestion, status))
  }
  try {
    const body = { status }
    if (status === 'accepted' && acceptLibrary.value != null) body.library_id = acceptLibrary.value
    const decision = await api(`/api/projects/${props.id}/suggestions/${suggestion.id}/status`, {
      method: 'POST',
      body,
    })
    suggestions.value = suggestions.value.filter((s) => s.id !== suggestion.id)
    if (status === 'accepted') {
      graph.value = null
      papers.value = await api(`/api/projects/${props.id}/papers`)
      reportAccepted(suggestion, decision)
    }
  } catch (e) {
    reportError(e, status === 'accepted' ? "Couldn't accept the suggestion" : "Couldn't dismiss the suggestion")
  }
}

const PDF_MISSING = {
  none_found: 'no open-access copy found',
  download_failed: "the open-access copy couldn't be downloaded",
  duplicate: 'that PDF is already another paper in the library',
  gone: 'the paper was removed',
}
const uploading = ref(false)
const uploadError = ref('')

async function uploadAcceptedPdf(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  const note = acceptNote.value
  if (!file || !note?.paperId) return
  uploading.value = true
  uploadError.value = ''
  try {
    const form = new FormData()
    form.append('file', file)
    await apiForm(`/api/papers/${note.paperId}/file`, form)
    if (acceptNote.value?.paperId === note.paperId) acceptNote.value = { ...note, pdf: 'uploaded' }
  } catch (e) {
    uploadError.value = e.message
  } finally {
    uploading.value = false
  }
}

const pdfMissing = computed(() => {
  const note = acceptNote.value
  return note?.outcome === 'added' && note.pdf !== 'fetching' && !['attached', 'uploaded', 'gone'].includes(note.pdf)
})

async function reportAccepted(suggestion, decision) {
  uploadError.value = ''
  const note = {
    title: suggestion.title,
    paperId: decision.paper_id,
    library: decision.library_name,
    outcome: decision.outcome,
    pdf: decision.pdf_job ? 'fetching' : null,
  }
  acceptNote.value = note
  if (!decision.pdf_job) return
  try {
    const report = await pollJob(decision.pdf_job, 1500)
    note.pdf = report.attached ? 'attached' : report.reason || 'none_found'
  } catch {
    note.pdf = 'download_failed'
  }
  if (acceptNote.value?.paperId === note.paperId) acceptNote.value = { ...note }
}

function openGraphPaper(id) {
  if (papers.value.find((p) => p.id === id)?.openable === false) return
  router.push(`/papers/${id}`)
}

// ---------- selection & bulk actions (Papers tab) ----------
const selecting = ref(false)
const selected = ref([])
const bulkBusy = ref(false)
const bulkNote = ref('')
const plural = (n, noun = 'paper') => `${n} ${noun}${n === 1 ? '' : 's'}`

watch(papers, (list) => {
  const visible = new Set(list.map((p) => p.id))
  selected.value = selected.value.filter((id) => visible.has(id))
})

function stopSelecting() {
  selecting.value = false
  selected.value = []
}

async function bulkPapers(body, describe) {
  const ids = [...selected.value]
  if (!ids.length) return
  bulkBusy.value = true
  bulkNote.value = ''
  try {
    await api('/api/papers/bulk', { method: 'POST', body: { paper_ids: ids, ...body } })
    bulkNote.value = describe(ids.length)
    graph.value = null
    papers.value = await api(`/api/projects/${props.id}/papers`)
  } catch (e) {
    bulkNote.value = e.message
  } finally {
    bulkBusy.value = false
  }
}

function bulkStatus(event) {
  const status = event.target.value
  event.target.value = ''
  if (!status) return
  // Reading status is personal and needs access to each paper.
  const locked = papers.value.filter((p) => selected.value.includes(p.id) && p.openable === false)
  if (locked.length) {
    bulkNote.value = `${plural(locked.length)} you can't open can't be marked — deselect them first.`
    return
  }
  bulkPapers({ action: 'set_status', status }, (n) => `Marked ${plural(n)} as ${status}.`)
}

function bulkRemove() {
  bulkPapers(
    { action: 'remove_from_project', project_id: Number(props.id) },
    (n) => `Removed ${plural(n)} from this project. They're still in their libraries.`,
  )
}

async function removePaper(paper) {
  try {
    await api(`/api/projects/${props.id}/papers/${paper.id}`, { method: 'DELETE' })
    papers.value = papers.value.filter((p) => p.id !== paper.id)
    graph.value = null
  } catch (e) {
    reportError(e, "Couldn't remove the paper")
  }
}

async function loadDomain() {
  const [overview, choices] = await Promise.all([
    api(`/api/projects/${props.id}/review`),
    domainChoices.value.length ? domainChoices.value : api('/api/project-domains'),
  ])
  domainInfo.value = overview.domain
  domainChoices.value = choices
}

function openSettings() {
  settingsForm.value = {
    name: project.value.name,
    keywords: project.value.keywords,
    description_md: project.value.description_md,
    domain: domainInfo.value?.id || 'general',
    tools: [...(tools.value?.enabled || [])],
  }
  settingsError.value = ''
  showSettings.value = true
}

async function saveSettings() {
  try {
    const { domain, tools: _ticked, ...fields } = settingsForm.value
    const chosen = orderedTools.value
    project.value = await api(`/api/projects/${props.id}`, { method: 'PATCH', body: fields })
    if (domain && domain !== domainInfo.value?.id) {
      domainInfo.value = (await api(`/api/projects/${props.id}/domain`, {
        method: 'PUT', body: { domain },
      })).domain
      reviewKey.value++
    }
    if (tools.value && chosen.join() !== tools.value.enabled.join()) {
      await saveTools(chosen)
      opened.value = new Set()
      if (tab.value in TOOL_TABS && !shownTools.value.some((t) => t.id === tab.value)) setTab('papers')
    } else if (domain) {
      loadTools()
    }
    showSettings.value = false
  } catch (e) {
    settingsError.value = e.message
  }
}

// New papers land in the member's library and in this project in one step.
const newPaper = ref({ query: '', busy: false, note: '', error: '', library: null })
const addTargets = computed(() =>
  pickerLibraries.value.filter((l) => ['editor', 'owner'].includes(l.my_role)))

async function targetLibrary() {
  if (newPaper.value.library) return newPaper.value.library
  const chosen = addTargets.value[0] || await api('/api/libraries/default', { method: 'POST' })
  newPaper.value.library = chosen.id
  return chosen.id
}

async function linkNew(added) {
  for (const paper of added) {
    await api(`/api/projects/${props.id}/papers/${paper.id}`, { method: 'PUT' })
  }
  graph.value = null
  papers.value = await api(`/api/projects/${props.id}/papers`)
}

async function addNew(work) {
  newPaper.value = { ...newPaper.value, busy: true, note: '', error: '' }
  try {
    newPaper.value.note = await work(await targetLibrary())
    await searchPicker()
  } catch (e) {
    newPaper.value.error = e.message
  } finally {
    newPaper.value.busy = false
  }
}

function uploadNew(event) {
  const files = [...event.target.files]
  event.target.value = ''
  if (!files.length) return
  addNew(async (libraryId) => {
    const form = new FormData()
    for (const file of files) form.append('files', file)
    const report = await apiForm(`/api/libraries/${libraryId}/upload`, form)
    await linkNew(report.added)
    const parts = [`Added ${report.added.length} paper${report.added.length === 1 ? '' : 's'} to the project`]
    if (report.duplicates) parts.push(`${report.duplicates} already in your library (add from the list below)`)
    if (report.invalid.length) parts.push(`${report.invalid.length} not readable as PDF`)
    return parts.join(' · ')
  })
}

function fetchNew() {
  const query = newPaper.value.query.trim()
  if (query.length < 3) return
  addNew(async (libraryId) => {
    const paper = await api(`/api/libraries/${libraryId}/resolve`, {
      method: 'POST', body: { query, allow_fileless: true },
    })
    await linkNew([paper])
    newPaper.value.query = ''
    return `Added “${paper.title}” to the project`
  })
}

async function openAddPapers() {
  showAddPapers.value = true
  pickerQuery.value = ''
  newPaper.value = { query: '', busy: false, note: '', error: '', library: null }
  try {
    pickerLibraries.value = await api('/api/libraries')
  } catch (e) {
    reportError(e, "Couldn't load your libraries")
    return
  }
  await searchPicker()
}

let pickerRequest = 0

async function searchPicker() {
  const request = ++pickerRequest
  const inProject = new Set(papers.value.map((p) => p.id))
  const results = await Promise.all(
    pickerLibraries.value.map((lib) =>
      api(`/api/libraries/${lib.id}/papers${pickerQuery.value ? '?q=' + encodeURIComponent(pickerQuery.value) : ''}`)
        .then((items) => items.map((p) => ({ ...p, library_name: lib.name })))
        .catch(() => [])
    )
  )
  // Typing fast fires several searches; only the latest may fill the list.
  if (request !== pickerRequest) return
  pickerResults.value = results.flat().filter((p) => !inProject.has(p.id)).slice(0, 30)
}

async function addPaper(paper) {
  try {
    await api(`/api/projects/${props.id}/papers/${paper.id}`, { method: 'PUT' })
    pickerResults.value = pickerResults.value.filter((p) => p.id !== paper.id)
    graph.value = null
    papers.value = await api(`/api/projects/${props.id}/papers`)
  } catch (e) {
    reportError(e, "Couldn't add the paper")
  }
}

async function openBrief() {
  showBrief.value = true
  briefText.value = ''
  try {
    briefText.value = await api(`/api/projects/${props.id}/brief`, { raw: true })
  } catch (e) {
    showBrief.value = false
    reportError(e, "Couldn't load the agent brief")
  }
}

async function copyBrief() {
  try {
    await navigator.clipboard.writeText(briefText.value)
  } catch {
    reportError("Couldn't copy — the browser blocked clipboard access")
    return
  }
  briefCopied.value = true
  setTimeout(() => (briefCopied.value = false), 1400)
}

async function openCollaborators() {
  showCollaborators.value = true
  memberError.value = ''
  try {
    members.value = await api(`/api/projects/${props.id}/members`)
  } catch (e) {
    memberError.value = e.message
  }
}

async function addMember() {
  memberError.value = ''
  try {
    await api(`/api/projects/${props.id}/members`, {
      method: 'PUT',
      body: { email: newMember.value.email.trim(), role: newMember.value.role },
    })
    newMember.value = { email: '', role: 'editor' }
    members.value = await api(`/api/projects/${props.id}/members`)
    project.value = await api(`/api/projects/${props.id}`)
  } catch (e) {
    memberError.value = e.message
  }
}

async function deleteManuscript(ms) {
  if (!window.confirm(`Delete “${ms.name}” with its versions, comments and files? This can't be undone.`)) return
  try {
    await api(`/api/manuscripts/${ms.id}`, { method: 'DELETE' })
    manuscripts.value = manuscripts.value.filter((m) => m.id !== ms.id)
  } catch (e) {
    reportError(e, "Couldn't delete the manuscript")
  }
}

async function deleteProject() {
  const message = `Delete the project “${project.value.name}”? Its papers stay in your library, `
    + "and its manuscripts are kept without a project. This can't be undone."
  if (!window.confirm(message)) return
  try {
    await api(`/api/projects/${props.id}`, { method: 'DELETE' })
    router.push('/')
  } catch (e) {
    settingsError.value = e.message
  }
}

async function removeMember(member) {
  memberError.value = ''
  try {
    await api(`/api/projects/${props.id}/members/${member.user.id}`, { method: 'DELETE' })
    members.value = members.value.filter((m) => m.user.id !== member.user.id)
    project.value = await api(`/api/projects/${props.id}`)
  } catch (e) {
    memberError.value = e.message
  }
}
</script>

<template>
  <div v-if="!project && loadError" class="empty card">
    <span class="glyph">⚠️</span>Couldn't load this project: {{ loadError }}
  </div>
  <div v-if="project" class="project">
    <nav class="breadcrumb small"><router-link to="/">← Home</router-link></nav>
    <p v-if="loadError" class="error-text small">{{ loadError }}</p>
    <header class="page-head">
      <div>
        <h1 class="display page-title">{{ project.name }}</h1>
        <p class="muted small">
          <template v-if="project.keywords">Watching: {{ project.keywords }}</template>
          <span v-if="project.shared || project.my_role !== 'owner'" class="role-note">
            <template v-if="project.keywords"> · </template>shared · you are {{ project.my_role }}
          </span>
        </p>
      </div>
      <div class="actions">
        <button v-if="canEdit" class="btn" @click="openSettings">⚙ Settings</button>
        <button v-if="canOwn" class="btn" @click="openCollaborators">👥 Collaborators</button>
        <button v-if="canOwn" class="btn" @click="showShare = true">🔗 Share</button>
        <button class="btn" title="Ask a question answered from this project's papers"
          @click="showAsk = true">✦ Ask</button>
        <button class="btn" title="What an LLM agent sees when it works this project"
          @click="openBrief">Agent brief</button>
      </div>
    </header>

    <p v-if="project.description_md" class="brief muted">{{ project.description_md }}</p>

    <div class="chips tabs" role="tablist">
      <button class="chip" :class="{ active: tab === 'papers' }" @click="setTab('papers')">
        Papers <span class="count">{{ papers.length }}</span>
      </button>
      <button class="chip" :class="{ active: tab === 'inbox' }" @click="setTab('inbox')">
        Inbox <span class="count" :class="{ highlight: suggestions.length }">{{ suggestions.length }}</span>
      </button>
      <button v-for="t in shownTools" :key="t.id" class="chip" :class="{ active: tab === t.id }"
        @click="setTab(t.id)">
        {{ t.label }} <span v-if="tabCounts[t.id]" class="count">{{ tabCounts[t.id] }}</span>
      </button>
      <span v-if="canEdit && hiddenTools.length" class="tools-wrap">
        <button class="chip" :aria-expanded="toolsMenu" aria-label="Add a tool" title="Add a tool to this project"
          @click="toolsMenu = !toolsMenu">＋</button>
        <div v-if="toolsMenu" class="tools-menu card" role="menu">
          <button v-for="t in hiddenTools" :key="t.id" role="menuitem" class="tools-item" @click="addTool(t.id)">
            <strong>{{ TOOL_TABS[t.id] }}</strong>
            <span class="muted small">{{ t.hint }}</span>
          </button>
        </div>
      </span>
    </div>

    <section v-if="tab === 'papers'">
      <div v-if="canEdit" class="toolbar-line">
        <button class="btn" @click="openAddPapers">+ Add papers</button>
        <button
          v-if="papers.length" class="btn"
          @click="downloadText(`/api/projects/${id}/export.bib`, `${project.name}.bib`)"
        >↓ BibTeX</button>
        <button v-if="papers.length && !selecting" class="btn" @click="selecting = true">☑ Select</button>
      </div>
      <ReadingOrder v-if="papers.length" :key="`${gapsVersion}:${papers.length}`" :project-id="id" @changed="load()" />
      <PaperList
        v-if="papers.length" v-model:selected="selected" :papers="papers"
        :removable="canEdit" :selecting="selecting" @remove="removePaper"
      />
      <BulkBar
        v-if="selecting && papers.length" :count="selected.length" :total="papers.length"
        :busy="bulkBusy" noun="paper"
        @select-all="selected = papers.map((p) => p.id)" @clear="selected = []" @done="stopSelecting"
      >
        <select aria-label="Mark selected as" @change="bulkStatus">
          <option value="">Mark as…</option>
          <option value="unread">Unread</option>
          <option value="reading">Reading</option>
          <option value="read">Read</option>
        </select>
        <button type="button" class="btn" @click="bulkRemove">Remove from project</button>
      </BulkBar>
      <p v-if="bulkNote" class="small muted" role="status">{{ bulkNote }}</p>
      <div v-else class="empty card">
        <span class="glyph">🗂️</span>
        No papers yet — add some with “Add papers”, or accept inbox suggestions.
      </div>
    </section>

    <section v-else-if="tab === 'graph'">
      <div class="toolbar-line">
        <button v-if="canEdit" class="btn" :disabled="citationsBusy" @click="fetchCitations">
          {{ citationsBusy ? 'Fetching…' : '⇣ Fetch citations' }}
        </button>
        <span v-if="citationsNote" class="muted small">{{ citationsNote }}</span>
      </div>
      <template v-if="graph">
        <CitationGraph
          v-if="graph.nodes.length"
          :nodes="graph.nodes" :edges="graph.edges"
          :busy="citationsBusy ? 'Fetching citations…' : ''"
          @select="openGraphPaper"
        />
        <div v-if="graph.nodes.length && !graph.edges.length && !citationsBusy" class="empty card graph-hint">
          No citation links yet between this project's papers. “Fetch citations”
          pulls reference lists from Semantic Scholar for papers with a DOI or
          arXiv id.
        </div>
        <div v-else-if="!graph.nodes.length" class="empty card">
          <span class="glyph">⌬</span>Add papers to the project to see how they relate.
        </div>
      </template>
      <CitationGaps :key="gapsVersion" :project-id="id" :paper-count="papers.length" />
    </section>

    <section v-else-if="tab === 'write'">
      <div class="toolbar-line">
        <p class="muted small">
          Drafts for this project — rich text or LaTeX. The editor cites
          straight from your libraries, and the reference list is generated
          for you on export.
        </p>
        <button v-if="canEdit" class="btn btn-primary" @click="openNewManuscript">+ New manuscript</button>
      </div>
      <ul v-if="manuscripts.length" class="ms-list">
        <li v-for="ms in manuscripts" :key="ms.id">
          <button
            v-if="canOwn" class="btn btn-ghost btn-icon ms-delete" title="Delete manuscript"
            :aria-label="`Delete ${ms.name}`" @click="deleteManuscript(ms)">✕</button>
          <router-link :to="`/manuscripts/${ms.id}`" class="card ms-row">
            <span class="display">{{ ms.name }}</span>
            <span class="ms-side">
              <span class="badge">{{ ms.mode === 'rich' ? 'Rich text' : 'LaTeX' }}</span>
              <span v-if="ms.has_pdf" class="badge read">PDF ✓</span>
              <span class="muted small">updated {{ new Date(ms.updated_at + 'Z').toLocaleDateString() }}</span>
            </span>
          </router-link>
        </li>
      </ul>
      <div v-else class="empty card">
        <span class="glyph">✍️</span>
        Write the paper where its sources live — drafts created here stay
        attached to this project.
      </div>
    </section>

    <section v-else-if="tab === 'review'">
      <ReviewPanel :key="reviewKey" :project-id="id" />
    </section>

    <section v-else-if="tab === 'matrix'">
      <LiteratureMatrix :project-id="id" :can-edit="canEdit" :domain-label="domainInfo?.label || ''" />
    </section>

    <section v-else-if="tab === 'notebook'">
      <div class="toolbar-line">
        <router-link v-if="canEdit" class="btn" :to="`/notebook?new=1&project=${id}`">+ New entry</router-link>
        <router-link class="btn btn-ghost" :to="`/notebook?project=${id}`">Open in notebook</router-link>
      </div>
      <NotebookCards v-if="notebookEntries?.length" :entries="notebookEntries" />
      <div v-else-if="notebookEntries" class="empty card">
        <span class="glyph">📓</span>
        No entries yet. A shared notebook keeps the project's reading notes,
        experiments and meeting notes in one dated log every member can read.
      </div>
    </section>

    <section v-else-if="tab === 'meta'">
      <MetaAnalysis :project-id="id" :can-edit="canEdit" @count="setCount('meta', $event)" />
    </section>

    <section v-else-if="tab === 'rob'">
      <RiskOfBias :project-id="id" :can-edit="canEdit" @count="setCount('rob', $event)" />
    </section>

    <section v-else-if="tab === 'claims'">
      <ClaimLedger :project-id="id" :can-edit="canEdit" @count="claimCount = $event" />
    </section>

    <section v-else>
      <div class="toolbar-line inbox-toolbar">
        <input v-model="inboxFilter" type="search" placeholder="Filter suggestions…" class="inbox-search" />
        <div class="chips" v-if="sources.length > 1">
          <button class="chip" :class="{ active: sourceFilter === '' }" @click="sourceFilter = ''">All sources</button>
          <button
            v-for="s in sources" :key="s" class="chip"
            :class="{ active: sourceFilter === s }" @click="sourceFilter = s"
          >{{ s }}</button>
        </div>
        <button v-if="canEdit" class="btn" :disabled="refreshing" @click="refresh">
          {{ refreshing ? 'Checking…' : '⟳ Check for new papers' }}
        </button>
        <button
          v-if="canEdit && visibleSuggestions.length && !selectingInbox" class="btn"
          @click="selectingInbox = true"
        >☑ Select</button>
      </div>

      <div v-if="canEdit && suggestions.length" class="accept-target small">
        <template v-if="shelves.length > 1">
          <label for="accept-library">Accepted papers go to</label>
          <select id="accept-library" v-model="acceptLibrary">
            <option v-for="l in shelves" :key="l.id" :value="l.id">{{ l.name }}</option>
          </select>
        </template>
        <template v-else>
          <span class="muted">You don't have a library to add accepted papers to yet.</span>
          <button type="button" class="btn small-upload" @click="withLibrary(() => {}, 'Create library')">Create a library</button>
        </template>
      </div>
      <p v-if="acceptNote" class="accept-note small" role="status">
        <template v-if="acceptNote.bulk">{{ acceptNote.text }}</template>
        <template v-else-if="acceptNote.outcome === 'linked'">
          “{{ acceptNote.title }}” was already in {{ acceptNote.library }} — linked to this project.
        </template>
        <template v-else-if="acceptNote.outcome === 'added'">
          Added “{{ acceptNote.title }}” to {{ acceptNote.library }}<template
            v-if="acceptNote.pdf === 'fetching'"> — looking for an open-access PDF…</template><template
            v-else-if="acceptNote.pdf === 'attached'"> with its open-access PDF.</template><template
            v-else-if="acceptNote.pdf === 'uploaded'"> with your PDF.</template><template
            v-else-if="acceptNote.pdf"> without a PDF ({{ PDF_MISSING[acceptNote.pdf] || PDF_MISSING.none_found }}).</template><template
            v-else> without a PDF.</template>
        </template>
        <template v-else>
          Accepted “{{ acceptNote.title }}”, but it isn't in any of your libraries, so it wasn't added anywhere.
        </template>
        <label v-if="pdfMissing" class="btn small-upload" :class="{ disabled: uploading }">
          {{ uploading ? 'Uploading…' : 'Upload PDF' }}
          <input type="file" accept="application/pdf,.pdf" class="file-hidden"
                 :disabled="uploading" @change="uploadAcceptedPdf" />
        </label>
        <router-link v-if="acceptNote.paperId" :to="`/papers/${acceptNote.paperId}`">Open paper</router-link>
        <span v-if="uploadError" class="error-text">{{ uploadError }}</span>
        <button class="btn btn-ghost btn-icon" aria-label="Dismiss" @click="acceptNote = null">✕</button>
      </p>

      <ul v-if="visibleSuggestions.length" class="suggestion-list">
        <li
          v-for="s in visibleSuggestions" :key="s.id" class="card suggestion"
          :class="{ chosen: selectingInbox && inboxSelected.includes(s.id) }"
        >
          <input
            v-if="selectingInbox" type="checkbox" class="suggestion-check"
            :checked="inboxSelected.includes(s.id)" :aria-label="`Select ${s.title}`"
            @change="toggleSuggestion(s.id, $event.target.checked)"
          />
          <div class="suggestion-body">
            <span class="display suggestion-title">{{ s.title }} <span v-if="s.retracted" class="badge retracted" title="Marked as retracted: verify before citing">Retracted</span></span>
            <span class="muted small">
              {{ s.authors.slice(0, 4).join(', ') }}<template v-if="s.authors.length > 4"> et al.</template>
              <template v-if="s.venue"> · {{ s.venue }}</template>
              <template v-if="s.year"> · {{ s.year }}</template>
            </span>
            <p v-if="s.reason" class="reason small">“{{ s.reason }}”</p>
            <p v-else-if="s.abstract" class="reason small abstract-preview">{{ s.abstract }}</p>
            <span class="suggestion-links small">
              <span class="badge">{{ s.source }}</span>
              <a v-if="s.url" :href="s.url" target="_blank" rel="noopener">open ↗</a>
              <a v-else-if="s.doi" :href="`https://doi.org/${s.doi}`" target="_blank" rel="noopener">doi ↗</a>
            </span>
          </div>
          <div v-if="canEdit && !selectingInbox" class="suggestion-actions">
            <button class="btn btn-primary" @click="decide(s, 'accepted')">Accept</button>
            <button class="btn btn-ghost" @click="decide(s, 'dismissed')">Dismiss</button>
          </div>
        </li>
      </ul>
      <BulkBar
        v-if="selectingInbox && visibleSuggestions.length"
        :count="inboxSelected.length" :total="visibleSuggestions.length" :busy="inboxBusy"
        noun="suggestion"
        @select-all="inboxSelected = visibleSuggestions.map((s) => s.id)"
        @clear="inboxSelected = []" @done="stopSelectingInbox"
      >
        <button type="button" class="btn btn-primary" @click="bulkDecide('accepted')">Accept</button>
        <button type="button" class="btn" @click="bulkDecide('dismissed')">Dismiss</button>
      </BulkBar>
      <div v-if="!visibleSuggestions.length" class="empty card">
        <span class="glyph">📭</span>
        <template v-if="suggestions.length">Nothing matches this filter.</template>
        <template v-else-if="project.keywords">Inbox is clear. New arXiv matches for your keywords land here.</template>
        <template v-else>Set keywords in “Settings” to start watching arXiv, or let an agent post suggestions.</template>
      </div>

      <div class="card feeds-box">
        <h3 class="feeds-title">Feeds</h3>
        <p class="muted small">
          Subscribe this inbox to RSS/Atom feeds — journal alerts, conference
          pages, lab blogs. New entries arrive alongside keyword matches.
        </p>
        <ul v-if="feeds.length" class="feed-list">
          <li v-for="f in feeds" :key="f.id">
            <span class="feed-info">
              <span>{{ f.title || 'Untitled feed' }}</span>
              <span class="muted small mono feed-url">{{ f.url }}</span>
            </span>
            <button v-if="canEdit" class="btn btn-ghost btn-icon" :aria-label="`Remove feed ${f.title || f.url}`"
              @click="removeFeed(f)">✕</button>
          </li>
        </ul>
        <form v-if="canEdit" class="feed-form" @submit.prevent="addFeed">
          <input v-model="newFeedUrl" type="url" required placeholder="https://journal.example/rss" class="mono" />
          <button class="btn" :disabled="feedBusy">{{ feedBusy ? 'Adding…' : 'Subscribe' }}</button>
        </form>
        <p v-if="feedError" class="error-text small">{{ feedError }}</p>
      </div>
    </section>

    <Modal v-if="showCollaborators" title="Project collaborators" @close="showCollaborators = false">
      <p class="muted small share-intro">
        Collaborators share this project's papers, inbox, and manuscripts.
        Editors can add papers, triage the inbox, and co-write; viewers follow along.
      </p>
      <ul class="member-list">
        <li v-for="m in members" :key="m.user.id">
          <span class="member-cell">
            {{ m.user.name }}
            <span class="muted small">{{ m.user.email }}</span>
          </span>
          <span class="member-tail">
            <span class="badge">{{ m.role }}</span>
            <button v-if="m.role !== 'owner'" class="btn btn-ghost btn-icon"
              :aria-label="`Remove ${m.user.name}`" @click="removeMember(m)">✕</button>
          </span>
        </li>
      </ul>
      <form class="share-form" @submit.prevent="addMember">
        <PersonPicker v-model="newMember.email" :exclude="members.map((m) => m.user.email)" />
        <select v-model="newMember.role" aria-label="Role">
          <option value="viewer">Viewer</option>
          <option value="editor">Editor</option>
          <option value="owner">Owner</option>
        </select>
        <button class="btn btn-primary">Add</button>
      </form>
      <p v-if="memberError" class="error-text small">{{ memberError }}</p>
    </Modal>

    <Modal v-if="showCreateLibrary" title="Create a library" @close="showCreateLibrary = false">
      <form class="create-library" @submit.prevent="createLibraryForInbox()">
        <p class="muted small">
          Accepted papers need a library to live in. This creates one managed by the
          server; you can upload PDFs to it, invite people, and rename it later.
        </p>
        <label for="new-library-name">Name</label>
        <input id="new-library-name" v-model="newLibraryName" required maxlength="255" />
        <p v-if="libraryError" class="error-text small">{{ libraryError }}</p>
        <div class="create-library-actions">
          <button type="button" class="btn btn-ghost" @click="showCreateLibrary = false">Cancel</button>
          <button class="btn btn-primary" :disabled="libraryBusy">
            {{ libraryBusy ? 'Creating…' : afterLibraryLabel }}
          </button>
        </div>
      </form>
    </Modal>

    <Modal v-if="showShare" title="Public share links" @close="showShare = false">
      <SharePanel
        scope="project" :target-id="id"
        :targets="[{ scope: 'project', id: Number(id), label: project.name }]"
      />
    </Modal>

    <Modal v-if="showBrief" title="Agent brief" @close="showBrief = false">
      <p class="muted small brief-intro">
        What an agent receives for this project. Connect one under <router-link to="/settings/agents">Settings → Connect an agent</router-link>.
      </p>
      <div class="brief-actions">
        <button class="btn" @click="copyBrief">{{ briefCopied ? 'Copied ✓' : 'Copy Markdown' }}</button>
      </div>
      <pre class="brief-preview mono">{{ briefText || 'Loading…' }}</pre>
    </Modal>

    <Modal v-if="showAsk" title="Ask this project" @close="showAsk = false">
      <p class="muted small">Answered from the passages of this project's papers most relevant to your question, with citations.</p>
      <AskPanel
        :url="`/api/projects/${id}/ask`" scope-label="this project's papers"
        placeholder="Which studies report effects in older adults?"
      />
    </Modal>

    <Modal v-if="showSettings" title="Project settings" @close="showSettings = false">
      <form class="modal-form" @submit.prevent="saveSettings()">
        <div>
          <label for="p-name">Name</label>
          <input id="p-name" v-model="settingsForm.name" required />
        </div>
        <div>
          <label for="p-keywords">Keywords</label>
          <input id="p-keywords" v-model="settingsForm.keywords" placeholder="sparse attention, linear transformers" />
          <p class="muted small hint">Comma-separated. The inbox searches for these when you open the project.</p>
        </div>
        <div>
          <label for="p-domain">Field</label>
          <select id="p-domain" v-model="settingsForm.domain">
            <option v-for="d in domainChoices" :key="d.id" :value="d.id">{{ d.label }}</option>
          </select>
          <p class="muted small hint">
            Sets defaults only: which sources fill the inbox
            ({{ domainChoices.find((d) => d.id === settingsForm.domain)?.sources.join(', ') }}),
            suggested matrix columns and screening reasons.
          </p>
        </div>
        <div>
          <label for="p-brief">Brief</label>
          <textarea id="p-brief" v-model="settingsForm.description_md" rows="5"
            placeholder="Research intent, scope, what counts as relevant. Agents read this." />
          <p class="muted small hint">Shared with agents via the brief endpoint, along with papers and your notes.</p>
        </div>
        <fieldset v-if="tools" class="tool-choice">
          <legend>Tools</legend>
          <p class="muted small hint">
            Papers and the inbox are always shown. Start from a set, then tick what this project needs;
            the rest stays one click away under ＋.
          </p>
          <div class="tool-templates">
            <button
              v-for="t in tools.templates" :key="t.id" type="button" class="chip" :title="t.hint"
              :class="{ active: t.tools.join() === orderedTools.join() }" @click="settingsForm.tools = [...t.tools]"
            >{{ t.label }}</button>
          </div>
          <label v-for="t in tools.tools" :key="t.id" class="tool-row">
            <input v-model="settingsForm.tools" type="checkbox" :value="t.id" />
            <span>
              <strong>{{ TOOL_TABS[t.id] }}</strong>
              <span v-if="tools.in_use.includes(t.id)" class="badge">in use</span>
              <span class="muted small tool-hint">{{ t.hint }}</span>
            </span>
          </label>
          <p v-if="tools.in_use.length" class="muted small hint">
            A tool marked “in use” holds something in this project and keeps its tab either way.
          </p>
        </fieldset>
        <p v-if="settingsError" class="error-text">{{ settingsError }}</p>
        <div class="settings-actions">
          <button class="btn btn-primary">Save</button>
          <button v-if="canOwn" type="button" class="btn btn-danger" @click="deleteProject()">
            Delete project
          </button>
        </div>
      </form>
    </Modal>

    <Modal v-if="showAddPapers" title="Add papers" @close="showAddPapers = false">
      <div class="add-new">
        <form class="add-fetch" @submit.prevent="fetchNew()">
          <input v-model="newPaper.query" placeholder="DOI, arXiv id or link" aria-label="DOI, arXiv id or link" />
          <button class="btn btn-primary" :disabled="newPaper.busy || newPaper.query.trim().length < 3">
            {{ newPaper.busy ? 'Adding…' : 'Add' }}
          </button>
        </form>
        <label class="btn add-upload" :class="{ disabled: newPaper.busy }">
          ⤒ Upload PDFs
          <input type="file" accept="application/pdf,.pdf" multiple class="hidden-input"
            :disabled="newPaper.busy" @change="uploadNew" />
        </label>
        <select v-if="addTargets.length > 1" v-model="newPaper.library" aria-label="Library the new papers go to">
          <option :value="null">Into: {{ addTargets[0].name }}</option>
          <option v-for="l in addTargets.slice(1)" :key="l.id" :value="l.id">Into: {{ l.name }}</option>
        </select>
        <p v-if="newPaper.note" class="muted small" role="status">{{ newPaper.note }}</p>
        <p v-if="newPaper.error" class="error-text small" role="alert">{{ newPaper.error }}</p>
      </div>
      <h3 class="add-existing">Already in your library</h3>
      <input
        v-model="pickerQuery" type="search" placeholder="Search the papers you already have…"
        class="picker-search" @input="searchPicker"
      />
      <ul v-if="pickerResults.length" class="picker-list">
        <li v-for="p in pickerResults" :key="p.id">
          <span class="picker-info">
            <span class="picker-title">{{ p.title }}</span>
            <span class="muted small">{{ p.library_name }}<template v-if="p.year"> · {{ p.year }}</template></span>
          </span>
          <button class="btn" @click="addPaper(p)">Add</button>
        </li>
      </ul>
      <p v-else class="muted small picker-empty">No matching papers in your libraries.</p>
    </Modal>
    <Modal v-if="showNewManuscript" title="New manuscript" @close="showNewManuscript = false">
      <form class="modal-form" @submit.prevent="createManuscript()">
        <div>
          <label for="pms-name">Name</label>
          <input id="pms-name" v-model="newManuscript.name" required />
        </div>
        <fieldset class="mode-choice">
          <legend>How do you want to write?</legend>
          <label class="mode-option" :class="{ 'mode-active': newManuscript.mode === 'rich' }">
            <input v-model="newManuscript.mode" type="radio" value="rich" />
            <span>
              <strong>Rich text</strong>
              <span class="muted small">Prose with a formatting toolbar and live preview.
                Export to PDF or Word.</span>
            </span>
          </label>
          <label class="mode-option" :class="{ 'mode-active': newManuscript.mode === 'latex' }">
            <input v-model="newManuscript.mode" type="radio" value="latex" />
            <span>
              <strong>LaTeX</strong>
              <span class="muted small">Full typesetting control, compiled on the server —
                for journals that want .tex.</span>
            </span>
          </label>
        </fieldset>
        <p v-if="manuscriptError" class="error-text">{{ manuscriptError }}</p>
        <button class="btn btn-primary" :disabled="manuscriptBusy">Create manuscript</button>
      </form>
    </Modal>

  </div>
</template>

<style scoped>
.breadcrumb { margin-bottom: 14px; }
.page-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
}
.page-title { font-size: clamp(22px, 4vw, 28px); }
.actions { display: flex; flex-wrap: wrap; gap: 8px; }
.brief { margin-top: 10px; max-width: 680px; white-space: pre-line; }

.tabs { margin: 18px 0 16px; }
.add-new { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 14px; }
.add-fetch { display: flex; gap: 8px; flex: 1 1 260px; }
.add-fetch input { flex: 1; min-width: 0; }
.add-upload { cursor: pointer; }
.add-upload.disabled { opacity: 0.5; pointer-events: none; }
.add-new select { width: auto; }
.add-new p { flex-basis: 100%; margin: 0; }
.add-existing { font-size: 12px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-2); margin: 0 0 8px; }
.hidden-input { display: none; }
.tool-choice { border: 0; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 8px; }
.tool-choice legend { font-weight: 600; padding: 0; margin-bottom: 2px; }
.tool-templates { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 4px; }
.tool-row { display: flex; align-items: flex-start; gap: 10px; font-weight: 400; }
.tool-row input { width: auto; min-height: 0; margin-top: 4px; flex: none; }
.tool-row .badge { margin-left: 6px; }
.tool-hint { display: block; }
.tools-wrap { position: relative; }
.tools-menu {
  position: absolute; top: calc(100% + 6px); left: 0; z-index: 30; width: min(300px, 86vw);
  padding: 6px; display: flex; flex-direction: column; box-shadow: var(--shadow-lg);
}
.tools-item {
  display: flex; flex-direction: column; align-items: flex-start; gap: 2px; text-align: left;
  border: 0; background: transparent; padding: 8px 10px; border-radius: var(--radius-sm); cursor: pointer; color: var(--text);
}
.tools-item:hover { background: var(--surface-2); }
.count {
  background: var(--surface-2);
  border-radius: 999px;
  padding: 0 7px;
  font-size: 12px;
}
.chip.active .count { background: transparent; }
.chip .count.highlight { background: var(--accent); color: var(--on-accent); }


.toolbar-line { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 14px; }
.inbox-search { max-width: 280px; }

.ms-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.ms-list li { display: flex; align-items: center; gap: 6px; }
.ms-list .ms-row { flex: 1; min-width: 0; order: -1; }
.settings-actions { display: flex; justify-content: space-between; gap: 10px; }
.ms-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 13px 16px;
  color: var(--text);
}
.ms-row:hover { text-decoration: none; border-color: var(--border-strong); }
.ms-side { display: flex; align-items: center; gap: 10px; flex: none; }

.role-note { color: var(--text-2); }
.share-intro { margin-bottom: 12px; line-height: 1.6; }
.member-list { list-style: none; padding: 0; margin: 0 0 14px; display: flex; flex-direction: column; gap: 10px; }
.member-list li { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
.member-cell { display: flex; flex-direction: column; min-width: 0; }
.member-tail { display: flex; align-items: center; gap: 8px; flex: none; }
.share-form { display: flex; gap: 8px; border-top: 1px solid var(--border); padding-top: 14px; }
.share-form input { flex: 1; }
.share-form select { width: 110px; flex: none; }
.brief-intro { margin-bottom: 12px; line-height: 1.6; }
.brief-actions { margin-bottom: 10px; }
.brief-preview {
  background: var(--surface-2);
  border-radius: var(--radius-sm);
  padding: 12px 14px;
  max-height: 50vh;
  overflow: auto;
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
}

.feeds-box { margin-top: 16px; padding: 16px; display: flex; flex-direction: column; gap: 10px; }
.feeds-title { font-size: 13px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-2); }
.feed-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.feed-list li { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.feed-info { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.feed-url { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.feed-form { display: flex; gap: 8px; }
.feed-form input { flex: 1; }

.file-hidden { position: absolute; width: 1px; height: 1px; opacity: 0; overflow: hidden; }
.small-upload { position: relative; padding: 4px 10px; font-size: 13px; cursor: pointer; }
.small-upload.disabled { opacity: 0.6; pointer-events: none; }
.create-library { display: flex; flex-direction: column; gap: 8px; }
.create-library-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 6px; }
.accept-target { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin: 0 0 10px; }
.accept-target select { width: auto; }
.accept-note {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin: 0 0 12px;
  padding: 8px 6px 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
}
.suggestion-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.suggestion {
  display: flex;
  gap: 14px;
  padding: 16px;
  justify-content: space-between;
  align-items: flex-start;
}
.suggestion.chosen { border-color: var(--accent); }
.suggestion-check { margin-top: 4px; width: 18px; height: 18px; flex: none; accent-color: var(--accent); }
.suggestion-body { flex: 1; display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.suggestion-title { font-size: 16px; }
.reason { color: var(--text-2); font-style: italic; }
.abstract-preview {
  font-style: normal;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.suggestion-links { display: flex; gap: 10px; align-items: center; }
.suggestion-actions { display: flex; flex-direction: column; gap: 8px; flex: none; }
@media (max-width: 560px) {
  .suggestion { flex-direction: column; }
  .suggestion-actions { flex-direction: row; width: 100%; }
  .suggestion-actions .btn { flex: 1; }
}

.graph-hint { margin-top: 12px; padding: 20px; }

.modal-form { display: flex; flex-direction: column; gap: 14px; }
.hint { margin-top: 4px; }

.picker-search { margin: 6px 0 14px; }
.picker-list {
  list-style: none;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 50dvh;
  overflow-y: auto;
}
.picker-list li { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
.picker-info { display: flex; flex-direction: column; min-width: 0; }
.picker-title { font-weight: 550; }
.picker-empty { padding: 12px 0; }
</style>

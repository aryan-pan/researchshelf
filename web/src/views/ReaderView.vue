<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as pdfjs from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import 'pdfjs-dist/web/pdf_viewer.css'
import { api, apiForm, authorizedUrl, currentUser, pollJob, reportError, token } from '../api.js'
import { useRoute, useRouter } from 'vue-router'
import AddToClaim from '../components/AddToClaim.vue'
import AreaImage from '../components/AreaImage.vue'
import CiteFacts from '../components/CiteFacts.vue'
import ExplainCard from '../components/ExplainCard.vue'
import SplitHandle from '../components/SplitHandle.vue'
import { storedSplit } from '../splits.js'
import TextView from '../components/TextView.vue'
import TranscribeCard from '../components/TranscribeCard.vue'
import { prefs } from '../prefs.js'

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl

const props = defineProps({ id: String })
const route = useRoute()
const router = useRouter()
// Inside the side-by-side view each paper is a pane: no way back from it.
const pane = route.query.pane === '1'

const COLORS = ['yellow', 'green', 'blue', 'pink']
const highlightColor = computed(() =>
  COLORS.includes(prefs.value.reader_highlight_color) ? prefs.value.reader_highlight_color : 'yellow'
)
const colorChoices = computed(() => [
  highlightColor.value,
  ...COLORS.filter((c) => c !== highlightColor.value),
])

const paper = ref(null)
const pageCount = ref(0)
const currentPage = ref(1)
const zoom = ref(1)
const status = ref('')
const error = ref('')
const scroller = ref(null)

const audioInfo = ref(null)
const listenOpen = ref(false)
const listenNote = ref('')
const audioEl = ref(null)
let normTranscript = ''
let audioPosSaved = 0

const audioSrc = computed(() =>
  audioInfo.value
    ? `/api/papers/${props.id}/audio/file?token=${encodeURIComponent(token.value)}`
    : ''
)

const annotations = ref([])
const panelOpen = ref(false)
const panelWidth = storedSplit('rs_reader_panel_width', 320, 240, 640)
const areaMode = ref(false)
let areaDrag = null
const activeId = ref(null)
const replyText = ref({})
const popover = ref(null) // {x, y, page, rects, quote, mode, text}
// “Explain this”: offered only when an AI model is available to this reader.
const aiReady = ref(false)
const explaining = ref(null) // {quote | image, page, x, y, key}
const transcribing = ref(null) // {image, target, x, y}
const textMode = ref(false)

// In-text citations: the paper's parsed bibliography and the open popover.
const bib = ref(null) // {style, maxNumber, surnames}
const citePop = ref(null) // {x, y, above, marker, loading, targets, error}
const libraries = ref(null)
const addTo = ref('')
const adding = ref({}) // target key -> 'adding' | error message

let pdf = null
let observer = null
let baseAspect = 1.4
let basePageWidth = 612
const rendered = new Map()
let saveTimer = null
let syncTimer = null
let lastSavedPage = 0
let readingStatus = 'reading'
let alive = true
// Bumped on every local change, so a sync that started earlier can't undo it.
let annotationsVersion = 0

const visibleAnnotations = computed(() =>
  prefs.value.reader_show_others_highlights
    ? annotations.value
    : annotations.value.filter((a) => a.user?.id === currentUser.value?.id)
)
const sortedAnnotations = computed(() =>
  [...visibleAnnotations.value].sort((a, b) => a.page - b.page || a.id - b.id)
)

onMounted(async () => {
  api('/api/me/ai').then((s) => (aiReady.value = s.ready)).catch(() => {})
  try {
    paper.value = await api(`/api/papers/${props.id}`)
    const [state, anns] = await Promise.all([
      api(`/api/papers/${props.id}/reading-state`),
      api(`/api/papers/${props.id}/annotations`),
    ])
    annotations.value = anns
    // A deep link (?page=N&hl=ID, e.g. from a claim's evidence) wins over
    // the saved reading position.
    const savedPage = prefs.value.reader_reopen_last_page ? state?.page : null
    await resolvePassage()
    const startPage = passage.value?.page || Number(route.query.page) || savedPage || 1
    if (route.query.hl) {
      activeId.value = Number(route.query.hl)
      panelOpen.value = window.innerWidth > 760
    }
    readingStatus = state?.status === 'read' ? 'read' : 'reading'
    if (readingStatus === 'read') status.value = 'read'

    const { url, headers } = authorizedUrl(`/api/papers/${props.id}/file`)
    const doc = await pdfjs.getDocument({ url, httpHeaders: headers }).promise
    if (!alive) {
      doc.destroy()
      return
    }
    pdf = doc
    pageCount.value = pdf.numPages

    const first = await pdf.getPage(1)
    const viewport = first.getViewport({ scale: 1 })
    baseAspect = viewport.height / viewport.width
    basePageWidth = viewport.width

    if (!alive) return
    await buildPlaceholders()
    if (startPage > 1 && startPage <= pdf.numPages) {
      document.getElementById(`page-${startPage}`)?.scrollIntoView()
      currentPage.value = startPage
      lastSavedPage = startPage
    }
    document.addEventListener('pointerup', onPointerUp)
    syncTimer = setInterval(syncAnnotations, 5000)
    loadNarration()
    if (prefs.value.reader_citation_markers) loadBibliography()
  } catch (e) {
    error.value = e.message || 'Could not load PDF'
  }
})

/* ---------- show me where: a passage from a link ---------- */

// ?anchor=ID (a kept quote) or ?quote=…[&page=N] (found on the server).
const passage = ref(null) // {page, quote}
const passageNote = ref('')

async function resolvePassage() {
  try {
    if (route.query.anchor) {
      const anchor = await api(`/api/anchors/${Number(route.query.anchor)}`)
      if (anchor.paper_id === Number(props.id) && anchor.page) passage.value = anchor
    } else if (route.query.quote) {
      const params = new URLSearchParams({ quote: String(route.query.quote) })
      if (route.query.page) params.set('page', String(route.query.page))
      passage.value = await api(`/api/papers/${props.id}/locate?${params}`)
    }
  } catch {
    passageNote.value = "Couldn't find that passage in this paper's text."
  }
}

const keyOf = (text) => {
  const chars = []
  const where = []
  for (let i = 0; i < text.length; i++) {
    for (const c of text[i].normalize('NFKC').toLowerCase()) {
      if (/[\p{L}\p{N}]/u.test(c)) { chars.push(c); where.push(i) }
    }
  }
  return { key: chars.join(''), where }
}

// Mark the text-layer spans that hold the passage. Text layers split words
// differently from the server's extraction, so the match is on letters and
// digits only, falling back to the passage's first and last words.
function markPassage(layer, quote) {
  const nodes = []
  const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT)
  let text = ''
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    nodes.push({ node, start: text.length })
    text += node.textContent
  }
  const hay = keyOf(text)
  const needle = keyOf(quote).key
  if (needle.length < 8) return false
  let from = hay.key.indexOf(needle)
  let to = from + needle.length - 1
  if (from < 0) {
    const probe = Math.min(30, Math.floor(needle.length / 3))
    from = hay.key.indexOf(needle.slice(0, probe))
    const tail = hay.key.indexOf(needle.slice(-probe), Math.max(0, from))
    if (from < 0 || tail < 0 || tail - from > needle.length * 1.5) return false
    to = tail + probe - 1
  }
  const lo = hay.where[from]
  const hi = hay.where[to] + 1
  let first = null
  for (const { node, start } of nodes) {
    const end = start + node.textContent.length
    if (end <= lo || start >= hi) continue
    // Wrap exactly the passage's characters within this text node.
    const range = document.createRange()
    range.setStart(node, Math.max(0, lo - start))
    range.setEnd(node, Math.min(node.textContent.length, hi - start))
    const mark = document.createElement('span')
    mark.className = 'passage-hit'
    try {
      range.surroundContents(mark)
    } catch {
      continue
    }
    first ||= mark
  }
  first?.scrollIntoView({ block: 'center' })
  return Boolean(first)
}

function showPassage(pageNum, layer) {
  if (!passage.value || passage.value.page !== pageNum || passage.value.shown) return
  passage.value.shown = markPassage(layer, passage.value.quote)
  if (!passage.value.shown) passageNote.value = 'The passage is on this page; the PDF\'s text layer didn\'t match it exactly.'
}

async function copyPassageLink() {
  const draft = popover.value
  popover.value = null
  window.getSelection()?.removeAllRanges()
  let link = ''
  try {
    const anchor = await api(`/api/papers/${props.id}/anchors`, {
      method: 'POST', body: { quote: draft.quote, page: draft.page },
    })
    link = `${location.origin}/papers/${props.id}/read?anchor=${anchor.id}`
    await navigator.clipboard.writeText(link)
    passageNote.value = 'Link to this passage copied.'
  } catch (e) {
    // Without clipboard access (plain-HTTP servers), show the link to copy.
    passageNote.value = link ? `Link to this passage: ${link}`
      : e.status === 404 ? "This selection isn't in the paper's extracted text, so it can't be linked."
        : (e.message || "Couldn't make the link.")
  }
  setTimeout(() => (passageNote.value = ''), link && !passageNote.value.endsWith('copied.') ? 15000 : 3500)
}

/* ---------- listen: narration follows the text ---------- */

const normalize = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, '')

async function loadNarration() {
  try {
    audioInfo.value = await api(`/api/papers/${props.id}/audio`)
    if (audioInfo.value) {
      normTranscript = normalize(await api(`/api/papers/${props.id}/audio/transcript`, { raw: true }))
    }
  } catch {
    normTranscript = '' // narration without a transcript: playback only
  }
}

async function jumpToText(rawText) {
  const el = audioEl.value
  if (!el || !normTranscript) return false
  const query = normalize(rawText)
  let index = -1
  // Long quotes can straddle transcript cleanup differences; back off.
  for (const length of [80, 40, 20, 12]) {
    index = normTranscript.indexOf(query.slice(0, length))
    if (index >= 0) break
  }
  if (index < 0 || query.length < 8) {
    listenNote.value = "Couldn't find this passage in the narration."
    setTimeout(() => (listenNote.value = ''), 2500)
    return false
  }
  if (!el.duration) {
    await new Promise((resolve) =>
      el.addEventListener('loadedmetadata', resolve, { once: true })
    )
  }
  el.currentTime = (index / normTranscript.length) * el.duration
  el.play()
  return true
}

async function listenFromSelection() {
  const quote = popover.value?.quote || ''
  popover.value = null
  window.getSelection()?.removeAllRanges()
  listenOpen.value = true
  await nextTick() // the bar (and its <audio>) must exist before seeking
  jumpToText(quote)
}

function textFromClick(target) {
  const span = target instanceof Element ? target.closest('.textLayer span') : null
  if (!span) return ''
  let text = span.textContent || ''
  let next = span.nextElementSibling
  while (text.length < 90 && next) {
    text += ' ' + (next.textContent || '')
    next = next.nextElementSibling
  }
  return text
}

function onAudioLoaded() {
  const saved = Number(localStorage.getItem(`rs-audio-pos-${props.id}`) || 0)
  const el = audioEl.value
  if (el && saved > 5 && saved < el.duration - 5) el.currentTime = saved
  if (el) el.playbackRate = prefs.value.narration_speed
}

watch(() => prefs.value.narration_speed, (rate) => {
  if (audioEl.value) audioEl.value.playbackRate = rate
})

function skipAudio(seconds) {
  const el = audioEl.value
  if (!el) return
  el.currentTime = Math.min(Math.max(0, el.currentTime + seconds), el.duration || Infinity)
}

function onAudioTime() {
  const now = Date.now()
  if (now - audioPosSaved > 5000) {
    audioPosSaved = now
    saveAudioPosition()
  }
}

function saveAudioPosition() {
  const el = audioEl.value
  if (el && el.currentTime > 5 && el.currentTime < el.duration - 5) {
    localStorage.setItem(`rs-audio-pos-${props.id}`, String(el.currentTime))
  }
}

onBeforeUnmount(() => {
  alive = false
  observer?.disconnect()
  document.removeEventListener('pointerup', onPointerUp)
  clearTimeout(saveTimer)
  clearInterval(syncTimer)
  saveAudioPosition()
  if (currentPage.value !== lastSavedPage) saveProgress()
  pdf?.destroy()
})

/* ---------- rendering ---------- */

async function buildPlaceholders() {
  const container = scroller.value
  container.querySelectorAll('.page').forEach((el) => el.remove())
  rendered.clear()
  observer?.disconnect()
  observer = new IntersectionObserver(onIntersect, { root: container, rootMargin: '600px 0px' })

  const width = pageWidth()
  for (let i = 1; i <= pdf.numPages; i++) {
    const holder = document.createElement('div')
    holder.className = 'page'
    holder.id = `page-${i}`
    holder.dataset.page = i
    holder.style.width = `${width}px`
    holder.style.height = `${Math.round(width * baseAspect)}px`
    holder.addEventListener('click', (event) => onPageClick(event, i, holder))
    container.appendChild(holder)
    observer.observe(holder)
  }
}

const FIXED_ZOOM = { 100: 1, 125: 1.25, 150: 1.5 }

/** Page width before the +/− buttons: the reader's default zoom preference. */
function baseWidth() {
  const fitWidth = Math.min(scroller.value.clientWidth - 16, 860)
  const mode = prefs.value.reader_zoom
  if (mode === 'fit_page') {
    return Math.min(fitWidth, (scroller.value.clientHeight - 24) / baseAspect)
  }
  // PDF points to CSS pixels (72 → 96 dpi), as pdf.js shows "100%".
  if (FIXED_ZOOM[mode]) return basePageWidth * (96 / 72) * FIXED_ZOOM[mode]
  return fitWidth
}

function pageWidth() {
  return Math.round(baseWidth() * zoom.value)
}

watch(() => prefs.value.reader_zoom, async () => {
  if (!pdf) return
  zoom.value = 1
  const page = currentPage.value
  await buildPlaceholders()
  document.getElementById(`page-${page}`)?.scrollIntoView()
})

function onIntersect(entries) {
  for (const entry of entries) {
    const pageNum = Number(entry.target.dataset.page)
    if (entry.isIntersecting) {
      renderPage(pageNum, entry.target)
      if (entry.intersectionRatio > 0) trackPage()
    }
  }
}

async function renderPage(pageNum, holder) {
  if (rendered.has(pageNum)) return
  rendered.set(pageNum, true)
  try {
    const page = await pdf.getPage(pageNum)
    const width = pageWidth()
    const scale = width / page.getViewport({ scale: 1 }).width
    const viewport = page.getViewport({ scale })
    const ratio = window.devicePixelRatio || 1

    const canvas = document.createElement('canvas')
    canvas.width = Math.floor(viewport.width * ratio)
    canvas.height = Math.floor(viewport.height * ratio)
    canvas.style.width = `${Math.floor(viewport.width)}px`
    canvas.style.height = `${Math.floor(viewport.height)}px`
    holder.style.width = `${Math.floor(viewport.width)}px`
    holder.style.height = `${Math.floor(viewport.height)}px`
    holder.style.setProperty('--scale-factor', String(scale))

    await page.render({
      canvasContext: canvas.getContext('2d'),
      viewport,
      transform: ratio !== 1 ? [ratio, 0, 0, ratio, 0, 0] : undefined,
    }).promise

    const highlightLayer = document.createElement('div')
    highlightLayer.className = 'hl-layer'

    const textLayerDiv = document.createElement('div')
    textLayerDiv.className = 'textLayer'
    holder.replaceChildren(canvas, highlightLayer, textLayerDiv)

    try {
      const textLayer = new pdfjs.TextLayer({
        textContentSource: page.streamTextContent(),
        container: textLayerDiv,
        viewport,
      })
      await textLayer.render()
    } catch {
      /* text layer is progressive enhancement; the page still shows */
    }
    drawHighlights(pageNum, highlightLayer)
    markCitations(textLayerDiv)
    showPassage(pageNum, textLayerDiv)
  } catch {
    rendered.delete(pageNum)
  }
}

/* ---------- in-text citations ---------- */

async function loadBibliography() {
  try {
    let result = await api(`/api/papers/${props.id}/bibliography`)
    if (result.status === 'missing') {
      const job = await api(`/api/papers/${props.id}/bibliography`, { method: 'POST' })
      await pollJob(job, 1500, () => alive)
      result = await api(`/api/papers/${props.id}/bibliography`)
    }
    if (!alive || result.status !== 'ready' || result.style === 'none') return
    bib.value = {
      style: result.style,
      maxNumber: Math.max(0, ...result.entries.map((e) => e.number || 0)),
      surnames: new Set(result.entries.map((e) => e.first_author).filter(Boolean)),
    }
    scroller.value?.querySelectorAll('.textLayer').forEach(markCitations)
  } catch {
    /* citations are an enhancement; the reader works without them */
  }
}

const NUMERIC_MARKER = /\[\s*\d{1,4}(?:\s*[,;\-‐-―−]\s*\d{1,4})*\s*\]/g
const PAREN_MARKER = /\([^()]{0,200}?\b(?:19|20)\d{2}[a-z]?\)/g

function foldWords(text) {
  return (
    text
      .normalize('NFKD')
      .replace(/[̀-ͯ]/g, '')
      .toLowerCase()
      .match(/[a-z'’-]+/g) || []
  )
}

function isCitation(marker, context) {
  const info = bib.value
  if (info.style === 'numbered') {
    const numbers = (marker.match(/\d+/g) || []).map(Number)
    return numbers.some((n) => n >= 1 && n <= info.maxNumber)
  }
  const words = [...foldWords(marker), ...foldWords(context.slice(-40))]
  return words.some((w) => info.surnames.has(w))
}

/** Wrap recognisable citation markers in a page's text layer in clickable spans. */
function markCitations(layer) {
  if (!prefs.value.reader_citation_markers) return
  if (!bib.value || !layer || layer.dataset.cites) return
  layer.dataset.cites = '1'
  const pattern = bib.value.style === 'numbered' ? NUMERIC_MARKER : PAREN_MARKER
  const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT)
  const nodes = []
  while (walker.nextNode()) nodes.push(walker.currentNode)
  let before = ''
  for (const node of nodes) {
    const text = node.nodeValue || ''
    const hits = []
    for (const match of text.matchAll(pattern)) {
      const context = `${before} ${text.slice(0, match.index)}`.slice(-120)
      if (isCitation(match[0], context)) hits.push({ match, context })
    }
    before = `${before} ${text}`.slice(-120)
    if (!hits.length) continue
    const fragment = document.createDocumentFragment()
    let cursor = 0
    for (const { match, context } of hits) {
      fragment.append(text.slice(cursor, match.index))
      const hot = document.createElement('span')
      hot.className = 'cite-hot'
      hot.textContent = match[0]
      hot.dataset.marker = match[0]
      hot.dataset.context = context
      hot.setAttribute('role', 'button')
      hot.setAttribute('aria-label', `Citation ${match[0]}`)
      fragment.append(hot)
      cursor = match.index + match[0].length
    }
    fragment.append(text.slice(cursor))
    node.replaceWith(fragment)
  }
}

function unmarkCitations(layer) {
  layer.querySelectorAll('.cite-hot').forEach((hot) => hot.replaceWith(hot.textContent))
  layer.normalize()
  delete layer.dataset.cites
}

watch(() => prefs.value.reader_citation_markers, (on) => {
  const layers = scroller.value?.querySelectorAll('.textLayer') || []
  if (!on) {
    closeCitation()
    layers.forEach(unmarkCitations)
  } else if (bib.value) {
    layers.forEach(markCitations)
  } else if (pdf) {
    loadBibliography()
  }
})

let citeRequest = 0

async function openCitation(el) {
  const rect = el.getBoundingClientRect()
  const above = rect.bottom > window.innerHeight * 0.6
  const current = ++citeRequest
  citePop.value = {
    x: Math.min(Math.max(rect.left + rect.width / 2, 200), window.innerWidth - 200),
    y: above ? window.innerHeight - rect.top + 8 : rect.bottom + 8,
    above,
    marker: el.dataset.marker,
    loading: true,
    targets: [],
    error: '',
  }
  adding.value = {}
  try {
    const params = new URLSearchParams({
      marker: el.dataset.marker,
      context: el.dataset.context || '',
    })
    const targets = await api(`/api/papers/${props.id}/bibliography/lookup?${params}`)
    if (current !== citeRequest || !citePop.value) return
    citePop.value = { ...citePop.value, loading: false, targets }
    if (targets.some((t) => t.status === 'external')) loadLibraries()
  } catch (e) {
    if (current !== citeRequest || !citePop.value) return
    citePop.value = { ...citePop.value, loading: false, error: e.message }
  }
}

function closeCitation() {
  citeRequest += 1
  citePop.value = null
}

const editableLibraries = computed(() =>
  (libraries.value || []).filter(
    (l) => ['editor', 'owner'].includes(l.my_role) || currentUser.value?.is_admin
  )
)

async function loadLibraries() {
  if (libraries.value) return
  try {
    libraries.value = await api('/api/libraries')
  } catch {
    libraries.value = []
  }
  const own = editableLibraries.value.find((l) => l.id === paper.value?.library_id)
  addTo.value = (own || editableLibraries.value[0])?.id || ''
}

function targetKey(target) {
  return `${target.number ?? ''}:${target.doi || target.arxiv_id || target.text.slice(0, 40)}`
}

async function addTarget(target) {
  const key = targetKey(target)
  const query = target.arxiv_id || target.doi
  if (!query || !addTo.value) return
  adding.value = { ...adding.value, [key]: 'adding' }
  try {
    const created = await api(`/api/libraries/${addTo.value}/resolve`, {
      method: 'POST',
      body: { query, allow_fileless: true },
    })
    const library = editableLibraries.value.find((l) => l.id === addTo.value)
    Object.assign(target, {
      status: 'library',
      paper_id: created.id,
      title: created.title || target.title,
      authors: created.authors || [],
      year: created.year || target.year,
      library_name: library?.name || '',
      has_file: Boolean(created.file_path),
    })
    const rest = { ...adding.value }
    delete rest[key]
    adding.value = rest
  } catch (e) {
    adding.value = {
      ...adding.value,
      [key]: e.status === 409 ? 'Already in that library.' : e.message,
    }
  }
}

function authorLine(target) {
  const names = target.authors || []
  const who = names.length > 3 ? `${names.slice(0, 3).join(', ')} et al.` : names.join(', ')
  return [who, target.year].filter(Boolean).join(' · ')
}

function scholarUrl(target) {
  return `https://scholar.google.com/scholar?q=${encodeURIComponent(target.title || target.text)}`
}

function drawHighlights(pageNum, layer) {
  layer.replaceChildren()
  for (const annotation of visibleAnnotations.value) {
    if (annotation.page !== pageNum) continue
    for (const rect of annotation.rects) {
      const div = document.createElement('div')
      div.className = `hl hl-${annotation.color}${annotation.kind === 'area' ? ' hl-area' : ''}`
      if (annotation.id === activeId.value) div.classList.add('hl-active')
      div.style.left = `${rect[0] * 100}%`
      div.style.top = `${rect[1] * 100}%`
      div.style.width = `${(rect[2] - rect[0]) * 100}%`
      div.style.height = `${(rect[3] - rect[1]) * 100}%`
      layer.appendChild(div)
    }
  }
}

watch(
  () => [prefs.value.reader_show_others_highlights, currentUser.value?.id],
  () => redrawAllHighlights()
)

function redrawAllHighlights() {
  scroller.value?.querySelectorAll('.page').forEach((holder) => {
    const layer = holder.querySelector('.hl-layer')
    if (layer) drawHighlights(Number(holder.dataset.page), layer)
  })
}

/* ---------- live sync: teammates' highlights and replies appear as they
   happen. Reply drafts live in replyText keyed by id, so swapping the
   annotation list never loses what someone is typing. ---------- */

function annotationsFingerprint(list) {
  return list
    .map((a) => `${a.id}:${a.color}:${a.comments.map((c) => c.id).join(',')}`)
    .sort()
    .join('|')
}

async function syncAnnotations() {
  if (document.visibilityState !== 'visible') return
  const version = annotationsVersion
  try {
    const fresh = await api(`/api/papers/${props.id}/annotations`)
    if (version !== annotationsVersion || !alive) return
    if (annotationsFingerprint(fresh) === annotationsFingerprint(annotations.value)) return
    annotations.value = fresh
    redrawAllHighlights()
  } catch {
    /* transient network failure — next tick retries */
  }
}

/* ---------- selection → highlight ---------- */

/* ---------- area highlights: drag a box around a figure or equation ---------- */

function onAreaDown(event) {
  if (!areaMode.value || event.button !== 0) return
  const holder = event.target instanceof Element ? event.target.closest('.page') : null
  if (!holder || !holder.querySelector('canvas')) return
  event.preventDefault()
  const box = holder.getBoundingClientRect()
  const draft = document.createElement('div')
  draft.className = 'area-draft'
  holder.appendChild(draft)
  areaDrag = { holder, box, x0: event.clientX, y0: event.clientY, draft }
  holder.setPointerCapture?.(event.pointerId)
  holder.addEventListener('pointermove', onAreaMove)
  holder.addEventListener('pointerup', onAreaUp, { once: true })
}

function areaRect(event) {
  const { box, x0, y0 } = areaDrag
  const clamp = (v) => Math.min(1, Math.max(0, v))
  const xs = [clamp((x0 - box.left) / box.width), clamp((event.clientX - box.left) / box.width)]
  const ys = [clamp((y0 - box.top) / box.height), clamp((event.clientY - box.top) / box.height)]
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]
}

function onAreaMove(event) {
  if (!areaDrag) return
  const r = areaRect(event)
  Object.assign(areaDrag.draft.style, {
    left: `${r[0] * 100}%`, top: `${r[1] * 100}%`,
    width: `${(r[2] - r[0]) * 100}%`, height: `${(r[3] - r[1]) * 100}%`,
  })
}

function onAreaUp(event) {
  if (!areaDrag) return
  const { holder, draft } = areaDrag
  holder.removeEventListener('pointermove', onAreaMove)
  const rect = areaRect(event)
  areaDrag = null
  if ((rect[2] - rect[0]) * holder.clientWidth < 12 || (rect[3] - rect[1]) * holder.clientHeight < 12) {
    draft.remove()
    return
  }
  popover.value = {
    page: Number(holder.dataset.page),
    rects: [rect],
    quote: '',
    kind: 'area',
    draftEl: draft,
    x: Math.min(Math.max(event.clientX, 170), window.innerWidth - 180),
    y: Math.min(Math.max(event.clientY + 8, 64), window.innerHeight - 170),
    mode: 'bar',
    text: '',
  }
}

// An area draft left without saving disappears with its popover.
watch(popover, (now, before) => {
  if (before?.draftEl && now?.draftEl !== before.draftEl) before.draftEl.remove()
})

function cropArea(page, rect) {
  const canvas = scroller.value?.querySelector(`.page[data-page="${page}"] canvas`)
  if (!canvas) return Promise.resolve(null)
  const sx = rect[0] * canvas.width
  const sy = rect[1] * canvas.height
  const sw = Math.max(1, (rect[2] - rect[0]) * canvas.width)
  const sh = Math.max(1, (rect[3] - rect[1]) * canvas.height)
  const scale = Math.min(1, 1600 / Math.max(sw, sh))
  const out = document.createElement('canvas')
  out.width = Math.round(sw * scale)
  out.height = Math.round(sh * scale)
  out.getContext('2d').drawImage(canvas, sx, sy, sw, sh, 0, 0, out.width, out.height)
  return new Promise((resolve) => out.toBlob(resolve, 'image/png'))
}

function onPointerUp(event) {
  if (areaMode.value) return
  const el = event.target instanceof Element ? event.target : null
  if (citePop.value && !(el && (el.closest('.cite-pop') || el.closest('.cite-hot')))) {
    closeCitation()
  }
  if (el && (el.closest('.hl-popover') || el.closest('.panel') || el.closest('.cite-pop') || el.closest('.explain'))) return
  setTimeout(captureSelection, 10)
}

function captureSelection() {
  const selection = window.getSelection()
  if (!selection || selection.isCollapsed || !selection.rangeCount) {
    if (popover.value?.mode === 'bar') popover.value = null
    return
  }
  const range = selection.getRangeAt(0)
  const pageDiv = (
    range.commonAncestorContainer.nodeType === 1
      ? range.commonAncestorContainer
      : range.commonAncestorContainer.parentElement
  )?.closest('.page')
  if (!pageDiv) return

  const pageRect = pageDiv.getBoundingClientRect()
  const rects = []
  for (const r of range.getClientRects()) {
    if (r.width < 2 || r.height < 2) continue
    const rect = [
      (r.left - pageRect.left) / pageRect.width,
      (r.top - pageRect.top) / pageRect.height,
      (r.right - pageRect.left) / pageRect.width,
      (r.bottom - pageRect.top) / pageRect.height,
    ]
    if (rect[0] < -0.01 || rect[2] > 1.01 || rect[1] < -0.01 || rect[3] > 1.01) continue
    // Skip fragments fully contained in an already-kept rect.
    if (
      !rects.some(
        (k) => rect[0] >= k[0] - 0.005 && rect[2] <= k[2] + 0.005 &&
               rect[1] >= k[1] - 0.005 && rect[3] <= k[3] + 0.005
      )
    ) {
      rects.push(rect)
    }
  }
  if (!rects.length || rects.length > 80) return

  const last = range.getClientRects()[range.getClientRects().length - 1]
  popover.value = {
    page: Number(pageDiv.dataset.page),
    rects,
    quote: selection.toString().trim().slice(0, 2000),
    x: Math.min(Math.max(last.right, 170), window.innerWidth - 180),
    y: Math.min(Math.max(last.bottom + 8, 64), window.innerHeight - 170),
    mode: 'bar',
    text: '',
  }
}

function sideBySide(other) {
  const url = `/compare/${props.id}/${other}`
  if (pane) window.top.location.assign(url)
  else router.push(url)
}

async function transcribeArea(target) {
  const draft = popover.value
  if (!draft?.rects?.length) return
  const image = await cropArea(draft.page, draft.rects[0])
  if (!image) return
  transcribing.value = { image, target, x: draft.x, y: draft.y, key: Date.now() }
  popover.value = null
}

async function toggleTextMode() {
  textMode.value = !textMode.value
  popover.value = null
  if (!textMode.value) {
    await nextTick()
    document.getElementById(`page-${currentPage.value}`)?.scrollIntoView()
  } else {
    areaMode.value = false
  }
}

function explainSelection() {
  const draft = popover.value
  if (!draft?.quote) return
  explaining.value = { quote: draft.quote, page: draft.page, x: draft.x, y: draft.y, key: draft.quote }
  popover.value = null
}

async function explainArea() {
  const draft = popover.value
  if (!draft?.rects?.length) return
  const image = await cropArea(draft.page, draft.rects[0])
  if (!image) return
  explaining.value = { image, page: draft.page, x: draft.x, y: draft.y, key: Date.now() }
  popover.value = null
}

async function createHighlight(color, comment = null) {
  const draft = popover.value
  if (!draft) return
  let created
  try {
    created = await api(`/api/papers/${props.id}/annotations`, {
      method: 'POST',
      body: {
        page: draft.page,
        rects: draft.rects,
        quote: draft.quote,
        color,
        comment,
        kind: draft.kind || 'text',
      },
    })
  } catch (e) {
    reportError(e, "Couldn't save the highlight")
    draft.draftEl?.remove()
    return
  }
  draft.draftEl?.remove()
  if (draft.kind === 'area') {
    const blob = await cropArea(draft.page, draft.rects[0])
    if (blob) {
      const form = new FormData()
      form.append('file', blob, 'area.png')
      try {
        created = await apiForm(`/api/annotations/${created.id}/image`, form, 'PUT')
      } catch (e) {
        reportError(e, "Saved the area, but couldn't store its snapshot")
      }
    }
  }
  annotationsVersion += 1
  annotations.value = [...annotations.value, created]
  popover.value = null
  window.getSelection()?.removeAllRanges()
  redrawAllHighlights()
  if (comment) {
    activeId.value = created.id
    panelOpen.value = true
  }
}

/* ---------- clicking a highlight opens its thread ---------- */

function onPageClick(event, pageNum, holder) {
  if (areaMode.value) return
  const selection = window.getSelection()
  if (selection && !selection.isCollapsed) return
  const marker =
    prefs.value.reader_citation_markers && event.target instanceof Element
      ? event.target.closest('.cite-hot')
      : null
  if (marker) {
    openCitation(marker)
    return
  }
  const pageRect = holder.getBoundingClientRect()
  const x = (event.clientX - pageRect.left) / pageRect.width
  const y = (event.clientY - pageRect.top) / pageRect.height
  const hit = visibleAnnotations.value.find(
    (a) =>
      a.page === pageNum &&
      a.rects.some((r) => x >= r[0] && x <= r[2] && y >= r[1] && y <= r[3])
  )
  if (hit) {
    activeId.value = hit.id
    panelOpen.value = true
    redrawAllHighlights()
    return
  }
  // Plain click on text while the listen bar is open: narrate from here.
  if (listenOpen.value) {
    const text = textFromClick(event.target)
    if (text.trim()) jumpToText(text)
  }
}

/* ---------- panel actions ---------- */

function jumpTo(annotation) {
  activeId.value = annotation.id
  document.getElementById(`page-${annotation.page}`)?.scrollIntoView({ behavior: 'smooth' })
  redrawAllHighlights()
}

async function reply(annotation) {
  const content = (replyText.value[annotation.id] || '').trim()
  if (!content) return
  let updated
  try {
    updated = await api(`/api/annotations/${annotation.id}/comments`, {
      method: 'POST',
      body: { content },
    })
  } catch (e) {
    reportError(e, "Couldn't post the reply")
    return
  }
  annotationsVersion += 1
  annotations.value = annotations.value.map((a) => (a.id === updated.id ? updated : a))
  replyText.value[annotation.id] = ''
}

async function removeAnnotation(annotation) {
  try {
    await api(`/api/annotations/${annotation.id}`, { method: 'DELETE' })
  } catch (e) {
    reportError(e, "Couldn't delete the highlight")
    return
  }
  annotationsVersion += 1
  annotations.value = annotations.value.filter((a) => a.id !== annotation.id)
  redrawAllHighlights()
}

async function removeComment(annotation, comment) {
  try {
    await api(`/api/annotations/${annotation.id}/comments/${comment.id}`, { method: 'DELETE' })
  } catch (e) {
    reportError(e, "Couldn't delete the comment")
    return
  }
  annotationsVersion += 1
  annotation.comments = annotation.comments.filter((c) => c.id !== comment.id)
}

function timeAgo(iso) {
  const seconds = (Date.now() - new Date(iso + (iso.endsWith('Z') ? '' : 'Z')).getTime()) / 1000
  if (seconds < 90) return 'just now'
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h`
  return `${Math.round(seconds / 86400)}d`
}

/* ---------- paging / zoom / progress (unchanged core) ---------- */

function onScroll() {
  trackPage()
  if (citePop.value) closeCitation()
}

function trackPage() {
  const container = scroller.value
  if (!container) return
  const middle = container.scrollTop + container.clientHeight / 2
  let best = 1
  container.querySelectorAll('.page').forEach((el) => {
    if (el.offsetTop <= middle) best = Number(el.dataset.page)
  })
  if (best !== currentPage.value) {
    currentPage.value = best
    scheduleSave()
  }
}

function scheduleSave() {
  clearTimeout(saveTimer)
  saveTimer = setTimeout(saveProgress, 1200)
}

async function saveProgress() {
  if (!paper.value) return
  lastSavedPage = currentPage.value
  try {
    await api(`/api/papers/${props.id}/reading-state`, {
      method: 'PUT',
      body: { status: readingStatus, page: currentPage.value },
    })
  } catch {}
}

async function markRead() {
  readingStatus = 'read'
  status.value = 'read'
  await saveProgress()
}

async function setZoom(delta) {
  if (!pdf) return
  zoom.value = Math.min(2.5, Math.max(0.5, Math.round((zoom.value + delta) * 10) / 10))
  const page = currentPage.value
  await buildPlaceholders()
  document.getElementById(`page-${page}`)?.scrollIntoView()
}
</script>

<template>
  <div class="reader">
    <header class="reader-bar">
      <button v-if="!pane" class="btn btn-ghost btn-icon" @click="$router.push(`/papers/${id}`)" aria-label="Back">←</button>
      <span class="reader-title display">{{ paper?.title || '…' }}</span>
      <div class="reader-controls">
        <span class="muted small pages" v-if="pageCount">{{ currentPage }} / {{ pageCount }}</span>
        <button v-if="!textMode" class="btn btn-ghost btn-icon" @click="setZoom(-0.2)" aria-label="Zoom out">−</button>
        <button v-if="!textMode" class="btn btn-ghost btn-icon" @click="setZoom(0.2)" aria-label="Zoom in">+</button>
        <button v-if="audioInfo" class="btn btn-ghost" :class="{ 'panel-toggle-active': listenOpen }"
          aria-label="Listen" @click="listenOpen = !listenOpen">
          🎧
        </button>
        <button class="btn btn-ghost" :class="{ 'panel-toggle-active': textMode }" :aria-pressed="textMode"
          aria-label="Text view" title="Text view: the paper's text reflowed to fit the screen, with reading-comfort options"
          @click="toggleTextMode">Aa</button>
        <button v-if="!textMode" class="btn btn-ghost" :class="{ 'panel-toggle-active': areaMode }"
          :aria-pressed="areaMode" title="Area highlight: drag a box around a figure, table or equation"
          @click="areaMode = !areaMode">▭</button>
        <button class="btn btn-ghost" :class="{ 'panel-toggle-active': panelOpen }"
          @click="panelOpen = !panelOpen">
          ✎ {{ visibleAnnotations.length }}
        </button>
        <button class="btn" :class="{ 'btn-primary': status !== 'read', 'pane-read': pane }" :disabled="status === 'read'"
          :aria-label="status === 'read' ? 'Read' : 'Mark read'" @click="markRead">
          <span class="read-icon">✓</span><span class="read-text">{{ status === 'read' ? ' Read' : ' Mark read' }}</span>
        </button>
      </div>
    </header>
    <div v-if="error" class="empty"><span class="glyph">⚠️</span>{{ error }}</div>

    <div v-if="listenOpen && audioInfo" class="listen-bar">
      <audio
        ref="audioEl" controls preload="metadata" class="listen-audio" :src="audioSrc"
        @loadedmetadata="onAudioLoaded" @timeupdate="onAudioTime" @pause="saveAudioPosition"
      />
      <button
        class="btn btn-ghost listen-skip" :aria-label="`Back ${prefs.narration_skip_back_seconds} seconds`"
        @click="skipAudio(-prefs.narration_skip_back_seconds)"
      >⟲ {{ prefs.narration_skip_back_seconds }}s</button>
      <button
        class="btn btn-ghost listen-skip" :aria-label="`Forward ${prefs.narration_skip_forward_seconds} seconds`"
        @click="skipAudio(prefs.narration_skip_forward_seconds)"
      >{{ prefs.narration_skip_forward_seconds }}s ⟳</button>
      <span class="muted small listen-hint" :class="{ 'error-text': listenNote }">
        {{ listenNote || 'Click any sentence in the paper to listen from there.' }}
      </span>
    </div>

    <div class="reader-body">
      <p v-if="passageNote" class="passage-note small" role="status">{{ passageNote }}</p>
      <TextView v-if="textMode" :paper-id="Number(id)" :page="currentPage" :passage="passage?.quote || ''" @page="currentPage = $event" />
      <div v-show="!textMode" ref="scroller" class="scroller" :class="{ 'area-mode': areaMode }"
        @scroll.passive="onScroll" @pointerdown="onAreaDown" />

      <SplitHandle
        v-if="panelOpen" v-model="panelWidth" pixels :min="240" :max="640" class="panel-handle"
        label="Resize the highlights panel" @reset="panelWidth = 320"
      />
      <aside v-if="panelOpen" class="panel" :style="{ '--panel-width': `${panelWidth}px` }">
        <h2 class="panel-title">Highlights & comments</h2>
        <p v-if="!annotations.length" class="muted small panel-empty">
          Select text in the paper to highlight it or start a comment thread.
          Everyone with access to this library sees them.
        </p>
        <p v-if="visibleAnnotations.length < annotations.length" class="muted small panel-empty">
          {{ annotations.length - visibleAnnotations.length }} teammate highlight(s) hidden by
          your reader settings.
        </p>
        <div
          v-for="a in sortedAnnotations" :key="a.id"
          class="thread card" :class="{ active: a.id === activeId }"
          @click="jumpTo(a)"
        >
          <div class="thread-head">
            <span class="dot" :class="`dot-${a.color}`"></span>
            <span class="thread-author">{{ a.user.name }}</span>
            <span class="muted small">p.{{ a.page }} · {{ timeAgo(a.created_at) }}</span>
            <button
              v-if="currentUser && (a.user.id === currentUser.id || currentUser.is_admin)"
              class="btn btn-ghost btn-icon thread-delete" aria-label="Delete highlight"
              @click.stop="removeAnnotation(a)"
            >✕</button>
          </div>
          <blockquote v-if="a.quote" class="quote small">{{ a.quote }}</blockquote>
          <AreaImage v-else-if="a.kind === 'area' && a.has_image" :id="a.id" :alt="`Area on page ${a.page}`" />
          <p v-else-if="a.kind === 'area'" class="muted small">Area on page {{ a.page }}</p>
          <AddToClaim :annotation="a" />
          <div v-for="c in a.comments" :key="c.id" class="comment">
            <span class="comment-author">{{ c.user.name }}</span>
            <span class="muted small"> · {{ timeAgo(c.created_at) }}</span>
            <button
              v-if="currentUser && (c.user.id === currentUser.id || currentUser.is_admin)"
              class="btn btn-ghost btn-icon comment-delete" aria-label="Delete comment"
              @click.stop="removeComment(a, c)"
            >✕</button>
            <p class="comment-body">{{ c.content }}</p>
          </div>
          <form class="reply-form" @submit.prevent="reply(a)" @click.stop>
            <input v-model="replyText[a.id]" placeholder="Reply…" class="reply-input" />
          </form>
        </div>
      </aside>
    </div>

    <div
      v-if="citePop" class="cite-pop card" role="dialog" aria-label="Cited work"
      :style="{ left: citePop.x + 'px', [citePop.above ? 'bottom' : 'top']: citePop.y + 'px' }"
      @keydown.esc="closeCitation"
    >
      <div class="cite-head">
        <span class="muted small">Cited {{ citePop.marker }}</span>
        <button class="btn btn-ghost btn-icon cite-close" aria-label="Close" @click="closeCitation">✕</button>
      </div>
      <p v-if="citePop.loading" class="muted small">Looking up the reference…</p>
      <p v-else-if="citePop.error" class="error-text small">{{ citePop.error }}</p>
      <p v-else-if="!citePop.targets.length" class="muted small">
        This marker couldn't be matched to an entry in the paper's bibliography with confidence.
      </p>
      <div v-else class="cite-list">
        <div
          v-for="t in citePop.targets" :key="targetKey(t)"
          class="cite-target" :data-status="t.status"
        >
          <div class="cite-title">
            <span v-if="t.number" class="cite-num">{{ t.number }}</span>
            <span class="display">{{ t.title || (t.number ? `Reference ${t.number}` : 'Reference') }}</span>
          </div>
          <div v-if="authorLine(t)" class="muted small">{{ authorLine(t) }}</div>
          <div v-if="t.doi || t.arxiv_id" class="muted small cite-ids">
            <span v-if="t.doi">doi:{{ t.doi }}</span>
            <span v-if="t.arxiv_id">arXiv:{{ t.arxiv_id }}</span>
          </div>
          <CiteFacts v-if="t.doi || t.arxiv_id" :doi="t.doi" :arxiv-id="t.arxiv_id" />
          <p class="cite-entry small" :class="{ full: t.status === 'unresolved' }">{{ t.text }}</p>

          <div v-if="t.status === 'library'" class="cite-actions">
            <span class="badge accent">In your library{{ t.library_name ? ` · ${t.library_name}` : '' }}</span>
            <router-link class="btn btn-ghost cite-btn" :to="`/papers/${t.paper_id}`">Details</router-link>
            <button
              v-if="t.has_file && String(t.paper_id) !== String(id)" class="btn btn-ghost cite-btn"
              title="Read the cited paper next to this one" @click="sideBySide(t.paper_id)"
            >◫ Side by side</button>
            <router-link
              v-if="t.has_file && !pane" class="btn btn-primary cite-btn" :to="`/papers/${t.paper_id}/read`"
            >Open</router-link>
          </div>
          <div v-else-if="t.status === 'external'" class="cite-actions">
            <span class="badge">Not in your library</span>
            <template v-if="editableLibraries.length">
              <select
                v-if="editableLibraries.length > 1" v-model="addTo"
                class="cite-lib" aria-label="Add to library"
              >
                <option v-for="l in editableLibraries" :key="l.id" :value="l.id">{{ l.name }}</option>
              </select>
              <button
                class="btn btn-primary cite-btn"
                :disabled="adding[targetKey(t)] === 'adding' || !addTo" @click="addTarget(t)"
              >{{ adding[targetKey(t)] === 'adding' ? 'Adding…' : '+ Add to library' }}</button>
            </template>
            <span v-else-if="libraries" class="muted small">You can't add to any library.</span>
            <span
              v-if="adding[targetKey(t)] && adding[targetKey(t)] !== 'adding'"
              class="error-text small cite-msg"
            >{{ adding[targetKey(t)] }}</span>
          </div>
          <div v-else class="cite-actions">
            <span class="badge">Unresolved</span>
            <a class="muted small" :href="scholarUrl(t)" target="_blank" rel="noopener">look up ↗</a>
          </div>
        </div>
      </div>
    </div>

    <div
      v-if="popover" class="hl-popover card"
      :style="{ left: popover.x + 'px', top: popover.y + 'px' }"
    >
      <template v-if="popover.mode === 'bar'">
        <button
          v-for="c in colorChoices" :key="c" class="color-dot" :class="`dot-${c}`"
          :aria-label="`Highlight ${c}`" @click="createHighlight(c)"
        ></button>
        <button class="btn btn-ghost popover-comment" @click="popover.mode = 'comment'">💬 Comment</button>
        <button
          v-if="aiReady && popover.kind !== 'area' && popover.quote" class="btn btn-ghost popover-comment"
          title="Explain, define, simplify or translate the selection" @click="explainSelection"
        >✨ Explain</button>
        <button
          v-if="audioInfo && popover.kind !== 'area'" class="btn btn-ghost popover-comment"
          @click="listenFromSelection"
        >🎧 From here</button>
        <button
          v-if="popover.kind !== 'area' && (popover.quote || '').length >= 12" class="btn btn-ghost popover-comment"
          title="Copy a link that opens the reader at this passage" @click="copyPassageLink"
        >🔗 Link</button>
        <template v-if="aiReady && popover.kind === 'area'">
          <button class="btn btn-ghost popover-comment" title="Explain the figure, chart or diagram in this area"
            @click="explainArea">✨ Explain</button>
          <button class="btn btn-ghost popover-comment" title="Transcribe the equation in this area into LaTeX"
            @click="transcribeArea('latex')">∑ LaTeX</button>
          <button class="btn btn-ghost popover-comment" title="Transcribe the table in this area into CSV"
            @click="transcribeArea('csv')">▦ CSV</button>
        </template>
        <button v-if="popover.kind === 'area'" class="btn btn-ghost btn-icon"
          aria-label="Discard this area" @click="popover = null">✕</button>
      </template>
      <form v-else class="popover-form" @submit.prevent="createHighlight(highlightColor, popover.text)">
        <textarea
          v-model="popover.text" rows="2" placeholder="Add a comment for the group…"
          class="popover-textarea" autofocus
        />
        <div class="popover-actions">
          <button type="button" class="btn btn-ghost" @click="popover = null">Cancel</button>
          <button class="btn btn-primary" :disabled="!popover.text.trim()">Comment</button>
        </div>
      </form>
    </div>
    <TranscribeCard
      v-if="transcribing" :key="transcribing.key" :paper-id="Number(id)" :image="transcribing.image"
      :target="transcribing.target" :x="transcribing.x" :y="transcribing.y" @close="transcribing = null"
    />
    <ExplainCard
      v-if="explaining" :key="explaining.key" :paper-id="Number(id)" :quote="explaining.quote || ''"
      :image="explaining.image || null"
      :page="explaining.page" :x="explaining.x" :y="explaining.y" @close="explaining = null"
    />
  </div>
</template>

<style scoped>
.reader {
  height: 100dvh;
  display: flex;
  flex-direction: column;
  background: var(--surface-2);
}

.reader-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  padding-top: calc(8px + env(safe-area-inset-top));
  background: var(--bg);
  border-bottom: 1px solid var(--border);
  flex: none;
}
.reader-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 15px;
}
.reader-controls { display: flex; align-items: center; gap: 6px; flex: none; }
.pages { min-width: 52px; text-align: center; }
.panel-toggle-active { color: var(--accent-text); background: var(--accent-soft); }
.read-icon { display: none; }
@media (max-width: 640px) {
  .reader-title { display: none; }
  .reader-bar { justify-content: space-between; }
  .pane-read .read-icon { display: inline; }
  .pane-read .read-text { display: none; }
  .reader-controls:has(.pane-read) { gap: 0; }
}

.listen-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 8px 12px;
  background: var(--bg);
  border-bottom: 1px solid var(--border);
  flex: none;
}
.listen-audio { height: 36px; flex: 1; min-width: 240px; max-width: 520px; }
.listen-hint { flex: 1; min-width: 200px; }
.listen-skip { flex: none; font-size: 12.5px; padding: 4px 8px; }
@media (max-width: 640px) {
  .listen-hint { display: none; }
}

.reader-body { flex: 1; display: flex; min-height: 0; position: relative; }

.scroller {
  flex: 1;
  overflow: auto;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 14px;
  padding: 16px 8px calc(24px + env(safe-area-inset-bottom));
}
/* Auto margins centre a page that fits and start one wider than the
   viewport at its left edge, so a zoomed page scrolls instead of clipping. */
.scroller :deep(.page) {
  margin-inline: auto;
  background: #fff;
  box-shadow: var(--shadow);
  border-radius: 3px;
  flex: none;
  position: relative;
}
.scroller :deep(.hl-layer) {
  position: absolute;
  inset: 0;
  pointer-events: none;
}
.scroller :deep(.hl) {
  position: absolute;
  mix-blend-mode: multiply;
  border-radius: 2px;
}
.scroller :deep(.hl-yellow) { background: rgba(250, 204, 21, 0.45); }
.scroller :deep(.hl-green) { background: rgba(74, 222, 128, 0.4); }
.scroller :deep(.hl-blue) { background: rgba(96, 165, 250, 0.4); }
.scroller :deep(.hl-pink) { background: rgba(244, 114, 182, 0.4); }
.scroller :deep(.hl-active) { outline: 2px solid var(--accent); outline-offset: 1px; }
.scroller :deep(.hl.hl-area) { background: transparent; mix-blend-mode: normal; border: 2px solid; border-radius: 3px; }
.scroller :deep(.hl-area.hl-yellow) { border-color: #eab308; background: rgba(250, 204, 21, 0.08); }
.scroller :deep(.hl-area.hl-green) { border-color: #22c55e; background: rgba(74, 222, 128, 0.08); }
.scroller :deep(.hl-area.hl-blue) { border-color: #3b82f6; background: rgba(96, 165, 250, 0.08); }
.scroller :deep(.hl-area.hl-pink) { border-color: #ec4899; background: rgba(244, 114, 182, 0.08); }
.scroller.area-mode :deep(.page) { cursor: crosshair; touch-action: none; }
.scroller.area-mode :deep(.textLayer) { pointer-events: none; user-select: none; }
.scroller :deep(.area-draft) { position: absolute; border: 2px dashed var(--accent); background: rgba(59, 91, 219, 0.08); pointer-events: none; }
.scroller :deep(.textLayer) { position: absolute; inset: 0; }
.scroller :deep(.textLayer ::selection) { background: rgba(59, 91, 219, 0.3); }

/* ---------- panel ---------- */
.panel {
  width: var(--panel-width, 320px);
  flex: none;
  overflow-y: auto;
  background: var(--bg);
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
@media (max-width: 760px) {
  .panel-handle { display: none; }
  .panel {
    position: fixed;
    inset: auto 0 0 0;
    max-height: 55dvh;
    width: 100%;
    border-left: none;
    border-top: 1px solid var(--border);
    border-radius: 16px 16px 0 0;
    box-shadow: var(--shadow-lg);
    z-index: 30;
    padding-bottom: calc(14px + env(safe-area-inset-bottom));
  }
}
.panel-title {
  font-size: 12.5px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-2);
}
.panel-empty { line-height: 1.55; }

.thread { padding: 11px 12px; cursor: pointer; }
.thread.active { border-color: var(--accent); }
.thread-head { display: flex; align-items: center; gap: 7px; }
.thread-author { font-weight: 600; font-size: 13.5px; }
.thread-head .muted { margin-left: auto; }
.thread-delete, .comment-delete { min-height: 22px; min-width: 22px; padding: 1px; font-size: 10px; }

.dot-yellow { background: #eab308; }
.dot-green { background: #4ade80; }
.dot-blue { background: #60a5fa; }
.dot-pink { background: #f472b6; }

.quote {
  border-left: 3px solid var(--border-strong);
  padding: 2px 0 2px 9px;
  margin: 7px 0;
  color: var(--text-2);
  font-style: italic;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.comment { margin-top: 7px; }
.comment-author { font-weight: 600; font-size: 13px; }
.comment-body { font-size: 13.5px; line-height: 1.5; margin-top: 1px; }

.reply-form { margin-top: 8px; }
.reply-input { min-height: 32px; padding: 5px 11px; font-size: 13px; border-radius: 999px; }

.scroller :deep(.textLayer .passage-hit) {
  background: color-mix(in srgb, var(--accent) 32%, transparent);
  border-radius: 2px;
  animation: passage-flash 1.2s ease-out 2;
}
@keyframes passage-flash {
  0% { background: color-mix(in srgb, var(--accent) 70%, transparent); }
}
.passage-note {
  position: absolute; z-index: 5; left: 50%; transform: translateX(-50%); top: 8px;
  margin: 0; padding: 6px 12px; background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius); box-shadow: var(--shadow, 0 2px 8px rgba(0,0,0,.12));
  max-width: 90%; overflow-wrap: anywhere; user-select: text;
}

/* ---------- popover ---------- */
.hl-popover {
  position: fixed;
  z-index: 40;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  box-shadow: var(--shadow-lg);
  transform: translateX(-50%);
}
.color-dot {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  border: 2px solid var(--surface);
  box-shadow: 0 0 0 1px var(--border-strong);
}
.color-dot:hover { transform: scale(1.15); }
.popover-comment { white-space: nowrap; padding: 4px 10px; min-height: 30px; font-size: 13px; }
.popover-form { display: flex; flex-direction: column; gap: 8px; width: min(320px, 78vw); }
.popover-textarea { font-size: 13.5px; }
.popover-actions { display: flex; justify-content: flex-end; gap: 8px; }

/* ---------- in-text citations ---------- */
.scroller :deep(.textLayer span.cite-hot) {
  position: relative;
  cursor: pointer;
  border-radius: 2px;
  background: color-mix(in srgb, var(--accent) 14%, transparent);
  box-shadow: inset 0 -1.5px 0 color-mix(in srgb, var(--accent) 70%, transparent);
}
.scroller :deep(.textLayer span.cite-hot:hover) {
  background: color-mix(in srgb, var(--accent) 28%, transparent);
}
.cite-pop {
  position: fixed;
  z-index: 41;
  width: min(380px, calc(100vw - 24px));
  max-height: min(60dvh, 460px);
  overflow-y: auto;
  padding: 10px 12px 12px;
  box-shadow: var(--shadow-lg);
  transform: translateX(-50%);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.cite-head { display: flex; align-items: center; justify-content: space-between; }
.cite-close { min-height: 24px; min-width: 24px; padding: 2px; font-size: 11px; }
.cite-list { display: flex; flex-direction: column; gap: 12px; }
.cite-target { display: flex; flex-direction: column; gap: 4px; }
.cite-target + .cite-target { border-top: 1px solid var(--border); padding-top: 10px; }
.cite-title { display: flex; gap: 8px; align-items: baseline; font-size: 14.5px; line-height: 1.35; }
.cite-num {
  flex: none;
  font-size: 11px;
  font-weight: 600;
  color: var(--accent-text);
  background: var(--accent-soft);
  border-radius: 999px;
  padding: 1px 7px;
}
.cite-ids { display: flex; gap: 10px; flex-wrap: wrap; word-break: break-all; }
.cite-entry {
  color: var(--text-2);
  border-left: 3px solid var(--border-strong);
  padding-left: 8px;
  line-height: 1.45;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.cite-entry.full { -webkit-line-clamp: 8; }
.cite-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 2px; }
.cite-btn { min-height: 30px; padding: 4px 11px; font-size: 13px; }
.cite-lib { max-width: 150px; min-height: 30px; padding: 3px 8px; font-size: 13px; }
.cite-msg { flex-basis: 100%; }
</style>

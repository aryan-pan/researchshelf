<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { EditorView, basicSetup } from 'codemirror'
import { Compartment, EditorState } from '@codemirror/state'
import { StreamLanguage } from '@codemirror/language'
import { keymap } from '@codemirror/view'
import { stex } from '@codemirror/legacy-modes/mode/stex'
import { markdown } from '@codemirror/lang-markdown'
import { api, apiBlob, apiForm, currentUser, pollJob, reportError, saveBlob } from '../api.js'
import { prefs } from '../prefs.js'
import { formatSize } from '../format.js'
import { citedKeys, renderMarkdown, wordCount } from '../markdown.js'
import Modal from '../components/Modal.vue'
import ManuscriptAudit from '../components/ManuscriptAudit.vue'
import CitationSuggestions from '../components/CitationSuggestions.vue'
import SplitHandle from '../components/SplitHandle.vue'
import { storedSplit } from '../splits.js'
import EvidencePicker from '../components/EvidencePicker.vue'
import RelatedWorkDraft from '../components/RelatedWorkDraft.vue'
import ManuscriptHistory from '../components/ManuscriptHistory.vue'
import ManuscriptComments from '../components/ManuscriptComments.vue'
import SubmissionTracker from '../components/SubmissionTracker.vue'
import { useRoute } from 'vue-router'
const showAudit = ref(false)

const props = defineProps({ id: String })

const manuscript = ref(null)
const saveState = ref('')
const compiling = ref(false)
const exporting = ref(false)
const compileError = ref('')
const exportNote = ref('')
const log = ref('')
const pane = ref('pdf')
const split = storedSplit('rs_split_manuscript', 0.5, 0.2, 0.8)
const pdfUrl = ref('')
const showCite = ref(false)
const citeQuery = ref('')
const citeLibrary = ref('')
const libraries = ref([])
const citeResults = ref([])
const citekeys = ref({})
const citationLabels = ref({})
const citeInfo = ref(null)
const citationStyles = ref([])
const showHistory = ref(false)
const historyKey = ref(0)
const historyInitial = ref(null)
const showComments = ref(false)
const showSubmissions = ref(false)
const commentSelection = ref('')
const commentFocus = ref(null)
const openComments = ref(0)
const route = useRoute()
const editorHost = ref(null)
const view = shallowRef(null)
const draft = ref('')
const showFiles = ref(window.innerWidth > 1000)
const projectFiles = ref([])
const fileInput = ref(null)
const fileBusy = ref(false)
const fileError = ref('')

let saveTimer = null
let savedContent = ''
let jobTimer = null
let docxTimer = null
let alive = true
const loadError = ref('')
const partialError = ref('')

const rich = computed(() => manuscript.value?.mode === 'rich')
const canEdit = computed(() => manuscript.value && manuscript.value.role !== 'viewer')
const isOwner = computed(() => manuscript.value?.role === 'owner')
// Editor preferences apply live: each lives in its own compartment.
const FONT_SCALE = { small: 0.88, default: 1, large: 1.15, 'x-large': 1.3 }
const wrapping = new Compartment()
const typography = new Compartment()

function wrapExtension() {
  return prefs.value.editor_line_wrap ? EditorView.lineWrapping : []
}

function typographyExtension() {
  const scale = FONT_SCALE[prefs.value.editor_font_size] || 1
  const base = rich.value ? 15 : 13.5
  return EditorView.theme({
    '&': { height: '100%', fontSize: `${Math.round(base * scale * 10) / 10}px` },
    '.cm-scroller': {
      fontFamily: rich.value
        ? 'inherit'
        : 'ui-monospace, SFMono-Regular, Menlo, monospace',
      lineHeight: rich.value ? '1.65' : '1.5',
    },
  })
}

watch(
  () => [prefs.value.editor_line_wrap, prefs.value.editor_font_size],
  () => {
    view.value?.dispatch({
      effects: [
        wrapping.reconfigure(wrapExtension()),
        typography.reconfigure(typographyExtension()),
      ],
    })
  }
)

const engineMissing = computed(() => manuscript.value && !manuscript.value.engine)
const canInstallEngine = computed(() =>
  engineMissing.value && manuscript.value.engine_installable && currentUser.value?.is_admin)
const installing = ref(false)
const installError = ref('')

async function installEngine() {
  installing.value = true
  installError.value = ''
  try {
    // Asking again while an install runs follows that same install.
    const report = await pollJob(await api('/api/admin/addons/tectonic', { method: 'POST' }))
    if (!report.installed) throw new Error(report.error || "Couldn't install tectonic")
    const fresh = await api(`/api/manuscripts/${props.id}`)
    manuscript.value = { ...manuscript.value, engine: fresh.engine, engine_installable: false }
  } catch (e) {
    installError.value = e.message
  } finally {
    installing.value = false
  }
}

async function resumeEngineInstall() {
  if (!canInstallEngine.value) return
  const state = await api('/api/admin/addons/tectonic').catch(() => null)
  if (state?.installing) installEngine()
}
watch(canInstallEngine, (can) => can && resumeEngineInstall(), { immediate: true })
// Numeric styles number citations in order of first use in the live text.
const liveLabels = computed(() => {
  if (!citeInfo.value?.numeric) return citationLabels.value
  const known = new Set(Object.values(citekeys.value))
  const labels = {}
  let n = 0
  for (const key of citedKeys(draft.value)) if (known.has(key)) labels[key] = String(++n)
  return labels
})
const previewHtml = computed(() => renderMarkdown(draft.value, liveLabels.value, citeInfo.value || undefined))
const words = computed(() => wordCount(draft.value))

onMounted(async () => {
  try {
    manuscript.value = await api(`/api/manuscripts/${props.id}`)
  } catch (e) {
    loadError.value = e.message
    return
  }
  savedContent = manuscript.value.content
  draft.value = manuscript.value.content
  pane.value = manuscript.value.mode === 'rich' ? 'preview' : 'pdf'
  await nextTick() // the v-if template (and the editor host) render now
  view.value = new EditorView({
    parent: editorHost.value,
    state: EditorState.create({
      doc: manuscript.value.content,
      extensions: [
        basicSetup,
        rich.value ? markdown() : StreamLanguage.define(stex),
        keymap.of([{ key: 'Mod-Enter', run: () => (compile(), true) }]),
        wrapping.of(wrapExtension()),
        EditorState.readOnly.of(!canEdit.value),
        EditorView.editable.of(canEdit.value),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) onEdit()
        }),
        typography.of(typographyExtension()),
      ],
    }),
  })
  if (manuscript.value.has_pdf && !rich.value) loadPdf()
  const results = await Promise.allSettled([
    api(`/api/manuscripts/${props.id}/files`),
    api('/api/manuscripts/citekeys'),
    api(`/api/manuscripts/${props.id}/citations`),
    api('/api/libraries'),
    api(`/api/manuscripts/${props.id}/comments`),
    api('/api/citation-styles'),
  ])
  const [files, keys, labels, libs, comments, styles] = results
  if (files.status === 'fulfilled') projectFiles.value = files.value
  if (keys.status === 'fulfilled') citekeys.value = keys.value
  if (labels.status === 'fulfilled') {
    citeInfo.value = labels.value
    citationLabels.value = labels.value.labels
  }
  if (comments.status === 'fulfilled') {
    openComments.value = comments.value.filter((t) => !t.resolved_at).length
  }
  if (styles.status === 'fulfilled') citationStyles.value = styles.value
  if (route.query.comment) {
    commentFocus.value = Number(route.query.comment)
    showComments.value = true
  }
  if (libs.status === 'fulfilled') {
    libraries.value = libs.value
    if (libraries.value.length) citeLibrary.value = libraries.value[0].id
  }
  const failed = results.find((r) => r.status === 'rejected')
  if (failed) partialError.value = `Parts of the editor couldn't load: ${failed.reason.message}`
})

onBeforeUnmount(() => {
  alive = false
  clearTimeout(saveTimer)
  clearInterval(jobTimer)
  clearInterval(docxTimer)
  if (content() !== savedContent) save()
  if (pdfUrl.value) URL.revokeObjectURL(pdfUrl.value)
  view.value?.destroy()
})

function content() {
  return view.value ? view.value.state.doc.toString() : ''
}

function onEdit() {
  draft.value = content()
  if (!canEdit.value) return
  saveState.value = 'unsaved'
  clearTimeout(saveTimer)
  const seconds = Math.min(5, Math.max(0.3, Number(prefs.value.editor_autosave_seconds) || 0.9))
  saveTimer = setTimeout(save, seconds * 1000)
}

async function save() {
  try {
    await api(`/api/manuscripts/${props.id}`, {
      method: 'PATCH',
      body: { content: content() },
    })
    savedContent = content()
    saveState.value = 'saved'
    setTimeout(() => { if (saveState.value === 'saved') saveState.value = '' }, 1500)
  } catch {
    saveState.value = 'error'
  }
}

async function compile() {
  if (compiling.value || engineMissing.value) return
  compiling.value = true
  compileError.value = ''
  await save()
  try {
    const job = await api(`/api/manuscripts/${props.id}/compile`, { method: 'POST' })
    if (!alive) return
    clearInterval(jobTimer)
    jobTimer = setInterval(async () => {
      let current
      try {
        current = await api(`/api/jobs/${job.id}`)
      } catch (e) {
        current = { status: 'failed', error: `Lost track of the export: ${e.message}` }
      }
      if (current.status === 'running') return
      clearInterval(jobTimer)
      compiling.value = false
      if (current.status === 'failed') {
        compileError.value = current.error
        return
      }
      log.value = current.report.log_tail
      if (current.report.ok) {
        pane.value = 'pdf'
        await loadPdf()
      } else if (current.report.unsupported_characters?.length) {
        compileError.value =
          `The PDF engine on this server can't typeset ` +
          `${current.report.unsupported_characters.join(' ')} — remove ` +
          'those characters, or ask the admin to install tectonic, which ' +
          'handles any Unicode.'
        pane.value = 'log'
      } else if (current.report.missing_files?.length) {
        compileError.value =
          `Missing on the server: ${current.report.missing_files.join(', ')}. ` +
          'Upload missing files with the Files button; for LaTeX packages, ' +
          'install them on the server (tlmgr install <name>) or use tectonic, ' +
          'which fetches packages automatically.'
        pane.value = 'log'
      } else {
        compileError.value = rich.value
          ? 'PDF export failed — see the log for the typesetting error.'
          : 'Compile failed — see the log.'
        pane.value = 'log'
      }
    }, 1200)
  } catch (e) {
    compileError.value = e.message
    compiling.value = false
  }
}

async function exportDocx() {
  if (exporting.value) return
  exporting.value = true
  compileError.value = ''
  exportNote.value = ''
  await save()
  try {
    const job = await api(`/api/manuscripts/${props.id}/docx`, { method: 'POST' })
    if (!alive) return
    clearInterval(docxTimer)
    docxTimer = setInterval(async () => {
      let current
      try {
        current = await api(`/api/jobs/${job.id}`)
      } catch (e) {
        current = { status: 'failed', error: `Lost track of the export: ${e.message}` }
      }
      if (current.status === 'running') return
      clearInterval(docxTimer)
      exporting.value = false
      if (current.status === 'failed') {
        compileError.value = current.error
        return
      }
      manuscript.value.has_docx = true
      exportNote.value = 'Word document ready — downloading…'
      if (await downloadDocx()) setTimeout(() => { exportNote.value = '' }, 4000)
      else exportNote.value = ''
    }, 1200)
  } catch (e) {
    compileError.value = e.message
    exporting.value = false
  }
}

async function downloadDocx() {
  try {
    saveBlob(await apiBlob(`/api/manuscripts/${props.id}/docx`), `${manuscript.value.name}.docx`)
    return true
  } catch (e) {
    if (e.status !== 401) compileError.value = `Couldn't download the Word file: ${e.message}`
    return false
  }
}

async function loadPdf() {
  let blob
  try {
    blob = await apiBlob(`/api/manuscripts/${props.id}/pdf`)
  } catch (e) {
    if (e.status !== 401) compileError.value = `Couldn't load the PDF: ${e.message}`
    return
  }
  if (!alive) return
  if (pdfUrl.value) URL.revokeObjectURL(pdfUrl.value)
  pdfUrl.value = URL.createObjectURL(blob)
}

let citeRequest = 0

async function searchCite() {
  if (!citeLibrary.value) return
  const request = ++citeRequest
  const q = citeQuery.value ? `?q=${encodeURIComponent(citeQuery.value)}` : ''
  try {
    const results = await api(`/api/libraries/${citeLibrary.value}/papers${q}`)
    // Only the newest search may fill the list.
    if (request === citeRequest) citeResults.value = results.slice(0, 12)
  } catch (e) {
    reportError(e, 'Search failed')
  }
}

function openCite() {
  showCite.value = true
  searchCite()
}

async function insertCite(paper) {
  if (paper.retracted && !window.confirm(`“${paper.title}” is marked as retracted. Cite it anyway?`)) return
  let key = citekeys.value[paper.id]
  if (!key) {
    // Papers added since the editor opened have no key in the cached map yet.
    try {
      citekeys.value = await api('/api/manuscripts/citekeys')
    } catch (e) {
      reportError(e, "Couldn't look up the citation key")
      return
    }
    key = citekeys.value[paper.id]
    if (!key) {
      reportError(`No citation key for “${paper.title}”.`)
      return
    }
  }
  insertAtCursor(rich.value ? `[@${key}]` : `\\cite{${key}}`)
  showCite.value = false
}

function insertAtCursor(text) {
  const range = view.value.state.selection.main
  view.value.dispatch({
    changes: { from: range.from, to: range.to, insert: text },
    selection: { anchor: range.from + text.length },
  })
  view.value.focus()
  onEdit()
}

function wrapSelection(before, after = before, placeholder = 'text') {
  const state = view.value.state
  const range = state.selection.main
  const selected = state.sliceDoc(range.from, range.to) || placeholder
  const insert = `${before}${selected}${after}`
  view.value.dispatch({
    changes: { from: range.from, to: range.to, insert },
    selection: {
      anchor: range.from + before.length,
      head: range.from + before.length + selected.length,
    },
  })
  view.value.focus()
  onEdit()
}

function prefixLines(prefix) {
  const state = view.value.state
  const range = state.selection.main
  const first = state.doc.lineAt(range.from)
  const last = state.doc.lineAt(range.to)
  const changes = []
  let index = 1
  for (let number = first.number; number <= last.number; number += 1) {
    const line = state.doc.line(number)
    const text = typeof prefix === 'function' ? prefix(index++) : prefix
    changes.push({ from: line.from, insert: text })
  }
  view.value.dispatch({ changes })
  view.value.focus()
  onEdit()
}

function insertLink() {
  const url = window.prompt('Link address', 'https://')
  if (!url?.trim()) return
  wrapSelection('[', `](${url.trim()})`, 'link text')
}

function insertForFile(file) {
  const stem = file.name.replace(/\.[^.]+$/, '')
  const ext = file.name.split('.').pop().toLowerCase()
  const isImage = ['png', 'jpg', 'jpeg', 'pdf', 'eps'].includes(ext)
  if (rich.value) {
    if (isImage) insertAtCursor(`![${stem}](${file.name})`)
    return
  }
  if (isImage) {
    insertAtCursor(`\\includegraphics[width=\\linewidth]{${file.name}}`)
  } else if (ext === 'tex') {
    insertAtCursor(`\\input{${stem}}`)
  } else if (ext === 'sty') {
    insertAtCursor(`\\usepackage{${stem}}`)
  }
}

async function renameProjectFile(file) {
  const newName = window.prompt('Rename file', file.name)
  if (!newName?.trim() || newName === file.name) return
  try {
    await api(`/api/manuscripts/${props.id}/files/${encodeURIComponent(file.name)}`, {
      method: 'PATCH',
      body: { new_name: newName.trim() },
    })
    projectFiles.value = await api(`/api/manuscripts/${props.id}/files`)
  } catch (e) {
    fileError.value = e.message
  }
}

async function uploadProjectFiles(fileList) {
  if (!fileList?.length) return
  fileBusy.value = true
  fileError.value = ''
  try {
    const form = new FormData()
    for (const file of fileList) form.append('files', file)
    projectFiles.value = await apiForm(`/api/manuscripts/${props.id}/files`, form)
  } catch (e) {
    fileError.value = e.message
  } finally {
    fileBusy.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}

async function removeProjectFile(file) {
  fileError.value = ''
  try {
    await api(`/api/manuscripts/${props.id}/files/${encodeURIComponent(file.name)}`, {
      method: 'DELETE',
    })
    projectFiles.value = projectFiles.value.filter((f) => f.name !== file.name)
  } catch (e) {
    fileError.value = e.message
  }
}

async function setStyle(style) {
  try {
    citeInfo.value = await api(`/api/manuscripts/${props.id}/style`, { method: 'PUT', body: { style } })
    citationLabels.value = citeInfo.value.labels
  } catch (e) {
    reportError(e, "Couldn't change the citation style")
  }
}

function openCommentsPanel() {
  const state = view.value?.state
  commentSelection.value = state ? state.sliceDoc(state.selection.main.from, state.selection.main.to) : ''
  if (!commentFocus.value) commentFocus.value = null
  showComments.value = true
}

function closeComments() {
  showComments.value = false
  commentFocus.value = null
}

function locateQuote(quote) {
  const text = content()
  let index = text.indexOf(quote)
  if (index < 0) index = text.indexOf(quote.slice(0, 60))
  if (index < 0) {
    window.alert('That passage is no longer in the text.')
    return
  }
  closeComments()
  view.value.dispatch({
    selection: { anchor: index, head: index + Math.min(quote.length, text.length - index) },
    scrollIntoView: true,
  })
  view.value.focus()
}

function onRestored(text) {
  clearTimeout(saveTimer)
  savedContent = text
  view.value.dispatch({ changes: { from: 0, to: view.value.state.doc.length, insert: text } })
  draft.value = text
  saveState.value = ''
}

function openVersion(versionId) {
  historyInitial.value = versionId
  showSubmissions.value = false
  historyKey.value++
  showHistory.value = true
}

async function openHistory() {
  historyInitial.value = null
  if (canEdit.value && content() !== savedContent) await save()
  historyKey.value++
  showHistory.value = true
}

async function rename() {
  const name = window.prompt('Manuscript name', manuscript.value.name)
  if (!name?.trim()) return
  try {
    await api(`/api/manuscripts/${props.id}`, { method: 'PATCH', body: { name: name.trim() } })
    manuscript.value.name = name.trim()
  } catch (e) {
    reportError(e, "Couldn't rename the manuscript")
  }
}
</script>

<template>
  <div v-if="loadError" class="empty">
    <span class="glyph">⚠️</span>Couldn't load this manuscript: {{ loadError }}
    <router-link to="/">Back to your shelf</router-link>
  </div>
  <div v-if="manuscript" class="manuscript">
    <header class="ms-bar">
      <button class="btn btn-ghost btn-icon" aria-label="Back"
        @click="$router.push(manuscript.project_id ? `/projects/${manuscript.project_id}?tab=write` : '/')">←</button>
      <button class="ms-title display" title="Rename" @click="rename">{{ manuscript.name }}</button>
      <span class="badge">{{ rich ? 'Rich text' : 'LaTeX' }}</span>
      <span class="muted small save-state" aria-live="polite">
        {{ saveState === 'saved' ? 'Saved' : saveState === 'unsaved' ? 'Saving…' : saveState === 'error' ? 'Save failed' : '' }}
      </span>
      <div class="ms-actions">
        <span v-if="rich" class="muted small word-count">{{ words }} words</span>
        <button class="btn" @click="openCite">❝ Cite</button>
        <EvidencePicker :rich="rich" @insert="insertAtCursor" />
        <RelatedWorkDraft :manuscript-id="manuscript.id" :rich="rich" @insert="insertAtCursor" />
        <button class="btn" :class="{ 'panel-toggle-active': showAudit }"
          title="Check this draft before you submit it"
          @click="showAudit = true">✓ Check draft</button>
        <button class="btn" :class="{ 'panel-toggle-active': showFiles }"
          @click="showFiles = !showFiles">🗎 Files</button>
        <button class="btn" title="Version history" @click="openHistory">🕘 History</button>
        <button class="btn" title="Review comments (select text first to comment on it)"
          @click="openCommentsPanel">💬 Comments<span v-if="openComments" class="count">{{ openComments }}</span></button>
        <button class="btn" title="Where this manuscript has been submitted"
          @click="showSubmissions = true">📤 Submissions</button>
        <select v-if="rich && citationStyles.length" class="style-select"
          :value="citeInfo?.style || 'author-year'" :disabled="!canEdit"
          aria-label="Citation style" title="Citation style"
          @change="setStyle($event.target.value)">
          <option v-for="st in citationStyles" :key="st.key" :value="st.key">{{ st.label }}</option>
        </select>
        <template v-if="rich">
          <button class="btn" :disabled="exporting" @click="exportDocx">
            {{ exporting ? 'Exporting…' : '⤓ Word' }}
          </button>
          <button class="btn btn-primary" :disabled="compiling || engineMissing"
            :title="engineMissing ? 'PDF export needs a LaTeX engine on the server' : 'Export a PDF'"
            @click="compile">
            {{ compiling ? 'Making PDF…' : '⤓ PDF' }}
          </button>
        </template>
        <template v-else>
          <button class="btn" :class="{ 'panel-toggle-active': pane === 'log' }"
            @click="pane = pane === 'log' ? 'pdf' : 'log'">Log</button>
          <button class="btn btn-primary" :disabled="compiling || engineMissing" @click="compile">
            {{ compiling ? 'Compiling…' : '▸ Compile' }}
          </button>
        </template>
      </div>
    </header>
    <p v-if="canInstallEngine" class="small ms-note engine-offer">
      No LaTeX engine on this server yet.
      <button class="btn btn-primary" :disabled="installing" @click="installEngine()">
        {{ installing ? 'Installing…' : 'Install tectonic' }}
      </button>
      <span class="muted">A 20 MB download from github.com, kept in the server's data folder.</span>
      <span v-if="installError" class="error-text">{{ installError }}</span>
    </p>
    <p v-else-if="engineMissing && !rich" class="error-text small ms-note">
      No LaTeX engine on the server — install
      <a href="https://tectonic-typesetting.github.io" target="_blank" rel="noopener">tectonic</a>
      (a single binary; on Linux it also needs bubblewrap) or TeX Live, then restart ResearchShelf.
    </p>
    <p v-else-if="engineMissing && rich" class="muted small ms-note">
      PDF export needs a LaTeX engine on the server
      (<a href="https://tectonic-typesetting.github.io" target="_blank" rel="noopener">tectonic</a>
      is a single binary) — Word export works without one.
    </p>
    <p v-if="partialError" class="error-text small ms-note">{{ partialError }}</p>
    <p v-if="compileError" class="error-text small ms-note">{{ compileError }}</p>
    <p v-else-if="exportNote" class="muted small ms-note">{{ exportNote }}</p>

    <div v-if="rich" class="md-toolbar">
      <button class="btn btn-ghost tool" title="Heading" @click="prefixLines('## ')">H</button>
      <button class="btn btn-ghost tool" title="Bold" @click="wrapSelection('**')"><b>B</b></button>
      <button class="btn btn-ghost tool" title="Italic" @click="wrapSelection('*')"><i>I</i></button>
      <span class="tool-sep"></span>
      <button class="btn btn-ghost tool" title="Bulleted list" @click="prefixLines('- ')">•</button>
      <button class="btn btn-ghost tool" title="Numbered list"
        @click="prefixLines((n) => `${n}. `)">1.</button>
      <button class="btn btn-ghost tool" title="Quote" @click="prefixLines('> ')">❞</button>
      <button class="btn btn-ghost tool" title="Link" @click="insertLink">🔗</button>
      <span class="tool-sep"></span>
      <button class="btn btn-ghost tool" :class="{ 'panel-toggle-active': pane === 'preview' }"
        @click="pane = 'preview'">Preview</button>
      <button class="btn btn-ghost tool" :class="{ 'panel-toggle-active': pane === 'pdf' }"
        @click="pane = 'pdf'">PDF</button>
      <button class="btn btn-ghost tool" :class="{ 'panel-toggle-active': pane === 'log' }"
        @click="pane = 'log'">Log</button>
    </div>

    <div class="ms-body">
      <aside v-if="showFiles" class="file-rail">
        <h3 class="rail-title">Files</h3>
        <ul class="rail-list">
          <li v-if="!rich" class="rail-file rail-main"><span class="mono">main.tex</span>
            <span class="badge">editor</span></li>
          <li v-if="!rich && !projectFiles.some((f) => f.name === 'references.bib')"
            class="rail-file rail-main">
            <span class="mono">references.bib</span>
            <span class="badge" title="Generated from your libraries at compile time">auto</span>
          </li>
          <li v-for="f in projectFiles" :key="f.name" class="rail-file">
            <button class="rail-name mono" :title="`${f.name} · ${formatSize(f.size)}`"
              @click="insertForFile(f)">{{ f.name }}</button>
            <span class="rail-actions">
              <button class="btn btn-ghost btn-icon" :aria-label="`Rename ${f.name}`"
                @click="renameProjectFile(f)">✎</button>
              <button class="btn btn-ghost btn-icon" :aria-label="`Delete ${f.name}`"
                @click="removeProjectFile(f)">✕</button>
            </span>
          </li>
        </ul>
        <button class="btn rail-upload" :disabled="fileBusy" @click="fileInput?.click()">
          {{ fileBusy ? 'Uploading…' : '⤒ Upload' }}
        </button>
        <input ref="fileInput" type="file" multiple class="hidden-input"
          @change="uploadProjectFiles($event.target.files)" />
        <p v-if="fileError" class="error-text small">{{ fileError }}</p>
        <p class="muted small rail-hint">
          <template v-if="rich">
            Figures for this manuscript. Click one to place it in the text —
            it lands in the exported PDF and Word file.
          </template>
          <template v-else>
            Figures, .sty/.cls, extra .tex, or your own references.bib. Click a
            file to insert it at the cursor.
          </template>
        </p>
      </aside>
      <div ref="editorHost" class="editor-pane" :class="{ 'editor-prose': rich }"
        :style="{ flex: `${split} 1 0` }"></div>
      <SplitHandle v-model="split" label="Resize the editor and the preview" @reset="split = 0.5" />
      <div class="preview-pane" :style="{ flex: `${1 - split} 1 0` }">
        <pre v-if="pane === 'log'" class="log mono">{{ log || 'No export log yet.' }}</pre>
        <div v-else-if="rich && pane === 'preview'" class="md-preview">
          <h1 class="display">{{ manuscript.name }}</h1>
          <div v-html="previewHtml"></div>
        </div>
        <iframe v-else-if="pdfUrl" :src="pdfUrl" class="pdf-frame" title="Compiled PDF" />
        <div v-else class="empty preview-empty">
          <span class="glyph">📄</span>
          <template v-if="rich">
            Export a PDF (Ctrl/⌘-Enter) or a Word file when you're ready to
            share. Citations become a reference list automatically.
          </template>
          <template v-else>
            Compile (Ctrl/⌘-Enter) to see the PDF here. Your bibliography is
            generated from your libraries — cite with the ❝ button.
          </template>
        </div>
      </div>
      <CitationSuggestions v-if="view" :manuscript-id="id" :view="view" :rich="rich"
        @insert="insertAtCursor" />
    </div>

    <Modal v-if="showCite" title="Cite from your shelf" @close="showCite = false">
      <div class="cite-controls">
        <select v-model="citeLibrary" aria-label="Library" @change="searchCite">
          <option v-for="l in libraries" :key="l.id" :value="l.id">{{ l.name }}</option>
        </select>
        <input
          v-model="citeQuery" type="search" placeholder="Search title, author, full text…"
          @input="searchCite"
        />
      </div>
      <ul class="cite-list">
        <li v-for="p in citeResults" :key="p.id">
          <button class="cite-row" @click="insertCite(p)">
            <span class="cite-title">{{ p.title }} <span v-if="p.retracted" class="badge retracted" title="Marked as retracted: verify before citing">Retracted</span></span>
            <span class="muted small">{{ p.authors.slice(0, 2).join(', ') }}
              <template v-if="p.year"> · {{ p.year }}</template>
              · <span class="mono">{{ citekeys[p.id] }}</span></span>
          </button>
        </li>
      </ul>
      <p v-if="!citeResults.length" class="muted small">No matches in this library.</p>
    </Modal>

    <ManuscriptAudit v-if="showAudit" :id="id" @close="showAudit = false" />

    <Modal v-if="showHistory" title="Version history" wide @close="showHistory = false">
      <ManuscriptHistory
        :key="historyKey" :manuscript-id="manuscript.id" :current="draft"
        :initial-id="historyInitial"
        :can-edit="canEdit" :can-delete="isOwner" @restored="onRestored"
      />
    </Modal>
    <Modal v-if="showComments" title="Review comments" @close="closeComments">
      <ManuscriptComments
        :manuscript-id="manuscript.id" :selection="commentSelection" :focus="commentFocus"
        @locate="locateQuote" @count="openComments = $event"
      />
    </Modal>
    <Modal v-if="showSubmissions" title="Submissions & peer review" wide
      @close="showSubmissions = false">
      <SubmissionTracker :manuscript-id="manuscript.id" :can-edit="canEdit"
        @open-version="openVersion" />
    </Modal>
  </div>
</template>

<style scoped>
.manuscript {
  height: 100dvh;
  display: flex;
  flex-direction: column;
  background: var(--surface-2);
}
.ms-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  padding-top: calc(8px + env(safe-area-inset-top));
  background: var(--bg);
  border-bottom: 1px solid var(--border);
  flex: none;
  flex-wrap: wrap;
}
.ms-title {
  min-width: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ms-title:hover { text-decoration: underline; }
.save-state { flex: 1; }
.ms-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.word-count { white-space: nowrap; }
.count {
  margin-left: 6px; font-size: 11px; padding: 0 6px; border-radius: 999px;
  background: var(--accent); color: var(--accent-contrast, #fff);
}
.style-select { max-width: 170px; }
.panel-toggle-active { color: var(--accent-text); background: var(--accent-soft); }
.ms-note { padding: 8px 14px; background: var(--bg); }
.engine-offer { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }

.md-toolbar {
  display: flex;
  align-items: center;
  gap: 2px;
  flex: none;
  flex-wrap: wrap;
  padding: 4px 10px;
  background: var(--bg);
  border-bottom: 1px solid var(--border);
}
.md-toolbar .tool { min-width: 30px; padding: 3px 8px; font-size: 13px; }
.tool-sep { width: 1px; height: 18px; margin: 0 6px; background: var(--border); }

.ms-body { flex: 1; display: flex; min-height: 0; }
.editor-pane {
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: var(--surface);
}
.editor-pane :deep(.cm-editor) { height: 100%; }
.editor-prose :deep(.cm-content) { max-width: 46em; }
.preview-pane { flex: 1; min-width: 0; min-height: 0; display: flex; }
.pdf-frame { width: 100%; height: 100%; border: 0; }
.preview-empty { margin: auto; max-width: 380px; line-height: 1.6; }
.log {
  flex: 1;
  overflow: auto;
  padding: 14px;
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
}

.md-preview {
  flex: 1;
  overflow-y: auto;
  padding: 28px 32px 60px;
  line-height: 1.7;
  color: var(--text);
  background: var(--surface);
}
.md-preview > div { max-width: 42em; }
.md-preview h1 { font-size: 24px; margin-bottom: 18px; }
.md-preview :deep(h2) { font-size: 19px; margin: 22px 0 8px; }
.md-preview :deep(h3) { font-size: 16px; margin: 18px 0 6px; }
.md-preview :deep(h4),
.md-preview :deep(h5),
.md-preview :deep(h6) { font-size: 14.5px; margin: 16px 0 6px; }
.md-preview :deep(p) { margin: 0 0 12px; }
.md-preview :deep(ul),
.md-preview :deep(ol) { margin: 0 0 12px 1.3em; }
.md-preview :deep(li) { margin-bottom: 4px; }
.md-preview :deep(blockquote) {
  margin: 0 0 12px;
  padding: 4px 14px;
  border-left: 3px solid var(--border);
  color: var(--text-2);
}
.md-preview :deep(hr) { border: 0; border-top: 1px solid var(--border); margin: 20px 0; }
.md-preview :deep(code) {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.9em;
  padding: 1px 4px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}
.md-preview :deep(.md-code) {
  overflow-x: auto;
  padding: 10px 12px;
  margin: 0 0 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  font-size: 12.5px;
}
.md-preview :deep(.md-cite) { color: var(--accent-text); }
.md-preview :deep(.md-cite-unknown) { color: var(--text-2); text-decoration: underline dotted; }
.md-preview :deep(.md-figure) {
  display: inline-block;
  padding: 2px 8px;
  border: 1px dashed var(--border);
  border-radius: var(--radius-sm);
  color: var(--text-2);
  font-size: 13px;
}
@media (max-width: 800px) {
  .ms-actions { flex-basis: 100%; justify-content: flex-start; }
  .ms-body { flex-direction: column; }
}

.file-rail {
  width: 200px;
  flex: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  background: var(--bg);
  border-right: 1px solid var(--border);
  overflow-y: auto;
}
.rail-title { font-size: 11.5px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-2); }
.rail-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.rail-file { display: flex; align-items: center; justify-content: space-between; gap: 6px; min-width: 0; font-size: 12.5px; }
.rail-main { padding: 3px 0; color: var(--text-2); }
.rail-name {
  color: var(--text);
  text-align: left;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
  font-size: 12.5px;
  padding: 3px 0;
}
.rail-name:hover { color: var(--accent-text); }
.rail-actions { display: flex; flex: none; }
.rail-actions .btn-icon { min-height: 22px; min-width: 22px; padding: 1px; font-size: 10px; }
.rail-upload { margin-top: 4px; }
.rail-hint { line-height: 1.5; }
@media (max-width: 800px) {
  .file-rail { width: 100%; border-right: 0; border-bottom: 1px solid var(--border); max-height: 30dvh; }
}
.hidden-input { display: none; }

.cite-controls { display: flex; gap: 8px; margin-bottom: 12px; }
.cite-controls select { width: 160px; flex: none; }
.cite-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 6px; max-height: 50vh; overflow-y: auto; }
.cite-row {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  text-align: left;
  padding: 9px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--text);
}
.cite-row:hover { border-color: var(--accent); }
.cite-title { font-weight: 550; }
</style>

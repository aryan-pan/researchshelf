<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { EditorView, basicSetup } from 'codemirror'
import { EditorState } from '@codemirror/state'
import { StreamLanguage } from '@codemirror/language'
import { keymap } from '@codemirror/view'
import { stex } from '@codemirror/legacy-modes/mode/stex'
import { api } from '../api.js'
import Modal from '../components/Modal.vue'

const props = defineProps({ id: String })

const manuscript = ref(null)
const saveState = ref('')
const compiling = ref(false)
const compileError = ref('')
const log = ref('')
const showLog = ref(false)
const pdfUrl = ref('')
const showCite = ref(false)
const citeQuery = ref('')
const citeLibrary = ref('')
const libraries = ref([])
const citeResults = ref([])
const citekeys = ref({})
const editorHost = ref(null)
const view = shallowRef(null)
const showFiles = ref(window.innerWidth > 1000)
const projectFiles = ref([])
const fileInput = ref(null)
const fileBusy = ref(false)
const fileError = ref('')

let saveTimer = null
let savedContent = ''
let jobTimer = null

const engineMissing = computed(() => manuscript.value && !manuscript.value.engine)

onMounted(async () => {
  manuscript.value = await api(`/api/manuscripts/${props.id}`)
  savedContent = manuscript.value.content
  await nextTick() // the v-if template (and the editor host) render now
  view.value = new EditorView({
    parent: editorHost.value,
    state: EditorState.create({
      doc: manuscript.value.content,
      extensions: [
        basicSetup,
        StreamLanguage.define(stex),
        keymap.of([{ key: 'Mod-Enter', run: () => (compile(), true) }]),
        EditorView.lineWrapping,
        EditorView.updateListener.of((update) => {
          if (update.docChanged) onEdit()
        }),
        EditorView.theme({
          '&': { height: '100%', fontSize: '13.5px' },
          '.cm-scroller': { fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace' },
        }),
      ],
    }),
  })
  if (manuscript.value.has_pdf) await loadPdf()
  projectFiles.value = await api(`/api/manuscripts/${props.id}/files`)
  citekeys.value = await api('/api/manuscripts/citekeys')
  libraries.value = await api('/api/libraries')
  if (libraries.value.length) citeLibrary.value = libraries.value[0].id
})

onBeforeUnmount(() => {
  clearTimeout(saveTimer)
  clearInterval(jobTimer)
  if (content() !== savedContent) save()
  if (pdfUrl.value) URL.revokeObjectURL(pdfUrl.value)
  view.value?.destroy()
})

function content() {
  return view.value ? view.value.state.doc.toString() : ''
}

function onEdit() {
  saveState.value = 'unsaved'
  clearTimeout(saveTimer)
  saveTimer = setTimeout(save, 900)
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
  if (compiling.value) return
  compiling.value = true
  compileError.value = ''
  await save()
  try {
    const job = await api(`/api/manuscripts/${props.id}/compile`, { method: 'POST' })
    jobTimer = setInterval(async () => {
      const current = await api(`/api/jobs/${job.id}`).catch(() => null)
      if (!current || current.status === 'running') return
      clearInterval(jobTimer)
      compiling.value = false
      if (current.status === 'failed') {
        compileError.value = current.error
        return
      }
      log.value = current.report.log_tail
      if (current.report.ok) {
        showLog.value = false
        await loadPdf()
      } else if (current.report.missing_files?.length) {
        compileError.value =
          `Missing on the server: ${current.report.missing_files.join(', ')}. ` +
          'Upload missing files with the Files button; for LaTeX packages, ' +
          'install them on the server (tlmgr install <name>) or use tectonic, ' +
          'which fetches packages automatically.'
        showLog.value = true
      } else {
        compileError.value = 'Compile failed — see the log.'
        showLog.value = true
      }
    }, 1200)
  } catch (e) {
    compileError.value = e.message
    compiling.value = false
  }
}

async function loadPdf() {
  const resp = await fetch(`/api/manuscripts/${props.id}/pdf`, {
    headers: { Authorization: `Bearer ${localStorage.getItem('rs_token')}` },
  })
  if (!resp.ok) return
  if (pdfUrl.value) URL.revokeObjectURL(pdfUrl.value)
  pdfUrl.value = URL.createObjectURL(await resp.blob())
}

async function searchCite() {
  if (!citeLibrary.value) return
  const q = citeQuery.value ? `?q=${encodeURIComponent(citeQuery.value)}` : ''
  citeResults.value = (await api(`/api/libraries/${citeLibrary.value}/papers${q}`)).slice(0, 12)
}

function openCite() {
  showCite.value = true
  searchCite()
}

function insertCite(paper) {
  const key = citekeys.value[paper.id]
  if (!key) return
  const insert = `\\cite{${key}}`
  const range = view.value.state.selection.main
  view.value.dispatch({
    changes: { from: range.from, to: range.to, insert },
    selection: { anchor: range.from + insert.length },
  })
  showCite.value = false
  view.value.focus()
}

function insertAtCursor(text) {
  const range = view.value.state.selection.main
  view.value.dispatch({
    changes: { from: range.from, to: range.to, insert: text },
    selection: { anchor: range.from + text.length },
  })
  view.value.focus()
}

function insertForFile(file) {
  const stem = file.name.replace(/\.[^.]+$/, '')
  const ext = file.name.split('.').pop().toLowerCase()
  if (['png', 'jpg', 'jpeg', 'pdf', 'eps'].includes(ext)) {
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
    const resp = await fetch(`/api/manuscripts/${props.id}/files`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${localStorage.getItem('rs_token')}` },
      body: form,
    })
    if (!resp.ok) throw new Error((await resp.json()).detail || 'Upload failed')
    projectFiles.value = await resp.json()
  } catch (e) {
    fileError.value = e.message
  } finally {
    fileBusy.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}

async function removeProjectFile(file) {
  await api(`/api/manuscripts/${props.id}/files/${encodeURIComponent(file.name)}`, {
    method: 'DELETE',
  })
  projectFiles.value = projectFiles.value.filter((f) => f.name !== file.name)
}

function formatSize(bytes) {
  if (bytes >= 1 << 20) return `${(bytes / (1 << 20)).toFixed(1)} MB`
  if (bytes >= 1 << 10) return `${Math.round(bytes / (1 << 10))} KB`
  return `${bytes} B`
}

async function rename() {
  const name = window.prompt('Manuscript name', manuscript.value.name)
  if (name?.trim()) {
    await api(`/api/manuscripts/${props.id}`, { method: 'PATCH', body: { name: name.trim() } })
    manuscript.value.name = name.trim()
  }
}
</script>

<template>
  <div v-if="manuscript" class="manuscript">
    <header class="ms-bar">
      <button class="btn btn-ghost btn-icon" aria-label="Back"
        @click="$router.push(manuscript.project_id ? `/projects/${manuscript.project_id}?tab=write` : '/')">←</button>
      <button class="ms-title display" title="Rename" @click="rename">{{ manuscript.name }}</button>
      <span class="muted small save-state" aria-live="polite">
        {{ saveState === 'saved' ? 'Saved' : saveState === 'unsaved' ? 'Saving…' : saveState === 'error' ? 'Save failed' : '' }}
      </span>
      <div class="ms-actions">
        <button class="btn" @click="openCite">❝ Cite</button>
        <button class="btn" :class="{ 'panel-toggle-active': showFiles }"
          @click="showFiles = !showFiles">🗎 Files</button>
        <button class="btn" :class="{ 'panel-toggle-active': showLog }" @click="showLog = !showLog">Log</button>
        <button class="btn btn-primary" :disabled="compiling || engineMissing" @click="compile">
          {{ compiling ? 'Compiling…' : '▸ Compile' }}
        </button>
      </div>
    </header>
    <p v-if="engineMissing" class="error-text small ms-note">
      No LaTeX engine on the server — install
      <a href="https://tectonic-typesetting.github.io" target="_blank" rel="noopener">tectonic</a>
      (single binary) or TeX Live, then restart ResearchShelf.
    </p>
    <p v-else-if="compileError" class="error-text small ms-note">{{ compileError }}</p>

    <div class="ms-body">
      <aside v-if="showFiles" class="file-rail">
        <h3 class="rail-title">Files</h3>
        <ul class="rail-list">
          <li class="rail-file rail-main"><span class="mono">main.tex</span>
            <span class="badge">editor</span></li>
          <li v-if="!projectFiles.some((f) => f.name === 'references.bib')"
            class="rail-file rail-main">
            <span class="mono">references.bib</span>
            <span class="badge" title="Generated from your libraries at compile time">auto</span>
          </li>
          <li v-for="f in projectFiles" :key="f.name" class="rail-file">
            <button class="rail-name mono" :title="'Insert reference to ' + f.name"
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
          Figures, .sty/.cls, extra .tex, or your own references.bib. Click a
          file to insert it at the cursor.
        </p>
      </aside>
      <div ref="editorHost" class="editor-pane"></div>
      <div class="preview-pane">
        <pre v-if="showLog" class="log mono">{{ log || 'No compile log yet.' }}</pre>
        <iframe v-else-if="pdfUrl" :src="pdfUrl" class="pdf-frame" title="Compiled PDF" />
        <div v-else class="empty preview-empty">
          <span class="glyph">📄</span>
          Compile (Ctrl/⌘-Enter) to see the PDF here. Your bibliography is
          generated from your libraries — cite with the ❝ button.
        </div>
      </div>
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
            <span class="cite-title">{{ p.title }}</span>
            <span class="muted small">{{ p.authors.slice(0, 2).join(', ') }}
              <template v-if="p.year"> · {{ p.year }}</template>
              · <span class="mono">{{ citekeys[p.id] }}</span></span>
          </button>
        </li>
      </ul>
      <p v-if="!citeResults.length" class="muted small">No matches in this library.</p>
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
}
.ms-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ms-title:hover { text-decoration: underline; }
.save-state { flex: 1; }
.ms-actions { display: flex; gap: 8px; flex: none; }
.panel-toggle-active { color: var(--accent-text); background: var(--accent-soft); }
.ms-note { padding: 8px 14px; background: var(--bg); }

.ms-body { flex: 1; display: flex; min-height: 0; }
.editor-pane {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  background: var(--surface);
  border-right: 1px solid var(--border);
}
.editor-pane :deep(.cm-editor) { height: 100%; }
.preview-pane { flex: 1; min-width: 0; display: flex; }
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
@media (max-width: 800px) {
  .ms-body { flex-direction: column; }
  .editor-pane { border-right: 0; border-bottom: 1px solid var(--border); }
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

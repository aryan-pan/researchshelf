<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { api, downloadText } from '../api.js'
import { renderMarkdown } from '../markdown.js'

const route = useRoute()
const router = useRouter()

const KINDS = [
  { id: 'note', label: 'Note', template: '' },
  { id: 'reading', label: 'Reading log', template: '## Read\n\n- \n\n## Takeaways\n\n- \n\n## Questions\n\n- \n' },
  { id: 'experiment', label: 'Experiment', template: '## Hypothesis\n\n\n## Setup\n\n\n## Results\n\n\n## Next steps\n\n- \n' },
  { id: 'meeting', label: 'Meeting', template: '**Attendees:** \n\n## Agenda\n\n- \n\n## Notes\n\n\n## Action items\n\n- [ ] \n' },
  { id: 'idea', label: 'Idea', template: '## The idea\n\n\n## Why it might work\n\n\n## What would test it\n\n' },
]
const kindLabel = (id) => KINDS.find((k) => k.id === id)?.label || 'Note'

const entries = ref([])
const projects = ref([])
const loadError = ref('')
const scope = ref(route.query.project ? `project:${route.query.project}` : 'all')
const query = ref('')
const selectedId = ref(null)
const draft = ref(null) // the entry being edited (a copy)
const status = ref('') // '', 'saving', 'saved', 'error'
const saveError = ref('')
const preview = ref(false)
const body = ref(null)
let saveTimer = null
const savedSnapshot = ref('')

const writableProjects = computed(() =>
  projects.value.filter((p) => p.my_role === 'owner' || p.my_role === 'editor'),
)
const canDelete = computed(() =>
  Boolean(draft.value?.can_edit ||
    projects.value.some((p) => p.id === draft.value?.project_id && p.my_role === 'owner')),
)
const readOnly = computed(() => draft.value && draft.value.id && !draft.value.can_edit)

function today() {
  const d = new Date()
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

function snapshot(e) {
  return JSON.stringify([e.title, e.body_md, e.kind, e.entry_date, e.project_id || null])
}

const dirty = computed(() => draft.value && snapshot(draft.value) !== savedSnapshot.value)

function listParams() {
  const params = new URLSearchParams()
  if (scope.value.startsWith('project:')) params.set('project_id', scope.value.slice(8))
  else if (scope.value !== 'all') params.set('scope', scope.value)
  if (query.value.trim()) params.set('q', query.value.trim())
  return params
}

let listRequest = 0
async function loadEntries() {
  const request = ++listRequest
  try {
    const result = await api(`/api/notebook?${listParams()}`)
    if (request === listRequest) entries.value = result
    loadError.value = ''
  } catch (e) {
    loadError.value = e.message
  }
}

function open(entry) {
  flush()
  selectedId.value = entry.id
  draft.value = { ...entry }
  savedSnapshot.value = snapshot(entry)
  preview.value = !entry.can_edit
  status.value = ''
  router.replace({ query: { ...route.query, entry: entry.id, new: undefined, paper: undefined } })
}

async function openById(id) {
  const known = entries.value.find((e) => e.id === id)
  if (known) return open(known)
  try {
    open(await api(`/api/notebook/${id}`))
  } catch (e) {
    loadError.value = e.message
  }
}

function startNew({ projectId = null, paper = null } = {}) {
  flush()
  const kind = paper ? 'reading' : 'note'
  let text = KINDS.find((k) => k.id === kind).template
  if (paper) text = `[${paper.title}](/papers/${paper.id})\n\n` + text
  selectedId.value = null
  draft.value = {
    id: null, title: '', body_md: text, kind, entry_date: today(),
    project_id: projectId, can_edit: true, papers: [],
  }
  savedSnapshot.value = snapshot({ ...draft.value, body_md: text })
  preview.value = false
  status.value = ''
  nextTick(() => document.getElementById('nb-title')?.focus())
}

function pickKind(kind) {
  const d = draft.value
  const current = KINDS.find((k) => k.id === d.kind)
  // Swap in the new template only while the body is still the untouched old one.
  if (!d.body_md.trim() || d.body_md === current?.template) {
    d.body_md = KINDS.find((k) => k.id === kind).template
  }
  d.kind = kind
}

function scheduleSave() {
  if (!draft.value || readOnly.value) return
  clearTimeout(saveTimer)
  saveTimer = setTimeout(save, 900)
}

function flush() {
  if (saveTimer) {
    clearTimeout(saveTimer)
    saveTimer = null
    save()
  }
}

const saving = new WeakMap()

function save() {
  saveTimer = null
  const d = draft.value
  if (!d || readOnly.value) return
  const pending = saving.get(d)
  if (pending) {
    pending.again = true
    return pending.promise
  }
  if (!dirty.value) return
  const task = { again: false }
  saving.set(d, task)
  task.promise = saveDraft(d, task).finally(() => saving.delete(d))
  return task.promise
}

async function saveDraft(d, task) {
  if (!d.id && !d.title.trim() && !d.body_md.trim()) return
  const payload = {
    title: d.title, body_md: d.body_md, kind: d.kind,
    entry_date: d.entry_date || today(), project_id: d.project_id || 0,
  }
  const sent = snapshot(d)
  if (draft.value === d) status.value = 'saving'
  try {
    const result = d.id
      ? await api(`/api/notebook/${d.id}`, { method: 'PATCH', body: payload })
      : await api('/api/notebook', {
          method: 'POST', body: { ...payload, project_id: d.project_id || null },
        })
    d.id = result.id
    if (draft.value === d) {
      savedSnapshot.value = sent
      d.papers = result.papers
      d.project_name = result.project_name
      d.author_name = result.author_name
      selectedId.value = result.id
      router.replace({ query: { ...route.query, entry: result.id, new: undefined, paper: undefined } })
    }
    const index = entries.value.findIndex((e) => e.id === result.id)
    if (index >= 0) entries.value[index] = result
    else entries.value.unshift(result)
    if (task.again && snapshot(d) !== sent) {
      task.again = false
      return saveDraft(d, task)
    }
    if (draft.value !== d) return
    status.value = dirty.value ? '' : 'saved'
    saveError.value = ''
  } catch (e) {
    if (draft.value !== d) return
    status.value = 'error'
    saveError.value = e.message
  }
}

async function remove() {
  const d = draft.value
  if (!d?.id || !confirm('Delete this entry? This cannot be undone.')) return
  try {
    await api(`/api/notebook/${d.id}`, { method: 'DELETE' })
    entries.value = entries.value.filter((e) => e.id !== d.id)
    draft.value = null
    selectedId.value = null
    savedSnapshot.value = ''
    router.replace({ query: {} })
  } catch (e) {
    saveError.value = e.message
  }
}

// --- Linking papers -------------------------------------------------------
const linkQuery = ref('')
const linkResults = ref([])
const showLink = ref(false)
let linkTimer = null

watch(linkQuery, (q) => {
  clearTimeout(linkTimer)
  if (q.trim().length < 2) {
    linkResults.value = []
    return
  }
  linkTimer = setTimeout(async () => {
    const hits = await api(`/api/search/mine?q=${encodeURIComponent(q.trim())}`).catch(() => [])
    linkResults.value = hits.filter((h) => h.kind === 'paper').slice(0, 8)
  }, 250)
})

function insertLink(hit) {
  const el = body.value
  const text = `[${hit.title.replace(/[[\]]/g, '')}](/papers/${hit.id})`
  const d = draft.value
  const at = el ? el.selectionStart : d.body_md.length
  const end = el ? el.selectionEnd : at
  d.body_md = d.body_md.slice(0, at) + text + d.body_md.slice(end)
  showLink.value = false
  linkQuery.value = ''
  scheduleSave()
  nextTick(() => {
    if (!el) return
    el.focus()
    el.selectionStart = el.selectionEnd = at + text.length
  })
}

function onPreviewClick(event) {
  const link = event.target.closest('a')
  const href = link?.getAttribute('href')
  if (href && href.startsWith('/')) {
    event.preventDefault()
    router.push(href)
  }
}

function onKey(event) {
  if ((event.metaKey || event.ctrlKey) && event.key === 's') {
    event.preventDefault()
    clearTimeout(saveTimer)
    save()
  }
}

function exportMarkdown() {
  downloadText(`/api/notebook/export.md?${listParams()}`, 'notebook.md')
}

watch(scope, () => {
  router.replace({ query: { ...route.query, project: scope.value.startsWith('project:') ? scope.value.slice(8) : undefined } })
  loadEntries()
})
let searchTimer = null
watch(query, () => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(loadEntries, 250)
})

function beforeUnload(event) {
  if (dirty.value) {
    flush()
    event.preventDefault()
  }
}

onMounted(async () => {
  window.addEventListener('beforeunload', beforeUnload)
  projects.value = await api('/api/projects').catch(() => [])
  await loadEntries()
  const { entry, new: isNew, paper, project } = route.query
  if (entry) await openById(Number(entry))
  else if (isNew) {
    let paperRef = null
    if (paper) {
      const p = await api(`/api/papers/${paper}`).catch(() => null)
      if (p) paperRef = { id: p.id, title: p.title }
    }
    const projectId = project && writableProjects.value.some((p) => String(p.id) === String(project))
      ? Number(project) : null
    startNew({ projectId, paper: paperRef })
  }
})

watch(() => route.query.entry, (entry) => {
  if (entry && Number(entry) !== draft.value?.id) openById(Number(entry))
})

onBeforeRouteLeave(() => {
  flush()
})
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', beforeUnload)
  flush()
})

const groups = computed(() => {
  const out = []
  for (const e of entries.value) {
    const month = e.entry_date.slice(0, 7)
    let group = out[out.length - 1]
    if (!group || group.month !== month) {
      const [y, m] = month.split('-').map(Number)
      group = {
        month,
        label: new Date(y, m - 1, 1).toLocaleDateString(undefined, { month: 'long', year: 'numeric' }),
        entries: [],
      }
      out.push(group)
    }
    group.entries.push(e)
  }
  return out
})
</script>

<template>
  <div class="notebook" :class="{ editing: draft }">
    <aside class="nb-side">
      <div class="nb-side-head">
        <h1 class="display">Notebook</h1>
        <button class="btn btn-primary" @click="startNew({ projectId: scope.startsWith('project:') && writableProjects.some((p) => `project:${p.id}` === scope) ? Number(scope.slice(8)) : null })">+ New entry</button>
      </div>
      <input v-model="query" type="search" placeholder="Search the notebook…" aria-label="Search the notebook" />
      <div class="nb-filters">
        <select v-model="scope" aria-label="Which entries">
          <option value="all">Everything I can read</option>
          <option value="mine">Written by me</option>
          <option value="private">Private</option>
          <optgroup v-if="projects.length" label="Projects">
            <option v-for="p in projects" :key="p.id" :value="`project:${p.id}`">{{ p.name }}</option>
          </optgroup>
        </select>
        <button class="btn btn-ghost" title="Download these entries as Markdown" @click="exportMarkdown">↓ .md</button>
      </div>
      <p v-if="loadError" class="error-text small">{{ loadError }}</p>
      <div v-if="!entries.length && !loadError" class="empty-side muted small">
        <template v-if="query">No entries match.</template>
        <template v-else>
          Keep a dated log of what you read, ran, decided and wondered.
          Link papers with “Link paper”; entries in a project are shared with
          its members.
        </template>
      </div>
      <nav class="nb-list" aria-label="Notebook entries">
        <section v-for="g in groups" :key="g.month">
          <h2 class="nb-month muted">{{ g.label }}</h2>
          <button
            v-for="e in g.entries" :key="e.id" class="nb-item"
            :class="{ active: e.id === selectedId }" @click="open(e)"
          >
            <span class="nb-item-title">{{ e.title || kindLabel(e.kind) }}</span>
            <span class="muted small">
              {{ e.entry_date.slice(5) }} · {{ kindLabel(e.kind) }}
              <template v-if="e.project_name"> · {{ e.project_name }}</template>
              <template v-if="!e.can_edit"> · {{ e.author_name }}</template>
            </span>
          </button>
        </section>
      </nav>
    </aside>

    <section v-if="draft" class="nb-editor card" @keydown="onKey">
      <button class="btn btn-ghost back-btn" @click="flush(); draft = null; selectedId = null">← All entries</button>
      <div class="nb-meta">
        <input
          id="nb-title" v-model="draft.title" class="nb-title-input display" placeholder="Untitled"
          aria-label="Title" :readonly="readOnly" @input="scheduleSave"
        />
        <div class="nb-meta-row">
          <input v-model="draft.entry_date" type="date" aria-label="Date" :readonly="readOnly" @change="scheduleSave" />
          <select :value="draft.kind" aria-label="Kind" :disabled="readOnly" @change="pickKind($event.target.value); scheduleSave()">
            <option v-for="k in KINDS" :key="k.id" :value="k.id">{{ k.label }}</option>
          </select>
          <select
            v-model="draft.project_id" aria-label="Shared with" :disabled="readOnly"
            @change="scheduleSave"
          >
            <option :value="null">Private</option>
            <option v-for="p in writableProjects" :key="p.id" :value="p.id">Shared: {{ p.name }}</option>
            <option
              v-if="draft.project_id && !writableProjects.some((p) => p.id === draft.project_id)"
              :value="draft.project_id"
            >Shared: {{ draft.project_name }}</option>
          </select>
        </div>
      </div>

      <div class="nb-toolbar">
        <div class="chips">
          <button class="chip" :class="{ active: !preview }" :disabled="readOnly" @click="preview = false">Write</button>
          <button class="chip" :class="{ active: preview }" @click="preview = true">Preview</button>
        </div>
        <div v-if="!readOnly && !preview" class="link-wrap">
          <button class="btn btn-ghost" @click="showLink = !showLink">🔗 Link paper</button>
          <div v-if="showLink" class="link-pop card">
            <input v-model="linkQuery" placeholder="Search your papers…" aria-label="Search papers to link" autofocus />
            <button v-for="h in linkResults" :key="h.id" class="link-hit" @click="insertLink(h)">
              <span>{{ h.title }}</span>
              <span class="muted small">{{ h.subtitle }}</span>
            </button>
            <p v-if="linkQuery.length >= 2 && !linkResults.length" class="muted small">No papers match.</p>
          </div>
        </div>
        <span class="nb-status small muted" aria-live="polite">
          <template v-if="readOnly">Written by {{ draft.author_name }} — read only</template>
          <template v-else-if="status === 'saving'">Saving…</template>
          <template v-else-if="status === 'error'"><span class="error-text">Not saved: {{ saveError }}</span></template>
          <template v-else-if="dirty">Unsaved</template>
          <template v-else-if="status === 'saved'">Saved</template>
        </span>
      </div>

      <textarea
        v-if="!preview" ref="body" v-model="draft.body_md" class="nb-body mono"
        placeholder="Markdown. **bold**, _italic_, - lists, ## headings, [links](https://…)."
        aria-label="Entry text" @input="scheduleSave"
      ></textarea>
      <!-- renderMarkdown escapes everything before inserting markup. -->
      <div v-else class="nb-preview md" @click="onPreviewClick" v-html="renderMarkdown(draft.body_md) || '<p class=muted>Nothing written yet.</p>'"></div>

      <div class="nb-foot">
        <div v-if="draft.papers?.length" class="nb-papers small">
          <span class="muted">Linked:</span>
          <router-link v-for="p in draft.papers" :key="p.id" :to="`/papers/${p.id}`" class="badge">{{ p.title }}</router-link>
        </div>
        <button v-if="draft.id && canDelete" class="btn btn-ghost danger-text" @click="remove">Delete</button>
      </div>
    </section>
    <section v-else class="nb-editor nb-placeholder muted">
      Pick an entry, or start a new one.
    </section>
  </div>
</template>

<style scoped>
.notebook {
  display: grid; grid-template-columns: minmax(240px, 320px) minmax(0, 1fr); gap: 20px;
  align-items: start;
}
.nb-side { display: flex; flex-direction: column; gap: 10px; position: sticky; top: 76px; max-height: calc(100vh - 96px); }
.nb-side-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.nb-side-head h1 { margin: 0; font-size: 1.6rem; }
.nb-filters { display: flex; gap: 6px; }
.nb-filters select { flex: 1; min-width: 0; }
.nb-list { overflow-y: auto; display: flex; flex-direction: column; gap: 8px; padding-right: 4px; }
.nb-month { font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.06em; margin: 8px 0 4px; }
.nb-item {
  display: flex; flex-direction: column; align-items: flex-start; gap: 1px; width: 100%;
  text-align: left; padding: 8px 10px; border-radius: 8px; border: 1px solid transparent;
  background: none; color: inherit; cursor: pointer; font: inherit;
}
.nb-item:hover { background: var(--surface-2, var(--surface)); }
.nb-item.active { background: var(--accent-soft); border-color: var(--accent); }
.nb-item-title { font-weight: 600; overflow-wrap: anywhere; }
.empty-side { padding: 8px 2px; line-height: 1.5; }

.nb-editor { padding: 18px 20px; display: flex; flex-direction: column; gap: 12px; min-height: 70vh; }
.nb-placeholder { align-items: center; justify-content: center; border: 1px dashed var(--border); border-radius: 12px; }
.back-btn { display: none; align-self: flex-start; }
.nb-title-input {
  width: 100%; font-size: 1.5rem; border: none; background: transparent; padding: 2px 0;
  color: var(--text); outline: none;
}
.nb-meta-row { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; }
.nb-meta-row > * { width: auto; }
.nb-toolbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.nb-status { margin-left: auto; }
.link-wrap { position: relative; }
.link-pop {
  position: absolute; z-index: 20; top: calc(100% + 4px); left: 0; width: min(420px, 80vw);
  padding: 8px; display: flex; flex-direction: column; gap: 4px; box-shadow: var(--shadow, 0 8px 24px rgba(0,0,0,.12));
}
.link-hit {
  display: flex; flex-direction: column; align-items: flex-start; text-align: left; gap: 1px;
  padding: 6px 8px; border: none; background: none; border-radius: 6px; cursor: pointer; color: inherit; font: inherit;
}
.link-hit:hover { background: var(--accent-soft); }
.nb-body { flex: 1; min-height: 50vh; width: 100%; resize: vertical; line-height: 1.55; font-size: 0.92rem; }
.nb-preview { flex: 1; min-height: 50vh; line-height: 1.6; overflow-wrap: anywhere; }
.nb-foot { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.nb-papers { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.nb-papers .badge { text-decoration: none; max-width: 22rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.danger-text { color: var(--danger); }

@media (max-width: 800px) {
  .notebook { grid-template-columns: 1fr; }
  .nb-side { position: static; max-height: none; }
  .notebook.editing .nb-side { display: none; }
  .notebook:not(.editing) .nb-editor { display: none; }
  .back-btn { display: inline-flex; }
}
</style>

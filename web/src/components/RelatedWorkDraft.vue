<script setup>
import { computed, ref } from 'vue'
import { api, currentUser, pollJob } from '../api.js'
import Modal from './Modal.vue'

const props = defineProps({ manuscriptId: { type: Number, required: true }, rich: Boolean })
const emit = defineEmits(['insert'])

const open = ref(false)
const status = ref(null)
const loading = ref(false)
const loadError = ref('')
const selected = ref(new Set())
const instruction = ref('')
const running = ref(false)
const runError = ref('')
const report = ref(null)

// Each open (and each run) gets a token; a stale poll stops itself.
let session = 0

const cited = computed(() => (status.value?.papers || []).filter((p) => p.cited))
const uncited = computed(() => (status.value?.papers || []).filter((p) => !p.cited))
const selectedCount = computed(() => selected.value.size)

// \cite-family commands and [@key] groups — the only citations a grounded draft keeps.
const CITE_RE = /(\\(?:[Cc]ite[a-z]*|nocite)\*?(?:\[[^\]]*\])*\{[^}]*\}|\[@[^\]]+\])/g

const segments = computed(() => {
  const text = report.value?.text || ''
  // split() with a capturing group alternates text, citation, text, …
  return text
    .split(CITE_RE)
    .map((part, i) => ({ text: part, cite: i % 2 === 1 }))
    .filter((seg) => seg.text !== '')
})

async function openDialog() {
  const mine = ++session
  open.value = true
  loading.value = true
  loadError.value = ''
  report.value = null
  runError.value = ''
  try {
    const data = await api(`/api/manuscripts/${props.manuscriptId}/draft-related-work`)
    if (mine !== session) return
    status.value = data
    const preset = data.papers.filter((p) => p.cited)
    selected.value = new Set(preset.map((p) => p.paper_id))
  } catch (e) {
    if (mine === session) loadError.value = e.message
  } finally {
    if (mine === session) loading.value = false
  }
}

function close() {
  session++
  open.value = false
  running.value = false
}

function toggle(paperId) {
  const next = new Set(selected.value)
  if (next.has(paperId)) next.delete(paperId)
  else next.add(paperId)
  selected.value = next
}

async function run() {
  const mine = ++session
  running.value = true
  runError.value = ''
  report.value = null
  try {
    const job = await api(`/api/manuscripts/${props.manuscriptId}/draft-related-work`, {
      method: 'POST',
      body: { paper_ids: [...selected.value], instruction: instruction.value.trim() },
    })
    const result = await pollJob(job, 1500, () => mine === session && open.value)
    if (mine !== session) return
    if (result.error) runError.value = result.error
    else report.value = result
  } catch (e) {
    if (mine === session) runError.value = e.message
  } finally {
    if (mine === session) running.value = false
  }
}

const unsupported = computed(() => (report.value?.support || []).filter((s) => !s.supported))

function supportLink(s) {
  if (s.anchor_id) return `/papers/${s.paper_id}/read?anchor=${s.anchor_id}`
  if (s.annotation_id) return `/papers/${s.paper_id}/read?page=${s.page}&hl=${s.annotation_id}`
  return `/papers/${s.paper_id}`
}

function insert() {
  emit('insert', `\n${report.value.text}\n`)
  close()
}

function byline(paper) {
  const first = paper.authors?.[0]
  const surname = first ? (first.includes(',') ? first.split(',')[0] : first.trim().split(/\s+/).pop()) : ''
  const rest = paper.authors?.length > 1 ? ' et al.' : ''
  return [surname && `${surname}${rest}`, paper.year].filter(Boolean).join(', ')
}
</script>

<template>
  <button class="btn" title="Draft a related-work passage from papers you pick"
    aria-label="Draft related work" @click="openDialog">
    ✦<span class="rw-btn-label"> Draft related work</span>
  </button>

  <Modal v-if="open" title="Draft related work" wide @close="close">
    <p v-if="loading" class="muted small">Loading…</p>
    <p v-else-if="loadError" class="error-text">{{ loadError }}</p>

    <div v-else-if="status && !status.ready" class="rw-off">
      <p>{{ status.reason }}</p>
      <p class="muted small">
        The writing assistant is optional and off by default. It works best
        with a model running on this server through Ollama, so drafts never
        leave your lab's hardware.
        <router-link v-if="currentUser?.is_admin" to="/settings/writing" @click="close">
          Open AI & writing assistant settings
        </router-link>
        <template v-else>Ask your server admin to turn it on.</template>
      </p>
    </div>

    <template v-else-if="status">
      <p v-if="status.remote" class="small rw-disclosure" role="note">
        Drafting sends the selected papers' titles, abstracts, and your own
        notes and highlights on them to <strong>{{ status.endpoint_host }}</strong>,
        a service outside this server.
      </p>
      <p v-else class="muted small rw-intro">
        Drafts with <span class="mono">{{ status.model }}</span> on your own
        network. The model sees each chosen paper's abstract plus your notes
        and highlights, and may cite only those papers.
      </p>

      <template v-if="!report">
        <fieldset class="rw-papers">
          <legend>Ground the draft in</legend>
          <p v-if="!status.papers.length" class="muted small">
            This draft doesn't cite any papers yet. Cite a few with ❝ Cite, or
            bind the manuscript to a project, then come back.
          </p>
          <p v-if="cited.length" class="rw-group muted small">Cited in this draft</p>
          <label v-for="p in cited" :key="p.paper_id" class="rw-paper">
            <input type="checkbox" :checked="selected.has(p.paper_id)" :disabled="running"
              @change="toggle(p.paper_id)" />
            <span class="rw-paper-text">
              <span>{{ p.title }}</span>
              <span class="muted small">
                {{ byline(p) }} · <span class="mono">{{ p.citekey }}</span>
                <span v-if="!p.has_abstract" class="badge rw-badge">no abstract</span>
              </span>
            </span>
          </label>
          <p v-if="uncited.length" class="rw-group muted small">In this project, not cited yet</p>
          <label v-for="p in uncited" :key="p.paper_id" class="rw-paper">
            <input type="checkbox" :checked="selected.has(p.paper_id)" :disabled="running"
              @change="toggle(p.paper_id)" />
            <span class="rw-paper-text">
              <span>{{ p.title }}</span>
              <span class="muted small">
                {{ byline(p) }} · <span class="mono">{{ p.citekey }}</span>
                <span v-if="!p.has_abstract" class="badge rw-badge">no abstract</span>
              </span>
            </span>
          </label>
        </fieldset>

        <label for="rw-instruction" class="rw-label">Instruction (optional)</label>
        <input id="rw-instruction" v-model="instruction" maxlength="500" :disabled="running"
          placeholder="e.g. emphasize methods; two paragraphs" @keydown.enter.prevent="selectedCount && !running && run()" />

        <p v-if="runError" class="error-text rw-error">{{ runError }}</p>
        <div class="rw-actions">
          <span v-if="running" class="muted small" aria-live="polite">
            Drafting from {{ selectedCount }} paper{{ selectedCount === 1 ? '' : 's' }}… local
            models can take a minute.
          </span>
          <button class="btn btn-primary" :disabled="!selectedCount || running" @click="run()">
            {{ running ? 'Drafting…' : `Draft from ${selectedCount} paper${selectedCount === 1 ? '' : 's'}` }}
          </button>
        </div>
      </template>

      <template v-else>
        <p v-if="!report.grounded" class="small rw-warn" role="alert">
          This draft cites none of the selected papers, so nothing in it is
          tied to your sources. Read it critically before using any of it.
        </p>
        <div class="rw-preview" :class="{ rich }" aria-label="Draft preview">
          <template v-for="(seg, i) in segments" :key="i">
            <mark v-if="seg.cite" class="rw-cite">{{ seg.text }}</mark>
            <template v-else>{{ seg.text }}</template>
          </template>
        </div>
        <p class="muted small rw-meta">
          <template v-if="report.citations_used.length">
            Cites {{ report.citations_used.length }} of your papers:
            <span class="mono">{{ report.citations_used.join(', ') }}</span>.
          </template>
          Drafted by <span class="mono">{{ report.model }}</span>.
          <template v-if="report.skipped_papers">
            {{ report.skipped_papers }} paper{{ report.skipped_papers === 1 ? " wasn't" : "s weren't" }}
            readable and {{ report.skipped_papers === 1 ? 'was' : 'were' }} left out.
          </template>
        </p>
        <div v-if="report.removed_citations.length" class="rw-removed small" role="note">
          Removed {{ report.removed_citations.length }}
          citation{{ report.removed_citations.length === 1 ? '' : 's' }} to papers
          outside your selection:
          <span v-for="key in report.removed_citations" :key="key" class="mono rw-removed-key">{{ key }}</span>
        </div>
        <details v-if="report.support?.length" class="rw-support small" :open="unsupported.length > 0">
          <summary>
            Where each citation comes from
            <span v-if="unsupported.length" class="rw-flag">
              · {{ unsupported.length }} to check
            </span>
          </summary>
          <p class="muted">
            The closest passage in each cited paper, found by shared words — not a quote from the model.
          </p>
          <ul>
            <li v-for="(s, i) in report.support" :key="i" :class="{ weak: !s.supported }">
              <span class="rw-sentence">{{ s.sentence }}</span>
              <span v-if="s.supported" class="rw-source">
                <span class="mono">{{ s.citekey }}</span>
                {{ s.kind === 'highlight' ? 'your highlight' : s.kind === 'abstract' ? 'abstract' : `p. ${s.page}` }}:
                “{{ s.quote }}”
                <a :href="supportLink(s)" target="_blank" rel="noopener">Show in paper</a>
              </span>
              <span v-else class="rw-source rw-flag">
                Nothing close in <span class="mono">{{ s.citekey }}</span> — check that it says this.
              </span>
            </li>
          </ul>
        </details>
        <div class="rw-actions">
          <button class="btn" @click="report = null">← Change papers</button>
          <button class="btn" @click="run()">Draft again</button>
          <button class="btn btn-primary" @click="insert">
            {{ report.grounded ? 'Insert at cursor' : 'Insert anyway' }}
          </button>
        </div>
      </template>
    </template>
  </Modal>
</template>

<style scoped>
@media (max-width: 640px) {
  .rw-btn-label { display: none; }
}
.rw-intro, .rw-disclosure { margin-bottom: 12px; }
.rw-support { margin: 0 0 10px; }
.rw-support summary { cursor: pointer; font-weight: 600; }
.rw-support ul { list-style: none; padding: 0; margin: 6px 0 0; display: flex; flex-direction: column; gap: 8px; max-height: 260px; overflow-y: auto; }
.rw-support li { border-left: 3px solid var(--border); padding-left: 9px; }
.rw-support li.weak { border-left-color: var(--reading); }
.rw-sentence { display: block; }
.rw-source { display: block; color: var(--text-2); overflow-wrap: anywhere; }
.rw-flag { color: var(--reading); }
.rw-disclosure, .rw-warn {
  padding: 9px 12px;
  border-radius: var(--radius-sm);
  background: var(--reading-soft);
  color: var(--reading);
}
.rw-warn { margin-bottom: 10px; }
.rw-off p + p { margin-top: 8px; }
.rw-papers {
  border: 0;
  padding: 0;
  margin: 0 0 12px;
  max-height: 40vh;
  overflow-y: auto;
}
.rw-papers legend {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-2);
  margin-bottom: 6px;
}
.rw-group { margin: 8px 0 4px; }
.rw-paper {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 7px 4px;
  border-bottom: 1px solid var(--border);
  font-size: 14px;
  font-weight: 400;
  color: var(--text);
  cursor: pointer;
}
.rw-paper input { width: auto; margin-top: 3px; flex: none; }
.rw-paper-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.rw-badge { margin-left: 6px; font-size: 11px; padding: 0 7px; }
.rw-label { display: block; margin-bottom: 4px; }
#rw-instruction { width: 100%; }
.rw-error { margin-top: 10px; }
.rw-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 14px;
}
.rw-actions .muted { margin-right: auto; }
.rw-preview {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 46vh;
  overflow-y: auto;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  color: var(--text);
  font-family: var(--font-mono);
  font-size: 13px;
  line-height: 1.6;
}
.rw-preview.rich { font-family: var(--font-display); font-size: 15px; }
.rw-cite {
  background: var(--accent-soft);
  color: var(--accent-text);
  border-radius: 4px;
  padding: 0 2px;
  font-family: var(--font-mono);
  font-size: 12.5px;
}
.rw-meta { margin-top: 8px; }
.rw-removed {
  margin-top: 8px;
  padding: 9px 12px;
  border-radius: var(--radius-sm);
  background: var(--danger-soft);
  color: var(--danger);
}
.rw-removed-key {
  display: inline-block;
  margin: 2px 0 0 6px;
  text-decoration: line-through;
}
</style>

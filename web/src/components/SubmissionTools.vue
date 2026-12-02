<script setup>
import { onUnmounted, ref } from 'vue'
import { api, downloadBlob, pollJob } from '../api.js'

const props = defineProps({
  id: { type: [String, Number], required: true },
  latex: Boolean,
})

const overlap = ref(null)
const overlapBusy = ref(false)
const overlapError = ref('')
const bundle = ref(null)
const strip = ref(true)
const openSource = ref(null)
let alive = true
onUnmounted(() => {
  alive = false
})

async function runOverlap() {
  overlapBusy.value = true
  overlapError.value = ''
  try {
    const job = await api(`/api/manuscripts/${props.id}/overlap`, { method: 'POST' })
    const report = await pollJob(job, 1200, () => alive)
    if (alive) overlap.value = report
  } catch (e) {
    overlapError.value = e.message
  } finally {
    overlapBusy.value = false
  }
}

async function checkBundle() {
  bundle.value = await api(`/api/manuscripts/${props.id}/bundle?strip=${strip.value}`).catch((e) => ({
    files: [], warnings: [{ level: 'error', message: e.message }],
  }))
}

function download() {
  downloadBlob(`/api/manuscripts/${props.id}/bundle.zip?strip=${strip.value}`, 'manuscript-source.zip')
}

const kb = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`)
</script>

<template>
  <section class="tool">
    <h3 class="tool-title">Overlap with your libraries</h3>
    <p class="muted small">
      Passages your draft shares word for word with papers in your libraries, before a
      journal's similarity check finds them. Only papers with indexed full text are compared.
    </p>
    <button v-if="!overlap" type="button" class="btn" :disabled="overlapBusy" @click="runOverlap">
      {{ overlapBusy ? 'Comparing…' : 'Check overlap' }}
    </button>
    <p v-if="overlapError" class="error-text small">{{ overlapError }}</p>
    <template v-if="overlap">
      <p class="small">
        <strong>{{ overlap.percent }}%</strong> of {{ overlap.words }} words appear in
        {{ overlap.sources.length }} {{ overlap.sources.length === 1 ? 'paper' : 'papers' }}
        in runs of eight words or more.
        <button type="button" class="btn btn-ghost small-btn" :disabled="overlapBusy" @click="runOverlap">↻</button>
      </p>
      <ul class="sources">
        <li v-for="s in overlap.sources" :key="s.paper.id">
          <button type="button" class="source-head" :aria-expanded="openSource === s.paper.id"
            @click="openSource = openSource === s.paper.id ? null : s.paper.id">
            <span class="pct">{{ s.percent }}%</span>
            <span class="title">{{ s.paper.title }}<span v-if="s.paper.year" class="muted"> ({{ s.paper.year }})</span></span>
          </button>
          <div v-if="openSource === s.paper.id" class="passages">
            <a class="small" :href="`/papers/${s.paper.id}`" target="_blank" rel="noopener">Open the paper ↗</a>
            <blockquote v-for="(p, i) in s.passages" :key="i" class="small">
              <span class="muted">{{ p.words }} words:</span> “{{ p.text }}”
            </blockquote>
          </div>
        </li>
      </ul>
      <p v-if="!overlap.sources.length" class="muted small">No shared passages found.</p>
    </template>
  </section>

  <section class="tool">
    <h3 class="tool-title">Submission source (arXiv, journals)</h3>
    <p class="muted small">
      A flat zip: main.tex, the bibliography, the compiled main.bbl (arXiv doesn't run BibTeX)
      and your files<template v-if="!latex">, with your rich text converted to LaTeX</template>.
    </p>
    <label class="small strip">
      <input v-model="strip" type="checkbox" @change="bundle && checkBundle()" />
      Remove comments (arXiv publishes the source)
    </label>
    <div class="row">
      <button v-if="!bundle" type="button" class="btn" @click="checkBundle">Check the bundle</button>
      <button v-else type="button" class="btn btn-primary" @click="download">↓ Download zip</button>
    </div>
    <template v-if="bundle">
      <ul class="warnings">
        <li v-for="(w, i) in bundle.warnings" :key="i" :class="w.level">{{ w.message }}</li>
        <li v-if="!bundle.warnings.length" class="ok">Nothing to fix.</li>
      </ul>
      <p class="muted small files">
        <span v-for="f in bundle.files" :key="f.name">{{ f.name }} ({{ kb(f.size) }}) </span>
      </p>
    </template>
  </section>
</template>

<style scoped>
.tool { border-top: 1px solid var(--border); margin-top: 16px; padding-top: 12px; }
.tool-title { margin: 0 0 4px; font-size: 15px; }
.row { display: flex; gap: 8px; margin-top: 6px; }
.sources { list-style: none; padding: 0; margin: 6px 0; }
.source-head {
  display: flex; gap: 10px; align-items: baseline; width: 100%; text-align: left; border: 0;
  background: transparent; padding: 6px 4px; cursor: pointer; color: var(--text); border-radius: var(--radius-sm);
}
.source-head:hover { background: var(--surface-2); }
.pct { font-weight: 700; min-width: 48px; font-variant-numeric: tabular-nums; }
.passages { padding: 0 4px 8px 62px; }
.passages blockquote { margin: 6px 0; padding-left: 8px; border-left: 3px solid var(--accent); }
.strip { display: inline-flex; gap: 6px; align-items: center; }
.strip input { width: auto; min-height: 0; }
.warnings { padding-left: 18px; margin: 8px 0; font-size: 13.5px; }
.warnings .error { color: var(--danger, #c92a2a); }
.warnings .warn { color: #b35c00; }
.warnings .ok { color: #2b8a3e; list-style: none; margin-left: -18px; }
.files { word-break: break-word; }
</style>

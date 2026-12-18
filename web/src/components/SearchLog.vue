<script setup>
// The review's search log (PRISMA-S): each database or other source
// searched, imported from its export or logged by hand, and the probable
// duplicates an import held back for a person to decide.
import { computed, onMounted, ref } from 'vue'
import { api, apiForm, downloadText, pollJob, reportError } from '../api.js'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  canEdit: Boolean,
})
const emit = defineEmits(['changed'])

const log = ref(null)
const candidates = ref([])
const libraries = ref([])
const mode = ref('') // '', 'import', 'manual'
const busy = ref(false)
const lastReport = ref(null)
const expanded = ref(null)
const today = new Date().toISOString().slice(0, 10)
const blank = () => ({
  kind: 'database', source: '', platform: '', query: '', searched_on: today, limits: '', records: 0,
  library_id: '', file: null,
})
const form = ref(blank())

const totals = computed(() => {
  const rows = log.value?.searches || []
  return {
    records: rows.reduce((n, r) => n + r.records, 0),
    duplicates: rows.reduce((n, r) => n + r.duplicates, 0),
    imported: rows.reduce((n, r) => n + r.imported, 0),
  }
})

async function load() {
  try {
    const [l, c] = await Promise.all([
      api(`/api/projects/${props.projectId}/searches`),
      api(`/api/projects/${props.projectId}/duplicate-candidates`),
    ])
    log.value = l
    candidates.value = c
  } catch (e) {
    reportError(e, "Couldn't load the search log")
  }
}

onMounted(async () => {
  await load()
  if (props.canEdit) {
    try {
      libraries.value = (await api('/api/libraries')).filter((l) => l.my_role !== 'viewer')
    } catch {
      libraries.value = []
    }
  }
})

function start(which) {
  mode.value = which
  form.value = blank()
  if (libraries.value.length === 1) form.value.library_id = libraries.value[0].id
  lastReport.value = null
}

async function submitImport() {
  const f = form.value
  const data = new FormData()
  data.append('file', f.file)
  for (const key of ['library_id', 'source', 'kind', 'platform', 'query', 'searched_on', 'limits']) {
    data.append(key, String(f[key] ?? ''))
  }
  busy.value = true
  try {
    const report = await pollJob(await apiForm(`/api/projects/${props.projectId}/searches/import`, data))
    if (report.error) throw new Error(report.error)
    lastReport.value = report
    mode.value = ''
    await load()
    emit('changed')
  } catch (e) {
    reportError(e, "Couldn't import the search")
  } finally {
    busy.value = false
  }
}

async function submitManual() {
  const { library_id: _l, file: _f, ...body } = form.value
  try {
    await api(`/api/projects/${props.projectId}/searches`, { method: 'POST', body: { ...body, records: Number(body.records) || 0 } })
    mode.value = ''
    await load()
    emit('changed')
  } catch (e) {
    reportError(e, "Couldn't log the search")
  }
}

async function remove(search) {
  if (!window.confirm(`Remove “${search.source}” from the search log? Records it added stay in the project.`)) return
  try {
    await api(`/api/projects/${props.projectId}/searches/${search.id}`, { method: 'DELETE' })
    await load()
    emit('changed')
  } catch (e) {
    reportError(e, "Couldn't remove the search")
  }
}

async function decide(candidate, decision) {
  try {
    await api(`/api/projects/${props.projectId}/duplicate-candidates/${candidate.id}`, { method: 'PUT', body: { decision } })
    candidates.value = candidates.value.filter((c) => c.id !== candidate.id)
    await load()
    emit('changed')
  } catch (e) {
    reportError(e, "Couldn't save the decision")
  }
}

const who = (authors) => (authors?.length ? `${authors[0]}${authors.length > 1 ? ' et al.' : ''}` : '')
</script>

<template>
  <div v-if="log" class="search-log">
    <div class="bar">
      <p class="muted small intro">
        Where you searched, with the exact search and date — what PRISMA-S asks a review to report.
        Importing a database export adds its records to the review and removes duplicates.
      </p>
      <div v-if="canEdit && !mode" class="bar-actions">
        <button class="btn btn-primary" @click="start('import')">Import a search export</button>
        <button class="btn" @click="start('manual')">Log a search</button>
      </div>
    </div>

    <p v-if="lastReport" class="card report small">
      Imported {{ lastReport.records }} records: {{ lastReport.imported }} added,
      {{ lastReport.duplicates }} duplicates removed<template v-if="lastReport.held">,
      <strong>{{ lastReport.held }} probable {{ lastReport.held === 1 ? 'duplicate' : 'duplicates' }} to check below</strong></template><template v-if="lastReport.skipped">, {{ lastReport.skipped }} without a title skipped</template>.
    </p>

    <form v-if="mode" class="card search-form" @submit.prevent="mode === 'import' ? submitImport() : submitManual()">
      <h4>{{ mode === 'import' ? 'Import a search export' : 'Log a search' }}</h4>
      <div v-if="mode === 'import'" class="grid">
        <label class="small">Export file (RIS, BibTeX or CSL-JSON)
          <input type="file" accept=".ris,.bib,.json,.txt,.nbib" required @change="form.file = $event.target.files[0]" />
        </label>
        <label v-if="libraries.length !== 1" class="small">Add the records to library
          <select v-model="form.library_id" required>
            <option value="" disabled>Choose a library</option>
            <option v-for="l in libraries" :key="l.id" :value="l.id">{{ l.name }}</option>
          </select>
        </label>
      </div>
      <div class="grid">
        <label class="small">Source
          <input v-model="form.source" required maxlength="200" placeholder="MEDLINE, Embase, CENTRAL…" />
        </label>
        <label class="small">Platform or interface
          <input v-model="form.platform" maxlength="200" placeholder="Ovid, PubMed, Web of Science…" />
        </label>
        <label class="small">Kind
          <select v-model="form.kind">
            <option v-for="(label, id) in log.kinds" :key="id" :value="id">{{ label }}</option>
          </select>
        </label>
        <label class="small">Searched on <input v-model="form.searched_on" type="date" /></label>
        <label v-if="mode === 'manual'" class="small">Records found
          <input v-model="form.records" type="number" min="0" />
        </label>
      </div>
      <label class="small">The search, exactly as run
        <textarea v-model="form.query" rows="4" maxlength="20000" class="mono" placeholder="(insomnia OR &quot;sleep initiation&quot;) AND (CBT* OR cognitive behavio*)" />
      </label>
      <label class="small">Limits and filters
        <input v-model="form.limits" maxlength="2000" placeholder="English; 2000 to present; humans" />
      </label>
      <div class="row end">
        <button type="button" class="btn btn-ghost" :disabled="busy" @click="mode = ''">Cancel</button>
        <button class="btn btn-primary" :disabled="busy || !form.source.trim() || (mode === 'import' && (!form.file || !form.library_id))">
          {{ busy ? 'Importing…' : mode === 'import' ? 'Import' : 'Log it' }}
        </button>
      </div>
    </form>

    <section v-if="candidates.length" class="card dupes">
      <h4>Probable duplicates <span class="count highlight">{{ candidates.length }}</span></h4>
      <p class="muted small">These records look like ones already in the review, but not exactly. Decide each one; duplicates count as removed in PRISMA.</p>
      <ul>
        <li v-for="c in candidates" :key="c.id" class="dupe">
          <div class="pair">
            <div>
              <span class="muted small">New, from {{ c.search }}</span>
              <p class="t">{{ c.record.title }}</p>
              <p class="muted small">{{ who(c.record.authors) }}<template v-if="c.record.year"> · {{ c.record.year }}</template><template v-if="c.record.venue"> · {{ c.record.venue }}</template></p>
            </div>
            <div>
              <span class="muted small">Already in the review</span>
              <template v-if="c.match">
                <router-link :to="`/papers/${c.match.paper_id}`" class="t">{{ c.match.title }}</router-link>
                <p class="muted small">{{ who(c.match.authors) }}<template v-if="c.match.year"> · {{ c.match.year }}</template><template v-if="c.match.venue"> · {{ c.match.venue }}</template></p>
              </template>
              <p v-else class="muted small">A paper in a library you can't open.</p>
            </div>
          </div>
          <div class="row">
            <span class="muted small">{{ c.reasons }}</span>
            <span class="spacer"></span>
            <template v-if="canEdit">
              <button class="btn" @click="decide(c, 'duplicate')">Duplicate</button>
              <button class="btn btn-ghost" @click="decide(c, 'keep')">Not a duplicate</button>
            </template>
          </div>
        </li>
      </ul>
    </section>

    <div v-if="log.searches.length" class="table-wrap">
      <table class="data">
        <thead>
          <tr><th>Source</th><th>Date</th><th class="n">Records</th><th class="n">Duplicates</th><th class="n">Added</th><th></th></tr>
        </thead>
        <tbody>
          <template v-for="s in log.searches" :key="s.id">
            <tr>
              <td>
                <button type="button" class="link" :aria-expanded="expanded === s.id" @click="expanded = expanded === s.id ? null : s.id">{{ s.source }}</button>
                <span v-if="s.platform" class="muted small"> · {{ s.platform }}</span>
                <span v-if="s.kind !== 'database'" class="badge">{{ log.kinds[s.kind] }}</span>
                <span v-if="s.pending" class="badge accent">{{ s.pending }} to check</span>
              </td>
              <td class="nowrap">{{ s.searched_on || '—' }}</td>
              <td class="n">{{ s.records }}</td>
              <td class="n">{{ s.duplicates }}</td>
              <td class="n">{{ s.imported }}</td>
              <td><button v-if="canEdit" type="button" class="btn btn-ghost btn-icon" :aria-label="`Remove ${s.source}`" @click="remove(s)">✕</button></td>
            </tr>
            <tr v-if="expanded === s.id" class="detail">
              <td colspan="6">
                <pre v-if="s.query" class="mono query">{{ s.query }}</pre>
                <p v-else class="muted small">No search string recorded.</p>
                <p v-if="s.limits" class="small">Limits: {{ s.limits }}</p>
              </td>
            </tr>
          </template>
        </tbody>
        <tfoot>
          <tr><td>Total</td><td></td><td class="n">{{ totals.records }}</td><td class="n">{{ totals.duplicates }}</td><td class="n">{{ totals.imported }}</td><td></td></tr>
        </tfoot>
      </table>
    </div>
    <p v-else-if="!mode" class="muted small">No searches logged yet.</p>

    <div v-if="log.searches.length" class="row end">
      <span class="muted small method" :title="log.dedupe_method">Deduplication: exact matches removed, probable ones checked by hand</span>
      <button class="btn btn-ghost" @click="downloadText(`/api/projects/${projectId}/searches.csv`, 'search-log.csv')">↓ Search log (CSV)</button>
    </div>
  </div>
</template>

<style scoped>
.search-log { display: flex; flex-direction: column; gap: 12px; }
.bar { display: flex; gap: 12px; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; }
.intro { margin: 0; max-width: 60ch; }
.bar-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.report { padding: 10px 14px; margin: 0; }
.search-form { padding: 14px 16px; display: flex; flex-direction: column; gap: 10px; }
.search-form h4, .dupes h4 { margin: 0; }
.search-form label { display: flex; flex-direction: column; gap: 4px; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px; }
.mono { font-family: var(--font-mono); font-size: 12.5px; }
.row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.end { justify-content: flex-end; }
.spacer { flex: 1; }
.dupes { padding: 14px 16px; display: flex; flex-direction: column; gap: 8px; }
.dupes p { margin: 0; }
.dupes ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.dupe { border-top: 1px solid var(--border); padding-top: 10px; display: flex; flex-direction: column; gap: 6px; }
.pair { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
@media (max-width: 600px) { .pair { grid-template-columns: 1fr; } }
.t { font-weight: 600; color: var(--text); margin: 2px 0; display: block; }
.table-wrap { overflow-x: auto; }
.data { border-collapse: collapse; width: 100%; font-size: 13.5px; }
.data th { text-align: left; font-size: 12px; color: var(--text-2); font-weight: 600; padding: 4px 6px; border-bottom: 1px solid var(--border); }
.data td { padding: 6px; border-bottom: 1px solid var(--border); vertical-align: top; }
.data tfoot td { font-weight: 600; border-bottom: none; }
.n { text-align: right; font-variant-numeric: tabular-nums; }
.nowrap { white-space: nowrap; }
.link { background: none; border: none; padding: 0; color: var(--accent-text); cursor: pointer; font: inherit; text-align: left; }
.detail td { background: var(--surface-2); }
.query { white-space: pre-wrap; overflow-wrap: anywhere; margin: 0 0 6px; }
.badge { margin-left: 6px; }
.method { margin-right: auto; }
.count.highlight { margin-left: 4px; }
</style>

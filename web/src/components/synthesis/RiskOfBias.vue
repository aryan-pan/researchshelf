<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, downloadText, reportError } from '../../api.js'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  canEdit: Boolean,
})
const emit = defineEmits(['count'])

const tool = ref(localStorage.getItem(`rs_rob_tool_${props.projectId}`) || 'rob2')
const data = ref(null)
const open = ref(null) // {paperId, kind: 'mine'|'consensus', judgments, notes, overall}

const COLORS = {
  low: '#2f9e44', low_ex: '#74b816', some: '#f08c00', moderate: '#f08c00', unclear: '#f08c00',
  serious: '#e03131', high: '#e03131', critical: '#862e9c',
}
const SYMBOLS = { low: '+', low_ex: '+', some: '−', moderate: '−', unclear: '?', serious: '×', high: '×', critical: '!' }
// Weight the summary bars by a meta-analysis's study weights, as robvis does.
const analyses = ref([])
const weightBy = ref('')

const levels = computed(() => data.value?.tool.levels || [])
const domains = computed(() => data.value?.tool.domains || [])
const levelLabel = (id) => levels.value.find((l) => l.id === id)?.label || ''
const weights = computed(() => {
  const a = analyses.value.find((x) => x.id === weightBy.value)
  return a ? Object.fromEntries(a.studies.filter((st) => st.weight).map((st) => [st.paper_id, st.weight])) : null
})
const summary = computed(() => {
  const finals = (data.value?.rows || []).filter((r) => r.final && (!weights.value || weights.value[r.paper.id]))
  return [...domains.value, { id: 'overall', label: 'Overall' }].map((d) => {
    const counts = Object.fromEntries(levels.value.map((l) => [l.id, 0]))
    let total = 0
    for (const r of finals) {
      const j = d.id === 'overall' ? r.final.overall : r.final.judgments[d.id]
      const w = weights.value ? weights.value[r.paper.id] : 1
      total += w
      if (j in counts) counts[j] += w
    }
    return { ...d, counts, total, studies: finals.length }
  })
})
const pending = computed(() => (data.value?.rows || []).filter((r) => !r.mine).length)

onMounted(() => {
  load()
  api(`/api/projects/${props.projectId}/meta-analyses`)
    .then((m) => { analyses.value = m.analyses.filter((a) => a.pooled) })
    .catch(() => {})
})

async function load() {
  try {
    data.value = await api(`/api/projects/${props.projectId}/risk-of-bias?tool=${tool.value}`)
    emit('count', data.value.rows.filter((r) => r.mine || r.others_count).length)
  } catch (e) {
    reportError(e, "Couldn't load the risk of bias")
  }
}

function switchTool(value) {
  tool.value = value
  localStorage.setItem(`rs_rob_tool_${props.projectId}`, value)
  open.value = null
  load()
}

function startAssess(row, kind = 'mine') {
  const base = kind === 'consensus' ? (row.consensus || row.mine) : row.mine
  open.value = {
    paperId: row.paper.id, kind,
    judgments: { ...(base?.judgments || {}) },
    notes: { ...(kind === 'mine' ? row.mine?.notes || {} : {}) },
    overall: base?.overall || '',
  }
}

const suggested = computed(() => {
  if (!open.value) return null
  const order = levels.value.map((l) => l.id)
  const vals = domains.value.filter((d) => d.in_overall !== false).map((d) => open.value.judgments[d.id])
  if (vals.some((v) => !v)) return null
  return vals.reduce((a, b) => (order.indexOf(b) > order.indexOf(a) ? b : a))
})

async function save() {
  const o = open.value
  const path = `/api/projects/${props.projectId}/risk-of-bias/${o.paperId}${o.kind === 'consensus' ? '/consensus' : ''}`
  const overall = o.overall && o.overall !== suggested.value ? o.overall : null
  try {
    await api(path, { method: 'PUT', body: { tool: tool.value, judgments: o.judgments, notes: o.notes, overall } })
    open.value = null
    await load()
  } catch (e) {
    reportError(e, "Couldn't save the assessment")
  }
}

function cell(row, domainId) {
  const source = row.final || row.mine
  if (!source) return null
  return domainId === 'overall' ? source.overall : source.judgments[domainId]
}
</script>

<template>
  <div class="rob">
    <div class="row top">
      <select :value="tool" aria-label="Assessment tool" @change="switchTool($event.target.value)">
        <option v-for="t in data?.tools || []" :key="t.id" :value="t.id">{{ t.label }}</option>
      </select>
      <span class="muted small">
        Each reviewer judges on their own; others' judgments show once you have made yours.
        <template v-if="pending && canEdit"> {{ pending }} {{ pending === 1 ? 'study' : 'studies' }} to assess.</template>
      </span>
      <span class="spacer"></span>
      <button type="button" class="btn btn-ghost small-btn"
        @click="downloadText(`/api/projects/${projectId}/risk-of-bias.csv?tool=${tool}`, `risk-of-bias-${tool}.csv`)">↓ CSV</button>
    </div>

    <p v-if="data && !data.rows.length" class="muted small">Add papers to the project (or include them in the review) to assess them.</p>

    <div v-if="data?.rows.length" class="grid-wrap">
      <table class="traffic">
        <thead>
          <tr>
            <th class="study">Study</th>
            <th v-for="d in domains" :key="d.id" :title="d.label">{{ d.id.toUpperCase() }}</th>
            <th>Overall</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <template v-for="row in data.rows" :key="row.paper.id">
            <tr>
              <td class="study" :title="row.paper.title">{{ row.paper.title }}</td>
              <td v-for="d in [...domains, { id: 'overall' }]" :key="d.id" class="dot-cell">
                <span v-if="cell(row, d.id)" class="dot" :style="{ background: COLORS[cell(row, d.id)] }"
                  :title="levelLabel(cell(row, d.id))">{{ SYMBOLS[cell(row, d.id)] }}</span>
                <span v-else-if="row.conflicts.includes(d.id)" class="conflict" title="Reviewers differ">≠</span>
              </td>
              <td class="actions">
                <span v-if="row.conflicts.length && !row.consensus" class="badge warn">Differ</span>
                <span v-else-if="!row.mine && row.others_count" class="muted small">{{ row.others_count }} assessed</span>
                <button v-if="canEdit" type="button" class="btn btn-ghost small-btn" @click="startAssess(row)">
                  {{ row.mine ? 'Edit mine' : 'Assess' }}
                </button>
                <button v-if="canEdit && row.conflicts.length" type="button" class="btn btn-ghost small-btn"
                  @click="startAssess(row, 'consensus')">{{ row.consensus ? 'Edit consensus' : 'Reconcile' }}</button>
              </td>
            </tr>
            <tr v-if="open?.paperId === row.paper.id">
              <td :colspan="domains.length + 3" class="editor">
                <p class="small"><strong>{{ open.kind === 'consensus' ? 'Consensus' : 'Your assessment' }}</strong> — {{ row.paper.title }}</p>
                <div v-for="d in domains" :key="d.id" class="domain">
                  <span class="d-label">{{ d.id.toUpperCase() }}. {{ d.label }}</span>
                  <div class="choices" role="radiogroup" :aria-label="d.label">
                    <button v-for="l in levels" :key="l.id" type="button" class="chip" role="radio"
                      :aria-checked="open.judgments[d.id] === l.id" :class="{ active: open.judgments[d.id] === l.id }"
                      :style="open.judgments[d.id] === l.id ? { borderColor: COLORS[l.id], color: COLORS[l.id] } : {}"
                      @click="open.judgments[d.id] = l.id">{{ l.label }}</button>
                  </div>
                  <span v-if="open.kind === 'consensus'" class="others small muted">
                    <template v-for="o in [row.mine, ...row.others].filter(Boolean)" :key="o.user_id">
                      {{ o.by || 'You' }}: {{ levelLabel(o.judgments[d.id]) || '—' }}.
                    </template>
                  </span>
                  <input v-else v-model="open.notes[d.id]" class="support" placeholder="Support for judgment (optional)" :aria-label="`Support for ${d.label}`" />
                </div>
                <div class="domain">
                  <span class="d-label">Overall</span>
                  <select v-model="open.overall" aria-label="Overall judgment">
                    <option value="">{{ suggested ? `${levelLabel(suggested)} (the worst domain)` : 'Judge every domain first' }}</option>
                    <option v-for="l in levels" :key="l.id" :value="l.id">{{ l.label }}</option>
                  </select>
                </div>
                <div class="row end">
                  <button type="button" class="btn btn-ghost" @click="open = null">Cancel</button>
                  <button type="button" class="btn btn-primary" @click="save">Save</button>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
      <p class="legend small muted">
        <span v-for="d in domains" :key="d.id">{{ d.id.toUpperCase() }} {{ d.label }}. </span>
        <template v-if="domains.some((d) => d.in_overall === false)">Applicability (A) is reported beside risk of bias and doesn't change the overall judgment.</template>
      </p>
    </div>

    <div v-if="analyses.length && data?.rows.some((r) => r.final)" class="row">
      <label class="small weight-by">Summary bars
        <select v-model="weightBy">
          <option value="">Count each study once</option>
          <option v-for="a in analyses" :key="a.id" :value="a.id">Weighted by “{{ a.name }}”</option>
        </select>
      </label>
    </div>
    <div v-if="summary.length && summary[0].total" class="summary-chart" aria-label="Summary">
      <div v-for="d in summary" :key="d.id" class="bar-row">
        <span class="bar-label small">{{ d.label }}</span>
        <div class="bar">
          <span v-for="l in levels" v-show="d.counts[l.id]" :key="l.id" class="seg"
            :style="{ width: `${(100 * d.counts[l.id]) / d.total}%`, background: COLORS[l.id] }"
            :title="weights ? `${l.label}: ${d.counts[l.id].toFixed(1)}% of the weight` : `${l.label}: ${d.counts[l.id]}`"></span>
        </div>
      </div>
      <p class="small muted">
        <span v-for="l in levels" :key="l.id" class="key"><span class="sw" :style="{ background: COLORS[l.id] }"></span>{{ l.label }}</span>
        · from {{ summary[0].studies }} studies with agreed judgments<template v-if="weights">, by their weight in the analysis</template>
      </p>
    </div>
  </div>
</template>

<style scoped>
.rob { display: flex; flex-direction: column; gap: 12px; }
.row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.row > select { width: auto; }
.end { justify-content: flex-end; }
.spacer { flex: 1; }
.grid-wrap { overflow-x: auto; }
.traffic { border-collapse: collapse; width: 100%; font-size: 13.5px; }
.traffic th { font-size: 12px; color: var(--text-2); font-weight: 600; padding: 4px 6px; border-bottom: 1px solid var(--border); text-align: center; }
.traffic td { padding: 5px 6px; border-bottom: 1px solid var(--border); }
.traffic .study { text-align: left; max-width: 280px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dot-cell { text-align: center; }
.dot { display: inline-flex; width: 22px; height: 22px; border-radius: 50%; color: white; font-weight: 700; align-items: center; justify-content: center; font-size: 13px; }
.conflict { color: var(--danger, #c92a2a); font-weight: 700; }
.actions { white-space: nowrap; text-align: right; }
.badge.warn { background: #fff4e6; color: #d9480f; border-radius: 999px; padding: 1px 8px; font-size: 11px; }
.editor { background: var(--surface-2); }
.domain { display: grid; grid-template-columns: minmax(180px, 260px) auto minmax(160px, 1fr); gap: 8px; align-items: center; margin: 4px 0; }
@media (max-width: 760px) { .domain { grid-template-columns: 1fr; } }
.choices { display: flex; gap: 4px; flex-wrap: wrap; }
.chip.active { font-weight: 600; background: var(--surface); }
.support { min-height: 0; padding: 4px 8px; }
.domain select { width: auto; }
.legend span { margin-right: 6px; }
.bar-row { display: grid; grid-template-columns: 220px 1fr; gap: 10px; align-items: center; margin: 3px 0; }
@media (max-width: 640px) {
  .traffic .study { max-width: 92px; }
  .actions .btn { padding: 4px 6px; }
  .traffic th, .traffic td { padding: 4px 3px; }
  .dot { width: 18px; height: 18px; font-size: 11px; }
  .bar-row { grid-template-columns: 130px 1fr; }
}
.bar { display: flex; height: 16px; border-radius: 3px; overflow: hidden; background: var(--surface-2); }
.seg { display: block; height: 100%; }
.weight-by { display: flex; align-items: center; gap: 8px; }
.weight-by select { width: auto; }
.key { display: inline-flex; align-items: center; gap: 4px; margin-right: 10px; }
.sw { width: 10px; height: 10px; border-radius: 2px; display: inline-block; }
</style>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, downloadText, reportError } from '../../api.js'
import ForestPlot from './ForestPlot.vue'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  canEdit: Boolean,
})
const emit = defineEmits(['count'])

const data = ref(null)
const currentId = ref(null)
const creating = ref(false)
const draft = ref({ name: '', outcome: '', measure: 'smd', model: 'random', group1: '', group2: '' })
const adding = ref('')
const plot = ref(null)

const FIELDS = {
  continuous: [['mean1', 'Mean'], ['sd1', 'SD'], ['n1', 'N'], ['mean2', 'Mean'], ['sd2', 'SD'], ['n2', 'N']],
  binary: [['events1', 'Events'], ['n1', 'N'], ['events2', 'Events'], ['n2', 'N']],
  estimate: [['estimate', 'Estimate'], ['lower', 'CI low'], ['upper', 'CI high']],
}

const current = computed(() => data.value?.analyses.find((a) => a.id === currentId.value) || null)
const measure = computed(() => data.value?.measures.find((m) => m.id === current.value?.measure))
const unused = computed(() => {
  const used = new Set((current.value?.studies || []).map((s) => s.paper_id))
  return (data.value?.papers || []).filter((p) => !used.has(p.id))
})

onMounted(load)

async function load() {
  try {
    data.value = await api(`/api/projects/${props.projectId}/meta-analyses`)
    emit('count', data.value.analyses.length)
    if (!current.value) currentId.value = data.value.analyses[0]?.id ?? null
    if (!data.value.analyses.length && props.canEdit) creating.value = true
  } catch (e) {
    reportError(e, "Couldn't load the meta-analyses")
  }
}

function replace(analysis) {
  const list = data.value.analyses
  const i = list.findIndex((a) => a.id === analysis.id)
  if (i >= 0) list.splice(i, 1, analysis)
  else list.push(analysis)
}

async function create() {
  try {
    const made = await api(`/api/projects/${props.projectId}/meta-analyses`, { method: 'POST', body: draft.value })
    replace(made)
    currentId.value = made.id
    creating.value = false
    emit('count', data.value.analyses.length)
  } catch (e) {
    reportError(e, "Couldn't create the meta-analysis")
  }
}

async function patch(body) {
  try {
    replace(await api(`/api/meta-analyses/${current.value.id}`, { method: 'PATCH', body }))
  } catch (e) {
    reportError(e, "Couldn't save")
  }
}

async function remove() {
  if (!window.confirm(`Delete “${current.value.name}” and its data?`)) return
  await api(`/api/meta-analyses/${current.value.id}`, { method: 'DELETE' }).catch((e) => reportError(e, "Couldn't delete"))
  currentId.value = null
  await load()
}

function inputMode(study) {
  return current.value.measure === 'generic' || study.inputs.mode === 'estimate' ? 'estimate' : measure.value.data
}

async function saveStudy(study, changes = {}) {
  const inputs = { ...study.inputs, ...changes }
  try {
    replace(await api(`/api/meta-analyses/${current.value.id}/studies/${study.paper_id}`, {
      method: 'PUT', body: { label: study.label === study.title ? '' : study.label, inputs },
    }))
  } catch (e) {
    reportError(e, "Couldn't save the study")
  }
}

async function addStudy() {
  if (!adding.value) return
  try {
    replace(await api(`/api/meta-analyses/${current.value.id}/studies/${adding.value}`, {
      method: 'PUT', body: { label: '', inputs: {} },
    }))
    adding.value = ''
  } catch (e) {
    reportError(e, "Couldn't add the study")
  }
}

async function dropStudy(study) {
  replace(await api(`/api/meta-analyses/${current.value.id}/studies/${study.paper_id}`, { method: 'DELETE' }))
}

function onInput(study, key, event) {
  study.inputs[key] = event.target.value === '' ? null : event.target.value
}

async function exportCsv() {
  await downloadText(`/api/meta-analyses/${current.value.id}/studies.csv`, `meta-analysis-${current.value.id}.csv`)
}

const fmt = (v) => (v === null || v === undefined ? '—' : Math.abs(v) >= 10 ? v.toFixed(1) : v.toFixed(2))
const pText = (p) => (p < 0.001 ? '< 0.001' : `= ${p.toFixed(3)}`)
</script>

<template>
  <div class="meta">
    <div class="row top">
      <select v-if="data?.analyses.length" v-model="currentId" aria-label="Meta-analysis">
        <option v-for="a in data.analyses" :key="a.id" :value="a.id">{{ a.name }}</option>
      </select>
      <button v-if="canEdit && !creating" type="button" class="btn btn-ghost" @click="creating = true">+ New analysis</button>
    </div>

    <form v-if="creating" class="card new" @submit.prevent="create()">
      <p class="muted small">
        One analysis pools one outcome across studies. Enter each study's group results, or the
        effect it reports with its 95% confidence interval.
      </p>
      <div class="grid">
        <label class="small">Name <input v-model="draft.name" required maxlength="200" placeholder="e.g. Depression at 12 weeks" /></label>
        <label class="small">Effect measure
          <select v-model="draft.measure">
            <option v-for="m in data?.measures || []" :key="m.id" :value="m.id">{{ m.label }}</option>
          </select>
        </label>
        <label class="small">Model
          <select v-model="draft.model">
            <option value="random">Random effects (DerSimonian–Laird)</option>
            <option value="fixed">Fixed effect (inverse variance)</option>
          </select>
        </label>
        <label class="small">Group 1 <input v-model="draft.group1" maxlength="80" placeholder="Intervention" /></label>
        <label class="small">Group 2 <input v-model="draft.group2" maxlength="80" placeholder="Control" /></label>
      </div>
      <div class="row end">
        <button v-if="data?.analyses.length" type="button" class="btn btn-ghost" @click="creating = false">Cancel</button>
        <button class="btn btn-primary" :disabled="!draft.name.trim()">Create</button>
      </div>
    </form>

    <p v-else-if="data && !data.analyses.length" class="muted small">No meta-analyses yet.</p>

    <template v-if="current && !creating">
      <div class="row head">
        <h3 class="name">{{ current.name }}</h3>
        <span class="muted small">{{ current.measure_label }} · {{ current.group1 }} vs {{ current.group2 }}</span>
        <span class="spacer"></span>
        <select v-if="canEdit" :value="current.model" aria-label="Pooling model" @change="patch({ model: $event.target.value })">
          <option value="random">Random effects</option>
          <option value="fixed">Fixed effect</option>
        </select>
        <button type="button" class="btn btn-ghost small-btn" @click="exportCsv">↓ CSV</button>
        <button v-if="current.pooled" type="button" class="btn btn-ghost small-btn" @click="plot?.download()">↓ SVG</button>
        <button v-if="canEdit" type="button" class="btn btn-ghost small-btn" @click="remove">Delete</button>
      </div>

      <p v-if="current.pooled" class="summary">
        Pooled {{ current.measure_label.replace(/ \(.*\)/, '').toLowerCase() }} <strong>{{ fmt(current.pooled.estimate) }}</strong>
        (95% CI {{ fmt(current.pooled.lower) }} to {{ fmt(current.pooled.upper) }}), p {{ pText(current.pooled.p) }},
        from {{ current.pooled.k }} {{ current.pooled.k === 1 ? 'study' : 'studies' }}.
        <span class="muted">I² = {{ current.pooled.i2.toFixed(0) }}%<template v-if="current.pooled.i2 >= 50"> — substantial heterogeneity</template>.</span>
      </p>
      <ForestPlot v-if="current.pooled" ref="plot" :analysis="current" />

      <div class="studies">
        <table class="data">
          <thead>
            <tr>
              <th>Study</th>
              <th v-if="measure.data !== 'estimate'" :colspan="measure.data === 'binary' ? 2 : 3">{{ current.group1 }}</th>
              <th v-if="measure.data !== 'estimate'" :colspan="measure.data === 'binary' ? 2 : 3">{{ current.group2 }}</th>
              <th>Effect (95% CI)</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in current.studies" :key="s.id">
              <td class="label-cell">
                <input v-if="canEdit" v-model="s.label" class="label-in" :title="s.title" aria-label="Study label" @change="saveStudy(s)" />
                <span v-else :title="s.title">{{ s.label }}</span>
                <label v-if="canEdit && current.measure !== 'generic'" class="small mode">
                  <input type="checkbox" :checked="s.inputs.mode === 'estimate'"
                    @change="saveStudy(s, { mode: $event.target.checked ? 'estimate' : 'raw' })" /> reported estimate
                </label>
              </td>
              <template v-if="inputMode(s) === 'estimate'">
                <td :colspan="measure.data === 'estimate' ? 1 : (measure.data === 'binary' ? 4 : 6)">
                  <div class="est">
                    <input v-for="[key, label] in FIELDS.estimate" :key="key" :value="s.inputs[key]" :placeholder="label"
                      :aria-label="label" inputmode="decimal" :disabled="!canEdit" @input="onInput(s, key, $event)" @change="saveStudy(s)" />
                  </div>
                </td>
              </template>
              <template v-else>
                <td v-for="[key, label] in FIELDS[measure.data]" :key="key">
                  <input :value="s.inputs[key]" :placeholder="label" :aria-label="`${label} (${key.endsWith('1') ? current.group1 : current.group2})`"
                    inputmode="decimal" class="num" :disabled="!canEdit" @input="onInput(s, key, $event)" @change="saveStudy(s)" />
                </td>
              </template>
              <td class="effect">
                <template v-if="s.estimate !== null">{{ fmt(s.estimate) }} [{{ fmt(s.lower) }}, {{ fmt(s.upper) }}]</template>
                <span v-else class="muted small">{{ s.error }}</span>
              </td>
              <td><button v-if="canEdit" type="button" class="btn btn-ghost btn-icon" :aria-label="`Remove ${s.label}`" @click="dropStudy(s)">✕</button></td>
            </tr>
          </tbody>
        </table>
        <div v-if="canEdit" class="row add">
          <select v-model="adding" aria-label="Add a study">
            <option value="">Add a study from the project…</option>
            <option v-for="p in unused" :key="p.id" :value="p.id">{{ p.title }}</option>
          </select>
          <button type="button" class="btn" :disabled="!adding" @click="addStudy">Add</button>
        </div>
        <p v-if="!data.papers.length" class="muted small">Add papers to the project (or include them in the review) to use them as studies.</p>
      </div>
    </template>
  </div>
</template>

<style scoped>
.meta { display: flex; flex-direction: column; gap: 12px; }
.row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.row > select, .row > input { width: auto; }
.end { justify-content: flex-end; }
.spacer { flex: 1; }
.new { padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 8px; }
.grid label { display: flex; flex-direction: column; gap: 4px; }
.name { margin: 0; font-size: 18px; }
.summary { margin: 0; }
.studies { overflow-x: auto; }
.data { border-collapse: collapse; width: 100%; font-size: 13.5px; }
.data th { text-align: left; font-weight: 600; font-size: 12px; color: var(--text-2); padding: 4px 6px; border-bottom: 1px solid var(--border); }
.data td { padding: 4px 6px; border-bottom: 1px solid var(--border); vertical-align: middle; }
.num { width: 72px; min-height: 0; padding: 4px 6px; }
.est { display: flex; gap: 6px; }
.est input { width: 90px; min-height: 0; padding: 4px 6px; }
.label-in { min-width: 140px; min-height: 0; padding: 4px 6px; }
.label-cell { min-width: 160px; }
.mode { display: flex; align-items: center; gap: 4px; color: var(--text-2); margin-top: 2px; }
.mode input { width: auto; min-height: 0; }
.effect { white-space: nowrap; font-variant-numeric: tabular-nums; }
.add { margin-top: 8px; }
</style>

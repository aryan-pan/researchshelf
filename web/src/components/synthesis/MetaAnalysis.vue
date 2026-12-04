<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, downloadBlob, downloadText, reportError } from '../../api.js'
import ForestPlot from './ForestPlot.vue'
import FunnelPlot from './FunnelPlot.vue'
import GradePanel from './GradePanel.vue'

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
const funnel = ref(null)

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

async function setSubgroup(study, value) {
  const subgroup = value.trim()
  if ((study.inputs.subgroup || '') === subgroup) return
  await saveStudy(study, { subgroup: subgroup || null })
}

async function exportSof(kind) {
  await downloadBlob(`/api/projects/${props.projectId}/summary-of-findings.${kind}`, `summary-of-findings.${kind}`)
}

const TAU2 = { reml: 'REML (recommended)', pm: 'Paule–Mandel', dl: 'DerSimonian–Laird' }
const POOLING = { iv: 'Inverse variance', mh: 'Mantel–Haenszel', peto: 'Peto (rare events)' }
const methodsText = computed(() => {
  const a = current.value
  if (!a?.pooled) return ''
  if (a.pooled.pooling !== 'iv') return `${POOLING[a.pooled.pooling].replace(/ \(.*\)/, '')}, fixed effect`
  if (a.model !== 'random') return 'Inverse variance, fixed effect'
  return `Random effects, τ² by ${TAU2[a.methods.tau2_method].replace(/ \(.*\)/, '')}` +
    (a.pooled.ci_method === 'hksj' ? ', Hartung–Knapp–Sidik–Jonkman interval' : '')
})
const nullValue = computed(() => (current.value?.ratio ? 1 : 0))
const crosses = (lo, hi) => lo < nullValue.value && nullValue.value < hi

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
      <span class="spacer"></span>
      <template v-if="data?.analyses.some((a) => a.pooled)">
        <button type="button" class="btn btn-ghost" title="Each analysis's outcome with its effect and GRADE certainty" @click="exportSof('html')">↓ Summary of findings</button>
        <button v-if="data.docx" type="button" class="btn btn-ghost" @click="exportSof('docx')">.docx</button>
      </template>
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
            <option value="random">Random effects</option>
            <option value="fixed">Fixed effect</option>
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
        <template v-if="current.pooled.pi_lower !== null">
          <br><span class="muted">A new study would likely find between {{ fmt(current.pooled.pi_lower) }} and {{ fmt(current.pooled.pi_upper) }} (95% prediction interval)<template v-if="crosses(current.pooled.pi_lower, current.pooled.pi_upper) && !crosses(current.pooled.lower, current.pooled.upper)">, which includes no effect</template>.</span>
        </template>
      </p>
      <details class="section">
        <summary>Methods <span class="muted small">· {{ methodsText }}</span></summary>
        <div class="methods">
          <label v-if="current.model === 'random'" class="small">Between-study variance (τ²)
            <select :value="current.methods.tau2_method" :disabled="!canEdit" @change="patch({ tau2_method: $event.target.value })">
              <option v-for="(text, id) in TAU2" :key="id" :value="id">{{ text }}</option>
            </select>
          </label>
          <label v-if="current.model === 'random'" class="check small">
            <input type="checkbox" :checked="current.methods.hksj" :disabled="!canEdit" @change="patch({ hksj: $event.target.checked })" />
            Hartung–Knapp–Sidik–Jonkman confidence interval (wider and more honest with few studies; used when τ² &gt; 0 and there are 3 or more studies)
          </label>
          <label v-if="current.model === 'fixed' && current.methods.pooling_options.length > 1" class="small">Pooling
            <select :value="current.methods.pooling" :disabled="!canEdit" @change="patch({ pooling: $event.target.value })">
              <option v-for="id in current.methods.pooling_options" :key="id" :value="id">{{ POOLING[id] }}</option>
            </select>
          </label>
          <p class="muted small">
            <template v-if="current.model === 'random'">Random effects assume the true effect varies between studies. Mantel–Haenszel and Peto pooling are available with the fixed-effect model for odds and risk ratios.</template>
            <template v-else>Fixed effect assumes one true effect. Mantel–Haenszel and Peto use the 2×2 counts; studies entered as estimates fall back to inverse variance.</template>
          </p>
        </div>
      </details>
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

      <details v-if="current.pooled" class="section">
        <summary>Checks and sensitivity</summary>
        <div class="checks">
          <section>
            <h4>Small-study effects</h4>
            <p class="small">{{ current.small_study.note }}
              <template v-if="current.small_study.test">
                {{ current.small_study.test === 'harbord' ? 'Harbord' : 'Egger' }} test: intercept {{ current.small_study.intercept.toFixed(2) }}, p {{ pText(current.small_study.p) }}.
              </template>
            </p>
            <FunnelPlot v-if="current.pooled.k >= 3" ref="funnel" :analysis="current" />
            <button v-if="current.pooled.k >= 3" type="button" class="btn btn-ghost" @click="funnel?.download()">↓ Funnel plot (SVG)</button>
          </section>
          <section v-if="current.without_high_risk">
            <h4>Without studies at high risk of bias</h4>
            <p class="small">
              Leaving out {{ current.without_high_risk.dropped }} {{ current.without_high_risk.dropped === 1 ? 'study' : 'studies' }}:
              <strong>{{ fmt(current.without_high_risk.estimate) }}</strong>
              (95% CI {{ fmt(current.without_high_risk.lower) }} to {{ fmt(current.without_high_risk.upper) }}),
              I² = {{ current.without_high_risk.i2.toFixed(0) }}%, from {{ current.without_high_risk.k }} studies.
            </p>
          </section>
          <section v-if="current.leave_one_out.length">
            <h4>Leave one out</h4>
            <table class="data compact">
              <thead><tr><th>Without</th><th>Effect (95% CI)</th><th>I²</th></tr></thead>
              <tbody>
                <tr v-for="row in current.leave_one_out" :key="row.paper_id" :class="{ flips: crosses(row.lower, row.upper) !== crosses(current.pooled.lower, current.pooled.upper) }">
                  <td>{{ row.label }}</td>
                  <td class="effect">{{ fmt(row.estimate) }} [{{ fmt(row.lower) }}, {{ fmt(row.upper) }}]</td>
                  <td>{{ row.i2.toFixed(0) }}%</td>
                </tr>
              </tbody>
            </table>
            <p class="muted small">Highlighted rows change whether the interval includes no effect.</p>
          </section>
          <section>
            <h4>Subgroups</h4>
            <p class="muted small">Name a subgroup for each study (for example the setting, dose or population) to compare them.</p>
            <div class="subgroup-list">
              <label v-for="s in current.studies.filter((st) => st.estimate !== null)" :key="s.id" class="small subgroup-row">
                <span class="clip" :title="s.title">{{ s.label }}</span>
                <input :value="s.subgroup" :disabled="!canEdit" maxlength="60" placeholder="Subgroup" list="meta-subgroups" @change="setSubgroup(s, $event.target.value)" />
              </label>
              <datalist id="meta-subgroups">
                <option v-for="name in [...new Set(current.studies.map((st) => st.subgroup).filter(Boolean))]" :key="name" :value="name" />
              </datalist>
            </div>
            <template v-if="current.subgroups">
              <table class="data compact">
                <thead><tr><th>Subgroup</th><th>Studies</th><th>Effect (95% CI)</th><th>I²</th></tr></thead>
                <tbody>
                  <tr v-for="g in current.subgroups.groups" :key="g.name">
                    <td>{{ g.name }}</td><td>{{ g.k }}</td>
                    <td class="effect">{{ fmt(g.estimate) }} [{{ fmt(g.lower) }}, {{ fmt(g.upper) }}]</td>
                    <td>{{ g.i2.toFixed(0) }}%</td>
                  </tr>
                </tbody>
              </table>
              <p class="small">
                Test for subgroup differences: χ² = {{ current.subgroups.test.q.toFixed(2) }}, df = {{ current.subgroups.test.df }},
                p {{ pText(current.subgroups.test.p) }}<template v-if="current.subgroups.unassigned">; {{ current.subgroups.unassigned }} {{ current.subgroups.unassigned === 1 ? 'study has' : 'studies have' }} no subgroup</template>.
              </p>
            </template>
          </section>
        </div>
      </details>

      <details v-if="current.pooled" class="section">
        <summary>Certainty of the evidence (GRADE)</summary>
        <GradePanel :analysis="current" :can-edit="canEdit" />
      </details>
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
.section { border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 8px 12px; }
.section > summary { cursor: pointer; font-weight: 500; }
.section[open] > summary { margin-bottom: 10px; }
.methods { display: flex; flex-direction: column; gap: 8px; }
.methods label { display: flex; flex-direction: column; gap: 4px; }
.methods select { width: auto; align-self: flex-start; }
.methods .check { flex-direction: row; align-items: flex-start; gap: 8px; font-weight: normal; }
.methods .check input { width: auto; margin-top: 3px; }
.methods p { margin: 0; }
.checks { display: flex; flex-direction: column; gap: 16px; }
.checks h4 { margin: 0 0 6px; font-size: 14px; }
.checks p { margin: 0 0 6px; }
.compact { width: auto; min-width: 320px; }
.flips td { background: var(--danger-soft); }
.subgroup-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 6px 12px; margin-bottom: 8px; }
.subgroup-row { display: flex; align-items: center; gap: 6px; }
.subgroup-row .clip { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.subgroup-row input { width: 120px; min-height: 0; padding: 4px 6px; }
</style>

<script setup>
// GRADE certainty for one analysis's outcome. Domains nobody has rated
// follow the suggestion worked out from the analysis, marked as such.
import { ref, watch } from 'vue'
import { api, reportError } from '../../api.js'

const props = defineProps({
  analysis: { type: Object, required: true },
  canEdit: Boolean,
})

const grade = ref(null)
const form = ref(null)
const saving = ref(false)
const saved = ref(false)

function fill(g) {
  grade.value = g
  form.value = {
    start: g.start, importance: g.importance, comment: g.comment,
    domains: Object.fromEntries(g.domains.map((d) => [d.id, { change: d.change, note: d.note, rated: d.rated }])),
  }
}

async function load() {
  try {
    fill(await api(`/api/meta-analyses/${props.analysis.id}/grade`))
  } catch (e) {
    reportError(e, "Couldn't load the GRADE rating")
  }
}
watch(() => props.analysis, load, { immediate: true })

function change(domain, value) {
  form.value.domains[domain.id] = { ...form.value.domains[domain.id], change: Number(value), rated: true }
}

function useSuggestion(domain) {
  form.value.domains[domain.id] = { change: domain.suggested.change, note: '', rated: false }
}

async function save() {
  saving.value = true
  const ratings = Object.fromEntries(Object.entries(form.value.domains)
    .filter(([, d]) => d.rated).map(([id, d]) => [id, { change: d.change, note: d.note }]))
  try {
    fill(await api(`/api/meta-analyses/${props.analysis.id}/grade`, {
      method: 'PUT',
      body: { start: form.value.start, importance: form.value.importance, comment: form.value.comment, ratings },
    }))
    saved.value = true
    setTimeout(() => (saved.value = false), 1600)
  } catch (e) {
    reportError(e, "Couldn't save the GRADE rating")
  } finally {
    saving.value = false
  }
}

const sign = (n) => (n > 0 ? `+${n}` : String(n))
const label = (n, upgrade) => (n === 0 ? (upgrade ? 'No' : 'Not serious')
  : upgrade ? `Upgrade ${sign(n)}`
  : { '-1': 'Serious (−1)', '-2': 'Very serious (−2)', '-3': 'Extremely serious (−3)' }[n])
const UPGRADES = new Set(['large_effect', 'dose_response', 'confounding'])
</script>

<template>
  <div v-if="grade" class="grade">
    <div class="verdict" :class="grade.certainty">
      <span class="symbol" aria-hidden="true">{{ grade.symbol }}</span>
      <div>
        <strong>{{ grade.certainty_label }} certainty</strong>
        <p class="muted small">{{ grade.meaning }}</p>
      </div>
    </div>
    <div class="row">
      <label class="small">Evidence from
        <select v-model="form.start" :disabled="!canEdit">
          <option v-for="(text, id) in grade.starts" :key="id" :value="id">{{ text }}</option>
        </select>
      </label>
      <label class="small">Importance of the outcome
        <select v-model="form.importance" :disabled="!canEdit">
          <option value="">Not set</option>
          <option value="critical">Critical</option>
          <option value="important">Important</option>
          <option value="not_important">Not important</option>
        </select>
      </label>
    </div>
    <ul class="domains">
      <li v-for="d in grade.domains" :key="d.id" :class="{ upgrade: UPGRADES.has(d.id) }">
        <div class="domain-head">
          <span class="domain-label">{{ d.label }}</span>
          <select :value="form.domains[d.id].change" :disabled="!canEdit" :aria-label="d.label" @change="change(d, $event.target.value)">
            <option v-for="n in d.allowed" :key="n" :value="n">{{ label(n, UPGRADES.has(d.id)) }}</option>
          </select>
          <span v-if="!form.domains[d.id].rated" class="badge suggested" title="Worked out from the analysis; change it to decide">Suggested</span>
          <button v-else-if="canEdit" type="button" class="btn btn-ghost small-btn" @click="useSuggestion(d)">Use suggestion</button>
        </div>
        <p v-if="d.suggested.reason" class="muted small reason">{{ d.suggested.reason }}</p>
        <input v-if="form.domains[d.id].rated" v-model="form.domains[d.id].note" class="note" maxlength="1000"
          :disabled="!canEdit" :placeholder="`Why (shown in the Summary of findings)`" :aria-label="`Reason for ${d.label}`" />
      </li>
    </ul>
    <label class="small comment">Comment for the Summary of findings
      <textarea v-model="form.comment" rows="2" maxlength="2000" :disabled="!canEdit" />
    </label>
    <div v-if="canEdit" class="row end">
      <span v-if="saved" class="muted small">Saved</span>
      <button type="button" class="btn btn-primary" :disabled="saving" @click="save()">Save rating</button>
    </div>
  </div>
</template>

<style scoped>
.grade { display: flex; flex-direction: column; gap: 10px; }
.verdict { display: flex; gap: 12px; align-items: center; padding: 10px 12px; border-radius: var(--radius-sm); background: var(--surface-2, var(--accent-soft)); }
.verdict p { margin: 2px 0 0; }
.symbol { font-size: 20px; letter-spacing: 2px; color: var(--accent); }
.verdict.low .symbol, .verdict.very_low .symbol { color: var(--danger); }
.row { display: flex; gap: 10px; flex-wrap: wrap; align-items: flex-end; }
.row label { display: flex; flex-direction: column; gap: 4px; }
.row select { width: auto; }
.end { justify-content: flex-end; align-items: center; }
.domains { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
.domains li { padding: 8px 0; border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: 4px; }
.domains li.upgrade .domain-label { color: var(--text-2); }
.domain-head { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.domain-label { flex: 1 1 180px; font-weight: 500; }
.domain-head select { width: auto; min-height: 0; padding: 4px 6px; }
.reason { margin: 0; }
.note { min-height: 0; padding: 4px 6px; }
.suggested { color: var(--text-2); }
.comment { display: flex; flex-direction: column; gap: 4px; }
</style>

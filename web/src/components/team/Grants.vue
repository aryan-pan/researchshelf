<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, reportError } from '../../api.js'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  canEdit: Boolean,
  members: { type: Array, default: () => [] },
})
const emit = defineEmits(['count'])

const data = ref(null)
const editing = ref(null) // grant id or 'new'
const draft = ref({})
const today = new Date().toISOString().slice(0, 10)
const finder = ref(false)
const query = ref('')
const results = ref(null)
const searching = ref(false)
const searchError = ref('')

const blank = () => ({ title: '', funder: '', programme: '', amount: null, currency: 'USD', status: 'idea',
  deadline: '', decision_date: '', lead_id: null, link: '', notes: '' })

const totals = computed(() => Object.entries(data.value?.summary || {}))

onMounted(load)

async function load() {
  try {
    data.value = await api(`/api/projects/${props.projectId}/grants`)
    if (!query.value) query.value = (data.value.keywords || '').split(/[,\n]/).map((k) => k.trim()).filter(Boolean).slice(0, 3).join(' ')
    emit('count', data.value.grants.length)
  } catch (e) {
    reportError(e, "Couldn't load the grants")
  }
}

function startNew(prefill = {}) {
  draft.value = { ...blank(), ...prefill }
  editing.value = 'new'
}

function startEdit(g) {
  draft.value = { ...g }
  editing.value = g.id
}

async function save() {
  const body = { ...draft.value, title: draft.value.title.trim(), amount: draft.value.amount === '' ? null : draft.value.amount }
  for (const k of ['id', 'project_id', 'lead_name', 'updated_at']) delete body[k]
  try {
    if (editing.value === 'new') {
      await api(`/api/projects/${props.projectId}/grants`, { method: 'POST', body })
    } else {
      await api(`/api/grants/${editing.value}`, { method: 'PATCH', body })
    }
    editing.value = null
    await load()
  } catch (e) {
    reportError(e, "Couldn't save the grant")
  }
}

async function setStatus(g, status) {
  await api(`/api/grants/${g.id}`, { method: 'PATCH', body: { status } }).catch((e) => reportError(e, "Couldn't update"))
  await load()
}

async function remove(g) {
  if (!window.confirm(`Delete “${g.title}”?`)) return
  await api(`/api/grants/${g.id}`, { method: 'DELETE' }).catch((e) => reportError(e, "Couldn't delete"))
  editing.value = null
  await load()
}

async function search() {
  searching.value = true
  searchError.value = ''
  try {
    results.value = await api(`/api/projects/${props.projectId}/funding?q=${encodeURIComponent(query.value)}`)
  } catch (e) {
    searchError.value = e.message
  } finally {
    searching.value = false
  }
}

function money(amount, currency = 'USD') {
  if (amount == null) return ''
  try {
    return new Intl.NumberFormat(undefined, { style: 'currency', currency, maximumFractionDigits: 0 }).format(amount)
  } catch {
    return `${Math.round(amount)} ${currency}`
  }
}

function daysLeft(date) {
  const d = Math.round((new Date(date) - new Date(today)) / 86400000)
  return d < 0 ? 'passed' : d === 0 ? 'today' : d === 1 ? 'tomorrow' : `in ${d} days`
}

const statusLabel = (id) => data.value?.statuses.find((s) => s.id === id)?.label || id
</script>

<template>
  <div v-if="data">
    <p v-if="totals.length" class="totals small">
      <span v-for="[cur, t] in totals" :key="cur">
        <template v-if="t.awarded"><strong>{{ money(t.awarded, cur) }}</strong> awarded</template>
        <template v-if="t.awarded && t.pending"> · </template>
        <template v-if="t.pending"><strong>{{ money(t.pending, cur) }}</strong> under review</template>
      </span>
    </p>

    <ul v-if="data.grants.length" class="grants">
      <li v-for="g in data.grants" :key="g.id" class="grant" :class="[g.status, { editing: editing === g.id }]">
          <div class="head">
            <strong>{{ g.title }}</strong>
            <span class="badge" :class="g.status">{{ statusLabel(g.status) }}</span>
            <span v-if="g.amount != null" class="amount">{{ money(g.amount, g.currency) }}</span>
          </div>
          <p class="small muted">
            <span v-if="g.funder">{{ g.funder }}<template v-if="g.programme"> · {{ g.programme }}</template></span>
            <span v-if="g.deadline && ['idea', 'drafting'].includes(g.status)" :class="{ overdue: g.deadline < today }">
              · deadline {{ g.deadline }} ({{ daysLeft(g.deadline) }})</span>
            <span v-else-if="g.decision_date && g.status === 'submitted'"> · decision expected {{ g.decision_date }}</span>
            <span v-if="g.lead_name"> · led by {{ g.lead_name }}</span>
            <a v-if="g.link" :href="g.link" target="_blank" rel="noopener"> · call ↗</a>
          </p>
          <p v-if="g.notes" class="notes small">{{ g.notes }}</p>
          <div v-if="canEdit" class="actions">
            <button v-if="g.status === 'idea'" type="button" class="btn small-btn" @click="setStatus(g, 'drafting')">Start drafting</button>
            <button v-if="g.status === 'drafting'" type="button" class="btn small-btn" @click="setStatus(g, 'submitted')">Mark submitted</button>
            <template v-if="g.status === 'submitted'">
              <button type="button" class="btn small-btn" @click="setStatus(g, 'awarded')">Awarded 🎉</button>
              <button type="button" class="btn small-btn" @click="setStatus(g, 'declined')">Declined</button>
            </template>
            <button type="button" class="btn btn-ghost small-btn" @click="startEdit(g)">Edit</button>
          </div>
      </li>
    </ul>
    <p v-else-if="editing !== 'new'" class="muted small">
      Track funding applications here: the call, the amount, the deadline and where each one stands.
      Deadlines show up in members' calendar feeds.
    </p>

    <button v-if="canEdit && editing === null" type="button" class="btn" @click="startNew()">+ Add a grant</button>

    <form v-if="editing !== null" class="card edit" @submit.prevent="save()">
      <input v-model="draft.title" placeholder="e.g. R01: Sleep and memory in adolescents" maxlength="300" aria-label="Grant title" required />
      <div class="grid">
        <label class="small">Funder <input v-model="draft.funder" maxlength="200" placeholder="NIH, ERC, Wellcome…" /></label>
        <label class="small">Programme or call <input v-model="draft.programme" maxlength="300" /></label>
        <label class="small">Amount
          <span class="money"><input v-model.number="draft.amount" type="number" min="0" step="any" />
            <input v-model="draft.currency" maxlength="3" aria-label="Currency" class="cur" @input="draft.currency = draft.currency.toUpperCase()" /></span>
        </label>
        <label class="small">Status
          <select v-model="draft.status">
            <option v-for="s in data.statuses" :key="s.id" :value="s.id">{{ s.label }}</option>
          </select>
        </label>
        <label class="small">Deadline <input v-model="draft.deadline" type="date" /></label>
        <label class="small">Decision expected <input v-model="draft.decision_date" type="date" /></label>
        <label class="small">Lead
          <select v-model="draft.lead_id">
            <option :value="null">—</option>
            <option v-for="m in members" :key="m.id" :value="m.id">{{ m.name }}</option>
          </select>
        </label>
        <label class="small">Link to the call <input v-model="draft.link" type="url" maxlength="1000" /></label>
      </div>
      <textarea v-model="draft.notes" rows="3" placeholder="Notes: eligibility, page limits, who to ask for letters…" aria-label="Notes"></textarea>
      <div class="actions">
        <button v-if="editing !== 'new'" type="button" class="btn btn-ghost danger" @click="remove(draft)">Delete</button>
        <span class="spacer"></span>
        <button type="button" class="btn btn-ghost" @click="editing = null">Cancel</button>
        <button class="btn btn-primary" :disabled="!draft.title?.trim()">Save</button>
      </div>
    </form>

    <details v-if="data.funding_search" class="finder" :open="finder" @toggle="finder = $event.target.open">
      <summary>Who funds work like this?</summary>
      <p class="muted small">Funded awards from NIH RePORTER and the NSF award database — see programmes, amounts and investigators before you apply.</p>
      <form class="search" @submit.prevent="search()">
        <input v-model="query" placeholder="Topic, e.g. insomnia adolescents" aria-label="Search funded awards" />
        <button class="btn" :disabled="searching || query.trim().length < 3">{{ searching ? 'Searching…' : 'Search' }}</button>
      </form>
      <p v-if="searchError" class="error-text small">{{ searchError }}</p>
      <p v-else-if="results && !results.length" class="muted small">No funded awards found; try fewer or broader words.</p>
      <ul v-if="results?.length" class="awards">
        <li v-for="r in results" :key="r.source + r.id">
          <a :href="r.url" target="_blank" rel="noopener" class="title">{{ r.title }}</a>
          <p class="small muted">
            <strong>{{ r.funder }}</strong><template v-if="r.programme"> · {{ r.programme }}</template>
            <template v-if="r.amount"> · {{ money(r.amount, r.currency) }}</template>
            <template v-if="r.start"> · {{ r.start.slice(0, 4) }}–{{ (r.end || '').slice(0, 4) }}</template>
            <template v-if="r.investigators.length"> · {{ r.investigators.join(', ') }}</template>
            <template v-if="r.organization">, {{ r.organization }}</template>
          </p>
          <button v-if="canEdit" type="button" class="btn btn-ghost small-btn"
            @click="startNew({ title: `${r.funder} application${r.programme ? ` — ${r.programme}` : ''}`, funder: r.funder, programme: r.programme, notes: `Like: ${r.title} (${r.url})` })">
            + Track an application to {{ r.funder }}
          </button>
        </li>
      </ul>
    </details>
  </div>
</template>

<style scoped>
.totals { margin: 0 0 10px; }
.grants { list-style: none; padding: 0; margin: 0 0 12px; display: flex; flex-direction: column; gap: 10px; }
.grant { border: 1px solid var(--border); border-radius: var(--radius); padding: 10px 14px; background: var(--surface); }
.grant.editing { border-color: var(--accent); }
.grant.awarded { border-left: 4px solid var(--success, #2f9e44); }
.grant.declined, .grant.withdrawn { opacity: 0.7; }
.grant p { margin: 3px 0; }
.head { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; }
.amount { margin-left: auto; font-variant-numeric: tabular-nums; font-weight: 600; }
.badge { font-size: 11.5px; padding: 1px 8px; border-radius: 999px; background: var(--surface-2); color: var(--text-2); }
.badge.submitted { background: var(--accent-soft); color: var(--accent); }
.badge.awarded { color: var(--success, #2f9e44); }
.badge.declined { color: var(--danger, #c92a2a); }
.overdue { color: var(--danger, #c92a2a); }
.notes { white-space: pre-wrap; color: var(--text-2); }
.actions { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 6px; align-items: center; }
.spacer { flex: 1; }
.danger { color: var(--danger, #c92a2a); }
.edit { padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; margin-bottom: 12px; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 10px; }
.grid label { display: flex; flex-direction: column; gap: 4px; }
.money { display: flex; gap: 4px; }
.money input { min-width: 0; }
.money .cur { width: 64px; flex: none; text-transform: uppercase; }
.finder { margin-top: 18px; border-top: 1px solid var(--border); padding-top: 10px; }
.finder summary { cursor: pointer; font-weight: 600; }
.search { display: flex; gap: 8px; margin: 6px 0; }
.search input { flex: 1; min-width: 0; }
.awards { list-style: none; padding: 0; margin: 8px 0; display: flex; flex-direction: column; gap: 10px; }
.awards .title { font-weight: 600; }
.awards p { margin: 2px 0; }
</style>

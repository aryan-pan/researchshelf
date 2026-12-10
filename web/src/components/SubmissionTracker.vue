<script setup>
// Where a manuscript has been sent: status timeline per venue, the version
// that went out, and the reviewers' points with the authors' responses.
import { computed, onMounted, ref } from 'vue'
import { api, downloadText, reportError } from '../api.js'

const props = defineProps({
  manuscriptId: { type: Number, required: true },
  canEdit: { type: Boolean, default: true },
})
const emit = defineEmits(['open-version'])

const STATUSES = [
  ['planned', 'Planned'], ['submitted', 'Submitted'], ['under_review', 'Under review'],
  ['revision', 'Revisions requested'], ['resubmitted', 'Resubmitted'], ['accepted', 'Accepted'],
  ['rejected', 'Rejected'], ['withdrawn', 'Withdrawn'], ['published', 'Published'],
]
const LABEL = Object.fromEntries(STATUSES)
const TONE = {
  accepted: 'good', published: 'good', rejected: 'bad', withdrawn: 'muted', revision: 'warn',
}

const submissions = ref([])
const loading = ref(true)
const busy = ref(false)
const adding = ref(false)
const form = ref({ venue: '', status: 'planned', submitted_on: '', reference: '', url: '' })
const open = ref(null)
const paste = ref({ text: '', reviewer: 'Reviewer 1', round: 1 })

onMounted(async () => {
  try {
    submissions.value = await api(`/api/manuscripts/${props.manuscriptId}/submissions`)
    if (submissions.value.length) open.value = submissions.value[0].id
  } catch (e) {
    reportError(e, "Couldn't load submissions")
  } finally {
    loading.value = false
  }
})

async function call(path, options, message) {
  busy.value = true
  try {
    return await api(`/api/manuscripts/${props.manuscriptId}/submissions${path}`, options)
  } catch (e) {
    reportError(e, message)
    return null
  } finally {
    busy.value = false
  }
}

async function add() {
  const list = await call('', { method: 'POST', body: form.value }, "Couldn't add the submission")
  if (!list) return
  submissions.value = list
  open.value = list[0].id
  adding.value = false
  form.value = { venue: '', status: 'planned', submitted_on: '', reference: '', url: '' }
}

async function changeStatus(sub, status) {
  if (status === sub.status) return
  const note = window.prompt(`Note for “${LABEL[status]}” (optional)`, '')
  if (note === null) {
    submissions.value = [...submissions.value]
    return
  }
  const list = await call(`/${sub.id}`, { method: 'PATCH', body: { status, status_note: note } },
    "Couldn't update the status")
  if (list) submissions.value = list
}

async function saveField(sub, field, value) {
  if (sub[field] === value) return
  const list = await call(`/${sub.id}`, { method: 'PATCH', body: { [field]: value } }, "Couldn't save")
  if (list) submissions.value = list
}

async function remove(sub) {
  if (!window.confirm(`Delete the submission to ${sub.venue}? The version it sent stays in the history.`)) return
  const ok = await call(`/${sub.id}`, { method: 'DELETE' }, "Couldn't delete the submission")
  if (ok !== null) submissions.value = submissions.value.filter((s) => s.id !== sub.id)
}

async function addPoints(sub) {
  if (!paste.value.text.trim()) return
  const points = await call(`/${sub.id}/points`, {
    method: 'POST',
    body: { comment: paste.value.text, reviewer: paste.value.reviewer || 'Reviewer 1',
      round: Number(paste.value.round) || 1, split: true },
  }, "Couldn't add the reviewer's points")
  if (!points) return
  sub.points = points
  paste.value.text = ''
}

async function savePoint(sub, point, changes) {
  const updated = await call(`/${sub.id}/points/${point.id}`, { method: 'PATCH', body: changes },
    "Couldn't save the response")
  if (updated) Object.assign(point, updated)
}

async function removePoint(sub, point) {
  if (!window.confirm('Delete this point?')) return
  const ok = await call(`/${sub.id}/points/${point.id}`, { method: 'DELETE' }, "Couldn't delete the point")
  if (ok !== null) sub.points = sub.points.filter((p) => p.id !== point.id)
}

function groups(sub) {
  const out = []
  for (const p of sub.points) {
    const key = `${p.round}·${p.reviewer}`
    let group = out.find((g) => g.key === key)
    if (!group) out.push((group = { key, round: p.round, reviewer: p.reviewer, points: [] }))
    group.points.push(p)
  }
  return out
}

function progress(sub) {
  const done = sub.points.filter((p) => p.status !== 'open').length
  return sub.points.length ? `${done}/${sub.points.length} answered` : ''
}

const rounds = computed(() => (sub) => [...new Set(sub.points.map((p) => p.round))])

function letter(sub, round) {
  const query = round ? `?round=${round}` : ''
  const name = `response-to-reviewers-${sub.venue.replace(/[^A-Za-z0-9]+/g, '-').toLowerCase()}${round ? `-round-${round}` : ''}.md`
  downloadText(`/api/manuscripts/${props.manuscriptId}/submissions/${sub.id}/response.md${query}`, name)
}
</script>

<template>
  <div class="tracker">
    <p v-if="loading" class="muted small">Loading…</p>
    <p v-else-if="!submissions.length && !adding" class="muted small">
      Track where this manuscript goes: venues, decisions, the exact text you sent,
      and your answers to reviewers.
    </p>

    <button v-if="canEdit && !adding" class="btn" @click="adding = true">+ Add a submission</button>
    <form v-if="adding" class="add card" @submit.prevent="add()">
      <label>Journal or conference<input v-model="form.venue" required maxlength="300" placeholder="e.g. Nature Methods" /></label>
      <div class="grid">
        <label>Status
          <select v-model="form.status">
            <option v-for="[k, l] in STATUSES.slice(0, 2)" :key="k" :value="k">{{ l }}</option>
          </select>
        </label>
        <label v-if="form.status === 'submitted'">Submitted on<input v-model="form.submitted_on" type="date" /></label>
        <label>Manuscript number<input v-model="form.reference" maxlength="200" placeholder="optional" /></label>
      </div>
      <label>Submission system link<input v-model="form.url" type="url" maxlength="1000" placeholder="optional" /></label>
      <p v-if="form.status === 'submitted'" class="muted small">The current text is kept as the version you sent.</p>
      <div class="row-actions">
        <button type="button" class="btn btn-ghost" @click="adding = false">Cancel</button>
        <button class="btn btn-primary" :disabled="busy || !form.venue.trim()">Add</button>
      </div>
    </form>

    <article v-for="sub in submissions" :key="sub.id" class="sub card">
      <button class="sub-head" :aria-expanded="open === sub.id" @click="open = open === sub.id ? null : sub.id">
        <span class="venue">{{ sub.venue }}</span>
        <span class="status" :class="TONE[sub.status]">{{ sub.status_label }}</span>
        <span class="muted small">{{ sub.submitted_on || '' }}<template v-if="sub.reference"> · {{ sub.reference }}</template></span>
        <span class="muted small push">{{ progress(sub) }}</span>
      </button>
      <div v-if="open === sub.id" class="sub-body">
        <div class="grid">
          <label>Status
            <select :value="sub.status" :disabled="!canEdit" @change="changeStatus(sub, $event.target.value)">
              <option v-for="[k, l] in STATUSES" :key="k" :value="k">{{ l }}</option>
            </select>
          </label>
          <label>Manuscript number
            <input :value="sub.reference" :disabled="!canEdit" maxlength="200"
              @change="saveField(sub, 'reference', $event.target.value)" />
          </label>
          <label>Link
            <input :value="sub.url" :disabled="!canEdit" type="url" maxlength="1000"
              @change="saveField(sub, 'url', $event.target.value)" />
          </label>
        </div>
        <p class="small">
          <a v-if="sub.url" :href="sub.url" target="_blank" rel="noopener">Open the submission system ↗</a>
          <template v-if="sub.version_id">
            <template v-if="sub.url"> · </template>
            <button class="link-btn" @click="emit('open-version', sub.version_id)">See the version sent</button>
          </template>
        </p>
        <ol class="timeline small">
          <li v-for="(e, i) in sub.events" :key="i">
            <strong>{{ LABEL[e.status] || e.status }}</strong> · {{ e.on }}
            <span v-if="e.user_name" class="muted"> · {{ e.user_name }}</span>
            <span v-if="e.note" class="muted"> — {{ e.note }}</span>
          </li>
        </ol>
        <label>Notes
          <textarea :value="sub.notes" :disabled="!canEdit" rows="2" placeholder="Cover letter points, suggested reviewers, fees…"
            @change="saveField(sub, 'notes', $event.target.value)"></textarea>
        </label>

        <h3 class="section">Reviewer comments</h3>
        <section v-for="g in groups(sub)" :key="g.key" class="group">
          <h4>{{ g.reviewer }} <span class="muted small">· round {{ g.round }}</span></h4>
          <div v-for="(p, n) in g.points" :key="p.id" class="point" :class="p.status">
            <div class="point-head small">
              <strong>Comment {{ n + 1 }}</strong>
              <select :value="p.status" :disabled="!canEdit" aria-label="Point status"
                @change="savePoint(sub, p, { status: $event.target.value })">
                <option value="open">Open</option>
                <option value="addressed">Addressed</option>
                <option value="declined">Respectfully declined</option>
              </select>
              <button v-if="canEdit" class="btn btn-ghost btn-sm" @click="removePoint(sub, p)">Delete</button>
            </div>
            <blockquote class="point-comment">{{ p.comment }}</blockquote>
            <textarea :value="p.response" :disabled="!canEdit" rows="2" placeholder="Your response…"
              :aria-label="`Response to ${g.reviewer} comment ${n + 1}`"
              @change="savePoint(sub, p, { response: $event.target.value })"></textarea>
          </div>
        </section>
        <form v-if="canEdit" class="paste" @submit.prevent="addPoints(sub)">
          <div class="grid">
            <label>Reviewer<input v-model="paste.reviewer" maxlength="100" /></label>
            <label>Round<input v-model="paste.round" type="number" min="1" max="20" /></label>
          </div>
          <textarea v-model="paste.text" rows="4"
            placeholder="Paste a review — numbered or bulleted items (or paragraphs) become separate points."
            aria-label="Paste reviewer comments"></textarea>
          <div class="row-actions">
            <button class="btn" :disabled="busy || !paste.text.trim()">Add points</button>
          </div>
        </form>
        <div class="row-actions">
          <button v-if="canEdit" class="btn btn-ghost" @click="remove(sub)">Delete submission</button>
          <span class="push"></span>
          <template v-if="sub.points.length">
            <button v-for="r in rounds(sub)" v-show="rounds(sub).length > 1" :key="r" class="btn"
              @click="letter(sub, r)">⤓ Round {{ r }} letter</button>
            <button class="btn" @click="letter(sub)">⤓ Response letter</button>
          </template>
        </div>
      </div>
    </article>
  </div>
</template>

<style scoped>
.tracker { display: flex; flex-direction: column; gap: 10px; }
.card { border: 1px solid var(--border); border-radius: var(--radius-sm, 8px); padding: 10px 12px; }
.add, .sub-body, .paste { display: flex; flex-direction: column; gap: 8px; }
label { display: flex; flex-direction: column; gap: 3px; font-size: 13px; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 8px; }
.row-actions { display: flex; gap: 6px; justify-content: flex-end; align-items: center; flex-wrap: wrap; }
.push { margin-left: auto; }
.sub-head {
  width: 100%; display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap;
  background: none; border: 0; color: inherit; cursor: pointer; padding: 0; text-align: left; font: inherit;
}
.venue { font-weight: 600; }
.status { font-size: 12px; padding: 1px 8px; border-radius: 999px; background: var(--surface-2); }
.status.good { color: #2e9d5b; }
.status.bad { color: var(--danger); }
.status.warn { color: #b7791f; }
.status.muted { color: var(--text-2); }
.sub-body { margin-top: 10px; }
.timeline { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 2px; }
.section { font-size: 14px; margin: 6px 0 0; }
.group h4 { margin: 4px 0; font-size: 13px; }
.point { border-left: 3px solid var(--border); padding-left: 10px; margin-bottom: 8px; display: flex; flex-direction: column; gap: 4px; }
.point.addressed { border-left-color: #2e9d5b; }
.point.declined { border-left-color: var(--text-2); }
.point-head { display: flex; gap: 8px; align-items: center; }
.point-head strong { white-space: nowrap; }
.point-head select { font-size: 12px; padding: 2px 4px; width: auto; flex: 0 0 auto; }
.point-head .btn-sm { margin-left: auto; }
.point-comment { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; color: var(--text-2); font-size: 13px; }
.btn-sm { padding: 2px 8px; font-size: 12px; }
.link-btn { background: none; border: 0; padding: 0; color: var(--accent); cursor: pointer; font: inherit; }
</style>

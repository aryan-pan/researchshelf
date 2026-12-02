<script setup>
import { onMounted, ref } from 'vue'
import { api, currentUser, reportError } from '../../api.js'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  canEdit: Boolean,
  members: { type: Array, default: () => [] },
})
const emit = defineEmits(['count'])

const LABELS = { planned: 'Planned', submitted: 'Awaiting sign-off', approved: 'Signed off', changes: 'Changes requested' }
const items = ref(null)
const adding = ref(false)
const draft = ref({ title: '', due: '', owner_id: null, reviewer_id: null })
const deciding = ref(null) // {id, feedback}
const today = new Date().toISOString().slice(0, 10)

onMounted(load)

async function load() {
  try {
    items.value = await api(`/api/projects/${props.projectId}/milestones`)
    emit('count', items.value.length)
  } catch (e) {
    reportError(e, "Couldn't load the milestones")
  }
}

async function add() {
  try {
    await api(`/api/projects/${props.projectId}/milestones`, {
      method: 'POST',
      body: { ...draft.value, title: draft.value.title.trim() },
    })
    draft.value = { title: '', due: '', owner_id: draft.value.owner_id, reviewer_id: draft.value.reviewer_id }
    adding.value = false
    await load()
  } catch (e) {
    reportError(e, "Couldn't add the milestone")
  }
}

async function act(m, path, body) {
  try {
    await api(`/api/project-milestones/${m.id}/${path}`, { method: 'POST', body })
    deciding.value = null
    await load()
  } catch (e) {
    reportError(e, "Couldn't update the milestone")
  }
}

async function remove(m) {
  if (!window.confirm(`Delete “${m.title}”?`)) return
  await api(`/api/project-milestones/${m.id}`, { method: 'DELETE' }).catch((e) => reportError(e, "Couldn't delete"))
  await load()
}

function canSubmit(m) {
  return ['planned', 'changes'].includes(m.status) && (props.canEdit || m.owner_id === currentUser.value?.id)
}
</script>

<template>
  <div>
    <ol v-if="items?.length" class="timeline">
      <li v-for="m in items" :key="m.id" class="ms" :class="m.status">
        <span class="dot" aria-hidden="true"></span>
        <div class="ms-body">
          <div class="ms-head">
            <strong>{{ m.title }}</strong>
            <span class="badge" :class="m.status">{{ LABELS[m.status] }}</span>
          </div>
          <p class="small muted">
            <span v-if="m.due" :class="{ overdue: m.status !== 'approved' && m.due < today }">Due {{ m.due }}</span>
            <span v-if="m.owner_name"> · {{ m.owner_name }}</span>
            <span v-if="m.reviewer_name"> · reviewed by {{ m.reviewer_name }}</span>
          </p>
          <p v-if="m.feedback" class="feedback small">
            <strong>{{ m.decided_by_name }}:</strong> {{ m.feedback }}
          </p>
          <div class="ms-actions">
            <button v-if="canSubmit(m)" type="button" class="btn small-btn" @click="act(m, 'submit')">
              {{ m.status === 'changes' ? 'Resubmit for sign-off' : 'Submit for sign-off' }}
            </button>
            <template v-if="m.status === 'submitted' && m.can_decide">
              <button type="button" class="btn btn-primary small-btn" @click="act(m, 'decision', { approve: true, feedback: '' })">Sign off</button>
              <button type="button" class="btn small-btn" @click="deciding = { id: m.id, feedback: '' }">Request changes</button>
            </template>
            <button v-if="canEdit" type="button" class="btn btn-ghost small-btn" @click="remove(m)">Delete</button>
          </div>
          <form v-if="deciding?.id === m.id" class="decide" @submit.prevent="act(m, 'decision', { approve: false, feedback: deciding.feedback })">
            <textarea v-model="deciding.feedback" rows="3" placeholder="What needs to change?" aria-label="Feedback"></textarea>
            <div class="ms-actions">
              <button type="button" class="btn btn-ghost small-btn" @click="deciding = null">Cancel</button>
              <button class="btn btn-primary small-btn" :disabled="!deciding.feedback.trim()">Send back</button>
            </div>
          </form>
        </div>
      </li>
    </ol>
    <button v-if="canEdit && !adding" type="button" class="btn" @click="adding = true">+ Add a milestone</button>
    <form v-if="adding" class="card add" @submit.prevent="add()">
      <input v-model="draft.title" placeholder="e.g. Literature review chapter" maxlength="300" aria-label="Milestone" required />
      <div class="add-grid">
        <label class="small">Due <input v-model="draft.due" type="date" /></label>
        <label class="small">Whose
          <select v-model="draft.owner_id">
            <option :value="null">Mine</option>
            <option v-for="mem in members" :key="mem.id" :value="mem.id">{{ mem.name }}</option>
          </select>
        </label>
        <label class="small">Signed off by
          <select v-model="draft.reviewer_id">
            <option :value="null">Any project owner</option>
            <option v-for="mem in members" :key="mem.id" :value="mem.id">{{ mem.name }}</option>
          </select>
        </label>
      </div>
      <div class="ms-actions">
        <button type="button" class="btn btn-ghost" @click="adding = false">Cancel</button>
        <button class="btn btn-primary" :disabled="!draft.title.trim()">Add</button>
      </div>
    </form>
  </div>
</template>

<style scoped>
.timeline { list-style: none; margin: 0 0 14px; padding: 0; }
.ms { display: flex; gap: 12px; position: relative; padding-bottom: 16px; }
.ms:not(:last-child)::before { content: ''; position: absolute; left: 5px; top: 16px; bottom: 0; width: 2px; background: var(--border); }
.dot { width: 12px; height: 12px; border-radius: 50%; border: 2px solid var(--border-strong); background: var(--surface); margin-top: 4px; flex: none; }
.ms.submitted .dot { border-color: var(--accent); }
.ms.approved .dot { border-color: var(--success, #2f9e44); background: var(--success, #2f9e44); }
.ms.changes .dot { border-color: var(--danger, #c92a2a); }
.ms-body { flex: 1; min-width: 0; }
.ms-body p { margin: 2px 0; }
.ms-head { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.badge { font-size: 11.5px; padding: 1px 8px; border-radius: 999px; background: var(--surface-2); color: var(--text-2); }
.badge.submitted { background: var(--accent-soft); color: var(--accent); }
.badge.approved { color: var(--success, #2f9e44); }
.badge.changes { color: var(--danger, #c92a2a); }
.overdue { color: var(--danger, #c92a2a); }
.feedback { background: var(--surface-2); border-radius: var(--radius-sm); padding: 6px 10px; white-space: pre-wrap; }
.ms-actions { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 6px; }
.decide { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }
.add { padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
.add-grid { display: flex; gap: 10px; flex-wrap: wrap; }
.add-grid label { display: flex; flex-direction: column; gap: 4px; }
</style>

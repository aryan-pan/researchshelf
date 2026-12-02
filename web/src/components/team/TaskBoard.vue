<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, currentUser, reportError } from '../../api.js'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  canEdit: Boolean,
  members: { type: Array, default: () => [] },
})
const emit = defineEmits(['count'])

const COLUMNS = [
  { id: 'todo', label: 'To do' },
  { id: 'doing', label: 'Doing' },
  { id: 'done', label: 'Done' },
]
const tasks = ref(null)
const draft = ref({ title: '', assignee_id: null, due: '' })
const editing = ref(null)
const mineOnly = ref(false)

const shown = computed(() =>
  (tasks.value || []).filter((t) => !mineOnly.value || t.assignee_id === currentUser.value?.id),
)
const today = new Date().toISOString().slice(0, 10)

onMounted(load)

async function load() {
  try {
    tasks.value = await api(`/api/projects/${props.projectId}/tasks`)
    emit('count', tasks.value.length)
  } catch (e) {
    reportError(e, "Couldn't load the tasks")
  }
}

function column(id) {
  return shown.value.filter((t) => t.status === id)
}

async function add() {
  const title = draft.value.title.trim()
  if (!title) return
  try {
    await api(`/api/projects/${props.projectId}/tasks`, {
      method: 'POST',
      body: { title, assignee_id: draft.value.assignee_id || null, due: draft.value.due },
    })
    draft.value = { title: '', assignee_id: draft.value.assignee_id, due: '' }
    await load()
  } catch (e) {
    reportError(e, "Couldn't add the task")
  }
}

function canMove(task) {
  return props.canEdit || task.assignee_id === currentUser.value?.id
}

async function patch(task, body) {
  try {
    const updated = await api(`/api/project-tasks/${task.id}`, { method: 'PATCH', body })
    Object.assign(task, updated)
  } catch (e) {
    reportError(e, "Couldn't update the task")
  }
}

function move(task, step) {
  const order = COLUMNS.map((c) => c.id)
  const next = order[order.indexOf(task.status) + step]
  if (next) patch(task, { status: next })
}

function startEdit(task) {
  editing.value = { id: task.id, title: task.title, notes: task.notes, assignee_id: task.assignee_id, due: task.due }
}

async function saveEdit(task) {
  const { title, notes, assignee_id, due } = editing.value
  await patch(task, { title: title.trim() || task.title, notes, assignee_id: assignee_id || null, due })
  editing.value = null
}

async function remove(task) {
  if (!window.confirm(`Delete “${task.title}”?`)) return
  try {
    await api(`/api/project-tasks/${task.id}`, { method: 'DELETE' })
    await load()
  } catch (e) {
    reportError(e, "Couldn't delete the task")
  }
}
</script>

<template>
  <div>
    <form v-if="canEdit" class="add-row" @submit.prevent="add()">
      <input v-model="draft.title" placeholder="Add a task…" maxlength="300" aria-label="New task" />
      <select v-model="draft.assignee_id" aria-label="Assign to">
        <option :value="null">Anyone</option>
        <option v-for="m in members" :key="m.id" :value="m.id">{{ m.name }}</option>
      </select>
      <input v-model="draft.due" type="date" aria-label="Due date" />
      <button class="btn btn-primary" :disabled="!draft.title.trim()">Add</button>
    </form>
    <label v-if="tasks?.length" class="mine small muted">
      <input v-model="mineOnly" type="checkbox" /> Only mine
    </label>
    <div v-if="tasks" class="board">
      <section v-for="col in COLUMNS" :key="col.id" class="col">
        <h3 class="col-title">{{ col.label }} <span class="muted">{{ column(col.id).length }}</span></h3>
        <article v-for="t in column(col.id)" :key="t.id" class="task card" :class="{ done: t.status === 'done' }">
          <template v-if="editing?.id === t.id">
            <input v-model="editing.title" maxlength="300" aria-label="Title" />
            <textarea v-model="editing.notes" rows="3" placeholder="Notes" aria-label="Notes"></textarea>
            <select v-model="editing.assignee_id" aria-label="Assignee">
              <option :value="null">Anyone</option>
              <option v-for="m in members" :key="m.id" :value="m.id">{{ m.name }}</option>
            </select>
            <input v-model="editing.due" type="date" aria-label="Due date" />
            <div class="task-actions">
              <button type="button" class="btn btn-ghost small-btn" @click="remove(t)">Delete</button>
              <span class="spacer"></span>
              <button type="button" class="btn btn-ghost small-btn" @click="editing = null">Cancel</button>
              <button type="button" class="btn btn-primary small-btn" @click="saveEdit(t)">Save</button>
            </div>
          </template>
          <template v-else>
            <p class="task-title">{{ t.title }}</p>
            <p v-if="t.notes" class="small muted task-notes">{{ t.notes }}</p>
            <p class="small task-meta">
              <span v-if="t.assignee_name">{{ t.assignee_name }}</span>
              <span v-if="t.due" :class="{ overdue: t.status !== 'done' && t.due < today }">due {{ t.due }}</span>
              <router-link v-if="t.paper" :to="`/papers/${t.paper.id}`">{{ t.paper.title }}</router-link>
            </p>
            <div v-if="canMove(t)" class="task-actions">
              <button v-if="t.status !== 'todo'" type="button" class="btn btn-ghost small-btn" :aria-label="`Move ${t.title} back`" @click="move(t, -1)">←</button>
              <span class="spacer"></span>
              <button v-if="canEdit" type="button" class="btn btn-ghost small-btn" @click="startEdit(t)">Edit</button>
              <button v-if="t.status !== 'done'" type="button" class="btn btn-ghost small-btn" :aria-label="`Move ${t.title} on`" @click="move(t, 1)">→</button>
            </div>
          </template>
        </article>
      </section>
    </div>
  </div>
</template>

<style scoped>
.add-row { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
.add-row > * { width: auto; }
.add-row input:first-child { flex: 1 1 220px; }
.mine { display: inline-flex; gap: 6px; align-items: center; margin-bottom: 10px; }
.mine input { width: auto; min-height: 0; }
.board { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
@media (max-width: 760px) { .board { grid-template-columns: 1fr; } }
.col { background: var(--surface-2); border-radius: var(--radius-sm); padding: 10px; display: flex; flex-direction: column; gap: 8px; min-height: 80px; }
.col-title { font-size: 13px; margin: 0 0 2px; text-transform: uppercase; letter-spacing: 0.04em; }
.task { padding: 10px 12px; display: flex; flex-direction: column; gap: 6px; }
.task.done .task-title { text-decoration: line-through; color: var(--text-2); }
.task-title { margin: 0; font-weight: 500; }
.task-notes { margin: 0; white-space: pre-wrap; }
.task-meta { margin: 0; display: flex; flex-wrap: wrap; gap: 4px 10px; color: var(--text-2); }
.overdue { color: var(--danger, #c92a2a); }
.task-actions { display: flex; align-items: center; gap: 4px; }
.spacer { flex: 1; }
</style>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, reportError } from '../../api.js'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  canEdit: Boolean,
  members: { type: Array, default: () => [] },
  papers: { type: Array, default: () => [] },
})
const emit = defineEmits(['count'])

const sessions = ref(null)
const adding = ref(false)
const draft = ref(blank())
const notesFor = ref(null) // {id, text}

function blank() {
  return { when: '', title: '', place: '', paper_id: null, presenter_id: null, agenda: '' }
}
function when(s) {
  return new Date(s.starts_at.endsWith('Z') ? s.starts_at : `${s.starts_at}Z`)
}
const now = Date.now()
const upcoming = computed(() => (sessions.value || []).filter((s) => when(s).getTime() >= now - 3 * 3600e3))
const past = computed(() => (sessions.value || []).filter((s) => when(s).getTime() < now - 3 * 3600e3).reverse())

onMounted(load)

async function load() {
  try {
    sessions.value = await api(`/api/projects/${props.projectId}/sessions`)
    emit('count', sessions.value.length)
  } catch (e) {
    reportError(e, "Couldn't load the reading group")
  }
}

async function schedule() {
  const d = draft.value
  try {
    await api(`/api/projects/${props.projectId}/sessions`, {
      method: 'POST',
      body: {
        starts_at: new Date(d.when).toISOString(), title: d.title, place: d.place,
        paper_id: d.paper_id, presenter_id: d.presenter_id, agenda: d.agenda,
      },
    })
    draft.value = blank()
    adding.value = false
    await load()
  } catch (e) {
    reportError(e, "Couldn't schedule the session")
  }
}

async function answer(s, value) {
  try {
    Object.assign(s, await api(`/api/reading-sessions/${s.id}/rsvp`, { method: 'PUT', body: { answer: value } }))
  } catch (e) {
    reportError(e, "Couldn't save your answer")
  }
}

async function saveNotes(s) {
  try {
    Object.assign(s, await api(`/api/reading-sessions/${s.id}`, { method: 'PATCH', body: { takeaways: notesFor.value.text } }))
    notesFor.value = null
  } catch (e) {
    reportError(e, "Couldn't save the takeaways")
  }
}

async function remove(s) {
  if (!window.confirm('Cancel this session?')) return
  await api(`/api/reading-sessions/${s.id}`, { method: 'DELETE' }).catch((e) => reportError(e, "Couldn't cancel"))
  await load()
}

function label(s) {
  return s.title || s.paper?.title || 'Reading group'
}
function fmt(s) {
  return when(s).toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}
</script>

<template>
  <div>
    <div v-if="canEdit" class="top">
      <button v-if="!adding" type="button" class="btn" @click="adding = true">+ Schedule a session</button>
    </div>
    <form v-if="adding" class="card add" @submit.prevent="schedule()">
      <div class="grid">
        <label class="small">When <input v-model="draft.when" type="datetime-local" required /></label>
        <label class="small">Paper
          <select v-model="draft.paper_id">
            <option :value="null">— none —</option>
            <option v-for="p in papers" :key="p.id" :value="p.id">{{ p.title }}</option>
          </select>
        </label>
        <label class="small">Presenter
          <select v-model="draft.presenter_id">
            <option :value="null">— nobody yet —</option>
            <option v-for="m in members" :key="m.id" :value="m.id">{{ m.name }}</option>
          </select>
        </label>
        <label class="small">Where <input v-model="draft.place" maxlength="500" placeholder="Room, or a video link" /></label>
      </div>
      <input v-model="draft.title" maxlength="300" placeholder="Title (optional — the paper's title otherwise)" aria-label="Title" />
      <textarea v-model="draft.agenda" rows="2" placeholder="Agenda or questions to bring (optional)" aria-label="Agenda"></textarea>
      <div class="actions">
        <button type="button" class="btn btn-ghost" @click="adding = false">Cancel</button>
        <button class="btn btn-primary" :disabled="!draft.when">Schedule</button>
      </div>
    </form>

    <p v-if="sessions && !sessions.length && !adding" class="muted small">No sessions yet.</p>
    <article v-for="s in upcoming" :key="s.id" class="card session">
      <div class="when">{{ fmt(s) }}</div>
      <h3 class="s-title">{{ label(s) }}</h3>
      <p class="small muted">
        <span v-if="s.presenter_name">Presented by {{ s.presenter_name }}</span>
        <span v-if="s.place"> · {{ s.place }}</span>
      </p>
      <p v-if="s.paper" class="small">
        <router-link :to="`/papers/${s.paper.id}/read`">Read the paper →</router-link>
        <span class="muted"> highlights and comments there are shared with the group</span>
      </p>
      <p v-if="s.agenda" class="small agenda">{{ s.agenda }}</p>
      <div class="rsvp" role="group" aria-label="Are you coming?">
        <button v-for="a in ['going', 'maybe', 'no']" :key="a" type="button" class="chip"
          :class="{ active: s.my_answer === a }" @click="answer(s, a)">{{ { going: 'Going', maybe: 'Maybe', no: "Can't" }[a] }}</button>
        <span class="small muted">{{ s.going.length }} going<template v-if="s.maybe.length">, {{ s.maybe.length }} maybe</template></span>
        <span class="spacer"></span>
        <button v-if="canEdit" type="button" class="btn btn-ghost small-btn" @click="remove(s)">Cancel session</button>
      </div>
    </article>

    <details v-if="past.length" class="past" open>
      <summary class="small muted">Past sessions ({{ past.length }})</summary>
      <article v-for="s in past" :key="s.id" class="card session">
        <div class="when">{{ fmt(s) }}</div>
        <h3 class="s-title">{{ label(s) }}</h3>
        <p v-if="s.takeaways && notesFor?.id !== s.id" class="small agenda">{{ s.takeaways }}</p>
        <form v-if="notesFor?.id === s.id" class="notes" @submit.prevent="saveNotes(s)">
          <textarea v-model="notesFor.text" rows="3" placeholder="What did the group take away?" aria-label="Takeaways"></textarea>
          <div class="actions">
            <button type="button" class="btn btn-ghost small-btn" @click="notesFor = null">Cancel</button>
            <button class="btn btn-primary small-btn">Save</button>
          </div>
        </form>
        <button v-else-if="canEdit" type="button" class="btn btn-ghost small-btn" @click="notesFor = { id: s.id, text: s.takeaways }">
          {{ s.takeaways ? 'Edit takeaways' : '+ Takeaways' }}
        </button>
      </article>
    </details>
  </div>
</template>

<style scoped>
.top { margin-bottom: 10px; }
.add { padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; margin-bottom: 12px; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; }
.grid label { display: flex; flex-direction: column; gap: 4px; }
.actions { display: flex; gap: 8px; justify-content: flex-end; }
.session { padding: 12px 14px; margin-bottom: 10px; }
.session p { margin: 4px 0; }
.when { font-size: 12.5px; color: var(--accent); font-weight: 600; }
.s-title { margin: 2px 0; font-size: 16px; }
.agenda { white-space: pre-wrap; }
.rsvp { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; margin-top: 8px; }
.rsvp .chip.active { background: var(--accent-soft); color: var(--accent); border-color: var(--accent); }
.spacer { flex: 1; }
.past summary { cursor: pointer; margin: 8px 0; }
.notes { display: flex; flex-direction: column; gap: 6px; }
</style>

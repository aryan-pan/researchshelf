<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { api, currentUser, downloadText } from '../api.js'
import Modal from '../components/Modal.vue'
import PaperList from '../components/PaperList.vue'

const props = defineProps({ id: String })

const library = ref(null)
const papers = ref([])
const activity = ref([])
const query = ref('')
const statusFilter = ref('')
const scanReport = ref(null)
const scanning = ref(false)
const showMembers = ref(false)
const showActivity = ref(false)
const memberForm = ref({ email: '', role: 'viewer' })
const memberError = ref('')

const canEdit = computed(() =>
  library.value && (['editor', 'owner'].includes(library.value.my_role) || currentUser.value?.is_admin)
)
const canOwn = computed(() =>
  library.value && (library.value.my_role === 'owner' || currentUser.value?.is_admin)
)

const filters = [
  { value: '', label: 'All' },
  { value: 'unread', label: 'Inbox' },
  { value: 'reading', label: 'Reading' },
  { value: 'read', label: 'Read' },
]

onMounted(load)
watch([query, statusFilter], loadPapers)

async function load() {
  library.value = await api(`/api/libraries/${props.id}`)
  await Promise.all([loadPapers(), loadActivity()])
}

async function loadPapers() {
  const params = new URLSearchParams()
  if (query.value) params.set('q', query.value)
  if (statusFilter.value) params.set('status', statusFilter.value)
  const qs = params.toString()
  papers.value = await api(`/api/libraries/${props.id}/papers${qs ? '?' + qs : ''}`)
}

async function loadActivity() {
  activity.value = await api(`/api/libraries/${props.id}/activity`)
}

async function scan() {
  scanning.value = true
  scanReport.value = null
  try {
    scanReport.value = await api(`/api/libraries/${props.id}/scan`, { method: 'POST' })
    await Promise.all([loadPapers(), loadActivity()])
  } catch (e) {
    scanReport.value = { error: e.message }
  } finally {
    scanning.value = false
  }
}

async function addMember() {
  memberError.value = ''
  try {
    await api(`/api/libraries/${props.id}/members`, { method: 'POST', body: memberForm.value })
    memberForm.value = { email: '', role: 'viewer' }
    library.value = await api(`/api/libraries/${props.id}`)
  } catch (e) {
    memberError.value = e.message
  }
}

function eventLine(event) {
  if (event.type === 'added') return `added to the library`
  if (event.type === 'reading') return `${event.user_name} started reading`
  return `${event.user_name} finished reading`
}

function timeAgo(iso) {
  const seconds = (Date.now() - new Date(iso + (iso.endsWith('Z') ? '' : 'Z')).getTime()) / 1000
  if (seconds < 90) return 'just now'
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h ago`
  return `${Math.round(seconds / 86400)}d ago`
}
</script>

<template>
  <div v-if="library" class="library">
    <header class="page-head">
      <div>
        <h1 class="display page-title">{{ library.name }}</h1>
        <p class="muted small">{{ library.paper_count }} papers · you are {{ library.my_role }}</p>
      </div>
      <div class="actions">
        <button v-if="canEdit" class="btn" :disabled="scanning" @click="scan">
          {{ scanning ? 'Scanning…' : '⟳ Scan folder' }}
        </button>
        <button class="btn" @click="downloadText(`/api/libraries/${id}/export.bib`, `${library.name}.bib`)">
          ↓ BibTeX
        </button>
        <button class="btn" @click="downloadText(`/api/libraries/${id}/notes/export.md`, `${library.name}-notes.md`)">
          ↓ My notes
        </button>
        <button v-if="canOwn" class="btn" @click="showMembers = true">Members</button>
        <button class="btn" @click="showActivity = !showActivity">
          {{ showActivity ? 'Hide activity' : 'Activity' }}
        </button>
      </div>
    </header>

    <p v-if="scanReport" class="small scan-report" :class="{ 'error-text': scanReport.error }">
      <template v-if="scanReport.error">Scan failed: {{ scanReport.error }}</template>
      <template v-else>
        Scan complete — {{ scanReport.added }} added, {{ scanReport.skipped }} already indexed<template
          v-if="scanReport.errors?.length">, {{ scanReport.errors.length }} unreadable</template>.
      </template>
    </p>

    <div class="layout" :class="{ 'with-activity': showActivity }">
      <div class="main-col">
        <div class="toolbar">
          <input
            v-model="query" type="search" placeholder="Search title, authors, venue, DOI…"
            class="search" aria-label="Search papers"
          />
          <div class="chips" role="tablist">
            <button
              v-for="f in filters" :key="f.value" class="chip"
              :class="{ active: statusFilter === f.value }"
              @click="statusFilter = f.value"
            >{{ f.label }}</button>
          </div>
        </div>

        <PaperList v-if="papers.length" :papers="papers" />
        <div v-else class="empty card">
          <span class="glyph">🔍</span>
          <template v-if="query || statusFilter">Nothing matches this filter.</template>
          <template v-else-if="canEdit">No papers yet — drop PDFs into
            <span class="mono">{{ library.folder_path }}</span> and scan.</template>
          <template v-else>No papers yet.</template>
        </div>
      </div>

      <aside v-if="showActivity" class="activity card">
        <h2 class="activity-title">Team activity</h2>
        <ul v-if="activity.length" class="activity-list">
          <li v-for="(event, i) in activity" :key="i">
            <span class="dot" :class="{ read: event.type === 'read', reading: event.type === 'reading' }"></span>
            <span>
              <router-link :to="`/papers/${event.paper_id}`" class="activity-paper">{{ event.paper_title }}</router-link>
              <span class="muted small"> {{ eventLine(event) }} · {{ timeAgo(event.at) }}</span>
            </span>
          </li>
        </ul>
        <p v-else class="muted small">Nothing yet.</p>
      </aside>
    </div>

    <Modal v-if="showMembers" title="Members" @close="showMembers = false">
      <ul class="member-list">
        <li v-for="member in library.members" :key="member.user.id">
          <span>
            {{ member.user.name }}
            <span class="muted small">{{ member.user.email }}</span>
          </span>
          <span class="badge">{{ member.role }}</span>
        </li>
      </ul>
      <form class="member-form" @submit.prevent="addMember">
        <label for="member-email">Add or update a member</label>
        <div class="member-row">
          <input id="member-email" v-model="memberForm.email" type="email" required placeholder="colleague@lab.edu" />
          <select v-model="memberForm.role" aria-label="Role">
            <option value="viewer">viewer</option>
            <option value="editor">editor</option>
            <option value="owner">owner</option>
          </select>
        </div>
        <p v-if="memberError" class="error-text">{{ memberError }}</p>
        <button class="btn btn-primary">Add member</button>
      </form>
    </Modal>
  </div>
</template>

<style scoped>
.page-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 18px;
}
.page-title { font-size: clamp(22px, 4vw, 28px); }
.actions { display: flex; flex-wrap: wrap; gap: 8px; }

.scan-report { margin-bottom: 12px; color: var(--read); }
.scan-report.error-text { color: var(--danger); }

.layout { display: flex; flex-direction: column; gap: 16px; }
@media (min-width: 900px) {
  .layout.with-activity { display: grid; grid-template-columns: 1fr 290px; align-items: start; }
}

.toolbar { display: flex; flex-direction: column; gap: 10px; margin-bottom: 14px; }
.chips { display: flex; gap: 8px; overflow-x: auto; }
@media (min-width: 640px) {
  .toolbar { flex-direction: row; align-items: center; }
  .search { max-width: 340px; }
}

.activity { padding: 16px; }
.activity-title { font-size: 14px; margin-bottom: 12px; color: var(--text-2); text-transform: uppercase; letter-spacing: 0.05em; }
.activity-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 12px; }
.activity-list li { display: flex; gap: 9px; align-items: baseline; }
.activity-list .dot { position: relative; top: -1px; }
.activity-paper { color: var(--text); font-weight: 550; }

.member-list { list-style: none; padding: 0; margin: 10px 0 18px; display: flex; flex-direction: column; gap: 10px; }
.member-list li { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
.member-list .muted { display: block; }
.member-form { display: flex; flex-direction: column; gap: 10px; border-top: 1px solid var(--border); padding-top: 16px; }
.member-row { display: flex; gap: 8px; }
.member-row select { width: 110px; flex: none; }
</style>

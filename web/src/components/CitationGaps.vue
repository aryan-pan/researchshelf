<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { api, currentUser } from '../api.js'

const props = defineProps({
  projectId: { type: [String, Number], required: true },
  paperCount: { type: Number, default: 0 },
})
const gaps = ref([])
const loading = ref(false)
const error = ref('')
const minShared = ref(2)
const libraries = ref([])
const libraryId = ref('')
const status = ref({}) // gap key -> 'adding' | 'added' | error string

const editable = computed(() =>
  libraries.value.filter(
    (l) => ['editor', 'owner'].includes(l.my_role) || currentUser.value?.is_admin
  )
)
const open = computed(() => gaps.value.filter((g) => status.value[g.key] !== 'added'))

onMounted(async () => {
  libraries.value = await api('/api/libraries').catch(() => [])
  if (editable.value.length) libraryId.value = editable.value[0].id
  await load()
})

watch(minShared, load)

let request = 0

async function load() {
  const current = ++request
  loading.value = true
  error.value = ''
  try {
    const result = await api(`/api/projects/${props.projectId}/gaps?min_shared=${minShared.value}`)
    if (current === request) gaps.value = result
  } catch (e) {
    if (current === request) error.value = e.message
  } finally {
    if (current === request) loading.value = false
  }
}

function identifier(gap) {
  return gap.arxiv_id || gap.doi || ''
}

async function add(gap) {
  const query = identifier(gap)
  if (!query || !libraryId.value) return
  status.value = { ...status.value, [gap.key]: 'adding' }
  try {
    await api(`/api/libraries/${libraryId.value}/resolve`, {
      method: 'POST',
      body: { query, allow_fileless: true },
    })
    status.value = { ...status.value, [gap.key]: 'added' }
  } catch (e) {
    status.value = {
      ...status.value,
      [gap.key]: e.status === 409 ? 'Already in library' : e.message,
    }
  }
}
</script>

<template>
  <section class="gaps">
    <div class="gaps-head">
      <div>
        <h3 class="gaps-title">Gaps in the chain</h3>
        <p class="muted small gaps-intro">
          Works this project's papers cite that you don't have yet — the
          citation chains you would otherwise walk by hand. Ranked by how many
          of your {{ paperCount }} papers cite them.
        </p>
      </div>
      <div class="gaps-controls">
        <label class="muted small" for="gap-min">Cited by at least</label>
        <select id="gap-min" v-model.number="minShared" class="gap-min">
          <option :value="1">1 paper</option>
          <option :value="2">2 papers</option>
          <option :value="3">3 papers</option>
          <option :value="5">5 papers</option>
        </select>
        <select
          v-if="editable.length" v-model="libraryId"
          aria-label="Add gaps to library" class="gap-lib"
        >
          <option v-for="l in editable" :key="l.id" :value="l.id">Add to: {{ l.name }}</option>
        </select>
      </div>
    </div>

    <p v-if="error" class="error-text small">{{ error }}</p>
    <p v-else-if="loading" class="muted small gaps-status">Reading reference lists…</p>

    <ul v-else-if="open.length" class="gap-list">
      <li v-for="gap in open" :key="gap.key" class="card gap-row">
        <div class="gap-body">
          <span class="display gap-name">{{ gap.title || 'Untitled reference' }}</span>
          <span class="muted small">
            <template v-if="gap.year">{{ gap.year }} · </template>
            <template v-if="gap.doi">doi:{{ gap.doi }}</template>
            <template v-else-if="gap.arxiv_id">arXiv:{{ gap.arxiv_id }}</template>
            <template v-else>no identifier in the reference list</template>
          </span>
          <span class="gap-cited small">
            <span class="badge accent">cited by {{ gap.citing_count }}</span>
            <span class="muted gap-citers">{{ gap.citing_papers.map((p) => p.title).join(' · ') }}</span>
          </span>
        </div>
        <div class="gap-action">
          <button
            v-if="identifier(gap)" class="btn btn-primary"
            :disabled="!libraryId || status[gap.key] === 'adding'" @click="add(gap)"
          >{{ status[gap.key] === 'adding' ? 'Adding…' : '+ Add to library' }}</button>
          <a
            v-else class="muted small"
            :href="`https://scholar.google.com/scholar?q=${encodeURIComponent(gap.title)}`"
            target="_blank" rel="noopener"
          >look up ↗</a>
          <span
            v-if="status[gap.key] && !['adding', 'added'].includes(status[gap.key])"
            class="error-text tiny"
          >{{ status[gap.key] }}</span>
        </div>
      </li>
    </ul>

    <div v-else class="empty card">
      <span class="glyph">🕳️</span>
      No gaps at this threshold. “Fetch citations” pulls the reference lists
      this reads from — then anything several of your papers cite but you
      don't hold shows up here.
    </div>
  </section>
</template>

<style scoped>
.gaps { margin-top: 22px; }
.gaps-head {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 12px;
}
.gaps-title {
  font-size: 13px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-2);
}
.gaps-intro { margin-top: 4px; max-width: 520px; line-height: 1.55; }
.gaps-controls { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.gap-min { width: 110px; }
.gap-lib { max-width: 200px; }
.gaps-status { padding: 8px 0; }

.gap-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.gap-row {
  display: flex;
  gap: 14px;
  padding: 14px 16px;
  justify-content: space-between;
  align-items: flex-start;
}
.gap-body { display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.gap-name { font-size: 15px; }
.gap-cited { display: flex; gap: 8px; align-items: baseline; min-width: 0; }
.gap-citers { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.gap-action { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; flex: none; }
.tiny { font-size: 11px; max-width: 140px; text-align: right; }
@media (max-width: 560px) {
  .gap-row { flex-direction: column; }
  .gap-action { align-items: flex-start; }
}
</style>

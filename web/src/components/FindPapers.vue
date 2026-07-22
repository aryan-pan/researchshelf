<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, currentUser } from '../api.js'
import Modal from './Modal.vue'

const emit = defineEmits(['close'])

const query = ref('')
const results = ref([])
const searching = ref(false)
const searched = ref(false)
const error = ref('')
const libraries = ref([])
const libraryId = ref('')
const status = ref({}) // result key -> 'adding' | 'added' | error string
const input = ref(null)
let debounce = null

const editable = computed(() =>
  libraries.value.filter(
    (l) => ['editor', 'owner'].includes(l.my_role) || currentUser.value?.is_admin
  )
)

onMounted(async () => {
  libraries.value = await api('/api/libraries')
  if (editable.value.length) libraryId.value = editable.value[0].id
  input.value?.focus()
})

function onInput() {
  clearTimeout(debounce)
  debounce = setTimeout(search, 400)
}

async function search() {
  const q = query.value.trim()
  if (q.length < 3) {
    results.value = []
    searched.value = false
    return
  }
  searching.value = true
  error.value = ''
  try {
    results.value = await api(`/api/search?q=${encodeURIComponent(q)}`)
    searched.value = true
  } catch (e) {
    error.value = e.message
  } finally {
    searching.value = false
  }
}

function keyOf(r) {
  return r.arxiv_id || r.doi || r.title
}

async function add(r) {
  if (!libraryId.value) return
  const key = keyOf(r)
  status.value = { ...status.value, [key]: 'adding' }
  try {
    if (r.arxiv_id || r.doi) {
      await api(`/api/libraries/${libraryId.value}/resolve`, {
        method: 'POST',
        body: { query: r.arxiv_id || r.doi, allow_fileless: true },
      })
    } else {
      await api(`/api/libraries/${libraryId.value}/papers`, {
        method: 'POST',
        body: {
          title: r.title, authors: r.authors, year: r.year,
          venue: r.venue, doi: r.doi, arxiv_id: r.arxiv_id, abstract: r.abstract,
        },
      })
    }
    status.value = { ...status.value, [key]: 'added' }
  } catch (e) {
    status.value = { ...status.value, [key]: e.status === 409 ? 'Already in library' : e.message }
  }
}
</script>

<template>
  <Modal title="Find papers" wide @close="emit('close')">
    <div class="find-controls">
      <input
        ref="input" v-model="query" type="search"
        placeholder="Search arXiv and OpenAlex — title, author, topic…"
        class="find-input" @input="onInput" @keyup.enter="search"
      />
      <select v-if="editable.length" v-model="libraryId" aria-label="Add to library" class="find-lib">
        <option v-for="l in editable" :key="l.id" :value="l.id">Add to: {{ l.name }}</option>
      </select>
    </div>
    <p v-if="!editable.length" class="muted small find-note">
      Create a library first — then results can be added to it.
    </p>
    <p class="muted small find-note">
      Results come from arXiv and OpenAlex. Adding fetches an open-access PDF
      when there is one, or files a metadata-only entry you can attach a PDF to later.
    </p>

    <p v-if="error" class="error-text small">{{ error }}</p>
    <div v-if="searching" class="muted small find-status">Searching…</div>

    <ul v-if="results.length" class="find-list">
      <li v-for="r in results" :key="keyOf(r)" class="find-item">
        <div class="find-body">
          <span class="find-title">{{ r.title }}</span>
          <span class="muted small">
            {{ r.authors.slice(0, 4).join(', ') }}<template v-if="r.authors.length > 4"> et al.</template>
            <template v-if="r.venue"> · {{ r.venue }}</template>
            <template v-if="r.year"> · {{ r.year }}</template>
          </span>
          <p v-if="r.abstract" class="find-abstract small">{{ r.abstract }}</p>
          <span class="find-meta small">
            <span class="badge">{{ r.source }}</span>
            <a v-if="r.url" :href="r.url" target="_blank" rel="noopener">open ↗</a>
          </span>
        </div>
        <div class="find-action">
          <button
            v-if="status[keyOf(r)] !== 'added'" class="btn"
            :disabled="!libraryId || status[keyOf(r)] === 'adding'" @click="add(r)"
          >{{ status[keyOf(r)] === 'adding' ? 'Adding…' : '+ Add' }}</button>
          <span v-else class="badge read">Added ✓</span>
          <span v-if="status[keyOf(r)] && !['adding', 'added'].includes(status[keyOf(r)])"
            class="error-text tiny">{{ status[keyOf(r)] }}</span>
        </div>
      </li>
    </ul>
    <p v-else-if="searched && !searching" class="muted small find-status">
      No matches. Try different words, or a DOI/arXiv id in a library's “Fetch paper”.
    </p>
  </Modal>
</template>

<style scoped>
.find-controls { display: flex; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }
.find-input { flex: 1; min-width: 220px; }
.find-lib { flex: none; max-width: 220px; }
.find-note { margin-bottom: 8px; line-height: 1.5; }
.find-status { padding: 10px 0; }
.find-list {
  list-style: none;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 56vh;
  overflow-y: auto;
}
.find-item { display: flex; gap: 12px; align-items: flex-start; justify-content: space-between; }
.find-body { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.find-title { font-weight: 550; }
.find-abstract {
  color: var(--text-2);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.find-meta { display: flex; gap: 10px; align-items: center; }
.find-action { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; flex: none; }
.tiny { font-size: 11px; max-width: 130px; text-align: right; }
</style>

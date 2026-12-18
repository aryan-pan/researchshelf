<script setup>
import { loadSemanticStatus, semanticStatus } from '../semantic.js'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, currentUser } from '../api.js'
import { prefs } from '../prefs.js'
import Modal from './Modal.vue'

const props = defineProps({ start: { type: String, default: '' } })
const emit = defineEmits(['close'])
const router = useRouter()

const query = ref(props.start)
const mine = ref([])
const meaning = ref([])
const results = ref([])
const searching = ref(false)
const searched = ref(false)
const error = ref('')
const externalNote = ref('')
const libraries = ref([])
const libraryId = ref('')
const status = ref({}) // result key -> 'adding' | 'added' | error string
const input = ref(null)
// Starts from the account preference; toggling here lasts for this search.
const includeExternal = ref(prefs.value.search_include_external)
let debounce = null
let searchRequest = 0

watch(() => prefs.value.search_include_external, (value) => {
  includeExternal.value = value
})
watch(includeExternal, () => search())

const KIND_GLYPH = {
  paper: '📄', note: '📝', highlight: '🖍', project: '🗂️', manuscript: '✍️', notebook: '📓',
}
loadSemanticStatus()

const editable = computed(() =>
  libraries.value.filter(
    (l) => ['editor', 'owner'].includes(l.my_role) || currentUser.value?.is_admin
  )
)

onMounted(async () => {
  input.value?.focus()
  if (query.value.trim().length >= 2) search()
  try {
    libraries.value = await api('/api/libraries')
  } catch {
    // Searching still works; only "add to library" needs the list.
  }
  if (editable.value.length) libraryId.value = editable.value[0].id
})

onBeforeUnmount(() => clearTimeout(debounce))

function onInput() {
  clearTimeout(debounce)
  debounce = setTimeout(search, 350)
}

async function search() {
  const request = ++searchRequest
  const q = query.value.trim()
  if (q.length < 2) {
    mine.value = []
    meaning.value = []
    results.value = []
    searched.value = false
    searching.value = false
    return
  }
  searching.value = true
  error.value = ''
  externalNote.value = ''
  // Own shelf answers instantly; external sources are slower and may be
  // unreachable — neither should block or break the other.
  const [own, external, semantic] = await Promise.allSettled([
    api(`/api/search/mine?q=${encodeURIComponent(q)}`),
    includeExternal.value && q.length >= 3
      ? api(`/api/search?q=${encodeURIComponent(q)}`)
      : Promise.resolve([]),
    semanticStatus.value?.search_ready && q.length >= 3
      ? api(`/api/search/semantic?q=${encodeURIComponent(q)}&limit=8`)
      : Promise.resolve([]),
  ])
  // A slow search for an earlier query must not replace newer results.
  if (request !== searchRequest) return
  mine.value = own.status === 'fulfilled' ? own.value : []
  const literal = new Set(mine.value.filter((h) => h.kind === 'paper').map((h) => h.id))
  meaning.value = semantic.status === 'fulfilled'
    ? semantic.value.filter((h) => !literal.has(h.paper_id)).slice(0, 6)
    : []
  results.value = external.status === 'fulfilled' ? external.value : []
  if (own.status === 'rejected' && external.status === 'rejected') {
    error.value = own.reason?.message || 'Search failed.'
  } else if (external.status === 'rejected') {
    externalNote.value = external.reason?.message || "Couldn't search arXiv and OpenAlex."
  }
  searched.value = true
  searching.value = false
}

function open(hit) {
  emit('close')
  router.push(hit.path)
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
  <Modal title="Search everything" wide @close="emit('close')">
    <div class="find-controls">
      <input
        ref="input" v-model="query" type="search"
        placeholder="Search your shelf and arXiv/OpenAlex — title, author, note, topic…"
        class="find-input" @input="onInput" @keyup.enter="search"
      />
      <select v-if="editable.length > 1" v-model="libraryId" aria-label="Add to library" class="find-lib">
        <option v-for="l in editable" :key="l.id" :value="l.id">Add to: {{ l.name }}</option>
      </select>
      <label class="find-external small">
        <input v-model="includeExternal" type="checkbox" /> arXiv &amp; OpenAlex
      </label>
    </div>
    <p class="muted small find-note">
      Your papers, notes, highlights, projects, and drafts<template v-if="includeExternal"> — plus new papers
      from arXiv and OpenAlex you can add in one click</template>.
    </p>

    <p v-if="error" class="error-text small">{{ error }}</p>
    <p v-else-if="externalNote" class="muted small">{{ externalNote }}</p>
    <div v-if="searching" class="muted small find-status">Searching…</div>

    <template v-if="mine.length">
      <h3 class="find-heading">On your shelf</h3>
      <ul class="mine-list">
        <li v-for="hit in mine" :key="`${hit.kind}-${hit.id}-${hit.title}`">
          <button class="mine-row" @click="open(hit)">
            <span class="mine-glyph" aria-hidden="true">{{ KIND_GLYPH[hit.kind] || '•' }}</span>
            <span class="mine-body">
              <span class="mine-title">{{ hit.title }} <span v-if="hit.retracted" class="badge retracted" title="Marked as retracted: verify before citing">Retracted</span></span>
              <span v-if="hit.subtitle" class="muted small">{{ hit.subtitle }}</span>
              <span v-if="hit.snippet" class="muted small mine-snippet">{{ hit.snippet }}</span>
            </span>
            <span class="badge mine-kind">{{ hit.kind }}</span>
          </button>
        </li>
      </ul>
    </template>

    <template v-if="meaning.length">
      <h3 class="find-heading">Related by meaning</h3>
      <ul class="mine-list">
        <li v-for="hit in meaning" :key="`m-${hit.paper_id}`">
          <button class="mine-row" @click="open({ path: `/papers/${hit.paper_id}` })">
            <span class="mine-glyph" aria-hidden="true">✦</span>
            <span class="mine-body">
              <span class="mine-title">{{ hit.title }}</span>
              <span class="muted small">{{ hit.authors.slice(0, 3).join(', ') }}<template v-if="hit.year"> · {{ hit.year }}</template></span>
              <span v-if="hit.passage" class="muted small mine-snippet">{{ hit.passage.slice(0, 200) }}…</span>
            </span>
          </button>
        </li>
      </ul>
    </template>

    <template v-if="results.length">
      <h3 class="find-heading">Add from arXiv &amp; OpenAlex</h3>
      <ul class="find-list">
        <li v-for="r in results" :key="keyOf(r)" class="find-item">
          <div class="find-body">
            <span class="find-title">{{ r.title }} <span v-if="r.retracted" class="badge retracted" title="Marked as retracted: verify before citing">Retracted</span></span>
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
    </template>

    <p v-if="searched && !searching && !mine.length && !results.length && !meaning.length"
      class="muted small find-status">
      Nothing found. Try different words — or add a paper by DOI/arXiv id with
      a library's “Fetch paper”.
    </p>
    <p v-if="!editable.length" class="muted small find-note">
      Create a library first and results can be added to it.
    </p>
  </Modal>
</template>

<style scoped>
.find-controls { display: flex; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }
.find-input { flex: 1; min-width: 220px; }
.find-lib { flex: none; max-width: 220px; }
.find-external { display: flex; align-items: center; gap: 6px; color: var(--text-2); flex: none; }
.find-note { margin-bottom: 8px; line-height: 1.5; }
.find-status { padding: 10px 0; }
.find-heading {
  font-size: 11.5px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-2);
  margin: 14px 0 8px;
}

.mine-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.mine-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  text-align: left;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text);
}
.mine-row:hover { background: var(--surface-2); }
.mine-glyph { flex: none; font-size: 14px; line-height: 1.4; }
.mine-body { display: flex; flex-direction: column; gap: 1px; min-width: 0; flex: 1; }
.mine-title { font-weight: 550; }
.mine-snippet { font-style: italic; overflow-wrap: anywhere; }
.mine-kind { flex: none; }

.find-list {
  list-style: none;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 40vh;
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

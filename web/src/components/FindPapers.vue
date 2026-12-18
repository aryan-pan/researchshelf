<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { prefs } from '../prefs.js'
import { KIND_GLYPH, resultKey as keyOf, useSearch } from '../search.js'
import Modal from './Modal.vue'

const props = defineProps({ start: { type: String, default: '' } })
const emit = defineEmits(['close'])
const router = useRouter()

const query = ref(props.start)
const input = ref(null)
// Starts from the account preference; toggling here lasts for this search.
const includeExternal = ref(prefs.value.search_include_external)
const {
  mine, meaning, results, searching, searched, error, externalNote,
  libraryId, editable, status, loadLibraries, run, add,
} = useSearch()
let debounce = null

const search = () => run(query.value, includeExternal.value)

watch(() => prefs.value.search_include_external, (value) => {
  includeExternal.value = value
})
watch(includeExternal, search)

onMounted(() => {
  input.value?.focus()
  if (query.value.trim().length >= 2) search()
  loadLibraries()
})

onBeforeUnmount(() => clearTimeout(debounce))

function onInput() {
  clearTimeout(debounce)
  debounce = setTimeout(search, 350)
}

function open(hit) {
  emit('close')
  router.push(hit.path)
}

function openPage() {
  const q = query.value.trim()
  if (q.length < 2) return
  emit('close')
  router.push({ path: '/search', query: { q } })
}
</script>

<template>
  <Modal title="Search everything" wide @close="emit('close')">
    <div class="find-controls">
      <input
        ref="input" v-model="query" type="search"
        placeholder="Search your shelf and arXiv/OpenAlex — title, author, note, topic…"
        class="find-input" @input="onInput" @keyup.enter="openPage()"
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
    <p v-if="searched && (mine.length || results.length || meaning.length)" class="find-more small">
      <button class="btn btn-ghost" @click="openPage()">See all results <kbd>↵</kbd></button>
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
.find-more { display: flex; justify-content: center; margin-top: 10px; }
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

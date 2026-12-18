<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { prefs } from '../prefs.js'
import { KIND_GLYPH, resultKey as keyOf, useSearch } from '../search.js'

const route = useRoute()
const router = useRouter()
const query = ref(String(route.query.q || ''))
const input = ref(null)
const includeExternal = ref(prefs.value.search_include_external)
const scope = ref('all')
const {
  mine, meaning, results, searching, searched, error, externalNote,
  libraryId, editable, status, loadLibraries, run, add,
} = useSearch({ perKind: 40, meaningLimit: 10 })
let debounce = null

const GROUPS = [
  { id: 'papers', label: 'Papers', kinds: ['paper'] },
  { id: 'notes', label: 'Notes & highlights', kinds: ['note', 'highlight', 'notebook'] },
  { id: 'work', label: 'Projects & writing', kinds: ['project', 'manuscript'] },
]
const KIND_LABEL = {
  paper: 'Paper', note: 'Note', highlight: 'Highlight', notebook: 'Notebook',
  project: 'Project', manuscript: 'Manuscript',
}

const grouped = computed(() =>
  GROUPS.map((g) => ({ ...g, hits: mine.value.filter((h) => g.kinds.includes(h.kind)) }))
)
const tabs = computed(() => [
  { id: 'all', label: 'All', count: mine.value.length + meaning.value.length + results.value.length },
  ...grouped.value.map((g) => ({ id: g.id, label: g.label, count: g.hits.length })),
  { id: 'meaning', label: 'Related', count: meaning.value.length },
  { id: 'web', label: 'New papers', count: results.value.length },
].filter((t) => t.id === 'all' || t.count))
const shown = (id) => scope.value === 'all' || scope.value === id
const nothing = computed(() =>
  searched.value && !searching.value && !mine.value.length && !meaning.value.length && !results.value.length
)
const words = computed(() =>
  query.value.trim().split(/\s+/).filter((w) => w.length >= 2)
    .map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
)

/** Text split into plain and matching pieces, for marking the words searched for. */
function pieces(text) {
  if (!text || !words.value.length) return [{ text: text || '', hit: false }]
  const pattern = new RegExp(`(${words.value.join('|')})`, 'gi')
  return text.split(pattern).filter(Boolean).map((part, i) => ({ text: part, hit: i % 2 === 1 }))
}

function search() {
  const q = query.value.trim()
  if ((route.query.q || '') !== q) router.replace({ path: '/search', query: q ? { q } : {} })
  if (!tabs.value.some((t) => t.id === scope.value)) scope.value = 'all'
  run(q, includeExternal.value)
}

function onInput() {
  clearTimeout(debounce)
  debounce = setTimeout(search, 300)
}

function clear() {
  query.value = ''
  search()
  input.value?.focus()
}

watch(() => route.query.q, (q) => {
  if (String(q || '') !== query.value.trim()) {
    query.value = String(q || '')
    search()
  }
})
watch(includeExternal, search)
watch(tabs, (list) => {
  if (!list.some((t) => t.id === scope.value)) scope.value = 'all'
})

onMounted(() => {
  loadLibraries()
  if (query.value.trim().length >= 2) search()
  else input.value?.focus()
})
onBeforeUnmount(() => clearTimeout(debounce))
</script>

<template>
  <div class="search-page">
    <form class="search-field" role="search" @submit.prevent="search()">
      <span class="search-icon" aria-hidden="true">🔍</span>
      <input
        ref="input" v-model="query" type="text" inputmode="search" enterkeyhint="search"
        aria-label="Search" placeholder="Search papers, notes, highlights, projects…"
        autocomplete="off" @input="onInput"
      />
      <span v-if="searching" class="search-spinner" aria-label="Searching"></span>
      <button v-else-if="query" type="button" class="search-clear" aria-label="Clear" @click="clear()">✕</button>
    </form>

    <div class="search-bar">
      <nav class="search-tabs" aria-label="Kinds of result">
        <button
          v-for="t in tabs" :key="t.id" class="chip" :class="{ active: scope === t.id }"
          @click="scope = t.id"
        >{{ t.label }}<span v-if="searched" class="count">{{ t.count }}</span></button>
      </nav>
      <label class="search-external small">
        <input v-model="includeExternal" type="checkbox" /> Also search arXiv &amp; OpenAlex
      </label>
    </div>

    <p v-if="error" class="error-text small">{{ error }}</p>
    <p v-else-if="externalNote" class="muted small">{{ externalNote }}</p>

    <div v-if="searching && !searched" class="search-skeleton" aria-hidden="true">
      <div v-for="n in 5" :key="n" class="skeleton-block"></div>
    </div>

    <template v-for="g in grouped" :key="g.id">
      <section v-if="g.hits.length && shown(g.id)" class="search-group">
        <h2 class="search-heading">{{ g.label }} <span class="muted">{{ g.hits.length }}</span></h2>
        <ul class="search-list card">
          <li v-for="hit in g.hits" :key="`${hit.kind}-${hit.id}-${hit.title}`">
            <router-link :to="hit.path" class="search-row">
              <span class="search-glyph" aria-hidden="true">{{ KIND_GLYPH[hit.kind] || '•' }}</span>
              <span class="search-body">
                <span class="search-title">
                  <template v-for="(p, i) in pieces(hit.title)" :key="i"><mark v-if="p.hit">{{ p.text }}</mark><template v-else>{{ p.text }}</template></template>
                  <span v-if="hit.retracted" class="badge retracted" title="Marked as retracted: verify before citing">Retracted</span>
                </span>
                <span v-if="hit.subtitle" class="muted small">{{ hit.subtitle }}</span>
                <span v-if="hit.snippet" class="search-snippet small">
                  <template v-for="(p, i) in pieces(hit.snippet)" :key="i"><mark v-if="p.hit">{{ p.text }}</mark><template v-else>{{ p.text }}</template></template>
                </span>
              </span>
              <span v-if="g.kinds.length > 1" class="badge search-kind">{{ KIND_LABEL[hit.kind] || hit.kind }}</span>
            </router-link>
          </li>
        </ul>
      </section>
    </template>

    <section v-if="meaning.length && shown('meaning')" class="search-group">
      <h2 class="search-heading">Related by meaning <span class="muted">{{ meaning.length }}</span></h2>
      <ul class="search-list card">
        <li v-for="hit in meaning" :key="`m-${hit.paper_id}`">
          <router-link :to="`/papers/${hit.paper_id}`" class="search-row">
            <span class="search-glyph" aria-hidden="true">✦</span>
            <span class="search-body">
              <span class="search-title">{{ hit.title }}</span>
              <span class="muted small">{{ hit.authors.slice(0, 3).join(', ') }}<template v-if="hit.year"> · {{ hit.year }}</template></span>
              <span v-if="hit.passage" class="search-snippet small">{{ hit.passage.slice(0, 260) }}…</span>
            </span>
          </router-link>
        </li>
      </ul>
    </section>

    <section v-if="results.length && shown('web')" class="search-group">
      <div class="search-heading-row">
        <h2 class="search-heading">New papers from arXiv &amp; OpenAlex <span class="muted">{{ results.length }}</span></h2>
        <label v-if="editable.length > 1" class="small search-addto">Add to
          <select v-model="libraryId" aria-label="Library to add to">
            <option v-for="l in editable" :key="l.id" :value="l.id">{{ l.name }}</option>
          </select>
        </label>
      </div>
      <ul class="search-list card">
        <li v-for="r in results" :key="keyOf(r)" class="search-row web-row">
          <span class="search-body">
            <span class="search-title">
              <template v-for="(p, i) in pieces(r.title)" :key="i"><mark v-if="p.hit">{{ p.text }}</mark><template v-else>{{ p.text }}</template></template>
              <span v-if="r.retracted" class="badge retracted" title="Marked as retracted: verify before citing">Retracted</span>
            </span>
            <span class="muted small">
              {{ r.authors.slice(0, 4).join(', ') }}<template v-if="r.authors.length > 4"> et al.</template>
              <template v-if="r.venue"> · {{ r.venue }}</template>
              <template v-if="r.year"> · {{ r.year }}</template>
            </span>
            <span v-if="r.abstract" class="search-snippet web-abstract small">{{ r.abstract }}</span>
            <span class="search-meta small">
              <span class="badge">{{ r.source }}</span>
              <a v-if="r.url" :href="r.url" target="_blank" rel="noopener">Open ↗</a>
            </span>
          </span>
          <span class="web-action">
            <button
              v-if="status[keyOf(r)] !== 'added'" class="btn"
              :disabled="!libraryId || status[keyOf(r)] === 'adding'" @click="add(r)"
            >{{ status[keyOf(r)] === 'adding' ? 'Adding…' : '+ Add' }}</button>
            <span v-else class="badge read">Added ✓</span>
            <span
              v-if="status[keyOf(r)] && !['adding', 'added'].includes(status[keyOf(r)])"
              class="error-text small">{{ status[keyOf(r)] }}</span>
          </span>
        </li>
      </ul>
    </section>

    <div v-if="nothing" class="empty card">
      <span class="glyph">🔍</span>
      Nothing found for “{{ query.trim() }}”.
      <span v-if="!includeExternal" class="muted small">
        Tick “Also search arXiv &amp; OpenAlex” to look beyond your shelf.
      </span>
    </div>
    <div v-else-if="!searched && !searching" class="empty card">
      <span class="glyph">🔍</span>
      Search everything on your shelf: papers and their full text, your notes and highlights, projects and drafts.
    </div>
  </div>
</template>

<style scoped>
.search-page { max-width: 860px; margin: 0 auto; }
.search-field {
  position: relative; display: flex; align-items: center;
  background: var(--surface); border: 1px solid var(--border-strong); border-radius: 999px;
  padding: 0 18px; box-shadow: var(--shadow-sm, none);
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.search-field:focus-within { border-color: var(--accent); box-shadow: 0 0 0 4px var(--accent-soft); }
.search-field input {
  flex: 1; min-width: 0; border: 0; background: transparent; outline: none; box-shadow: none;
  font-size: 18px; padding: 15px 12px;
}
.search-icon { flex: none; opacity: 0.7; }
.search-clear {
  flex: none; width: 28px; height: 28px; border-radius: 50%; border: 0; cursor: pointer;
  background: var(--surface-2); color: var(--text-2); font-size: 12px;
}
.search-spinner {
  flex: none; width: 18px; height: 18px; border-radius: 50%;
  border: 2px solid var(--border); border-top-color: var(--accent);
  animation: search-spin 0.8s linear infinite;
}
@keyframes search-spin { to { transform: rotate(360deg); } }

.search-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  flex-wrap: wrap; margin: 16px 0 6px;
}
.search-tabs { display: flex; gap: 6px; flex-wrap: wrap; }
.search-tabs .count { margin-left: 6px; opacity: 0.7; font-variant-numeric: tabular-nums; }
.search-external { display: flex; align-items: center; gap: 6px; color: var(--text-2); white-space: nowrap; }
.search-external input { width: auto; flex: none; }

.search-skeleton { display: flex; flex-direction: column; gap: 10px; margin-top: 18px; }
.search-skeleton .skeleton-block { height: 64px; border-radius: var(--radius); }

.search-group { margin-top: 22px; }
.search-heading {
  font-size: 12px; text-transform: uppercase; letter-spacing: 0.06em;
  color: var(--text-2); margin: 0 0 8px; font-weight: 600;
}
.search-heading .muted { font-weight: 400; margin-left: 4px; }
.search-heading-row { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
.search-addto { display: flex; align-items: center; gap: 6px; color: var(--text-2); margin-bottom: 8px; }
.search-list { list-style: none; padding: 4px; margin: 0; }
.search-list li + li { border-top: 1px solid var(--border); }
.search-row {
  display: flex; align-items: flex-start; gap: 12px; padding: 12px 14px;
  color: var(--text); border-radius: calc(var(--radius) - 4px);
  transition: background 0.12s ease;
}
a.search-row:hover { background: var(--surface-2); text-decoration: none; }
.search-glyph { flex: none; font-size: 16px; line-height: 1.5; }
.search-body { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1; }
.search-title { font-weight: 600; font-size: 15.5px; line-height: 1.35; }
.search-snippet { color: var(--text-2); overflow-wrap: anywhere; line-height: 1.5; }
.web-abstract {
  display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;
}
.search-meta { display: flex; gap: 10px; align-items: center; margin-top: 2px; }
.search-kind { flex: none; }
.web-action { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; flex: none; max-width: 150px; }
mark { background: var(--accent-soft); color: inherit; border-radius: 3px; padding: 0 1px; }

@media (max-width: 640px) {
  .search-field input { font-size: 16px; padding: 13px 8px; }
  .web-row { flex-direction: column; }
  .web-action { align-items: flex-start; max-width: none; }
}
</style>

<script setup>
// For you: new work by followed authors, new work citing watched papers,
// and recommendations from what you've been reading.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, pollJob, reportError } from '../api.js'
import { shortDateTime } from '../utcdate.js'

const route = useRoute()
const router = useRouter()

const TABS = [
  { key: '', label: 'All' },
  { key: 'author', label: 'From authors you follow' },
  { key: 'citation', label: 'Citing your papers' },
  { key: 'recommended', label: 'Recommended' },
]

const status = ref(null)
const items = ref([])
const tab = ref(route.query.kind || '')
const view = ref('inbox')
const loading = ref(true)
const checking = ref(false)
const checkNote = ref('')
const libraries = ref([])
const libraryId = ref('')
const expanded = ref({})
const itemState = ref({})

const follows = ref([])
const watches = ref([])
const authorQuery = ref(route.query.follow || '')
const candidates = ref([])
const searching = ref(false)
const searched = ref(false)
let alive = true
onUnmounted(() => (alive = false))

const editable = computed(() => libraries.value.filter((l) => l.role !== 'viewer'))

async function loadItems() {
  loading.value = true
  try {
    const params = new URLSearchParams({ state: view.value })
    if (tab.value) params.set('kind', tab.value)
    items.value = await api(`/api/me/alerts?${params}`)
  } catch (e) {
    reportError(e, "Couldn't load your feed")
  } finally {
    loading.value = false
  }
}

async function loadSide() {
  const [s, f, w, libs] = await Promise.allSettled([
    api('/api/me/alerts/status'), api('/api/me/follows'), api('/api/me/citation-watches'),
    api('/api/libraries'),
  ])
  if (s.status === 'fulfilled') status.value = s.value
  if (f.status === 'fulfilled') follows.value = f.value
  if (w.status === 'fulfilled') watches.value = w.value
  if (libs.status === 'fulfilled') {
    libraries.value = libs.value
    if (!libraryId.value && editable.value.length) libraryId.value = editable.value[0].id
  }
}

onMounted(async () => {
  await Promise.all([loadItems(), loadSide()])
  if (authorQuery.value) searchAuthors()
})
watch([tab, view], () => {
  router.replace({ query: { ...route.query, kind: tab.value || undefined } })
  loadItems()
})

async function checkNow() {
  checking.value = true
  checkNote.value = ''
  try {
    const job = await api('/api/me/alerts/refresh', { method: 'POST' })
    const r = await pollJob(job, 1500, () => alive)
    const found = r.author + r.citation + r.recommended
    checkNote.value = found
      ? `${found} new — ${r.author} from authors, ${r.citation} citations, ${r.recommended} recommended.`
      : 'Nothing new since the last check.'
    if (r.failed) checkNote.value += ` ${r.failed} source${r.failed === 1 ? '' : 's'} couldn't be reached.`
    await Promise.all([loadItems(), loadSide()])
  } catch (e) {
    if (alive) checkNote.value = e.message
  } finally {
    checking.value = false
  }
}

async function setState(item, state) {
  try {
    Object.assign(item, await api(`/api/me/alerts/${item.id}`, { method: 'PATCH', body: { state } }))
    if (state === 'dismissed') items.value = items.value.filter((i) => i.id !== item.id)
    loadSide()
  } catch (e) {
    reportError(e, "Couldn't update the item")
  }
}

async function markAllSeen() {
  await api(`/api/me/alerts/seen${tab.value ? `?kind=${tab.value}` : ''}`, { method: 'POST' })
  items.value.forEach((i) => { if (i.state === 'new') i.state = 'seen' })
  loadSide()
}

async function addToLibrary(item) {
  if (!libraryId.value) return
  itemState.value[item.id] = 'adding'
  try {
    const paper = await api(`/api/me/alerts/${item.id}/add`, {
      method: 'POST', body: { library_id: Number(libraryId.value) },
    })
    item.state = 'added'
    item.added_paper_id = paper.id
    itemState.value[item.id] = ''
    loadSide()
  } catch (e) {
    itemState.value[item.id] = e.status === 409 ? 'Already in that library' : e.message
  }
}

async function searchAuthors() {
  if (authorQuery.value.trim().length < 2) return
  searching.value = true
  try {
    candidates.value = await api(`/api/authors/search?q=${encodeURIComponent(authorQuery.value.trim())}`)
    searched.value = true
  } catch (e) {
    candidates.value = []
    searched.value = false
    reportError(e, "Couldn't search authors")
  } finally {
    searching.value = false
  }
}

const followed = computed(() => new Set(follows.value.map((f) => f.openalex_id)))

async function follow(candidate) {
  try {
    await api('/api/me/follows', { method: 'POST', body: candidate })
    await loadSide()
  } catch (e) {
    reportError(e, "Couldn't follow")
  }
}

async function unfollow(f) {
  await api(`/api/me/follows/${f.id}`, { method: 'DELETE' })
  follows.value = follows.value.filter((x) => x.id !== f.id)
  loadSide()
}

async function unwatch(w) {
  await api(`/api/papers/${w.paper_id}/citation-watch`, { method: 'DELETE' })
  watches.value = watches.value.filter((x) => x.id !== w.id)
}

function tabCount(key) {
  if (!status.value) return 0
  return key ? status.value.new[key] : Object.values(status.value.new).reduce((a, b) => a + b, 0)
}

function link(item) {
  if (item.doi) return `https://doi.org/${item.doi}`
  if (item.arxiv_id) return `https://arxiv.org/abs/${item.arxiv_id}`
  return item.url
}
</script>

<template>
  <div class="page alerts-page">
    <header class="alerts-head">
      <div>
        <h1 class="display">For you</h1>
        <p class="muted small">
          New work from authors you follow, papers citing ones you watch, and
          recommendations from what you've been reading.
          <template v-if="status?.checked_at">Last checked {{ shortDateTime(status.checked_at) }}.</template>
        </p>
      </div>
      <button v-if="status?.enabled" class="btn btn-primary" :disabled="checking" @click="checkNow">
        {{ checking ? 'Checking…' : '↻ Check now' }}
      </button>
    </header>
    <p v-if="status && !status.enabled" class="card notice">
      Author and citation alerts are turned off on this server. An admin can turn them on under
      Settings → Server → Privacy.
    </p>
    <p v-if="checkNote" class="muted small">{{ checkNote }}</p>

    <div class="alerts-grid">
      <main>
        <nav class="tabs" aria-label="Feed">
          <button v-for="t in TABS" :key="t.key" class="tab" :class="{ active: tab === t.key }"
            @click="tab = t.key">
            {{ t.label }}<span v-if="tabCount(t.key)" class="count">{{ tabCount(t.key) }}</span>
          </button>
        </nav>
        <div class="feed-tools small">
          <select v-model="view" aria-label="Which items">
            <option value="inbox">New</option>
            <option value="added">Added</option>
            <option value="dismissed">Dismissed</option>
          </select>
          <label v-if="editable.length" class="add-to">Add to
            <select v-model="libraryId" aria-label="Library to add to">
              <option v-for="l in editable" :key="l.id" :value="l.id">{{ l.name }}</option>
            </select>
          </label>
          <button v-if="view === 'inbox' && tabCount(tab)" class="btn btn-ghost" @click="markAllSeen">
            Mark all seen
          </button>
        </div>

        <p v-if="loading" class="muted small">Loading…</p>
        <div v-else-if="!items.length" class="empty muted">
          <template v-if="view !== 'inbox'">Nothing here.</template>
          <template v-else-if="!follows.length && !watches.length">
            Follow an author or watch a paper for citations to start your feed —
            recommendations appear as you read.
          </template>
          <template v-else>You're all caught up.</template>
        </div>

        <article v-for="item in items" :key="item.id" class="item" :class="{ unread: item.state === 'new' }">
          <div class="item-reason small">
            <span class="kind">{{ item.kind === 'author' ? '👤' : item.kind === 'citation' ? '↩' : '✦' }}</span>
            {{ item.reason }}
            <span v-if="item.published" class="muted">· {{ item.published }}</span>
          </div>
          <h3 class="item-title">
            <a :href="link(item)" target="_blank" rel="noopener" @click="item.state === 'new' && setState(item, 'seen')">{{ item.title }}</a>
          </h3>
          <p class="muted small">
            {{ item.authors.slice(0, 4).join(', ') }}<template v-if="item.authors.length > 4"> et al.</template>
            <template v-if="item.venue"> · {{ item.venue }}</template>
            <template v-if="item.year"> · {{ item.year }}</template>
          </p>
          <p v-if="item.abstract" class="abstract small" :class="{ clamped: !expanded[item.id] }"
            @click="expanded[item.id] = !expanded[item.id]">{{ item.abstract }}</p>
          <div class="item-actions">
            <router-link v-if="item.added_paper_id" class="btn" :to="`/papers/${item.added_paper_id}`">Open in library</router-link>
            <button v-else-if="editable.length" class="btn" :disabled="itemState[item.id] === 'adding'"
              @click="addToLibrary(item)">{{ itemState[item.id] === 'adding' ? 'Adding…' : '+ Add to library' }}</button>
            <button v-if="item.state === 'new'" class="btn btn-ghost" @click="setState(item, 'seen')">Mark seen</button>
            <button v-if="item.state !== 'dismissed' && item.state !== 'added'" class="btn btn-ghost"
              @click="setState(item, 'dismissed')">Dismiss</button>
            <button v-if="item.state === 'dismissed'" class="btn btn-ghost" @click="setState(item, 'new')">Restore</button>
            <span v-if="itemState[item.id] && itemState[item.id] !== 'adding'" class="error-text small">{{ itemState[item.id] }}</span>
          </div>
        </article>
      </main>

      <aside class="side">
        <section class="card">
          <h2 class="side-title">Authors you follow</h2>
          <form v-if="status?.enabled" class="author-search" @submit.prevent="searchAuthors()">
            <input v-model="authorQuery" placeholder="Find an author…" aria-label="Find an author" />
            <button class="btn" :disabled="searching">{{ searching ? '…' : 'Find' }}</button>
          </form>
          <ul v-if="candidates.length" class="candidates">
            <li v-for="c in candidates" :key="c.openalex_id">
              <div>
                <strong>{{ c.name }}</strong>
                <span class="muted small">
                  <template v-if="c.institution">{{ c.institution }} · </template>{{ c.works_count }} works
                  <template v-if="c.topics.length"> · {{ c.topics.join(', ') }}</template>
                </span>
              </div>
              <button class="btn" :disabled="followed.has(c.openalex_id)" @click="follow(c)">
                {{ followed.has(c.openalex_id) ? 'Following' : 'Follow' }}
              </button>
            </li>
          </ul>
          <p v-else-if="searched && !searching" class="muted small">No authors found.</p>
          <ul class="side-list">
            <li v-for="f in follows" :key="f.id">
              <span>{{ f.name }}<span v-if="f.institution" class="muted small"> · {{ f.institution }}</span></span>
              <button class="btn btn-ghost btn-icon" :aria-label="`Unfollow ${f.name}`" @click="unfollow(f)">✕</button>
            </li>
          </ul>
          <p v-if="!follows.length" class="muted small">No one yet.</p>
        </section>
        <section class="card">
          <h2 class="side-title">Papers you watch for citations</h2>
          <ul class="side-list">
            <li v-for="w in watches" :key="w.id">
              <router-link :to="`/papers/${w.paper_id}`">{{ w.title }}</router-link>
              <span v-if="!w.found" class="muted small" title="OpenAlex doesn't know this paper">(not found)</span>
              <button class="btn btn-ghost btn-icon" :aria-label="`Stop watching ${w.title}`" @click="unwatch(w)">✕</button>
            </li>
          </ul>
          <p v-if="!watches.length" class="muted small">
            Use “🔔 Watch for citations” on a paper's page.
          </p>
        </section>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.alerts-page { max-width: 1100px; margin: 0 auto; }
.alerts-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.alerts-head h1 { margin-bottom: 4px; }
.notice { padding: 12px 14px; }
.alerts-grid { display: grid; grid-template-columns: 1fr 300px; gap: 20px; margin-top: 12px; align-items: start; }
.tabs { display: flex; gap: 6px; flex-wrap: wrap; }
.tab {
  border: 1px solid var(--border); background: var(--surface); color: inherit; border-radius: 999px;
  padding: 5px 12px; cursor: pointer; font: inherit; font-size: 13px;
}
.tab.active { border-color: var(--accent); color: var(--accent); font-weight: 600; }
.count { margin-left: 6px; font-size: 11px; padding: 0 6px; border-radius: 999px; background: var(--accent); color: var(--accent-contrast, #fff); }
.feed-tools { display: flex; gap: 10px; align-items: center; margin: 10px 0; flex-wrap: wrap; }
.feed-tools select { width: auto; }
.add-to { display: flex; gap: 6px; align-items: center; }
.empty { padding: 30px 0; text-align: center; }
.item { border-bottom: 1px solid var(--border); padding: 14px 0; display: flex; flex-direction: column; gap: 4px; }
.item.unread .item-title::before { content: ''; display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--accent); margin-right: 8px; vertical-align: middle; }
.item-reason { color: var(--text-2); }
.kind { margin-right: 4px; }
.item-title { margin: 0; font-size: 16px; }
.item-title a { color: inherit; }
.abstract { margin: 4px 0 0; color: var(--text-2); cursor: pointer; white-space: pre-wrap; }
.abstract.clamped { display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.item-actions { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; margin-top: 4px; }
.side { display: flex; flex-direction: column; gap: 14px; }
.side .card { padding: 12px 14px; }
.side-title { font-size: 14px; margin: 0 0 8px; }
.author-search { display: flex; gap: 6px; margin-bottom: 8px; }
.author-search input { flex: 1; min-width: 0; }
.candidates, .side-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.candidates { margin-bottom: 10px; padding-bottom: 10px; border-bottom: 1px solid var(--border); }
.candidates li, .side-list li { display: flex; justify-content: space-between; gap: 8px; align-items: center; }
.candidates li > div { display: flex; flex-direction: column; min-width: 0; }
.side-list li > :first-child { min-width: 0; overflow-wrap: anywhere; }
@media (max-width: 860px) {
  .alerts-grid { grid-template-columns: 1fr; }
  .side { order: -1; }
}
</style>

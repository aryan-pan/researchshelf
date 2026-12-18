<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, currentUser, loadCurrentUser, token } from '../api.js'

// Opened by the browser button (see clipBookmarklet in clip.js) on any web
// page: that page sends what it shows with postMessage once this window
// says it is ready; until then ?url=&title= fill the form.
const route = useRoute()
const clip = ref(null)
const libraries = ref([])
const libraryId = ref(Number(localStorage.getItem('rs_clip_library')) || null)
const tags = ref('')
const busy = ref(false)
const saved = ref(null)
const error = ref('')

const ARXIV = /arxiv\.org\/(?:abs|pdf)\/([0-9]{4}\.[0-9]{4,5}|[a-z\-]+\/[0-9]{7})/i
const DOI_IN_URL = /(10\.\d{4,9}\/[^\s?#]+)/
const identifier = computed(() => {
  if (!clip.value) return ''
  const doi = (clip.value.doi || '').replace(/^(doi:|https?:\/\/(dx\.)?doi\.org\/)/i, '').trim()
  if (/^10\.\d{4,9}\//.test(doi)) return doi
  const arxiv = clip.value.url.match(ARXIV)
  if (arxiv) return `arXiv:${arxiv[1].replace(/v\d+$/, '')}`
  const inUrl = clip.value.url.match(DOI_IN_URL)
  return inUrl ? decodeURIComponent(inUrl[1]).replace(/\.(pdf|full|abstract)$/i, '') : ''
})
const editable = computed(() =>
  libraries.value.filter((l) => ['editor', 'owner'].includes(l.my_role) || currentUser.value?.is_admin),
)

// "Post title — Site name" → "Post title"
function withoutSite(title, site) {
  if (!site) return title
  const escaped = site.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return title.replace(new RegExp(`\\s+[—–|·:-]\\s+${escaped}\\s*$`, 'i'), '') || title
}

function onMessage(event) {
  if (!window.opener || event.source !== window.opener) return
  const d = event.data
  if (!d || d.type !== 'rs-clip' || typeof d.url !== 'string') return
  clip.value = {
    url: d.url.slice(0, 2000),
    title: withoutSite(String(d.title || ''), String(d.site || '')).slice(0, 500),
    doi: String(d.doi || ''),
    authors: Array.isArray(d.authors) ? d.authors.map(String).filter(Boolean).slice(0, 50) : [],
    date: String(d.date || ''),
    site: String(d.site || '').slice(0, 300),
    description: String(d.description || '').slice(0, 5000),
    selection: String(d.selection || '').slice(0, 20000),
    text: String(d.text || '').slice(0, 2000000),
  }
}

onMounted(async () => {
  window.addEventListener('message', onMessage)
  if (route.query.url) {
    clip.value = {
      url: String(route.query.url), title: String(route.query.title || ''), doi: '', authors: [],
      date: '', site: '', description: '', selection: '', text: '',
    }
  }
  window.opener?.postMessage('rs-clip-ready', '*')
  if (!token.value) return
  await loadCurrentUser()
  libraries.value = await api('/api/libraries').catch(() => [])
  if (!editable.value.some((l) => l.id === libraryId.value)) libraryId.value = editable.value[0]?.id ?? null
})
onBeforeUnmount(() => window.removeEventListener('message', onMessage))

function tagList() {
  return tags.value.split(',').map((t) => t.trim()).filter(Boolean)
}

async function savePaper() {
  await run(() => api(`/api/libraries/${libraryId.value}/resolve`, {
    method: 'POST', body: { query: identifier.value, allow_fileless: true },
  }))
}

async function savePage() {
  const c = clip.value
  const year = Number((c.date.match(/\b(1[89]|20)\d{2}\b/) || [])[0]) || null
  await run(() => api(`/api/libraries/${libraryId.value}/clips`, {
    method: 'POST',
    body: {
      url: c.url, title: c.title, authors: c.authors, year, site: c.site,
      description: c.description, selection: c.selection, text: c.text, tags: tagList(),
    },
  }))
}

async function run(fn) {
  busy.value = true
  error.value = ''
  localStorage.setItem('rs_clip_library', String(libraryId.value))
  try {
    saved.value = await fn()
    if (saved.value && tagList().length && identifier.value) {
      await api(`/api/papers/${saved.value.id}/tags`, { method: 'PUT', body: { tags: tagList() } }).catch(() => {})
    }
  } catch (e) {
    error.value = e.message || 'Saving failed.'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="clip">
    <h1 class="clip-title"><span class="logo">Re</span> Save to ResearchShelf</h1>
    <p v-if="!token" class="small">
      <a href="/login" target="_blank" rel="noopener">Sign in</a> in another tab, then click the button on the page again.
    </p>
    <p v-else-if="!clip" class="muted small">
      Waiting for the page… If nothing happens, go back to the page and click the
      button again.
    </p>
    <template v-else>
      <div class="card preview">
        <strong class="p-title">{{ clip.title || clip.url }}</strong>
        <div class="muted small p-url">{{ clip.site || clip.url }}</div>
        <div v-if="clip.authors.length" class="small">{{ clip.authors.slice(0, 4).join(', ') }}<template v-if="clip.authors.length > 4"> et al.</template></div>
        <blockquote v-if="clip.selection" class="small sel">{{ clip.selection.slice(0, 400) }}<template v-if="clip.selection.length > 400">…</template></blockquote>
      </div>

      <p v-if="saved" class="done">
        Saved ✓ <a :href="`/papers/${saved.id}`" target="_blank" rel="noopener">Open in ResearchShelf</a>
      </p>
      <template v-else>
        <label v-if="editable.length > 1" class="small" for="clip-lib">Library</label>
        <select v-if="editable.length > 1" id="clip-lib" v-model="libraryId">
          <option v-for="l in editable" :key="l.id" :value="l.id">{{ l.name }}</option>
        </select>
        <label class="small" for="clip-tags">Tags (comma-separated, optional)</label>
        <input id="clip-tags" v-model="tags" placeholder="to-read, methods" />
        <p v-if="error" class="error-text small">{{ error }}</p>
        <div class="actions">
          <template v-if="identifier">
            <button class="btn btn-primary" :disabled="busy || !libraryId" @click="savePaper">
              {{ busy ? 'Saving…' : 'Add the paper' }}
            </button>
            <button class="btn btn-ghost" :disabled="busy || !libraryId" @click="savePage">Save as web page</button>
          </template>
          <button v-else class="btn btn-primary" :disabled="busy || !libraryId" @click="savePage">
            {{ busy ? 'Saving…' : 'Save page' }}
          </button>
        </div>
        <p class="muted small">
          <template v-if="identifier">This page is a paper ({{ identifier }}): its metadata and, when open access, its PDF are fetched.</template>
          <template v-else>The page's text is kept as a searchable snapshot<template v-if="clip.selection">, and your selection as a note</template>.</template>
        </p>
      </template>
    </template>
  </main>
</template>

<style scoped>
.clip { max-width: 460px; margin: 0 auto; padding: 18px 16px; display: flex; flex-direction: column; gap: 8px; }
.clip-title { font-size: 17px; margin: 0 0 6px; display: flex; align-items: center; gap: 8px; }
.logo { background: var(--accent); color: white; border-radius: 6px; padding: 1px 5px; font-size: 14px; }
.preview { padding: 10px 12px; display: flex; flex-direction: column; gap: 3px; }
.p-title { line-height: 1.3; }
.p-url { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sel { margin: 6px 0 0; padding-left: 8px; border-left: 3px solid var(--accent); color: var(--text-2); }
.actions { display: flex; gap: 8px; margin-top: 4px; flex-wrap: wrap; }
.done { font-weight: 600; }
</style>

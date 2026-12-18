// One search over the shelf (words and meaning) and, when asked, arXiv and
// OpenAlex. Shared by the quick finder and the search page.
import { computed, ref } from 'vue'
import { api, currentUser } from './api.js'
import { loadSemanticStatus, semanticStatus } from './semantic.js'

export const KIND_GLYPH = {
  paper: '📄', note: '📝', highlight: '🖍', project: '🗂️', manuscript: '✍️', notebook: '📓',
}

export function resultKey(r) {
  return r.arxiv_id || r.doi || r.title
}

export function useSearch({ perKind = 6, meaningLimit = 6 } = {}) {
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
  let request = 0
  loadSemanticStatus()

  const editable = computed(() =>
    libraries.value.filter(
      (l) => ['editor', 'owner'].includes(l.my_role) || currentUser.value?.is_admin
    )
  )

  async function loadLibraries() {
    try {
      libraries.value = await api('/api/libraries')
    } catch {
      // Searching still works; only "add to library" needs the list.
    }
    if (editable.value.length && !libraryId.value) libraryId.value = editable.value[0].id
  }

  async function run(words, includeExternal) {
    const current = ++request
    const q = (words || '').trim()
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
    const encoded = encodeURIComponent(q)
    // The shelf answers at once; outside sources are slower and may be
    // unreachable. Neither blocks or breaks the other.
    const [own, external, semantic] = await Promise.allSettled([
      api(`/api/search/mine?q=${encoded}&limit=${perKind}`),
      includeExternal && q.length >= 3 ? api(`/api/search?q=${encoded}`) : Promise.resolve([]),
      semanticStatus.value?.search_ready && q.length >= 3
        ? api(`/api/search/semantic?q=${encoded}&limit=${meaningLimit + 4}`)
        : Promise.resolve([]),
    ])
    // A slow answer to an earlier query must not replace newer results.
    if (current !== request) return
    mine.value = own.status === 'fulfilled' ? own.value : []
    const literal = new Set(mine.value.filter((h) => h.kind === 'paper').map((h) => h.id))
    meaning.value = semantic.status === 'fulfilled'
      ? semantic.value.filter((h) => !literal.has(h.paper_id)).slice(0, meaningLimit)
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

  async function add(r) {
    if (!libraryId.value) return
    const key = resultKey(r)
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

  return {
    mine, meaning, results, searching, searched, error, externalNote,
    libraries, libraryId, editable, status, loadLibraries, run, add,
  }
}

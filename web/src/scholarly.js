import { api, pollJob } from './api.js'

// Open data about a work (OpenAlex metrics, Semantic Scholar TL;DR) and how
// it sits on the member's shelf. Cached per identifier for the session; a
// stale record is refreshed once in the background.
const cache = new Map()

function keyOf({ doi, arxiv_id: arxiv }) {
  if (doi) return `doi:${doi.toLowerCase()}`
  if (arxiv) return `arxiv:${arxiv.toLowerCase()}`
  return ''
}

export function loadWork(ids, alive = () => true) {
  const key = keyOf(ids)
  if (!key) return Promise.resolve(null)
  if (!cache.has(key)) cache.set(key, fetchWork(ids, alive).catch((e) => { cache.delete(key); throw e }))
  return cache.get(key)
}

async function fetchWork(ids, alive) {
  const query = ids.doi ? `doi=${encodeURIComponent(ids.doi)}` : `arxiv_id=${encodeURIComponent(ids.arxiv_id)}`
  const cached = await api(`/api/scholarly?${query}`)
  if (!cached.pending.length) return cached
  try {
    const job = await api('/api/scholarly/refresh', {
      method: 'POST',
      body: ids.doi ? { doi: ids.doi } : { arxiv_id: ids.arxiv_id },
    })
    return await pollJob(job, 1200, alive)
  } catch {
    return cached
  }
}

export function fwciText(fwci) {
  if (fwci == null) return ''
  if (Math.abs(fwci - 1) < 0.05) return 'cited about as often as similar papers'
  return `${fwci.toFixed(1)}× the citations of similar papers`
}

// Offline reading: a paper saved here keeps its PDF, details, highlights
// and reading position in the browser's cache; the service worker answers
// from it when the network is gone.
import { ref } from 'vue'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { token } from './api.js'

const CACHE = 'rs-offline'
const INDEX = 'rs_offline_papers'
export const online = ref(navigator.onLine)
export const savedPapers = ref(readIndex())

window.addEventListener('online', () => (online.value = true))
window.addEventListener('offline', () => (online.value = false))

export const offlineSupported = 'caches' in window && 'serviceWorker' in navigator

function readIndex() {
  try {
    return JSON.parse(localStorage.getItem(INDEX) || '[]')
  } catch {
    return []
  }
}

function writeIndex(list) {
  savedPapers.value = list
  localStorage.setItem(INDEX, JSON.stringify(list))
}

export function formatSize(bytes) {
  if (bytes >= 1048576) return `${(bytes / 1048576).toFixed(1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

export function isSaved(id) {
  return savedPapers.value.some((p) => p.id === id)
}

function paths(id) {
  return [
    `/api/papers/${id}`,
    `/api/papers/${id}/reading-state`,
    `/api/papers/${id}/annotations`,
  ]
}

export function registerServiceWorker() {
  if (!('serviceWorker' in navigator) || !import.meta.env.PROD) return
  navigator.serviceWorker.register('/sw.js').catch(() => {})
}

/** Save a paper (with its PDF) for reading offline. */
export async function saveOffline(paper) {
  const cache = await caches.open(CACHE)
  const headers = { Authorization: `Bearer ${token.value}` }
  let size = 0
  for (const path of paths(paper.id)) {
    const resp = await fetch(path, { headers })
    if (!resp.ok) throw new Error(`Couldn't save ${path} (${resp.status})`)
    await cache.put(path, resp)
  }
  if (paper.has_file !== false) {
    const resp = await fetch(`/api/papers/${paper.id}/file`, { headers })
    if (!resp.ok) throw new Error(`Couldn't download the PDF (${resp.status})`)
    const blob = await resp.blob()
    size = blob.size
    // No range headers: offline, the reader takes the file in one piece.
    await cache.put(`/api/papers/${paper.id}/file`, new Response(blob, {
      headers: { 'Content-Type': 'application/pdf' },
    }))
  }
  // The reader's code and the PDF engine, in case they were never loaded online.
  await Promise.allSettled([import('./views/ReaderView.vue'), fetch(workerUrl)])
  const entry = { id: paper.id, title: paper.title, size, saved_at: new Date().toISOString() }
  writeIndex([entry, ...savedPapers.value.filter((p) => p.id !== paper.id)])
}

export async function removeOffline(id) {
  if ('caches' in window) {
    const cache = await caches.open(CACHE)
    await Promise.all([...paths(id), `/api/papers/${id}/file`].map((p) => cache.delete(p)))
  }
  writeIndex(savedPapers.value.filter((p) => p.id !== id))
}

/** Signing out forgets everything saved in this browser. */
export async function clearOffline() {
  localStorage.removeItem(INDEX)
  savedPapers.value = []
  if ('caches' in window) await caches.delete(CACHE)
}

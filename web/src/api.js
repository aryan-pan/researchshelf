import { ref } from 'vue'

export const token = ref(localStorage.getItem('rs_token'))
export const currentUser = ref(null)

export function setToken(value) {
  token.value = value
  if (value) localStorage.setItem('rs_token', value)
  else localStorage.removeItem('rs_token')
}

export class ApiError extends Error {
  constructor(status, detail) {
    super(detail)
    this.status = status
  }
}

export async function api(path, { method = 'GET', body, raw = false } = {}) {
  const headers = {}
  if (token.value) headers.Authorization = `Bearer ${token.value}`
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const resp = await fetch(path, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (resp.status === 401) {
    setToken(null)
    currentUser.value = null
    if (!path.startsWith('/api/auth')) window.location.assign('/login')
  }
  if (!resp.ok) {
    let detail = resp.statusText
    try {
      const data = await resp.json()
      if (typeof data.detail === 'string') detail = data.detail
    } catch {}
    throw new ApiError(resp.status, detail)
  }
  if (resp.status === 204) return null
  return raw ? resp.text() : resp.json()
}

export async function pollJob(job, intervalMs = 1500) {
  for (;;) {
    const current = await api(`/api/jobs/${job.id}`)
    if (current.status === 'done') return current.report
    if (current.status === 'failed') throw new ApiError(0, current.error || 'Job failed')
    await new Promise((resolve) => setTimeout(resolve, intervalMs))
  }
}

export async function publicApi(path) {
  // Share pages are anonymous: never attach the visitor's own token, and
  // never let a 404 here sign them out of their account.
  const resp = await fetch(path)
  if (!resp.ok) {
    let detail = resp.statusText
    try {
      const data = await resp.json()
      if (typeof data.detail === 'string') detail = data.detail
    } catch {}
    throw new ApiError(resp.status, detail)
  }
  return resp.json()
}

export async function loadCurrentUser() {
  if (!token.value) return null
  try {
    currentUser.value = await api('/api/me')
  } catch {
    currentUser.value = null
  }
  return currentUser.value
}

export function logout() {
  setToken(null)
  currentUser.value = null
  window.location.assign('/login')
}

export function authorizedUrl(path) {
  return { url: window.location.origin + path, headers: { Authorization: `Bearer ${token.value}` } }
}

export async function downloadText(path, filename) {
  const text = await api(path, { raw: true })
  saveBlob(new Blob([text], { type: 'text/plain' }), filename)
}

export async function downloadBlob(path, filename) {
  const resp = await fetch(path, { headers: { Authorization: `Bearer ${token.value}` } })
  if (!resp.ok) throw new ApiError(resp.status, resp.statusText)
  saveBlob(await resp.blob(), filename)
}

function saveBlob(blob, filename) {
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = filename
  link.click()
  URL.revokeObjectURL(link.href)
}

export async function apiForm(path, formData) {
  const resp = await fetch(path, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token.value}` },
    body: formData,
  })
  if (!resp.ok) {
    let detail = resp.statusText
    try {
      const data = await resp.json()
      if (typeof data.detail === 'string') detail = data.detail
    } catch {}
    throw new ApiError(resp.status, detail)
  }
  return resp.json()
}

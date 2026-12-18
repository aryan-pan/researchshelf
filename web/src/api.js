import { ref } from 'vue'

export const token = ref(localStorage.getItem('rs_token'))
export const currentUser = ref(null)

export function setToken(value) {
  token.value = value
  if (value) localStorage.setItem('rs_token', value)
  else localStorage.removeItem('rs_token')
}

export class ApiError extends Error {
  constructor(status, detail, fields = {}) {
    super(detail)
    this.status = status
    // Validation errors (422) by field name: { field: message }.
    this.fields = fields
    this.retryAfter = null
  }
}

/** A FastAPI validation error list as { field: message }. */
function fieldErrors(detail) {
  const fields = {}
  if (!Array.isArray(detail)) return fields
  for (const item of detail) {
    const field = Array.isArray(item?.loc) ? item.loc[item.loc.length - 1] : null
    if (typeof field === 'string' && !fields[field]) {
      fields[field] = String(item.msg || 'Invalid value').replace(/^Value error, /, '')
    }
  }
  return fields
}

/** User-visible notice for failures that have no better place on the page. */
export const flash = ref('')

export function reportError(error, prefix = '') {
  // A 401 already sent the user to the sign-in page.
  if (error?.status === 401) return
  const message = typeof error === 'string' ? error : error?.message || 'Something went wrong.'
  flash.value = prefix ? `${prefix}: ${message}` : message
}

/** Throws an ApiError for a non-OK response; a 401 also signs the user out. */
export async function checkResponse(resp, path) {
  if (resp.status === 401) {
    setToken(null)
    currentUser.value = null
    if (!path.startsWith('/api/auth')) window.location.assign('/login')
  }
  if (!resp.ok) {
    let detail = resp.statusText || `HTTP ${resp.status}`
    let fields = {}
    try {
      const data = await resp.json()
      if (typeof data.detail === 'string') detail = data.detail
      fields = fieldErrors(data.detail)
      const first = Object.values(fields)[0]
      if (first && typeof data.detail !== 'string') detail = first
    } catch {}
    const error = new ApiError(resp.status, detail, fields)
    const retry = Number(resp.headers.get('Retry-After'))
    if (retry > 0) error.retryAfter = retry
    throw error
  }
  return resp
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
  await checkResponse(resp, path)
  if (resp.status === 204) return null
  return raw ? resp.text() : resp.json()
}

/** Fetch an authenticated binary resource as a Blob. */
export async function apiBlob(path) {
  const resp = await fetch(path, { headers: { Authorization: `Bearer ${token.value}` } })
  await checkResponse(resp, path)
  return resp.blob()
}

/** Polls a job until it finishes; stops (and throws) once `active()` turns false. */
export async function pollJob(job, intervalMs = 1500, active = () => true) {
  for (;;) {
    if (!active()) throw new ApiError(0, 'Stopped tracking the job')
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
  // Papers saved for offline reading belong to this account.
  import('./offline.js').then((m) => m.clearOffline()).catch(() => {})
  import('./player.js').then((m) => m.closePlayer()).catch(() => {})
  // End the session on the server too, so the token stops working even if
  // a copy of it lingers somewhere.
  if (token.value) {
    fetch('/api/auth/logout', {
      method: 'POST',
      headers: { Authorization: `Bearer ${token.value}` },
      keepalive: true,
    }).catch(() => {})
  }
  setToken(null)
  currentUser.value = null
  window.location.assign('/login')
}

export function authorizedUrl(path) {
  return { url: window.location.origin + path, headers: { Authorization: `Bearer ${token.value}` } }
}

/** Downloads report their own failures; they resolve to whether a file was saved. */
export async function downloadText(path, filename) {
  try {
    const text = await api(path, { raw: true })
    saveBlob(new Blob([text], { type: 'text/plain' }), filename)
    return true
  } catch (e) {
    reportError(e, `Couldn't download ${filename}`)
    return false
  }
}

export async function downloadBlob(path, filename) {
  try {
    saveBlob(await apiBlob(path), filename)
    return true
  } catch (e) {
    reportError(e, `Couldn't download ${filename}`)
    return false
  }
}

export function saveBlob(blob, filename) {
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  // Revoking synchronously can cancel the download in some browsers.
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

export async function apiForm(path, formData, method = 'POST') {
  const resp = await fetch(path, {
    method,
    headers: { Authorization: `Bearer ${token.value}` },
    body: formData,
  })
  await checkResponse(resp, path)
  return resp.json()
}

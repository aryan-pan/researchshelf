import { ref } from 'vue'
import { api, token } from './api.js'

export const DEFAULT_PREFS = {
  theme: 'auto',
  accent: 'indigo',
  density: 'comfortable',
  default_library_view: 'list',
}

export const prefs = ref({ ...DEFAULT_PREFS })

const media = window.matchMedia('(prefers-color-scheme: dark)')
media.addEventListener('change', () => applyPrefs())

export function applyPrefs(next = prefs.value) {
  prefs.value = next
  const root = document.documentElement
  const dark = next.theme === 'dark' || (next.theme === 'auto' && media.matches)
  root.classList.toggle('dark', dark)
  root.dataset.accent = next.accent
  root.dataset.density = next.density
  localStorage.setItem('rs_prefs', JSON.stringify(next))
}

/** Apply the cached prefs synchronously (before mount) to avoid a theme flash. */
export function applyCachedPrefs() {
  try {
    applyPrefs({ ...DEFAULT_PREFS, ...JSON.parse(localStorage.getItem('rs_prefs') || '{}') })
  } catch {
    applyPrefs({ ...DEFAULT_PREFS })
  }
}

export async function loadPrefs() {
  if (!token.value) return
  try {
    applyPrefs(await api('/api/me/prefs'))
  } catch {}
}

export async function savePrefs(partial) {
  const next = { ...prefs.value, ...partial }
  applyPrefs(next)
  await api('/api/me/prefs', { method: 'PUT', body: next })
}

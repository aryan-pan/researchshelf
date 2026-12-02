import { ref } from 'vue'
import { api, token } from './api.js'

export const DEFAULT_PREFS = {
  theme: 'auto',
  accent: 'indigo',
  density: 'comfortable',
  default_library_view: 'list',
  reader_zoom: 'fit_width',
  reader_reopen_last_page: true,
  reader_citation_markers: true,
  reader_highlight_color: 'yellow',
  reader_show_others_highlights: true,
  reader_text_size: 18,
  reader_text_font: 'serif',
  reader_text_spacing: 'normal',
  reader_text_tint: 'none',
  reading_goal_per_week: 0,
  editor_default_mode: 'rich',
  editor_font_size: 'default',
  editor_line_wrap: true,
  editor_autosave_seconds: 0.9,
  cite_panel_open: true,
  cite_auto_suggest: true,
  narration_speed: 1,
  narration_skip_back_seconds: 15,
  narration_skip_forward_seconds: 30,
  search_include_external: true,
  library_sort: 'added_desc',
  library_default_filter: 'all',
  muted_notifications: [],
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
    applyPrefs({ ...DEFAULT_PREFS, ...(await api('/api/me/prefs')) })
  } catch {
    return
  }
  migrateLocalPrefs()
}

/** Only the keys given are sent; the server keeps the rest. */
export async function savePrefs(partial) {
  applyPrefs({ ...prefs.value, ...partial })
  await api('/api/me/prefs', { method: 'PUT', body: partial })
}

// Choices this browser kept in localStorage before they became account
// prefs: carried into the account once, then dropped.
const LOCAL_PREFS = {
  rs_cite_hints: 'cite_panel_open',
  rs_cite_auto: 'cite_auto_suggest',
}

async function migrateLocalPrefs() {
  const partial = {}
  for (const [storageKey, pref] of Object.entries(LOCAL_PREFS)) {
    const value = localStorage.getItem(storageKey)
    if (value === 'on' || value === 'off') partial[pref] = value === 'on'
    else if (value !== null) localStorage.removeItem(storageKey)
  }
  if (!Object.keys(partial).length) return
  try {
    await savePrefs(partial)
    Object.keys(LOCAL_PREFS).forEach((key) => localStorage.removeItem(key))
  } catch {}
}

/**
 * Server settings as the admin edits them: the registry schema, the saved
 * values, a working draft, and per-field errors. Values stay in wire format
 * (strings; "" = default, or "follow the environment" when env_var is set).
 */
import { computed, reactive } from 'vue'
import { api } from '../../api.js'

export const server = reactive({
  loaded: false,
  loading: false,
  loadError: '',
  schema: null, // { sections: [...] }
  values: {}, // saved, as the server returned them
  draft: {}, // what the form shows
  errors: {}, // key -> message from a 422
  saving: false,
  setup: null, // /api/setup-status
  info: null, // /api/server-info
  services: [], // /api/admin/external-services
})

export const settingsByKey = computed(() => {
  const map = {}
  for (const section of server.schema?.sections || []) {
    for (const s of section.settings) map[s.key] = s
  }
  return map
})

export const sections = computed(() => server.schema?.sections || [])

export async function loadServer(force = false) {
  if ((server.loaded || server.loading) && !force) return
  server.loading = true
  server.loadError = ''
  const results = await Promise.allSettled([
    api('/api/server-settings/schema'),
    api('/api/server-settings'),
    api('/api/setup-status'),
    api('/api/server-info'),
    api('/api/admin/external-services'),
  ])
  const value = (i, fallback) => (results[i].status === 'fulfilled' ? results[i].value : fallback)
  server.schema = value(0, null)
  setSaved(value(1, {}))
  server.setup = value(2, null)
  server.info = value(3, null)
  server.services = value(4, [])
  const failed = results.find((r) => r.status === 'rejected')
  if (failed) server.loadError = `Some server settings couldn't load: ${failed.reason.message}`
  server.loaded = true
  server.loading = false
}

function setSaved(values) {
  server.values = { ...values }
  server.draft = { ...values }
  server.errors = {}
}

/** Re-read what saving can change elsewhere: checklist and service states. */
export async function refreshStatus() {
  const [setup, services] = await Promise.allSettled([
    api('/api/setup-status'),
    api('/api/admin/external-services'),
  ])
  if (setup.status === 'fulfilled') server.setup = setup.value
  if (services.status === 'fulfilled') server.services = services.value
}

// ---------- value semantics ----------

const ENV = '\u0000env'

function isNumber(s) {
  return s.type === 'int' || s.type === 'float'
}

/** A comparable form of a wire value: "" resolves to the default (or the
 * environment marker) and numbers compare by value, so "15" equals "15.0". */
function canon(s, raw) {
  const v = raw ?? ''
  if (v === '') return s.env_var ? ENV : canonValue(s, s.default)
  return canonValue(s, v)
}

function canonValue(s, v) {
  if (isNumber(s) && v !== '' && Number.isFinite(Number(v))) return String(Number(v))
  if (s.type === 'bool') return ['1', 'true', 'yes', 'on'].includes(String(v).toLowerCase()) ? '1' : '0'
  return v
}

/** The value a control should show for a wire value. */
export function effective(s, raw) {
  const v = raw ?? ''
  if (v !== '') return v
  if (s.env_var && s.env_value != null) return s.env_value
  return s.default
}

export function followsEnv(s, raw) {
  return Boolean(s.env_var) && (raw ?? '') === ''
}

export function isOn(s, raw) {
  const v = effective(s, raw)
  if (s.type === 'bool') return canonValue(s, v) === '1'
  return v !== '' && v != null
}

export function isDirty(key) {
  const s = settingsByKey.value[key]
  if (!s) return false
  return canon(s, server.draft[key]) !== canon(s, server.values[key])
}

export function differsFromDefault(key) {
  const s = settingsByKey.value[key]
  return Boolean(s) && canon(s, server.draft[key]) !== canon(s, '')
}

/** Whether a setting's depends_on is met by the current draft. */
export function dependencyMet(s) {
  if (!s.depends_on) return true
  const dep = settingsByKey.value[s.depends_on]
  return !dep || isOn(dep, server.draft[dep.key])
}

export function dirtyKeys(keys) {
  return keys.filter((key) => isDirty(key))
}

export const allDirtyKeys = computed(() =>
  Object.keys(settingsByKey.value).filter((key) => isDirty(key))
)

export function setDraft(key, value) {
  server.draft[key] = value
  if (server.errors[key]) delete server.errors[key]
}

export function discard(keys = Object.keys(server.draft)) {
  for (const key of keys) {
    server.draft[key] = server.values[key]
    delete server.errors[key]
  }
}

/** PUT only the changed keys among `keys`. Returns true when saved; on a
 * 422 the field errors land in server.errors and it returns false. */
export async function save(keys) {
  const changed = dirtyKeys(keys)
  if (!changed.length) return true
  const body = Object.fromEntries(changed.map((key) => [key, server.draft[key] ?? '']))
  server.saving = true
  try {
    const saved = await api('/api/server-settings', { method: 'PUT', body })
    // Keep unsaved edits outside `keys` as they are.
    const pending = Object.fromEntries(
      Object.keys(server.draft)
        .filter((key) => !keys.includes(key) && isDirty(key))
        .map((key) => [key, server.draft[key]])
    )
    setSaved(saved)
    Object.assign(server.draft, pending)
    refreshStatus()
    return true
  } catch (e) {
    if (e.status === 422 && Object.keys(e.fields || {}).length) {
      server.errors = { ...e.fields }
      return false
    }
    throw e
  } finally {
    server.saving = false
  }
}

// ---------- outbound hosts per setting ----------

/** Hosts a setting sends data to, from the external-services overview. */
export function hostsFor(key) {
  const hosts = new Set()
  for (const service of server.services) {
    if (service.settings.includes(key)) service.hosts.forEach((h) => hosts.add(h))
  }
  return [...hosts]
}

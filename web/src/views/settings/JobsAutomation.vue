<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../../api.js'

const automation = ref(null)
const jobs = ref(null)
const libraries = ref([])
const error = ref('')

onMounted(async () => {
  const [auto, recent, libs] = await Promise.allSettled([
    api('/api/admin/automation'),
    api('/api/jobs'),
    api('/api/libraries'),
  ])
  if (auto.status === 'fulfilled') automation.value = auto.value
  if (recent.status === 'fulfilled') jobs.value = recent.value
  if (libs.status === 'fulfilled') libraries.value = libs.value
  const failed = [auto, recent].find((r) => r.status === 'rejected')
  if (failed) error.value = `Couldn't load everything here: ${failed.reason.message}`
})

const libraryNames = computed(() => Object.fromEntries(libraries.value.map((l) => [l.id, l.name])))

const KINDS = {
  scan: 'Scan', 'watch-scan': 'Watch scan', 'zotero-sync': 'Zotero sync', 'zotero-import': 'Zotero import',
  'citations-refresh': 'Citations', 'ocr-library': 'OCR', ocr: 'OCR', tts: 'Narration', compile: 'LaTeX compile',
  install: 'Install', upgrade: 'Upgrade',
}

function when(value) {
  return value ? new Date(value).toLocaleString() : '—'
}

function interval(minutes) {
  if (minutes % 1440 === 0) return `every ${minutes / 1440} day${minutes === 1440 ? '' : 's'}`
  if (minutes % 60 === 0) return `every ${minutes / 60} hour${minutes === 60 ? '' : 's'}`
  return `every ${minutes} minutes`
}

function reportLine(report) {
  if (!report) return ''
  return Object.entries(report)
    .filter(([key, v]) => key !== 'error' && (typeof v === 'number' || (Array.isArray(v) && v.length)))
    .map(([key, v]) => `${key.replace(/_/g, ' ')} ${Array.isArray(v) ? v.length : v}`)
    .join(' · ')
}
</script>

<template>
  <section class="card block" aria-labelledby="auto-title">
    <h2 id="auto-title" class="block-title">What runs on its own</h2>
    <p v-if="error" class="error-text small">{{ error }}</p>
    <template v-if="automation">
      <p class="muted small intro">
        Watched folders are checked every {{ automation.watch_poll_seconds }} s and Zotero
        syncs every {{ automation.sync_poll_seconds }} s; each library's own interval decides
        when it actually runs. Each is set up on its library's page.
      </p>
      <h3 class="sub-title">Watched folders</h3>
      <p v-if="!automation.watches.length" class="muted small empty-line">No library watches its folder yet.</p>
      <ul v-else class="row-list auto-list">
        <li v-for="w in automation.watches" :key="`w${w.library_id}`" class="auto-row">
          <div class="auto-main">
            <span class="auto-head">
              <router-link :to="`/libraries/${w.library_id}?open=watch`"><strong>{{ w.library_name }}</strong></router-link>
              <span class="badge" :class="w.last_error ? 'reading' : w.enabled ? 'read' : ''">
                {{ w.last_error ? 'Error' : w.enabled ? 'On' : 'Paused' }}
              </span>
            </span>
            <span class="muted small">
              Rescans {{ interval(w.interval_minutes) }} · last {{ when(w.last_run_at) }} ·
              next {{ w.enabled ? when(w.next_run_at) : 'paused' }}<template v-if="w.created_by"> · set up by {{ w.created_by }}</template>
            </span>
            <span v-if="reportLine(w.last_report)" class="muted small">Last run: {{ reportLine(w.last_report) }}</span>
            <span v-if="w.last_error" class="error-text small">{{ w.last_error }}</span>
          </div>
        </li>
      </ul>
      <h3 class="sub-title">Zotero syncs</h3>
      <p v-if="!automation.syncs.length" class="muted small empty-line">No library syncs from Zotero yet.</p>
      <ul v-else class="row-list auto-list">
        <li v-for="s in automation.syncs" :key="`s${s.library_id}`" class="auto-row">
          <div class="auto-main">
            <span class="auto-head">
              <router-link :to="`/libraries/${s.library_id}?open=import`"><strong>{{ s.library_name }}</strong></router-link>
              <span class="badge" :class="s.last_error ? 'reading' : 'read'">{{ s.last_error ? 'Error' : 'On' }}</span>
            </span>
            <span class="muted small mono-path">{{ s.zotero_dir }}</span>
            <span class="muted small">
              Syncs {{ interval(s.interval_minutes) }} · last {{ when(s.last_run_at) }} · next {{ when(s.next_run_at) }}
            </span>
            <span v-if="reportLine(s.last_report)" class="muted small">Last run: {{ reportLine(s.last_report) }}</span>
            <span v-if="s.last_error" class="error-text small">{{ s.last_error }}</span>
          </div>
        </li>
      </ul>
    </template>
  </section>

  <section class="card block" aria-labelledby="jobs-title">
    <h2 id="jobs-title" class="block-title">Recent jobs</h2>
    <p class="muted small intro">Scans, imports, narrations and compiles since the server started.</p>
    <p v-if="jobs && !jobs.length" class="muted small">Nothing has run since the server started.</p>
    <ul v-else-if="jobs" class="row-list">
      <li v-for="j in jobs" :key="j.id" class="job-row">
        <span class="job-cell">
          <span class="small">
            <strong>{{ KINDS[j.kind] || j.kind }}</strong> ·
            <router-link :to="`/libraries/${j.library_id}`">{{ libraryNames[j.library_id] || `library ${j.library_id}` }}</router-link>
            · {{ when(j.started_at) }}
          </span>
          <span v-if="j.error" class="error-text small">{{ j.error }}</span>
        </span>
        <span class="badge" :class="{ read: j.status === 'done', reading: j.status === 'running' }">{{ j.status }}</span>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.sub-title { font-size: 14px; margin: 14px 0 8px; }
.empty-line { margin-bottom: 6px; }
.auto-row { padding-top: 8px; border-top: 1px solid var(--border); }
.auto-main, .job-cell { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.auto-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mono-path { font-family: var(--font-mono); overflow-wrap: anywhere; }
</style>

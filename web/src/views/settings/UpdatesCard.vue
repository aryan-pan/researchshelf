<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../../api.js'

const info = ref(null)
const error = ref('')
const checking = ref(false)
const showChanges = ref(false)
const restarting = ref(false)
const slow = ref(false)
let alive = true
let boot = ''
let watching = false

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

onMounted(async () => {
  try {
    info.value = await api('/api/admin/upgrade')
    boot = info.value.boot
    if (info.value.upgrading) follow()
    else if (!info.value.checked_at && info.value.auto_check) check()
  } catch (e) {
    error.value = e.message
  }
})
onBeforeUnmount(() => (alive = false))

const release = computed(() => info.value?.method === 'release')
const headline = computed(() => {
  const i = info.value
  if (!i.latest) return ''
  if (release.value) return `ResearchShelf ${i.latest} is available`
  const count = `${i.change_count} new change${i.change_count === 1 ? '' : 's'}`
  return i.latest === i.version ? count : `ResearchShelf ${i.latest} is available (${count})`
})
const checked = computed(() => {
  const i = info.value
  if (i.check_error) return i.check_error
  if (!i.checked_at) return 'Not checked for a new version yet.'
  const minutes = Math.round((Date.now() - new Date(i.checked_at)) / 60000)
  const when = minutes < 1 ? 'just now' : minutes < 60 ? `${minutes} min ago`
    : new Date(i.checked_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
  return `${i.latest ? 'Checked' : 'Up to date. Checked'} ${when}.`
})

async function check() {
  checking.value = true
  error.value = ''
  try {
    info.value = await api('/api/admin/upgrade/check', { method: 'POST' })
  } catch (e) {
    error.value = e.message
  } finally {
    checking.value = false
  }
}

async function upgrade() {
  error.value = ''
  try {
    await api('/api/admin/upgrade', { method: 'POST' })
    info.value = { ...info.value, upgrading: true, step: 'Starting', error: '' }
    follow()
  } catch (e) {
    error.value = e.message
  }
}

async function restart() {
  const running = info.value.running_jobs
  const warning = running
    ? `${running} job${running === 1 ? ' is' : 's are'} running and will be cut off. Restart anyway?`
    : 'Restart ResearchShelf? It is back in a few seconds.'
  if (!window.confirm(warning)) return
  error.value = ''
  try {
    await api(`/api/admin/restart?force=${Boolean(running)}`, { method: 'POST' })
    restarting.value = true
    follow()
  } catch (e) {
    error.value = e.message
  }
}

/* Follows the server through the upgrade and the restart. While it is down
   every request fails, which is expected; a new `boot` means it is back. */
async function follow() {
  if (watching) return
  watching = true
  let downSince = 0
  while (alive) {
    await pause(1500)
    try {
      const now = await api('/api/admin/upgrade')
      if (now.boot !== boot) {
        window.location.reload()
        return
      }
      info.value = now
      downSince = 0
      if (now.step === 'Restarting') restarting.value = true
      else if (!now.upgrading && !restarting.value) break
    } catch {
      restarting.value = true
      downSince ||= Date.now()
      slow.value = Date.now() - downSince > 60000
    }
  }
  watching = false
}
</script>

<template>
  <section class="card block" aria-labelledby="updates-title">
    <h2 id="updates-title" class="block-title">Updates</h2>
    <p v-if="!info && error" class="error-text small">{{ error }}</p>
    <template v-if="info">
      <div v-if="restarting" class="working" role="status">
        <strong>Restarting…</strong>
        <span class="bar unknown"><span></span></span>
        <span v-if="!slow" class="muted small">This page reloads by itself when the server is back.</span>
        <span v-else class="small error-text">
          This is taking longer than usual. If the server doesn't come back, start it the way you
          normally do; it goes back to the version that worked.
        </span>
      </div>
      <div v-else-if="info.upgrading" class="working" role="status">
        <strong>{{ info.step || 'Starting' }}…</strong>
        <span class="bar unknown"><span></span></span>
        <span class="muted small">
          The server keeps working until it restarts. You can leave this page.
        </span>
      </div>
      <template v-else>
        <p v-if="info.latest" class="new">
          <strong>{{ headline }}</strong>
          <a v-if="release" :href="info.notes_url" target="_blank" rel="noopener" class="small">What's new ↗</a>
          <button v-else-if="info.changes.length" class="link small" @click="showChanges = !showChanges">
            {{ showChanges ? 'Hide changes' : "What's new" }}
          </button>
        </p>
        <ul v-if="showChanges && info.changes.length" class="changes small">
          <li v-for="(c, n) in info.changes" :key="n">{{ c }}</li>
        </ul>
        <p class="small muted">This server runs {{ info.version }}. {{ checked }}</p>
        <p v-if="info.failed" class="small error-text">
          {{ info.failed.version }} was installed but didn't start, so {{ info.version }} was
          brought back. ({{ info.failed.reason }})
        </p>
        <p v-if="info.error" class="small error-text" role="alert">{{ info.error }}</p>
        <p v-if="error" class="small error-text" role="alert">{{ error }}</p>
        <p v-if="info.unsupported" class="small">{{ info.unsupported }}</p>
        <div class="actions">
          <button v-if="info.latest && !info.unsupported" class="btn btn-primary" @click="upgrade()">
            {{ info.failed || info.error ? 'Try again' : 'Upgrade and restart' }}
          </button>
          <button class="btn" :disabled="checking" @click="check()">
            {{ checking ? 'Checking…' : 'Check now' }}
          </button>
          <button v-if="info.can_restart" class="btn btn-ghost" @click="restart()">Restart server</button>
        </div>
      </template>
    </template>
  </section>
</template>

<style scoped>
.new { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; }
.link { background: none; border: 0; padding: 0; color: var(--accent); cursor: pointer; font: inherit; font-size: 13px; }
.changes { margin: 0; padding-left: 18px; color: var(--text-2); display: flex; flex-direction: column; gap: 3px; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 4px; }
.working { display: flex; flex-direction: column; gap: 8px; max-width: 460px; }
.bar { height: 6px; border-radius: 999px; background: var(--surface-2); overflow: hidden; }
.bar span { display: block; height: 100%; width: 35%; border-radius: inherit; background: var(--accent); animation: updates-slide 1.4s ease-in-out infinite; }
@keyframes updates-slide { 0% { margin-left: -35%; } 100% { margin-left: 100%; } }
@media (prefers-reduced-motion: reduce) { .bar span { animation: none; width: 100%; opacity: 0.5; } }
.block { display: flex; flex-direction: column; gap: 10px; }
.block p { margin: 0; }
</style>

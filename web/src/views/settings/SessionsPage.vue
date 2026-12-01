<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, currentUser, reportError, setToken } from '../../api.js'

const sessions = ref(null)
const message = ref('')

onMounted(load)

async function load() {
  try {
    sessions.value = await api('/api/me/sessions')
  } catch (e) {
    reportError(e, "Couldn't load your sessions")
  }
}

const others = computed(() => (sessions.value || []).filter((s) => !s.current))

function when(value) {
  if (!value) return '—'
  const date = new Date(value)
  const minutes = Math.round((Date.now() - date) / 60000)
  if (minutes >= 0 && minutes < 2) return 'just now'
  if (minutes >= 0 && minutes < 60) return `${minutes} minutes ago`
  return date.toLocaleString()
}

async function revoke(session) {
  const prompt = session.current
    ? 'Sign out of this browser? You will need to sign in again here.'
    : `Sign out ${session.client}? It will need to sign in again.`
  if (!window.confirm(prompt)) return
  try {
    await api(`/api/me/sessions/${session.id}`, { method: 'DELETE' })
  } catch (e) {
    reportError(e, "Couldn't end that session")
    return
  }
  if (session.current) {
    setToken(null)
    currentUser.value = null
    window.location.assign('/login')
    return
  }
  sessions.value = sessions.value.filter((s) => s.id !== session.id)
  message.value = `Signed out ${session.client}.`
}

async function revokeOthers() {
  if (!window.confirm('Sign out every other browser and device? This one stays signed in.')) return
  try {
    const { ended } = await api('/api/me/sessions/revoke-others', { method: 'POST' })
    message.value = `Signed out ${ended} other session${ended === 1 ? '' : 's'}.`
    await load()
  } catch (e) {
    reportError(e, "Couldn't sign out the other sessions")
  }
}
</script>

<template>
  <section class="card block">
    <h2 class="block-title">Sessions</h2>
    <p class="muted small intro">
      Every browser and device signed in to your account. API keys are listed
      separately and aren't affected here.
    </p>
    <p v-if="message" class="success small" role="status">{{ message }}</p>
    <p v-if="!sessions" class="muted small">Loading…</p>
    <ul v-else class="row-list session-list">
      <li v-for="s in sessions" :key="s.id" class="session-row">
        <div class="session-main">
          <span class="session-head">
            <strong>{{ s.client }}</strong>
            <span v-if="s.current" class="badge accent">This device</span>
          </span>
          <span class="muted small">
            Last used {{ when(s.last_used_at) }} · signed in {{ when(s.created_at) }} ·
            expires {{ new Date(s.expires_at).toLocaleDateString() }}
          </span>
          <span v-if="s.user_agent" class="muted small ua" :title="s.user_agent">{{ s.user_agent }}</span>
        </div>
        <button type="button" class="btn small-btn" :class="{ 'btn-danger': !s.current }" @click="revoke(s)">
          {{ s.current ? 'Sign out' : 'Revoke' }}
        </button>
      </li>
    </ul>
    <div v-if="sessions" class="form-actions">
      <button type="button" class="btn" :disabled="!others.length" @click="revokeOthers">
        Sign out everywhere else
      </button>
      <span v-if="!others.length" class="muted small">You're only signed in here.</span>
    </div>
  </section>
</template>

<style scoped>
.session-row { align-items: flex-start !important; padding-top: 10px; border-top: 1px solid var(--border); }
.session-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.session-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.ua { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; font-size: 12px; }
</style>

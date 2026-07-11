<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, currentUser } from '../api.js'

const version = ref('')
const keys = ref([])
const newKeyName = ref('')
const freshKey = ref(null) // shown once after creation
const keyError = ref('')

const users = ref([])
const newUser = ref({})
const userError = ref('')

const copied = ref('')

const origin = window.location.origin
const tokenForSnippets = computed(() => freshKey.value?.token || '$TOKEN')
const connectorCommand = computed(
  () => `researchshelf-connector --server ${origin} --token ${tokenForSnippets.value} --library 1`
)
const briefCurl = computed(
  () => `curl -s ${origin}/api/projects/1/brief -H "authorization: Bearer ${tokenForSnippets.value}"`
)

onMounted(async () => {
  const [health, keyList] = await Promise.all([api('/api/health'), api('/api/keys')])
  version.value = health.version
  keys.value = keyList
  if (currentUser.value?.is_admin) users.value = await api('/api/users')
})

async function createKey() {
  keyError.value = ''
  if (!newKeyName.value.trim()) return
  try {
    freshKey.value = await api('/api/keys', {
      method: 'POST',
      body: { name: newKeyName.value.trim() },
    })
    newKeyName.value = ''
    keys.value = await api('/api/keys')
  } catch (e) {
    keyError.value = e.message
  }
}

async function revokeKey(key) {
  if (!window.confirm(`Revoke "${key.name}"? Anything using it stops working.`)) return
  await api(`/api/keys/${key.id}`, { method: 'DELETE' })
  keys.value = keys.value.filter((k) => k.id !== key.id)
  if (freshKey.value?.id === key.id) freshKey.value = null
}

async function copy(text, which) {
  await navigator.clipboard.writeText(text)
  copied.value = which
  setTimeout(() => (copied.value = ''), 1400)
}

async function addUser() {
  userError.value = ''
  try {
    await api('/api/users', { method: 'POST', body: newUser.value })
    newUser.value = {}
    users.value = await api('/api/users')
  } catch (e) {
    userError.value = e.message
  }
}

async function setAdmin(user, isAdmin) {
  userError.value = ''
  try {
    await api(`/api/users/${user.id}`, { method: 'PATCH', body: { is_admin: isAdmin } })
    users.value = await api('/api/users')
  } catch (e) {
    userError.value = e.message
  }
}

async function resetPassword(user) {
  const password = window.prompt(`New password for ${user.name} (min 8 characters):`)
  if (!password) return
  userError.value = ''
  try {
    await api(`/api/users/${user.id}`, { method: 'PATCH', body: { password } })
  } catch (e) {
    userError.value = e.message
  }
}
</script>

<template>
  <div class="settings">
    <h1 class="display page-title">Settings</h1>
    <p class="muted small">ResearchShelf v{{ version }}</p>

    <section class="card block">
      <h2 class="block-title">API keys</h2>
      <p class="muted small intro">
        Long-lived tokens for agents and integrations — the Zotero connector
        relay, LLM agents working project briefs, scripts pulling BibTeX.
        Each key acts as you.
      </p>
      <div v-if="freshKey" class="fresh-key">
        <p class="small"><strong>{{ freshKey.name }}</strong> created — copy the token now, it won't be shown again:</p>
        <div class="token-row">
          <code class="mono token">{{ freshKey.token }}</code>
          <button class="btn" @click="copy(freshKey.token, 'key')">
            {{ copied === 'key' ? 'Copied ✓' : 'Copy' }}
          </button>
        </div>
      </div>
      <ul v-if="keys.length" class="row-list">
        <li v-for="k in keys" :key="k.id">
          <span><strong>{{ k.name }}</strong></span>
          <button class="btn btn-danger revoke" @click="revokeKey(k)">Revoke</button>
        </li>
      </ul>
      <form class="inline-form" @submit.prevent="createKey">
        <input v-model="newKeyName" placeholder="Key name, e.g. claude-agent" />
        <button class="btn btn-primary">Create key</button>
      </form>
      <p v-if="keyError" class="error-text small">{{ keyError }}</p>
    </section>

    <section class="card block">
      <h2 class="block-title">Connect an agent</h2>
      <p class="muted small intro">
        Create an API key above, then use it in these — the snippets fill it
        in automatically while the fresh key is visible.
      </p>
      <label>Capture from the browser (Zotero connector relay, run where your browser is)</label>
      <div class="token-row">
        <code class="mono snippet-code">{{ connectorCommand }}</code>
        <button class="btn" @click="copy(connectorCommand, 'conn')">
          {{ copied === 'conn' ? 'Copied ✓' : 'Copy' }}
        </button>
      </div>
      <label>Give an LLM a project's context (papers, notes, and how to suggest back)</label>
      <div class="token-row">
        <code class="mono snippet-code">{{ briefCurl }}</code>
        <button class="btn" @click="copy(briefCurl, 'brief')">
          {{ copied === 'brief' ? 'Copied ✓' : 'Copy' }}
        </button>
      </div>
      <p class="muted small">
        Full REST API reference lives at <a href="/docs" target="_blank" rel="noopener">/docs</a>.
      </p>
    </section>

    <section v-if="currentUser?.is_admin" class="card block">
      <h2 class="block-title">Users</h2>
      <ul class="row-list">
        <li v-for="u in users" :key="u.id">
          <span class="user-cell">
            <strong>{{ u.name }}</strong>
            <span class="muted small">{{ u.email }}</span>
          </span>
          <span class="user-actions">
            <span v-if="u.is_admin" class="badge accent">admin</span>
            <button v-if="!u.is_admin" class="btn small-action" @click="setAdmin(u, true)">Make admin</button>
            <button v-else-if="u.id !== currentUser.id" class="btn small-action" @click="setAdmin(u, false)">Remove admin</button>
            <button class="btn small-action" @click="resetPassword(u)">Reset password</button>
          </span>
        </li>
      </ul>
      <form class="inline-form wrap" @submit.prevent="addUser">
        <input v-model="newUser.name" placeholder="Name" required />
        <input v-model="newUser.email" type="email" placeholder="email@lab.edu" required />
        <input v-model="newUser.password" type="password" placeholder="Password (min 8)" required minlength="8" />
        <button class="btn btn-primary">Add user</button>
      </form>
      <p v-if="userError" class="error-text small">{{ userError }}</p>
    </section>
  </div>
</template>

<style scoped>
.settings { max-width: 720px; }
.page-title { font-size: clamp(22px, 4vw, 28px); }
.settings > .muted { margin-bottom: 20px; }

.block { padding: 20px; margin-bottom: 16px; }
.block-title { font-size: 13.5px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-2); margin-bottom: 10px; }
.intro { margin-bottom: 14px; }

.fresh-key {
  background: var(--accent-soft);
  border-radius: var(--radius-sm);
  padding: 12px 14px;
  margin-bottom: 14px;
}
.token-row { display: flex; gap: 8px; align-items: center; margin: 8px 0 14px; }
.token, .snippet-code {
  flex: 1;
  background: var(--surface-2);
  border-radius: var(--radius-sm);
  padding: 8px 12px;
  font-size: 12.5px;
  overflow-x: auto;
  white-space: nowrap;
}
.fresh-key .token { background: var(--surface); }

.row-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 10px; margin-bottom: 16px; }
.row-list li { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
.user-cell { display: flex; flex-direction: column; min-width: 0; }
.user-actions { display: flex; gap: 7px; align-items: center; flex: none; }
.small-action { min-height: 30px; padding: 3px 10px; font-size: 12.5px; }
.revoke { min-height: 30px; padding: 3px 12px; font-size: 12.5px; }

.inline-form { display: flex; gap: 8px; }
.inline-form.wrap { flex-wrap: wrap; }
.inline-form input { flex: 1; min-width: 150px; }
.inline-form .btn { flex: none; }
</style>

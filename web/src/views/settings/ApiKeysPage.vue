<script setup>
import { onMounted, ref } from 'vue'
import { api, reportError } from '../../api.js'
import { copied, copy, freshKey } from './apiKeys.js'
import { refreshStatus } from './serverStore.js'

const props = defineProps({ isAdmin: Boolean })

const keys = ref(null)
const newKeyName = ref('')
const error = ref('')

onMounted(load)

async function load() {
  try {
    keys.value = await api('/api/keys')
  } catch (e) {
    error.value = `Couldn't load your API keys: ${e.message}`
  }
}

async function createKey() {
  error.value = ''
  if (!newKeyName.value.trim()) {
    error.value = 'Give the key a name, so you can tell later what uses it.'
    return
  }
  try {
    freshKey.value = await api('/api/keys', { method: 'POST', body: { name: newKeyName.value.trim() } })
    newKeyName.value = ''
    await load()
    if (props.isAdmin) refreshStatus()
  } catch (e) {
    error.value = e.message
  }
}

async function revokeKey(key) {
  if (!window.confirm(`Revoke “${key.name}”? Anything using it stops working.`)) return
  try {
    await api(`/api/keys/${key.id}`, { method: 'DELETE' })
  } catch (e) {
    reportError(e, "Couldn't revoke the key")
    return
  }
  keys.value = keys.value.filter((k) => k.id !== key.id)
  if (freshKey.value?.id === key.id) freshKey.value = null
}
</script>

<template>
  <section class="card block">
    <h2 class="block-title">API keys</h2>
    <p class="muted small intro">
      Long-lived keys for agents and integrations — the Zotero connector relay,
      LLM agents working project briefs, scripts pulling BibTeX. Each key acts
      as you and never expires; revoke it when you stop using it.
    </p>
    <div v-if="freshKey" class="fresh-key">
      <p class="small"><strong>{{ freshKey.name }}</strong> created — copy the key now, it won't be shown again:</p>
      <div class="token-row">
        <code class="mono token">{{ freshKey.token }}</code>
        <button type="button" class="btn" @click="copy(freshKey.token, 'key')">{{ copied === 'key' ? 'Copied ✓' : 'Copy' }}</button>
      </div>
      <p class="small"><router-link to="/settings/agents">Use it to connect an agent →</router-link></p>
    </div>
    <p v-if="keys && !keys.length" class="muted small">No API keys yet.</p>
    <ul v-else-if="keys" class="row-list">
      <li v-for="k in keys" :key="k.id">
        <span class="key-cell">
          <strong>{{ k.name }}</strong>
          <span class="muted small">Created {{ new Date(k.created_at).toLocaleDateString() }}</span>
        </span>
        <button type="button" class="btn btn-danger small-btn" @click="revokeKey(k)">Revoke</button>
      </li>
    </ul>
    <form class="inline-form" @submit.prevent="createKey()">
      <label for="key-name" class="visually-hidden">Key name</label>
      <input id="key-name" v-model="newKeyName" placeholder="Key name, e.g. claude-agent" maxlength="100" />
      <button class="btn btn-primary">Create key</button>
    </form>
    <p v-if="error" class="error-text small" role="alert">{{ error }}</p>
  </section>
</template>

<style scoped>
.fresh-key { background: var(--accent-soft); border-radius: var(--radius-sm); padding: 12px 14px; margin-bottom: 14px; }
.fresh-key .token { background: var(--surface); }
.key-cell { display: flex; flex-direction: column; min-width: 0; }
</style>

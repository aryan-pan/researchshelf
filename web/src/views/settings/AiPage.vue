<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, reportError } from '../../api.js'

const CLAUDE_MODELS = ['claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5', 'claude-fable-5-2']
const KEY_LINKS = {
  anthropic: 'https://platform.claude.com/settings/keys',
  openai: 'https://platform.openai.com/api-keys',
}

const status = ref(null)
const error = ref('')
const choosing = ref('') // '' | 'chatgpt' | 'anthropic' | 'openai'
const keyForm = ref({ api_key: '', model: '' })
const plan = ref(null) // {url, redirect_uri, automatic, pasted, opened}
const models = ref([])
const busy = ref(false)
const modelDraft = ref('')

const connection = computed(() => status.value?.connection || null)
const isPlan = computed(() => connection.value?.kind === 'chatgpt')
const providerName = computed(() =>
  ({ anthropic: 'Anthropic', openai: 'OpenAI', chatgpt: 'OpenAI' })[connection.value?.kind] || '',
)

onMounted(load)

async function load() {
  try {
    status.value = await api('/api/me/ai')
    modelDraft.value = status.value.connection?.model || ''
    if (status.value.connection?.kind === 'chatgpt' && !status.value.connection.needs_sign_in) {
      loadModels()
    }
  } catch (e) {
    error.value = `Couldn't load your AI settings: ${e.message}`
  }
}

async function loadModels() {
  try {
    models.value = await api('/api/me/ai/chatgpt/models')
  } catch {
    models.value = []
  }
}

function choose(kind) {
  error.value = ''
  choosing.value = choosing.value === kind ? '' : kind
  keyForm.value = { api_key: '', model: kind === 'anthropic' ? CLAUDE_MODELS[0] : '' }
  plan.value = null
  stopWatching()
}

async function saveKey() {
  error.value = ''
  if (choosing.value === 'openai' && !keyForm.value.model.trim()) {
    error.value = 'Name the OpenAI model to use, for example the one your key is meant for.'
    return
  }
  busy.value = true
  try {
    status.value = await api('/api/me/ai', {
      method: 'PUT',
      body: { kind: choosing.value, api_key: keyForm.value.api_key.trim(), model: keyForm.value.model.trim() },
    })
    modelDraft.value = status.value.connection?.model || ''
    choosing.value = ''
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function startPlan() {
  error.value = ''
  try {
    const started = await api('/api/me/ai/chatgpt/start', { method: 'POST' })
    plan.value = { ...started, pasted: '', opened: true }
    window.open(started.url, '_blank', 'noopener')
    stopWatching()
    if (started.automatic) watcher = setInterval(checkConnected, 2000)
  } catch (e) {
    error.value = e.message
  }
}

// The server is waiting for the sign-in itself: watch for it to arrive.
let watcher = null
function stopWatching() {
  clearInterval(watcher)
  watcher = null
}
onUnmounted(stopWatching)

async function checkConnected() {
  const fresh = await api('/api/me/ai').catch(() => null)
  const signedIn = fresh?.connection?.kind === 'chatgpt' && !fresh.connection.needs_sign_in
  if (!signedIn || !plan.value) return
  stopWatching()
  status.value = fresh
  plan.value = null
  choosing.value = ''
  modelDraft.value = fresh.connection.model || ''
  loadModels()
}

async function finishPlan() {
  error.value = ''
  busy.value = true
  try {
    status.value = await api('/api/me/ai/chatgpt/finish', { method: 'POST', body: { url: plan.value.pasted } })
    stopWatching()
    plan.value = null
    choosing.value = ''
    modelDraft.value = status.value.connection?.model || ''
    loadModels()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function saveModel() {
  try {
    status.value = await api('/api/me/ai', { method: 'PATCH', body: { model: modelDraft.value.trim() } })
  } catch (e) {
    reportError(e, "Couldn't change the model")
  }
}

async function dismissWelcome() {
  status.value = await api('/api/me/ai', { method: 'PATCH', body: { welcomed: true } })
}

async function disconnect() {
  if (!window.confirm('Disconnect? Your AI features go back to the server’s model, if it has one.')) return
  try {
    await api('/api/me/ai', { method: 'DELETE' })
  } catch (e) {
    reportError(e, "Couldn't disconnect")
    return
  }
  await load()
}
</script>

<template>
  <section class="card block">
    <h2 class="block-title">AI connection</h2>
    <p class="muted small intro">
      The model behind “Explain this” in the reader, paper summaries,
      questions about papers and related-work drafts.
    </p>

    <template v-if="status">
      <div class="now" :class="{ off: !status.ready }">
        <span class="now-dot" aria-hidden="true"></span>
        <div class="now-text">
          <template v-if="status.ready">
            <strong>{{ status.own ? 'Your own' : 'The server’s' }} {{ status.provider_label }}</strong>
            <span class="muted small"> · {{ status.model }}</span>
            <p class="muted small">
              <template v-if="status.remote">
                Each request sends the passages involved, and your notes where a feature uses them,
                to {{ status.endpoint_host }}<template v-if="status.own">, billed to you</template>.
              </template>
              <template v-else>Runs on {{ status.endpoint_host }}; nothing leaves your network.</template>
            </p>
          </template>
          <template v-else>
            <strong>No AI model yet</strong>
            <p class="muted small">{{ status.reason }}</p>
          </template>
        </div>
      </div>

      <div v-if="connection && isPlan && !connection.welcomed && !connection.needs_sign_in" class="welcome">
        <strong>You’re using your ChatGPT plan</strong>
        <p class="small">
          AI requests you make here count against your ChatGPT plan’s usage, separately from
          anything this server provides. You can see and limit it in ChatGPT’s settings.
        </p>
        <div class="row-actions">
          <a class="btn small-btn" :href="connection.manage_url" target="_blank" rel="noopener">Manage usage ↗</a>
          <button type="button" class="btn btn-primary small-btn" @click="dismissWelcome">Got it</button>
        </div>
      </div>

      <div v-if="connection" class="connected">
        <div class="conn-head">
          <div>
            <strong>{{ connection.label }}</strong>
            <span v-if="connection.account_email" class="muted small"> · {{ connection.account_email }}</span>
            <span v-else-if="connection.key_hint" class="muted small mono"> · {{ connection.key_hint }}</span>
            <p v-if="!status.connections_allowed" class="muted small">
              Your admin has turned off personal AI connections, so this one isn’t used.
            </p>
            <p v-else-if="isPlan && !status.chatgpt_allowed" class="muted small">
              Your admin has turned off ChatGPT plans, so this one isn’t used.
            </p>
            <p v-else-if="connection.needs_sign_in" class="error-text small">
              The ChatGPT sign-in has expired. Connect it again below.
            </p>
          </div>
          <button type="button" class="btn btn-danger small-btn" @click="disconnect">Disconnect</button>
        </div>
        <form class="inline-form" @submit.prevent="saveModel()">
          <label for="ai-model" class="small">Model</label>
          <select v-if="isPlan && models.length" id="ai-model" v-model="modelDraft">
            <option v-for="m in models" :key="m.slug" :value="m.slug">{{ m.name }}</option>
          </select>
          <template v-else>
            <input id="ai-model" v-model="modelDraft" list="ai-model-list" maxlength="200" />
            <datalist v-if="connection.kind === 'anthropic'" id="ai-model-list">
              <option v-for="m in CLAUDE_MODELS" :key="m" :value="m" />
            </datalist>
          </template>
          <button class="btn" :disabled="modelDraft.trim() === connection.model">Save</button>
        </form>
        <p v-if="isPlan" class="small">
          Using ChatGPT plan ·
          <a :href="connection.manage_url" target="_blank" rel="noopener">Manage usage ↗</a>
        </p>
        <p class="muted small">Requests go to {{ providerName }} with your own credentials.</p>
      </div>

      <div v-if="status.connections_allowed" class="choices">
        <p class="small choices-title">
          {{ connection ? 'Switch to' : 'Use your own model' }}
          <span class="muted">— for your requests only{{ status.ready && !status.own ? ', instead of the server’s' : '' }}</span>
        </p>
        <div class="choice-row">
          <button
            v-if="status.chatgpt_allowed" type="button" class="btn choice"
            :class="{ active: choosing === 'chatgpt' }" @click="choose('chatgpt')"
          >Continue with ChatGPT</button>
          <button type="button" class="btn choice" :class="{ active: choosing === 'anthropic' }" @click="choose('anthropic')">Claude API key</button>
          <button type="button" class="btn choice" :class="{ active: choosing === 'openai' }" @click="choose('openai')">OpenAI API key</button>
        </div>

        <div v-if="choosing === 'chatgpt'" class="panel-box">
          <p class="small">
            Use the AI allowance included in your ChatGPT plan. Sign in at ChatGPT and approve
            ResearchShelf; this doesn’t give it access to your ChatGPT conversations.
          </p>
          <ol class="small steps">
            <li>
              <button type="button" class="btn btn-primary small-btn" @click="startPlan">
                {{ plan ? 'Open the sign-in again' : 'Sign in at ChatGPT ↗' }}
              </button>
            </li>
            <li v-if="plan?.automatic">
              <span class="waiting" role="status">
                <span class="waiting-dot" aria-hidden="true"></span>
                Approve in the tab that opened. This page connects by itself once you have.
              </span>
              <details class="paste-instead">
                <summary>The tab ended on a page that doesn’t load?</summary>
                Copy that page’s whole address and paste it here:
                <form class="paste" @submit.prevent="finishPlan()">
                  <input
                    v-model="plan.pasted" placeholder="http://127.0.0.1:1455/auth/callback?code=…"
                    aria-label="The address the sign-in ended on" autocomplete="off"
                  />
                  <button class="btn btn-primary" :disabled="busy || plan.pasted.trim().length < 20">Connect</button>
                </form>
              </details>
            </li>
            <li v-else :class="{ muted: !plan }">
              After you approve, the tab ends on a page that doesn’t load
              (its address starts with <code>{{ plan?.redirect_uri || 'http://127.0.0.1:1455' }}</code>).
              That’s expected — copy that page’s whole address and paste it here:
              <form class="paste" @submit.prevent="finishPlan()">
                <input
                  v-model="plan.pasted" v-if="plan" placeholder="http://127.0.0.1:1455/auth/callback?code=…"
                  aria-label="The address the sign-in ended on" autocomplete="off"
                />
                <button v-if="plan" class="btn btn-primary" :disabled="busy || plan.pasted.trim().length < 20">Connect</button>
              </form>
            </li>
          </ol>
        </div>

        <form v-else-if="choosing" class="panel-box key-form" @submit.prevent="saveKey()">
          <p class="small">
            Paste an API key from your
            <a :href="KEY_LINKS[choosing]" target="_blank" rel="noopener">{{ choosing === 'anthropic' ? 'Claude' : 'OpenAI' }} account ↗</a>.
            Usage is billed to that account. The key is stored on this server and only used for your requests.
          </p>
          <label for="ai-key" class="small">API key</label>
          <input id="ai-key" v-model="keyForm.api_key" type="password" autocomplete="off" required minlength="8" />
          <label for="ai-key-model" class="small">Model</label>
          <input
            id="ai-key-model" v-model="keyForm.model" list="ai-new-model-list" maxlength="200"
            :placeholder="choosing === 'openai' ? 'The model name, as OpenAI lists it' : ''"
          />
          <datalist v-if="choosing === 'anthropic'" id="ai-new-model-list">
            <option v-for="m in CLAUDE_MODELS" :key="m" :value="m" />
          </datalist>
          <div class="row-actions">
            <button type="button" class="btn btn-ghost" @click="choosing = ''">Cancel</button>
            <button class="btn btn-primary" :disabled="busy || keyForm.api_key.trim().length < 8">Connect</button>
          </div>
        </form>
      </div>
      <p v-else-if="!connection" class="muted small">
        Your admin chose the server’s model for everyone, so personal connections are off.
      </p>
    </template>
    <p v-if="error" class="error-text small" role="alert">{{ error }}</p>
  </section>
</template>

<style scoped>
.now { display: flex; gap: 10px; align-items: flex-start; padding: 10px 12px; border-radius: var(--radius-sm); background: var(--surface-2); margin-bottom: 14px; }
.now-dot { width: 9px; height: 9px; border-radius: 50%; background: var(--success, #2f9e44); margin-top: 6px; flex: none; }
.now.off .now-dot { background: var(--border-strong); }
.now-text p { margin: 2px 0 0; }
.welcome { background: var(--accent-soft); border-radius: var(--radius-sm); padding: 12px 14px; margin-bottom: 14px; }
.welcome p { margin: 4px 0 10px; }
.connected { border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 12px 14px; margin-bottom: 14px; display: flex; flex-direction: column; gap: 8px; }
.connected p { margin: 0; }
.conn-head { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }
.choices-title { margin: 0 0 8px; }
.choice-row { display: flex; flex-wrap: wrap; gap: 8px; }
.choice.active { border-color: var(--accent); color: var(--accent); }
.panel-box { margin-top: 12px; padding: 12px 14px; border-radius: var(--radius-sm); background: var(--surface-2); display: flex; flex-direction: column; gap: 6px; }
.panel-box p { margin: 0 0 4px; }
.steps { margin: 4px 0 0; padding-left: 20px; display: flex; flex-direction: column; gap: 10px; }
.waiting { display: inline-flex; align-items: center; gap: 8px; }
.waiting-dot {
  width: 8px; height: 8px; border-radius: 50%; background: var(--accent); flex: none;
  animation: waiting-pulse 1.2s ease-in-out infinite;
}
@keyframes waiting-pulse { 50% { opacity: 0.25; } }
.paste-instead { margin-top: 8px; color: var(--text-2); }
.paste-instead summary { cursor: pointer; }
.paste { display: flex; gap: 8px; margin-top: 6px; }
.paste input { flex: 1; min-width: 0; }
.row-actions { display: flex; gap: 8px; justify-content: flex-end; flex-wrap: wrap; }
.welcome .row-actions { justify-content: flex-start; }
.key-form input { width: 100%; }
</style>

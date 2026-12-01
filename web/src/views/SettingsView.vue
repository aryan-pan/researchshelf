<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { api, currentUser, reportError } from '../api.js'
import { formatSize } from '../format.js'
import { prefs, savePrefs } from '../prefs.js'

const THEMES = ['auto', 'light', 'dark']
const ACCENTS = ['indigo', 'teal', 'crimson', 'forest', 'violet']

const version = ref('')
const keys = ref([])
const newKeyName = ref('')
const freshKey = ref(null) // shown once after creation
const keyError = ref('')

const users = ref([])
const newUser = ref({})
const userError = ref('')

const serverSettings = ref(null)
const serverInfo = ref(null)
const setupStatus = ref(null)
const jobs = ref([])
const serverSaved = ref(false)
const serverError = ref('')
const loadError = ref('')
const prefsError = ref('')
let adminLoaded = false

// "" follows the server's environment default; "1"/"0" are the admin's override.
const crossrefOn = computed(() => {
  const value = serverSettings.value?.crossref_enabled
  if (value === '1' || value === '0') return value === '1'
  return serverInfo.value?.crossref_env_enabled ?? true
})
const setupReadyCount = computed(
  () => (setupStatus.value?.items || []).filter((i) => i.ready).length
)

const copied = ref('')

const origin = window.location.origin
const tokenForSnippets = computed(() => freshKey.value?.token || '$TOKEN')
const connectorCommand = computed(
  () => `researchshelf-connector --server ${origin} --token ${tokenForSnippets.value} --library 1`
)
const briefCurl = computed(
  () => `curl -s ${origin}/api/projects/1/brief -H "authorization: Bearer ${tokenForSnippets.value}"`
)
const mcpCommand = computed(
  () => `claude mcp add researchshelf -- researchshelf-mcp --server ${origin} --token ${tokenForSnippets.value}`
)
const TTS_DEFAULT_VOICES = { kokoro: 'af_heart', openai: 'alloy', elevenlabs: 'Rachel' }

const LOCAL_SUFFIXES = ['.localhost', '.local', '.lan', '.internal', '.home.arpa']

/** Mirrors the server's llm.is_remote: the host drafting context would
 * leave the lab for, or '' when the endpoint is local or private. */
function remoteHost(url) {
  let host
  try {
    host = new URL(url).hostname.toLowerCase().replace(/^\[|\]$/g, '')
  } catch {
    return ''
  }
  if (!host || host === 'localhost' || LOCAL_SUFFIXES.some((s) => host.endsWith(s))) return ''
  if (host.includes(':')) {
    return host === '::1' || /^f[cd]/.test(host) || host.startsWith('fe80') ? '' : host
  }
  const ip = host.match(/^(\d+)\.(\d+)\.\d+\.\d+$/)
  if (ip) {
    const [a, b] = [Number(ip[1]), Number(ip[2])]
    const local = a === 127 || a === 10 || (a === 172 && b >= 16 && b <= 31) ||
      (a === 192 && b === 168) || (a === 169 && b === 254)
    return local ? '' : host
  }
  return host.includes('.') ? host : ''
}

const llmRemoteHost = computed(() => {
  const s = serverSettings.value
  if (!s?.llm_provider) return ''
  const url = (s.llm_base_url || '').trim() || (s.llm_provider === 'ollama' ? 'http://localhost:11434' : '')
  return remoteHost(url)
})

onMounted(async () => {
  const [health, keyList] = await Promise.allSettled([api('/api/health'), api('/api/keys')])
  if (health.status === 'fulfilled') version.value = health.value.version
  if (keyList.status === 'fulfilled') keys.value = keyList.value
  else loadError.value = `Couldn't load your API keys: ${keyList.reason.message}`
  if (currentUser.value?.is_admin) await loadAdmin()
})

// On a full page load the signed-in user arrives after this view mounts.
watch(() => currentUser.value?.is_admin, (isAdmin) => {
  if (isAdmin) loadAdmin()
})

async function loadAdmin() {
  if (adminLoaded) return
  adminLoaded = true
  const results = await Promise.allSettled([
    api('/api/users'),
    api('/api/server-settings'),
    api('/api/server-info'),
    api('/api/setup-status'),
    api('/api/jobs'),
  ])
  const value = (i, fallback) => (results[i].status === 'fulfilled' ? results[i].value : fallback)
  users.value = value(0, [])
  serverSettings.value = value(1, null)
  serverInfo.value = value(2, null)
  setupStatus.value = value(3, null)
  jobs.value = value(4, [])
  const failed = results.find((r) => r.status === 'rejected')
  if (failed) loadError.value = `Some server settings couldn't load: ${failed.reason.message}`
}

async function refreshSetup() {
  if (!currentUser.value?.is_admin) return
  try {
    setupStatus.value = await api('/api/setup-status')
  } catch {
    // The setup checklist is informational; the rest of the page still works.
  }
}

async function saveServerSettings() {
  serverError.value = ''
  try {
    serverSettings.value = await api('/api/server-settings', {
      method: 'PUT',
      body: serverSettings.value,
    })
  } catch (e) {
    serverError.value = e.message
    return
  }
  serverSaved.value = true
  setTimeout(() => (serverSaved.value = false), 1600)
  refreshSetup()
}

async function setPref(partial) {
  prefsError.value = ''
  try {
    await savePrefs(partial)
  } catch (e) {
    prefsError.value = `Applied here, but couldn't save to your account: ${e.message}`
  }
}

function jobLine(job) {
  const when = new Date(job.started_at).toLocaleString()
  return `${job.kind} · library ${job.library_id} · ${when}`
}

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
    refreshSetup()
  } catch (e) {
    keyError.value = e.message
  }
}

function scrollToServer() {
  document.getElementById('server-settings')?.scrollIntoView({ behavior: 'smooth' })
}

async function revokeKey(key) {
  if (!window.confirm(`Revoke "${key.name}"? Anything using it stops working.`)) return
  keyError.value = ''
  try {
    await api(`/api/keys/${key.id}`, { method: 'DELETE' })
  } catch (e) {
    keyError.value = e.message
    return
  }
  keys.value = keys.value.filter((k) => k.id !== key.id)
  if (freshKey.value?.id === key.id) freshKey.value = null
}

async function copy(text, which) {
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    reportError("Couldn't copy — the browser blocked clipboard access")
    return
  }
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
    <p v-if="loadError" class="error-text small">{{ loadError }}</p>

    <section class="card block">
      <h2 class="block-title">Appearance</h2>
      <div class="pref-row">
        <label>Theme</label>
        <div class="chips">
          <button
            v-for="t in THEMES" :key="t" class="chip"
            :class="{ active: prefs.theme === t }" @click="setPref({ theme: t })"
          >{{ t }}</button>
        </div>
      </div>
      <div class="pref-row">
        <label>Accent</label>
        <div class="swatches">
          <button
            v-for="a in ACCENTS" :key="a" class="swatch" :class="[`swatch-${a}`, { active: prefs.accent === a }]"
            :aria-label="`Accent ${a}`" :title="a" @click="setPref({ accent: a })"
          ></button>
        </div>
      </div>
      <div class="pref-row">
        <label>Density</label>
        <div class="chips">
          <button
            v-for="d in ['comfortable', 'compact']" :key="d" class="chip"
            :class="{ active: prefs.density === d }" @click="setPref({ density: d })"
          >{{ d }}</button>
        </div>
      </div>
      <div class="pref-row">
        <label>Libraries open as</label>
        <div class="chips">
          <button
            v-for="v in ['list', 'graph']" :key="v" class="chip"
            :class="{ active: prefs.default_library_view === v }"
            @click="setPref({ default_library_view: v })"
          >{{ v }}</button>
        </div>
      </div>
      <p class="muted small">Saved to your account — follows you to any device.</p>
      <p v-if="prefsError" class="error-text small">{{ prefsError }}</p>
    </section>

    <section v-if="currentUser?.is_admin && setupStatus" class="card block">
      <div class="setup-head">
        <h2 class="block-title">Setup</h2>
        <span class="muted small">{{ setupReadyCount }} of {{ setupStatus.items.length }} ready</span>
      </div>
      <p class="muted small setup-intro">
        Everything ResearchShelf can do, and whether it's switched on. Green is
        ready; the rest are optional — each says what to do next, and the
        controls live in <a href="#server-settings" @click.prevent="scrollToServer">Server settings</a> below.
      </p>
      <ul class="setup-list">
        <li v-for="item in setupStatus.items" :key="item.key" class="setup-item">
          <span class="setup-mark" :class="{ ready: item.ready }" aria-hidden="true">
            {{ item.ready ? '✓' : '○' }}
          </span>
          <div class="setup-body">
            <span class="setup-title">
              {{ item.title }}
              <span class="setup-state" :class="{ ready: item.ready }">
                {{ item.ready ? 'Ready' : 'Optional' }}
              </span>
            </span>
            <span class="muted small">{{ item.summary }}</span>
            <span v-if="item.action" class="setup-action small">
              {{ item.action }}
              <a v-if="item.link" :href="item.link" target="_blank" rel="noopener">{{ item.link_text }}</a>
            </span>
          </div>
        </li>
      </ul>
    </section>

    <section v-if="currentUser?.is_admin && serverSettings" id="server-settings" class="card block">
      <h2 class="block-title">Server</h2>
      <form class="server-form" @submit.prevent="saveServerSettings">
        <div>
          <label for="srv-name">Server name</label>
          <input id="srv-name" v-model="serverSettings.server_name" placeholder="ResearchShelf" />
          <p class="muted small hint">Shown in the header and on the sign-in page.</p>
        </div>
        <label class="toggle-row">
          <input
            type="checkbox" :checked="serverSettings.registration_open === '1'"
            @change="serverSettings.registration_open = $event.target.checked ? '1' : '0'"
          />
          Open registration — anyone who can reach this server may create an account
        </label>
        <label class="toggle-row">
          <input
            type="checkbox" :checked="crossrefOn"
            @change="serverSettings.crossref_enabled = $event.target.checked ? '1' : '0'"
          />
          Crossref metadata enrichment (external calls to api.crossref.org during scans/uploads)
        </label>
        <label class="toggle-row">
          <input
            type="checkbox" :checked="serverSettings.discovery_enabled !== '0'"
            @change="serverSettings.discovery_enabled = $event.target.checked ? '1' : '0'"
          />
          Project inbox discovery (external calls to arXiv and OpenAlex for project keywords)
        </label>
        <label class="toggle-row">
          <input
            type="checkbox" :checked="serverSettings.external_search_enabled !== '0'"
            @change="serverSettings.external_search_enabled = $event.target.checked ? '1' : '0'"
          />
          Find papers (external calls to arXiv and OpenAlex with what members search for)
        </label>
        <label class="toggle-row">
          <input
            type="checkbox" :checked="serverSettings.research_integrity_enabled !== '0'"
            @change="serverSettings.research_integrity_enabled = $event.target.checked ? '1' : '0'"
          />
          Research integrity checks (retraction watch, preprint→published detection, and
          cited-by counts — on-demand calls to Crossref and OpenAlex from a library's
          Integrity panel)
        </label>
        <div>
          <label for="srv-email">Contact email</label>
          <input
            id="srv-email" v-model="serverSettings.contact_email" type="email"
            placeholder="you@lab.edu"
          />
          <p class="muted small hint">
            Sent with OpenAlex and Unpaywall requests, as those services ask.
            Gets your server into their faster "polite" pools; never shown to users.
          </p>
        </div>
        <div>
          <label for="srv-grobid">GROBID URL</label>
          <input
            id="srv-grobid" v-model="serverSettings.grobid_url" class="mono"
            placeholder="http://localhost:8070"
          />
          <p class="muted small hint">
            Optional reference-extraction sidecar: “Fetch citations” parses
            reference lists straight out of the PDFs — offline, and covering
            papers Semantic Scholar doesn't know. Run
            <a href="https://github.com/kermitt2/grobid" target="_blank" rel="noopener">GROBID</a>
            with <span class="mono">docker compose --profile grobid up</span>.
          </p>
        </div>
        <div>
          <label>Publisher metadata API keys</label>
          <div class="key-grid">
            <div class="key-row">
              <input v-model="serverSettings.elsevier_api_key" class="mono" placeholder="Elsevier API key" aria-label="Elsevier API key" />
              <a class="small key-link" href="https://dev.elsevier.com/" target="_blank" rel="noopener">Get a key ↗</a>
            </div>
            <div class="key-row">
              <input v-model="serverSettings.springer_api_key" class="mono" placeholder="Springer Nature API key" aria-label="Springer API key" />
              <a class="small key-link" href="https://dev.springernature.com/" target="_blank" rel="noopener">Get a key ↗</a>
            </div>
            <div class="key-row">
              <input v-model="serverSettings.ieee_api_key" class="mono" placeholder="IEEE Xplore API key" aria-label="IEEE API key" />
              <a class="small key-link" href="https://developer.ieee.org/" target="_blank" rel="noopener">Get a key ↗</a>
            </div>
          </div>
          <p class="muted small hint">
            Optional metadata/abstract fallbacks for “Fetch paper” when
            Crossref comes up short — free registrations on each publisher's
            developer portal. Publisher APIs never serve subscription PDFs —
            for those, use the browser connector with your institutional
            access. Not to be confused with the API keys below, which are
            ResearchShelf's own keys for connecting agents to this server.
          </p>
        </div>
        <div>
          <label for="srv-tts">Listening — text-to-speech narration</label>
          <select id="srv-tts" v-model="serverSettings.tts_provider">
            <option value="">Off</option>
            <option value="kokoro">Kokoro — runs locally on this server, open weights</option>
            <option value="openai">OpenAI — API key, gpt-4o-mini-tts voices</option>
            <option value="elevenlabs">ElevenLabs — API key</option>
          </select>
          <p class="muted small hint">
            Lets readers generate an audiobook-style narration on any paper
            page. Kokoro needs the tts extra on the server —
            <span class="mono">uv tool install --force "researchshelf[tts]"</span>
            (or <span class="mono">pip install "researchshelf[tts]"</span> in the
            server's environment) plus the <span class="mono">espeak-ng</span>
            system package — natural voices, nothing leaves your machine. The
            API providers send paper text to the provider and bill per
            character.
          </p>
        </div>
        <div v-if="serverSettings.tts_provider" class="key-grid">
          <div class="key-row">
            <input
              v-model="serverSettings.tts_voice" class="mono"
              :placeholder="`Voice (default: ${TTS_DEFAULT_VOICES[serverSettings.tts_provider] || ''})`"
              aria-label="TTS voice"
            />
          </div>
          <div v-if="serverSettings.tts_provider === 'openai'" class="key-row">
            <input v-model="serverSettings.openai_api_key" class="mono" placeholder="OpenAI API key" aria-label="OpenAI API key" />
            <a class="small key-link" href="https://platform.openai.com/api-keys" target="_blank" rel="noopener">Get a key ↗</a>
          </div>
          <div v-if="serverSettings.tts_provider === 'elevenlabs'" class="key-row">
            <input v-model="serverSettings.elevenlabs_api_key" class="mono" placeholder="ElevenLabs API key" aria-label="ElevenLabs API key" />
            <a class="small key-link" href="https://elevenlabs.io/app/settings/api-keys" target="_blank" rel="noopener">Get a key ↗</a>
          </div>
        </div>
        <div>
          <label for="srv-llm">Writing assistant — related-work drafts</label>
          <select id="srv-llm" v-model="serverSettings.llm_provider">
            <option value="">Off</option>
            <option value="ollama">Ollama — a model running on this server (recommended)</option>
            <option value="openai_compatible">OpenAI-compatible endpoint — llama.cpp, vLLM, LM Studio, or a hosted API</option>
          </select>
          <p class="muted small hint">
            Lets writers draft a related-work passage in the manuscript editor,
            grounded in papers they pick: the model sees those papers'
            metadata and abstracts plus the writer's own notes and highlights,
            and any citation it makes to a paper outside that set is removed.
            Recommended: run
            <a href="https://ollama.com" target="_blank" rel="noopener">Ollama</a>
            on this server (<span class="mono">ollama pull llama3.1:8b</span>)
            so unpublished work never leaves your hardware.
          </p>
        </div>
        <div v-if="serverSettings.llm_provider" class="key-grid">
          <div class="key-row">
            <input
              v-model="serverSettings.llm_base_url" class="mono"
              :placeholder="serverSettings.llm_provider === 'ollama' ? 'Base URL (default: http://localhost:11434)' : 'Base URL, e.g. http://localhost:8080/v1'"
              aria-label="Writing assistant base URL"
            />
          </div>
          <div class="key-row">
            <input
              v-model="serverSettings.llm_model" class="mono"
              placeholder="Model, e.g. llama3.1:8b" aria-label="Writing assistant model"
            />
            <input
              v-model="serverSettings.llm_max_tokens" class="mono llm-tokens" inputmode="numeric"
              placeholder="1200" aria-label="Longest draft, in tokens" title="Longest draft, in tokens"
            />
          </div>
          <div v-if="serverSettings.llm_provider === 'openai_compatible'" class="key-row">
            <input
              v-model="serverSettings.llm_api_key" class="mono"
              placeholder="API key (optional for local servers)" aria-label="Writing assistant API key"
            />
          </div>
          <p v-if="llmRemoteHost" class="small llm-disclosure" role="note">
            <strong>{{ llmRemoteHost }}</strong> is not on this server or its
            network. Every draft sends the selected papers' titles, authors,
            abstracts, and the writer's own notes and highlights to that
            service. Writers are told this before they draft.
          </p>
          <p v-else class="muted small">
            This endpoint is on this server or its private network — drafting
            context stays on hardware you control.
          </p>
        </div>
        <p v-if="serverError" class="error-text small">{{ serverError }}</p>
        <button class="btn btn-primary server-save">
          {{ serverSaved ? 'Saved ✓' : 'Save server settings' }}
        </button>
      </form>

      <div v-if="serverInfo" class="server-info">
        <div class="info-grid">
          <span class="muted small">Data directory</span><code class="mono small">{{ serverInfo.data_dir }}</code>
          <span class="muted small">Database</span><span class="small">{{ formatSize(serverInfo.database_bytes) }}</span>
          <span class="muted small">Contents</span>
          <span class="small">{{ serverInfo.libraries }} libraries · {{ serverInfo.papers }} papers ·
            {{ serverInfo.annotations }} highlights · {{ serverInfo.users }} users</span>
          <span class="muted small">Runtime</span><span class="small">{{ serverInfo.platform }}</span>
        </div>
      </div>
    </section>

    <section v-if="currentUser?.is_admin" class="card block">
      <h2 class="block-title">Recent jobs</h2>
      <ul v-if="jobs.length" class="row-list">
        <li v-for="j in jobs" :key="j.id">
          <span class="job-cell">
            <span class="small">{{ jobLine(j) }}</span>
            <span v-if="j.error" class="error-text small">{{ j.error }}</span>
          </span>
          <span class="badge" :class="{ read: j.status === 'done', reading: j.status === 'running' }">
            {{ j.status }}
          </span>
        </li>
      </ul>
      <p v-else class="muted small">
        No scans or imports since the server started. Jobs appear here as they run.
      </p>
    </section>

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
      <label>Connect Claude (MCP — search, project briefs, suggestions, notes as native tools)</label>
      <div class="token-row">
        <code class="mono snippet-code">{{ mcpCommand }}</code>
        <button class="btn" @click="copy(mcpCommand, 'mcp')">
          {{ copied === 'mcp' ? 'Copied ✓' : 'Copy' }}
        </button>
      </div>
      <p class="muted small hint">
        Needs the mcp extra on the machine where Claude runs —
        <span class="mono">uv tool install "researchshelf[mcp]"</span> or
        <span class="mono">pip install "researchshelf[mcp]"</span>; works with
        any MCP-capable tool, not just Claude.
      </p>
      <label>Capture from the browser (Zotero connector relay, run where your browser is)</label>
      <div class="token-row">
        <code class="mono snippet-code">{{ connectorCommand }}</code>
        <button class="btn" @click="copy(connectorCommand, 'conn')">
          {{ copied === 'conn' ? 'Copied ✓' : 'Copy' }}
        </button>
      </div>
      <p class="muted small hint">
        The API key goes in this command (<span class="mono">--token</span>) —
        there is nothing to enter in the
        <a href="https://www.zotero.org/download/connectors" target="_blank" rel="noopener">Zotero extension</a>
        itself; it finds the relay on your machine automatically. Quit the
        Zotero desktop app first (both use port 23119), set
        <span class="mono">--library</span> to the target library's id, then
        click the Zotero button on any paper page.
      </p>
      <label>Give an LLM a project's context without MCP (plain REST)</label>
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

.pref-row { display: flex; align-items: center; gap: 16px; margin-bottom: 12px; flex-wrap: wrap; }
.pref-row > label { min-width: 120px; margin: 0; }
.chips { display: flex; gap: 8px; flex-wrap: wrap; }

.swatches { display: flex; gap: 10px; }
.swatch {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  border: 2px solid var(--surface);
  box-shadow: 0 0 0 1px var(--border-strong);
}
.swatch.active { box-shadow: 0 0 0 2px var(--accent); transform: scale(1.12); }
.swatch-indigo { background: #3b5bdb; }
.swatch-teal { background: #0f766e; }
.swatch-crimson { background: #be123c; }
.swatch-forest { background: #15803d; }
.swatch-violet { background: #7c3aed; }

.setup-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }
.setup-intro { margin-bottom: 14px; line-height: 1.55; }
.setup-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 12px; }
.setup-item { display: flex; gap: 11px; align-items: flex-start; }
.setup-mark {
  flex: none;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 12px;
  background: var(--surface-2);
  color: var(--text-2);
  margin-top: 1px;
}
.setup-mark.ready { background: var(--accent-soft); color: var(--accent-text); }
.setup-body { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.setup-title { font-weight: 550; display: flex; align-items: center; gap: 8px; }
.setup-state {
  font-size: 10.5px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  font-weight: 600;
  color: var(--text-2);
  background: var(--surface-2);
  border-radius: 999px;
  padding: 1px 7px;
}
.setup-state.ready { color: var(--accent-text); background: var(--accent-soft); }
.setup-action { color: var(--text-2); margin-top: 2px; }

.server-form { display: flex; flex-direction: column; gap: 12px; margin-bottom: 16px; }
.key-grid { display: flex; flex-direction: column; gap: 8px; }
.key-row { display: flex; align-items: center; gap: 10px; }
.key-link { flex: none; white-space: nowrap; }
.toggle-row {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  font-size: 13.5px;
  font-weight: 450;
  color: var(--text);
}
.toggle-row input { width: auto; margin-top: 2px; }
.server-save { align-self: flex-start; }
.hint { margin-top: 4px; }
.llm-tokens { width: 92px; flex: none; }
.llm-disclosure {
  padding: 9px 12px;
  border-radius: var(--radius-sm);
  background: var(--reading-soft);
  color: var(--reading);
}

.server-info { border-top: 1px solid var(--border); padding-top: 14px; }
.info-grid {
  display: grid;
  grid-template-columns: 130px 1fr;
  gap: 6px 12px;
  align-items: baseline;
}
.info-grid code { overflow-wrap: anywhere; }

.job-cell { display: flex; flex-direction: column; min-width: 0; }
</style>

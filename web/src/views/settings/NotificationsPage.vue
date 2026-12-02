<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, pollJob, reportError } from '../../api.js'
import { prefs, savePrefs } from '../../prefs.js'
import ToggleSwitch from './ToggleSwitch.vue'
import CalendarFeed from './CalendarFeed.vue'

const props = defineProps({ isAdmin: Boolean })

const overview = ref(null)
const error = ref('')
const message = ref('')
const testing = ref({})
const adding = ref(false)
const draft = ref({ kind: 'ntfy', target: '', secret: '', cadence: 'instant' })

const CADENCES = [
  { value: 'instant', label: 'Right away' },
  { value: 'daily', label: 'Daily digest' },
  { value: 'weekly', label: 'Weekly digest' },
]
const KIND_LABEL = { email: 'Email', ntfy: 'ntfy', webhook: 'Webhook', browser: 'Browser' }

const muted = computed(() => new Set(prefs.value.muted_notifications || []))
const hasEmail = computed(() => overview.value?.channels.some((c) => c.kind === 'email'))
const addableKinds = computed(() => {
  const kinds = []
  if (overview.value?.email_available && !hasEmail.value) kinds.push('email')
  if (overview.value?.push_allowed) kinds.push('ntfy', 'webhook')
  return kinds
})

onMounted(load)

async function load() {
  try {
    overview.value = await api('/api/me/notification-channels')
    if (!addableKinds.value.includes(draft.value.kind)) draft.value.kind = addableKinds.value[0] || 'ntfy'
  } catch (e) {
    reportError(e, "Couldn't load your notification settings")
  }
}

async function setMuted(kind, on) {
  const next = new Set(muted.value)
  if (on) next.delete(kind)
  else next.add(kind)
  try {
    await savePrefs({ muted_notifications: [...next] })
  } catch (e) {
    error.value = e.message
  }
}

const pushSupported = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window
const browserBusy = ref(false)
const isIos = /iPhone|iPad/.test(navigator.userAgent)
const browserNote = ref('')

function keyBytes(base64url) {
  const raw = atob(base64url.replace(/-/g, '+').replace(/_/g, '/'))
  return Uint8Array.from(raw, (c) => c.charCodeAt(0))
}

async function enableBrowser() {
  browserBusy.value = true
  browserNote.value = ''
  error.value = ''
  try {
    const permission = await Notification.requestPermission()
    if (permission !== 'granted') {
      browserNote.value = 'Your browser blocked notifications for this site. Allow them in its site settings, then try again.'
      return
    }
    const registration = await navigator.serviceWorker.ready
    let subscription = await registration.pushManager.getSubscription()
    if (!subscription) {
      subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true, applicationServerKey: keyBytes(overview.value.browser_key),
      })
    }
    const json = subscription.toJSON()
    const channel = await api('/api/me/notification-channels', {
      method: 'POST',
      body: { kind: 'browser', target: json.endpoint, p256dh: json.keys.p256dh, auth: json.keys.auth },
    })
    overview.value.channels = [...overview.value.channels.filter((c) => c.id !== channel.id), channel]
    message.value = 'Notifications are on in this browser. Send a test to check.'
  } catch (e) {
    error.value = `This browser couldn't turn on notifications (${e.message || 'no push service'}). Try again, or use another browser.`
  } finally {
    browserBusy.value = false
  }
}

function describe(channel) {
  if (channel.kind === 'email') return overview.value.email_address
  if (channel.kind === 'browser') return channel.label || 'A browser'

  return channel.target
}

function when(value) {
  if (!value) return 'never'
  return new Date(value.endsWith('Z') || value.includes('+') ? value : `${value}Z`).toLocaleString()
}

async function addChannel() {
  error.value = ''
  message.value = ''
  adding.value = true
  try {
    const body = { kind: draft.value.kind, cadence: draft.value.cadence }
    if (draft.value.kind !== 'email') body.target = draft.value.target.trim()
    if (draft.value.kind === 'ntfy' && draft.value.secret.trim()) body.secret = draft.value.secret.trim()
    const channel = await api('/api/me/notification-channels', { method: 'POST', body })
    overview.value.channels.push(channel)
    draft.value = { kind: addableKinds.value[0] || 'ntfy', target: '', secret: '', cadence: 'instant' }
    message.value = `${KIND_LABEL[channel.kind]} channel added. Send a test to check it works.`
  } catch (e) {
    error.value = e.message
  } finally {
    adding.value = false
  }
}

async function patch(channel, body) {
  error.value = ''
  try {
    Object.assign(channel, await api(`/api/me/notification-channels/${channel.id}`, { method: 'PATCH', body }))
  } catch (e) {
    error.value = e.message
  }
}

async function remove(channel) {
  if (!window.confirm(`Stop sending notifications to ${describe(channel)}?`)) return
  try {
    await api(`/api/me/notification-channels/${channel.id}`, { method: 'DELETE' })
    overview.value.channels = overview.value.channels.filter((c) => c.id !== channel.id)
  } catch (e) {
    error.value = e.message
  }
}

async function test(channel) {
  error.value = ''
  message.value = ''
  testing.value = { ...testing.value, [channel.id]: true }
  try {
    const job = await api(`/api/me/notification-channels/${channel.id}/test`, { method: 'POST' })
    const report = await pollJob(job, 1000)
    channel.last_error = report.error
    if (report.ok) message.value = `Test sent to ${describe(channel)}.`
  } catch (e) {
    error.value = e.message
  } finally {
    testing.value = { ...testing.value, [channel.id]: false }
  }
}
</script>

<template>
  <section class="card block">
    <h2 class="block-title">What you hear about</h2>
    <p class="muted small intro">
      Notifications appear under the bell at the top of every page. Switch off
      anything you don't want, in the app or anywhere else.
    </p>
    <p v-if="!overview" class="muted small">Loading…</p>
    <div v-else>
      <div v-for="k in overview.kinds" :key="k.id" class="kind-row">
        <span :id="`nk-${k.id}`">{{ k.label }}</span>
        <ToggleSwitch
          :model-value="!muted.has(k.id)" :labelledby="`nk-${k.id}`"
          @update:model-value="setMuted(k.id, $event)"
        />
      </div>
    </div>
  </section>

  <section v-if="overview" class="card block">
    <h2 class="block-title">Delivery</h2>
    <p class="muted small intro">
      Also send notifications outside the app — right away, or as a daily or
      weekly digest of whatever you haven't already read.
      <template v-if="!overview.links_included">
        Messages won't include links until an admin sets the server address.
      </template>
    </p>
    <p v-if="message" class="success small" role="status">{{ message }}</p>
    <p v-if="error" class="error-text small" role="alert">{{ error }}</p>

    <ul v-if="overview.channels.length" class="row-list channel-list">
      <li v-for="c in overview.channels" :key="c.id" class="channel-row">
        <div class="channel-main">
          <span class="channel-head">
            <strong>{{ KIND_LABEL[c.kind] }}</strong>
            <span class="muted small channel-target" :title="describe(c)">{{ describe(c) }}</span>
          </span>
          <span class="muted small">
            Last sent {{ when(c.last_sent_at) }}<template v-if="c.has_secret"> · access token saved</template>
          </span>
          <span v-if="c.last_error" class="error-text small">Last attempt failed: {{ c.last_error }}</span>
        </div>
        <div class="channel-actions">
          <label class="visually-hidden" :for="`cad-${c.id}`">How often</label>
          <select :id="`cad-${c.id}`" :value="c.cadence" @change="patch(c, { cadence: $event.target.value })">
            <option v-for="o in CADENCES" :key="o.value" :value="o.value">{{ o.label }}</option>
          </select>
          <ToggleSwitch :model-value="c.enabled" :label="`Send to ${KIND_LABEL[c.kind]}`"
            @update:model-value="patch(c, { enabled: $event })" />
          <button type="button" class="btn small-btn" :disabled="testing[c.id]" @click="test(c)">
            {{ testing[c.id] ? 'Sending…' : 'Test' }}
          </button>
          <button type="button" class="btn btn-danger small-btn" @click="remove(c)">Remove</button>
        </div>
      </li>
    </ul>
    <p v-else class="muted small">Only in the app for now.</p>

    <div v-if="overview.browser_allowed" class="browser-row">
      <div>
        <strong>This browser</strong>
        <p class="muted small">
          System notifications from your browser, even with ResearchShelf closed.
          They travel encrypted through your browser maker's push service.
        </p>
        <p v-if="!pushSupported" class="muted small">
          This browser can't receive push notifications<template v-if="isIos"> — on iPhone and iPad, add ResearchShelf to your Home Screen first</template>.
        </p>
        <p v-if="browserNote" class="error-text small">{{ browserNote }}</p>
      </div>
      <button v-if="pushSupported" type="button" class="btn" :disabled="browserBusy" @click="enableBrowser">
        {{ browserBusy ? 'Turning on…' : '🔔 Notify me in this browser' }}
      </button>
    </div>

    <form v-if="addableKinds.length" class="add-form" @submit.prevent="addChannel()">
      <div class="add-row">
        <label class="visually-hidden" for="nc-kind">Channel type</label>
        <select id="nc-kind" v-model="draft.kind">
          <option v-for="k in addableKinds" :key="k" :value="k">{{ KIND_LABEL[k] }}</option>
        </select>
        <template v-if="draft.kind !== 'email'">
          <label class="visually-hidden" for="nc-target">{{ draft.kind === 'ntfy' ? 'Topic URL' : 'Webhook URL' }}</label>
          <input id="nc-target" v-model="draft.target" type="url" required
            :placeholder="draft.kind === 'ntfy' ? 'https://ntfy.sh/your-secret-topic' : 'https://hooks.slack.com/services/…'" />
        </template>
        <span v-else class="muted small email-note">to {{ overview.email_address }}</span>
        <label class="visually-hidden" for="nc-cadence">How often</label>
        <select id="nc-cadence" v-model="draft.cadence">
          <option v-for="o in CADENCES" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
        <button class="btn btn-primary" :disabled="adding">Add</button>
      </div>
      <div v-if="draft.kind === 'ntfy'" class="add-row">
        <label class="visually-hidden" for="nc-secret">Access token</label>
        <input id="nc-secret" v-model="draft.secret" type="password" autocomplete="off"
          placeholder="Access token (only for a protected topic)" />
      </div>
      <p class="muted small help">
        <template v-if="draft.kind === 'ntfy'">
          Install the ntfy app, subscribe to a hard-to-guess topic, and paste its
          URL. Works with ntfy.sh or your own ntfy server.
        </template>
        <template v-else-if="draft.kind === 'webhook'">
          A JSON POST with <code>text</code> (Slack, Mattermost, Matrix hookshot),
          <code>content</code> (Discord) and a structured <code>items</code> list
          for Home Assistant, n8n and the like.
        </template>
        <template v-else>Email always goes to your account address.</template>
      </p>
    </form>
    <p v-if="!overview.email_available" class="muted small help">
      Email isn't available: {{ props.isAdmin ? 'set up a mail server' : 'an admin needs to set up a mail server' }}
      in <router-link v-if="props.isAdmin" to="/settings/delivery">Server › Notification delivery</router-link><template v-else>server settings</template>.
    </p>
    <p v-if="!overview.push_allowed" class="muted small help">
      ntfy and webhook channels aren't enabled for your account{{ props.isAdmin ? '' : ' — ask an admin' }}.
    </p>
  </section>
  <CalendarFeed />
</template>

<style scoped>
.kind-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 10px 0;
  border-top: 1px solid var(--border);
  font-size: 14px;
}
.channel-row { align-items: flex-start !important; padding-top: 10px; border-top: 1px solid var(--border); flex-wrap: wrap; }
.channel-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1 1 220px; }
.channel-head { display: flex; align-items: baseline; gap: 8px; min-width: 0; }
.channel-target { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.channel-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.add-form { display: flex; flex-direction: column; gap: 8px; }
.add-row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.add-row input { flex: 1; min-width: 200px; }
.add-row select, .channel-actions select { width: auto; flex: none; }
.email-note { flex: 1; }
.browser-row { display: flex; gap: 12px; align-items: center; justify-content: space-between; flex-wrap: wrap; border-top: 1px solid var(--border); padding: 12px 0; margin-top: 6px; }
.browser-row p { margin: 2px 0 0; }
</style>

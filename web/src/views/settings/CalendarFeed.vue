<script setup>
import { onMounted, ref } from 'vue'
import { api, reportError } from '../../api.js'
import { shortDateTime } from '../../utcdate.js'

const state = ref(null)
const url = ref('')
const copied = ref(false)

onMounted(load)

async function load() {
  state.value = await api('/api/me/calendar').catch(() => null)
}

async function create() {
  if (state.value?.active && !window.confirm('Make a new address? The old one stops working in every calendar that uses it.')) return
  try {
    url.value = (await api('/api/me/calendar', { method: 'POST' })).url
    copied.value = false
    await load()
  } catch (e) {
    reportError(e, "Couldn't make a calendar address")
  }
}

async function stop() {
  if (!window.confirm('Turn the calendar feed off? Calendars subscribed to it stop updating.')) return
  await api('/api/me/calendar', { method: 'DELETE' }).catch((e) => reportError(e, "Couldn't turn it off"))
  url.value = ''
  await load()
}

async function copy() {
  await navigator.clipboard?.writeText(url.value)
  copied.value = true
}
</script>

<template>
  <section v-if="state" class="card block">
    <h2 class="block-title">Calendar feed</h2>
    <p class="muted small intro">
      Milestones, reading-group sessions, grant deadlines and tasks assigned to you, in Google
      Calendar, Outlook or Apple Calendar. Subscribe by address; it keeps itself up to date.
    </p>
    <div v-if="url" class="new-url">
      <p class="small"><strong>Your private address</strong> — shown once. Anyone with it can see these dates.</p>
      <div class="row">
        <input :value="url" readonly aria-label="Calendar address" @focus="$event.target.select()" />
        <button type="button" class="btn" @click="copy">{{ copied ? 'Copied' : 'Copy' }}</button>
      </div>
      <p class="muted small">In your calendar app choose “Add calendar → From URL” (Google) or
        “Subscribe to calendar” (Outlook, Apple) and paste it.</p>
    </div>
    <p v-else-if="state.active" class="small">
      On since {{ shortDateTime(state.created_at) }}<template v-if="state.last_fetched_at">;
        last read by a calendar {{ shortDateTime(state.last_fetched_at) }}</template>.
    </p>
    <div class="row">
      <button type="button" class="btn" :class="{ 'btn-primary': !state.active }" @click="create">
        {{ state.active ? 'New address' : 'Get a calendar address' }}
      </button>
      <button v-if="state.active" type="button" class="btn btn-ghost" @click="stop">Turn off</button>
    </div>
  </section>
</template>

<style scoped>
.row { display: flex; gap: 8px; align-items: center; margin-top: 8px; flex-wrap: wrap; }
.row input { flex: 1; min-width: 0; font-family: var(--mono, monospace); font-size: 13px; }
.new-url { background: var(--surface-2); border-radius: var(--radius-sm); padding: 10px 12px; margin-bottom: 8px; }
.new-url p { margin: 4px 0; }
</style>

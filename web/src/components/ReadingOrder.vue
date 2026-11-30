<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, reportError } from '../api.js'

const props = defineProps({
  projectId: { type: [String, Number], required: true },
})
const emit = defineEmits(['changed'])

const TOP = 5
const order = ref(null)
const loading = ref(false)
const expanded = ref(false)
const marking = ref(null)

const queue = computed(() => order.value?.queue || [])
const shown = computed(() => (expanded.value ? queue.value : queue.value.slice(0, TOP)))
const hasAnything = computed(() => order.value && order.value.paper_count > 0)

onMounted(load)

let request = 0

async function load() {
  const current = ++request
  loading.value = true
  try {
    const result = await api(`/api/projects/${props.projectId}/reading-order`)
    if (current === request) order.value = result
  } catch (e) {
    if (current === request) reportError(e, "Couldn't work out a reading order")
  } finally {
    if (current === request) loading.value = false
  }
}

function link(item) {
  if (!item.openable) return null
  return item.has_file ? `/papers/${item.id}/read` : `/papers/${item.id}`
}

function byline(item) {
  const authors = item.authors || []
  const who = authors.length > 2 ? `${authors[0]} et al.` : authors.join(', ')
  return [who, item.year].filter(Boolean).join(' · ')
}

async function markRead(item) {
  marking.value = item.id
  try {
    await api(`/api/papers/${item.id}/reading-state`, {
      method: 'PUT',
      body: { status: 'read', page: item.reading_page || 0 },
    })
    await load()
    emit('changed')
  } catch (e) {
    reportError(e, "Couldn't mark the paper read")
  } finally {
    marking.value = null
  }
}
</script>

<template>
  <section v-if="hasAnything" class="card reading-order" aria-labelledby="ro-title">
    <header class="ro-head">
      <h3 id="ro-title" class="ro-title">Where to start</h3>
      <span v-if="order.basis === 'citations'" class="muted small">
        From {{ order.link_count }} citation {{ order.link_count === 1 ? 'link' : 'links' }}
        between these papers
      </span>
    </header>
    <p v-if="order.note" class="ro-note small">
      {{ order.note }}
      <template v-if="order.suggest_fetch"> Use “Fetch citations” on the ⌬ Graph tab.</template>
    </p>

    <div v-if="order.continue_reading.length" class="ro-group">
      <h4 class="ro-sub">Continue</h4>
      <ul class="ro-list">
        <li v-for="item in order.continue_reading" :key="item.id" class="ro-row">
          <span class="ro-mark reading" aria-hidden="true">▸</span>
          <span class="ro-body">
            <router-link v-if="link(item)" :to="link(item)" class="ro-name display">{{ item.title }}</router-link>
            <span v-else class="ro-name display">{{ item.title }}</span>
            <span class="ro-reason small">{{ item.reason }}</span>
          </span>
          <router-link v-if="link(item)" :to="link(item)" class="btn ro-action">Resume</router-link>
        </li>
      </ul>
    </div>

    <div v-if="queue.length" class="ro-group">
      <h4 v-if="order.continue_reading.length" class="ro-sub">Up next</h4>
      <ol class="ro-list">
        <li v-for="(item, i) in shown" :key="item.id" class="ro-row">
          <span class="ro-mark" aria-hidden="true">{{ i + 1 }}</span>
          <span class="ro-body">
            <router-link v-if="link(item)" :to="link(item)" class="ro-name display">{{ item.title }}</router-link>
            <span v-else class="ro-name display">{{ item.title }}</span>
            <span v-if="byline(item)" class="muted small">{{ byline(item) }}</span>
            <span class="ro-reason small">
              <span v-if="item.retracted" class="badge retracted">⚠ Retracted</span>
              {{ item.reason }}
            </span>
          </span>
          <span class="ro-actions">
            <template v-if="item.openable">
              <router-link :to="link(item)" class="btn ro-action">{{ item.has_file ? 'Read' : 'Open' }}</router-link>
              <button
                class="btn btn-ghost ro-action" :disabled="marking === item.id"
                :aria-label="`Mark ${item.title} read`" @click="markRead(item)"
              >✓ Mark read</button>
            </template>
            <span
              v-else class="badge"
              title="In a library you're not a member of — ask its owner for access to open it"
            >No access</span>
          </span>
        </li>
      </ol>
      <button v-if="queue.length > TOP" class="btn btn-ghost ro-more" @click="expanded = !expanded">
        {{ expanded ? 'Show fewer' : `Show all ${queue.length}` }}
      </button>
    </div>
    <p v-else class="muted small ro-done">You've read or started everything in this project.</p>

    <details v-if="order.read.length" class="ro-read">
      <summary class="small">Already read <span class="badge read">{{ order.read.length }}</span></summary>
      <ul class="ro-list">
        <li v-for="item in order.read" :key="item.id" class="ro-row">
          <span class="ro-mark read" aria-hidden="true">✓</span>
          <span class="ro-body">
            <router-link v-if="item.openable" :to="`/papers/${item.id}`" class="ro-name display">{{ item.title }}</router-link>
            <span v-else class="ro-name display">{{ item.title }}</span>
            <span class="ro-reason small">{{ item.reason }}</span>
          </span>
        </li>
      </ul>
    </details>
  </section>
  <p v-else-if="loading && !order" class="muted small ro-loading">Working out where to start…</p>
</template>

<style scoped>
.reading-order { padding: 16px; margin-bottom: 16px; display: flex; flex-direction: column; gap: 12px; }
.ro-head { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 6px 12px; }
.ro-title, .ro-sub {
  font-size: 13px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-2);
}
.ro-sub { font-size: 11px; color: var(--text-3); margin-bottom: 6px; }
.ro-note {
  color: var(--text-2);
  background: var(--surface-2);
  border-radius: var(--radius-sm);
  padding: 8px 12px;
  line-height: 1.55;
}
.ro-list { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; }
.ro-row {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 10px 0;
  border-top: 1px solid var(--border);
}
.ro-list .ro-row:first-child { border-top: none; }
.ro-mark {
  flex: none;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 12px;
  font-weight: 600;
  background: var(--accent-soft);
  color: var(--accent-text);
}
.ro-mark.reading { background: var(--reading-soft); color: var(--reading); }
.ro-mark.read { background: var(--read-soft); color: var(--read); }
.ro-body { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1; }
.ro-name { font-size: 15px; color: var(--text); overflow-wrap: anywhere; }
a.ro-name:hover { color: var(--accent-text); }
.ro-reason { color: var(--text-2); }
.retracted { background: var(--danger-soft); color: var(--danger); margin-right: 4px; }
.ro-actions { display: flex; gap: 6px; flex: none; align-items: center; }
.ro-action { padding: 5px 10px; font-size: 13px; }
a.ro-action:hover { text-decoration: none; }
.ro-more { align-self: flex-start; margin-top: 4px; font-size: 13px; }
.ro-done { padding: 4px 0; }
.ro-read summary {
  cursor: pointer;
  color: var(--text-2);
  display: flex;
  align-items: center;
  gap: 6px;
  list-style: none;
}
.ro-read summary::-webkit-details-marker { display: none; }
.ro-read summary::before { content: '▸'; transition: transform 0.15s; }
.ro-read[open] summary::before { transform: rotate(90deg); }
.ro-read[open] summary { margin-bottom: 6px; }
.ro-loading { margin-bottom: 14px; }
@media (max-width: 560px) {
  .ro-row { flex-wrap: wrap; }
  .ro-actions { width: 100%; padding-left: 38px; }
}
</style>

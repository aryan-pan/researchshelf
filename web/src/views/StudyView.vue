<script setup>
// Review due flashcards one at a time: think, reveal, grade.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, downloadText, reportError } from '../api.js'

const route = useRoute()
const queue = ref([])
const index = ref(0)
const revealed = ref(false)
const stats = ref(null)
const loading = ref(true)
const done = ref(0)

const paperFilter = computed(() => (route.query.paper ? Number(route.query.paper) : null))
const card = computed(() => queue.value[index.value] || null)

async function load() {
  loading.value = true
  try {
    const due = await api('/api/me/flashcards?due=true&limit=500')
    queue.value = paperFilter.value ? due.filter((c) => c.paper_id === paperFilter.value) : due
    index.value = 0
    revealed.value = false
    stats.value = await api('/api/me/flashcards/stats')
  } catch (e) {
    reportError(e, "Couldn't load your cards")
  } finally {
    loading.value = false
  }
}
onMounted(load)

async function grade(value) {
  const current = card.value
  if (!current) return
  try {
    const updated = await api(`/api/me/flashcards/${current.id}/review`, { method: 'POST', body: { grade: value } })
    done.value++
    if (value === 'again') queue.value.push(updated)
    index.value++
    revealed.value = false
  } catch (e) {
    reportError(e, "Couldn't save that answer")
  }
}

function onKey(event) {
  if (!card.value || event.target instanceof HTMLTextAreaElement || event.target instanceof HTMLInputElement) return
  if (!revealed.value && (event.key === ' ' || event.key === 'Enter')) {
    event.preventDefault()
    revealed.value = true
  } else if (revealed.value && ['1', '2', '3', '4'].includes(event.key)) {
    grade(['again', 'hard', 'good', 'easy'][Number(event.key) - 1])
  }
}
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))

const remaining = computed(() => Math.max(0, queue.value.length - index.value))
</script>

<template>
  <div class="page study">
    <header class="study-head">
      <h1 class="display">Study</h1>
      <span class="muted small" v-if="stats">
        {{ stats.total }} cards · {{ stats.learned }} learned · {{ stats.reviewed_today }} reviewed today
      </span>
      <button v-if="stats?.total" class="btn btn-ghost" @click="downloadText('/api/me/flashcards/export.tsv', 'flashcards.tsv')">
        ⤓ Export for Anki
      </button>
    </header>
    <p v-if="paperFilter" class="small">
      Cards from one paper · <router-link to="/study">study all due cards</router-link>
    </p>

    <p v-if="loading" class="muted">Loading…</p>
    <div v-else-if="!card" class="card empty-state">
      <p class="display done-title">{{ done ? 'All done for now.' : 'Nothing due.' }}</p>
      <p class="muted">
        <template v-if="done">You reviewed {{ done }} card{{ done === 1 ? '' : 's' }}. Cards come back when they're due.</template>
        <template v-else>Make cards on a paper's page — from your highlights, by hand, or written by the assistant.</template>
      </p>
    </div>
    <div v-else class="card flash">
      <p class="muted small">
        {{ remaining }} left<template v-if="card.paper_title"> · <router-link :to="`/papers/${card.paper_id}`">{{ card.paper_title }}</router-link></template>
      </p>
      <p class="front">{{ card.front }}</p>
      <template v-if="revealed">
        <hr />
        <p class="back">{{ card.back }}</p>
        <div class="grades">
          <button class="btn grade again" @click="grade('again')">Again <kbd>1</kbd></button>
          <button class="btn grade" @click="grade('hard')">Hard <kbd>2</kbd></button>
          <button class="btn btn-primary grade" @click="grade('good')">Good <kbd>3</kbd></button>
          <button class="btn grade" @click="grade('easy')">Easy <kbd>4</kbd></button>
        </div>
      </template>
      <button v-else class="btn btn-primary reveal" @click="revealed = true">Show answer <kbd>Space</kbd></button>
    </div>
  </div>
</template>

<style scoped>
.study { max-width: 720px; margin: 0 auto; }
.study-head { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; }
.study-head .btn { margin-left: auto; }
.empty-state { padding: 30px; text-align: center; }
.done-title { font-size: 22px; margin: 0 0 6px; }
.flash { padding: 22px 24px; display: flex; flex-direction: column; gap: 10px; }
.front { font-size: 19px; line-height: 1.5; margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.back { font-size: 16px; line-height: 1.6; margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
hr { border: 0; border-top: 1px solid var(--border); width: 100%; margin: 4px 0; }
.grades { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: 6px; }
.grade.again { color: var(--danger); }
.reveal { align-self: center; margin-top: 8px; }
kbd { font-size: 10px; opacity: 0.6; margin-left: 4px; border: 1px solid currentColor; border-radius: 3px; padding: 0 3px; }
@media (max-width: 520px) { .grades { grid-template-columns: repeat(2, 1fr); } kbd { display: none; } }
</style>

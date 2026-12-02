<script setup>
// My flashcards for this paper: from my highlights, written by the model,
// or by hand.
import { onMounted, onUnmounted, ref } from 'vue'
import { api, pollJob, reportError } from '../api.js'

const props = defineProps({ paperId: { type: Number, required: true }, llmReady: Boolean })
const cards = ref([])
const busy = ref('')
const note = ref('')
const adding = ref(false)
const front = ref('')
const back = ref('')
const open = ref(false)
let alive = true
onUnmounted(() => (alive = false))

async function load() {
  cards.value = await api(`/api/me/flashcards?paper_id=${props.paperId}`).catch(() => [])
}
onMounted(load)

async function fromHighlights() {
  busy.value = 'highlights'
  note.value = ''
  try {
    const before = cards.value.length
    cards.value = await api(`/api/papers/${props.paperId}/flashcards/from-highlights`, { method: 'POST' })
    const made = cards.value.length - before
    note.value = made ? `${made} card${made === 1 ? '' : 's'} from your highlights.` : 'No new highlights to turn into cards.'
  } catch (e) {
    reportError(e, "Couldn't make cards")
  } finally {
    busy.value = ''
  }
}

async function generate() {
  busy.value = 'generate'
  note.value = ''
  try {
    const job = await api(`/api/papers/${props.paperId}/flashcards/generate`, { method: 'POST', body: { count: 8 } })
    const report = await pollJob(job, 1500, () => alive)
    note.value = report.error || `${report.created} cards written.`
    await load()
  } catch (e) {
    if (alive) note.value = e.message
  } finally {
    busy.value = ''
  }
}

async function add() {
  if (!front.value.trim()) return
  try {
    const card = await api('/api/me/flashcards', {
      method: 'POST', body: { front: front.value, back: back.value, paper_id: props.paperId },
    })
    cards.value = [card, ...cards.value]
    front.value = ''
    back.value = ''
    adding.value = false
  } catch (e) {
    reportError(e, "Couldn't add the card")
  }
}

async function remove(card) {
  await api(`/api/me/flashcards/${card.id}`, { method: 'DELETE' })
  cards.value = cards.value.filter((c) => c.id !== card.id)
}

const due = () => cards.value.filter((c) => c.due <= new Date().toISOString().slice(0, 10)).length
</script>

<template>
  <section class="card block">
    <div class="block-head">
      <h2 class="block-title">Flashcards</h2>
      <span class="muted small">
        {{ cards.length }} card{{ cards.length === 1 ? '' : 's' }}<template v-if="due()"> · {{ due() }} due</template>
      </span>
    </div>
    <div class="fc-actions">
      <router-link v-if="due()" class="btn btn-primary" :to="`/study?paper=${paperId}`">Study {{ due() }}</router-link>
      <button class="btn" :disabled="!!busy" title="Fill-in-the-blank cards from your highlights" @click="fromHighlights">
        {{ busy === 'highlights' ? 'Making…' : '🖍 From my highlights' }}
      </button>
      <button v-if="llmReady" class="btn" :disabled="!!busy" @click="generate">
        {{ busy === 'generate' ? 'Writing…' : '✦ Write cards for me' }}
      </button>
      <button class="btn btn-ghost" @click="adding = !adding">+ Card</button>
      <button v-if="cards.length" class="btn btn-ghost" @click="open = !open">{{ open ? 'Hide' : 'Show' }} cards</button>
    </div>
    <p v-if="note" class="muted small">{{ note }}</p>
    <form v-if="adding" class="fc-form" @submit.prevent="add()">
      <textarea v-model="front" rows="2" placeholder="Question" aria-label="Card front"></textarea>
      <textarea v-model="back" rows="2" placeholder="Answer" aria-label="Card back"></textarea>
      <button class="btn btn-primary" :disabled="!front.trim()">Add card</button>
    </form>
    <ul v-if="open" class="fc-list">
      <li v-for="c in cards" :key="c.id">
        <div class="fc-text">
          <strong>{{ c.front }}</strong>
          <span class="muted small">{{ c.back }}</span>
        </div>
        <button class="btn btn-ghost btn-icon" aria-label="Delete card" @click="remove(c)">✕</button>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.block { padding: 18px; margin-bottom: 14px; }
.block-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
.block-title { font-size: 13.5px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-2); margin: 0; }
.fc-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.fc-form { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }
.fc-form .btn { align-self: flex-end; }
.fc-list { list-style: none; margin: 10px 0 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.fc-list li { display: flex; gap: 8px; justify-content: space-between; border-top: 1px solid var(--border); padding-top: 8px; }
.fc-text { display: flex; flex-direction: column; gap: 2px; white-space: pre-wrap; overflow-wrap: anywhere; min-width: 0; }
</style>

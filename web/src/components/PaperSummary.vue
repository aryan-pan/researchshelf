<script setup>
// A model-written summary of the paper, shared with everyone who can read it.
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, pollJob, reportError } from '../api.js'
import { renderMarkdown } from '../markdown.js'
import { shortDateTime } from '../utcdate.js'

const props = defineProps({ paperId: { type: Number, required: true }, canEdit: Boolean })
const status = ref(null)
const busy = ref(false)
const error = ref('')
let alive = true
onUnmounted(() => (alive = false))

async function load() {
  try {
    status.value = await api(`/api/papers/${props.paperId}/summary`)
  } catch {
    status.value = null
  }
}
onMounted(load)

async function generate() {
  busy.value = true
  error.value = ''
  try {
    const job = await api(`/api/papers/${props.paperId}/summary`, { method: 'POST' })
    const report = await pollJob(job, 1500, () => alive)
    if (!report.ok) error.value = report.error
    await load()
  } catch (e) {
    if (alive) error.value = e.message
  } finally {
    busy.value = false
  }
}

async function remove() {
  if (!window.confirm('Delete this summary for everyone?')) return
  try {
    await api(`/api/papers/${props.paperId}/summary`, { method: 'DELETE' })
    await load()
  } catch (e) {
    reportError(e, "Couldn't delete the summary")
  }
}

const html = computed(() => (status.value?.summary ? renderMarkdown(status.value.summary) : ''))
</script>

<template>
  <section v-if="status && (status.summary || status.ready)" class="card block">
    <div class="block-head">
      <h2 class="block-title">Summary</h2>
      <span class="head-actions">
        <button v-if="status.ready" class="btn btn-ghost" :disabled="busy" @click="generate">
          {{ busy ? 'Summarizing…' : status.summary ? '↻ Rewrite' : '✦ Summarize this paper' }}
        </button>
        <button v-if="status.summary && canEdit" class="btn btn-ghost btn-icon" aria-label="Delete summary"
          @click="remove">✕</button>
      </span>
    </div>
    <!-- renderMarkdown escapes its input. -->
    <div v-if="status.summary" class="summary" v-html="html"></div>
    <p v-else class="muted small">
      A short structured summary — contributions, methods, results, limitations — written
      from the paper's text by the writing assistant.
    </p>
    <p v-if="status.summary" class="muted small">
      Written by {{ status.model || 'the writing assistant' }}<template v-if="status.created_by_name">
      for {{ status.created_by_name }}</template> · {{ shortDateTime(status.created_at) }}. Check it against the paper.
    </p>
    <p v-if="status.remote && status.ready" class="muted small">
      Summarizing sends the paper's text to {{ status.endpoint_host }}.
    </p>
    <p v-if="error" class="error-text small">{{ error }}</p>
  </section>
</template>

<style scoped>
.block { padding: 18px; margin-bottom: 14px; }
.block-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
.block-title { font-size: 13.5px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-2); margin: 0; }
.head-actions { display: flex; gap: 4px; align-items: center; }
.summary { line-height: 1.6; }
.summary :deep(p) { margin: 0 0 0.6em; }
.summary :deep(ul) { margin: 0 0 0.6em; padding-left: 20px; }
</style>

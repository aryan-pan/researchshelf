<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { apiForm, pollJob } from '../api.js'

const props = defineProps({
  paperId: { type: Number, required: true },
  image: { type: Blob, required: true },
  target: { type: String, default: 'latex' }, // latex | csv
  x: { type: Number, default: 0 },
  y: { type: Number, default: 0 },
})
const emit = defineEmits(['close'])

const text = ref('')
const error = ref('')
const busy = ref(true)
const copied = ref(false)
let alive = true

const title = props.target === 'csv' ? 'Table as CSV' : 'Equation as LaTeX'

onMounted(async () => {
  const form = new FormData()
  form.append('file', props.image, 'area.png')
  form.append('target', props.target)
  try {
    const job = await apiForm(`/api/papers/${props.paperId}/transcribe`, form)
    const report = await pollJob(job, 1200, () => alive)
    if (!alive) return
    if (report?.ok) text.value = report.text
    else error.value = report?.error || 'Transcription failed.'
  } catch (e) {
    error.value = e.message || 'Transcription failed.'
  } finally {
    busy.value = false
  }
})
onUnmounted(() => {
  alive = false
})

async function copy() {
  await navigator.clipboard.writeText(text.value)
  copied.value = true
  setTimeout(() => (copied.value = false), 1500)
}

function download() {
  const blob = new Blob([text.value], { type: 'text/csv' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = 'table.csv'
  a.click()
  URL.revokeObjectURL(a.href)
}

function left() {
  const width = Math.min(440, document.documentElement.clientWidth - 16)
  return Math.max(8, Math.min(props.x - width / 2, document.documentElement.clientWidth - width - 8))
}
</script>

<template>
  <div class="transcribe card explain" role="dialog" :aria-label="title"
    :style="{ left: `${left()}px`, top: `${y}px` }">
    <div class="t-head">
      <strong>{{ title }}</strong>
      <button type="button" class="btn btn-ghost btn-icon" aria-label="Close" @click="emit('close')">✕</button>
    </div>
    <p v-if="busy" class="muted small">Reading the area…</p>
    <p v-else-if="error" class="small t-error">{{ error }}</p>
    <template v-else>
      <textarea v-model="text" class="t-out" rows="6" spellcheck="false" :aria-label="title"></textarea>
      <div class="t-actions">
        <span class="small muted">Check it against the paper — models can misread.</span>
        <span class="spacer"></span>
        <button v-if="target === 'csv'" type="button" class="btn btn-ghost small-btn" @click="download">↓ .csv</button>
        <button type="button" class="btn btn-primary small-btn" @click="copy">{{ copied ? 'Copied ✓' : 'Copy' }}</button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.transcribe {
  position: fixed; z-index: 60; width: min(440px, calc(100vw - 16px)); box-sizing: border-box;
  padding: 10px 12px; box-shadow: var(--shadow-lg);
}
.t-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; }
.t-out { width: 100%; box-sizing: border-box; font-family: var(--mono, ui-monospace, monospace); font-size: 12.5px; }
.t-actions { display: flex; align-items: center; gap: 6px; margin-top: 6px; flex-wrap: wrap; }
.spacer { flex: 1; }
.t-error { color: var(--danger, #c92a2a); }
</style>

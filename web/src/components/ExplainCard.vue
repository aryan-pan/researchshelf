<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, apiForm, pollJob } from '../api.js'
import { renderMarkdown } from '../markdown.js'

const props = defineProps({
  paperId: { type: [Number, String], required: true },
  quote: { type: String, default: '' },
  // A boxed area (a figure, a chart) to explain instead of a passage.
  image: { type: Blob, default: null },
  page: { type: Number, default: null },
  x: { type: Number, default: 0 },
  y: { type: Number, default: 0 },
})
const emit = defineEmits(['close'])

const MODES = [
  { id: 'explain', label: 'Explain' },
  { id: 'define', label: 'Define' },
  { id: 'simplify', label: 'Simplify' },
  { id: 'translate', label: 'Translate' },
].filter((m) => !props.image || ['explain', 'simplify'].includes(m.id))
const thumb = props.image ? URL.createObjectURL(props.image) : ''
const LANG_KEY = 'rs_explain_language'

function defaultLanguage() {
  try {
    const code = (navigator.language || 'en').split('-')[0]
    const name = new Intl.DisplayNames(['en'], { type: 'language' }).of(code)
    return name && name !== 'English' ? name : 'Spanish'
  } catch {
    return 'Spanish'
  }
}

const mode = ref('explain')
const language = ref(localStorage.getItem(LANG_KEY) || defaultLanguage())
const answers = ref({})
const busy = ref(false)
const error = ref('')
const source = ref('')
const copied = ref(false)
let alive = true
let run = 0

const current = computed(() => answers.value[key(mode.value)] || '')
const html = computed(() => (current.value ? renderMarkdown(current.value) : ''))
const style = computed(() => {
  // clientWidth is the visible width even when the page overflows sideways.
  const viewWidth = document.documentElement.clientWidth || window.innerWidth
  const width = Math.min(420, viewWidth - 24)
  const left = Math.min(Math.max(props.x - width / 2, 12), viewWidth - width - 12)
  const top = Math.min(props.y, window.innerHeight - 260)
  return { left: `${left}px`, top: `${Math.max(top, 56)}px`, width: `${width}px` }
})

function key(m) {
  return m === 'translate' ? `translate:${language.value}` : m
}

async function ask(m) {
  mode.value = m
  error.value = ''
  if (answers.value[key(m)]) return
  if (m === 'translate') localStorage.setItem(LANG_KEY, language.value)
  const mine = ++run
  busy.value = true
  try {
    const job = props.image ? await askAboutArea(m) : await api(`/api/papers/${props.paperId}/explain`, {
      method: 'POST',
      body: { text: props.quote, mode: m, page: props.page, language: language.value },
    })
    const report = await pollJob(job, 1000, () => alive && mine === run)
    if (!report.ok) throw new Error(report.error)
    answers.value = { ...answers.value, [key(m)]: report.answer }
    source.value = [report.provider, report.model].filter(Boolean).join(' · ')
  } catch (e) {
    if (alive && mine === run) error.value = e.message
  } finally {
    if (mine === run) busy.value = false
  }
}

function askAboutArea(m) {
  const form = new FormData()
  form.append('file', props.image, 'area.png')
  form.append('mode', m)
  if (props.page) form.append('page', String(props.page))
  return apiForm(`/api/papers/${props.paperId}/explain-area`, form)
}

async function copyAnswer() {
  await navigator.clipboard?.writeText(current.value)
  copied.value = true
  setTimeout(() => (copied.value = false), 1500)
}

function onKey(event) {
  if (event.key === 'Escape') emit('close')
}

onMounted(() => {
  window.addEventListener('keydown', onKey)
  ask('explain')
})
onBeforeUnmount(() => {
  alive = false
  window.removeEventListener('keydown', onKey)
  if (thumb) URL.revokeObjectURL(thumb)
})
</script>

<template>
  <div class="explain card" :style="style" role="dialog" :aria-label="image ? 'Explain the selected area' : 'Explain the selection'">
    <div class="explain-head">
      <div class="modes" role="tablist">
        <button
          v-for="m in MODES" :key="m.id" type="button" role="tab" class="mode"
          :class="{ active: mode === m.id }" :aria-selected="mode === m.id" @click="ask(m.id)"
        >{{ m.label }}</button>
      </div>
      <button type="button" class="btn btn-ghost btn-icon" aria-label="Close" @click="emit('close')">✕</button>
    </div>
    <form v-if="mode === 'translate'" class="lang" @submit.prevent="ask('translate')">
      <label for="explain-lang" class="muted small">Into</label>
      <input id="explain-lang" v-model="language" maxlength="60" class="lang-input" />
      <button class="btn small-btn">Go</button>
    </form>
    <img v-if="image" :src="thumb" class="area" alt="The area you selected" />
    <blockquote v-else class="quote muted small">{{ quote.length > 220 ? quote.slice(0, 220) + '…' : quote }}</blockquote>
    <div class="explain-body" aria-live="polite">
      <p v-if="busy" class="muted small thinking">Thinking…</p>
      <p v-else-if="error" class="error-text small" role="alert">{{ error }}</p>
      <!-- renderMarkdown escapes its input. -->
      <div v-else-if="html" class="answer" v-html="html"></div>
    </div>
    <div v-if="current && !busy" class="explain-foot">
      <span class="muted tiny">{{ source }}</span>
      <button type="button" class="btn btn-ghost small-btn" @click="copyAnswer">{{ copied ? 'Copied ✓' : 'Copy' }}</button>
    </div>
  </div>
</template>

<style scoped>
.explain {
  position: fixed;
  z-index: 45;
  padding: 10px 12px 8px;
  box-shadow: var(--shadow-lg);
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: min(70vh, 560px);
  box-sizing: border-box;
}
.explain-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.area {
  align-self: flex-start; max-width: 100%; max-height: 110px; object-fit: contain;
  border: 1px solid var(--border); border-radius: var(--radius-sm); background: #fff;
}
.modes { display: flex; gap: 2px; background: var(--surface-2); border-radius: var(--radius-sm); padding: 2px; }
.mode {
  border: 0; background: transparent; color: var(--text-2); font-size: 12.5px;
  padding: 4px 9px; border-radius: calc(var(--radius-sm) - 2px); cursor: pointer;
}
.mode.active { background: var(--surface); color: var(--text); box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08); }
.lang { display: flex; align-items: center; gap: 6px; }
.lang-input { flex: 1; min-height: 30px; padding: 4px 8px; font-size: 13px; }
.quote {
  margin: 0; padding: 2px 0 2px 10px; border-left: 3px solid var(--accent);
  max-height: 4.5em; overflow: hidden;
}
.explain-body { overflow-y: auto; min-height: 2em; }
.answer { font-size: 14px; line-height: 1.55; }
.answer :deep(p) { margin: 0 0 8px; }
.answer :deep(ul), .answer :deep(ol) { margin: 0 0 8px; padding-left: 20px; }
.thinking { animation: pulse 1.2s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.45; } }
.explain-foot { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.tiny { font-size: 11.5px; }
</style>

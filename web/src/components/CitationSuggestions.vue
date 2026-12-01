<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, reportError } from '../api.js'
import { prefs, savePrefs } from '../prefs.js'

const props = defineProps({
  manuscriptId: { type: [String, Number], required: true },
  view: { type: Object, required: true },
  rich: { type: Boolean, default: false },
})
const emit = defineEmits(['insert'])

const MIN_CHARS = 40
const IDLE_MS = 1200
const SENTENCE_KEYS = ['.', '!', '?', ':', 'Enter']

const open = computed(() => prefs.value.cite_panel_open)
const auto = computed(() => prefs.value.cite_auto_suggest)
const loading = ref(false)
const error = ref('')
const suggestions = ref([])
const terms = ref([])
const asked = ref(false)
let idleTimer = null
let lastPassage = ''
let request = 0

onMounted(() => props.view.dom.addEventListener('keyup', onKeyUp))
onBeforeUnmount(() => {
  clearTimeout(idleTimer)
  props.view.dom.removeEventListener('keyup', onKeyUp)
})

function onKeyUp(event) {
  // Sentence completion, never every keystroke.
  if (!auto.value || !open.value || !SENTENCE_KEYS.includes(event.key)) return
  clearTimeout(idleTimer)
  idleTimer = setTimeout(() => refresh(false), IDLE_MS)
}

function passage() {
  const state = props.view.state
  const range = state.selection.main
  if (!range.empty) return state.sliceDoc(range.from, range.to)
  const doc = state.doc
  let first = doc.lineAt(range.head).number
  let last = first
  while (first > 1 && doc.line(first - 1).text.trim()) first -= 1
  while (last < doc.lines && doc.line(last + 1).text.trim()) last += 1
  return doc.sliceString(doc.line(first).from, doc.line(last).to)
}

async function refresh(force = true) {
  const text = passage().trim()
  if (!force && (text.length < MIN_CHARS || text === lastPassage)) return
  lastPassage = text
  asked.value = true
  const current = ++request
  if (text.length < 8) {
    suggestions.value = []
    terms.value = []
    loading.value = false
    return
  }
  loading.value = true
  error.value = ''
  try {
    const result = await api(`/api/manuscripts/${props.manuscriptId}/suggest-citations`, {
      method: 'POST',
      body: { text, limit: 6 },
    })
    // Suggestions for an older passage must not replace the current ones.
    if (current !== request) return
    suggestions.value = result.suggestions
    terms.value = result.terms
  } catch (e) {
    if (current === request) error.value = e.message
  } finally {
    if (current === request) loading.value = false
  }
}

function insert(suggestion) {
  emit('insert', props.rich ? `[@${suggestion.citekey}]` : `\\cite{${suggestion.citekey}}`)
  suggestions.value = suggestions.value.filter((s) => s.paper_id !== suggestion.paper_id)
}

watch(open, (isOpen) => {
  if (isOpen && !asked.value) refresh()
})

function toggleOpen() {
  savePrefs({ cite_panel_open: !open.value }).catch((e) =>
    reportError(e, "Couldn't save the suggestions setting")
  )
}

function toggleAuto() {
  savePrefs({ cite_auto_suggest: !auto.value }).catch((e) =>
    reportError(e, "Couldn't save the suggestions setting")
  )
}
</script>

<template>
  <aside class="cite-rail" :class="{ collapsed: !open }">
    <div class="rail-head">
      <button class="btn btn-ghost rail-toggle" :aria-expanded="open"
        :title="open ? 'Hide citation suggestions' : 'Show citation suggestions'"
        @click="toggleOpen">
        <span aria-hidden="true">❝</span>
        <span v-if="open" class="rail-title">Suggested citations</span>
      </button>
    </div>

    <template v-if="open">
      <div class="rail-controls">
        <button class="btn btn-primary rail-ask" :disabled="loading" @click="refresh()">
          {{ loading ? 'Looking…' : 'Suggest for this passage' }}
        </button>
        <button class="btn btn-ghost small auto-toggle" :class="{ 'auto-on': auto }"
          :aria-pressed="auto"
          title="Suggest again when you finish a sentence and pause"
          @click="toggleAuto">
          {{ auto ? '● Auto' : '○ Auto' }}
        </button>
      </div>

      <p v-if="error" class="error-text small">{{ error }}</p>
      <p v-if="terms.length" class="muted small terms">
        Searching: <span v-for="t in terms.slice(0, 5)" :key="t" class="term">{{ t }}</span>
      </p>

      <ul v-if="suggestions.length" class="rail-list">
        <li v-for="s in suggestions" :key="s.paper_id" class="suggestion">
          <span class="s-title">{{ s.title }}</span>
          <span class="muted small s-meta">
            {{ s.authors.slice(0, 2).join(', ') }}
            <template v-if="s.year"> · {{ s.year }}</template>
          </span>
          <span class="s-reason small">{{ s.reason }}</span>
          <button class="btn s-insert" :title="`Insert a citation to ${s.citekey}`"
            @click="insert(s)">
            Cite <span class="mono">{{ s.citekey }}</span>
          </button>
        </li>
      </ul>
      <p v-else-if="asked && !loading" class="muted small rail-hint">
        Nothing on your shelf lines up with this passage yet. Keep writing, or
        search the whole shelf with the ❝ Cite button.
      </p>
      <p v-else-if="!asked" class="muted small rail-hint">
        Papers worth citing where your cursor is — ranked by what the passage
        is about, what your current references cite, and what you've been
        reading. Anything you already cite is left out.
      </p>
    </template>
  </aside>
</template>

<style scoped>
.cite-rail {
  width: 250px;
  flex: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  background: var(--bg);
  border-left: 1px solid var(--border);
  overflow-y: auto;
}
.cite-rail.collapsed { width: auto; padding: 8px 6px; }
.rail-head { display: flex; }
.rail-toggle { display: flex; align-items: center; gap: 6px; padding: 2px 4px; }
.rail-title {
  font-size: 11.5px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-2);
  font-weight: 650;
}
.rail-controls { display: flex; align-items: center; gap: 6px; }
.rail-ask { flex: 1; font-size: 12.5px; }
.auto-toggle { flex: none; padding: 3px 7px; font-size: 11.5px; color: var(--text-2); }
.auto-toggle.auto-on { color: var(--accent-text); background: var(--accent-soft); }

.terms { line-height: 1.6; }
.term {
  display: inline-block;
  margin: 0 4px 3px 0;
  padding: 0 6px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  color: var(--text-2);
}

.rail-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.suggestion {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 9px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
}
.suggestion:hover { border-color: var(--accent); }
.s-title { font-size: 13px; font-weight: 550; line-height: 1.35; color: var(--text); }
.s-meta { line-height: 1.4; }
.s-reason { color: var(--accent-text); line-height: 1.45; }
.s-insert { align-self: flex-start; margin-top: 3px; padding: 2px 8px; font-size: 11.5px; }
.rail-hint { line-height: 1.5; }

@media (max-width: 800px) {
  .cite-rail {
    width: 100%;
    border-left: 0;
    border-top: 1px solid var(--border);
    max-height: 34dvh;
  }
  .cite-rail.collapsed { width: 100%; }
}
</style>

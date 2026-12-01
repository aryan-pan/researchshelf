<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'
import { api } from '../api.js'
import Modal from './Modal.vue'

const props = defineProps({ rich: Boolean })
const emit = defineEmits(['insert'])

const open = ref(false)
const query = ref('')
const results = ref([])
const searching = ref(false)
const searched = ref(false)

let timer = null
let searchRequest = 0

const LATEX_ESCAPES = {
  '\\': '\\textbackslash{}',
  '&': '\\&', '%': '\\%', '$': '\\$', '#': '\\#',
  _: '\\_', '{': '\\{', '}': '\\}',
  '~': '\\textasciitilde{}', '^': '\\textasciicircum{}',
}
const LATEX_OPEN_QUOTE = '``'

function latexEscape(text) {
  return text.replace(/[\\&%$#_{}~^]/g, (ch) => LATEX_ESCAPES[ch])
}

watch(query, () => {
  clearTimeout(timer)
  timer = setTimeout(search, 250)
})

onBeforeUnmount(() => clearTimeout(timer))

async function search() {
  const request = ++searchRequest
  const q = query.value.trim()
  if (q.length < 2) {
    results.value = []
    searched.value = false
    searching.value = false
    return
  }
  searching.value = true
  let found = []
  try {
    found = await api(`/api/evidence?q=${encodeURIComponent(q)}`)
  } catch {
    found = []
  }
  // Only the newest query may fill the list.
  if (request !== searchRequest) return
  results.value = found
  searched.value = true
  searching.value = false
}

function openPicker() {
  open.value = true
  query.value = ''
  results.value = []
  searched.value = false
}

function insert(hit) {
  // Quote plus citation, in whichever notation this manuscript is written in.
  const latex =
    '\n\\begin{quote}\n' + LATEX_OPEN_QUOTE + latexEscape(hit.passage) +
    `''\n\\end{quote}\n\\cite{${hit.citekey}}\n`
  emit('insert', props.rich ? `\n> ${hit.passage}\n>\n> — [@${hit.citekey}]\n\n` : latex)
  open.value = false
}

function surname(name) {
  // "Vaswani, Ashish" and "Ashish Vaswani" both name the same person.
  const [head, tail] = name.split(',')
  return (tail !== undefined ? head : head.trim().split(/\s+/).pop() || head).trim()
}

function byline(hit) {
  const author = hit.authors?.length ? surname(hit.authors[0]) : 'Anonymous'
  const rest = hit.authors?.length > 1 ? ' et al.' : ''
  return `${author}${rest}${hit.year ? `, ${hit.year}` : ''}`
}
</script>

<template>
  <button class="btn" title="Cite from your own highlights and notes" @click="openPicker">
    ✎ Evidence
  </button>

  <Modal v-if="open" title="Cite from your reading" wide @close="open = false">
    <p class="muted small ev-intro">
      Your own highlights and notes. Choosing one drops the passage and its
      citation into the draft at the cursor.
    </p>
    <input
      v-model="query" type="search" class="ev-search" autofocus
      placeholder="Search your highlights and notes…"
    >
    <ul v-if="results.length" class="ev-list">
      <li v-for="hit in results" :key="`${hit.kind}-${hit.paper_id}-${hit.passage.slice(0, 24)}`">
        <button class="ev-row" @click="insert(hit)">
          <span class="ev-passage">{{ hit.passage }}</span>
          <span class="ev-meta muted small">
            <span class="ev-kind">{{ hit.kind === 'note' ? 'note' : 'highlight' }}</span>
            {{ hit.title }} · {{ byline(hit) }}
            <template v-if="hit.page"> · p. {{ hit.page }}</template>
            · <span class="mono">{{ hit.citekey }}</span>
          </span>
        </button>
      </li>
    </ul>
    <p v-else-if="searching" class="muted small">Searching…</p>
    <p v-else-if="searched" class="muted small">
      Nothing in your highlights or notes matches that.
    </p>
    <p v-else class="muted small">
      Type at least two characters to search what you have highlighted.
    </p>
  </Modal>
</template>

<style scoped>
.ev-intro { margin-bottom: 10px; }
.ev-search { width: 100%; margin-bottom: 12px; }
.ev-list {
  list-style: none;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 52vh;
  overflow-y: auto;
}
.ev-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  text-align: left;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--text);
}
.ev-row:hover { border-color: var(--accent); }
.ev-passage {
  font-family: var(--font-display);
  line-height: 1.5;
  border-left: 2px solid var(--accent);
  padding-left: 10px;
}
.ev-meta { display: block; }
.ev-kind {
  display: inline-block;
  margin-right: 6px;
  padding: 1px 6px;
  border-radius: var(--radius-sm);
  background: var(--accent-soft);
  color: var(--accent-text);
}
</style>

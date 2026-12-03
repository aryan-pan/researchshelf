<script setup>
// Ask a question of a paper or a project; the answer cites numbered
// passages, each with the quotes the server found in it, linking to the
// exact place in the reader.
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, pollJob } from '../api.js'
import { loadSemanticStatus, semanticStatus } from '../semantic.js'

const props = defineProps({
  url: { type: String, required: true },
  placeholder: { type: String, default: 'Ask a question…' },
  scopeLabel: { type: String, default: 'this paper' },
})

const question = ref('')
const busy = ref(false)
const result = ref(null)
const error = ref('')
let alive = true

onMounted(() => loadSemanticStatus())
onUnmounted(() => (alive = false))

const status = computed(() => semanticStatus.value)

async function ask() {
  if (question.value.trim().length < 3 || busy.value) return
  busy.value = true
  error.value = ''
  result.value = null
  try {
    const job = await api(props.url, { method: 'POST', body: { question: question.value.trim() } })
    const report = await pollJob(job, 1200, () => alive)
    if (report.error) error.value = report.error
    else result.value = report
  } catch (e) {
    if (alive) error.value = e.message
  } finally {
    busy.value = false
  }
}

function esc(text) {
  return String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

// The answer with [n] turned into links to the cited passage below.
const answerHtml = computed(() => {
  if (!result.value) return ''
  const known = new Set(result.value.citations.map((c) => c.n))
  return esc(result.value.answer)
    .replace(/\[(\d{1,3})(\?)?\]/g, (m, n, unverified) =>
      !known.has(Number(n)) ? m
        : unverified
          ? `<a href="#cite-${n}" class="cite-ref unverified" title="The quote given for this wasn't in passage ${n}: unverified">[${n}?]</a>`
          : `<a href="#cite-${n}" class="cite-ref">[${n}]</a>`)
    .replace(/\n{2,}/g, '</p><p>')
    .replace(/\n/g, '<br>')
})

function citeLink(c) {
  return c.page ? `/papers/${c.paper_id}/read?page=${c.page}` : `/papers/${c.paper_id}`
}

function quoteLink(c, q) {
  return q.anchor_id && c.page ? `/papers/${c.paper_id}/read?anchor=${q.anchor_id}` : citeLink(c)
}
</script>

<template>
  <div class="ask">
    <p v-if="status && !status.ask_ready" class="muted small">{{ status.ask_reason }}</p>
    <template v-else>
      <form class="ask-form" @submit.prevent="ask()">
        <input
          v-model="question" :placeholder="placeholder" :disabled="busy"
          aria-label="Your question" maxlength="2000"
        />
        <button class="btn btn-primary" :disabled="busy || question.trim().length < 3">
          {{ busy ? 'Thinking…' : 'Ask' }}
        </button>
      </form>
      <p v-if="status?.remote" class="muted small">
        Passages from {{ scopeLabel }} are sent to {{ status.endpoint_host }} to answer.
      </p>
      <p v-if="error" class="error-text small">{{ error }}</p>
      <div v-if="result?.abstained" class="answer">
        <p class="abstain">Not found in {{ scopeLabel }}.</p>
        <p class="muted small">
          None of the passages found answer this, so there is no answer rather than a guess.
          Try other words, or a question about what the papers cover.
        </p>
      </div>
      <div v-else-if="result" class="answer">
        <p v-if="!result.grounded" class="warn small">
          This answer doesn't cite any passage — treat it with care.
        </p>
        <!-- Escaped above before any markup is added. -->
        <div class="answer-text"><p v-html="answerHtml"></p></div>
        <ol v-if="result.citations.length" class="cites small">
          <li v-for="c in result.citations" :id="`cite-${c.n}`" :key="c.n" :value="c.n">
            <router-link :to="citeLink(c)">
              <template v-if="result.scope === 'project'">{{ c.title }}</template>
              <template v-if="c.page">{{ result.scope === 'project' ? ', ' : '' }}p. {{ c.page }}</template>
              <template v-else-if="result.scope !== 'project'">Title & abstract</template>
            </router-link>
            <template v-if="c.quotes?.length">
              <blockquote v-for="(q, i) in c.quotes" :key="i" class="cite-quote">
                “{{ q.text }}”
                <router-link :to="quoteLink(c, q)" class="show-where">Show in paper</router-link>
              </blockquote>
            </template>
            <span v-else class="muted cite-text">“{{ c.text.length > 260 ? c.text.slice(0, 260) + '…' : c.text }}”</span>
          </li>
        </ol>
        <p v-if="result.dropped_quotes" class="muted small">
          {{ result.dropped_quotes }} quote{{ result.dropped_quotes === 1 ? '' : 's' }} the model gave
          {{ result.dropped_quotes === 1 ? "wasn't" : "weren't" }} found in the passages and
          {{ result.dropped_quotes === 1 ? 'was' : 'were' }} left out; claims marked
          <span class="unverified-key">[n?]</span> rest on {{ result.dropped_quotes === 1 ? 'it' : 'them' }}, so check them.
        </p>
        <p class="muted small">
          Answered from passages found by {{ result.method === 'semantic' ? 'meaning' : 'keywords' }}.
        </p>
      </div>
    </template>
  </div>
</template>

<style scoped>
.ask { display: flex; flex-direction: column; gap: 8px; }
.ask-form { display: flex; gap: 8px; }
.ask-form input { flex: 1; min-width: 0; }
.answer { display: flex; flex-direction: column; gap: 8px; border-top: 1px solid var(--border); padding-top: 10px; }
.answer-text { line-height: 1.6; }
.answer-text :deep(p) { margin: 0 0 0.6em; }
.answer-text :deep(.cite-ref) { font-size: 0.8em; vertical-align: super; text-decoration: none; }
.answer-text :deep(.cite-ref.unverified) { color: var(--danger); }
.cites { margin: 0; padding-left: 22px; display: flex; flex-direction: column; gap: 6px; }
.cite-text { display: block; font-style: italic; overflow-wrap: anywhere; }
.warn { color: var(--danger); }
.abstain { margin: 0; font-weight: 600; }
.unverified-key { color: var(--danger); }
.cite-quote {
  margin: 4px 0 0; padding: 2px 0 2px 10px; border-left: 3px solid var(--accent-soft, var(--border));
  overflow-wrap: anywhere;
}
.show-where { margin-left: 6px; white-space: nowrap; font-style: normal; }
</style>

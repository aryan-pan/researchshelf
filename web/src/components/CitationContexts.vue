<script setup>
import { computed, onUnmounted, ref } from 'vue'
import { api, pollJob } from '../api.js'

const props = defineProps({
  paperId: { type: Number, required: true },
  aiReady: Boolean,
})

const report = ref(null)
const busy = ref(false)
const error = ref('')
const filter = ref('')
let alive = true
onUnmounted(() => {
  alive = false
})

const LABELS = { supports: 'Supports', contrasts: 'Contrasts', mentions: 'Mentions' }

const counts = computed(() => {
  const out = { supports: 0, contrasts: 0, mentions: 0 }
  for (const item of report.value?.items || []) {
    for (const s of item.sentences) if (s.stance) out[s.stance] += 1
  }
  return out
})
const shown = computed(() =>
  (report.value?.items || [])
    .map((item) => ({ ...item, sentences: item.sentences.filter((s) => !filter.value || s.stance === filter.value) }))
    .filter((item) => item.sentences.length),
)

async function run() {
  busy.value = true
  error.value = ''
  try {
    const job = await api(`/api/papers/${props.paperId}/citation-contexts`, {
      method: 'POST', body: { classify: props.aiReady },
    })
    const result = await pollJob(job, 1500, () => alive)
    if (alive) report.value = result
  } catch (e) {
    error.value = e.message || 'Something went wrong.'
  } finally {
    busy.value = false
  }
}

function onToggle(event) {
  if (event.target.open && !report.value && !busy.value) run()
}
</script>

<template>
  <details class="card block contexts" @toggle="onToggle">
    <summary class="block-title">How it's cited in this library</summary>
    <p class="muted small intro">
      The sentences in which other papers here cite this one<template v-if="aiReady">, labelled by your
      AI model as supporting, contrasting or just mentioning it</template>.
    </p>
    <p v-if="busy" class="muted small">Reading the other papers' references… the first time can take a while.</p>
    <p v-else-if="error" class="error-text small">{{ error }}</p>
    <template v-else-if="report">
      <p v-if="!report.items.length" class="muted small">
        No other paper in this library cites it in its text — or their reference lists couldn't be read.
      </p>
      <template v-else>
        <div v-if="report.classified" class="filters" role="group" aria-label="Filter by stance">
          <button type="button" class="chip" :class="{ active: !filter }" @click="filter = ''">All</button>
          <button v-for="(label, key) in LABELS" :key="key" type="button" class="chip" :class="[key, { active: filter === key }]"
            :disabled="!counts[key]" @click="filter = key">{{ label }} {{ counts[key] }}</button>
        </div>
        <article v-for="item in shown" :key="item.paper.id" class="citing">
          <router-link :to="`/papers/${item.paper.id}`" class="citing-title">{{ item.paper.title }}</router-link>
          <span v-if="item.paper.year" class="muted small"> ({{ item.paper.year }})</span>
          <blockquote v-for="(s, i) in item.sentences" :key="i" class="sentence">
            <span v-if="s.stance" class="stance" :class="s.stance">{{ LABELS[s.stance] }}</span>
            {{ s.text }}
            <router-link
              :to="{ path: `/papers/${item.paper.id}/read`, query: { quote: s.text.slice(0, 220) } }"
              class="small show-where"
            >Show in paper</router-link>
          </blockquote>
        </article>
        <p v-if="report.classified" class="muted small">Labels come from a model and can be wrong; read the sentence.</p>
      </template>
      <button type="button" class="btn btn-ghost small-btn" @click="run">↻ Check again</button>
    </template>
  </details>
</template>

<style scoped>
.show-where { margin-left: 6px; white-space: nowrap; font-style: normal; }
.contexts summary { cursor: pointer; list-style: revert; }
.intro { margin: 6px 0 10px; }
.filters { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 10px; }
.chip.active { background: var(--accent-soft); color: var(--accent); border-color: var(--accent); }
.citing { margin-bottom: 12px; }
.citing-title { font-weight: 600; }
.sentence {
  margin: 6px 0 0; padding: 6px 10px; border-left: 3px solid var(--border);
  background: var(--surface-2); border-radius: 0 var(--radius-sm) var(--radius-sm) 0; font-size: 14px;
}
.stance {
  display: inline-block; font-size: 11px; font-weight: 600; padding: 1px 6px; margin-right: 6px;
  border-radius: 999px; background: var(--surface); border: 1px solid var(--border); vertical-align: 1px;
}
.stance.supports { color: #2b8a3e; border-color: #2b8a3e; }
.stance.contrasts { color: #c92a2a; border-color: #c92a2a; }
.stance.mentions { color: var(--text-2); }
</style>

<script setup>
// Read-only cards for notebook entries (project tab, paper backlinks);
// each opens the entry in the notebook.
import { renderMarkdown } from '../markdown.js'

defineProps({ entries: { type: Array, required: true } })

const KIND_LABELS = {
  note: 'Note', reading: 'Reading log', experiment: 'Experiment', meeting: 'Meeting', idea: 'Idea',
}

function excerpt(body) {
  const text = String(body || '')
  return text.length > 600 ? text.slice(0, 600) + '…' : text
}
</script>

<template>
  <ul class="nb-cards">
    <li v-for="e in entries" :key="e.id" class="card nb-card">
      <router-link :to="`/notebook?entry=${e.id}`" class="nb-head">
        <span class="nb-title">{{ e.title || KIND_LABELS[e.kind] || 'Note' }}</span>
        <span class="muted small">
          {{ e.entry_date }} · {{ KIND_LABELS[e.kind] || e.kind }} · {{ e.author_name }}
          <template v-if="e.project_name"> · {{ e.project_name }}</template>
        </span>
      </router-link>
      <!-- renderMarkdown escapes everything before inserting markup. -->
      <div v-if="e.body_md" class="nb-body md small" v-html="renderMarkdown(excerpt(e.body_md))"></div>
    </li>
  </ul>
</template>

<style scoped>
.nb-cards { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.nb-card { padding: 12px 16px; }
.nb-head { display: flex; flex-direction: column; gap: 2px; color: inherit; text-decoration: none; }
.nb-head:hover .nb-title { color: var(--accent); }
.nb-title { font-weight: 600; }
.nb-body { margin-top: 6px; color: var(--text-2); max-height: 9em; overflow: hidden; }
.nb-body :deep(p) { margin: 0.3em 0; }
</style>

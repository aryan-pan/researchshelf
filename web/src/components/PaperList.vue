<script setup>
import { onMounted } from 'vue'
import { loadItemTypes, typeLabel } from '../itemTypes.js'

onMounted(loadItemTypes)
const props = defineProps({
  papers: { type: Array, required: true },
  // Declared emits never reach $attrs, so the parent opts in explicitly.
  removable: { type: Boolean, default: false },
  // Select mode: rows toggle a checkbox instead of opening the paper.
  selectable: { type: Boolean, default: false },
  selected: { type: Object, default: () => new Set() },
})
const emit = defineEmits(['remove', 'toggle'])

function rowTag(paper) {
  if (props.selectable) return 'label'
  return paper.openable === false ? 'div' : 'router-link'
}
function rowAttrs(paper) {
  if (props.selectable || paper.openable === false) return {}
  return { to: `/papers/${paper.id}` }
}

function authorsLine(paper) {
  const authors = paper.authors || []
  if (authors.length === 0) return ''
  if (authors.length > 3) return `${authors.slice(0, 3).join(', ')} et al.`
  return authors.join(', ')
}
</script>

<template>
  <ul class="paper-list">
    <li v-for="paper in papers" :key="paper.id">
      <component
        :is="rowTag(paper)" v-bind="rowAttrs(paper)"
        class="paper-row" :class="{ locked: paper.openable === false && !selectable, picked: selectable && selected.has(paper.id) }"
      >
        <input
          v-if="selectable" type="checkbox" class="pick" :checked="selected.has(paper.id)"
          :aria-label="`Select ${paper.title}`" @change="emit('toggle', paper.id)"
        />
        <span class="dot" :class="paper.reading_status" :title="paper.reading_status"></span>
        <span class="paper-main">
          <span class="paper-title display">{{ paper.title }}</span>
          <span class="paper-meta muted small">
            <template v-if="authorsLine(paper)">{{ authorsLine(paper) }}</template>
            <template v-if="paper.venue"> · {{ paper.venue }}</template>
            <template v-if="paper.year"> · {{ paper.year }}</template>
          </span>
          <span v-if="(paper.item_type && paper.item_type !== 'article') || paper.tags?.length" class="paper-tags">
            <span v-if="paper.item_type && paper.item_type !== 'article'" class="badge type-badge">{{ typeLabel(paper.item_type) }}</span>
            <span v-for="t in (paper.tags || []).slice(0, 4)" class="badge" :key="t">{{ t }}</span>
          </span>
          <span v-if="paper.snippet" class="snippet small">…{{ paper.snippet }}…</span>
        </span>
        <span class="paper-side">
          <span
            v-if="paper.retracted" class="badge retracted-badge"
            title="Marked as retracted — verify before citing"
          >⚠ Retracted</span>
          <span
            v-if="paper.openable === false" class="badge"
            title="In a library you're not a member of — ask its owner for access to open it"
          >No access</span>
          <span v-else-if="paper.file_path === ''" class="badge" title="Metadata-only — attach the PDF from the paper page">no PDF</span>
          <span v-if="paper.has_note" class="badge accent" title="You have notes">✎</span>
          <span v-if="paper.reading_status === 'reading'" class="badge reading">p.{{ paper.reading_page }}</span>
          <span
            v-if="paper.cited_by_count !== null && paper.cited_by_count !== undefined"
            class="badge" :title="`${paper.cited_by_count} citations (OpenAlex)`"
          >❞ {{ paper.cited_by_count }}</span>
          <button
            v-if="removable"
            class="btn btn-ghost btn-icon remove"
            title="Remove from project"
            @click.prevent="emit('remove', paper)"
          >✕</button>
        </span>
      </component>
    </li>
  </ul>
</template>

<style scoped>
.paper-list {
  list-style: none;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.paper-row {
  display: flex;
  align-items: center;
  gap: 13px;
  padding: 13px 16px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  color: var(--text);
  transition: border-color 0.12s, background 0.12s;
}
.paper-row.locked { cursor: default; }
label.paper-row { cursor: pointer; }
.paper-row.picked { border-color: var(--accent); background: color-mix(in srgb, var(--accent) 6%, var(--surface)); }
.pick { width: 18px; height: 18px; min-height: 0; flex: none; margin: 0; accent-color: var(--accent); }
.paper-row:not(.locked):hover {
  text-decoration: none;
  border-color: var(--border-strong);
  background: color-mix(in srgb, var(--surface) 60%, var(--surface-2));
}

.paper-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1; }
.type-badge { color: var(--accent); background: var(--accent-soft); }
.paper-tags { display: flex; gap: 5px; flex-wrap: wrap; margin-top: 2px; }
.snippet {
  color: var(--text-2);
  margin-top: 2px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.paper-title { font-size: 16px; }
.paper-meta {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.paper-side { display: flex; align-items: center; gap: 8px; flex: none; }
.remove { min-height: 30px; min-width: 30px; padding: 4px; }
.retracted-badge { color: var(--danger); background: var(--danger-soft); }
</style>

<script setup>
import { onMounted } from 'vue'
import { loadItemTypes, typeLabel } from '../itemTypes.js'

onMounted(loadItemTypes)
const props = defineProps({
  papers: { type: Array, required: true },
  // Declared emits never reach $attrs, so the parent opts in explicitly.
  removable: { type: Boolean, default: false },
  // Selection mode: rows toggle a checkbox instead of opening the paper.
  selecting: { type: Boolean, default: false },
  selected: { type: Array, default: () => [] },
})
const emit = defineEmits(['remove', 'update:selected'])

let lastClicked = null

function toggle(paper, event) {
  const chosen = new Set(props.selected)
  const ids = props.papers.map((p) => p.id)
  if (event?.shiftKey && lastClicked !== null && ids.includes(lastClicked)) {
    // Shift-click selects the whole range, like a file manager.
    const [from, to] = [ids.indexOf(lastClicked), ids.indexOf(paper.id)].sort((a, b) => a - b)
    const turnOn = !chosen.has(paper.id)
    for (const id of ids.slice(from, to + 1)) {
      if (turnOn) chosen.add(id)
      else chosen.delete(id)
    }
  } else if (chosen.has(paper.id)) {
    chosen.delete(paper.id)
  } else {
    chosen.add(paper.id)
  }
  lastClicked = paper.id
  emit('update:selected', ids.filter((id) => chosen.has(id)))
}

function rowTag(paper) {
  if (props.selecting) return 'div'
  return paper.openable === false ? 'div' : 'router-link'
}

function rowAttrs(paper) {
  if (props.selecting) {
    return {
      role: 'checkbox',
      tabindex: 0,
      'aria-checked': String(props.selected.includes(paper.id)),
      onClick: (e) => toggle(paper, e),
      onKeydown: (e) => {
        if (e.key === ' ' || e.key === 'Enter') {
          e.preventDefault()
          toggle(paper, e)
        }
      },
    }
  }
  return paper.openable === false ? {} : { to: `/papers/${paper.id}` }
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
        :is="rowTag(paper)"
        v-bind="rowAttrs(paper)"
        class="paper-row"
        :class="{ locked: paper.openable === false && !selecting, selecting, chosen: selected.includes(paper.id) }"
      >
        <span v-if="selecting" class="check" aria-hidden="true">{{ selected.includes(paper.id) ? '✓' : '' }}</span>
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
            v-if="removable && !selecting"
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
.paper-row:not(.locked):hover {
  text-decoration: none;
  border-color: var(--border-strong);
  background: color-mix(in srgb, var(--surface) 60%, var(--surface-2));
}

.paper-row.selecting { cursor: pointer; user-select: none; }
.paper-row.chosen {
  border-color: var(--accent);
  background: color-mix(in srgb, var(--surface) 88%, var(--accent));
}
.paper-row:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.check {
  flex: none;
  width: 20px;
  height: 20px;
  border: 1.5px solid var(--border-strong);
  border-radius: 5px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  font-weight: 700;
  color: #fff;
}
.chosen .check { background: var(--accent); border-color: var(--accent); }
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

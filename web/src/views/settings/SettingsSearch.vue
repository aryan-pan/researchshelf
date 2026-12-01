<script setup>
import { computed, ref, watch } from 'vue'
import { searchSettings } from './sections.js'

const props = defineProps({ index: { type: Array, required: true } })
const emit = defineEmits(['go'])

const query = ref('')
const open = ref(false)
const active = ref(0)
const results = computed(() => searchSettings(props.index, query.value))

watch(query, () => {
  active.value = 0
  open.value = Boolean(query.value.trim())
})

function choose(entry) {
  if (!entry) return
  emit('go', entry)
  open.value = false
  query.value = ''
}

function onKey(event) {
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    open.value = true
    active.value = Math.min(active.value + 1, results.value.length - 1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    active.value = Math.max(active.value - 1, 0)
  } else if (event.key === 'Enter') {
    event.preventDefault()
    choose(results.value[active.value])
  } else if (event.key === 'Escape') {
    if (query.value) event.stopPropagation()
    query.value = ''
    open.value = false
  }
}

function onBlur() {
  // Let a click on a result land before the list closes.
  setTimeout(() => (open.value = false), 150)
}
</script>

<template>
  <div class="settings-search">
    <label for="settings-search-input" class="visually-hidden">Search settings</label>
    <span class="search-icon" aria-hidden="true">⌕</span>
    <input
      id="settings-search-input" v-model="query" type="search" autocomplete="off"
      placeholder="Search settings — e.g. timeout, OCR, Crossref, narration"
      role="combobox" aria-autocomplete="list" aria-controls="settings-search-results"
      :aria-expanded="open && results.length > 0"
      :aria-activedescendant="open && results.length ? `ssr-${active}` : undefined"
      @keydown="onKey" @focus="open = Boolean(query.trim())" @blur="onBlur"
    />
    <ul v-if="open" id="settings-search-results" class="search-results card" role="listbox">
      <li v-if="!results.length" class="no-results muted small" role="option" aria-disabled="true">
        No settings match “{{ query }}”.
      </li>
      <li
        v-for="(entry, i) in results" :id="`ssr-${i}`" :key="`${entry.page}-${entry.anchor}`"
        role="option" :aria-selected="i === active" class="result" :class="{ active: i === active }"
        @mousedown.prevent="choose(entry)" @mouseenter="active = i"
      >
        <span class="result-title">{{ entry.title }}<span v-if="entry.kind === 'page'" class="muted"> — page</span></span>
        <span class="result-crumb muted small">{{ entry.crumb }}</span>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.settings-search { position: relative; }
.search-icon { position: absolute; left: 12px; top: 50%; transform: translateY(-50%); color: var(--text-3); font-size: 17px; pointer-events: none; }
.settings-search input { padding-left: 34px; }
.search-results {
  position: absolute; z-index: 30; left: 0; right: 0; top: calc(100% + 6px);
  list-style: none; padding: 6px; max-height: min(60vh, 420px); overflow-y: auto; box-shadow: var(--shadow-lg);
}
.result { display: flex; flex-direction: column; gap: 1px; padding: 8px 10px; border-radius: var(--radius-sm); cursor: pointer; }
.result.active { background: var(--accent-soft); }
.result-title { font-weight: 550; font-size: 14px; }
.no-results { padding: 8px 10px; }
</style>

<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'
import { loadWork } from '../scholarly.js'

// In the reader's citation popover: the cited work's one-line summary, and
// how it sits on the member's shelf.
const props = defineProps({
  doi: { type: String, default: null },
  arxivId: { type: String, default: null },
})

const work = ref(null)
let alive = true
onBeforeUnmount(() => { alive = false })

watch(() => [props.doi, props.arxivId], async () => {
  work.value = null
  try {
    work.value = await loadWork({ doi: props.doi, arxiv_id: props.arxivId }, () => alive)
  } catch {
    work.value = null
  }
}, { immediate: true })
</script>

<template>
  <div v-if="work && (work.tldr || work.cited_by_yours || work.is_retracted)" class="cite-facts small">
    <p v-if="work.is_retracted" class="retracted">⚠ Retracted, per OpenAlex: verify before relying on it.</p>
    <p v-if="work.tldr" class="tldr"><strong>TL;DR</strong> {{ work.tldr }}</p>
    <p v-if="work.cited_by_yours" class="muted">
      Cited by {{ work.cited_by_yours }} of your papers
    </p>
  </div>
</template>

<style scoped>
.cite-facts { margin: 4px 0; }
.cite-facts p { margin: 3px 0; line-height: 1.45; }
.tldr strong { font-size: 11px; letter-spacing: 0.04em; color: var(--text-2); margin-right: 4px; }
.retracted { color: var(--danger); }
</style>

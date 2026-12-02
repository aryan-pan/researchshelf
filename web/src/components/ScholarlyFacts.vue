<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'
import { fwciText, loadWork } from '../scholarly.js'

const props = defineProps({
  doi: { type: String, default: null },
  arxivId: { type: String, default: null },
  hasFile: Boolean,
})

const work = ref(null)
let alive = true
onBeforeUnmount(() => { alive = false })

watch(() => [props.doi, props.arxivId], async () => {
  work.value = null
  if (!props.doi && !props.arxivId) return
  try {
    work.value = await loadWork({ doi: props.doi, arxiv_id: props.arxivId }, () => alive)
  } catch {
    work.value = null
  }
}, { immediate: true })
</script>

<template>
  <div v-if="work && (work.tldr || work.fwci != null || work.top_10_percent || (work.oa_url && !hasFile))" class="facts">
    <p v-if="work.tldr" class="tldr">
      <span class="label small" title="A one-sentence summary written by Semantic Scholar's model">TL;DR</span>
      {{ work.tldr }}
    </p>
    <p class="chips small">
      <span v-if="work.fwci != null" class="chip"
        :title="`Field-weighted citation impact from OpenAlex: citations compared with papers of the same field, type and year${work.field ? ` (${work.field})` : ''}. 1.0 is average.`">
        FWCI {{ work.fwci.toFixed(1) }} · {{ fwciText(work.fwci) }}
      </span>
      <span v-if="work.top_1_percent" class="chip strong">Top 1% cited<template v-if="work.field"> in {{ work.field }}</template></span>
      <span v-else-if="work.top_10_percent" class="chip strong">Top 10% cited<template v-if="work.field"> in {{ work.field }}</template></span>
      <span v-if="work.influential_citations" class="chip"
        title="Citations Semantic Scholar judges to build substantially on this paper">
        {{ work.influential_citations }} influential citation{{ work.influential_citations === 1 ? '' : 's' }}
      </span>
      <a v-if="work.oa_url && !hasFile" class="chip link" :href="work.oa_url" target="_blank" rel="noopener">Free copy ↗</a>
    </p>
  </div>
</template>

<style scoped>
.facts { margin: 6px 0 10px; }
.tldr { margin: 0 0 6px; color: var(--text-2); line-height: 1.5; }
.label {
  display: inline-block; font-weight: 700; letter-spacing: 0.04em; margin-right: 6px;
  padding: 0 6px; border-radius: 4px; background: var(--surface-2); color: var(--text-2);
}
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 0; }
.chip { padding: 1px 9px; border-radius: 999px; background: var(--surface-2); color: var(--text-2); }
.chip.strong { background: var(--accent-soft); color: var(--accent); }
.chip.link { text-decoration: none; }
</style>

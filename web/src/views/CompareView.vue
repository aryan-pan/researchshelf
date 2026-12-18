<script setup>
import { useRouter } from 'vue-router'
import SplitHandle from '../components/SplitHandle.vue'
import { storedSplit } from '../splits.js'

const props = defineProps({
  a: { type: String, required: true },
  b: { type: String, required: true },
})
const router = useRouter()
const split = storedSplit('rs_split_compare', 0.5, 0.2, 0.8)

function only(id) {
  router.push(`/papers/${id}/read`)
}
function swap() {
  router.replace(`/compare/${props.b}/${props.a}`)
}
</script>

<template>
  <div class="compare">
    <header class="compare-bar">
      <button class="btn btn-ghost btn-icon" aria-label="Back to the first paper" @click="only(a)">←</button>
      <span class="muted small">Side by side · each side scrolls, highlights and explains on its own</span>
      <span class="spacer"></span>
      <button class="btn btn-ghost" title="Swap sides" @click="swap">⇄ Swap</button>
      <button class="btn btn-ghost" title="Close the first paper and keep reading the second" @click="only(b)">Second only</button>
    </header>
    <div class="panes">
      <iframe :key="`a${a}`" :src="`/papers/${a}/read?pane=1`" title="Left paper"
        :style="{ flex: `${split} 1 0` }"></iframe>
      <SplitHandle v-model="split" label="Resize the two papers" @reset="split = 0.5" />
      <iframe :key="`b${b}`" :src="`/papers/${b}/read?pane=1`" title="Right paper"
        :style="{ flex: `${1 - split} 1 0` }"></iframe>
    </div>
  </div>
</template>

<style scoped>
.compare { height: 100dvh; display: flex; flex-direction: column; background: var(--surface-2); }
.compare-bar {
  display: flex; align-items: center; gap: 8px; padding: 6px 12px;
  padding-top: calc(6px + env(safe-area-inset-top));
  background: var(--bg); border-bottom: 1px solid var(--border);
}
.spacer { flex: 1; }
.panes { flex: 1; display: flex; min-height: 0; }
.panes iframe { min-width: 0; min-height: 0; border: 0; background: var(--bg); }
@media (max-width: 760px) {
  .panes { flex-direction: column; }
  .compare-bar .small { display: none; }
}
</style>

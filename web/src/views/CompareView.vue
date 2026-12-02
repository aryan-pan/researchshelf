<script setup>
import { useRouter } from 'vue-router'

const props = defineProps({
  a: { type: String, required: true },
  b: { type: String, required: true },
})
const router = useRouter()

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
      <iframe :key="`a${a}`" :src="`/papers/${a}/read?pane=1`" title="Left paper"></iframe>
      <iframe :key="`b${b}`" :src="`/papers/${b}/read?pane=1`" title="Right paper"></iframe>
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
.panes { flex: 1; display: grid; grid-template-columns: 1fr 1fr; gap: 2px; min-height: 0; }
.panes iframe { width: 100%; height: 100%; border: 0; background: var(--bg); }
@media (max-width: 760px) {
  .panes { grid-template-columns: 1fr; grid-template-rows: 1fr 1fr; }
  .compare-bar .small { display: none; }
}
</style>

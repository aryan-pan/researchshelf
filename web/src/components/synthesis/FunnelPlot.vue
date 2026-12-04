<script setup>
// Funnel plot: each study's effect against its standard error (largest
// studies at the top), with the pooled estimate and pseudo 95% limits.
import { computed, ref } from 'vue'

const props = defineProps({ analysis: { type: Object, required: true } })
const svg = ref(null)

const W = 520
const H = 320
const L = 56
const R = 16
const T = 16
const B = 44

const points = computed(() => props.analysis.studies.filter((s) => s.y !== null && s.se !== null))
const centre = computed(() => {
  const p = props.analysis.pooled
  return props.analysis.ratio ? Math.log(p.estimate) : p.estimate
})
const maxSe = computed(() => Math.max(...points.value.map((s) => s.se)) * 1.08)
const xDomain = computed(() => {
  const spread = 1.96 * maxSe.value
  const values = points.value.map((s) => s.y).concat([centre.value - spread, centre.value + spread])
  const lo = Math.min(...values)
  const hi = Math.max(...values)
  const pad = (hi - lo) * 0.05 || 1
  return [lo - pad, hi + pad]
})
const x = (v) => L + ((v - xDomain.value[0]) / (xDomain.value[1] - xDomain.value[0])) * (W - L - R)
const y = (se) => T + (se / maxSe.value) * (H - T - B)
const funnel = computed(() => {
  const c = centre.value
  const s = maxSe.value
  return `${x(c)},${y(0)} ${x(c - 1.96 * s)},${y(s)} ${x(c + 1.96 * s)},${y(s)}`
})
const xTicks = computed(() => {
  const [lo, hi] = xDomain.value
  if (props.analysis.ratio) {
    return [0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20].filter((v) => Math.log(v) >= lo && Math.log(v) <= hi)
      .map((v) => ({ at: Math.log(v), label: String(v) }))
  }
  const span = hi - lo
  const step = [0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10, 20, 50].find((st) => span / st <= 6) || 100
  const out = []
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push({ at: v, label: String(Number(v.toFixed(3))) })
  return out
})
const yTicks = computed(() => {
  const step = maxSe.value / 4
  return [0, 1, 2, 3, 4].map((i) => i * step)
})

function download() {
  const clone = svg.value.cloneNode(true)
  clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([clone.outerHTML], { type: 'image/svg+xml' }))
  a.download = `funnel-plot-${props.analysis.name.replace(/[^\w-]+/g, '-').toLowerCase()}.svg`
  a.click()
  URL.revokeObjectURL(a.href)
}
defineExpose({ download })
</script>

<template>
  <div class="funnel-wrap">
    <svg ref="svg" class="funnel" :viewBox="`0 0 ${W} ${H}`" role="img"
      :aria-label="`Funnel plot: ${analysis.name}`" font-family="system-ui, -apple-system, sans-serif" font-size="11">
      <rect x="0" y="0" :width="W" :height="H" fill="white" />
      <polygon :points="funnel" fill="#edf2ff" stroke="#adb5bd" stroke-dasharray="4 3" />
      <line :x1="x(centre)" :x2="x(centre)" :y1="y(0)" :y2="y(maxSe)" stroke="#4263eb" />
      <circle v-for="s in points" :key="s.id" :cx="x(s.y)" :cy="y(s.se)" r="4.5" fill="#222" fill-opacity="0.75">
        <title>{{ s.label }}</title>
      </circle>
      <line :x1="L" :x2="W - R" :y1="H - B" :y2="H - B" stroke="#222" />
      <line :x1="L" :x2="L" :y1="T" :y2="H - B" stroke="#222" />
      <g v-for="tick in xTicks" :key="tick.at">
        <line :x1="x(tick.at)" :x2="x(tick.at)" :y1="H - B" :y2="H - B + 5" stroke="#222" />
        <text :x="x(tick.at)" :y="H - B + 17" text-anchor="middle" fill="#222">{{ tick.label }}</text>
      </g>
      <g v-for="tick in yTicks" :key="tick">
        <line :x1="L - 5" :x2="L" :y1="y(tick)" :y2="y(tick)" stroke="#222" />
        <text :x="L - 8" :y="y(tick) + 4" text-anchor="end" fill="#222">{{ tick.toFixed(2) }}</text>
      </g>
      <text :x="(L + W - R) / 2" :y="H - 6" text-anchor="middle" fill="#555">
        {{ analysis.measure_label.replace(/ \(.*\)/, '') }}{{ analysis.ratio ? ' (log scale)' : '' }}
      </text>
      <text :x="14" :y="(T + H - B) / 2" text-anchor="middle" fill="#555"
        :transform="`rotate(-90 14 ${(T + H - B) / 2})`">Standard error</text>
    </svg>
  </div>
</template>

<style scoped>
.funnel-wrap { border: 1px solid var(--border); border-radius: var(--radius-sm); background: white; max-width: 560px; }
.funnel { display: block; width: 100%; height: auto; }
</style>

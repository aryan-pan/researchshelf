<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  analysis: { type: Object, required: true },
})
const svg = ref(null)

const ROW = 26
const W = 860
const LABEL_W = 230
const PLOT_X = LABEL_W + 10
const PLOT_W = 330
const TEXT_X = PLOT_X + PLOT_W + 18
const WEIGHT_X = W - 50
const ROB_COLORS = { low: '#2f9e44', low_ex: '#74b816', some: '#f08c00', moderate: '#f08c00', unclear: '#f08c00', high: '#e03131', serious: '#e03131', critical: '#862e9c' }
const TAU2 = { reml: 'REML', pm: 'Paule–Mandel', dl: 'DerSimonian–Laird' }

const rows = computed(() => props.analysis.studies.filter((s) => s.estimate !== null))
const pooled = computed(() => props.analysis.pooled)
const ratio = computed(() => props.analysis.ratio)
const hasRob = computed(() => rows.value.some((s) => s.rob))
const hasPi = computed(() => pooled.value?.pi_lower != null)
const height = computed(() => 60 + (rows.value.length + (pooled.value ? 2 : 0)) * ROW + 50 + (hasPi.value ? 20 : 0) + (pooled.value ? 14 : 0))

const t = (v) => (ratio.value ? Math.log(v) : v)
const domain = computed(() => {
  const values = rows.value.flatMap((s) => [t(s.lower), t(s.upper)])
  if (pooled.value) values.push(t(pooled.value.lower), t(pooled.value.upper))
  if (hasPi.value) values.push(t(pooled.value.pi_lower), t(pooled.value.pi_upper))
  values.push(0)
  let lo = Math.min(...values)
  let hi = Math.max(...values)
  if (lo === hi) { lo -= 1; hi += 1 }
  const pad = (hi - lo) * 0.06
  return [lo - pad, hi + pad]
})
function x(v) {
  const [lo, hi] = domain.value
  return PLOT_X + ((t(v) - lo) / (hi - lo)) * PLOT_W
}
const ticks = computed(() => {
  const [lo, hi] = domain.value
  if (ratio.value) {
    const candidates = [0.01, 0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 4, 5, 10, 20, 50, 100]
    const inside = candidates.filter((c) => Math.log(c) >= lo && Math.log(c) <= hi)
    return inside.length > 7 ? inside.filter((c) => [0.01, 0.1, 0.5, 1, 2, 10, 100].includes(c)) : inside
  }
  const span = hi - lo
  const step = 10 ** Math.floor(Math.log10(span / 4))
  const nice = [1, 2, 5, 10].map((m) => m * step).find((s) => span / s <= 6) || step * 10
  const out = []
  for (let v = Math.ceil(lo / nice) * nice; v <= hi + 1e-9; v += nice) out.push(Number(v.toFixed(10)))
  return out
})
const nullX = computed(() => x(ratio.value ? 1 : 0))
const fmt = (v) => (Math.abs(v) >= 100 ? v.toFixed(0) : Math.abs(v) >= 10 ? v.toFixed(1) : v.toFixed(2))
const ci = (s) => `${fmt(s.estimate)} [${fmt(s.lower)}, ${fmt(s.upper)}]`
function box(s) {
  const size = 4 + Math.sqrt(s.weight || 0) * 1.6
  return { x: x(s.estimate) - size / 2, size }
}
function clip(text, n = 34) {
  return text.length > n ? `${text.slice(0, n - 1)}…` : text
}
const yOf = (i) => 56 + i * ROW
const pooledY = computed(() => yOf(rows.value.length + 1))
const diamond = computed(() => {
  const p = pooled.value
  if (!p) return ''
  const y = pooledY.value
  return `${x(p.lower)},${y} ${x(p.estimate)},${y - 8} ${x(p.upper)},${y} ${x(p.estimate)},${y + 8}`
})

function download() {
  const clone = svg.value.cloneNode(true)
  clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
  const blob = new Blob([clone.outerHTML], { type: 'image/svg+xml' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `forest-plot-${props.analysis.name.replace(/[^\w-]+/g, '-').toLowerCase()}.svg`
  a.click()
  URL.revokeObjectURL(a.href)
}
defineExpose({ download })
</script>

<template>
  <div class="forest-wrap">
    <svg ref="svg" class="forest" :viewBox="`0 0 ${W} ${height}`" role="img"
      :aria-label="`Forest plot: ${analysis.name}`" font-family="system-ui, -apple-system, sans-serif" font-size="12">
      <rect x="0" y="0" :width="W" :height="height" fill="white" />
      <text x="8" y="22" font-weight="600" fill="#222">Study</text>
      <text :x="PLOT_X + PLOT_W / 2" y="22" text-anchor="middle" font-weight="600" fill="#222">
        {{ analysis.measure_label.replace(/ \(.*\)/, '') }} (95% CI)
      </text>
      <text :x="WEIGHT_X" y="22" text-anchor="end" font-weight="600" fill="#222">Weight</text>
      <text v-if="hasRob" :x="W - 14" y="22" text-anchor="middle" font-weight="600" fill="#222">RoB</text>
      <line x1="8" :x2="W - 8" y1="34" y2="34" stroke="#ccc" />

      <line :x1="nullX" :x2="nullX" y1="40" :y2="height - 46" stroke="#555" stroke-width="1" />
      <line v-if="pooled" :x1="x(pooled.estimate)" :x2="x(pooled.estimate)" y1="40" :y2="height - 46"
        stroke="#4263eb" stroke-dasharray="3 3" stroke-width="1" />

      <g v-for="(s, i) in rows" :key="s.id">
        <text x="8" :y="yOf(i) + 4" fill="#222"><title>{{ s.title || s.label }}</title>{{ clip(s.label) }}</text>
        <line :x1="Math.max(PLOT_X, x(s.lower))" :x2="Math.min(PLOT_X + PLOT_W, x(s.upper))"
          :y1="yOf(i)" :y2="yOf(i)" stroke="#222" stroke-width="1.3" />
        <rect :x="box(s).x" :y="yOf(i) - box(s).size / 2" :width="box(s).size" :height="box(s).size" fill="#222" />
        <text :x="TEXT_X" :y="yOf(i) + 4" fill="#222">{{ ci(s) }}</text>
        <text :x="WEIGHT_X" :y="yOf(i) + 4" text-anchor="end" fill="#555">{{ (s.weight || 0).toFixed(1) }}%</text>
        <circle v-if="s.rob" :cx="W - 14" :cy="yOf(i)" r="6" :fill="ROB_COLORS[s.rob] || '#999'"><title>Risk of bias: {{ s.rob }}</title></circle>
      </g>

      <g v-if="pooled">
        <text x="8" :y="pooledY + 4" font-weight="600" fill="#222">
          Pooled ({{ analysis.model === 'random' ? 'random effects' : 'fixed effect' }})
        </text>
        <polygon :points="diamond" fill="#4263eb" />
        <text :x="TEXT_X" :y="pooledY + 4" font-weight="600" fill="#222">{{ ci(pooled) }}</text>
        <text :x="WEIGHT_X" :y="pooledY + 4" text-anchor="end" fill="#555">100%</text>
        <g v-if="hasPi">
          <text x="8" :y="pooledY + 24" fill="#555" font-size="11">95% prediction interval</text>
          <line :x1="Math.max(PLOT_X, x(pooled.pi_lower))" :x2="Math.min(PLOT_X + PLOT_W, x(pooled.pi_upper))"
            :y1="pooledY + 20" :y2="pooledY + 20" stroke="#4263eb" stroke-width="2" />
          <line v-for="end in [pooled.pi_lower, pooled.pi_upper]" :key="end" :x1="x(end)" :x2="x(end)"
            :y1="pooledY + 15" :y2="pooledY + 25" stroke="#4263eb" stroke-width="2" />
          <text :x="TEXT_X" :y="pooledY + 24" fill="#555" font-size="11">[{{ fmt(pooled.pi_lower) }}, {{ fmt(pooled.pi_upper) }}]</text>
        </g>
        <text x="8" :y="pooledY + (hasPi ? 42 : 22)" fill="#555" font-size="11">
          Heterogeneity: I² = {{ pooled.i2.toFixed(0) }}%, τ² = {{ pooled.tau2.toFixed(3) }},
          Q = {{ pooled.q.toFixed(2) }} (df {{ pooled.df }}, p = {{ pooled.q_p < 0.001 ? '< 0.001' : pooled.q_p.toFixed(3) }});
          overall effect p = {{ pooled.p < 0.001 ? '< 0.001' : pooled.p.toFixed(3) }}
        </text>
        <text x="8" :y="pooledY + (hasPi ? 56 : 36)" fill="#555" font-size="11">
          <template v-if="pooled.pooling === 'mh'">Mantel–Haenszel, fixed effect</template>
          <template v-else-if="pooled.pooling === 'peto'">Peto, fixed effect</template>
          <template v-else-if="analysis.model === 'random'">Inverse variance, random effects, τ² by {{ TAU2[pooled.tau2_method] }}<template v-if="pooled.ci_method === 'hksj'">, Hartung–Knapp–Sidik–Jonkman CI (t, df {{ pooled.t_df }})</template></template>
          <template v-else>Inverse variance, fixed effect</template>
        </text>
      </g>

      <line :x1="PLOT_X" :x2="PLOT_X + PLOT_W" :y1="height - 46" :y2="height - 46" stroke="#222" />
      <g v-for="tick in ticks" :key="tick">
        <line :x1="x(tick)" :x2="x(tick)" :y1="height - 46" :y2="height - 41" stroke="#222" />
        <text :x="x(tick)" :y="height - 28" text-anchor="middle" fill="#222" font-size="11">{{ tick }}</text>
      </g>
      <text :x="nullX - 6" :y="height - 10" text-anchor="end" fill="#555" font-size="11">← lower in {{ analysis.group1 }}</text>
      <text :x="nullX + 6" :y="height - 10" fill="#555" font-size="11">higher in {{ analysis.group1 }} →</text>
    </svg>
  </div>
</template>

<style scoped>
.forest-wrap { overflow-x: auto; border: 1px solid var(--border); border-radius: var(--radius-sm); background: white; }
.forest { display: block; width: 100%; min-width: 640px; height: auto; }
</style>

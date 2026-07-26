<script setup>
import { computed } from 'vue'

const props = defineProps({
  nodes: { type: Array, required: true },
  edges: { type: Array, required: true },
})
const emit = defineEmits(['select'])

const WIDTH = 900

const inDegree = computed(() => {
  const counts = {}
  for (const edge of props.edges) counts[edge.target] = (counts[edge.target] || 0) + 1
  return counts
})

const layout = computed(() => {
  const nodes = props.nodes
  const count = nodes.length
  if (!count) return { positions: [], viewBox: `0 0 ${WIDTH} 300` }
  const height = Math.max(380, Math.sqrt(count) * 170)

  // Deterministic phyllotaxis start, then a small force simulation.
  const positions = nodes.map((_, i) => ({
    x: WIDTH / 2 + Math.cos(i * 2.399963) * (40 + 30 * Math.sqrt(i)),
    y: height / 2 + Math.sin(i * 2.399963) * (40 + 30 * Math.sqrt(i)),
    vx: 0,
    vy: 0,
  }))
  const index = new Map(nodes.map((n, i) => [n.id, i]))
  const springs = props.edges
    .map((e) => [index.get(e.source), index.get(e.target)])
    .filter(([a, b]) => a !== undefined && b !== undefined)

  const REPULSION = 5200
  const SPRING_LENGTH = 150
  const STEPS = 320
  for (let step = 0; step < STEPS; step++) {
    const cooling = 1 - step / STEPS
    for (let i = 0; i < count; i++) {
      for (let j = i + 1; j < count; j++) {
        let dx = positions[j].x - positions[i].x
        let dy = positions[j].y - positions[i].y
        const distSq = dx * dx + dy * dy || 1
        const dist = Math.sqrt(distSq)
        const force = REPULSION / distSq
        dx /= dist
        dy /= dist
        positions[i].vx -= force * dx
        positions[i].vy -= force * dy
        positions[j].vx += force * dx
        positions[j].vy += force * dy
      }
    }
    for (const [a, b] of springs) {
      let dx = positions[b].x - positions[a].x
      let dy = positions[b].y - positions[a].y
      const dist = Math.sqrt(dx * dx + dy * dy) || 1
      const force = (dist - SPRING_LENGTH) * 0.025
      dx /= dist
      dy /= dist
      positions[a].vx += force * dx
      positions[a].vy += force * dy
      positions[b].vx -= force * dx
      positions[b].vy -= force * dy
    }
    for (const p of positions) {
      p.vx += (WIDTH / 2 - p.x) * 0.0025
      p.vy += (height / 2 - p.y) * 0.0025
      p.x += p.vx * cooling * 0.85
      p.y += p.vy * cooling * 0.85
      p.vx *= 0.55
      p.vy *= 0.55
    }
  }

  // Normalize onto a fixed canvas so label sizes and spacing stay predictable
  // regardless of how far the simulation drifted.
  const canvasW = 1000
  const canvasH = Math.max(500, Math.min(900, Math.sqrt(count) * 230))
  const padX = 130
  const padY = 64
  const xs = positions.map((p) => p.x)
  const ys = positions.map((p) => p.y)
  const minX = Math.min(...xs)
  const minY = Math.min(...ys)
  const spanX = Math.max(...xs) - minX || 1
  const spanY = Math.max(...ys) - minY || 1
  for (const p of positions) {
    p.x = padX + ((p.x - minX) / spanX) * (canvasW - 2 * padX)
    p.y = padY + ((p.y - minY) / spanY) * (canvasH - 2 * padY - 34)
  }
  return { positions, viewBox: `0 0 ${canvasW} ${canvasH}` }
})

function pos(id) {
  const i = props.nodes.findIndex((n) => n.id === id)
  return layout.value.positions[i]
}

function radius(node) {
  return Math.min(22, 9 + (inDegree.value[node.id] || 0) * 2.5)
}

function shortTitle(title) {
  return title.length > 26 ? title.slice(0, 24).trimEnd() + '…' : title
}

// Trim edge endpoints so arrowheads sit on the node border, not its center.
function edgeLine(edge) {
  const a = pos(edge.source)
  const b = pos(edge.target)
  if (!a || !b) return null
  const dx = b.x - a.x
  const dy = b.y - a.y
  const dist = Math.sqrt(dx * dx + dy * dy) || 1
  const target = props.nodes.find((n) => n.id === edge.target)
  const trim = radius(target) + 4
  return {
    x1: a.x,
    y1: a.y,
    x2: b.x - (dx / dist) * trim,
    y2: b.y - (dy / dist) * trim,
  }
}
</script>

<template>
  <div class="graph-wrap card">
    <svg :viewBox="layout.viewBox" class="graph" role="img" aria-label="Citation graph">
      <defs>
        <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5"
          markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M 0 1 L 9 5 L 0 9 z" class="arrow-head" />
        </marker>
      </defs>
      <g>
        <template v-for="(edge, i) in edges" :key="i">
          <line
            v-if="edgeLine(edge)"
            v-bind="edgeLine(edge)"
            class="edge" marker-end="url(#arrow)"
          />
        </template>
      </g>
      <g v-for="(node, i) in nodes" :key="node.id"
         class="node" :class="{ retracted: node.retracted }"
         :transform="`translate(${layout.positions[i].x}, ${layout.positions[i].y})`"
         @click="emit('select', node.id)">
        <circle :r="radius(node)" :class="`status-${node.reading_status}`" />
        <title>{{ node.title }}{{ node.year ? ` (${node.year})` : '' }}{{
          node.retracted ? ' — marked as retracted, verify before citing' : '' }}{{
          node.cited_by_count != null ? ` · ${node.cited_by_count} citations (OpenAlex)` : '' }}</title>
        <text v-if="node.retracted" :y="-radius(node) - 6" text-anchor="middle" class="retracted-mark">⚠</text>
        <text :y="radius(node) + 16" text-anchor="middle" class="label">{{ shortTitle(node.title) }}</text>
        <text v-if="node.year" :y="radius(node) + 30" text-anchor="middle" class="year">{{ node.year }}</text>
      </g>
    </svg>
    <div class="legend small muted">
      <span><span class="dot"></span> inbox</span>
      <span><span class="dot reading"></span> reading</span>
      <span><span class="dot read"></span> read</span>
      <span><span class="dot retracted-dot"></span> retracted</span>
      <span class="legend-note">arrows point at the cited paper · node size = citations within this set</span>
    </div>
  </div>
</template>

<style scoped>
.graph-wrap { padding: 10px 10px 4px; }
.graph { width: 100%; height: auto; display: block; }

.edge {
  stroke: var(--border-strong);
  stroke-width: 1.6;
  opacity: 0.85;
}
.arrow-head { fill: var(--border-strong); }

.node { cursor: pointer; }
.node circle {
  stroke: var(--surface);
  stroke-width: 2;
  fill: var(--text-3);
  transition: opacity 0.12s;
}
.node:hover circle { opacity: 0.75; }
.node circle.status-reading { fill: var(--reading); }
.node circle.status-read { fill: var(--read); }
.node.retracted circle { stroke: var(--danger); stroke-width: 3; }
.retracted-mark { font-size: 13px; fill: var(--danger); }
.dot.retracted-dot { background: var(--danger); }

.label {
  font-size: 12px;
  font-weight: 550;
  fill: var(--text);
  paint-order: stroke;
  stroke: var(--surface);
  stroke-width: 3;
  stroke-linejoin: round;
}
.year { font-size: 11px; fill: var(--text-2); }

.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: center;
  padding: 8px 8px 6px;
  border-top: 1px solid var(--border);
  margin-top: 6px;
}
.legend > span { display: inline-flex; align-items: center; gap: 6px; }
.legend-note { margin-left: auto; }
</style>

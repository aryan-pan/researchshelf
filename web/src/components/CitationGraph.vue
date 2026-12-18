<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  detectCommunities,
  layoutGraph,
  nameClusters,
  placeLabels,
  typicalSpacing,
} from './graph/layout.js'

const props = defineProps({
  nodes: { type: Array, required: true },
  edges: { type: Array, required: true },
  // Work in progress on the graph's data: the stage dims and shows this.
  busy: { type: String, default: '' },
})
const emit = defineEmits(['select'])

const PALETTE_SIZE = 10
const MIN_CLUSTER = 3

// --- Analysis and layout (recomputed only when the data changes) ----------

const model = computed(() => {
  const nodes = props.nodes
  const index = new Map(nodes.map((n, i) => [n.id, i]))
  const links = props.edges
    .map((e) => [index.get(e.source), index.get(e.target)])
    .filter(([a, b]) => a !== undefined && b !== undefined && a !== b)
  const inDegree = new Array(nodes.length).fill(0)
  const neighbours = Array.from({ length: nodes.length }, () => new Set())
  for (const [a, b] of links) {
    inDegree[b] += 1
    neighbours[a].add(b)
    neighbours[b].add(a)
  }
  const communities = detectCommunities(nodes.length, links)
  const sizes = []
  for (const c of communities) if (c >= 0) sizes[c] = (sizes[c] || 0) + 1
  // Only clusters big enough to mean something get a colour of their own.
  const colourCount = Math.min(PALETTE_SIZE, sizes.filter((s) => s >= MIN_CLUSTER).length)
  const names = nameClusters(
    nodes.map((n) => n.title),
    communities,
    colourCount,
  )
  const clusters = names.map((name, c) => ({ index: c, name, size: sizes[c] }))
  const positions = layoutGraph(nodes.length, links, communities)
  return {
    index,
    links,
    inDegree,
    maxDegree: Math.max(1, ...inDegree),
    neighbours,
    communities,
    clusters,
    positions,
    spacing: typicalSpacing(positions.filter((_, i) => neighbours[i].size)),
    linkedCount: neighbours.filter((s) => s.size).length,
  }
})

// --- View options ----------------------------------------------------------

function stored(key, fallback) {
  try {
    return localStorage.getItem(key) ?? fallback
  } catch {
    return fallback
  }
}
function store(key, value) {
  try {
    localStorage.setItem(key, value)
  } catch {
    // Private windows may refuse storage; the choice just isn't remembered.
  }
}

const colourBy = ref(stored('rs_graph_colour', 'cluster'))
watch(colourBy, (v) => store('rs_graph_colour', v))
const showUnlinkedChoice = ref(null)
const showUnlinked = computed(() =>
  showUnlinkedChoice.value ?? (model.value.linkedCount === 0),
)
const focusCluster = ref(null)
const hovered = ref(null)

const unlinkedCount = computed(() => props.nodes.length - model.value.linkedCount)
const visible = computed(() => {
  const m = model.value
  return props.nodes
    .map((_, i) => i)
    .filter((i) => showUnlinked.value || m.neighbours[i].size)
})

// --- Viewport --------------------------------------------------------------

const wrap = ref(null)
const svg = ref(null)
const size = ref({ w: 800, h: 520 })
const view = ref({ k: 1, x: 0, y: 0 })
const fitK = ref(1)
const fullscreen = ref(false)

const zoomLimits = computed(() => ({ min: fitK.value * 0.25, max: fitK.value * 14 }))
const relZoom = computed(() => view.value.k / fitK.value)

function bounds(ids) {
  const pos = model.value.positions
  if (!ids.length) return { x0: -100, y0: -100, x1: 100, y1: 100 }
  let x0 = Infinity
  let y0 = Infinity
  let x1 = -Infinity
  let y1 = -Infinity
  for (const i of ids) {
    x0 = Math.min(x0, pos[i].x)
    y0 = Math.min(y0, pos[i].y)
    x1 = Math.max(x1, pos[i].x)
    y1 = Math.max(y1, pos[i].y)
  }
  return { x0, y0, x1, y1 }
}

function frame(ids) {
  const b = bounds(ids)
  const { w, h } = size.value
  const padX = 90
  const padY = 50
  const k = Math.min(
    (w - 2 * padX) / Math.max(b.x1 - b.x0, 1),
    (h - 2 * padY) / Math.max(b.y1 - b.y0, 1),
    4,
  )
  return {
    k,
    x: w / 2 - ((b.x0 + b.x1) / 2) * k,
    y: h / 2 - ((b.y0 + b.y1) / 2) * k,
  }
}

let animation = 0
function animateTo(target, duration = 260) {
  cancelAnimationFrame(animation)
  const start = { ...view.value }
  const t0 = performance.now()
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  if (reduce || duration <= 0) {
    view.value = target
    return
  }
  const tick = (now) => {
    const t = Math.min(1, (now - t0) / duration)
    const e = 1 - (1 - t) ** 3
    // Interpolate zoom geometrically so the motion feels even.
    const k = start.k * (target.k / start.k) ** e
    view.value = {
      k,
      x: start.x + (target.x - start.x) * e,
      y: start.y + (target.y - start.y) * e,
    }
    if (t < 1) animation = requestAnimationFrame(tick)
  }
  animation = requestAnimationFrame(tick)
}

function fit(animate = true) {
  const target = frame(visible.value)
  fitK.value = target.k
  animate ? animateTo(target) : (view.value = target)
}

function fitCluster(c) {
  const ids = visible.value.filter((i) => model.value.communities[i] === c)
  if (ids.length) animateTo(frame(ids))
}

function zoomAt(factor, sx, sy) {
  const { k, x, y } = view.value
  const next = Math.max(zoomLimits.value.min, Math.min(zoomLimits.value.max, k * factor))
  const f = next / k
  view.value = { k: next, x: sx - (sx - x) * f, y: sy - (sy - y) * f }
}

function zoomButton(factor) {
  const { w, h } = size.value
  const { k, x, y } = view.value
  const next = Math.max(zoomLimits.value.min, Math.min(zoomLimits.value.max, k * factor))
  const f = next / k
  animateTo({ k: next, x: w / 2 - (w / 2 - x) * f, y: h / 2 - (h / 2 - y) * f }, 180)
}

function localPoint(event) {
  const rect = svg.value.getBoundingClientRect()
  return { x: event.clientX - rect.left, y: event.clientY - rect.top }
}

function onWheel(event) {
  event.preventDefault()
  cancelAnimationFrame(animation)
  const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? size.value.h : 1
  const p = localPoint(event)
  // Trackpad pinches arrive as ctrl+wheel with small deltas; scale them up.
  const speed = event.ctrlKey ? 0.01 : 0.0012
  zoomAt(Math.exp(-event.deltaY * unit * speed), p.x, p.y)
}

// Pointer handling: one pointer pans, two pinch-zoom. A press that moves
// more than a few pixels is a drag, not a click.
const pointers = new Map()
let gesture = null
const dragging = ref(false)
const keyboardFocus = ref(false)
let pointed = false
function onFocus() {
  keyboardFocus.value = !pointed
  pointed = false
}

function onPointerDown(event) {
  keyboardFocus.value = false
  pointed = true
  if (event.button !== undefined && event.button !== 0) return
  cancelAnimationFrame(animation)
  pointers.set(event.pointerId, localPoint(event))
  gesture = { view: { ...view.value }, start: [...pointers.values()].map((p) => ({ ...p })), moved: false }
}

function onPointerMove(event) {
  if (!pointers.has(event.pointerId)) {
    return
  }
  pointers.set(event.pointerId, localPoint(event))
  const now = [...pointers.values()]
  if (!gesture || now.length !== gesture.start.length) {
    gesture = { view: { ...view.value }, start: now.map((p) => ({ ...p })), moved: gesture?.moved }
    return
  }
  if (now.length === 1) {
    const dx = now[0].x - gesture.start[0].x
    const dy = now[0].y - gesture.start[0].y
    if (!gesture.moved && dx * dx + dy * dy < 16) return
    if (!gesture.moved) svg.value.setPointerCapture?.(event.pointerId)
    gesture.moved = true
    dragging.value = true
    view.value = { ...gesture.view, x: gesture.view.x + dx, y: gesture.view.y + dy }
  } else if (now.length >= 2) {
    if (!gesture.moved) for (const id of pointers.keys()) svg.value.setPointerCapture?.(id)
    gesture.moved = true
    const [a0, b0] = gesture.start
    const [a1, b1] = now
    const d0 = Math.hypot(b0.x - a0.x, b0.y - a0.y) || 1
    const d1 = Math.hypot(b1.x - a1.x, b1.y - a1.y) || 1
    const m0 = { x: (a0.x + b0.x) / 2, y: (a0.y + b0.y) / 2 }
    const m1 = { x: (a1.x + b1.x) / 2, y: (a1.y + b1.y) / 2 }
    const { min, max } = zoomLimits.value
    const k = Math.max(min, Math.min(max, gesture.view.k * (d1 / d0)))
    const f = k / gesture.view.k
    view.value = {
      k,
      x: m1.x - (m0.x - gesture.view.x) * f,
      y: m1.y - (m0.y - gesture.view.y) * f,
    }
  }
}

let suppressClick = false
function onPointerUp(event) {
  pointers.delete(event.pointerId)
  if (!pointers.size) {
    suppressClick = Boolean(gesture?.moved)
    gesture = null
    dragging.value = false
  } else {
    gesture = { view: { ...view.value }, start: [...pointers.values()].map((p) => ({ ...p })), moved: true }
  }
}

function onNodeClick(i) {
  if (suppressClick) {
    suppressClick = false
    return
  }
  emit('select', props.nodes[i].id)
}

function onBackgroundClick() {
  if (suppressClick) {
    suppressClick = false
    return
  }
  focusCluster.value = null
}

function onDoubleClick(event) {
  const p = localPoint(event)
  const { k, x, y } = view.value
  const next = Math.min(zoomLimits.value.max, k * 2)
  const f = next / k
  animateTo({ k: next, x: p.x - (p.x - x) * f, y: p.y - (p.y - y) * f }, 220)
}

function onKey(event) {
  const step = 60
  const actions = {
    '+': () => zoomButton(1.4),
    '=': () => zoomButton(1.4),
    '-': () => zoomButton(1 / 1.4),
    _: () => zoomButton(1 / 1.4),
    0: () => fit(),
    ArrowLeft: () => (view.value = { ...view.value, x: view.value.x + step }),
    ArrowRight: () => (view.value = { ...view.value, x: view.value.x - step }),
    ArrowUp: () => (view.value = { ...view.value, y: view.value.y + step }),
    ArrowDown: () => (view.value = { ...view.value, y: view.value.y - step }),
    Escape: () => (focusCluster.value = null),
  }
  const action = actions[event.key]
  if (action) {
    keyboardFocus.value = true
    event.preventDefault()
    action()
  }
}

async function toggleFullscreen() {
  try {
    if (document.fullscreenElement) await document.exitFullscreen()
    else await wrap.value.requestFullscreen()
  } catch {
    // Fullscreen can be refused (iframes, some mobile browsers); stay inline.
  }
}

function onFullscreenChange() {
  fullscreen.value = document.fullscreenElement === wrap.value
}

let observer = null
let lastSize = null
onMounted(() => {
  observer = new ResizeObserver(([entry]) => {
    const { width, height } = entry.contentRect
    if (!width || !height) return
    size.value = { w: width, h: height }
    // Keep the picture framed the same way when the box changes size.
    const wasFitted = !lastSize || Math.abs(view.value.k - fitK.value) < 1e-6
    lastSize = size.value
    if (wasFitted) fit(false)
    else fitK.value = frame(visible.value).k
  })
  observer.observe(svg.value)
  svg.value.addEventListener('wheel', onWheel, { passive: false })
  document.addEventListener('fullscreenchange', onFullscreenChange)
})
onBeforeUnmount(() => {
  observer?.disconnect()
  svg.value?.removeEventListener('wheel', onWheel)
  document.removeEventListener('fullscreenchange', onFullscreenChange)
  cancelAnimationFrame(animation)
})

watch(model, () => {
  focusCluster.value = null
  hovered.value = null
  fit(false)
})
watch(showUnlinked, () => fit())

// --- Screen geometry -------------------------------------------------------

// Node size encodes citations within this set, on a square-root scale
// relative to the most-cited node. The whole scale follows how far apart
// nodes sit on screen, so zooming out shrinks circles instead of piling
// them up and zooming in grows them a little while opening space.
const sizeScale = computed(() => {
  const onScreen = model.value.spacing * view.value.k
  return Math.max(0.35, Math.min(1.7, onScreen / 38))
})

function radiusOf(i) {
  const m = model.value
  const base = 4.5 + 11 * Math.sqrt(m.inDegree[i] / m.maxDegree)
  return Math.max(2.5, base * sizeScale.value)
}

const screen = computed(() => {
  const { k, x, y } = view.value
  const pos = model.value.positions
  return pos.map((p) => ({ x: p.x * k + x, y: p.y * k + y }))
})

const highlight = computed(() => {
  if (hovered.value !== null) {
    const set = new Set(model.value.neighbours[hovered.value])
    set.add(hovered.value)
    return set
  }
  if (focusCluster.value !== null) {
    const c = focusCluster.value
    return new Set(visible.value.filter((i) => model.value.communities[i] === c))
  }
  return null
})

const renderNodes = computed(() => {
  const { w, h } = size.value
  const m = model.value
  const s = screen.value
  return visible.value
    .map((i) => {
      const r = radiusOf(i)
      const p = s[i]
      return { i, node: props.nodes[i], x: p.x, y: p.y, r, cluster: clusterOf(i) }
    })
    .filter((n) => n.x > -60 && n.x < w + 60 && n.y > -60 && n.y < h + 60)
    .sort((a, b) => m.inDegree[a.i] - m.inDegree[b.i])
})

function clusterOf(i) {
  const c = model.value.communities[i]
  return c >= 0 && c < model.value.clusters.length ? c : -1
}

const renderEdges = computed(() => {
  const m = model.value
  const s = screen.value
  const show = new Set(visible.value)
  const { w, h } = size.value
  const out = []
  m.links.forEach(([a, b], k) => {
    if (!show.has(a) || !show.has(b)) return
    const pa = s[a]
    const pb = s[b]
    if (
      (pa.x < 0 && pb.x < 0) ||
      (pa.x > w && pb.x > w) ||
      (pa.y < 0 && pb.y < 0) ||
      (pa.y > h && pb.y > h)
    ) {
      return
    }
    const dx = pb.x - pa.x
    const dy = pb.y - pa.y
    const dist = Math.hypot(dx, dy) || 1
    const trimEnd = radiusOf(b) + 2
    const trimStart = radiusOf(a)
    if (dist < trimEnd + trimStart + 2) return
    const hov = hovered.value
    const lit = hov !== null && (a === hov || b === hov)
    const inside = highlight.value ? highlight.value.has(a) && highlight.value.has(b) : true
    const ca = clusterOf(a)
    out.push({
      key: k,
      x1: pa.x + (dx / dist) * trimStart,
      y1: pa.y + (dy / dist) * trimStart,
      x2: pb.x - (dx / dist) * trimEnd,
      y2: pb.y - (dy / dist) * trimEnd,
      lit,
      dim: hov !== null ? !lit : !inside,
      cluster: colourBy.value === 'cluster' && ca >= 0 && ca === clusterOf(b) ? ca : -1,
    })
  })
  return out
})

const showArrows = computed(() => sizeScale.value > 0.6)

// Labels: longer titles as you zoom in, years once there is room, and only
// as many as fit without overlapping (most-cited first, hovered always).
function labelText(node) {
  const max = relZoom.value < 1.6 ? 26 : relZoom.value < 3.5 ? 44 : 80
  const t = node.title || 'Untitled'
  return t.length > max ? t.slice(0, max - 2).trimEnd() + '…' : t
}

const showYears = computed(() => relZoom.value >= 1.8)

// Cluster names sit above each cluster while zoomed out, so the map reads
// as topics before individual papers.
const clusterTags = computed(() => {
  if (colourBy.value !== 'cluster' || relZoom.value >= 1.6 || hovered.value !== null) return []
  const m = model.value
  const s = screen.value
  const shown = new Set(visible.value)
  return m.clusters
    .filter((c) => focusCluster.value === null || focusCluster.value === c.index)
    .map((c) => {
      let x0 = Infinity
      let x1 = -Infinity
      let top = Infinity
      for (let i = 0; i < m.communities.length; i++) {
        if (m.communities[i] !== c.index || !shown.has(i)) continue
        x0 = Math.min(x0, s[i].x)
        x1 = Math.max(x1, s[i].x)
        top = Math.min(top, s[i].y - radiusOf(i))
      }
      if (!c.name || top === Infinity) return null
      const width = c.name.length * 7.4 + 8
      const x = (x0 + x1) / 2
      const y = Math.max(16, top - 10)
      return {
        index: `cluster-${c.index}`,
        cluster: c.index,
        text: c.name,
        x,
        y,
        overCircles: true,
        box: { x0: x - width / 2, x1: x + width / 2, y0: y - 13, y1: y + 4 },
      }
    })
    .filter(Boolean)
})

const placement = computed(() => {
  const m = model.value
  const hl = highlight.value
  const nodes = renderNodes.value
  const candidates = nodes
    .map((n) => {
      const text = labelText(n.node)
      const width = text.length * 6.3 + 6
      const height = 15 + (showYears.value && n.node.year ? 13 : 0)
      const top = n.y + n.r + 3
      return {
        index: n.i,
        text,
        x: n.x,
        y: top + 11,
        force: n.i === hovered.value,
        priority:
          (n.i === hovered.value ? 1e9 : 0) +
          (hl && hl.has(n.i) ? 1e6 : 0) +
          m.inDegree[n.i] * 1000 +
          Math.min(999, n.node.cited_by_count || 0),
        box: { x0: n.x - width / 2, x1: n.x + width / 2, y0: top, y1: top + height },
      }
    })
    .filter((c) => !hl || hl.has(c.index))
    .sort((a, b) => b.priority - a.priority || a.index - b.index)
  const circles = nodes.map((n) => ({ x: n.x, y: n.y, r: n.r, index: n.i }))
  const tags = clusterTags.value
  const shown = placeLabels([...tags, ...candidates], circles)
  return {
    tags: tags.filter((t) => shown.has(t.index)),
    labels: candidates.filter((c) => shown.has(c.index)),
  }
})
const labels = computed(() => placement.value.labels)
const visibleTags = computed(() => placement.value.tags)

const hiddenLabelCount = computed(() => renderNodes.value.length - labels.value.length)

function nodeClass(n) {
  const hl = highlight.value
  return {
    retracted: n.node.retracted,
    dim: hl && !hl.has(n.i),
    hover: hovered.value === n.i,
    [`status-${n.node.reading_status}`]: colourBy.value === 'status',
    [`cl-${n.cluster}`]: colourBy.value === 'cluster' && n.cluster >= 0,
  }
}

function toggleCluster(c) {
  if (focusCluster.value === c) {
    focusCluster.value = null
    fit()
  } else {
    focusCluster.value = c
    fitCluster(c)
  }
}

function tooltip(n) {
  const node = n.node
  const cluster = n.cluster >= 0 ? model.value.clusters[n.cluster] : null
  return [
    `${node.title}${node.year ? ` (${node.year})` : ''}`,
    `Cited by ${model.value.inDegree[n.i]} here`,
    node.cited_by_count != null ? `${node.cited_by_count} citations (OpenAlex)` : '',
    cluster && cluster.name ? `Cluster: ${cluster.name}` : '',
    node.retracted ? 'Marked as retracted — verify before citing' : '',
  ]
    .filter(Boolean)
    .join('\n')
}
</script>

<template>
  <div ref="wrap" class="graph-wrap card" :class="{ fullscreen }">
    <div class="graph-head">
      <div class="seg" role="group" aria-label="Colour nodes by">
        <button :class="{ active: colourBy === 'cluster' }" @click="colourBy = 'cluster'">Clusters</button>
        <button :class="{ active: colourBy === 'status' }" @click="colourBy = 'status'">Reading status</button>
      </div>
      <label v-if="unlinkedCount && model.linkedCount" class="small unlinked-toggle">
        <input type="checkbox" :checked="showUnlinked" @change="showUnlinkedChoice = $event.target.checked" />
        Show {{ unlinkedCount }} unlinked
      </label>
      <span class="small muted head-note">
        {{ visible.length }} papers · {{ model.links.length }} links
      </span>
    </div>

    <div class="stage">
      <div v-if="busy" class="stage-busy" role="status">
        <div class="busy-card">
          <span class="busy-ring" aria-hidden="true"></span>
          <strong>{{ busy }}</strong>
          <span class="small">This can take a few minutes. You can leave this page; it carries on.</span>
        </div>
      </div>
      <svg
        ref="svg"
        class="graph"
        :class="{ dragging, kbd: keyboardFocus }"
        role="img"
        tabindex="0"
        :aria-label="`Citation graph of ${visible.length} papers. Scroll or pinch to zoom, drag to pan, plus, minus and zero keys to zoom and fit.`"
        @pointerdown="onPointerDown"
        @pointermove="onPointerMove"
        @pointerup="onPointerUp"
        @pointercancel="onPointerUp"
        @click.self="onBackgroundClick"
        @dblclick.self="onDoubleClick"
        @keydown="onKey"
        @focus="onFocus"
        @blur="keyboardFocus = false"
      >
        <defs>
          <marker id="rs-arrow" viewBox="0 0 10 10" refX="9" refY="5"
            markerWidth="6" markerHeight="6" markerUnits="userSpaceOnUse" orient="auto">
            <path d="M 0 1 L 9 5 L 0 9 z" class="arrow-head" />
          </marker>
          <marker id="rs-arrow-lit" viewBox="0 0 10 10" refX="9" refY="5"
            markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto">
            <path d="M 0 1 L 9 5 L 0 9 z" class="arrow-head lit" />
          </marker>
        </defs>
        <g class="edges">
          <line
            v-for="e in renderEdges" :key="e.key"
            :x1="e.x1" :y1="e.y1" :x2="e.x2" :y2="e.y2"
            class="edge" :class="[{ lit: e.lit, dim: e.dim }, e.cluster >= 0 ? `ecl-${e.cluster}` : '']"
            :marker-end="e.lit ? 'url(#rs-arrow-lit)' : showArrows ? 'url(#rs-arrow)' : null"
          />
        </g>
        <g
          v-for="n in renderNodes" :key="n.i"
          class="node" :class="nodeClass(n)"
          :transform="`translate(${n.x}, ${n.y})`"
          @click.stop="onNodeClick(n.i)"
          @pointerenter="hovered = n.i"
          @pointerleave="hovered === n.i && (hovered = null)"
        >
          <circle :r="n.r + 6" class="hit" />
          <circle :r="n.r" class="dot-shape" />
          <title>{{ tooltip(n) }}</title>
          <text v-if="n.node.retracted && n.r > 5" :y="-n.r - 5" text-anchor="middle" class="retracted-mark">⚠</text>
        </g>
        <g class="labels" aria-hidden="true">
          <text v-for="t in visibleTags" :key="t.index" :x="t.x" :y="t.y" text-anchor="middle"
                class="cluster-tag" :class="`tcl-${t.cluster}`">{{ t.text }}</text>
          <text v-for="l in labels" :key="l.index" :x="l.x" :y="l.y" text-anchor="middle"
                class="label" :class="{ strong: l.index === hovered }">
            {{ l.text }}
            <tspan v-if="showYears && nodes[l.index].year" :x="l.x" dy="13" class="year">{{ nodes[l.index].year }}</tspan>
          </text>
        </g>
      </svg>

      <div class="controls">
        <button class="ctl" title="Zoom in (+)" aria-label="Zoom in" @click="zoomButton(1.5)">+</button>
        <button class="ctl" title="Zoom out (−)" aria-label="Zoom out" @click="zoomButton(1 / 1.5)">−</button>
        <button class="ctl" title="Fit to view (0)" aria-label="Fit to view" @click="fit()">⤢</button>
        <button class="ctl" :title="fullscreen ? 'Exit full screen' : 'Full screen'"
                :aria-label="fullscreen ? 'Exit full screen' : 'Full screen'" @click="toggleFullscreen">
          {{ fullscreen ? '✕' : '⛶' }}
        </button>
      </div>
      <div class="zoom-note small muted">
        {{ Math.round(relZoom * 100) }}%<template v-if="hiddenLabelCount > 0"> · zoom in for {{ hiddenLabelCount }} more {{ hiddenLabelCount === 1 ? 'label' : 'labels' }}</template>
      </div>
    </div>

    <div class="legend small">
      <template v-if="colourBy === 'cluster'">
        <button
          v-for="c in model.clusters" :key="c.index"
          class="cluster-chip" :class="{ active: focusCluster === c.index, faded: focusCluster !== null && focusCluster !== c.index }"
          :title="`${c.size} papers — click to focus`"
          @click="toggleCluster(c.index)"
        >
          <span class="swatch" :class="`cl-${c.index}`"></span>
          {{ c.name || `Cluster ${c.index + 1}` }}
          <span class="muted">{{ c.size }}</span>
        </button>
        <span v-if="!model.clusters.length" class="muted">No clusters yet — they appear once papers cite each other.</span>
        <span v-else class="muted"><span class="swatch"></span> other</span>
      </template>
      <template v-else>
        <span><span class="dot"></span> inbox</span>
        <span><span class="dot reading"></span> reading</span>
        <span><span class="dot read"></span> read</span>
      </template>
      <span><span class="dot retracted-dot"></span> retracted</span>
      <span class="legend-note muted">
        arrows point at the cited paper · size = citations within this set · scroll to zoom, drag to pan
      </span>
    </div>
  </div>
</template>

<style scoped>
.graph-wrap { padding: 0; overflow: hidden; display: flex; flex-direction: column; }
.graph-wrap.fullscreen { border-radius: 0; height: 100vh; background: var(--surface); }

.graph-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
}
.head-note { margin-left: auto; }
.unlinked-toggle { white-space: nowrap; display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }

.seg { display: inline-flex; border: 1px solid var(--border-strong); border-radius: var(--radius-sm); overflow: hidden; }
.seg button {
  border: 0;
  background: transparent;
  color: var(--text-2);
  padding: 4px 10px;
  font: inherit;
  font-size: 12.5px;
  cursor: pointer;
}
.seg button + button { border-left: 1px solid var(--border-strong); }
.seg button.active { background: var(--surface-2); color: var(--text); font-weight: 600; }

.stage { position: relative; overflow: hidden; height: min(72vh, 680px); min-height: 380px; }
.fullscreen .stage { flex: 1; height: auto; }
.stage-busy {
  position: absolute; inset: 0; z-index: 4;
  display: flex; align-items: center; justify-content: center; padding: 16px;
  background: color-mix(in srgb, var(--bg) 78%, transparent);
}
.busy-card {
  display: flex; flex-direction: column; align-items: center; gap: 10px;
  max-width: 320px; padding: 22px 24px; text-align: center; color: var(--text);
  background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius);
  box-shadow: var(--shadow-lg);
}
.busy-card .small { color: var(--text-2); }
.busy-ring {
  width: 34px; height: 34px; border-radius: 50%;
  border: 3px solid var(--border-strong); border-top-color: var(--accent);
  animation: busy-turn 0.9s linear infinite;
}
@keyframes busy-turn { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) {
  .busy-ring { animation-duration: 4s; }
}
.graph {
  width: 100%;
  height: 100%;
  display: block;
  overflow: hidden;
  touch-action: none;
  cursor: grab;
  user-select: none;
  -webkit-user-select: none;
}
.graph.dragging { cursor: grabbing; }
.graph:focus { outline: none; }
.graph.kbd:focus { outline: 2px solid var(--accent); outline-offset: -2px; }

.edge { stroke: var(--border-strong); stroke-width: 1; opacity: 0.7; transition: opacity 0.12s; }
.edge.dim { opacity: 0.12; }
.edge.lit { stroke: var(--text-2); stroke-width: 1.8; opacity: 1; }
.arrow-head { fill: var(--border-strong); }
.arrow-head.lit { fill: var(--text-2); }

.node { cursor: pointer; transition: opacity 0.12s; }
.node .hit { fill: transparent; }
.node .dot-shape {
  fill: var(--text-3);
  stroke: var(--surface);
  stroke-width: 1.5;
}
.node.hover .dot-shape { stroke: var(--text); stroke-width: 2; }
.node.dim { opacity: 0.2; }
.node.status-reading .dot-shape { fill: var(--reading); }
.node.status-read .dot-shape { fill: var(--read); }
.node.retracted .dot-shape { stroke: var(--danger); stroke-width: 2.5; }
.retracted-mark { font-size: 12px; fill: var(--danger); pointer-events: none; }

.label {
  font-size: 11.5px;
  font-weight: 550;
  fill: var(--text);
  paint-order: stroke;
  stroke: var(--surface);
  stroke-width: 3px;
  stroke-linejoin: round;
  pointer-events: none;
}
.label.strong { font-weight: 700; }
.cluster-tag {
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.01em;
  paint-order: stroke;
  stroke: var(--surface);
  stroke-width: 4px;
  stroke-linejoin: round;
  fill: var(--text-2);
}
.year { font-size: 10.5px; font-weight: 400; fill: var(--text-2); }

.controls {
  position: absolute;
  top: 10px;
  right: 10px;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-sm);
  background: var(--surface);
  overflow: hidden;
  box-shadow: 0 1px 3px rgb(0 0 0 / 0.08);
}
.ctl {
  width: 32px;
  height: 32px;
  border: 0;
  background: transparent;
  color: var(--text);
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
}
.ctl + .ctl { border-top: 1px solid var(--border); }
.ctl:hover { background: var(--surface-2); }
.zoom-note {
  position: absolute;
  left: 10px;
  bottom: 8px;
  pointer-events: none;
  background: color-mix(in srgb, var(--surface) 80%, transparent);
  padding: 1px 6px;
  border-radius: 6px;
}

.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  align-items: center;
  padding: 8px 10px;
  border-top: 1px solid var(--border);
}
.legend > span { display: inline-flex; align-items: center; gap: 6px; }
.legend-note { margin-left: auto; }
.cluster-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--border);
  background: transparent;
  color: var(--text);
  border-radius: 999px;
  padding: 2px 9px 2px 6px;
  font: inherit;
  cursor: pointer;
}
.cluster-chip:hover { border-color: var(--border-strong); }
.cluster-chip.active { border-color: var(--text-2); background: var(--surface-2); }
.cluster-chip.faded { opacity: 0.5; }
.swatch {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--text-3);
}
.dot.retracted-dot { background: transparent; border: 2px solid var(--danger); width: 10px; height: 10px; }

.cl-0.swatch, .cl-0 .dot-shape { background: var(--cluster-0); fill: var(--cluster-0); }
.cl-1.swatch, .cl-1 .dot-shape { background: var(--cluster-1); fill: var(--cluster-1); }
.cl-2.swatch, .cl-2 .dot-shape { background: var(--cluster-2); fill: var(--cluster-2); }
.cl-3.swatch, .cl-3 .dot-shape { background: var(--cluster-3); fill: var(--cluster-3); }
.cl-4.swatch, .cl-4 .dot-shape { background: var(--cluster-4); fill: var(--cluster-4); }
.cl-5.swatch, .cl-5 .dot-shape { background: var(--cluster-5); fill: var(--cluster-5); }
.cl-6.swatch, .cl-6 .dot-shape { background: var(--cluster-6); fill: var(--cluster-6); }
.cl-7.swatch, .cl-7 .dot-shape { background: var(--cluster-7); fill: var(--cluster-7); }
.cl-8.swatch, .cl-8 .dot-shape { background: var(--cluster-8); fill: var(--cluster-8); }
.cl-9.swatch, .cl-9 .dot-shape { background: var(--cluster-9); fill: var(--cluster-9); }
.tcl-0 { fill: var(--cluster-0); }
.tcl-1 { fill: var(--cluster-1); }
.tcl-2 { fill: var(--cluster-2); }
.tcl-3 { fill: var(--cluster-3); }
.tcl-4 { fill: var(--cluster-4); }
.tcl-5 { fill: var(--cluster-5); }
.tcl-6 { fill: var(--cluster-6); }
.tcl-7 { fill: var(--cluster-7); }
.tcl-8 { fill: var(--cluster-8); }
.tcl-9 { fill: var(--cluster-9); }
.edge.ecl-0 { stroke: var(--cluster-0); }
.edge.ecl-1 { stroke: var(--cluster-1); }
.edge.ecl-2 { stroke: var(--cluster-2); }
.edge.ecl-3 { stroke: var(--cluster-3); }
.edge.ecl-4 { stroke: var(--cluster-4); }
.edge.ecl-5 { stroke: var(--cluster-5); }
.edge.ecl-6 { stroke: var(--cluster-6); }
.edge.ecl-7 { stroke: var(--cluster-7); }
.edge.ecl-8 { stroke: var(--cluster-8); }
.edge.ecl-9 { stroke: var(--cluster-9); }
.edge[class*='ecl-'] { opacity: 0.45; }
.edge[class*='ecl-'].dim { opacity: 0.1; }
.edge[class*='ecl-'].lit { stroke: var(--text-2); opacity: 1; }

@media (max-width: 640px) {
  .stage { height: 62vh; min-height: 320px; }
  .legend-note { margin-left: 0; }
}
</style>

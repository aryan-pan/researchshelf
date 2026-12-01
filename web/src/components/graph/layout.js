// Graph analysis and layout for the citation graph: community detection
// (Louvain), a cluster-aware force layout, cluster names from titles, and
// screen-space label placement. Pure functions, deterministic for a given
// input order.

// --- Communities -----------------------------------------------------------

// Louvain modularity clustering over the undirected version of the graph.
// Returns a community index per node, numbered by community size (largest
// first); nodes without links get -1.
export function detectCommunities(count, links) {
  const degree = new Array(count).fill(0)
  const adj = Array.from({ length: count }, () => new Map())
  for (const [a, b] of links) {
    if (a === b) continue
    adj[a].set(b, (adj[a].get(b) || 0) + 1)
    adj[b].set(a, (adj[b].get(a) || 0) + 1)
    degree[a] += 1
    degree[b] += 1
  }

  // membership[i] = community of original node i across aggregation levels.
  let membership = Array.from({ length: count }, (_, i) => i)
  let graphAdj = adj
  let size = count
  for (let level = 0; level < 10; level++) {
    const { community, moved } = localMoving(graphAdj, size)
    if (!moved) break
    const renumber = new Map()
    for (const c of community) if (!renumber.has(c)) renumber.set(c, renumber.size)
    membership = membership.map((m) => renumber.get(community[m]))
    const next = Array.from({ length: renumber.size }, () => new Map())
    for (let i = 0; i < size; i++) {
      const ci = renumber.get(community[i])
      for (const [j, w] of graphAdj[i]) {
        const cj = renumber.get(community[j])
        next[ci].set(cj, (next[ci].get(cj) || 0) + w)
      }
    }
    graphAdj = next
    size = renumber.size
  }

  const members = new Map()
  membership.forEach((c, i) => {
    if (!degree[i]) return
    if (!members.has(c)) members.set(c, [])
    members.get(c).push(i)
  })
  const ordered = [...members.values()].sort((a, b) => b.length - a.length || a[0] - b[0])
  const result = new Array(count).fill(-1)
  ordered.forEach((group, index) => {
    for (const i of group) result[i] = index
  })
  return result
}

function localMoving(adj, size) {
  // Self-loops (from aggregation) count twice toward a node's strength.
  const strength = adj.map((nbrs, i) => {
    let s = 0
    for (const [j, w] of nbrs) s += j === i ? 2 * w : w
    return s
  })
  const total = strength.reduce((a, b) => a + b, 0)
  const community = Array.from({ length: size }, (_, i) => i)
  if (!total) return { community, moved: false }
  const communityStrength = strength.slice()
  let moved = false
  for (let pass = 0; pass < 20; pass++) {
    let changed = false
    for (let i = 0; i < size; i++) {
      const own = community[i]
      const weights = new Map()
      for (const [j, w] of adj[i]) {
        if (j === i) continue
        weights.set(community[j], (weights.get(community[j]) || 0) + w)
      }
      communityStrength[own] -= strength[i]
      let best = own
      let bestGain = (weights.get(own) || 0) - (communityStrength[own] * strength[i]) / total
      for (const [c, w] of weights) {
        const gain = w - (communityStrength[c] * strength[i]) / total
        if (gain > bestGain + 1e-12) {
          best = c
          bestGain = gain
        }
      }
      communityStrength[best] += strength[i]
      if (best !== own) {
        community[i] = best
        changed = true
        moved = true
      }
    }
    if (!changed) break
  }
  return { community, moved }
}

// --- Cluster names ---------------------------------------------------------

const STOPWORDS = new Set(
  `a an and are as at be by for from in into is it its of on or the to with via
  using use towards toward based new approach approaches study analysis method
  methods model models paper review survey we our their under over through than
  between within without vs versus can how what when why which large small
  efficient learning deep neural network networks system systems`
    .split(/\s+/)
    .filter(Boolean),
)

function titleTerms(title) {
  return [
    ...new Set(
      (title || '')
        .toLowerCase()
        .replace(/[^a-z0-9\s-]/g, ' ')
        .split(/[\s-]+/)
        .filter((w) => w.length > 2 && !STOPWORDS.has(w) && !/^\d+$/.test(w)),
    ),
  ]
}

// Two words that set each cluster apart from the rest of the graph, scored
// by in-cluster document frequency weighted by inverse overall frequency.
export function nameClusters(titles, communities, clusterCount) {
  const termsPer = titles.map(titleTerms)
  const overall = new Map()
  for (const terms of termsPer) for (const t of terms) overall.set(t, (overall.get(t) || 0) + 1)
  const n = titles.length
  const names = []
  for (let c = 0; c < clusterCount; c++) {
    const counts = new Map()
    let size = 0
    termsPer.forEach((terms, i) => {
      if (communities[i] !== c) return
      size += 1
      for (const t of terms) counts.set(t, (counts.get(t) || 0) + 1)
    })
    const scored = [...counts]
      .filter(([, k]) => k >= 2 || size <= 2)
      .map(([t, k]) => [t, (k / size) * Math.log(1 + n / overall.get(t))])
      .sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1))
    names.push(scored.slice(0, 2).map(([t]) => t).join(' · '))
  }
  return names
}

// --- Layout ----------------------------------------------------------------

// Force layout in world units. Linked nodes are simulated together, pulled
// toward their cluster's centre; unlinked nodes are laid out on a grid to
// the side so they do not crowd the structure.
export function layoutGraph(count, links, communities) {
  const positions = Array.from({ length: count }, () => ({ x: 0, y: 0 }))
  const linked = []
  const loose = []
  for (let i = 0; i < count; i++) (communities[i] >= 0 ? linked : loose).push(i)

  if (linked.length) simulate(linked, links, communities, positions)

  if (loose.length) {
    let maxX = 0
    let minY = 0
    let rows = Math.ceil(Math.sqrt(loose.length / 1.6))
    const gap = 70
    if (linked.length) {
      maxX = Math.max(...linked.map((i) => positions[i].x))
      minY = Math.min(...linked.map((i) => positions[i].y))
      const maxY = Math.max(...linked.map((i) => positions[i].y))
      // As tall as the linked part, so the two sit side by side compactly.
      rows = Math.max(1, Math.floor((maxY - minY) / gap) + 1)
    }
    const cols = Math.max(1, Math.ceil(loose.length / rows))
    const startX = linked.length ? maxX + 160 : 0
    loose.forEach((i, k) => {
      positions[i].x = startX + (k % cols) * gap * 1.6
      positions[i].y = minY + Math.floor(k / cols) * gap
    })
  }
  return positions
}

function simulate(ids, links, communities, positions) {
  const n = ids.length
  const local = new Map(ids.map((id, k) => [id, k]))
  const clusterIds = [...new Set(ids.map((i) => communities[i]))].sort((a, b) => a - b)
  const clusterCount = clusterIds.length

  // Seed each cluster around its own centre on a sunflower spiral, so the
  // simulation starts close to a grouped arrangement.
  const centres = new Map()
  clusterIds.forEach((c, k) => {
    const r = 260 * Math.sqrt(k)
    centres.set(c, { x: Math.cos(k * 2.399963) * r, y: Math.sin(k * 2.399963) * r })
  })
  const seen = new Map()
  const p = ids.map((id) => {
    const c = communities[id]
    const k = seen.get(c) || 0
    seen.set(c, k + 1)
    const centre = centres.get(c)
    const r = 18 * Math.sqrt(k)
    return {
      x: centre.x + Math.cos(k * 2.399963) * r,
      y: centre.y + Math.sin(k * 2.399963) * r,
      vx: 0,
      vy: 0,
      c,
    }
  })
  const springs = links
    .map(([a, b]) => [local.get(a), local.get(b)])
    .filter(([a, b]) => a !== undefined && b !== undefined && a !== b)
  const degree = new Array(n).fill(0)
  for (const [a, b] of springs) {
    degree[a] += 1
    degree[b] += 1
  }

  const REPULSION = 2600
  const SPRING_LENGTH = 70
  const steps = n > 600 ? 160 : n > 250 ? 220 : 320
  const cutoffSq = n > 300 ? 420 * 420 : Infinity
  const cell = 420
  for (let step = 0; step < steps; step++) {
    const cooling = 1 - step / steps
    if (cutoffSq === Infinity) {
      for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) repel(p[i], p[j], REPULSION)
    } else {
      // Grid buckets: only nearby nodes repel each other on large graphs.
      const grid = new Map()
      p.forEach((q, i) => {
        const key = `${Math.floor(q.x / cell)},${Math.floor(q.y / cell)}`
        if (!grid.has(key)) grid.set(key, [])
        grid.get(key).push(i)
      })
      p.forEach((q, i) => {
        const gx = Math.floor(q.x / cell)
        const gy = Math.floor(q.y / cell)
        for (let dx = -1; dx <= 1; dx++) {
          for (let dy = -1; dy <= 1; dy++) {
            for (const j of grid.get(`${gx + dx},${gy + dy}`) || []) {
              if (j > i) repel(q, p[j], REPULSION, cutoffSq)
            }
          }
        }
      })
    }
    for (const [a, b] of springs) {
      let dx = p[b].x - p[a].x
      let dy = p[b].y - p[a].y
      const dist = Math.sqrt(dx * dx + dy * dy) || 1
      const same = p[a].c === p[b].c
      const force = (dist - SPRING_LENGTH) * (same ? 0.05 : 0.012)
      dx /= dist
      dy /= dist
      // Hubs move less, so their many neighbours arrange around them.
      p[a].vx += (force * dx) / Math.sqrt(degree[a])
      p[a].vy += (force * dy) / Math.sqrt(degree[a])
      p[b].vx -= (force * dx) / Math.sqrt(degree[b])
      p[b].vy -= (force * dy) / Math.sqrt(degree[b])
    }
    // Cluster cohesion and a weak pull to the origin.
    const sums = new Map()
    for (const q of p) {
      const s = sums.get(q.c) || { x: 0, y: 0, k: 0 }
      s.x += q.x
      s.y += q.y
      s.k += 1
      sums.set(q.c, s)
    }
    for (const q of p) {
      const s = sums.get(q.c)
      if (clusterCount > 1 && s.k > 1) {
        q.vx += (s.x / s.k - q.x) * 0.02
        q.vy += (s.y / s.k - q.y) * 0.02
      }
      q.vx -= q.x * 0.004
      q.vy -= q.y * 0.004
    }
    for (const q of p) {
      const speed = Math.sqrt(q.vx * q.vx + q.vy * q.vy)
      const limit = 40 * cooling + 1
      const scale = speed > limit ? limit / speed : 1
      q.x += q.vx * scale
      q.y += q.vy * scale
      q.vx *= 0.5
      q.vy *= 0.5
    }
  }
  ids.forEach((id, k) => {
    positions[id].x = p[k].x
    positions[id].y = p[k].y
  })
}

function repel(a, b, strength, cutoffSq = Infinity) {
  let dx = b.x - a.x
  let dy = b.y - a.y
  let distSq = dx * dx + dy * dy
  if (distSq > cutoffSq) return
  if (distSq < 0.01) {
    dx = 0.1
    dy = 0.1
    distSq = 0.02
  }
  const dist = Math.sqrt(distSq)
  const force = strength / Math.max(distSq, 100)
  dx /= dist
  dy /= dist
  a.vx -= force * dx
  a.vy -= force * dy
  b.vx += force * dx
  b.vy += force * dy
}

// Median distance from each node to its nearest neighbour, in world units.
export function typicalSpacing(positions) {
  const n = positions.length
  if (n < 2) return 100
  const sample = n > 400 ? positions.filter((_, i) => i % Math.ceil(n / 400) === 0) : positions
  const nearest = sample.map((a) => {
    let best = Infinity
    for (const b of positions) {
      if (a === b) continue
      const d = (a.x - b.x) ** 2 + (a.y - b.y) ** 2
      if (d < best) best = d
    }
    return Math.sqrt(best)
  })
  nearest.sort((a, b) => a - b)
  return nearest[Math.floor(nearest.length / 2)] || 100
}

// --- Labels ----------------------------------------------------------------

// Greedy label placement in screen space: candidates arrive in priority
// order and a label is kept only if its box overlaps no kept label and no
// other node's circle (`overCircles` candidates only avoid other labels;
// `force` keeps a label regardless). Returns the indices that get a label.
export function placeLabels(candidates, circles) {
  const kept = []
  const shown = new Set()
  const cell = 60
  const grid = new Map()
  const cellsFor = (box) => {
    const keys = []
    for (let gx = Math.floor(box.x0 / cell); gx <= Math.floor(box.x1 / cell); gx++) {
      for (let gy = Math.floor(box.y0 / cell); gy <= Math.floor(box.y1 / cell); gy++) {
        keys.push(`${gx},${gy}`)
      }
    }
    return keys
  }
  const circleGrid = new Map()
  for (const c of circles) {
    for (const key of cellsFor({ x0: c.x - c.r, x1: c.x + c.r, y0: c.y - c.r, y1: c.y + c.r })) {
      if (!circleGrid.has(key)) circleGrid.set(key, [])
      circleGrid.get(key).push(c)
    }
  }
  for (const cand of candidates) {
    const box = cand.box
    const keys = cellsFor(box)
    let clash = false
    for (const key of keys) {
      for (const other of grid.get(key) || []) {
        if (box.x0 < other.x1 && box.x1 > other.x0 && box.y0 < other.y1 && box.y1 > other.y0) {
          clash = true
          break
        }
      }
      if (clash || cand.overCircles) break
      for (const c of circleGrid.get(key) || []) {
        if (c.index === cand.index) continue
        const nx = Math.max(box.x0, Math.min(c.x, box.x1))
        const ny = Math.max(box.y0, Math.min(c.y, box.y1))
        if ((nx - c.x) ** 2 + (ny - c.y) ** 2 < c.r * c.r) {
          clash = true
          break
        }
      }
      if (clash) break
    }
    if (clash && !cand.force) continue
    kept.push(box)
    for (const key of keys) {
      if (!grid.has(key)) grid.set(key, [])
      grid.get(key).push(box)
    }
    shown.add(cand.index)
  }
  return shown
}

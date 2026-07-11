<script setup>
import { computed } from 'vue'

const props = defineProps({
  stats: { type: Object, required: true },
})

const CHART_H = 84
const BAR_W = 22
const GAP = 6

const years = computed(() => {
  const data = props.stats.papers_by_year
  if (!data.length) return []
  // Fill gaps so the time axis is honest.
  const byYear = Object.fromEntries(data.map((d) => [d.year, d.count]))
  const first = data[0].year
  const last = data[data.length - 1].year
  const filled = []
  for (let y = first; y <= last; y++) filled.push({ year: y, count: byYear[y] || 0 })
  return filled.slice(-14)
})

const maxCount = computed(() => Math.max(1, ...years.value.map((d) => d.count)))
const chartWidth = computed(() => years.value.length * (BAR_W + GAP) - GAP)

function barHeight(count) {
  return count === 0 ? 0 : Math.max(3, (count / maxCount.value) * (CHART_H - 6))
}
</script>

<template>
  <div class="insights card">
    <div class="tiles">
      <div class="tile-stat">
        <span class="stat-value display">{{ stats.paper_count }}</span>
        <span class="stat-label">papers</span>
      </div>
      <div class="tile-stat">
        <span class="stat-value display">{{ stats.reading.read }}</span>
        <span class="stat-label">read</span>
      </div>
      <div class="tile-stat">
        <span class="stat-value display">{{ stats.reading.reading }}</span>
        <span class="stat-label">reading</span>
      </div>
      <div class="tile-stat">
        <span class="stat-value display">{{ stats.reading.unread }}</span>
        <span class="stat-label">in inbox</span>
      </div>
    </div>

    <div v-if="years.length > 1" class="chart-block">
      <span class="chart-title">Papers by year</span>
      <svg
        :viewBox="`0 0 ${chartWidth} ${CHART_H + 18}`"
        :style="{ width: chartWidth + 'px' }"
        class="year-chart" role="img" aria-label="Papers per publication year"
      >
        <g v-for="(d, i) in years" :key="d.year">
          <rect
            :x="i * (BAR_W + GAP)" :y="CHART_H - barHeight(d.count)"
            :width="BAR_W" :height="barHeight(d.count)"
            rx="3" class="bar" :class="{ empty: d.count === 0 }"
          >
            <title>{{ d.year }}: {{ d.count }} paper{{ d.count === 1 ? '' : 's' }}</title>
          </rect>
          <text
            v-if="years.length <= 8 || i % 2 === (years.length - 1) % 2"
            :x="i * (BAR_W + GAP) + BAR_W / 2" :y="CHART_H + 13"
            text-anchor="middle" class="axis-label"
          >’{{ String(d.year).slice(2) }}</text>
        </g>
      </svg>
    </div>

    <div class="top-lists">
      <div v-if="stats.top_venues.length">
        <span class="chart-title">Top venues</span>
        <ol class="top-list">
          <li v-for="v in stats.top_venues.slice(0, 3)" :key="v.name">
            <span class="top-name">{{ v.name }}</span>
            <span class="muted">{{ v.count }}</span>
          </li>
        </ol>
      </div>
      <div v-if="stats.top_authors.length">
        <span class="chart-title">Top authors</span>
        <ol class="top-list">
          <li v-for="a in stats.top_authors.slice(0, 3)" :key="a.name">
            <span class="top-name">{{ a.name }}</span>
            <span class="muted">{{ a.count }}</span>
          </li>
        </ol>
      </div>
    </div>
  </div>
</template>

<style scoped>
.insights {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: clamp(18px, 4vw, 44px);
  padding: 16px 20px;
  margin-bottom: 16px;
}

.tiles { display: flex; gap: clamp(14px, 3vw, 30px); }
.tile-stat { display: flex; flex-direction: column; min-width: 52px; }
.stat-value { font-size: 26px; line-height: 1.1; }
.stat-label { font-size: 12px; color: var(--text-2); }

.chart-title {
  display: block;
  font-size: 11.5px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-2);
  font-weight: 650;
  margin-bottom: 6px;
}

.year-chart { display: block; max-width: 100%; height: auto; }
.bar { fill: var(--accent); }
.bar.empty { fill: var(--border); }
.bar:hover { opacity: 0.8; }
.axis-label { font-size: 10px; fill: var(--text-3); font-family: var(--font-ui); }

.top-lists { display: flex; gap: clamp(18px, 3vw, 40px); }
.top-list {
  list-style: none;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 13px;
}
.top-list li { display: flex; gap: 10px; justify-content: space-between; }
.top-name {
  max-width: 170px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>

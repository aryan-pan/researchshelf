<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { api } from '../api.js'
import { prefs } from '../prefs.js'

const data = ref(null)
const goal = computed(() => prefs.value.reading_goal_per_week || 0)
const pct = computed(() => (data.value && goal.value ? Math.min(100, (100 * data.value.read_this_week) / goal.value) : 0))
const peak = computed(() => Math.max(goal.value, ...(data.value?.weeks || []).map((w) => w.read), 1))

async function load() {
  data.value = goal.value ? await api('/api/me/reading-goal').catch(() => null) : null
}
onMounted(load)
watch(goal, load)
</script>

<template>
  <section v-if="goal && data" class="goal card" aria-label="Weekly reading goal">
    <div class="goal-main">
      <p class="goal-text">
        <strong>{{ data.read_this_week }}</strong> of {{ goal }} {{ goal === 1 ? 'paper' : 'papers' }} read this week
        <span v-if="data.read_this_week >= goal" class="done">— goal met ✓</span>
      </p>
      <div class="bar" role="progressbar" :aria-valuenow="data.read_this_week" aria-valuemin="0" :aria-valuemax="goal">
        <span :style="{ width: `${pct}%` }"></span>
      </div>
    </div>
    <div class="weeks" aria-hidden="true" title="The last eight weeks">
      <span v-for="w in data.weeks" :key="w.week_start" class="wk" :class="{ met: w.read >= goal }"
        :style="{ height: `${Math.max(3, (28 * w.read) / peak)}px` }" :title="`Week of ${w.week_start}: ${w.read}`"></span>
    </div>
    <router-link to="/settings/reader" class="small muted change">Change</router-link>
  </section>
</template>

<style scoped>
.goal { display: flex; align-items: center; gap: 18px; padding: 12px 16px; margin-bottom: 20px; flex-wrap: wrap; }
.goal-main { flex: 1; min-width: 200px; }
.goal-text { margin: 0 0 6px; }
.done { color: var(--success, #2f9e44); font-weight: 600; }
.bar { height: 8px; border-radius: 999px; background: var(--surface-2); overflow: hidden; }
.bar span { display: block; height: 100%; background: var(--accent); border-radius: inherit; transition: width 0.3s; }
.weeks { display: flex; align-items: flex-end; gap: 3px; height: 28px; }
.wk { width: 7px; border-radius: 2px; background: var(--border-strong); }
.wk.met { background: var(--accent); }
.change { text-decoration: none; }
</style>

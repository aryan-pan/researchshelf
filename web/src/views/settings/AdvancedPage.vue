<script setup>
import { computed } from 'vue'
import { server } from './serverStore.js'
import SaveBar from './SaveBar.vue'
import SettingField from './SettingField.vue'

const groups = computed(() =>
  (server.schema?.sections || [])
    .map((section) => ({ ...section, settings: section.settings.filter((s) => s.advanced) }))
    .filter((section) => section.settings.length)
)
const keys = computed(() => groups.value.flatMap((g) => g.settings.map((s) => s.key)))
</script>

<template>
  <div>
    <section class="card block">
      <h2 class="block-title">Advanced</h2>
      <p class="small intro">
        Tuning levers — the defaults are sensible; change these when you know why.
        Every one can be put back with <em>Reset to default</em>.
      </p>
      <nav class="group-index" aria-label="Advanced groups">
        <router-link v-for="g in groups" :key="g.id" class="chip" :to="{ hash: `#group-${g.id}` }">
          {{ g.title }} <span class="muted">{{ g.settings.length }}</span>
        </router-link>
      </nav>
    </section>
    <section v-for="g in groups" :id="`group-${g.id}`" :key="g.id" class="card block group">
      <div class="group-head">
        <h3 class="group-title">{{ g.title }}</h3>
        <router-link class="small" :to="`/settings/${g.id}`">{{ g.title }} settings →</router-link>
      </div>
      <SettingField v-for="s in g.settings" :key="s.key" :setting="s" />
    </section>
    <SaveBar :keys="keys" />
  </div>
</template>

<style scoped>
.group-index { display: flex; flex-wrap: wrap; gap: 6px; }
.group-index .chip:hover { text-decoration: none; }
.group { scroll-margin-top: 80px; }
.group-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.group-title { font-size: 16px; }
</style>

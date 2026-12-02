<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api.js'

const model = defineModel({ type: String, default: 'article' })
const templates = ref([])

const groups = computed(() => {
  const out = {}
  for (const t of templates.value) (out[t.group] ||= []).push(t)
  return out
})

onMounted(async () => {
  templates.value = await api('/api/manuscripts/templates').catch(() => [])
})
</script>

<template>
  <div v-if="templates.length">
    <label for="ms-template">Start from</label>
    <select id="ms-template" v-model="model">
      <optgroup v-for="(items, group) in groups" :key="group" :label="group">
        <option v-for="t in items" :key="t.id" :value="t.id" :disabled="!t.available">
          {{ t.label }}{{ t.available ? '' : ' — not installed on this server' }}
        </option>
      </optgroup>
    </select>
  </div>
</template>

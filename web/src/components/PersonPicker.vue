<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api.js'

// An email field that suggests existing accounts by name or email. Typing
// any address still works, so people outside the list can be added too.
const props = defineProps({
  modelValue: { type: String, default: '' },
  exclude: { type: Array, default: () => [] },
  id: { type: String, default: '' },
  placeholder: { type: String, default: 'Name or email' },
})
const emit = defineEmits(['update:modelValue'])

const people = ref([])
const listId = `people-${Math.random().toString(36).slice(2, 9)}`

onMounted(async () => {
  try {
    people.value = await api('/api/me/people')
  } catch {
    // Without the list this is a plain email field.
  }
})

const options = computed(() => {
  const taken = new Set(props.exclude.map((e) => e.toLowerCase()))
  return people.value.filter((p) => !taken.has(p.email.toLowerCase()))
})

function onInput(event) {
  const value = event.target.value
  // Picking an option by its name label fills in that person's email.
  const byName = options.value.filter((p) => p.name.toLowerCase() === value.trim().toLowerCase())
  emit('update:modelValue', byName.length === 1 ? byName[0].email : value)
}
</script>

<template>
  <input
    :id="id || undefined"
    :value="modelValue"
    type="email"
    required
    autocomplete="off"
    :list="options.length ? listId : undefined"
    :placeholder="options.length ? placeholder : 'colleague@lab.edu'"
    @input="onInput"
  />
  <datalist v-if="options.length" :id="listId">
    <option v-for="p in options" :key="p.id" :value="p.email">{{ p.name }}</option>
  </datalist>
</template>

<script setup>
// The snapshot of an area highlight (fetched with the bearer token).
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { apiBlob } from '../api.js'

const props = defineProps({ id: { type: Number, required: true }, alt: { type: String, default: '' } })
const url = ref('')

onMounted(async () => {
  try {
    url.value = URL.createObjectURL(await apiBlob(`/api/annotations/${props.id}/image`))
  } catch {
    url.value = ''
  }
})
onBeforeUnmount(() => url.value && URL.revokeObjectURL(url.value))
</script>

<template>
  <img v-if="url" :src="url" :alt="alt || 'Area highlight'" class="area-image" />
</template>

<style scoped>
.area-image { display: block; max-width: 100%; max-height: 220px; border: 1px solid var(--border); border-radius: 6px; background: #fff; }
</style>

<script setup>
// Type picker plus the venue and extra fields that type has. Edits
// `model.item_type`, `model.venue` and `model.details` in place.
import { computed, onMounted } from 'vue'
import { itemTypes, loadItemTypes, typeInfo } from '../itemTypes.js'

const props = defineProps({ model: { type: Object, required: true } })

onMounted(loadItemTypes)

const current = computed(() => typeInfo(props.model.item_type))
</script>

<template>
  <div class="item-fields">
    <div class="edit-row">
      <div>
        <label for="item-type">Type</label>
        <select id="item-type" v-model="model.item_type">
          <option v-for="t in itemTypes" :key="t.id" :value="t.id">{{ t.label }}</option>
        </select>
      </div>
      <div>
        <label for="item-venue">{{ current?.venue_label || 'Venue' }}</label>
        <input id="item-venue" v-model="model.venue" />
      </div>
    </div>
    <div v-if="current?.fields.length" class="field-grid">
      <div v-for="f in current.fields" :key="f.key">
        <label :for="`item-${f.key}`">{{ f.label }}</label>
        <input
          :id="`item-${f.key}`" v-model="model.details[f.key]" :placeholder="f.placeholder"
          :class="{ mono: f.key === 'isbn' || f.key === 'url' }"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.item-fields { display: flex; flex-direction: column; gap: 0.75rem; }
.edit-row { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2fr); gap: 0.75rem; }
.field-grid {
  display: grid; grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr)); gap: 0.75rem;
}
select, input { width: 100%; }
@media (max-width: 560px) { .edit-row { grid-template-columns: 1fr; } }
</style>

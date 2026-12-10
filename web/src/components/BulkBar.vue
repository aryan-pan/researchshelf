<script setup>
// The action bar for a list in selection mode. It sticks to the bottom of
// the screen while the list scrolls; the view supplies the actions.
defineProps({
  count: { type: Number, required: true },
  total: { type: Number, required: true },
  busy: { type: Boolean, default: false },
  noun: { type: String, default: 'item' },
})
const emit = defineEmits(['select-all', 'clear', 'done'])
</script>

<template>
  <div class="bulk-bar card" role="toolbar" :aria-label="`Actions for selected ${noun}s`">
    <span class="bulk-count">
      <strong>{{ count }}</strong> of {{ total }} selected
    </span>
    <button v-if="count < total" type="button" class="btn btn-ghost bulk-link" @click="emit('select-all')">
      Select all
    </button>
    <button v-if="count" type="button" class="btn btn-ghost bulk-link" @click="emit('clear')">Clear</button>
    <span class="bulk-actions" :class="{ disabled: !count || busy }">
      <slot />
    </span>
    <button type="button" class="btn bulk-done" @click="emit('done')">Done</button>
  </div>
</template>

<style scoped>
.bulk-bar {
  position: sticky;
  bottom: calc(12px + env(safe-area-inset-bottom));
  z-index: 15;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 10px;
  margin-top: 12px;
  padding: 10px 12px;
  box-shadow: var(--shadow-lg);
}
.bulk-count { font-size: 14px; }
.bulk-link { padding: 4px 8px; font-size: 13px; }
.bulk-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; flex: 1; }
.bulk-actions.disabled { opacity: 0.5; pointer-events: none; }
.bulk-actions :deep(select) { width: auto; }
.bulk-done { margin-left: auto; }
</style>

<script setup>
defineProps({ title: String, wide: Boolean })
const emit = defineEmits(['close'])
</script>

<template>
  <Teleport to="body">
    <Transition name="fade" appear>
      <div class="modal-backdrop" @click.self="emit('close')">
        <div class="modal" :class="{ wide }" role="dialog" aria-modal="true">
          <div class="modal-head">
            <h2>{{ title }}</h2>
            <button class="btn btn-ghost btn-icon" @click="emit('close')" aria-label="Close">✕</button>
          </div>
          <slot />
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 4px;
}
.modal-head h2 { margin-bottom: 0; }
.modal.wide { max-width: 720px; }
</style>

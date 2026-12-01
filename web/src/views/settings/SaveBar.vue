<script setup>
import { computed, ref, watch } from 'vue'
import { reportError } from '../../api.js'
import { dirtyKeys, discard, save, server } from './serverStore.js'

const props = defineProps({ keys: { type: Array, required: true } })

const pending = computed(() => dirtyKeys(props.keys))
const justSaved = ref(false)
const message = ref('')
let savedTimer = null

// A fresh edit replaces the "Saved" note rather than queueing behind it.
watch(() => pending.value.length, (n) => {
  if (n) justSaved.value = false
})

async function onSave() {
  message.value = ''
  try {
    const ok = await save(props.keys)
    if (!ok) {
      message.value = 'Not saved — fix the highlighted field.'
      document.querySelector('.field-error')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
      return
    }
    justSaved.value = true
    clearTimeout(savedTimer)
    savedTimer = setTimeout(() => (justSaved.value = false), 1800)
  } catch (e) {
    reportError(e, "Couldn't save settings")
  }
}

function onDiscard() {
  message.value = ''
  discard(props.keys)
}
</script>

<template>
  <Transition name="fade">
    <div v-if="pending.length" class="save-bar" role="region" aria-label="Unsaved changes">
      <span class="small">
        <strong>{{ pending.length }}</strong>
        unsaved change{{ pending.length === 1 ? '' : 's' }}
        <span v-if="message" class="error-text"> · {{ message }}</span>
      </span>
      <span class="save-actions">
        <button type="button" class="btn" :disabled="server.saving" @click="onDiscard">Discard</button>
        <button type="button" class="btn btn-primary" :disabled="server.saving" @click="onSave">
          {{ server.saving ? 'Saving…' : 'Save' }}
        </button>
      </span>
    </div>
    <div v-else-if="justSaved" class="save-bar saved" role="status">
      <span class="small">Saved ✓</span>
    </div>
  </Transition>
</template>

<style scoped>
.save-bar {
  position: sticky;
  bottom: calc(12px + env(safe-area-inset-bottom));
  z-index: 15;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 16px;
  padding: 10px 12px 10px 16px;
  background: var(--surface);
  border: 1px solid var(--accent);
  border-radius: var(--radius);
  box-shadow: var(--shadow-lg);
}
.save-bar.saved { border-color: var(--border); color: var(--read); justify-content: center; }
.save-actions { display: flex; gap: 8px; margin-left: auto; }
</style>

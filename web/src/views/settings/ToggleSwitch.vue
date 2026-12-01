<script setup>
defineProps({
  modelValue: Boolean,
  disabled: Boolean,
  id: String,
  label: String, // aria-label when no visible label is linked
  labelledby: String,
  describedby: String,
})
const emit = defineEmits(['update:modelValue'])
</script>

<template>
  <button
    :id="id" type="button" role="switch" class="switch" :class="{ on: modelValue }"
    :aria-checked="modelValue" :aria-label="label" :aria-labelledby="labelledby"
    :aria-describedby="describedby" :disabled="disabled"
    @click="emit('update:modelValue', !modelValue)"
  >
    <span class="knob" aria-hidden="true"></span>
  </button>
</template>

<style scoped>
.switch {
  position: relative;
  flex: none;
  width: 42px;
  height: 24px;
  border-radius: 999px;
  background: var(--border-strong);
  transition: background 0.15s;
}
.switch.on { background: var(--accent); }
.switch:disabled { opacity: 0.45; cursor: default; }
.switch:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.knob {
  position: absolute;
  top: 3px;
  left: 3px;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--surface);
  box-shadow: 0 1px 2px rgb(0 0 0 / 0.25);
  transition: transform 0.15s;
}
.switch.on .knob { transform: translateX(18px); background: var(--on-accent); }
</style>

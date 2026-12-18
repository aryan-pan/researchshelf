<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

// A divider to drag between two neighbouring panes of a flex row (or
// column: it follows the container). `modelValue` is the share (0–1) of the
// two panes' combined length that the pane before the divider takes; with
// `pixels`, the length in px of the pane after it.
const props = defineProps({
  modelValue: { type: Number, required: true },
  min: { type: Number, default: 0.2 },
  max: { type: Number, default: 0.8 },
  pixels: Boolean,
  label: { type: String, default: 'Resize' },
})
const emit = defineEmits(['update:modelValue', 'reset'])

const el = ref(null)
const dragging = ref(false)
const stacked = ref(false)

const now = computed(() => Math.round(props.pixels ? props.modelValue : props.modelValue * 100))
const clamp = (value) => Math.min(props.max, Math.max(props.min, value))

function readLayout() {
  if (!el.value) return
  stacked.value = getComputedStyle(el.value.parentElement).flexDirection.startsWith('column')
}
onMounted(() => {
  readLayout()
  window.addEventListener('resize', readLayout)
})

function valueAt(event) {
  const before = el.value.previousElementSibling?.getBoundingClientRect()
  const after = el.value.nextElementSibling?.getBoundingClientRect()
  if (!before || !after) return props.modelValue
  const [start, end, at] = stacked.value
    ? [before.top, after.bottom, event.clientY]
    : [before.left, after.right, event.clientX]
  if (end <= start) return props.modelValue
  return clamp(props.pixels ? end - at : (at - start) / (end - start))
}

function onDown(event) {
  if (event.button !== 0) return
  readLayout()
  dragging.value = true
  el.value.setPointerCapture(event.pointerId)
  document.body.classList.add('rs-resizing')
  event.preventDefault()
}
function onMove(event) {
  if (dragging.value) emit('update:modelValue', valueAt(event))
}
function onUp() {
  dragging.value = false
  document.body.classList.remove('rs-resizing')
}
onBeforeUnmount(() => {
  onUp()
  window.removeEventListener('resize', readLayout)
})

function onKey(event) {
  const back = ['ArrowLeft', 'ArrowUp'].includes(event.key)
  const forward = ['ArrowRight', 'ArrowDown'].includes(event.key)
  if (!back && !forward) return
  event.preventDefault()
  const step = props.pixels ? 24 : 0.02
  // Moving the divider back shrinks the pane before it and grows the one after.
  const direction = (back ? -1 : 1) * (props.pixels ? -1 : 1)
  emit('update:modelValue', clamp(props.modelValue + direction * step))
}
</script>

<template>
  <div
    ref="el" class="split-handle" :class="{ dragging, stacked }" role="separator" tabindex="0"
    :aria-orientation="stacked ? 'horizontal' : 'vertical'" :aria-label="label"
    :aria-valuenow="now" :aria-valuemin="Math.round(pixels ? min : min * 100)"
    :aria-valuemax="Math.round(pixels ? max : max * 100)"
    title="Drag to resize · double-click to reset"
    @pointerdown="onDown" @pointermove="onMove" @pointerup="onUp" @pointercancel="onUp"
    @dblclick="emit('reset')" @keydown="onKey"
  ></div>
</template>

<style scoped>
.split-handle {
  flex: none; align-self: stretch; position: relative; z-index: 3;
  width: 7px; margin: 0 -3px; cursor: col-resize; touch-action: none;
  background: linear-gradient(var(--border), var(--border)) center / 1px 100% no-repeat;
}
.split-handle.stacked {
  width: auto; height: 7px; margin: -3px 0; cursor: row-resize;
  background-size: 100% 1px;
}
.split-handle:hover, .split-handle.dragging, .split-handle:focus-visible {
  outline: none;
  background: linear-gradient(var(--accent), var(--accent)) center / 3px 100% no-repeat;
}
.split-handle.stacked:hover, .split-handle.stacked.dragging, .split-handle.stacked:focus-visible {
  background-size: 100% 3px;
}
</style>

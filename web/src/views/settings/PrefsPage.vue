<script setup>
import { ref } from 'vue'
import { DEFAULT_PREFS, prefs, savePrefs } from '../../prefs.js'
import ToggleSwitch from './ToggleSwitch.vue'

defineProps({ page: { type: Object, required: true } })

const status = ref('') // '', 'saving', 'saved'
const error = ref('')
const numberErrors = ref({})
let savedTimer = null

async function setPref(key, value) {
  if (prefs.value[key] === value) return
  error.value = ''
  status.value = 'saving'
  clearTimeout(savedTimer)
  try {
    await savePrefs({ [key]: value })
    status.value = 'saved'
    savedTimer = setTimeout(() => (status.value = ''), 1800)
  } catch (e) {
    status.value = ''
    error.value = `Applied here, but couldn't save to your account: ${e.message}`
  }
}

function commitNumber(pref, event) {
  const text = event.target.value.trim()
  const number = Number(text)
  if (text === '' || !Number.isFinite(number)) {
    event.target.value = prefs.value[pref.key]
    return
  }
  if (number < pref.min || number > pref.max || (pref.integer && !Number.isInteger(number))) {
    numberErrors.value = {
      ...numberErrors.value,
      [pref.key]: `Use ${pref.integer ? 'a whole number ' : 'a value '}between ${pref.min} and ${pref.max}.`,
    }
    return
  }
  const { [pref.key]: _gone, ...rest } = numberErrors.value
  numberErrors.value = rest
  setPref(pref.key, number)
}

function choiceCount(pref) {
  return (pref.choices || []).length
}
</script>

<template>
  <section class="card block">
    <div class="block-head">
      <h2 class="block-title">{{ page.title }}</h2>
      <span class="save-state small" role="status" aria-live="polite">
        <template v-if="status === 'saving'">Saving…</template>
        <template v-else-if="status === 'saved'">Saved ✓</template>
      </span>
    </div>
    <p class="muted small intro">{{ page.description }} Saved to your account and applied right away.</p>
    <p v-if="error" class="error-text small" role="alert">{{ error }}</p>

    <div v-for="pref in page.prefs" :id="`pref-${pref.key}`" :key="pref.key" class="field">
      <div class="field-head">
        <label :id="`plabel-${pref.key}`" :for="pref.type === 'number' || (pref.type === 'enum' && choiceCount(pref) > 4) ? `pin-${pref.key}` : undefined" class="field-label">
          {{ pref.label }}
        </label>
        <ToggleSwitch
          v-if="pref.type === 'bool'" :model-value="prefs[pref.key]"
          :labelledby="`plabel-${pref.key}`" :describedby="`phelp-${pref.key}`"
          @update:model-value="setPref(pref.key, $event)"
        />
      </div>

      <div v-if="pref.type === 'swatch'" class="swatches" role="radiogroup" :aria-labelledby="`plabel-${pref.key}`">
        <button
          v-for="c in pref.choices" :key="c.value" type="button" role="radio"
          class="swatch" :class="[`swatch-${c.value}`, { active: prefs[pref.key] === c.value }]"
          :aria-checked="prefs[pref.key] === c.value" :aria-label="c.label" :title="c.label"
          @click="setPref(pref.key, c.value)"
        ></button>
      </div>

      <div v-else-if="pref.type === 'color'" class="segmented" role="radiogroup" :aria-labelledby="`plabel-${pref.key}`">
        <button
          v-for="c in pref.choices" :key="c.value" type="button" role="radio" class="seg"
          :class="{ active: prefs[pref.key] === c.value }" :aria-checked="prefs[pref.key] === c.value"
          @click="setPref(pref.key, c.value)"
        ><span class="color-dot" :style="{ background: c.color }" aria-hidden="true"></span>{{ c.label }}</button>
      </div>

      <div v-else-if="pref.type === 'enum' && choiceCount(pref) <= 4" class="segmented" role="radiogroup" :aria-labelledby="`plabel-${pref.key}`">
        <button
          v-for="c in pref.choices" :key="c.value" type="button" role="radio" class="seg"
          :class="{ active: prefs[pref.key] === c.value }" :aria-checked="prefs[pref.key] === c.value"
          @click="setPref(pref.key, c.value)"
        >{{ c.label }}</button>
      </div>

      <select
        v-else-if="pref.type === 'enum'" :id="`pin-${pref.key}`" class="pref-select"
        :value="prefs[pref.key]" :aria-describedby="`phelp-${pref.key}`"
        @change="setPref(pref.key, $event.target.value)"
      >
        <option v-for="c in pref.choices" :key="c.value" :value="c.value">{{ c.label }}</option>
      </select>

      <div v-else-if="pref.type === 'number'" class="number-row">
        <input
          :id="`pin-${pref.key}`" type="number" inputmode="decimal" class="number-input"
          :value="prefs[pref.key]" :min="pref.min" :max="pref.max" :step="pref.step"
          :aria-describedby="`phelp-${pref.key}`" :aria-invalid="Boolean(numberErrors[pref.key])"
          @change="commitNumber(pref, $event)"
        />
        <span class="muted small">{{ pref.unit }}</span>
      </div>
      <p v-if="numberErrors[pref.key]" class="error-text small" role="alert">{{ numberErrors[pref.key] }}</p>

      <p :id="`phelp-${pref.key}`" class="muted small help">
        {{ pref.help }}
        <template v-if="pref.type === 'number'"> Between {{ pref.min }} and {{ pref.max }} {{ pref.unit }}.</template>
        <button
          v-if="prefs[pref.key] !== DEFAULT_PREFS[pref.key]" type="button" class="link-btn"
          @click="setPref(pref.key, DEFAULT_PREFS[pref.key])"
        >Reset</button>
      </p>
    </div>
  </section>
</template>

<style scoped>
.block-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }
.save-state { color: var(--read); min-height: 1em; }
.field { padding: 14px 0; border-bottom: 1px solid var(--border); scroll-margin-top: 90px; transition: background 0.4s; }
.field:last-child { border-bottom: none; }
.field.flash-target { background: var(--accent-soft); box-shadow: 0 0 0 8px var(--accent-soft); border-radius: var(--radius-sm); }
.field-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 6px; }
.field-label { font-size: 14px; font-weight: 600; color: var(--text); margin: 0; }
.help { margin-top: 6px; }
.link-btn { color: var(--accent-text); padding: 0; font-size: 13px; margin-left: 4px; }
.link-btn:hover { text-decoration: underline; }
.segmented { display: inline-flex; flex-wrap: wrap; gap: 4px; padding: 3px; background: var(--surface-2); border-radius: var(--radius-sm); max-width: 100%; }
.seg { display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px; min-height: 32px; border-radius: 6px; font-size: 13.5px; font-weight: 550; color: var(--text-2); }
.seg:hover { color: var(--text); }
.seg.active { background: var(--surface); color: var(--text); box-shadow: var(--shadow); }
.seg:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.color-dot { width: 12px; height: 12px; border-radius: 50%; border: 1px solid rgb(0 0 0 / 0.15); }
.pref-select { max-width: 280px; }
.number-row { display: flex; align-items: center; gap: 8px; }
.number-input { width: 140px; }
.swatches { display: flex; gap: 12px; flex-wrap: wrap; padding: 3px; }
.swatch { width: 28px; height: 28px; border-radius: 50%; border: 2px solid var(--surface); box-shadow: 0 0 0 1px var(--border-strong); }
.swatch.active { box-shadow: 0 0 0 2px var(--accent); transform: scale(1.12); }
.swatch:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
.swatch-indigo { background: #3b5bdb; }
.swatch-teal { background: #0f766e; }
.swatch-crimson { background: #be123c; }
.swatch-forest { background: #15803d; }
.swatch-violet { background: #7c3aed; }
</style>

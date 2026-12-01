<script setup>
import { computed, ref, watch } from 'vue'
import {
  dependencyMet,
  differsFromDefault,
  effective,
  followsEnv,
  hostsFor,
  isDirty,
  server,
  setDraft,
  settingsByKey,
} from './serverStore.js'
import { pageForSetting, valueLabel } from './sections.js'
import ToggleSwitch from './ToggleSwitch.vue'

const props = defineProps({ setting: { type: Object, required: true } })

const s = computed(() => props.setting)
const key = computed(() => s.value.key)
const inputId = computed(() => `in-${key.value}`)
const helpId = computed(() => `help-${key.value}`)
const raw = computed(() => server.draft[key.value] ?? '')
const saved = computed(() => server.values[key.value] ?? '')
const shown = computed(() => effective(s.value, raw.value))
const error = computed(() => server.errors[key.value] || '')
const dirty = computed(() => isDirty(key.value))
const isNumber = computed(() => s.value.type === 'int' || s.value.type === 'float')

const dependency = computed(() => settingsByKey.value[s.value.depends_on] || null)
const enabled = computed(() => dependencyMet(s.value))
const env = computed(() => followsEnv(s.value, raw.value))

const segmented = computed(() => s.value.type === 'enum' && (s.value.choices || []).length <= 4)

const bounds = computed(() => {
  if (!isNumber.value || (s.value.min == null && s.value.max == null)) return ''
  const unit = s.value.unit ? ` ${s.value.unit}` : ''
  if (s.value.min != null && s.value.max != null) return `Between ${s.value.min} and ${s.value.max}${unit}.`
  return s.value.min != null ? `At least ${s.value.min}${unit}.` : `At most ${s.value.max}${unit}.`
})

const hosts = computed(() => (s.value.external ? hostsFor(key.value) : []))

const defaultLabel = computed(() => valueLabel(s.value, s.value.default))
const envLabel = computed(() => valueLabel(s.value, s.value.env_value ?? s.value.default))

function setValue(value) {
  setDraft(key.value, value)
}

// Typed fields keep their own text while focused, so clearing one to type
// a new value doesn't snap it back to the default mid-edit.
const text = ref(shown.value)
const focused = ref(false)
watch(shown, (value) => {
  if (!focused.value) text.value = value
})
function onText(event) {
  text.value = event.target.value
  setValue(isNumber.value ? text.value.trim() : text.value)
}
function onBlur() {
  focused.value = false
  text.value = shown.value
}

// ---- secrets: the saved key is never shown, only its mask ----
const editingSecret = ref(false)
const secretText = ref('')
watch(saved, () => {
  editingSecret.value = false
  secretText.value = ''
})
watch(raw, (value) => {
  // Discard or reset from outside puts the saved mask back.
  if (s.value.secret && value === saved.value && !secretText.value) editingSecret.value = false
})
const secretRemoved = computed(() => s.value.secret && saved.value !== '' && raw.value === '')

function startSecretEdit() {
  editingSecret.value = true
  secretText.value = ''
}
function onSecretInput(event) {
  secretText.value = event.target.value
  setValue(secretText.value.trim() || saved.value)
}
function cancelSecret() {
  editingSecret.value = false
  secretText.value = ''
  setValue(saved.value)
}
function removeSecret() {
  editingSecret.value = false
  secretText.value = ''
  setValue('')
}
</script>

<template>
  <div
    :id="`set-${key}`" class="field"
    :class="{ 'field-off': !enabled, 'field-dirty': dirty, 'field-error': error }"
  >
    <div class="field-head">
      <label :for="s.type === 'bool' || segmented ? undefined : inputId" :id="`label-${key}`" class="field-label">
        {{ s.label }}
        <span v-if="dirty" class="changed-dot" title="Unsaved change">Changed</span>
      </label>
      <ToggleSwitch
        v-if="s.type === 'bool' && !env" :id="inputId"
        :model-value="shown === '1'" :disabled="!enabled"
        :labelledby="`label-${key}`" :describedby="helpId"
        @update:model-value="setValue($event ? '1' : '0')"
      />
    </div>

    <!-- Following an environment variable: show what it resolves to. -->
    <div v-if="env" class="env-box">
      <span class="small">
        Following the server environment: <strong>{{ envLabel }}</strong>
        <span class="muted"> ({{ s.env_var }})</span>
      </span>
      <button type="button" class="btn small-btn" :disabled="!enabled" @click="setValue(s.env_value ?? s.default)">
        Override
      </button>
    </div>

    <template v-else-if="s.type === 'bool'" />

    <div
      v-else-if="segmented" class="segmented" role="radiogroup"
      :aria-labelledby="`label-${key}`" :aria-describedby="helpId"
    >
      <button
        v-for="c in s.choices" :key="c.value" type="button" role="radio"
        class="seg" :class="{ active: shown === c.value }" :aria-checked="shown === c.value"
        :disabled="!enabled" @click="setValue(c.value)"
      >{{ c.label }}</button>
    </div>

    <select
      v-else-if="s.type === 'enum'" :id="inputId" :value="shown" :disabled="!enabled"
      :aria-describedby="helpId" @change="setValue($event.target.value)"
    >
      <option v-for="c in s.choices" :key="c.value" :value="c.value">{{ c.label }}</option>
    </select>

    <div v-else-if="isNumber" class="number-row">
      <input
        :id="inputId" type="number" inputmode="decimal" class="number-input"
        :value="text" :min="s.min ?? undefined" :max="s.max ?? undefined" :step="s.step ?? 'any'"
        :disabled="!enabled" :aria-describedby="helpId" :aria-invalid="Boolean(error)"
        @input="onText" @focus="focused = true" @blur="onBlur"
      />
      <span v-if="s.unit" class="unit muted small">{{ s.unit }}</span>
    </div>

    <textarea
      v-else-if="s.type === 'text'" :id="inputId" rows="4" :value="text"
      :placeholder="s.placeholder || ''" :maxlength="s.max_length || undefined"
      :disabled="!enabled" :aria-describedby="helpId" :aria-invalid="Boolean(error)"
      @input="onText" @focus="focused = true" @blur="onBlur"
    ></textarea>

    <div v-else-if="s.secret" class="secret">
      <template v-if="secretRemoved">
        <span class="small secret-note">Will be removed when you save.</span>
        <button type="button" class="btn small-btn" @click="cancelSecret">Undo</button>
      </template>
      <template v-else-if="saved && !editingSecret">
        <code class="mono secret-mask" :aria-describedby="helpId">{{ saved }}</code>
        <button type="button" class="btn small-btn" :disabled="!enabled" @click="startSecretEdit">Change</button>
        <button type="button" class="btn small-btn btn-danger" :disabled="!enabled" @click="removeSecret">Remove</button>
      </template>
      <template v-else>
        <input
          :id="inputId" type="password" class="mono" autocomplete="new-password" spellcheck="false"
          :value="secretText" :placeholder="saved ? 'Paste the new key' : 'Not set — paste a key'"
          :disabled="!enabled" :aria-describedby="helpId" :aria-invalid="Boolean(error)"
          @input="onSecretInput"
        />
        <button v-if="saved" type="button" class="btn small-btn" @click="cancelSecret">Cancel</button>
      </template>
    </div>

    <input
      v-else :id="inputId" :value="text"
      :type="s.type === 'url' ? 'url' : s.type === 'email' ? 'email' : 'text'"
      :class="{ mono: s.type === 'url' }"
      :placeholder="s.placeholder || ''" :pattern="s.pattern || undefined"
      :maxlength="s.max_length || undefined" :disabled="!enabled"
      :aria-describedby="helpId" :aria-invalid="Boolean(error)"
      @input="onText" @focus="focused = true" @blur="onBlur"
    />

    <p v-if="error" class="error-text small field-err" role="alert">{{ error }}</p>

    <div :id="helpId" class="field-help">
      <p class="muted small">
        {{ s.help }}
        <template v-if="bounds"> {{ bounds }}</template>
        <a v-if="s.link" :href="s.link" target="_blank" rel="noopener"> {{ s.link_text || 'Learn more' }} ↗</a>
      </p>
      <p v-if="!enabled && dependency" class="small note note-dep">
        <template v-if="dependency.type === 'bool'">Turn on</template><template v-else>Set</template>
        <router-link :to="{ path: `/settings/${pageForSetting(dependency)}`, hash: `#set-${dependency.key}` }">
          {{ dependency.label }}</router-link>
        first.
      </p>
      <p v-if="s.external" class="small note note-ext">
        <span aria-hidden="true">↗</span>
        <template v-if="hosts.length">Sends data to {{ hosts.join(', ') }}</template>
        <template v-else>Sends data off this server</template>
      </p>
      <p v-if="s.restart_required" class="small note">Applies after the server restarts.</p>
    </div>

    <div class="field-actions">
      <button
        v-if="s.env_var && !env" type="button" class="link-btn small"
        @click="setValue('')"
      >Follow the server environment instead ({{ envLabel }})</button>
      <button
        v-else-if="!s.env_var && differsFromDefault(key)" type="button" class="link-btn small"
        @click="setValue('')"
      >Reset to default ({{ defaultLabel }})</button>
    </div>
  </div>
</template>

<style scoped>
.field {
  padding: 14px 0;
  border-bottom: 1px solid var(--border);
  scroll-margin-top: 90px;
  transition: background 0.4s;
}
.field:last-child { border-bottom: none; }
.field.flash-target { background: var(--accent-soft); box-shadow: 0 0 0 8px var(--accent-soft); border-radius: var(--radius-sm); }
.field-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 6px; }
.field-label { font-size: 14px; font-weight: 600; color: var(--text); margin: 0; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.field-off .field-label { color: var(--text-2); }
.field-off :is(input, select, textarea, .segmented) { opacity: 0.55; }
.changed-dot {
  font-size: 10.5px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em;
  color: var(--accent-text); background: var(--accent-soft); border-radius: 999px; padding: 1px 7px;
}
.field-error :is(input, select, textarea) { border-color: var(--danger); }
.field-err { margin-top: 5px; }
.field-help { margin-top: 6px; display: flex; flex-direction: column; gap: 3px; }
.field-help p { line-height: 1.5; }
.note { color: var(--text-2); display: flex; gap: 5px; align-items: baseline; flex-wrap: wrap; }
.note-dep { color: var(--reading); }
.field-actions:empty { display: none; }
.field-actions { margin-top: 4px; }
.link-btn { color: var(--accent-text); padding: 0; font-size: 13px; text-align: left; }
.link-btn:hover { text-decoration: underline; }

.segmented { display: inline-flex; flex-wrap: wrap; gap: 4px; padding: 3px; background: var(--surface-2); border-radius: var(--radius-sm); max-width: 100%; }
.seg { padding: 5px 12px; min-height: 32px; border-radius: 6px; font-size: 13.5px; font-weight: 550; color: var(--text-2); }
.seg:hover:not(:disabled) { color: var(--text); }
.seg.active { background: var(--surface); color: var(--text); box-shadow: var(--shadow); }
.seg:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.seg:disabled { cursor: default; }

.number-row { display: flex; align-items: center; gap: 8px; }
.number-input { width: 160px; max-width: 100%; }
.unit { white-space: nowrap; }

.env-box {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 8px 12px; border-radius: var(--radius-sm); background: var(--surface-2);
}
.secret { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.secret input { flex: 1; min-width: 180px; }
.secret-mask { background: var(--surface-2); border-radius: var(--radius-sm); padding: 7px 10px; }
.secret-note { color: var(--danger); }
.small-btn { min-height: 32px; padding: 4px 12px; font-size: 13px; }
</style>

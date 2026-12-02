<script setup>
// A manuscript's version history: pick a version to see what changed
// between it and the current text, name it to keep it, or restore it.
import { computed, onMounted, ref } from 'vue'
import { api, reportError } from '../api.js'
import { diffStats, lineDiff } from '../diff.js'
import { shortDateTime } from '../utcdate.js'

const props = defineProps({
  manuscriptId: { type: Number, required: true },
  current: { type: String, required: true },
  canEdit: { type: Boolean, default: true },
  canDelete: { type: Boolean, default: false },
  initialId: { type: Number, default: null },
})
const emit = defineEmits(['restored'])

const versions = ref([])
const selected = ref(null)
const loading = ref(true)
const busy = ref(false)
const naming = ref('')

async function load() {
  loading.value = true
  try {
    versions.value = await api(`/api/manuscripts/${props.manuscriptId}/versions`)
    const start = versions.value.find((v) => v.id === props.initialId) || versions.value[0]
    if (start && !selected.value) await pick(start)
  } catch (e) {
    reportError(e, "Couldn't load the history")
  } finally {
    loading.value = false
  }
}
onMounted(load)

async function pick(version) {
  try {
    selected.value = await api(`/api/manuscripts/${props.manuscriptId}/versions/${version.id}`)
  } catch (e) {
    reportError(e, "Couldn't open that version")
  }
}

const rows = computed(() => (selected.value ? lineDiff(selected.value.content, props.current) : []))
const stats = computed(() => diffStats(rows.value))
const identical = computed(() => selected.value && selected.value.content === props.current)

function when(v) {
  return shortDateTime(v.updated_at)
}

async function saveCurrent() {
  if (!naming.value.trim()) return
  busy.value = true
  try {
    await api(`/api/manuscripts/${props.manuscriptId}/versions`, {
      method: 'POST', body: { label: naming.value.trim() },
    })
    naming.value = ''
    selected.value = null
    await load()
  } catch (e) {
    reportError(e, "Couldn't name this version")
  } finally {
    busy.value = false
  }
}

async function rename(version) {
  const label = window.prompt('Name this version (empty to unname)', version.label)
  if (label === null) return
  try {
    const updated = await api(`/api/manuscripts/${props.manuscriptId}/versions/${version.id}`, {
      method: 'PATCH', body: { label },
    })
    Object.assign(version, updated)
    if (selected.value?.id === version.id) Object.assign(selected.value, updated)
  } catch (e) {
    reportError(e, "Couldn't rename the version")
  }
}

async function remove(version) {
  if (!window.confirm('Delete this version from the history?')) return
  try {
    await api(`/api/manuscripts/${props.manuscriptId}/versions/${version.id}`, { method: 'DELETE' })
    if (selected.value?.id === version.id) selected.value = null
    await load()
  } catch (e) {
    reportError(e, "Couldn't delete the version")
  }
}

async function restore() {
  if (!selected.value) return
  if (!window.confirm('Replace the current text with this version? The current text is kept in the history.')) return
  busy.value = true
  try {
    await api(`/api/manuscripts/${props.manuscriptId}/versions/${selected.value.id}/restore`, {
      method: 'POST',
    })
    emit('restored', selected.value.content)
    selected.value = null
    await load()
  } catch (e) {
    reportError(e, "Couldn't restore the version")
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="history">
    <aside class="versions">
      <form v-if="canEdit" class="name-form" @submit.prevent="saveCurrent()">
        <input v-model="naming" placeholder="Name the current text…" maxlength="200"
          aria-label="Name for the current version" />
        <button class="btn" :disabled="busy || !naming.trim()">Save</button>
      </form>
      <p v-if="loading" class="muted small">Loading…</p>
      <p v-else-if="!versions.length" class="muted small">
        No history yet — versions appear as you write.
      </p>
      <ul>
        <li v-for="v in versions" :key="v.id">
          <button class="version" :class="{ active: selected?.id === v.id }" @click="pick(v)">
            <span class="v-when">{{ when(v) }}</span>
            <span v-if="v.label" class="v-label">{{ v.label }}</span>
            <span class="muted small">
              {{ v.author_name || 'Earlier text' }} · {{ v.words }} words
            </span>
            <span v-if="v.submitted_to" class="badge">sent · {{ v.submitted_to }}</span>
          </button>
        </li>
      </ul>
    </aside>
    <section class="compare">
      <template v-if="selected">
        <div class="compare-head">
          <span class="small">
            <template v-if="identical">Same as the current text.</template>
            <template v-else>
              From this version to now:
              <span class="plus">+{{ stats.added }}</span> /
              <span class="minus">−{{ stats.removed }}</span> lines
            </template>
          </span>
          <span class="compare-actions">
            <button v-if="canEdit" class="btn btn-ghost" @click="rename(selected)">
              {{ selected.label ? 'Rename' : 'Name' }}
            </button>
            <button v-if="canDelete && !selected.submitted_to" class="btn btn-ghost"
              @click="remove(selected)">Delete</button>
            <button v-if="canEdit && !identical" class="btn btn-primary" :disabled="busy"
              @click="restore">Restore this version</button>
          </span>
        </div>
        <div class="diff mono" role="region" aria-label="Changes">
          <div v-for="(row, i) in rows" :key="i" class="row" :class="row.type">
            <template v-if="row.type === 'skip'">⋯ {{ row.count }} unchanged lines</template>
            <template v-else>{{ row.type === 'add' ? '+ ' : row.type === 'del' ? '− ' : '  ' }}{{ row.text }}</template>
          </div>
        </div>
      </template>
      <p v-else class="muted small">Pick a version to compare it with the current text.</p>
    </section>
  </div>
</template>

<style scoped>
.history { display: grid; grid-template-columns: 240px 1fr; gap: 14px; min-height: 360px; }
.versions ul { list-style: none; margin: 8px 0 0; padding: 0; display: flex; flex-direction: column; gap: 4px; max-height: 60vh; overflow: auto; }
.name-form { display: flex; gap: 6px; }
.name-form input { flex: 1; min-width: 0; }
.version {
  width: 100%; text-align: left; display: flex; flex-direction: column; gap: 2px;
  padding: 8px 10px; border-radius: var(--radius-sm, 8px); border: 1px solid transparent;
  background: none; color: inherit; cursor: pointer;
}
.version:hover { background: var(--surface-2); }
.version.active { border-color: var(--accent); background: var(--surface-2); }
.v-when { font-weight: 550; }
.v-label { color: var(--accent); }
.compare { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.compare-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
.compare-actions { display: flex; gap: 6px; }
.diff { border: 1px solid var(--border); border-radius: var(--radius-sm, 8px); overflow: auto; max-height: 60vh; font-size: 12.5px; }
.row { white-space: pre-wrap; overflow-wrap: anywhere; padding: 1px 10px; }
.row.add { background: color-mix(in srgb, #2e9d5b 16%, transparent); }
.row.del { background: color-mix(in srgb, var(--danger) 14%, transparent); }
.row.skip { color: var(--text-2); background: var(--surface-2); font-style: italic; }
.plus { color: #2e9d5b; }
.minus { color: var(--danger); }
@media (max-width: 760px) {
  .history { grid-template-columns: 1fr; }
  .versions ul { max-height: 30vh; }
}
</style>

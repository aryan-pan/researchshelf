<script setup>
// A project's literature matrix: one row per paper, one column per field
// the team extracts. Cells save as they're edited.
import { computed, onMounted, ref } from 'vue'
import { api, downloadText, reportError } from '../api.js'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  canEdit: { type: Boolean, default: false },
  domainLabel: { type: String, default: '' },
})

const matrix = ref(null)
const includedOnly = ref(false)
const newColumn = ref({ name: '', kind: 'text', options: '' })
const showAdd = ref(false)
const addError = ref('')
const saving = ref(new Set())
const failed = ref(new Set())

const hasReview = computed(() => matrix.value?.rows.some((r) => r.included !== null))

async function load() {
  matrix.value = await api(
    `/api/projects/${props.projectId}/matrix${includedOnly.value ? '?included_only=true' : ''}`,
  )
}

onMounted(() => load().catch((e) => reportError(e, "Couldn't load the matrix")))

async function addSuggested() {
  try {
    matrix.value = await api(
      `/api/projects/${props.projectId}/matrix/columns/suggested${includedOnly.value ? '?included_only=true' : ''}`,
      { method: 'POST' },
    )
  } catch (e) {
    reportError(e, "Couldn't add the columns")
  }
}

async function addColumn() {
  addError.value = ''
  try {
    await api(`/api/projects/${props.projectId}/matrix/columns`, {
      method: 'POST',
      body: {
        name: newColumn.value.name,
        kind: newColumn.value.kind,
        options: newColumn.value.options.split(',').map((o) => o.trim()).filter(Boolean),
      },
    })
    newColumn.value = { name: '', kind: 'text', options: '' }
    showAdd.value = false
    await load()
  } catch (e) {
    addError.value = e.message
  }
}

async function renameColumn(column) {
  const name = prompt('Column name', column.name)
  if (!name || name === column.name) return
  await api(`/api/projects/${props.projectId}/matrix/columns/${column.id}`, {
    method: 'PATCH', body: { name },
  }).catch((e) => reportError(e, "Couldn't rename"))
  await load()
}

async function moveColumn(column, delta) {
  const index = matrix.value.columns.findIndex((c) => c.id === column.id)
  await api(`/api/projects/${props.projectId}/matrix/columns/${column.id}`, {
    method: 'PATCH', body: { position: Math.max(0, index + delta) },
  }).catch((e) => reportError(e, "Couldn't move"))
  await load()
}

async function deleteColumn(column) {
  if (!confirm(`Delete the column “${column.name}” and everything in it?`)) return
  await api(`/api/projects/${props.projectId}/matrix/columns/${column.id}`, { method: 'DELETE' })
    .catch((e) => reportError(e, "Couldn't delete"))
  await load()
}

const key = (row, column) => `${row.paper_id}:${column.id}`

async function save(row, column, value) {
  const current = row.cells[String(column.id)] || ''
  if (value === current) return
  const k = key(row, column)
  saving.value = new Set(saving.value).add(k)
  try {
    await api(`/api/projects/${props.projectId}/matrix/cells`, {
      method: 'PUT', body: { paper_id: row.paper_id, column_id: column.id, value },
    })
    row.cells[String(column.id)] = value
    const next = new Set(failed.value)
    next.delete(k)
    failed.value = next
  } catch (e) {
    failed.value = new Set(failed.value).add(k)
    reportError(e, "Couldn't save that cell")
  } finally {
    const next = new Set(saving.value)
    next.delete(k)
    saving.value = next
  }
}

function toggleIncluded() {
  includedOnly.value = !includedOnly.value
  load().catch((e) => reportError(e, "Couldn't load the matrix"))
}

function exportCsv() {
  downloadText(
    `/api/projects/${props.projectId}/matrix.csv${includedOnly.value ? '?included_only=true' : ''}`,
    'literature-matrix.csv',
  )
}
</script>

<template>
  <div v-if="matrix" class="matrix-wrap">
    <div class="toolbar-line">
      <button v-if="canEdit" class="btn" @click="showAdd = !showAdd">+ Column</button>
      <button v-if="canEdit" class="btn btn-ghost" :title="`Columns suggested for ${domainLabel || 'this domain'}`" @click="addSuggested">
        ✦ Suggested columns<template v-if="domainLabel"> ({{ domainLabel }})</template>
      </button>
      <label v-if="hasReview || includedOnly" class="check small">
        <input type="checkbox" :checked="includedOnly" @change="toggleIncluded" /> Only papers the review included
      </label>
      <button class="btn btn-ghost" @click="exportCsv">↓ CSV</button>
    </div>

    <form v-if="showAdd" class="card add-col" @submit.prevent="addColumn()">
      <input v-model="newColumn.name" placeholder="Column name, e.g. Sample size" required aria-label="Column name" />
      <select v-model="newColumn.kind" aria-label="Column type">
        <option value="text">Text</option>
        <option value="number">Number</option>
        <option value="choice">Choice</option>
        <option value="yesno">Yes / no</option>
      </select>
      <input v-if="newColumn.kind === 'choice'" v-model="newColumn.options" placeholder="Options, comma-separated" aria-label="Choices" />
      <button class="btn btn-primary">Add</button>
      <p v-if="addError" class="error-text small">{{ addError }}</p>
    </form>

    <div v-if="!matrix.columns.length" class="empty card">
      <span class="glyph">▦</span>
      A literature matrix puts the same questions to every paper — method,
      sample, findings — so they can be compared side by side and exported
      for a review table. Add columns, or start from the suggested ones.
    </div>
    <div v-else-if="!matrix.rows.length" class="empty card">
      {{ includedOnly ? 'The review has not included any papers yet.' : 'Add papers to the project to fill the matrix.' }}
    </div>
    <div v-else class="matrix-scroll card">
      <table class="matrix">
        <thead>
          <tr>
            <th class="paper-col">Paper</th>
            <th v-for="(c, i) in matrix.columns" :key="c.id">
              <div class="col-head">
                <span>{{ c.name }}</span>
                <span v-if="canEdit" class="col-tools">
                  <button v-if="i > 0" title="Move left" aria-label="Move left" @click="moveColumn(c, -1)">‹</button>
                  <button v-if="i < matrix.columns.length - 1" title="Move right" aria-label="Move right" @click="moveColumn(c, 1)">›</button>
                  <button title="Rename" aria-label="Rename column" @click="renameColumn(c)">✎</button>
                  <button title="Delete column" aria-label="Delete column" @click="deleteColumn(c)">✕</button>
                </span>
              </div>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in matrix.rows" :key="row.paper_id">
            <th class="paper-col" scope="row">
              <router-link :to="`/papers/${row.paper_id}`">{{ row.title }}</router-link>
              <span class="muted small">{{ row.authors[0] }}<template v-if="row.authors.length > 1"> et al.</template><template v-if="row.year"> · {{ row.year }}</template></span>
            </th>
            <td
              v-for="c in matrix.columns" :key="c.id"
              :class="{ saving: saving.has(key(row, c)), failed: failed.has(key(row, c)) }"
            >
              <template v-if="!canEdit">{{ row.cells[String(c.id)] || '' }}</template>
              <select
                v-else-if="c.kind === 'choice' || c.kind === 'yesno'"
                :value="row.cells[String(c.id)] || ''" :aria-label="`${c.name} for ${row.title}`"
                @change="save(row, c, $event.target.value)"
              >
                <option value=""></option>
                <option v-for="o in (c.kind === 'yesno' ? ['Yes', 'No', 'Unclear'] : c.options)" :key="o" :value="o">{{ o }}</option>
              </select>
              <input
                v-else-if="c.kind === 'number'" type="number" step="any"
                :value="row.cells[String(c.id)] || ''" :aria-label="`${c.name} for ${row.title}`"
                @change="save(row, c, $event.target.value)"
              />
              <textarea
                v-else rows="2" :value="row.cells[String(c.id)] || ''"
                :aria-label="`${c.name} for ${row.title}`"
                @change="save(row, c, $event.target.value)"
              />
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.matrix-wrap { display: flex; flex-direction: column; gap: 12px; }
.toolbar-line { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.check { display: inline-flex; gap: 6px; align-items: center; font-weight: normal; }
.check input { width: auto; }
.add-col { display: flex; gap: 8px; flex-wrap: wrap; padding: 12px; align-items: center; }
.add-col input, .add-col select { width: auto; flex: 1 1 10rem; }
.matrix-scroll { overflow: auto; max-height: 75vh; padding: 0; }
.matrix { border-collapse: separate; border-spacing: 0; min-width: 100%; font-size: 0.88rem; }
.matrix th, .matrix td {
  border-bottom: 1px solid var(--border); border-right: 1px solid var(--border);
  padding: 6px 8px; vertical-align: top; text-align: left; background: var(--surface);
}
.matrix thead th { position: sticky; top: 0; z-index: 2; font-weight: 600; min-width: 12rem; }
.matrix .paper-col {
  position: sticky; left: 0; z-index: 1; min-width: 14rem; max-width: 18rem;
  display: table-cell; font-weight: normal;
}
.matrix thead .paper-col { z-index: 3; font-weight: 600; }
.matrix tbody .paper-col a { display: block; font-weight: 600; color: var(--text); }
.col-head { display: flex; justify-content: space-between; gap: 6px; align-items: center; }
.col-tools { display: inline-flex; gap: 2px; opacity: 0.5; }
.col-head:hover .col-tools, .col-tools:focus-within { opacity: 1; }
.col-tools button {
  border: none; background: none; cursor: pointer; color: var(--text-2); padding: 0 3px; font: inherit;
}
.matrix td textarea, .matrix td input, .matrix td select {
  width: 100%; min-width: 10rem; border: 1px solid transparent; background: transparent;
  padding: 3px 4px; font: inherit; resize: vertical;
}
.matrix td textarea:focus, .matrix td input:focus, .matrix td select:focus {
  border-color: var(--accent); background: var(--surface);
}
.matrix td.saving { box-shadow: inset 2px 0 0 var(--accent); }
.matrix td.failed { box-shadow: inset 2px 0 0 var(--danger); }
</style>

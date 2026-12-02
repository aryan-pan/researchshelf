<script setup>
import { onMounted, ref } from 'vue'
import { api, downloadBlob, pollJob, reportError } from '../../api.js'

const info = ref(null)
const includePdfs = ref(false)
const vault = ref(false)
const busy = ref(false)
const error = ref('')

onMounted(load)

async function load() {
  try {
    info.value = await api('/api/me/export')
  } catch (e) {
    reportError(e, "Couldn't check for an export")
  }
}

function size(n) {
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`
  if (n >= 1024 ** 2) return `${(n / 1024 ** 2).toFixed(1)} MB`
  return `${Math.max(1, Math.round(n / 1024))} KB`
}

async function build() {
  busy.value = true
  error.value = ''
  try {
    const job = await api('/api/me/export', { method: 'POST', body: { include_pdfs: includePdfs.value, vault: vault.value } })
    await pollJob(job)
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

function download() {
  const stamp = new Date(info.value.created_at).toISOString().slice(0, 10)
  downloadBlob('/api/me/export/file', `researchshelf-export-${stamp}.zip`)
}

async function discard() {
  await api('/api/me/export', { method: 'DELETE' }).catch((e) => (error.value = e.message))
  await load()
}
</script>

<template>
  <section class="card block">
    <h2 class="block-title">Download all your data</h2>
    <p class="muted small intro">
      One zip of everything you've put into ResearchShelf, in formats other
      tools read: each library's references (BibTeX and CSL-JSON), your notes
      and highlights, project briefs, and your manuscripts with their files.
    </p>
    <label class="check small">
      <input v-model="includePdfs" type="checkbox" />
      Include the PDFs (much larger)
    </label>
    <label class="check small">
      <input v-model="vault" type="checkbox" />
      Add a notes vault for Obsidian or Logseq — one linked note per paper, by citekey
    </label>
    <div class="form-actions">
      <button type="button" class="btn btn-primary" :disabled="busy" @click="build">
        {{ busy ? 'Preparing…' : info?.ready ? 'Prepare a new export' : 'Prepare export' }}
      </button>
    </div>
    <p v-if="error" class="error-text small" role="alert">{{ error }}</p>
    <div v-if="info?.ready" class="ready">
      <span class="small">
        Ready: {{ size(info.bytes) }}, prepared {{ new Date(info.created_at).toLocaleString() }}.
        Kept for a week.
      </span>
      <span class="ready-actions">
        <button type="button" class="btn small-btn" @click="download">Download</button>
        <button type="button" class="btn btn-ghost small-btn" @click="discard">Delete</button>
      </span>
    </div>
  </section>
</template>

<style scoped>
.check { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; }
.ready {
  display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;
  margin-top: 14px; padding: 10px 12px; border-radius: var(--radius-sm); background: var(--read-soft);
}
.ready-actions { display: flex; gap: 8px; }
</style>

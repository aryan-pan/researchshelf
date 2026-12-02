<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { api, downloadText, pollJob, reportError } from '../../api.js'
import { shortDateTime } from '../../utcdate.js'

const info = ref(null)
const libraries = ref([])
const form = ref({ orcid: '', library_id: null })
const editing = ref(false)
const busy = ref(false)
const message = ref('')
const error = ref('')
const style = ref('apa')
let alive = true
onUnmounted(() => {
  alive = false
})

const STYLES = [
  { value: 'apa', label: 'APA' }, { value: 'chicago', label: 'Chicago' }, { value: 'harvard', label: 'Harvard' },
  { value: 'ieee', label: 'IEEE' }, { value: 'vancouver', label: 'Vancouver' },
]

onMounted(async () => {
  info.value = await api('/api/me/orcid').catch(() => null)
  libraries.value = (await api('/api/libraries').catch(() => [])).filter((l) => ['owner', 'editor'].includes(l.my_role))
  form.value = {
    orcid: form.value.orcid || info.value?.orcid || '',
    library_id: form.value.library_id || info.value?.library_id || libraries.value[0]?.id || null,
  }
})

async function save() {
  error.value = ''
  try {
    info.value = await api('/api/me/orcid', { method: 'PUT', body: form.value })
    editing.value = false
    await runImport()
  } catch (e) {
    error.value = e.message
  }
}

async function runImport() {
  busy.value = true
  message.value = ''
  error.value = ''
  try {
    const job = await api('/api/me/orcid/import', { method: 'POST' })
    const report = await pollJob(job, 1200, () => alive)
    if (!report.ok) error.value = report.error
    else message.value = report.added
      ? `Added ${report.added} ${report.added === 1 ? 'publication' : 'publications'}.`
      : 'Up to date — nothing new on your ORCID record.'
    info.value = await api('/api/me/orcid')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function forget() {
  if (!window.confirm('Forget your ORCID iD? The publications already filed stay in their library.')) return
  await api('/api/me/orcid', { method: 'DELETE' }).catch((e) => reportError(e, "Couldn't remove it"))
  info.value = await api('/api/me/orcid')
  form.value.orcid = ''
}
</script>

<template>
  <section v-if="info?.enabled" class="card block">
    <h2 class="block-title">Your publications</h2>
    <p class="muted small intro">
      Bring in your own papers from your public ORCID record and download a publication list for a CV or
      a grant biosketch.
    </p>
    <template v-if="info.orcid && !editing">
      <p class="small">
        <a :href="`https://orcid.org/${info.orcid}`" target="_blank" rel="noopener" class="mono">{{ info.orcid }}</a>
        <template v-if="info.name"> · {{ info.name }}</template>
        · {{ info.count }} {{ info.count === 1 ? 'publication' : 'publications' }} in
        <a :href="`/libraries/${info.library_id}`">{{ info.library_name }}</a>
        <template v-if="info.imported_at"> · updated {{ shortDateTime(info.imported_at) }}</template>
      </p>
      <div class="row">
        <button type="button" class="btn" :disabled="busy" @click="runImport">{{ busy ? 'Reading ORCID…' : 'Update from ORCID' }}</button>
        <select v-model="style" aria-label="Citation style">
          <option v-for="s in STYLES" :key="s.value" :value="s.value">{{ s.label }}</option>
        </select>
        <button type="button" class="btn" :disabled="!info.count" @click="downloadText(`/api/me/cv.md?style=${style}`, 'publications.md')">↓ Publication list</button>
        <button type="button" class="btn btn-ghost" :disabled="!info.count" @click="downloadText('/api/me/cv.bib', 'publications.bib')">↓ BibTeX</button>
        <button type="button" class="btn btn-ghost small-btn" @click="editing = true">Change</button>
        <button type="button" class="btn btn-ghost small-btn" @click="forget">Forget</button>
      </div>
    </template>
    <form v-else class="stack-form" @submit.prevent="save()">
      <div>
        <label for="orcid-id">ORCID iD</label>
        <input id="orcid-id" v-model="form.orcid" placeholder="0000-0002-1825-0097" required />
      </div>
      <div>
        <label for="orcid-lib">File them in</label>
        <select id="orcid-lib" v-model="form.library_id" required>
          <option v-for="l in libraries" :key="l.id" :value="l.id">{{ l.name }}</option>
        </select>
        <p class="muted small help">Tagged “my-publications”, without PDFs; attach files later if you like.</p>
      </div>
      <div class="form-actions">
        <button v-if="info.orcid" type="button" class="btn btn-ghost" @click="editing = false">Cancel</button>
        <button class="btn btn-primary" :disabled="!form.library_id">Import my publications</button>
      </div>
    </form>
    <p v-if="message" class="small saved" role="status">{{ message }}</p>
    <p v-if="error" class="error-text small" role="alert">{{ error }}</p>
  </section>
</template>

<style scoped>
.row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-top: 8px; }
.row select { width: auto; }
.saved { color: var(--success, #2f9e44); }
</style>

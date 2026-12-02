<script setup>
import { onMounted, ref } from 'vue'
import { api, downloadBlob, pollJob, reportError } from '../../api.js'

const info = ref(null)
const busy = ref(false)
const message = ref('')
const error = ref('')

onMounted(load)

async function load() {
  try {
    info.value = await api('/api/admin/backups')
  } catch (e) {
    reportError(e, "Couldn't list backups")
  }
}

function size(n) {
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`
  if (n >= 1024 ** 2) return `${(n / 1024 ** 2).toFixed(1)} MB`
  return `${Math.max(1, Math.round(n / 1024))} KB`
}

async function backUpNow() {
  busy.value = true
  message.value = ''
  error.value = ''
  try {
    const job = await api('/api/admin/backups', { method: 'POST', body: {} })
    const report = await pollJob(job)
    message.value = `Backed up to ${report.name} (${size(report.bytes)}).`
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function remove(b) {
  if (!window.confirm(`Delete ${b.name}?`)) return
  try {
    await api(`/api/admin/backups/${b.name}`, { method: 'DELETE' })
    info.value.backups = info.value.backups.filter((x) => x.name !== b.name)
  } catch (e) {
    error.value = e.message
  }
}
</script>

<template>
  <section class="card block">
    <h2 class="block-title">Backups on this server</h2>
    <p v-if="info" class="muted small intro">
      Kept in <span class="mono">{{ info.folder }}</span>.
      <template v-if="info.interval_hours">A new one every {{ info.interval_hours }} hours; the newest {{ info.keep }} are kept.</template>
      <template v-else>Automatic backups are off.</template>
      Each holds a consistent copy of the database and manuscript files, with
      restore steps inside.
    </p>
    <p v-if="message" class="success small" role="status">{{ message }}</p>
    <p v-if="error" class="error-text small" role="alert">{{ error }}</p>
    <ul v-if="info?.backups.length" class="row-list">
      <li v-for="b in info.backups" :key="b.name">
        <span class="backup-cell">
          <strong class="mono">{{ b.name }}</strong>
          <span class="muted small">{{ new Date(b.created_at).toLocaleString() }} · {{ size(b.bytes) }}</span>
        </span>
        <span class="backup-actions">
          <button type="button" class="btn small-btn" @click="downloadBlob(`/api/admin/backups/${b.name}`, b.name)">Download</button>
          <button type="button" class="btn btn-danger small-btn" @click="remove(b)">Delete</button>
        </span>
      </li>
    </ul>
    <p v-else-if="info" class="muted small">No backups yet.</p>
    <div class="form-actions">
      <button type="button" class="btn btn-primary" :disabled="busy" @click="backUpNow">
        {{ busy ? 'Backing up…' : 'Back up now' }}
      </button>
    </div>
  </section>
</template>

<style scoped>
.backup-cell { display: flex; flex-direction: column; min-width: 0; }
.backup-cell .mono { overflow: hidden; text-overflow: ellipsis; }
.backup-actions { display: flex; gap: 8px; flex: none; }
</style>

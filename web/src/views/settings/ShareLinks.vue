<script setup>
import { onMounted, ref } from 'vue'
import { api, reportError } from '../../api.js'
import { refreshStatus } from './serverStore.js'

const shares = ref(null)
const error = ref('')

const STATUS = {
  active: { label: 'Active', cls: 'read', note: '' },
  expired: { label: 'Expired', cls: '', note: 'Past its expiry date; it no longer opens.' },
  orphaned: { label: 'Orphaned', cls: 'reading', note: 'Its creator no longer owns what it shares, so it no longer opens.' },
  disabled: { label: 'Paused', cls: 'reading', note: 'Public links are off server-wide; it opens again when they are back on.' },
}

onMounted(load)

async function load() {
  try {
    shares.value = await api('/api/admin/shares')
    error.value = ''
  } catch (e) {
    error.value = `Couldn't load share links: ${e.message}`
  }
}

function targetLink(share) {
  if (share.scope === 'library') return `/libraries/${share.target_id}`
  if (share.scope === 'project') return `/projects/${share.target_id}`
  return null
}

function when(value) {
  return value ? new Date(value).toLocaleDateString() : ''
}

async function revoke(share) {
  const name = share.label || share.target_name || `${share.scope} link`
  if (!window.confirm(`Revoke the public link “${name}”? Anyone holding it loses access at once.`)) return
  try {
    await api(`/api/admin/shares/${share.id}`, { method: 'DELETE' })
    shares.value = shares.value.filter((s) => s.id !== share.id)
    refreshStatus()
  } catch (e) {
    reportError(e, "Couldn't revoke the link")
  }
}
</script>

<template>
  <section class="card block" aria-labelledby="shares-title">
    <h2 id="shares-title" class="block-title">Share links on this server</h2>
    <p class="muted small intro">
      Every public link members have published. Links are stored hashed, so
      they can't be shown again — only revoked.
    </p>
    <p v-if="error" class="error-text small">{{ error }}</p>
    <p v-else-if="!shares" class="muted small">Loading…</p>
    <p v-else-if="!shares.length" class="muted small">No public links yet.</p>
    <ul v-else class="row-list share-list">
      <li v-for="share in shares" :key="share.id" class="share-row">
        <div class="share-main">
          <div class="share-head">
            <strong>{{ share.label || share.target_name || '(deleted)' }}</strong>
            <span class="badge" :class="STATUS[share.status]?.cls">{{ STATUS[share.status]?.label || share.status }}</span>
          </div>
          <span class="muted small">
            {{ share.scope }}
            <template v-if="share.target_name">
              ·
              <router-link v-if="targetLink(share)" :to="targetLink(share)">{{ share.target_name }}</router-link>
              <template v-else>{{ share.target_name }}</template>
            </template>
            · by {{ share.created_by?.name || 'a removed user' }} on {{ when(share.created_at) }}
          </span>
          <span class="muted small">
            {{ share.view_count }} view{{ share.view_count === 1 ? '' : 's' }}<template v-if="share.last_viewed_at">, last {{ when(share.last_viewed_at) }}</template>
            · {{ share.expires_at ? `expires ${when(share.expires_at)}` : 'no expiry' }}
            · {{ share.allow_downloads ? 'PDF downloads allowed' : 'no downloads' }}
          </span>
          <span v-if="STATUS[share.status]?.note" class="small note">{{ STATUS[share.status].note }}</span>
        </div>
        <button type="button" class="btn btn-danger small-btn" @click="revoke(share)">Revoke</button>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.share-row { align-items: flex-start !important; padding-top: 10px; border-top: 1px solid var(--border); }
.share-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.share-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.note { color: var(--reading); }
</style>

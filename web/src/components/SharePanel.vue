<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { api } from '../api.js'

const props = defineProps({
  scope: String,
  targetId: [String, Number],
  targets: { type: Array, default: () => [] },
})

const shares = ref([])
const error = ref('')
const busy = ref(false)
const justCreated = ref(null)
const copied = ref(false)
const form = ref({ scope: props.scope, target_id: props.targetId, allow_downloads: false, expires: '' })

const scopeWord = computed(() =>
  ({ library: 'library', collection: 'collection', project: 'project' })[form.value.scope]
)

onMounted(load)
watch(() => [form.value.scope, form.value.target_id], load)

let request = 0

async function load() {
  const current = ++request
  error.value = ''
  justCreated.value = null
  try {
    const result = await api(
      `/api/shares?scope=${form.value.scope}&target_id=${form.value.target_id}`
    )
    // Switching targets quickly: show the links of the target now selected.
    if (current === request) shares.value = result
  } catch (e) {
    if (current === request) error.value = e.message
  }
}

function pickTarget(value) {
  // "collection:4" or "library:2" — one select over everything shareable.
  const [scope, id] = value.split(':')
  form.value.scope = scope
  form.value.target_id = Number(id)
}

async function createShare() {
  busy.value = true
  error.value = ''
  copied.value = false
  try {
    justCreated.value = await api('/api/shares', {
      method: 'POST',
      body: {
        scope: form.value.scope,
        target_id: Number(form.value.target_id),
        allow_downloads: form.value.allow_downloads,
        expires_in_days: form.value.expires ? Number(form.value.expires) : null,
      },
    })
    shares.value = await api(
      `/api/shares?scope=${form.value.scope}&target_id=${form.value.target_id}`
    )
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

function linkFor(share) {
  return window.location.origin + share.path
}

async function copyLink() {
  try {
    await navigator.clipboard.writeText(linkFor(justCreated.value))
    copied.value = true
  } catch {
    copied.value = false
  }
}

async function revoke(share) {
  if (!window.confirm('Revoke this link? Anyone holding it loses access immediately.')) return
  error.value = ''
  try {
    await api(`/api/shares/${share.id}`, { method: 'DELETE' })
  } catch (e) {
    error.value = e.message
    return
  }
  if (justCreated.value?.id === share.id) justCreated.value = null
  await load()
}

function expiryLabel(share) {
  if (!share.expires_at) return 'never expires'
  const date = new Date(share.expires_at + (share.expires_at.endsWith('Z') ? '' : 'Z'))
  return `expires ${date.toLocaleDateString()}`
}
</script>

<template>
  <div class="share-panel">
    <p class="muted small">
      A share link works with no account and no password: <strong>anyone who has
      the link</strong> — and anyone they forward it to — can see the papers in
      it, read-only. Nothing else on this server is reachable from it: no other
      libraries, no notes, no highlights, no member names.
    </p>

    <form class="share-form" @submit.prevent="createShare()">
      <div v-if="targets.length > 1">
        <label for="share-target">Share</label>
        <select
          id="share-target" :value="`${form.scope}:${form.target_id}`"
          @change="pickTarget($event.target.value)"
        >
          <option v-for="t in targets" :key="`${t.scope}:${t.id}`" :value="`${t.scope}:${t.id}`">
            {{ t.label }}
          </option>
        </select>
      </div>

      <label class="check-row">
        <input v-model="form.allow_downloads" type="checkbox" />
        <span>
          Let visitors download the PDFs
          <span class="muted small block">
            Off by default. Titles, authors, and abstracts are bibliographic
            facts; the PDF files themselves are often licensed to you alone.
          </span>
        </span>
      </label>

      <div>
        <label for="share-expiry">Expires</label>
        <select id="share-expiry" v-model="form.expires">
          <option value="">Never — until I revoke it</option>
          <option value="7">In 7 days</option>
          <option value="30">In 30 days</option>
          <option value="90">In 90 days</option>
          <option value="365">In a year</option>
        </select>
      </div>

      <button class="btn btn-primary" :disabled="busy">
        {{ busy ? 'Creating…' : `🔗 Create link to this ${scopeWord}` }}
      </button>
    </form>

    <div v-if="justCreated" class="new-link card">
      <p class="small">
        Link created — copy it now, it isn't shown again (revoke it and make a
        new one if you lose it).
      </p>
      <div class="link-row">
        <input class="mono" :value="linkFor(justCreated)" readonly aria-label="Share link" />
        <button type="button" class="btn" @click="copyLink">{{ copied ? '✓ Copied' : 'Copy' }}</button>
      </div>
    </div>

    <p v-if="error" class="error-text">{{ error }}</p>

    <h3 class="section-title">Live links</h3>
    <ul v-if="shares.length" class="share-list">
      <li v-for="share in shares" :key="share.id">
        <span class="share-info">
          <span>{{ share.label }}</span>
          <span class="muted small">
            {{ share.paper_count }} papers ·
            {{ share.allow_downloads ? 'PDFs allowed' : 'no PDFs' }} ·
            {{ expiryLabel(share) }} ·
            {{ share.view_count ? `opened ${share.view_count}×` : 'never opened' }}
          </span>
        </span>
        <button class="btn btn-danger" @click="revoke(share)">Revoke</button>
      </li>
    </ul>
    <p v-else class="muted small">
      No links yet — this {{ scopeWord }} is private.
    </p>
  </div>
</template>

<style scoped>
.share-panel { display: flex; flex-direction: column; gap: 14px; }
.share-form { display: flex; flex-direction: column; gap: 14px; }
.check-row { display: flex; gap: 10px; align-items: flex-start; cursor: pointer; }
.check-row input { width: auto; margin-top: 3px; flex: none; }
.block { display: block; }
.share-form .btn-primary { align-self: flex-start; }

.new-link { padding: 14px; display: flex; flex-direction: column; gap: 10px; }
.link-row { display: flex; gap: 8px; }
.link-row input { flex: 1; min-width: 0; }

.section-title {
  font-size: 13px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-2);
  border-top: 1px solid var(--border);
  padding-top: 14px;
}
.share-list { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 10px; }
.share-list li { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
.share-info { display: flex; flex-direction: column; min-width: 0; }
</style>

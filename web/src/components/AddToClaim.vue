<script setup>
import { computed, ref } from 'vue'
import { api, reportError } from '../api.js'
import Modal from './Modal.vue'

const props = defineProps({ annotation: Object })

const open = ref(false)
const projects = ref([])
const projectId = ref('')
const claims = ref([])
const claimId = ref('')
const newText = ref('')
const stance = ref('supports')
const note = ref('')
const busy = ref(false)
const done = ref(null) // { projectId, claimText }
let claimsRequest = 0

const creatingNew = computed(() => claimId.value === 'new')
const canSubmit = computed(
  () => projectId.value && (creatingNew.value ? newText.value.trim() : claimId.value)
)

async function start() {
  open.value = true
  done.value = null
  note.value = ''
  newText.value = ''
  stance.value = 'supports'
  try {
    const all = await api('/api/projects')
    projects.value = all.filter((p) => ['editor', 'owner'].includes(p.my_role))
  } catch (e) {
    reportError(e, "Couldn't load your projects")
    open.value = false
    return
  }
  if (!projects.value.some((p) => p.id === Number(projectId.value))) {
    projectId.value = projects.value[0]?.id ?? ''
  }
  await loadClaims()
}

async function loadClaims() {
  const request = ++claimsRequest
  claims.value = []
  claimId.value = ''
  if (!projectId.value) return
  let found = []
  try {
    found = await api(`/api/projects/${projectId.value}/claims`)
  } catch (e) {
    reportError(e, "Couldn't load the project's claims")
  }
  if (request !== claimsRequest) return
  claims.value = found
  claimId.value = found.length ? found[found.length - 1].id : 'new'
}

async function submit() {
  if (!canSubmit.value) return
  busy.value = true
  const base = `/api/projects/${projectId.value}/claims`
  try {
    let id = claimId.value
    let text = claims.value.find((c) => c.id === id)?.text
    if (creatingNew.value) {
      const created = await api(base, { method: 'POST', body: { text: newText.value.trim() } })
      id = created.id
      text = created.text
    }
    await api(`${base}/${id}/evidence`, {
      method: 'POST',
      body: { annotation_id: props.annotation.id, stance: stance.value, note: note.value.trim() },
    })
    done.value = { projectId: projectId.value, claimText: text }
  } catch (e) {
    reportError(e, "Couldn't add the highlight to the claim")
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <button class="btn btn-ghost add-claim" title="Use this highlight as evidence for a claim"
    @click.stop="start">⚖ Add to claim</button>

  <Modal v-if="open" title="Add to claim" @close="open = false">
    <div @click.stop>
      <blockquote v-if="annotation.quote" class="atc-quote small">{{ annotation.quote }}</blockquote>
      <div v-if="done" class="atc-done">
        <p>Linked as <strong>{{ stance }}</strong> evidence for “{{ done.claimText }}”.</p>
        <div class="atc-actions">
          <router-link class="btn" :to="`/projects/${done.projectId}?tab=claims`">Open the ledger</router-link>
          <button class="btn btn-primary" @click="open = false">Done</button>
        </div>
      </div>
      <p v-else-if="!projects.length" class="muted small">
        You need a project you can edit to collect claims. Create one from Home.
      </p>
      <form v-else class="atc-form" @submit.prevent="submit()">
        <div>
          <label for="atc-project">Project</label>
          <select id="atc-project" v-model="projectId" @change="loadClaims()">
            <option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</option>
          </select>
        </div>
        <div>
          <label for="atc-claim">Claim</label>
          <select id="atc-claim" v-model="claimId">
            <option v-for="c in claims" :key="c.id" :value="c.id">{{ c.text }}</option>
            <option value="new">+ New claim…</option>
          </select>
          <input v-if="creatingNew" v-model="newText" class="atc-new" maxlength="1000"
            placeholder="State the claim" aria-label="New claim text" />
        </div>
        <fieldset class="atc-stance">
          <legend>This highlight…</legend>
          <label class="atc-option" :class="{ active: stance === 'supports' }">
            <input v-model="stance" type="radio" value="supports" /> supports it
          </label>
          <label class="atc-option" :class="{ active: stance === 'contradicts' }">
            <input v-model="stance" type="radio" value="contradicts" /> contradicts it
          </label>
        </fieldset>
        <input v-model="note" maxlength="500" placeholder="Optional note" aria-label="Note" />
        <button class="btn btn-primary" :disabled="busy || !canSubmit">
          {{ busy ? 'Adding…' : 'Add evidence' }}
        </button>
      </form>
    </div>
  </Modal>
</template>

<style scoped>
.add-claim { min-height: 26px; padding: 2px 8px; font-size: 12.5px; margin-top: 6px; }
.atc-quote {
  border-left: 3px solid var(--border-strong);
  padding: 2px 0 2px 9px;
  margin-bottom: 14px;
  color: var(--text-2);
  font-style: italic;
  overflow-wrap: anywhere;
}
.atc-form { display: flex; flex-direction: column; gap: 12px; }
.atc-new { margin-top: 8px; }
.atc-stance { border: none; padding: 0; margin: 0; display: flex; gap: 8px; flex-wrap: wrap; }
.atc-stance legend { font-size: 13px; font-weight: 550; color: var(--text-2); margin-bottom: 5px; }
.atc-option {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  padding: 6px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  color: var(--text);
  font-weight: 500;
  cursor: pointer;
}
.atc-option input { width: auto; }
.atc-option.active { border-color: var(--accent); background: var(--accent-soft); color: var(--accent-text); }
.atc-done { display: flex; flex-direction: column; gap: 12px; overflow-wrap: anywhere; }
.atc-actions { display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
</style>

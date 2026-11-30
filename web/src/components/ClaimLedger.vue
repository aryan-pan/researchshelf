<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, reportError } from '../api.js'
import Modal from './Modal.vue'

const props = defineProps({ projectId: [String, Number], canEdit: Boolean })
const emit = defineEmits(['count'])

const claims = ref([])
const loaded = ref(false)
const newText = ref('')
const creating = ref(false)
const editingId = ref(null)
const editText = ref('')
const filter = ref('')

const base = computed(() => `/api/projects/${props.projectId}/claims`)

const visibleClaims = computed(() => {
  const q = filter.value.trim().toLowerCase()
  if (!q) return claims.value
  return claims.value.filter((c) =>
    `${c.text} ${c.evidence.map((e) => `${e.quote} ${e.title} ${e.note}`).join(' ')}`
      .toLowerCase()
      .includes(q)
  )
})

watch(() => claims.value.length, (n) => emit('count', n))

onMounted(load)

async function load() {
  try {
    claims.value = await api(base.value)
  } catch (e) {
    reportError(e, "Couldn't load the claims")
  } finally {
    loaded.value = true
  }
}

function replace(updated) {
  claims.value = claims.value.map((c) => (c.id === updated.id ? updated : c))
}

function stanceOf(claim, stance) {
  return claim.evidence.filter((e) => e.stance === stance)
}

async function createClaim() {
  const text = newText.value.trim()
  if (!text) return
  creating.value = true
  try {
    const claim = await api(base.value, { method: 'POST', body: { text } })
    claims.value = [...claims.value, claim]
    newText.value = ''
  } catch (e) {
    reportError(e, "Couldn't add the claim")
  } finally {
    creating.value = false
  }
}

function startEdit(claim) {
  editingId.value = claim.id
  editText.value = claim.text
}

async function saveEdit(claim) {
  const text = editText.value.trim()
  if (!text) return
  try {
    replace(await api(`${base.value}/${claim.id}`, { method: 'PATCH', body: { text } }))
    editingId.value = null
  } catch (e) {
    reportError(e, "Couldn't save the claim")
  }
}

async function removeClaim(claim) {
  if (!window.confirm(`Delete this claim and its ${claim.evidence.length} evidence links?`)) return
  try {
    await api(`${base.value}/${claim.id}`, { method: 'DELETE' })
    claims.value = claims.value.filter((c) => c.id !== claim.id)
  } catch (e) {
    reportError(e, "Couldn't delete the claim")
  }
}

async function flipStance(claim, item) {
  const stance = item.stance === 'supports' ? 'contradicts' : 'supports'
  try {
    replace(await api(`${base.value}/${claim.id}/evidence/${item.id}`, {
      method: 'PATCH', body: { stance },
    }))
  } catch (e) {
    reportError(e, "Couldn't change the stance")
  }
}

async function unlink(claim, item) {
  try {
    await api(`${base.value}/${claim.id}/evidence/${item.id}`, { method: 'DELETE' })
    replace({ ...claim, evidence: claim.evidence.filter((e) => e.id !== item.id) })
  } catch (e) {
    reportError(e, "Couldn't remove the evidence")
  }
}

function readerLink(item) {
  if (item.kind !== 'highlight') return `/papers/${item.paper_id}`
  const params = new URLSearchParams()
  if (item.page) params.set('page', item.page)
  if (item.annotation_id) params.set('hl', item.annotation_id)
  return `/papers/${item.paper_id}/read?${params}`
}

/* ---------- attach evidence: search the caller's own highlights ---------- */

const picking = ref(null) // the claim evidence is being attached to
const query = ref('')
const hits = ref([])
const searching = ref(false)
const searched = ref(false)
const note = ref('')
let timer = null
let searchRequest = 0

watch(query, () => {
  clearTimeout(timer)
  timer = setTimeout(search, 250)
})
onBeforeUnmount(() => clearTimeout(timer))

function openPicker(claim) {
  picking.value = claim
  query.value = ''
  note.value = ''
  hits.value = []
  searched.value = false
}

async function search() {
  const request = ++searchRequest
  const q = query.value.trim()
  if (q.length < 2) {
    hits.value = []
    searched.value = false
    searching.value = false
    return
  }
  searching.value = true
  let found = []
  try {
    found = await api(`/api/evidence?q=${encodeURIComponent(q)}`)
  } catch (e) {
    reportError(e, "Couldn't search your highlights")
  }
  if (request !== searchRequest) return
  hits.value = found
  searched.value = true
  searching.value = false
}

function linkedAlready(hit) {
  const claim = picking.value
  if (!claim) return null
  return claim.evidence.find((e) =>
    hit.annotation_id
      ? e.annotation_id === hit.annotation_id
      : e.kind === 'paper' && e.paper_id === hit.paper_id
  )
}

async function attach(hit, stance) {
  const claim = picking.value
  const target = hit.annotation_id ? { annotation_id: hit.annotation_id } : { paper_id: hit.paper_id }
  try {
    const updated = await api(`${base.value}/${claim.id}/evidence`, {
      method: 'POST',
      body: { ...target, stance, note: note.value.trim() },
    })
    replace(updated)
    picking.value = updated
  } catch (e) {
    reportError(e, "Couldn't attach the evidence")
  }
}
</script>

<template>
  <div class="ledger">
    <p class="muted small ledger-intro">
      Assertions this project makes, each backed by the passages that support
      or contradict it. Agents see the ledger in the project brief.
    </p>

    <form v-if="canEdit" class="claim-new" @submit.prevent="createClaim()">
      <input
        v-model="newText" maxlength="1000" aria-label="New claim"
        placeholder="A claim, e.g. “Warmup stabilizes early training”"
      />
      <button class="btn btn-primary" :disabled="creating || !newText.trim()">Add claim</button>
    </form>

    <input
      v-if="claims.length > 3" v-model="filter" type="search" class="claim-filter"
      placeholder="Filter claims and evidence…" aria-label="Filter claims"
    />

    <ul v-if="visibleClaims.length" class="claim-list">
      <li v-for="claim in visibleClaims" :key="claim.id" class="card claim">
        <div class="claim-head">
          <form v-if="editingId === claim.id" class="claim-edit" @submit.prevent="saveEdit(claim)">
            <textarea v-model="editText" rows="2" maxlength="1000" aria-label="Claim text" />
            <div class="claim-edit-actions">
              <button type="button" class="btn btn-ghost" @click="editingId = null">Cancel</button>
              <button class="btn btn-primary" :disabled="!editText.trim()">Save</button>
            </div>
          </form>
          <template v-else>
            <h3 class="display claim-text">{{ claim.text }}</h3>
            <div v-if="canEdit" class="claim-actions">
              <button class="btn btn-ghost btn-sm" @click="openPicker(claim)">+ Evidence</button>
              <button class="btn btn-ghost btn-icon btn-sm" aria-label="Edit claim"
                @click="startEdit(claim)">✎</button>
              <button class="btn btn-ghost btn-icon btn-sm" aria-label="Delete claim"
                @click="removeClaim(claim)">✕</button>
            </div>
          </template>
        </div>
        <p class="muted small claim-meta">
          {{ claim.author || 'Someone' }} ·
          <span class="stance-count supports">{{ stanceOf(claim, 'supports').length }} supporting</span> ·
          <span class="stance-count contradicts">{{ stanceOf(claim, 'contradicts').length }} contradicting</span>
        </p>

        <div v-if="claim.evidence.length" class="stances">
          <section
            v-for="stance in ['supports', 'contradicts']" :key="stance"
            class="stance-col" :class="stance"
          >
            <h4 class="stance-title">{{ stance === 'supports' ? 'Supports' : 'Contradicts' }}</h4>
            <p v-if="!stanceOf(claim, stance).length" class="muted small">Nothing yet.</p>
            <ul class="evidence-list">
              <li v-for="item in stanceOf(claim, stance)" :key="item.id" class="evidence">
                <template v-if="item.openable">
                  <blockquote v-if="item.kind === 'highlight'" class="ev-quote">{{ item.quote }}</blockquote>
                  <span class="ev-source small">
                    <span v-if="item.kind === 'paper'" class="badge">whole paper</span>
                    <router-link :to="readerLink(item)" class="ev-link">
                      {{ item.title }}<template v-if="item.year"> ({{ item.year }})</template><template
                        v-if="item.page"> · p. {{ item.page }}</template>
                    </router-link>
                  </span>
                </template>
                <p v-else class="muted small ev-locked">
                  🔒 Evidence from a library you can't access<template v-if="item.title"> — {{ item.title }}</template>
                </p>
                <p v-if="item.note" class="ev-note small">{{ item.note }}</p>
                <span class="ev-foot muted small">
                  <span v-if="item.added_by">added by {{ item.added_by }}</span>
                  <span v-if="canEdit" class="ev-actions">
                    <button class="btn btn-ghost btn-sm" @click="flipStance(claim, item)">
                      Move to {{ item.stance === 'supports' ? 'contradicts' : 'supports' }}
                    </button>
                    <button class="btn btn-ghost btn-icon btn-sm" aria-label="Remove evidence"
                      @click="unlink(claim, item)">✕</button>
                  </span>
                </span>
              </li>
            </ul>
          </section>
        </div>
        <p v-else class="muted small no-evidence">
          No evidence yet.<template v-if="canEdit"> Attach highlights with “+ Evidence”, or
            from the reader with “Add to claim”.</template>
        </p>
      </li>
    </ul>
    <div v-else-if="loaded" class="empty card">
      <span class="glyph">⚖️</span>
      <template v-if="claims.length">No claims match this filter.</template>
      <template v-else-if="canEdit">
        No claims yet. Write down what this project asserts, then back each
        claim with the passages you've highlighted.
      </template>
      <template v-else>No claims in this project yet.</template>
    </div>

    <Modal v-if="picking" title="Attach evidence" wide @close="picking = null">
      <p class="muted small picker-claim">For: <strong>{{ picking.text }}</strong></p>
      <input
        v-model="query" type="search" class="picker-search" autofocus
        placeholder="Search your highlights and notes…" aria-label="Search your highlights"
      />
      <input v-model="note" maxlength="500" class="picker-note"
        placeholder="Optional note for this link (e.g. “Table 3, n = 40”)" aria-label="Note" />
      <ul v-if="hits.length" class="hit-list">
        <li v-for="hit in hits" :key="`${hit.kind}-${hit.annotation_id || hit.paper_id}-${hit.passage.slice(0, 24)}`"
          class="hit">
          <span class="hit-passage">{{ hit.passage }}</span>
          <span class="muted small hit-meta">
            <span class="badge">{{ hit.kind === 'note' ? 'note → whole paper' : 'highlight' }}</span>
            {{ hit.title }}<template v-if="hit.page"> · p. {{ hit.page }}</template>
          </span>
          <span class="hit-actions">
            <span v-if="linkedAlready(hit)" class="small linked">
              Linked as {{ linkedAlready(hit).stance }}
            </span>
            <button class="btn btn-sm stance-btn supports" @click="attach(hit, 'supports')">Supports</button>
            <button class="btn btn-sm stance-btn contradicts" @click="attach(hit, 'contradicts')">Contradicts</button>
          </span>
        </li>
      </ul>
      <p v-else-if="searching" class="muted small">Searching…</p>
      <p v-else-if="searched" class="muted small">Nothing in your highlights or notes matches that.</p>
      <p v-else class="muted small">
        Type at least two characters to search what you have highlighted.
        To attach someone else's highlight, open it in the reader and use “Add to claim”.
      </p>
    </Modal>
  </div>
</template>

<style scoped>
.ledger-intro { margin-bottom: 12px; max-width: 680px; }
.claim-new { display: flex; gap: 8px; margin-bottom: 12px; }
.claim-new input { flex: 1; min-width: 0; }
.claim-filter { max-width: 320px; margin-bottom: 12px; }

.claim-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 12px; }
.claim { padding: 16px; display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.claim-head { display: flex; align-items: flex-start; gap: 10px; justify-content: space-between; }
.claim-text { font-size: 17px; overflow-wrap: anywhere; }
.claim-actions { display: flex; gap: 2px; flex: none; }
.claim-edit { display: flex; flex-direction: column; gap: 8px; flex: 1; }
.claim-edit-actions { display: flex; justify-content: flex-end; gap: 8px; }
.btn-sm { min-height: 30px; padding: 4px 10px; font-size: 13px; }
.btn-icon.btn-sm { min-width: 30px; padding: 4px; }

.stance-count.supports { color: var(--read); }
.stance-count.contradicts { color: var(--danger); }

.stances { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 720px) {
  .stances { grid-template-columns: 1fr; }
}
.stance-col {
  border-top: 2px solid var(--border);
  padding-top: 8px;
  min-width: 0;
}
.stance-col.supports { border-top-color: var(--read); }
.stance-col.contradicts { border-top-color: var(--danger); }
.stance-title {
  font-size: 12px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  margin-bottom: 6px;
}
.supports .stance-title { color: var(--read); }
.contradicts .stance-title { color: var(--danger); }

.evidence-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.evidence {
  background: var(--surface-2);
  border-radius: var(--radius-sm);
  padding: 9px 11px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.ev-quote {
  font-family: var(--font-display);
  line-height: 1.5;
  border-left: 2px solid var(--border-strong);
  padding-left: 9px;
  overflow-wrap: anywhere;
}
.ev-source { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.ev-link { overflow-wrap: anywhere; }
.ev-note { color: var(--text-2); font-style: italic; overflow-wrap: anywhere; }
.ev-locked { overflow-wrap: anywhere; }
.ev-foot { display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; }
.ev-actions { display: flex; align-items: center; gap: 2px; margin-left: auto; }
.no-evidence { padding: 4px 0; }

.picker-claim { margin-bottom: 10px; overflow-wrap: anywhere; }
.picker-search, .picker-note { margin-bottom: 10px; }
.hit-list {
  list-style: none;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 46vh;
  overflow-y: auto;
}
.hit {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
}
.hit-passage {
  font-family: var(--font-display);
  line-height: 1.5;
  border-left: 2px solid var(--accent);
  padding-left: 10px;
  overflow-wrap: anywhere;
}
.hit-meta { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.hit-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; align-items: center; gap: 6px; }
.linked { color: var(--accent-text); margin-right: auto; }
.stance-btn.supports { color: var(--read); border-color: var(--read-soft); background: var(--read-soft); }
.stance-btn.contradicts { color: var(--danger); border-color: var(--danger-soft); background: var(--danger-soft); }
</style>

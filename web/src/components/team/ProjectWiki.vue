<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, reportError } from '../../api.js'
import { shortDateTime } from '../../utcdate.js'
import { renderMarkdown } from '../../markdown.js'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  canEdit: Boolean,
})
const emit = defineEmits(['count'])

const pages = ref(null)
const current = ref(null)
const editing = ref(null) // {slug|null, title, body_md, pinned}
const history = ref(null)

const html = computed(() => (current.value ? renderMarkdown(current.value.body_md || '') : ''))
const base = computed(() => `/api/projects/${props.projectId}/wiki`)

onMounted(async () => {
  await loadPages()
  if (pages.value?.length) open(pages.value[0].slug)
})

async function loadPages() {
  try {
    pages.value = await api(base.value)
    emit('count', pages.value.length)
  } catch (e) {
    reportError(e, "Couldn't load the wiki")
  }
}

async function open(slug) {
  editing.value = null
  history.value = null
  try {
    current.value = await api(`${base.value}/${slug}`)
  } catch (e) {
    reportError(e, "Couldn't open the page")
  }
}

function startNew() {
  history.value = null
  editing.value = { slug: null, title: '', body_md: '', pinned: !pages.value?.length }
}

function startEdit() {
  editing.value = { ...current.value }
}

async function save() {
  const { slug, title, body_md, pinned } = editing.value
  try {
    current.value = slug
      ? await api(`${base.value}/${slug}`, { method: 'PUT', body: { title, body_md, pinned } })
      : await api(base.value, { method: 'POST', body: { title, body_md, pinned } })
    editing.value = null
    await loadPages()
  } catch (e) {
    reportError(e, "Couldn't save the page")
  }
}

async function remove() {
  if (!window.confirm(`Delete “${current.value.title}” and its history?`)) return
  try {
    await api(`${base.value}/${current.value.slug}`, { method: 'DELETE' })
  } catch (e) {
    reportError(e, "Couldn't delete the page")
    return
  }
  current.value = null
  await loadPages()
  if (pages.value.length) open(pages.value[0].slug)
}

async function showHistory() {
  history.value = await api(`${base.value}/${current.value.slug}/history`).catch((e) => {
    reportError(e, "Couldn't load the history")
    return null
  })
}

function restore(rev) {
  editing.value = { ...current.value, title: rev.title, body_md: rev.body_md }
  history.value = null
}
</script>

<template>
  <div class="wiki">
    <nav class="pages" aria-label="Wiki pages">
      <button
        v-for="p in pages || []" :key="p.slug" type="button" class="page-link"
        :class="{ active: current?.slug === p.slug }" @click="open(p.slug)"
      ><span v-if="p.pinned" aria-label="Pinned">📌 </span>{{ p.title }}</button>
      <button v-if="canEdit" type="button" class="btn btn-ghost small-btn" @click="startNew">+ New page</button>
    </nav>
    <div class="content card">
      <form v-if="editing" class="editor" @submit.prevent="save()">
        <input v-model="editing.title" maxlength="200" placeholder="Page title" aria-label="Title" required />
        <textarea v-model="editing.body_md" rows="16" aria-label="Page text (Markdown)"
          placeholder="Markdown. Link papers with /papers/123 — e.g. an onboarding reading list, lab conventions, how to run the cluster…"></textarea>
        <div class="row">
          <label class="small"><input v-model="editing.pinned" type="checkbox" /> Pin to the top</label>
          <span class="spacer"></span>
          <button type="button" class="btn btn-ghost" @click="editing = null">Cancel</button>
          <button class="btn btn-primary" :disabled="!editing.title.trim()">Save</button>
        </div>
      </form>
      <template v-else-if="current">
        <div class="row head">
          <h2 class="title">{{ current.title }}</h2>
          <span class="spacer"></span>
          <button type="button" class="btn btn-ghost small-btn" @click="showHistory">History</button>
          <template v-if="canEdit">
            <button type="button" class="btn small-btn" @click="startEdit">Edit</button>
            <button type="button" class="btn btn-ghost small-btn" @click="remove">Delete</button>
          </template>
        </div>
        <p class="small muted">Last edited {{ shortDateTime(current.updated_at) }}<template v-if="current.updated_by_name"> by {{ current.updated_by_name }}</template></p>
        <!-- renderMarkdown escapes its input. -->
        <div class="body" v-html="html"></div>
        <div v-if="history" class="history">
          <p v-if="!history.length" class="small muted">No earlier versions.</p>
          <div v-for="r in history" :key="r.id" class="rev">
            <span class="small">{{ shortDateTime(r.edited_at) }} · {{ r.edited_by_name || 'someone' }}</span>
            <button v-if="canEdit" type="button" class="btn btn-ghost small-btn" @click="restore(r)">Restore…</button>
          </div>
        </div>
      </template>
      <p v-else-if="pages && !pages.length" class="muted small">
        No pages yet. A wiki keeps what a newcomer needs: a reading list to start with,
        lab conventions, how-tos.
      </p>
    </div>
  </div>
</template>

<style scoped>
.wiki { display: grid; grid-template-columns: 200px minmax(0, 1fr); gap: 14px; align-items: start; }
@media (max-width: 760px) { .wiki { grid-template-columns: 1fr; } }
.pages { display: flex; flex-direction: column; gap: 2px; }
@media (max-width: 760px) { .pages { flex-direction: row; flex-wrap: wrap; } }
.page-link { text-align: left; border: 0; background: transparent; padding: 6px 10px; border-radius: var(--radius-sm); color: var(--text); cursor: pointer; font-size: 14px; }
.page-link:hover { background: var(--surface-2); }
.page-link.active { background: var(--accent-soft); color: var(--accent); }
.content { padding: 14px 18px; min-height: 120px; }
.row label input { width: auto; min-height: 0; }
.row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.spacer { flex: 1; }
.title { margin: 0; font-size: 20px; }
.head { margin-bottom: 2px; }
.body { line-height: 1.6; }
.editor { display: flex; flex-direction: column; gap: 8px; }
.editor textarea { font-family: var(--mono, monospace); font-size: 13.5px; }
.history { border-top: 1px solid var(--border); margin-top: 14px; padding-top: 10px; }
.rev { display: flex; justify-content: space-between; align-items: center; }
</style>

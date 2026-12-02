<script setup>
// Review comments on a manuscript: threads, optionally on a quoted
// passage, with replies and resolve/reopen.
import { computed, onMounted, ref } from 'vue'
import { api, reportError } from '../api.js'
import { shortDateTime } from '../utcdate.js'

const props = defineProps({
  manuscriptId: { type: Number, required: true },
  selection: { type: String, default: '' },
  focus: { type: Number, default: null },
})
const emit = defineEmits(['locate', 'count'])

const threads = ref([])
const loading = ref(true)
const body = ref('')
const quote = ref(props.selection.trim().slice(0, 2000))
const showResolved = ref(false)
const replies = ref({})
const editing = ref(null)
const editText = ref('')
const busy = ref(false)

function apply(list) {
  threads.value = list
  emit('count', list.filter((t) => !t.resolved_at).length)
}

onMounted(async () => {
  try {
    apply(await api(`/api/manuscripts/${props.manuscriptId}/comments`))
    if (props.focus) {
      const target = threads.value.find((t) => t.id === props.focus)
      if (target?.resolved_at) showResolved.value = true
      setTimeout(() => document.getElementById(`thread-${props.focus}`)?.scrollIntoView({ block: 'center' }), 50)
    }
  } catch (e) {
    reportError(e, "Couldn't load comments")
  } finally {
    loading.value = false
  }
})

const shown = computed(() => threads.value.filter((t) => showResolved.value || !t.resolved_at))
const resolvedCount = computed(() => threads.value.filter((t) => t.resolved_at).length)

async function send(path, options) {
  busy.value = true
  try {
    apply(await api(`/api/manuscripts/${props.manuscriptId}/comments${path}`, options))
    return true
  } catch (e) {
    reportError(e, "Couldn't save the comment")
    return false
  } finally {
    busy.value = false
  }
}

async function post() {
  if (!body.value.trim()) return
  if (await send('', { method: 'POST', body: { body: body.value, quote: quote.value } })) {
    body.value = ''
    quote.value = ''
  }
}

async function reply(thread) {
  const text = (replies.value[thread.id] || '').trim()
  if (!text) return
  if (await send('', { method: 'POST', body: { body: text, parent_id: thread.id } })) {
    replies.value[thread.id] = ''
  }
}

function setResolved(thread, resolved) {
  return send(`/${thread.id}`, { method: 'PATCH', body: { resolved } })
}

function startEdit(comment) {
  editing.value = comment.id
  editText.value = comment.body
}

async function saveEdit(comment) {
  if (await send(`/${comment.id}`, { method: 'PATCH', body: { body: editText.value } })) {
    editing.value = null
  }
}

function remove(comment) {
  if (!window.confirm(comment.parent_id ? 'Delete this reply?' : 'Delete this thread and its replies?')) return
  return send(`/${comment.id}`, { method: 'DELETE' })
}
</script>

<template>
  <div class="comments">
    <form class="new" @submit.prevent="post()">
      <blockquote v-if="quote" class="quote">
        {{ quote.length > 300 ? quote.slice(0, 300) + '…' : quote }}
        <button type="button" class="btn btn-ghost btn-icon" aria-label="Remove the quote"
          @click="quote = ''">✕</button>
      </blockquote>
      <p v-else class="muted small">Select text in the editor before opening comments to comment on it.</p>
      <textarea v-model="body" rows="3" placeholder="Add a comment…" aria-label="New comment"></textarea>
      <button class="btn btn-primary" :disabled="busy || !body.trim()">Comment</button>
    </form>

    <p v-if="loading" class="muted small">Loading…</p>
    <p v-else-if="!shown.length" class="muted small">No open comments.</p>
    <label v-if="resolvedCount" class="small toggle">
      <input v-model="showResolved" type="checkbox" /> Show {{ resolvedCount }} resolved
    </label>

    <article v-for="t in shown" :id="`thread-${t.id}`" :key="t.id" class="thread"
      :class="{ resolved: t.resolved_at, focused: t.id === focus }">
      <button v-if="t.quote" class="quote quote-link" title="Find this passage in the editor"
        @click="emit('locate', t.quote)">{{ t.quote.length > 300 ? t.quote.slice(0, 300) + '…' : t.quote }}</button>
      <div v-for="c in [t, ...t.replies]" :key="c.id" class="comment">
        <div class="meta small">
          <strong>{{ c.author_name }}</strong>
          <span class="muted">{{ shortDateTime(c.created_at) }}</span>
          <span class="spacer"></span>
          <button v-if="c.can_edit && editing !== c.id" class="btn btn-ghost btn-sm" @click="startEdit(c)">Edit</button>
          <button v-if="c.can_edit || c.can_resolve" class="btn btn-ghost btn-sm" @click="remove(c)">Delete</button>
        </div>
        <form v-if="editing === c.id" class="edit" @submit.prevent="saveEdit(c)">
          <textarea v-model="editText" rows="3" aria-label="Edit comment"></textarea>
          <div class="row-actions">
            <button type="button" class="btn btn-ghost" @click="editing = null">Cancel</button>
            <button class="btn btn-primary" :disabled="!editText.trim()">Save</button>
          </div>
        </form>
        <p v-else class="body">{{ c.body }}</p>
      </div>
      <p v-if="t.resolved_at" class="muted small">Resolved by {{ t.resolved_by_name }} · {{ shortDateTime(t.resolved_at) }}</p>
      <form class="reply" @submit.prevent="reply(t)">
        <input v-model="replies[t.id]" placeholder="Reply…" :aria-label="`Reply to ${t.author_name}`" />
        <button class="btn" :disabled="busy || !(replies[t.id] || '').trim()">Reply</button>
        <button v-if="t.can_resolve" type="button" class="btn btn-ghost"
          @click="setResolved(t, !t.resolved_at)">{{ t.resolved_at ? 'Reopen' : '✓ Resolve' }}</button>
      </form>
    </article>
  </div>
</template>

<style scoped>
.comments { display: flex; flex-direction: column; gap: 12px; }
.new, .edit { display: flex; flex-direction: column; gap: 6px; }
.new .btn-primary { align-self: flex-end; }
.quote {
  margin: 0; padding: 6px 10px; border-left: 3px solid var(--accent); background: var(--surface-2);
  font-style: italic; color: var(--text-2); display: flex; gap: 6px; align-items: flex-start;
  white-space: pre-wrap; overflow-wrap: anywhere; font-size: 13px;
}
.quote-link { width: 100%; text-align: left; border-top: 0; border-right: 0; border-bottom: 0; cursor: pointer; font: inherit; font-style: italic; }
.thread { border: 1px solid var(--border); border-radius: var(--radius-sm, 8px); padding: 10px 12px; display: flex; flex-direction: column; gap: 8px; }
.thread.resolved { opacity: 0.7; }
.thread.focused { border-color: var(--accent); }
.comment .meta { display: flex; gap: 8px; align-items: center; }
.spacer { flex: 1; }
.body { margin: 2px 0 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.reply { display: flex; gap: 6px; }
.reply input { flex: 1; min-width: 0; }
.row-actions { display: flex; gap: 6px; justify-content: flex-end; }
.btn-sm { padding: 2px 8px; font-size: 12px; }
.toggle { display: flex; gap: 6px; align-items: center; }
</style>

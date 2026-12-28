<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, reportError } from '../api.js'

const POLL_MS = 60_000

const router = useRouter()
const open = ref(false)
const unread = ref(0)
const items = ref(null)
const root = ref(null)
let timer = null

async function poll() {
  if (document.hidden) return
  try {
    unread.value = (await api('/api/me/notifications/unread')).unread
  } catch {}
}

async function load() {
  try {
    const data = await api('/api/me/notifications?limit=30')
    items.value = data.items
    unread.value = data.unread
  } catch (e) {
    reportError(e, "Couldn't load notifications")
  }
}

function toggle() {
  open.value = !open.value
  if (open.value) load()
}

async function markAll() {
  try {
    unread.value = (await api('/api/me/notifications/read', { method: 'POST', body: { all: true } })).unread
    const now = new Date().toISOString()
    items.value = (items.value || []).map((n) => ({ ...n, read_at: n.read_at || now }))
  } catch (e) {
    reportError(e, "Couldn't mark notifications read")
  }
}

async function openItem(item) {
  open.value = false
  if (!item.read_at) {
    item.read_at = new Date().toISOString()
    api('/api/me/notifications/read', { method: 'POST', body: { ids: [item.id] } })
      .then((r) => (unread.value = r.unread))
      .catch(() => {})
  }
  if (item.link) router.push(item.link)
}

function ago(value) {
  const date = new Date(value.endsWith('Z') || value.includes('+') ? value : `${value}Z`)
  const minutes = Math.round((Date.now() - date) / 60000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours} h ago`
  const days = Math.round(hours / 24)
  if (days < 7) return `${days} d ago`
  return date.toLocaleDateString()
}

const ICONS = { inbox: '📥', reply: '💬', membership: '👥', integrity: '⚠️', notebook: '📓', manuscript: '✍️', alerts: '🔔', server: '⬆️' }

function onDocClick(e) {
  if (open.value && root.value && !root.value.contains(e.target)) open.value = false
}
function onKey(e) {
  if (e.key === 'Escape') open.value = false
}
function onVisible() {
  if (!document.hidden) poll()
}

onMounted(() => {
  poll()
  timer = setInterval(poll, POLL_MS)
  document.addEventListener('click', onDocClick)
  document.addEventListener('keydown', onKey)
  document.addEventListener('visibilitychange', onVisible)
})
onUnmounted(() => {
  clearInterval(timer)
  document.removeEventListener('click', onDocClick)
  document.removeEventListener('keydown', onKey)
  document.removeEventListener('visibilitychange', onVisible)
})
</script>

<template>
  <div ref="root" class="bell">
    <button class="btn btn-ghost btn-icon bell-btn" :aria-expanded="open"
      :aria-label="unread ? `Notifications, ${unread} unread` : 'Notifications'"
      title="Notifications" @click="toggle">
      🔔<span v-if="unread" class="bell-count">{{ unread > 99 ? '99+' : unread }}</span>
    </button>
    <div v-if="open" class="bell-panel card" role="dialog" aria-label="Notifications">
      <div class="bell-head">
        <strong>Notifications</strong>
        <button v-if="unread" class="btn btn-ghost small" @click="markAll">Mark all read</button>
      </div>
      <p v-if="items === null" class="muted small bell-empty">Loading…</p>
      <p v-else-if="!items.length" class="muted small bell-empty">
        Nothing yet. New inbox papers, replies to your highlights and integrity
        findings show up here.
      </p>
      <ul v-else class="bell-list">
        <li v-for="n in items" :key="n.id">
          <button class="bell-item" :class="{ unread: !n.read_at }" @click="openItem(n)">
            <span class="bell-icon" aria-hidden="true">{{ ICONS[n.kind] || '•' }}</span>
            <span class="bell-text">
              <span class="bell-title">{{ n.title }}</span>
              <span v-if="n.body" class="bell-body muted small">{{ n.body }}</span>
              <span class="muted small">{{ ago(n.created_at) }}</span>
            </span>
            <span v-if="!n.read_at" class="dot bell-dot" aria-label="Unread" />
          </button>
        </li>
      </ul>
      <router-link to="/settings/notifications" class="bell-foot small" @click="open = false">
        Notification settings — email, ntfy, webhooks
      </router-link>
    </div>
  </div>
</template>

<style scoped>
.bell { position: relative; }
.bell-btn { position: relative; }
.bell-count {
  position: absolute;
  top: 2px;
  right: 0;
  min-width: 17px;
  height: 17px;
  padding: 0 4px;
  border-radius: 999px;
  background: var(--accent);
  color: var(--on-accent);
  font-size: 10.5px;
  font-weight: 700;
  line-height: 17px;
  text-align: center;
}
.bell-panel {
  position: absolute;
  right: 0;
  top: calc(100% + 8px);
  width: min(380px, calc(100vw - 24px));
  max-height: min(520px, 75vh);
  display: flex;
  flex-direction: column;
  box-shadow: var(--shadow-lg);
  z-index: 40;
  overflow: hidden;
}
@media (max-width: 520px) {
  .bell-panel { position: fixed; left: 12px; right: 12px; top: calc(64px + env(safe-area-inset-top)); width: auto; }
}
.bell-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px 10px 16px;
  border-bottom: 1px solid var(--border);
}
.bell-empty { padding: 18px 16px; margin: 0; }
.bell-list { list-style: none; margin: 0; padding: 4px 0; overflow-y: auto; }
.bell-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  padding: 10px 16px;
  border: 0;
  background: transparent;
  color: var(--text);
  text-align: left;
  font: inherit;
  cursor: pointer;
}
.bell-item:hover { background: var(--surface-2); }
.bell-item.unread .bell-title { font-weight: 650; }
.bell-icon { flex: none; width: 20px; text-align: center; }
.bell-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1; }
.bell-title { font-size: 14px; line-height: 1.35; }
.bell-body {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.bell-dot { background: var(--accent); margin-top: 6px; }
.bell-foot {
  display: block;
  padding: 10px 16px;
  border-top: 1px solid var(--border);
  color: var(--text-2);
}
</style>

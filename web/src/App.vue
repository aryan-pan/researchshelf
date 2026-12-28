<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, currentUser, flash, loadCurrentUser, logout, token } from './api.js'
import { loadPrefs } from './prefs.js'
import { online } from './offline.js'
import { hideToast, toast } from './undo.js'
import FindPapers from './components/FindPapers.vue'
import { findOpen as showFind, findStart, openFind } from './find.js'
import NotificationBell from './components/NotificationBell.vue'
import PlayerBar from './components/PlayerBar.vue'
import { player } from './player.js'

const route = useRoute()
const bare = computed(() => route.meta.bare)
const serverName = ref('ResearchShelf')
let flashTimer = null

watch(flash, (message) => {
  clearTimeout(flashTimer)
  if (message) flashTimer = setTimeout(() => (flash.value = ''), 8000)
})
watch(() => route.path, () => (flash.value = ''))

function onKey(e) {
  if (bare.value || !currentUser.value) return
  const el = document.activeElement
  const typing = el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)
  const cmdK = (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k'
  const slash = e.key === '/' && !typing
  if (cmdK || slash) {
    e.preventDefault()
    openFind()
  }
}

onMounted(async () => {
  if (token.value) {
    loadCurrentUser()
    loadPrefs()
  }
  window.addEventListener('keydown', onKey)
  try {
    serverName.value = (await api('/api/auth/status')).server_name
  } catch {}
})

onUnmounted(() => {
  window.removeEventListener('keydown', onKey)
  clearTimeout(flashTimer)
})
</script>

<template>
  <div v-if="flash" class="flash" role="alert">
    <span>{{ flash }}</span>
    <button class="btn btn-ghost btn-icon" aria-label="Dismiss" @click="flash = ''">✕</button>
  </div>
  <div v-if="toast && !flash" class="toast" role="status">
    <span>{{ toast.text }}</span>
    <button
      v-if="toast.action" class="btn btn-ghost toast-action"
      @click="() => { const run = toast.action.run; hideToast(); run() }"
    >{{ toast.action.label }}</button>
    <button class="btn btn-ghost btn-icon" aria-label="Dismiss" @click="hideToast()">✕</button>
  </div>
  <div v-if="!online" class="offline-bar" role="status">
    Offline — papers you saved for offline reading still open; changes won't save until you reconnect.
  </div>
  <div v-if="bare" class="bare">
    <router-view :key="route.path" />
  </div>
  <div v-else class="shell">
    <header class="topbar">
      <router-link to="/" class="brand display">
        <span class="brand-mark">{{ serverName.slice(0, 2) }}</span>{{ serverName.slice(2) }}
      </router-link>
      <div class="topbar-right" v-if="currentUser">
        <button v-if="route.path !== '/'" class="btn btn-ghost find-btn" @click="openFind()"
          title="Search your shelf and arXiv/OpenAlex (press / or ⌘K)">
          🔍 <span class="find-label">Search</span>
        </button>
        <router-link to="/notebook" class="btn btn-ghost nb-link" title="Research notebook">
          📓 <span class="find-label">Notebook</span>
        </router-link>
        <router-link to="/alerts" class="btn btn-ghost nb-link" title="For you: followed authors, citations, recommendations">
          ✦ <span class="find-label">For you</span>
        </router-link>
        <NotificationBell />
        <span class="muted small user-name">{{ currentUser.name }}</span>
        <router-link to="/settings" class="btn btn-ghost btn-icon" title="Settings" aria-label="Settings">⚙</router-link>
        <button class="btn btn-ghost" @click="logout" title="Sign out">Sign out</button>
      </div>
    </header>
    <main class="content">
      <router-view :key="route.meta.viewKey || route.path" />
    </main>
    <FindPapers v-if="showFind" :start="findStart" @close="showFind = false" />
  </div>
  <div v-if="player.paper" class="player-space" aria-hidden="true"></div>
  <PlayerBar />
</template>

<style scoped>
.bare { height: 100dvh; }

.flash {
  position: fixed;
  left: 16px;
  right: 16px;
  bottom: calc(20px + env(safe-area-inset-bottom));
  z-index: 100;
  display: flex;
  align-items: center;
  gap: 10px;
  width: fit-content;
  max-width: 560px;
  margin: 0 auto;
  padding: 8px 8px 8px 16px;
  background: var(--danger-soft);
  color: var(--danger);
  border: 1px solid var(--danger);
  border-radius: var(--radius);
  box-shadow: var(--shadow-lg);
  font-size: 14px;
}
.flash .btn { color: inherit; flex: none; }
.player-space { height: 76px; }
.toast {
  position: fixed;
  left: 16px;
  right: 16px;
  bottom: calc(20px + env(safe-area-inset-bottom));
  z-index: 100;
  display: flex;
  align-items: center;
  gap: 6px;
  width: fit-content;
  max-width: 560px;
  margin: 0 auto;
  padding: 6px 6px 6px 16px;
  background: var(--text);
  color: var(--bg);
  border-radius: var(--radius);
  box-shadow: var(--shadow-lg);
  font-size: 14px;
}
.toast .btn { color: inherit; flex: none; min-height: 32px; }
.toast .toast-action { font-weight: 600; color: var(--accent-soft, inherit); }

.shell {
  min-height: 100dvh;
  display: flex;
  flex-direction: column;
}

.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px clamp(16px, 4vw, 40px);
  padding-top: calc(10px + env(safe-area-inset-top));
  background: color-mix(in srgb, var(--bg) 82%, transparent);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--border);
}

.brand {
  font-size: 19px;
  color: var(--text);
  white-space: nowrap;
}
.brand:hover { text-decoration: none; }
.brand-mark {
  display: inline-block;
  background: var(--accent);
  color: var(--on-accent);
  border-radius: 7px;
  padding: 1px 6px 2px;
  margin-right: 2px;
}


.topbar-right { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
.find-btn, .nb-link { gap: 5px; }
@media (max-width: 520px) {
  .topbar { gap: 8px; }
  .topbar-right { gap: 1px; }
  .user-name { display: none; }
  .find-label { display: none; }
  .topbar-right .btn { padding-left: 5px; padding-right: 5px; }
  .brand { min-width: 0; padding-right: 2px; font-size: 17px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
}

.content {
  flex: 1;
  width: 100%;
  max-width: 1060px;
  margin: 0 auto;
  padding: clamp(16px, 3vw, 32px) clamp(16px, 4vw, 40px) 56px;
}
.offline-bar { position: fixed; bottom: 12px; left: 50%; transform: translateX(-50%); z-index: 90; background: var(--text); color: var(--bg); padding: 8px 14px; border-radius: 999px; font-size: 13px; max-width: calc(100vw - 24px); text-align: center; box-shadow: var(--shadow-lg, 0 4px 18px rgba(0,0,0,.2)); }
</style>

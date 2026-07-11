<script setup>
import { computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { currentUser, loadCurrentUser, logout, token } from './api.js'

const route = useRoute()
const bare = computed(() => route.meta.bare)

onMounted(() => {
  if (token.value) loadCurrentUser()
})
</script>

<template>
  <div v-if="bare" class="bare">
    <router-view />
  </div>
  <div v-else class="shell">
    <header class="topbar">
      <router-link to="/" class="brand display">
        <span class="brand-mark">Re</span>searchShelf
      </router-link>
      <div class="topbar-right" v-if="currentUser">
        <span class="muted small user-name">{{ currentUser.name }}</span>
        <router-link to="/settings" class="btn btn-ghost btn-icon" title="Settings" aria-label="Settings">⚙</router-link>
        <button class="btn btn-ghost" @click="logout" title="Sign out">Sign out</button>
      </div>
    </header>
    <main class="content">
      <router-view />
    </main>
  </div>
</template>

<style scoped>
.bare { height: 100dvh; }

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
}
.brand:hover { text-decoration: none; }
.brand-mark {
  display: inline-block;
  background: var(--accent);
  color: #fff;
  border-radius: 7px;
  padding: 1px 6px 2px;
  margin-right: 2px;
}
@media (prefers-color-scheme: dark) {
  .brand-mark { color: #101223; }
}

.topbar-right { display: flex; align-items: center; gap: 8px; }
@media (max-width: 520px) {
  .user-name { display: none; }
}

.content {
  flex: 1;
  width: 100%;
  max-width: 1060px;
  margin: 0 auto;
  padding: clamp(16px, 3vw, 32px) clamp(16px, 4vw, 40px) 56px;
}
</style>

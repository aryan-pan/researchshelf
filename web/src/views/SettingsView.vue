<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { api, currentUser } from '../api.js'
import AdvancedPage from './settings/AdvancedPage.vue'
import AgentsPage from './settings/AgentsPage.vue'
import AiPage from './settings/AiPage.vue'
import DataPage from './settings/DataPage.vue'
import ApiKeysPage from './settings/ApiKeysPage.vue'
import NotificationsPage from './settings/NotificationsPage.vue'
import OverviewPage from './settings/OverviewPage.vue'
import PasswordPage from './settings/PasswordPage.vue'
import PrefsPage from './settings/PrefsPage.vue'
import ProfilePage from './settings/ProfilePage.vue'
import ServerSectionPage from './settings/ServerSectionPage.vue'
import SessionsPage from './settings/SessionsPage.vue'
import SettingsSearch from './settings/SettingsSearch.vue'
import UsersPage from './settings/UsersPage.vue'
import WorkspacesPage from './settings/WorkspacesPage.vue'
import { ACCOUNT_PAGES, PREF_PAGES, searchIndex, serverPages } from './settings/sections.js'
import { allDirtyKeys, discard, loadServer, server } from './settings/serverStore.js'

const props = defineProps({ section: { type: String, default: '' } })
const route = useRoute()
const router = useRouter()

const FIRST_PAGE = 'profile'
const ACCOUNT_COMPONENTS = {
  profile: ProfilePage,
  password: PasswordPage,
  sessions: SessionsPage,
  notifications: NotificationsPage,
  ai: AiPage,
  'api-keys': ApiKeysPage,
  agents: AgentsPage,
  workspaces: WorkspacesPage,
  data: DataPage,
}

const version = ref('')
const isAdmin = computed(() => Boolean(currentUser.value?.is_admin))
const userKnown = computed(() => currentUser.value !== null)

const groups = computed(() => {
  const out = [
    { title: 'Account', pages: ACCOUNT_PAGES },
    { title: 'Preferences', pages: PREF_PAGES },
  ]
  if (isAdmin.value) out.push({ title: 'Server', pages: serverPages(server.schema) })
  return out
})

const pageId = computed(() => props.section || FIRST_PAGE)
const page = computed(() => {
  for (const group of groups.value) {
    const found = group.pages.find((p) => p.id === pageId.value)
    if (found) return { ...found, group: group.title }
  }
  return null
})

const index = computed(() => searchIndex({ schema: server.schema, isAdmin: isAdmin.value }))

// ---------- routing: default page, members kept out of server pages ----------

function settle() {
  if (!props.section) {
    router.replace(`/settings/${FIRST_PAGE}`)
    return
  }
  if (page.value || !userKnown.value) return
  // Server pages exist only for admins; their ids are known once the schema is in.
  if (isAdmin.value && !server.loaded) return
  router.replace(`/settings/${FIRST_PAGE}`)
}

watch([() => props.section, userKnown, isAdmin, () => server.loaded], settle, { immediate: true })
watch(isAdmin, (admin) => {
  if (admin) loadServer()
}, { immediate: true })

onMounted(async () => {
  window.addEventListener('beforeunload', onBeforeUnload)
  try {
    version.value = (await api('/api/health')).version
  } catch {}
})
onBeforeUnmount(() => window.removeEventListener('beforeunload', onBeforeUnload))

// ---------- unsaved changes ----------

function onBeforeUnload(event) {
  if (!allDirtyKeys.value.length) return
  event.preventDefault()
  event.returnValue = ''
}

function confirmLeave(to, from) {
  if (to.path === from.path || !allDirtyKeys.value.length) return true
  const n = allDirtyKeys.value.length
  const ok = window.confirm(
    `You have ${n} unsaved change${n === 1 ? '' : 's'} on this page. Leave and discard ${n === 1 ? 'it' : 'them'}?`
  )
  if (ok) discard()
  return ok
}
onBeforeRouteUpdate(confirmLeave)
onBeforeRouteLeave(confirmLeave)

// ---------- jumping to a field (search, checklist links, #hash) ----------

const main = ref(null)

async function revealHash() {
  const id = route.hash.slice(1)
  if (!id) return
  for (let tries = 0; tries < 40; tries += 1) {
    await nextTick()
    const el = document.getElementById(decodeURIComponent(id))
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: id.startsWith('group-') ? 'start' : 'center' })
      if (!id.startsWith('group-')) {
        el.classList.add('flash-target')
        setTimeout(() => el.classList.remove('flash-target'), 1800)
        el.querySelector('input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])')
          ?.focus({ preventScroll: true })
      }
      return
    }
    await new Promise((resolve) => setTimeout(resolve, 50))
  }
}

watch(() => route.fullPath, async (to, from) => {
  if (route.hash) {
    revealHash()
  } else if (from && to.split('#')[0] !== from.split('#')[0]) {
    window.scrollTo({ top: 0 })
    await nextTick()
    main.value?.focus({ preventScroll: true })
  }
}, { immediate: true })

function go(entry) {
  router.push({ path: `/settings/${entry.page}`, hash: entry.anchor ? `#${entry.anchor}` : '' })
}

function pick(event) {
  router.push(`/settings/${event.target.value}`)
}
</script>

<template>
  <div class="settings-page">
    <header class="settings-header">
      <h1 class="display page-title">Settings</h1>
      <SettingsSearch class="header-search" :index="index" @go="go" />
    </header>

    <div class="settings-layout">
      <nav class="settings-nav" aria-label="Settings sections">
        <div v-for="group in groups" :key="group.title" class="nav-group">
          <h2 class="nav-title">{{ group.title }}</h2>
          <router-link
            v-for="p in group.pages" :key="p.id" :to="`/settings/${p.id}`"
            class="nav-link" :class="{ active: p.id === pageId }"
            :aria-current="p.id === pageId ? 'page' : undefined"
          >{{ p.title }}</router-link>
        </div>
        <p v-if="version" class="muted small nav-version">ResearchShelf v{{ version }}</p>
      </nav>

      <div class="mobile-picker">
        <label for="settings-picker" class="visually-hidden">Settings section</label>
        <select id="settings-picker" :value="pageId" @change="pick">
          <optgroup v-for="group in groups" :key="group.title" :label="group.title">
            <option v-for="p in group.pages" :key="p.id" :value="p.id">{{ p.title }}</option>
          </optgroup>
        </select>
      </div>

      <main ref="main" class="settings-main" tabindex="-1" :aria-label="page ? `${page.group}: ${page.title}` : 'Settings'">
        <p v-if="server.loadError && page?.group === 'Server'" class="error-text small load-error">{{ server.loadError }}</p>
        <template v-if="page">
          <component :is="ACCOUNT_COMPONENTS[page.id]" v-if="ACCOUNT_COMPONENTS[page.id]" :is-admin="isAdmin" />
          <PrefsPage v-else-if="page.prefs" :key="page.id" :page="page" />
          <template v-else-if="page.group === 'Server'">
            <p v-if="!server.loaded" class="muted small">Loading server settings…</p>
            <OverviewPage v-else-if="page.id === 'overview'" />
            <UsersPage v-else-if="page.id === 'users'" />
            <AdvancedPage v-else-if="page.id === 'advanced'" />
            <ServerSectionPage v-else :key="page.id" :section-id="page.id" />
          </template>
        </template>
        <p v-else class="muted small">Loading…</p>
      </main>
    </div>
  </div>
</template>

<style scoped>
.settings-page { max-width: 1000px; margin: 0 auto; }
.settings-header {
  display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap;
  margin-bottom: 20px;
}
.page-title { font-size: clamp(22px, 4vw, 28px); }
.header-search { flex: 1; max-width: 460px; min-width: 0; }

.settings-layout { display: grid; grid-template-columns: 210px minmax(0, 1fr); gap: 28px; align-items: start; }
.settings-nav { position: sticky; top: 76px; display: flex; flex-direction: column; gap: 18px; max-height: calc(100dvh - 96px); overflow-y: auto; padding-bottom: 12px; }
.nav-group { display: flex; flex-direction: column; gap: 1px; }
.nav-title { font-size: 11.5px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-3); margin: 0 0 4px 10px; font-weight: 650; }
.nav-link { padding: 6px 10px; border-radius: var(--radius-sm); color: var(--text-2); font-size: 14px; font-weight: 500; }
.nav-link:hover { background: var(--surface-2); color: var(--text); text-decoration: none; }
.nav-link.active { background: var(--accent-soft); color: var(--accent-text); font-weight: 600; }
.nav-link:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.nav-version { margin-left: 10px; font-size: 12px; }
.mobile-picker { display: none; }
.settings-main { min-width: 0; outline: none; }
.load-error { margin-bottom: 12px; }

@media (max-width: 760px) {
  .settings-layout { grid-template-columns: minmax(0, 1fr); gap: 14px; }
  .settings-nav { display: none; }
  .mobile-picker { display: block; }
  .header-search { max-width: none; flex-basis: 100%; }
}
</style>

<style>
/* Shared by every settings page (scoped to the settings view). */
.settings-page .block { padding: 20px; margin-bottom: 16px; }
.settings-page .block-title { font-size: 13.5px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-2); margin-bottom: 8px; }
.settings-page .intro { margin-bottom: 12px; line-height: 1.55; }
.settings-page .help { margin-top: 4px; }
.settings-page .success { color: var(--read); background: var(--read-soft); padding: 8px 12px; border-radius: var(--radius-sm); margin-bottom: 12px; }
.settings-page .small-btn { min-height: 32px; padding: 4px 12px; font-size: 13px; }
.settings-page .row-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 10px; margin-bottom: 16px; }
.settings-page .row-list > li { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
.settings-page .inline-form { display: flex; gap: 8px; }
.settings-page .inline-form.wrap { flex-wrap: wrap; }
.settings-page .inline-form input { flex: 1; min-width: 150px; }
.settings-page .inline-form .btn { flex: none; }
.settings-page .stack-form { display: flex; flex-direction: column; gap: 14px; max-width: 440px; }
.settings-page .form-actions { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-top: 4px; }
.settings-page .form-actions .saved { color: var(--read); }
.settings-page .token-row { display: flex; gap: 8px; align-items: center; margin: 8px 0 10px; }
.settings-page .token, .settings-page .snippet-code {
  flex: 1; min-width: 0; background: var(--surface-2); border-radius: var(--radius-sm);
  padding: 8px 12px; font-size: 12.5px; overflow-x: auto; white-space: nowrap;
}
.settings-page .visually-hidden {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden;
  clip: rect(0 0 0 0); white-space: nowrap; border: 0;
}
@media (max-width: 520px) {
  .settings-page .block { padding: 16px; }
  .settings-page .inline-form { flex-wrap: wrap; }
}
</style>

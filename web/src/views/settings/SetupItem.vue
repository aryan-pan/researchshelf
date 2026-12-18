<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../../api.js'
import { refreshStatus } from './serverStore.js'

const props = defineProps({
  item: { type: Object, required: true },
  compact: Boolean, // shown on the page that fixes it: no link to itself
  pageTitle: { type: String, default: '' },
})

const target = computed(() => {
  if (!props.item.section) return null
  return {
    path: `/settings/${props.item.section}`,
    hash: props.item.setting ? `#set-${props.item.setting}` : '',
  }
})

const installing = ref(false)
const installError = ref('')
const progress = ref({ step: '', percent: null })
let watching = false
let alive = true

// An install outlives the page: it is followed from the server's own
// record of it, so coming back shows where it has got to.
async function watch() {
  if (watching) return
  watching = true
  installing.value = true
  try {
    while (alive) {
      const state = await api(`/api/admin/addons/${props.item.install}`)
      progress.value = { step: state.step, percent: state.percent }
      if (!state.installing) {
        installError.value = state.installed ? '' : state.error
        break
      }
      await new Promise((resolve) => setTimeout(resolve, 2000))
    }
    if (alive) await refreshStatus()
  } catch (e) {
    installError.value = e.message
  } finally {
    watching = false
    installing.value = false
  }
}

async function install() {
  installError.value = ''
  installing.value = true
  try {
    await api(`/api/admin/addons/${props.item.install}`, { method: 'POST' })
  } catch (e) {
    installing.value = false
    installError.value = e.message
    return
  }
  watch()
}

onMounted(() => {
  if (props.item.installing) watch()
})
onBeforeUnmount(() => (alive = false))
</script>

<template>
  <li class="setup-item">
    <span class="setup-mark" :class="{ ready: item.ready }" aria-hidden="true">{{ item.ready ? '✓' : '○' }}</span>
    <div class="setup-body">
      <span class="setup-title">
        {{ item.title }}
        <span class="setup-state" :class="{ ready: item.ready }">{{ item.ready ? 'Ready' : 'Not set up' }}</span>
      </span>
      <span class="muted small">{{ item.summary }}</span>
      <span v-if="item.action && item.action !== item.summary" class="setup-action small">{{ item.action }}</span>
      <span v-if="item.install" class="setup-install small">
        <template v-if="installing">
          <span class="install-progress" role="status">
            <span class="install-step">
              {{ progress.step || 'Installing' }}<template v-if="progress.percent !== null"> · {{ progress.percent }}%</template>…
            </span>
            <span class="install-bar" :class="{ unknown: progress.percent === null }">
              <span :style="{ width: progress.percent === null ? null : `${progress.percent}%` }"></span>
            </span>
            <span class="muted">Carries on if you leave this page.</span>
          </span>
        </template>
        <template v-else>
          <button type="button" class="btn btn-primary small-btn" @click="install()">
            {{ installError ? 'Try again' : 'Install it for me' }}
          </button>
          <span class="muted">{{ item.install_note }}</span>
          <span v-if="installError" class="error-text" role="alert">{{ installError }}</span>
        </template>
      </span>
      <span v-if="item.link || (target && !compact)" class="setup-links small">
        <router-link v-if="target && !compact" :to="target">
          {{ item.ready ? 'Settings' : 'Set up' }}{{ pageTitle ? ` in ${pageTitle}` : '' }} →
        </router-link>
        <a v-if="item.link" :href="item.link" target="_blank" rel="noopener">{{ item.link_text }}</a>
      </span>
    </div>
  </li>
</template>

<style scoped>
.setup-item { display: flex; gap: 11px; align-items: flex-start; }
.setup-mark {
  flex: none; width: 22px; height: 22px; border-radius: 50%; display: grid; place-items: center;
  font-size: 12px; background: var(--surface-2); color: var(--text-2); margin-top: 1px;
}
.setup-mark.ready { background: var(--read-soft); color: var(--read); }
.setup-body { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.setup-title { font-weight: 550; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.setup-state {
  font-size: 10.5px; text-transform: uppercase; letter-spacing: 0.04em; font-weight: 600;
  color: var(--text-2); background: var(--surface-2); border-radius: 999px; padding: 1px 7px;
}
.setup-state.ready { color: var(--read); background: var(--read-soft); }
.setup-action { color: var(--text-2); }
.setup-install { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-top: 4px; }
.install-progress { display: flex; flex-direction: column; gap: 5px; flex: 1; min-width: 220px; max-width: 420px; }
.install-step { font-weight: 550; color: var(--text); }
.install-bar { height: 6px; border-radius: 999px; background: var(--surface-2); overflow: hidden; }
.install-bar span { display: block; height: 100%; border-radius: inherit; background: var(--accent); transition: width 0.4s ease; }
.install-bar.unknown span { width: 35%; animation: install-slide 1.4s ease-in-out infinite; }
@keyframes install-slide { 0% { margin-left: -35%; } 100% { margin-left: 100%; } }
.setup-links { display: flex; gap: 14px; flex-wrap: wrap; margin-top: 2px; }
</style>

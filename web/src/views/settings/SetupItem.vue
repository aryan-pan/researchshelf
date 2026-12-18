<script setup>
import { computed, ref } from 'vue'
import { api, pollJob } from '../../api.js'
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

async function install() {
  installing.value = true
  installError.value = ''
  try {
    const job = await api(`/api/admin/addons/${props.item.install}`, { method: 'POST' })
    const report = await pollJob(job, 2500)
    if (!report.installed) throw new Error(report.error || "Couldn't install it")
    await refreshStatus()
  } catch (e) {
    installError.value = e.message
  } finally {
    installing.value = false
  }
}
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
        <button type="button" class="btn btn-primary small-btn" :disabled="installing" @click="install()">
          {{ installing ? 'Installing… this can take a few minutes' : 'Install it for me' }}
        </button>
        <span class="muted">{{ item.install_note }}</span>
        <span v-if="installError" class="error-text" role="alert">{{ installError }}</span>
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
.setup-links { display: flex; gap: 14px; flex-wrap: wrap; margin-top: 2px; }
</style>

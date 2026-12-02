<script setup>
import { computed } from 'vue'
import { isDirty, isOn, server, setDraft, settingsByKey } from './serverStore.js'
import { pageForSetting } from './sections.js'
import ToggleSwitch from './ToggleSwitch.vue'

function switchesOn(service) {
  return service.switches.every((key) => {
    const s = settingsByKey.value[key]
    return s ? isOn(s, server.draft[key]) : true
  })
}

/** On as the form stands now (switch edits apply before saving). */
function onNow(service) {
  if (!service.switches.length) return service.enabled
  return service.configured && switchesOn(service)
}

function pending(service) {
  return service.switches.some((key) => isDirty(key))
}

function toggle(service, on) {
  if (on) {
    service.switches.forEach((key) => setDraft(key, '1'))
  } else {
    // The most specific switch: turning off arXiv for discovery leaves
    // discovery itself (shared with other sources) alone.
    setDraft(service.switches[service.switches.length - 1], '0')
  }
}

function configureLink(service) {
  const s = service.settings.map((key) => settingsByKey.value[key]).find(Boolean)
  return s ? { path: `/settings/${pageForSetting(s)}`, hash: `#set-${s.key}` } : null
}

function where(service) {
  if (service.remote === false) return { label: 'Your network', cls: 'local' }
  if (service.remote === true || service.hosts.length) return { label: 'Internet', cls: '' }
  return { label: 'Feed hosts', cls: '' }
}

const activeCount = computed(() => server.services.filter((s) => onNow(s)).length)
</script>

<template>
  <section class="card block" aria-labelledby="ext-title">
    <h2 id="ext-title" class="block-title">What leaves this server</h2>
    <p class="small intro">
      <strong>{{ activeCount }} of {{ server.services.length }}</strong> outbound services are on.
      Each one below says where it connects, why, and exactly what it sends.
      Nothing else leaves the server — and with every switch off,
      ResearchShelf works fully offline.
    </p>
    <ul class="services">
      <li v-for="service in server.services" :key="service.id" class="service" :class="{ off: !onNow(service) }">
        <div class="service-main">
          <div class="service-head">
            <strong class="service-name">{{ service.name }}</strong>
            <span class="badge" :class="onNow(service) ? 'read' : ''">
              {{ onNow(service) ? 'On' : service.configured || service.switches.length ? 'Off' : 'Not set up' }}
            </span>
            <span class="badge where" :class="where(service).cls">{{ where(service).label }}</span>
            <span v-if="pending(service)" class="badge accent">Unsaved</span>
          </div>
          <p class="small">{{ service.used_for }}</p>
          <dl class="service-facts small">
            <dt class="muted">Connects to</dt>
            <dd>
              <code v-for="h in service.hosts" :key="h" class="mono host">{{ h }}</code>
              <span v-if="!service.hosts.length" class="muted">
                {{ service.id === 'discovery_feeds' ? 'each feed’s own host' : 'the URL you configure' }}
              </span>
            </dd>
            <dt class="muted">Sends</dt>
            <dd>{{ service.sends }}</dd>
            <template v-if="service.note && onNow(service)">
              <dt class="muted">Status</dt>
              <dd>{{ service.note }}</dd>
            </template>
          </dl>
        </div>
        <div class="service-control">
          <ToggleSwitch
            v-if="service.switches.length" :model-value="onNow(service)"
            :disabled="!service.configured"
            :label="`${service.name}: ${onNow(service) ? 'on' : 'off'}`"
            @update:model-value="toggle(service, $event)"
          />
          <router-link v-else-if="configureLink(service)" class="small" :to="configureLink(service)">
            {{ service.configured ? 'Settings' : 'Set up' }} →
          </router-link>
        </div>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.services { list-style: none; padding: 0; display: flex; flex-direction: column; }
.service {
  display: flex; gap: 16px; align-items: flex-start; justify-content: space-between;
  padding: 14px 0; border-top: 1px solid var(--border);
}
.service-main { min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.service-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.service.off .service-name { color: var(--text-2); }
.badge.where { background: transparent; border: 1px solid var(--border); }
.badge.where.local { color: var(--read); border-color: var(--read-soft); }
.service-facts { display: grid; grid-template-columns: 88px 1fr; gap: 3px 10px; margin-top: 2px; }
.service-facts dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
.host { background: var(--surface-2); border-radius: 5px; padding: 1px 6px; margin-right: 5px; font-size: 12px; }
.service-control { flex: none; padding-top: 2px; }
@media (max-width: 520px) {
  .service-facts { grid-template-columns: 1fr; }
  .service-facts dt { margin-top: 4px; }
}
</style>

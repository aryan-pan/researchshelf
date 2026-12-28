<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../../api.js'
import { formatSize } from '../../format.js'
import { server } from './serverStore.js'
import { ACCOUNT_PAGES, serverPages } from './sections.js'
import SetupItem from './SetupItem.vue'
import UpdatesCard from './UpdatesCard.vue'

const automation = ref(null)
const jobs = ref([])
const shares = ref([])

onMounted(async () => {
  const [auto, recent, links] = await Promise.allSettled([
    api('/api/admin/automation'),
    api('/api/jobs'),
    api('/api/admin/shares'),
  ])
  if (auto.status === 'fulfilled') automation.value = auto.value
  if (recent.status === 'fulfilled') jobs.value = recent.value
  if (links.status === 'fulfilled') shares.value = links.value
})

const titles = computed(() =>
  Object.fromEntries([...ACCOUNT_PAGES, ...serverPages(server.schema)].map((p) => [p.id, p.title]))
)
const items = computed(() => server.setup?.items || [])
const readyCount = computed(() => items.value.filter((i) => i.ready).length)

// Capabilities someone has switched on that can't work as configured.
const TURNED_ON = {
  tts: (v) => Boolean(v.tts_provider),
  drafting: (v) => Boolean(v.llm_provider),
  ocr: (v) => v.ocr_enabled !== '0',
}

const attention = computed(() => {
  const out = []
  for (const item of items.value) {
    const on = TURNED_ON[item.key]
    if (!item.ready && on && on(server.values)) {
      out.push({ id: `setup-${item.key}`, text: `${item.title}: ${item.action || item.summary}`, to: { path: `/settings/${item.section}`, hash: item.setting ? `#set-${item.setting}` : '' } })
    }
  }
  for (const run of [...(automation.value?.watches || []), ...(automation.value?.syncs || [])]) {
    if (run.last_error) {
      const kind = run.zotero_dir ? 'Zotero sync' : 'Watched folder'
      out.push({ id: `auto-${kind}-${run.library_id}`, text: `${kind} for ${run.library_name} failed: ${run.last_error}`, to: '/settings/jobs' })
    }
  }
  const failed = jobs.value.filter((j) => j.status === 'failed')
  if (failed.length) {
    out.push({ id: 'jobs', text: `${failed.length} recent job${failed.length === 1 ? '' : 's'} failed.`, to: '/settings/jobs' })
  }
  const orphaned = shares.value.filter((s) => s.status === 'orphaned')
  if (orphaned.length) {
    out.push({ id: 'shares', text: `${orphaned.length} share link${orphaned.length === 1 ? ' no longer opens' : 's no longer open'} because ${orphaned.length === 1 ? 'its' : 'their'} creator lost access — revoke to tidy up.`, to: '/settings/sharing' })
  }
  return out
})
</script>

<template>
  <div>
    <section class="card block" aria-labelledby="attention-title">
      <h2 id="attention-title" class="block-title">Needs attention</h2>
      <p v-if="!attention.length" class="small calm">✓ Nothing needs attention.</p>
      <ul v-else class="attention-list">
        <li v-for="a in attention" :key="a.id" class="small">
          <span>{{ a.text }}</span>
          <router-link :to="a.to">Fix →</router-link>
        </li>
      </ul>
    </section>

    <UpdatesCard />

    <section v-if="server.setup" class="card block" aria-labelledby="setup-title">
      <div class="setup-head">
        <h2 id="setup-title" class="block-title">Setup</h2>
        <span class="muted small">{{ readyCount }} of {{ items.length }} ready</span>
      </div>
      <p class="muted small intro">
        Everything ResearchShelf can do, and whether it's switched on. The rest
        are optional — each links to the page that sets it up.
      </p>
      <ul class="setup-list">
        <SetupItem v-for="item in items" :key="item.key" :item="item" :page-title="titles[item.section] || ''" />
      </ul>
    </section>

    <section v-if="server.info" class="card block" aria-labelledby="info-title">
      <h2 id="info-title" class="block-title">This server</h2>
      <dl class="info-grid">
        <dt class="muted small">Version</dt><dd class="small">ResearchShelf {{ server.info.version }}</dd>
        <dt class="muted small">Data directory</dt><dd><code class="mono small">{{ server.info.data_dir }}</code></dd>
        <dt class="muted small">Database</dt><dd class="small">{{ formatSize(server.info.database_bytes) }}</dd>
        <dt class="muted small">Contents</dt>
        <dd class="small">
          {{ server.info.libraries }} libraries · {{ server.info.papers }} papers ·
          {{ server.info.annotations }} highlights · {{ server.info.users }} users
        </dd>
        <dt class="muted small">Runtime</dt><dd class="small">{{ server.info.platform }}</dd>
      </dl>
      <p class="muted small api-docs">REST API reference: <a href="/docs" target="_blank" rel="noopener">/docs</a></p>
    </section>
  </div>
</template>

<style scoped>
.setup-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }
.setup-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 14px; }
.calm { color: var(--read); }
.attention-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.attention-list li {
  display: flex; justify-content: space-between; gap: 12px; align-items: baseline;
  padding: 8px 12px; border-radius: var(--radius-sm); background: var(--reading-soft);
}
.attention-list a { flex: none; }
.info-grid { display: grid; grid-template-columns: 130px 1fr; gap: 6px 12px; align-items: baseline; }
.info-grid dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
.api-docs { margin-top: 12px; }
@media (max-width: 520px) {
  .info-grid { grid-template-columns: 1fr; gap: 0; }
  .info-grid dd { margin-bottom: 8px; }
}
</style>

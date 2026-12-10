<script setup>
import { computed } from 'vue'
import { server } from './serverStore.js'
import BackupsPanel from './BackupsPanel.vue'
import ExternalServices from './ExternalServices.vue'
import JobsAutomation from './JobsAutomation.vue'
import SaveBar from './SaveBar.vue'
import SetupItem from './SetupItem.vue'
import SettingField from './SettingField.vue'
import ShareLinks from './ShareLinks.vue'

const props = defineProps({ sectionId: { type: String, required: true } })

const section = computed(() => server.schema?.sections.find((s) => s.id === props.sectionId))
const fields = computed(() => (section.value?.settings || []).filter((s) => !s.advanced))
const advancedCount = computed(() => (section.value?.settings || []).filter((s) => s.advanced).length)
const keys = computed(() => fields.value.map((s) => s.key))
const status = computed(() => (server.setup?.items || []).filter((i) => i.section === props.sectionId))
</script>

<template>
  <div v-if="section">
    <section class="card block">
      <h2 class="block-title">{{ section.title }}</h2>
      <p class="muted small intro">{{ section.description }}</p>
      <ul v-if="status.length" class="status-list">
        <SetupItem v-for="item in status" :key="item.key" :item="item" compact />
      </ul>
      <p v-if="!fields.length && advancedCount" class="small">
        Its settings are tuning levers:
        <router-link :to="{ path: '/settings/advanced', hash: `#group-${section.id}` }">
          {{ advancedCount }} setting{{ advancedCount === 1 ? '' : 's' }} in Advanced →
        </router-link>
      </p>
    </section>

    <ExternalServices v-if="sectionId === 'privacy'" />

    <section v-if="fields.length" class="card block">
      <SettingField v-for="s in fields" :key="s.key" :setting="s" />
      <p v-if="advancedCount" class="advanced-link small">
        <router-link :to="{ path: '/settings/advanced', hash: `#group-${section.id}` }">
          {{ advancedCount }} more in Advanced →
        </router-link>
      </p>
    </section>

    <ShareLinks v-if="sectionId === 'sharing'" />
    <JobsAutomation v-if="sectionId === 'jobs'" />
    <BackupsPanel v-if="sectionId === 'backups'" />

    <SaveBar :keys="keys" />
  </div>
</template>

<style scoped>
.status-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 10px; margin-top: 12px; }
.advanced-link { margin-top: 12px; }
</style>

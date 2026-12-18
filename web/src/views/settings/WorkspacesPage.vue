<script setup>
import { onMounted, ref } from 'vue'
import { api, reportError } from '../../api.js'

const libraries = ref(null)
const projects = ref(null)

onMounted(async () => {
  const [libs, projs] = await Promise.allSettled([api('/api/libraries'), api('/api/projects')])
  if (libs.status === 'fulfilled') libraries.value = libs.value
  else reportError(libs.reason, "Couldn't load your libraries")
  if (projs.status === 'fulfilled') projects.value = projs.value
  else reportError(projs.reason, "Couldn't load your projects")
})

const ROLE = { owner: 'Owner', editor: 'Editor', viewer: 'Viewer' }
const PRIVATE_NAME = 'Private papers'
const adding = ref(false)

async function addPrivateLibrary() {
  adding.value = true
  try {
    await api('/api/libraries', { method: 'POST', body: { name: PRIVATE_NAME } })
    libraries.value = await api('/api/libraries')
  } catch (e) {
    reportError(e, "Couldn't create the private library")
  } finally {
    adding.value = false
  }
}

function libraryLinks(lib) {
  const base = `/libraries/${lib.id}`
  if (lib.my_role === 'owner') {
    return [
      { label: 'Name & folder', to: `${base}?open=edit` },
      { label: 'Members', to: `${base}?open=members` },
      { label: 'Watch folder', to: `${base}?open=watch` },
      { label: 'Zotero sync', to: `${base}?open=import` },
      { label: 'Share links', to: `${base}?open=share` },
    ]
  }
  if (lib.my_role === 'editor') return [{ label: 'Zotero import', to: `${base}?open=import` }]
  return []
}

function projectLinks(project) {
  const base = `/projects/${project.id}`
  const links = []
  if (['owner', 'editor'].includes(project.my_role)) links.push({ label: 'Settings', to: `${base}?open=settings` })
  if (project.my_role === 'owner') links.push({ label: 'Share links', to: `${base}?open=share` })
  return links
}
</script>

<template>
  <section class="card block">
    <h2 class="block-title">Libraries & projects</h2>
    <p class="muted small intro">
      Shortcuts to each library's and project's own settings.
    </p>

    <h3 class="sub-title">Libraries</h3>
    <p v-if="libraries && !libraries.length" class="muted small">You aren't in any library yet.</p>
    <ul v-else-if="libraries" class="row-list place-list">
      <li v-for="lib in libraries" :key="lib.id" class="place-row">
        <div class="place-main">
          <span class="place-head">
            <router-link :to="`/libraries/${lib.id}`"><strong>{{ lib.name }}</strong></router-link>
            <span v-if="lib.my_role" class="badge" :class="{ accent: lib.my_role === 'owner' }">{{ ROLE[lib.my_role] }}</span>
            <span class="muted small">{{ lib.paper_count }} papers</span>
          </span>
          <span v-if="libraryLinks(lib).length" class="place-links small">
            <router-link v-for="l in libraryLinks(lib)" :key="l.label" :to="l.to">{{ l.label }}</router-link>
          </span>
        </div>
      </li>
    </ul>

    <p v-if="libraries && !libraries.some((l) => l.name === PRIVATE_NAME)" class="small private-offer">
      <button type="button" class="btn small-btn" :disabled="adding"
        title="A second shelf only you can see, for papers you'd rather keep out of a shared library"
        @click="addPrivateLibrary">+ Private library</button>
    </p>

    <h3 class="sub-title">Projects</h3>
    <p v-if="projects && !projects.length" class="muted small">You aren't in any project yet.</p>
    <ul v-else-if="projects" class="row-list place-list">
      <li v-for="project in projects" :key="project.id" class="place-row">
        <div class="place-main">
          <span class="place-head">
            <router-link :to="`/projects/${project.id}`"><strong>{{ project.name }}</strong></router-link>
            <span v-if="project.my_role" class="badge" :class="{ accent: project.my_role === 'owner' }">{{ ROLE[project.my_role] }}</span>
            <span class="muted small">{{ project.paper_count }} papers</span>
          </span>
          <span v-if="projectLinks(project).length" class="place-links small">
            <router-link v-for="l in projectLinks(project)" :key="l.label" :to="l.to">{{ l.label }}</router-link>
          </span>
        </div>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.sub-title { font-size: 14px; margin: 14px 0 8px; }
.place-row { padding-top: 8px; border-top: 1px solid var(--border); }
.place-main { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.place-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.place-links { display: flex; flex-wrap: wrap; gap: 4px 14px; }
</style>

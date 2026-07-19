<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../api.js'
import Modal from '../components/Modal.vue'

const libraries = ref([])
const projects = ref([])
const reading = ref([])
const loaded = ref(false)

const showNewLibrary = ref(false)
const showNewProject = ref(false)
const showNewManuscript = ref(false)
const manuscripts = ref([])
const form = ref({})
const formError = ref('')
const busy = ref(false)

onMounted(load)

async function load() {
  const [libs, projs, cont, mss] = await Promise.all([
    api('/api/libraries'),
    api('/api/projects'),
    api('/api/me/reading'),
    api('/api/manuscripts'),
  ])
  libraries.value = libs
  projects.value = projs
  reading.value = cont
  manuscripts.value = mss
  loaded.value = true
}

async function createManuscript() {
  busy.value = true
  formError.value = ''
  try {
    const created = await api('/api/manuscripts', {
      method: 'POST',
      body: { name: form.value.name },
    })
    showNewManuscript.value = false
    window.location.assign(`/manuscripts/${created.id}`)
  } catch (e) {
    formError.value = e.message
  } finally {
    busy.value = false
  }
}

function openModal(which) {
  form.value = {}
  formError.value = ''
  if (which === 'library') showNewLibrary.value = true
  else showNewProject.value = true
}

async function createLibrary(createFolder = false) {
  busy.value = true
  formError.value = ''
  try {
    await api('/api/libraries', {
      method: 'POST',
      body: {
        name: form.value.name,
        folder_path: form.value.folder_path || null,
        create_folder: createFolder,
      },
    })
    showNewLibrary.value = false
    await load()
  } catch (e) {
    if (e.status === 422 && e.message.startsWith('FOLDER_MISSING: ')) {
      const folder = e.message.slice('FOLDER_MISSING: '.length)
      if (window.confirm(`The folder ${folder} doesn't exist. Create it?`)) {
        busy.value = false
        return createLibrary(true)
      }
    } else {
      formError.value = e.message
    }
  } finally {
    busy.value = false
  }
}

async function createProject() {
  busy.value = true
  formError.value = ''
  try {
    await api('/api/projects', {
      method: 'POST',
      body: { name: form.value.name, keywords: form.value.keywords || '', description_md: form.value.description_md || '' },
    })
    showNewProject.value = false
    await load()
  } catch (e) {
    formError.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div v-if="loaded" class="home">
    <section v-if="reading.length">
      <h2 class="section-title">Continue reading</h2>
      <div class="reading-strip">
        <router-link
          v-for="item in reading" :key="item.paper.id"
          :to="`/papers/${item.paper.id}/read`"
          class="card reading-card"
        >
          <span class="display reading-title">{{ item.paper.title }}</span>
          <span class="muted small">{{ item.library_name }} · page {{ item.page }}</span>
        </router-link>
      </div>
    </section>

    <section>
      <div class="section-head">
        <h2 class="section-title">Projects</h2>
        <button class="btn" @click="openModal('project')">+ New project</button>
      </div>
      <div v-if="projects.length" class="grid">
        <router-link
          v-for="project in projects" :key="project.id"
          :to="`/projects/${project.id}`" class="card tile"
        >
          <div class="tile-head">
            <span class="display tile-name">{{ project.name }}</span>
            <span v-if="project.pending_count" class="badge accent">{{ project.pending_count }} in inbox</span>
          </div>
          <span class="muted small">{{ project.paper_count }} paper{{ project.paper_count === 1 ? '' : 's' }}</span>
          <span v-if="project.keywords" class="muted small keywords">{{ project.keywords }}</span>
        </router-link>
      </div>
      <div v-else class="empty card">
        <span class="glyph">🗂️</span>
        A project is a workspace for one research question — collect papers,
        keep notes, and let its inbox surface new work that matches.
      </div>
    </section>

    <section>
      <div class="section-head">
        <h2 class="section-title">Manuscripts</h2>
        <button class="btn" @click="form = {}; formError = ''; showNewManuscript = true">+ New manuscript</button>
      </div>
      <div v-if="manuscripts.length" class="grid">
        <router-link
          v-for="ms in manuscripts" :key="ms.id"
          :to="`/manuscripts/${ms.id}`" class="card tile"
        >
          <div class="tile-head">
            <span class="display tile-name">{{ ms.name }}</span>
            <span v-if="ms.has_pdf" class="badge read">PDF ✓</span>
          </div>
          <span class="muted small">LaTeX · updated {{ new Date(ms.updated_at + 'Z').toLocaleDateString() }}</span>
        </router-link>
      </div>
      <div v-else class="empty card">
        <span class="glyph">✍️</span>
        Write LaTeX in the browser with compile-and-preview — and cite
        straight from your libraries, no .bib wrangling.
      </div>
    </section>

    <section>
      <div class="section-head">
        <h2 class="section-title">Libraries</h2>
        <button class="btn" @click="openModal('library')">+ New library</button>
      </div>
      <div v-if="libraries.length" class="grid">
        <router-link
          v-for="lib in libraries" :key="lib.id"
          :to="`/libraries/${lib.id}`" class="card tile"
        >
          <div class="tile-head">
            <span class="display tile-name">{{ lib.name }}</span>
            <span class="badge">{{ lib.my_role }}</span>
          </div>
          <span class="muted small">{{ lib.paper_count }} paper{{ lib.paper_count === 1 ? '' : 's' }}</span>
          <span class="muted small mono folder">{{ lib.folder_path }}</span>
        </router-link>
      </div>
      <div v-else class="empty card">
        <span class="glyph">📚</span>
        A library is a folder of PDFs on the server. Create one and scan it to get started.
      </div>
    </section>

    <Modal v-if="showNewLibrary" title="New library" @close="showNewLibrary = false">
      <form class="modal-form" @submit.prevent="createLibrary()">
        <div>
          <label for="lib-name">Name</label>
          <input id="lib-name" v-model="form.name" required placeholder="Lab Library" />
        </div>
        <div>
          <label for="lib-folder">Folder on server <span class="muted">(optional)</span></label>
          <input id="lib-folder" v-model="form.folder_path" placeholder="/papers" class="mono" />
          <p class="muted small hint">
            Leave empty and ResearchShelf manages a folder for you inside its
            data directory. Or point at an existing folder of PDFs on the
            server — if it doesn't exist yet, you'll be asked whether to
            create it.
          </p>
        </div>
        <p v-if="formError" class="error-text">{{ formError }}</p>
        <button class="btn btn-primary" :disabled="busy">Create library</button>
      </form>
    </Modal>

    <Modal v-if="showNewManuscript" title="New manuscript" @close="showNewManuscript = false">
      <form class="modal-form" @submit.prevent="createManuscript">
        <div>
          <label for="ms-name">Name</label>
          <input id="ms-name" v-model="form.name" required placeholder="Efficient Attention Survey" />
        </div>
        <p v-if="formError" class="error-text">{{ formError }}</p>
        <button class="btn btn-primary" :disabled="busy">Create manuscript</button>
      </form>
    </Modal>

    <Modal v-if="showNewProject" title="New project" @close="showNewProject = false">
      <form class="modal-form" @submit.prevent="createProject">
        <div>
          <label for="proj-name">Name</label>
          <input id="proj-name" v-model="form.name" required placeholder="Efficient attention survey" />
        </div>
        <div>
          <label for="proj-keywords">Keywords</label>
          <input id="proj-keywords" v-model="form.keywords" placeholder="sparse attention, linear transformers" />
          <p class="muted small hint">Comma-separated. The project inbox watches arXiv for these.</p>
        </div>
        <div>
          <label for="proj-brief">Brief</label>
          <textarea id="proj-brief" v-model="form.description_md" rows="3"
            placeholder="What is this project trying to find out?" />
        </div>
        <p v-if="formError" class="error-text">{{ formError }}</p>
        <button class="btn btn-primary" :disabled="busy">Create project</button>
      </form>
    </Modal>
  </div>
</template>

<style scoped>
.home { display: flex; flex-direction: column; gap: 34px; }

.section-title { font-size: 15px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-2); font-weight: 650; }
.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}
section > .section-title { margin-bottom: 12px; }

.reading-strip {
  display: flex;
  gap: 12px;
  overflow-x: auto;
  padding-bottom: 4px;
  scroll-snap-type: x mandatory;
}
.reading-card {
  flex: none;
  width: min(270px, 78vw);
  scroll-snap-align: start;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  color: var(--text);
  border-left: 3px solid var(--reading);
}
.reading-card:hover { text-decoration: none; border-color: var(--border-strong); border-left-color: var(--reading); }
.reading-title {
  font-size: 15.5px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(250px, 100%), 1fr));
  gap: 12px;
}
.tile {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  color: var(--text);
}
.tile:hover { text-decoration: none; border-color: var(--border-strong); }
.tile-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
.tile-name { font-size: 17px; }
.folder, .keywords {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.modal-form { display: flex; flex-direction: column; gap: 14px; }
.hint { margin-top: 4px; }
</style>

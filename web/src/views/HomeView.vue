<script setup>
import { formatSize, online, removeOffline, savedPapers } from '../offline.js'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, currentUser } from '../api.js'
import { openFind } from '../find.js'
import { prefs } from '../prefs.js'
import Modal from '../components/Modal.vue'

const router = useRouter()
const libraries = ref([])
const projects = ref([])
const reading = ref([])
const loaded = ref(false)
const searchWords = ref('')
const onboardDismissed = ref(localStorage.getItem('rs_onboarded') === '1')

const steps = computed(() => {
  const hasLib = libraries.value.length > 0
  const hasPapers = libraries.value.some((l) => l.paper_count > 0)
  return [
    {
      key: 'papers', label: 'Add papers', done: hasPapers,
      hint: 'Drag in PDFs, fetch by DOI/arXiv, or import from Zotero.',
      cta: 'Open your papers',
      act: () => (hasLib ? router.push(`/libraries/${libraries.value[0].id}`) : openModal('library')),
    },
    {
      key: 'project', label: 'Start a project', done: projects.value.length > 0,
      hint: 'Track a research question; its inbox watches arXiv for you.',
      cta: 'New project', act: () => openModal('project'),
    },
    {
      key: 'manuscript', label: 'Write a manuscript', done: manuscripts.value.length > 0,
      hint: 'Draft in the browser and cite straight from your shelf.',
      cta: 'New manuscript', act: openNewManuscript,
    },
  ]
})
const projectName = computed(() => Object.fromEntries(projects.value.map((p) => [p.id, p.name])))
const onboardDone = computed(() => steps.value.every((s) => s.done))
const showOnboard = computed(() => loaded.value && online.value && !onboardDismissed.value && !onboardDone.value)

function openNewManuscript() {
  form.value = { mode: prefs.value.editor_default_mode }
  formError.value = ''
  showNewManuscript.value = true
}

function dismissOnboard() {
  onboardDismissed.value = true
  localStorage.setItem('rs_onboarded', '1')
}

const showNewLibrary = ref(false)
const showNewProject = ref(false)
const showNewManuscript = ref(false)
const manuscripts = ref([])
const form = ref({})
const domainChoices = ref([])
const formError = ref('')
const busy = ref(false)
const loadError = ref('')
const feedNew = ref(0)

onMounted(load)
onMounted(async () => {
  try {
    const feed = await api('/api/me/alerts/status')
    if (feed.enabled) feedNew.value = Object.values(feed.new).reduce((a, b) => a + b, 0)
  } catch {
    // The nudge is optional; Home works without it.
  }
})

async function load() {
  loadError.value = ''
  const results = await Promise.allSettled([
    api('/api/libraries'),
    api('/api/projects'),
    api('/api/me/reading'),
    api('/api/manuscripts'),
  ])
  const [libs, projs, cont, mss] = results.map((r) => (r.status === 'fulfilled' ? r.value : []))
  libraries.value = libs
  // Everyone has a place for their papers from the start.
  if (results[0].status === 'fulfilled' && !libs.length && online.value) {
    await api('/api/libraries/default', { method: 'POST' }).catch(() => null)
    libraries.value = await api('/api/libraries').catch(() => [])
  }
  projects.value = projs
  reading.value = cont
  manuscripts.value = mss
  const failed = results.find((r) => r.status === 'rejected')
  if (failed) loadError.value = `Some of your shelf couldn't load: ${failed.reason.message}`
  loaded.value = true
}

async function createManuscript() {
  busy.value = true
  formError.value = ''
  try {
    const created = await api('/api/manuscripts', {
      method: 'POST',
      body: { name: form.value.name, mode: form.value.mode || prefs.value.editor_default_mode },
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
  else {
    form.value = { domain: 'general' }
    showNewProject.value = true
    if (!domainChoices.value.length) {
      api('/api/project-domains').then((d) => (domainChoices.value = d)).catch(() => {})
    }
  }
}

async function createLibrary(createFolder = false) {
  busy.value = true
  formError.value = ''
  try {
    await api('/api/libraries', {
      method: 'POST',
      body: {
        name: form.value.name,
        folder_path: (currentUser.value?.is_admin && form.value.folder_path) || null,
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
    const created = await api('/api/projects', {
      method: 'POST',
      body: { name: form.value.name, keywords: form.value.keywords || '', description_md: form.value.description_md || '' },
    })
    const domain = domainChoices.value.find((d) => d.id === form.value.domain)
    if (domain && domain.id !== 'general') {
      await api(`/api/projects/${created.id}/domain`, { method: 'PUT', body: { domain: domain.id } })
    }
    showNewProject.value = false
    if (domain?.review_first) {
      router.push(`/projects/${created.id}?tab=review`)
      return
    }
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
    <p v-if="loadError && online" class="error-text">{{ loadError }}</p>
    <form class="home-search" role="search" @submit.prevent="openFind(searchWords)">
      <span class="home-search-icon" aria-hidden="true">🔍</span>
      <input
        v-model="searchWords" type="search" aria-label="Search"
        placeholder="Search your papers, notes and highlights, or find new papers"
      />
      <kbd class="home-search-key" aria-hidden="true">/</kbd>
    </form>
    <div v-if="feedNew" class="home-nudges">
      <router-link v-if="feedNew" to="/alerts" class="card nudge">
        ✦ <strong>{{ feedNew }}</strong> new for you — followed authors, citations, recommendations
      </router-link>
    </div>
    <section v-if="savedPapers.length" class="card offline-list">
      <h2 class="block-title">Saved for offline</h2>
      <ul>
        <li v-for="p in savedPapers" :key="p.id">
          <router-link :to="`/papers/${p.id}/read`">{{ p.title }}</router-link>
          <span class="muted small">{{ formatSize(p.size) }}</span>
          <button class="btn btn-ghost btn-icon" :aria-label="`Remove ${p.title} from offline`"
            @click="removeOffline(p.id)">✕</button>
        </li>
      </ul>
    </section>
    <section v-if="showOnboard" class="card onboard">
      <div class="onboard-head">
        <div>
          <h2 class="display onboard-title">Welcome to ResearchShelf</h2>
          <p class="muted small">Read, organize, and write — all in one place. Three steps to your workflow.</p>
        </div>
        <button class="btn btn-ghost btn-icon" aria-label="Dismiss getting started" @click="dismissOnboard">✕</button>
      </div>
      <ol class="onboard-steps">
        <li v-for="(step, i) in steps" :key="step.key" class="onboard-step" :class="{ done: step.done }">
          <span class="onboard-mark" aria-hidden="true">{{ step.done ? '✓' : i + 1 }}</span>
          <div class="onboard-body">
            <span class="onboard-label">{{ step.label }}</span>
            <span class="muted small">{{ step.hint }}</span>
          </div>
          <button v-if="!step.done" class="btn onboard-cta" @click="step.act">{{ step.cta }}</button>
        </li>
      </ol>
    </section>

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
        <button class="btn" @click="openNewManuscript()">+ New manuscript</button>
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
          <span v-if="ms.project_id && projectName[ms.project_id]" class="badge project-badge">◧ {{ projectName[ms.project_id] }}</span>
          <span class="muted small">{{ ms.mode === 'rich' ? 'Rich text' : 'LaTeX' }} · updated {{ new Date(ms.updated_at + 'Z').toLocaleDateString() }}</span>
        </router-link>
      </div>
      <div v-else class="empty card">
        <span class="glyph">✍️</span>
        Write in the browser — rich text for everyday drafting, LaTeX when a
        journal demands it — and cite straight from your libraries. Export a
        PDF or a Word file when you're ready.
      </div>
    </section>

    <section v-if="libraries.length === 1">
      <div class="section-head">
        <h2 class="section-title">Papers</h2>
        <button class="btn btn-ghost small-btn" title="A separate shelf with its own folder and members"
          @click="openModal('library')">+ Separate library</button>
      </div>
      <div class="grid">
        <router-link :to="`/libraries/${libraries[0].id}`" class="card tile">
          <span class="display tile-name">All papers</span>
          <span class="muted small">
            {{ libraries[0].paper_count }} paper{{ libraries[0].paper_count === 1 ? '' : 's' }}
            <template v-if="libraries[0].name !== 'My papers'"> · {{ libraries[0].name }}</template>
          </span>
        </router-link>
      </div>
    </section>
    <section v-else>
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
        <div v-if="currentUser?.is_admin">
          <label for="lib-folder">Folder on server <span class="muted">(optional)</span></label>
          <input id="lib-folder" v-model="form.folder_path" placeholder="/papers" class="mono" />
          <p class="muted small hint">
            Leave empty and ResearchShelf manages a folder for you inside its
            data directory. Or point at an existing folder of PDFs on the
            server — if it doesn't exist yet, you'll be asked whether to
            create it.
          </p>
        </div>
        <p v-else class="muted small hint">
          ResearchShelf keeps this library's PDFs in a folder it manages for
          you. Add papers by uploading them, fetching by DOI or arXiv id, or
          importing from Zotero.
        </p>
        <p v-if="formError" class="error-text">{{ formError }}</p>
        <button class="btn btn-primary" :disabled="busy">Create library</button>
      </form>
    </Modal>

    <Modal v-if="showNewManuscript" title="New manuscript" @close="showNewManuscript = false">
      <form class="modal-form" @submit.prevent="createManuscript()">
        <div>
          <label for="ms-name">Name</label>
          <input id="ms-name" v-model="form.name" required placeholder="Efficient Attention Survey" />
        </div>
        <fieldset class="mode-choice">
          <legend>How do you want to write?</legend>
          <label class="mode-option" :class="{ 'mode-active': form.mode === 'rich' }">
            <input v-model="form.mode" type="radio" value="rich" />
            <span>
              <strong>Rich text</strong>
              <span class="muted small">Prose with a formatting toolbar and live preview.
                Export to PDF or Word.</span>
            </span>
          </label>
          <label class="mode-option" :class="{ 'mode-active': form.mode === 'latex' }">
            <input v-model="form.mode" type="radio" value="latex" />
            <span>
              <strong>LaTeX</strong>
              <span class="muted small">Full typesetting control, compiled on the server —
                for journals that want .tex.</span>
            </span>
          </label>
        </fieldset>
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
          <p class="muted small hint">Comma-separated. The project inbox watches new papers for these.</p>
        </div>
        <div>
          <label for="proj-domain">Field</label>
          <select id="proj-domain" v-model="form.domain">
            <option v-for="d in domainChoices" :key="d.id" :value="d.id">{{ d.label }}</option>
          </select>
          <p class="muted small hint">
            Picks the inbox's sources (PubMed for biomedical and psychology), suggested
            matrix columns and screening reasons. Every tool works for every field.
          </p>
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
  <div v-else class="home" aria-busy="true" aria-label="Loading your shelf">
    <div class="skeleton-block sk-search"></div>
    <div v-for="row in 3" :key="row" class="sk-section">
      <div class="skeleton-block sk-title"></div>
      <div class="grid">
        <div v-for="tile in 3 - (row % 2)" :key="tile" class="skeleton-block sk-tile"></div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.home { display: flex; flex-direction: column; gap: 34px; }
.sk-search { width: min(640px, 100%); height: 52px; margin: 6px auto 0; border-radius: 999px; }
.sk-section { display: flex; flex-direction: column; gap: 14px; }
.sk-title { width: 120px; height: 14px; border-radius: 6px; }
.sk-tile { height: 92px; }
.home-search {
  position: relative; width: min(640px, 100%); margin: 6px auto 0;
}
.home-search input {
  width: 100%; box-sizing: border-box; min-height: 52px; padding: 0 48px 0 48px;
  font-size: 16px; border-radius: 999px; background: var(--surface);
  border: 1px solid var(--border-strong); box-shadow: var(--shadow-sm, none);
}
.home-search input:focus { border-color: var(--accent); }
.home-search-icon {
  position: absolute; left: 18px; top: 50%; transform: translateY(-50%); pointer-events: none;
}
.home-search-key {
  position: absolute; right: 18px; top: 50%; transform: translateY(-50%); pointer-events: none;
  font: 12px var(--mono, ui-monospace, monospace); color: var(--text-2);
  border: 1px solid var(--border); border-radius: 5px; padding: 1px 6px;
}

.onboard { padding: 20px 22px; border-left: 3px solid var(--accent); }
.onboard-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 16px; }
.onboard-title { font-size: 20px; margin-bottom: 2px; }
.onboard-steps { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 12px; }
.onboard-step { display: flex; align-items: center; gap: 12px; }
.onboard-mark {
  flex: none;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 13px;
  font-weight: 650;
  background: var(--surface-2);
  color: var(--text-2);
}
.onboard-step.done .onboard-mark { background: var(--accent-soft); color: var(--accent-text); }
.onboard-body { display: flex; flex-direction: column; gap: 1px; min-width: 0; flex: 1; }
.onboard-label { font-weight: 600; }
.onboard-step.done .onboard-label { color: var(--text-2); }
.onboard-cta { flex: none; }
@media (max-width: 560px) {
  .onboard-step { flex-wrap: wrap; }
  .onboard-cta { width: 100%; margin-left: 38px; }
}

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
.project-badge { align-self: flex-start; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.modal-form { display: flex; flex-direction: column; gap: 14px; }
.hint { margin-top: 4px; }
.home-nudges { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 14px; }
.nudge { padding: 10px 14px; color: inherit; text-decoration: none; flex: 1 1 260px; }
.nudge:hover { border-color: var(--accent); }
.offline-list { padding: 14px 18px; margin-bottom: 14px; }
.offline-list .block-title { font-size: 13.5px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-2); margin: 0 0 6px; }
.offline-list ul { list-style: none; margin: 0; padding: 0; }
.offline-list li { display: flex; align-items: center; gap: 10px; padding: 4px 0; }
.offline-list li a { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>

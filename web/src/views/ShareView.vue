<script setup>
import { onMounted, ref } from 'vue'
import { publicApi } from '../api.js'

const props = defineProps({ token: String })

const share = ref(null)
const error = ref('')
const expanded = ref({})

const base = `/api/public/shares/${props.token}`

onMounted(async () => {
  try {
    share.value = await publicApi(base)
  } catch (e) {
    error.value = e.message
  }
})

const kindLabel = { library: 'library', collection: 'collection', project: 'project' }

function idLink(paper) {
  if (paper.doi) return `https://doi.org/${paper.doi}`
  if (paper.arxiv_id) return `https://arxiv.org/abs/${paper.arxiv_id}`
  return null
}
</script>

<template>
  <div class="share-page">
    <div class="share-inner">
      <p v-if="error" class="empty card">
        <span class="glyph">🔒</span>{{ error }}
      </p>

      <template v-else-if="share">
        <header class="share-head">
          <p class="muted small eyebrow">Shared {{ kindLabel[share.kind] }} · read-only</p>
          <h1 class="display share-title">{{ share.label || share.title }}</h1>
          <p class="muted small">
            {{ share.paper_count }} {{ share.paper_count === 1 ? 'paper' : 'papers' }} ·
            {{ share.allow_downloads ? 'PDFs available' : 'reading list only, no PDFs' }}
          </p>
          <div class="share-actions">
            <a class="btn" :href="`${base}/export.bib`" download>↓ BibTeX</a>
          </div>
        </header>

        <ul v-if="share.papers.length" class="share-list">
          <li v-for="paper in share.papers" :key="paper.id" class="card share-item">
            <h2 class="display item-title">{{ paper.title }}</h2>
            <p class="muted small item-meta">
              <span v-if="paper.authors.length">{{ paper.authors.join(', ') }}</span>
              <span v-if="paper.year"> · {{ paper.year }}</span>
              <span v-if="paper.venue"> · {{ paper.venue }}</span>
            </p>
            <p v-if="paper.abstract" class="abstract small">
              {{ expanded[paper.id] ? paper.abstract : paper.abstract.slice(0, 320) }}<template
                v-if="!expanded[paper.id] && paper.abstract.length > 320">…</template>
              <button
                v-if="paper.abstract.length > 320" class="btn btn-ghost btn-more"
                @click="expanded[paper.id] = !expanded[paper.id]"
              >{{ expanded[paper.id] ? 'less' : 'more' }}</button>
            </p>
            <div class="item-actions">
              <a
                v-if="idLink(paper)" class="btn btn-ghost" :href="idLink(paper)"
                target="_blank" rel="noreferrer noopener"
              >{{ paper.doi ? `doi:${paper.doi}` : `arXiv:${paper.arxiv_id}` }}</a>
              <a
                v-if="share.allow_downloads && paper.has_file" class="btn"
                :href="`${base}/papers/${paper.id}/file`"
              >↓ PDF</a>
            </div>
          </li>
        </ul>
        <p v-else class="empty card"><span class="glyph">📚</span>Nothing shared here yet.</p>

        <footer class="share-foot muted small">
          Shared from ResearchShelf. Anyone with this link can see this page —
          nothing else on the server is reachable from it.
        </footer>
      </template>
    </div>
  </div>
</template>

<style scoped>
.share-page {
  height: 100dvh;
  overflow-y: auto;
  background: var(--bg);
}
.share-inner {
  max-width: 780px;
  margin: 0 auto;
  padding: clamp(24px, 6vw, 56px) clamp(16px, 4vw, 32px) 64px;
}

.share-head { margin-bottom: 26px; }
.eyebrow { text-transform: uppercase; letter-spacing: 0.07em; }
.share-title { font-size: clamp(24px, 5vw, 32px); margin: 4px 0 6px; }
.share-actions { display: flex; gap: 8px; margin-top: 14px; }

.share-list { list-style: none; padding: 0; display: flex; flex-direction: column; gap: 12px; }
.share-item { padding: 16px 18px; }
.item-title { font-size: 17px; margin-bottom: 4px; }
.item-meta { overflow-wrap: anywhere; }
.abstract { margin-top: 10px; color: var(--text-2); line-height: 1.55; }
.btn-more { padding: 0 4px; min-width: 0; font-size: 12px; }
.item-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }

.share-foot {
  margin-top: 28px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
}
</style>

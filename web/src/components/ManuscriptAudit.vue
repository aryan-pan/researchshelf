<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api.js'
import Modal from './Modal.vue'
import SubmissionTools from './SubmissionTools.vue'

const props = defineProps({
  id: { type: [String, Number], required: true },
  latex: Boolean,
})
const emit = defineEmits(['close'])

const report = ref(null)
const loading = ref(false)
const error = ref('')

const clean = computed(
  () =>
    report.value &&
    !report.value.retracted.length &&
    !report.value.unresolved.length &&
    !report.value.superseded.length &&
    !report.value.uncited_project_papers.length &&
    !report.value.cites_everything,
)

async function run() {
  loading.value = true
  error.value = ''
  try {
    report.value = await api(`/api/manuscripts/${props.id}/audit`)
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

function byline(paper) {
  const names = paper.authors || []
  const lead = names.length > 2 ? `${names[0]} et al.` : names.join(', ')
  return [lead, paper.year].filter(Boolean).join(' · ')
}

onMounted(run)
</script>

<template>
  <Modal title="Check draft" wide @close="emit('close')">
    <p v-if="loading && !report" class="muted small">Reading your draft…</p>
    <p v-else-if="error" class="error-text small">{{ error }}</p>

    <template v-else-if="report">
      <p class="muted small summary">
        {{ report.cited_count }}
        {{ report.cited_count === 1 ? 'citation resolves' : 'citations resolve' }}
        to papers on your shelf.
      </p>

      <div v-if="clean" class="empty audit-clean">
        <span class="glyph">✓</span>
        Nothing to flag. Every citation resolves, none of the cited work has been
        retracted or superseded, and nothing you collected is sitting unused.
      </div>

      <section v-if="report.retracted.length" class="finding alarm">
        <h3 class="finding-title">
          <span class="finding-mark" aria-hidden="true">⚠</span>
          {{ report.retracted.length }} retracted
          {{ report.retracted.length === 1 ? 'paper is' : 'papers are' }} cited
        </h3>
        <p class="finding-note small">
          Citing retracted work is the one finding worth stopping for — remove the
          claim it supports, or say explicitly that it was retracted.
        </p>
        <ul class="rows">
          <li v-for="p in report.retracted" :key="p.paper_id" class="row row-alarm">
            <div class="row-main">
              <a class="row-title" :href="`/papers/${p.paper_id}`" target="_blank"
                rel="noopener">{{ p.title }}</a>
              <span class="muted small">{{ byline(p) }}</span>
            </div>
            <div class="row-side">
              <code class="key mono">{{ p.citekey }}</code>
              <a v-if="p.source_url" class="small" :href="p.source_url" target="_blank"
                rel="noopener">Retraction notice ↗</a>
              <span v-else class="muted small">Flagged via {{ p.source }}</span>
            </div>
          </li>
        </ul>
      </section>

      <section v-if="report.unresolved.length" class="finding">
        <h3 class="finding-title">
          {{ report.unresolved.length }} cite
          {{ report.unresolved.length === 1 ? 'key matches' : 'keys match' }} no paper
        </h3>
        <p class="finding-note small">
          These render as <code class="mono">[?]</code> in the PDF. Add the paper to a
          library, or fix the key — the Cite button inserts the right one.
        </p>
        <ul class="rows">
          <li v-for="key in report.unresolved" :key="key" class="row">
            <code class="key mono">{{ key }}</code>
            <span class="muted small">no matching paper</span>
          </li>
        </ul>
      </section>

      <section v-if="report.superseded.length" class="finding">
        <h3 class="finding-title">
          {{ report.superseded.length }} cited
          {{ report.superseded.length === 1 ? 'preprint has' : 'preprints have' }}
          a published version
        </h3>
        <p class="finding-note small">
          Reviewers expect the version of record. Accept the update on the paper page
          and the bibliography follows.
        </p>
        <ul class="rows">
          <li v-for="p in report.superseded" :key="p.paper_id" class="row">
            <div class="row-main">
              <a class="row-title" :href="`/papers/${p.paper_id}`" target="_blank"
                rel="noopener">{{ p.title }}</a>
              <span class="muted small">
                Published as {{ p.published_doi }}
                <template v-if="p.published_venue"> — {{ p.published_venue }}</template>
                <template v-if="p.published_year"> ({{ p.published_year }})</template>
              </span>
            </div>
            <code class="key mono">{{ p.citekey }}</code>
          </li>
        </ul>
      </section>

      <section v-if="report.uncited_project_papers.length" class="finding">
        <h3 class="finding-title">
          {{ report.uncited_project_papers.length }} project
          {{ report.uncited_project_papers.length === 1 ? 'paper is' : 'papers are' }}
          never cited
        </h3>
        <p class="finding-note small">
          Reading you gathered for this project and left out. Often deliberate —
          sometimes the citation you meant to add.
        </p>
        <ul class="rows">
          <li v-for="p in report.uncited_project_papers" :key="p.paper_id" class="row">
            <div class="row-main">
              <a class="row-title" :href="`/papers/${p.paper_id}`" target="_blank"
                rel="noopener">{{ p.title }}</a>
              <span class="muted small">{{ byline(p) }}</span>
            </div>
            <code class="key mono">{{ p.citekey }}</code>
          </li>
        </ul>
      </section>

      <p v-if="report.cites_everything" class="muted small everything">
        This draft carries <code class="mono">\nocite{*}</code>, so the bibliography
        will list your entire shelf, not just the work you cite.
      </p>

      <div class="audit-actions">
        <button class="btn" :disabled="loading" @click="run">
          {{ loading ? 'Checking…' : 'Re-check' }}
        </button>
        <button class="btn btn-primary" @click="emit('close')">Done</button>
      </div>
    </template>
    <SubmissionTools v-if="report" :id="id" :latex="latex" />
  </Modal>
</template>

<style scoped>
.summary { margin-bottom: 12px; }

.audit-clean {
  background: var(--surface-2);
  border-radius: var(--radius-sm);
  padding: 22px 18px;
  line-height: 1.5;
}
.audit-clean .glyph { color: var(--read); }

.finding {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
  padding: 12px 14px;
  margin-bottom: 12px;
}
.finding.alarm {
  border-color: var(--danger);
  border-left-width: 4px;
  background: var(--danger-soft);
}

.finding-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14.5px;
  margin: 0 0 2px;
}
.finding.alarm .finding-title { color: var(--danger); }
.finding-mark { font-size: 16px; }

.finding-note { color: var(--text-2); margin: 0 0 10px; }

.rows {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 7px 10px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}
.row-alarm { background: var(--surface); }

.row-main { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.row-title { font-weight: 600; font-size: 14px; }
.row-side { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }

.key {
  font-size: 12.5px;
  color: var(--text-2);
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 5px;
  padding: 1px 6px;
}

.everything {
  padding: 8px 0 0;
}

.audit-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 14px;
}
</style>

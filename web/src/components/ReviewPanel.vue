<script setup>
// Systematic review for a project: protocol, two-stage screening (with
// dual-reviewer conflicts) and the PRISMA flow.
import { computed, onMounted, ref, watch } from 'vue'
import { api, downloadText, reportError } from '../api.js'
import SearchLog from './SearchLog.vue'

const props = defineProps({ projectId: { type: [Number, String], required: true } })
const emit = defineEmits(['changed'])

const overview = ref(null)
const view = ref('screen')
const stage = ref('ta')
const screening = ref(null)
const prisma = ref(null)
const filter = ref('todo')
const expanded = ref(new Set())
const busy = ref(new Set())
const protocolForm = ref(null)

// The form follows the project's field: a question in its own terms, and the
// population / intervention / comparison / outcome breakdown only where
// reviews are framed that way (or where it is already filled in).
const QUESTION_EXAMPLES = {
  cs: 'Which methods reduce the memory cost of attention in transformers, and how are they evaluated?',
  biomedical: 'In adults with insomnia, does CBT-I improve sleep quality compared with medication?',
  psychology: 'Does growth-mindset training improve academic performance in secondary-school students?',
  social: 'How does remote work affect career progression for parents of young children?',
  physical: 'Which approaches have been used to measure the neutron lifetime, and how do their results compare?',
  humanities: 'How have historians explained the decline of the Hanseatic League?',
}
const questionExample = computed(() =>
  QUESTION_EXAMPLES[overview.value?.domain.id] || 'What is known about your topic, and where do the studies disagree?')
const showPico = computed(() => {
  const saved = overview.value?.protocol || {}
  return Boolean(overview.value?.domain.review_first
    || ['population', 'intervention', 'comparison', 'outcome'].some((k) => (saved[k] || '').trim()))
})
const protocolSaved = ref(false)
const protocolError = ref('')

const canScreen = computed(() => overview.value?.can_screen)
const loggedTotal = computed(() => (prisma.value?.sources || []).reduce((n, src) => n + src.records, 0))
const reasons = computed(() => overview.value?.protocol.exclusion_reasons || [])

async function loadOverview() {
  overview.value = await api(`/api/projects/${props.projectId}/review`)
  const p = overview.value.protocol
  protocolForm.value = { ...p, reasons_text: p.exclusion_reasons.join('\n') }
  if (!p.exists) view.value = 'protocol'
}

async function loadScreening() {
  screening.value = await api(`/api/projects/${props.projectId}/screening?stage=${stage.value}`)
}

async function loadPrisma() {
  prisma.value = await api(`/api/projects/${props.projectId}/prisma`)
}

onMounted(async () => {
  try {
    await loadOverview()
    await Promise.all([loadScreening(), loadPrisma()])
  } catch (e) {
    reportError(e, "Couldn't load the review")
  }
})

watch(stage, () => {
  filter.value = 'todo'
  loadScreening().catch((e) => reportError(e, "Couldn't load screening"))
})
watch(view, (v) => {
  if (v === 'prisma') loadPrisma().catch((e) => reportError(e, "Couldn't load PRISMA"))
})

async function saveProtocol() {
  protocolError.value = ''
  const f = protocolForm.value
  try {
    overview.value = await api(`/api/projects/${props.projectId}/review`, {
      method: 'PUT',
      body: {
        enabled: true,
        question: f.question, population: f.population, intervention: f.intervention,
        comparison: f.comparison, outcome: f.outcome, inclusion_md: f.inclusion_md,
        exclusion_md: f.exclusion_md, dual_screening: f.dual_screening,
        exclusion_reasons: f.reasons_text.split('\n').map((r) => r.trim()).filter(Boolean),
        records_other_sources: Number(f.records_other_sources) || 0,
        duplicates_removed: Number(f.duplicates_removed) || 0,
      },
    })
    protocolForm.value = {
      ...overview.value.protocol, reasons_text: overview.value.protocol.exclusion_reasons.join('\n'),
    }
    protocolSaved.value = true
    setTimeout(() => (protocolSaved.value = false), 1600)
    await Promise.all([loadScreening(), loadPrisma()])
    emit('changed')
  } catch (e) {
    protocolError.value = e.message
  }
}

const counts = computed(() => {
  const rs = screening.value?.records || []
  return {
    todo: rs.filter((r) => !r.mine && !r.resolved && (screening.value.dual ? r.status !== 'conflict' : r.status === 'unscreened' || r.status === 'maybe')).length,
    conflict: rs.filter((r) => r.status === 'conflict' || r.status === 'maybe').length,
    include: rs.filter((r) => r.final === 'include').length,
    exclude: rs.filter((r) => r.final === 'exclude').length,
    all: rs.length,
    mine: rs.filter((r) => r.mine).length,
  }
})

const shown = computed(() => {
  const rs = screening.value?.records || []
  switch (filter.value) {
    case 'todo':
      return rs.filter((r) => !r.mine && !r.resolved && (screening.value.dual ? r.status !== 'conflict' : r.status === 'unscreened' || r.status === 'maybe'))
    case 'conflict': return rs.filter((r) => r.status === 'conflict' || r.status === 'maybe')
    case 'include': return rs.filter((r) => r.final === 'include')
    case 'exclude': return rs.filter((r) => r.final === 'exclude')
    default: return rs
  }
})

const STATUS = {
  unscreened: 'Not screened', awaiting: 'Awaiting 2nd reviewer', maybe: 'Maybe',
  conflict: 'Conflict', include: 'Included', exclude: 'Excluded',
}

// Excluding asks for a reason first: { paperId, mode: 'vote' | 'resolve' }.
const askingReason = ref(null)

function exclude(record, mode) {
  if (!reasons.value.length) return mode === 'vote' ? vote(record, 'exclude') : resolve(record, 'exclude')
  askingReason.value = { paperId: record.paper_id, mode }
}

function pickReason(record, reason) {
  const mode = askingReason.value?.mode
  askingReason.value = null
  return mode === 'resolve' ? resolve(record, 'exclude', reason) : vote(record, 'exclude', reason)
}

async function vote(record, decision, reason = '') {
  busy.value = new Set(busy.value).add(record.paper_id)
  try {
    await api(`/api/projects/${props.projectId}/screening/${record.paper_id}`, {
      method: 'PUT', body: { stage: stage.value, decision, reason },
    })
    await Promise.all([loadScreening(), loadPrisma()])
    emit('changed')
  } catch (e) {
    reportError(e, "Couldn't save the decision")
  } finally {
    const next = new Set(busy.value)
    next.delete(record.paper_id)
    busy.value = next
  }
}

async function resolve(record, decision, reason = '') {
  try {
    await api(`/api/projects/${props.projectId}/screening/${record.paper_id}/resolve`, {
      method: 'PUT', body: { stage: stage.value, decision, reason },
    })
    await Promise.all([loadScreening(), loadPrisma()])
    emit('changed')
  } catch (e) {
    reportError(e, "Couldn't resolve")
  }
}

function toggle(id) {
  const next = new Set(expanded.value)
  next.has(id) ? next.delete(id) : next.add(id)
  expanded.value = next
}

function downloadLog() {
  downloadText(`/api/projects/${props.projectId}/screening/export.csv`, 'screening-log.csv')
}

// --- PRISMA SVG ------------------------------------------------------------
function esc(text) {
  return String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

function prismaSvg() {
  const p = prisma.value
  const W = 720
  const boxes = []
  const box = (x, y, w, h, lines) => {
    boxes.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="6" fill="#fff" stroke="#333"/>`)
    lines.forEach((line, i) => boxes.push(
      `<text x="${x + 10}" y="${y + 22 + i * 18}" font-family="Helvetica, Arial, sans-serif" font-size="13">${esc(line)}</text>`,
    ))
  }
  const arrow = (x1, y1, x2, y2) => boxes.push(
    `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="#333" marker-end="url(#a)"/>`,
  )
  const reasonsLines = p.fulltext_exclusion_reasons.map((r) => `  ${r.reason} (n = ${r.count})`)
  const exH = Math.max(60, 40 + reasonsLines.length * 18)
  const sourceLines = p.sources.map((s) => `  ${s.source} (n = ${s.records})`)
  const idH = Math.max(60, 40 + sourceLines.length * 18 + (p.from_other_sources ? 18 : 0))
  box(20, 20, 320, idH, [`Records identified (n = ${p.identified})`, ...sourceLines, p.from_other_sources ? `incl. other sources (n = ${p.from_other_sources})` : ''])
  box(380, 20, 320, 60, [`Duplicates removed (n = ${p.duplicates_removed})`])
  arrow(340, 50, 380, 50)
  const y1 = idH + 60
  box(20, y1, 320, 60, [`Records screened (n = ${p.screened})`])
  box(380, y1, 320, 60, [`Records excluded (n = ${p.screen_excluded})`])
  arrow(180, idH + 20, 180, y1)
  arrow(340, y1 + 30, 380, y1 + 30)
  const y2 = y1 + 100
  box(20, y2, 320, 60, [`Full texts assessed for eligibility (n = ${p.fulltext_assessed})`])
  box(380, y2, 320, exH, [`Full texts excluded (n = ${p.fulltext_excluded})`, ...reasonsLines])
  arrow(180, y1 + 60, 180, y2)
  arrow(340, y2 + 30, 380, y2 + 30)
  const incY = Math.max(y2 + 100, y2 + exH + 30)
  box(20, incY, 320, 60, [`Studies included in review (n = ${p.included})`])
  arrow(180, y2 + 60, 180, incY)
  const H = incY + 80
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">` +
    '<defs><marker id="a" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto"><path d="M0,0 L8,3 L0,6 z" fill="#333"/></marker></defs>' +
    `<rect width="100%" height="100%" fill="#fff"/>${boxes.join('')}</svg>`
}

function downloadPrisma() {
  const blob = new Blob([prismaSvg()], { type: 'image/svg+xml' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = 'prisma-flow.svg'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
</script>

<template>
  <div v-if="overview" class="review">
    <div class="review-nav">
      <div class="chips" role="tablist" aria-label="Review sections">
        <button class="chip" :class="{ active: view === 'protocol' }" @click="view = 'protocol'">Protocol</button>
        <button class="chip" :class="{ active: view === 'screen' }" @click="view = 'screen'">
          Screening
          <span v-if="prisma && (prisma.conflicts.ta + prisma.conflicts.ft)" class="count highlight">
            {{ prisma.conflicts.ta + prisma.conflicts.ft }}
          </span>
        </button>
        <button class="chip" :class="{ active: view === 'searches' }" @click="view = 'searches'">
          Searches
          <span v-if="prisma?.pending_duplicates" class="count highlight" title="Probable duplicates to check">{{ prisma.pending_duplicates }}</span>
        </button>
        <button class="chip" :class="{ active: view === 'prisma' }" @click="view = 'prisma'">PRISMA</button>
      </div>
      <span class="muted small">
        {{ overview.domain.label }} ·
        {{ overview.protocol.dual_screening ? 'Two reviewers per paper' : 'One reviewer per paper' }}
      </span>
    </div>

    <!-- Protocol -->
    <form v-if="view === 'protocol'" class="card protocol" @submit.prevent="saveProtocol()">
      <p v-if="!overview.protocol.exists" class="muted small">
        Set out the question and criteria before screening — everyone screening
        sees them next to each paper. You can change them later.
      </p>
      <div>
        <label for="rv-q">Review question</label>
        <textarea id="rv-q" v-model="protocolForm.question" rows="2" :readonly="!canScreen"
          :placeholder="questionExample" />
      </div>
      <div v-if="showPico" class="pico">
        <div><label for="rv-p">Population</label><textarea id="rv-p" v-model="protocolForm.population" rows="2" :readonly="!canScreen" /></div>
        <div><label for="rv-i">Intervention / exposure</label><textarea id="rv-i" v-model="protocolForm.intervention" rows="2" :readonly="!canScreen" /></div>
        <div><label for="rv-c">Comparison</label><textarea id="rv-c" v-model="protocolForm.comparison" rows="2" :readonly="!canScreen" /></div>
        <div><label for="rv-o">Outcome</label><textarea id="rv-o" v-model="protocolForm.outcome" rows="2" :readonly="!canScreen" /></div>
      </div>
      <div class="pico">
        <div><label for="rv-inc">Inclusion criteria</label><textarea id="rv-inc" v-model="protocolForm.inclusion_md" rows="4" :readonly="!canScreen" /></div>
        <div><label for="rv-exc">Exclusion criteria</label><textarea id="rv-exc" v-model="protocolForm.exclusion_md" rows="4" :readonly="!canScreen" /></div>
      </div>
      <div>
        <label for="rv-reasons">Exclusion reasons (one per line)</label>
        <textarea id="rv-reasons" v-model="protocolForm.reasons_text" rows="4" :readonly="!canScreen" />
        <p class="muted small hint">What screeners pick from when they exclude a paper; these become the PRISMA exclusion counts.</p>
      </div>
      <label class="check">
        <input v-model="protocolForm.dual_screening" type="checkbox" :disabled="!canScreen" />
        Two independent reviewers per paper — each decides without seeing the other; disagreements become conflicts to resolve
      </label>
      <details class="more">
        <summary>Counts for searches done elsewhere</summary>
        <div class="pico">
          <div>
            <label for="rv-dup">Duplicates removed before screening</label>
            <input id="rv-dup" v-model="protocolForm.duplicates_removed" type="number" min="0" :readonly="!canScreen" />
          </div>
          <div>
            <label for="rv-other">Records from other sources</label>
            <input id="rv-other" v-model="protocolForm.records_other_sources" type="number" min="0" :readonly="!canScreen" />
          </div>
        </div>
        <p class="muted small hint">Only for searches handled outside ResearchShelf; they go into the PRISMA diagram. Searches imported or logged under Searches are counted on their own.</p>
      </details>
      <p v-if="protocolError" class="error-text">{{ protocolError }}</p>
      <div v-if="canScreen" class="actions">
        <span v-if="protocolSaved" class="muted small">Saved</span>
        <button class="btn btn-primary">{{ overview.protocol.exists ? 'Save protocol' : 'Start the review' }}</button>
      </div>
    </form>

    <!-- Screening -->
    <template v-else-if="view === 'screen' && screening">
      <div class="screen-bar">
        <div class="chips">
          <button class="chip" :class="{ active: stage === 'ta' }" @click="stage = 'ta'">1 · Title & abstract</button>
          <button class="chip" :class="{ active: stage === 'ft' }" @click="stage = 'ft'">2 · Full text</button>
        </div>
        <span v-if="screening.agreement.pairs" class="muted small" title="Over papers two reviewers both screened">
          Agreement {{ screening.agreement.percent_agreement }}%
          <template v-if="screening.agreement.kappa !== null"> · κ = {{ screening.agreement.kappa }}</template>
          ({{ screening.agreement.pairs }} papers)
        </span>
        <button class="btn btn-ghost" @click="downloadLog">↓ Screening log</button>
      </div>
      <div class="chips filter-row">
        <button class="chip" :class="{ active: filter === 'todo' }" @click="filter = 'todo'">To screen <span class="count">{{ counts.todo }}</span></button>
        <button class="chip" :class="{ active: filter === 'conflict' }" @click="filter = 'conflict'">Conflicts & maybes <span class="count" :class="{ highlight: counts.conflict }">{{ counts.conflict }}</span></button>
        <button class="chip" :class="{ active: filter === 'include' }" @click="filter = 'include'">Included <span class="count">{{ counts.include }}</span></button>
        <button class="chip" :class="{ active: filter === 'exclude' }" @click="filter = 'exclude'">Excluded <span class="count">{{ counts.exclude }}</span></button>
        <button class="chip" :class="{ active: filter === 'all' }" @click="filter = 'all'">All <span class="count">{{ counts.all }}</span></button>
      </div>
      <details v-if="overview.protocol.question || overview.protocol.inclusion_md" class="criteria small">
        <summary>Criteria</summary>
        <p v-if="overview.protocol.question"><strong>Question.</strong> {{ overview.protocol.question }}</p>
        <p v-if="overview.protocol.inclusion_md" class="pre"><strong>Include:</strong> {{ overview.protocol.inclusion_md }}</p>
        <p v-if="overview.protocol.exclusion_md" class="pre"><strong>Exclude:</strong> {{ overview.protocol.exclusion_md }}</p>
      </details>

      <div v-if="!shown.length" class="empty card">
        <template v-if="!screening.records.length && stage === 'ft'">Nothing has been included at title & abstract yet.</template>
        <template v-else-if="!screening.records.length">Add papers to the project to screen them.</template>
        <template v-else-if="filter === 'todo'">Nothing left for you to screen at this stage. 🎉</template>
        <template v-else>Nothing here.</template>
      </div>
      <ul class="records">
        <li v-for="r in shown" :key="r.paper_id" class="card record" :class="r.status">
          <div class="record-head">
            <router-link :to="`/papers/${r.paper_id}`" class="record-title">{{ r.title }}</router-link>
            <span v-if="r.retracted" class="badge retracted" title="Marked as retracted: verify before citing">Retracted</span>
            <span class="badge status-badge" :class="r.status">{{ STATUS[r.status] }}<template v-if="r.resolved"> (resolved)</template></span>
          </div>
          <p class="muted small">
            {{ r.authors.slice(0, 4).join(', ') }}<template v-if="r.authors.length > 4"> et al.</template>
            <template v-if="r.year"> · {{ r.year }}</template>
            <template v-if="r.venue"> · {{ r.venue }}</template>
            <template v-if="stage === 'ft'"> · <router-link :to="`/papers/${r.paper_id}/read`">{{ r.has_pdf ? 'Read full text' : 'No PDF yet' }}</router-link></template>
          </p>
          <p v-if="r.abstract" class="abstract small" :class="{ clamp: !expanded.has(r.paper_id) }" @click="toggle(r.paper_id)">{{ r.abstract }}</p>
          <p v-else class="muted small">No abstract.</p>
          <p v-if="r.final === 'exclude' && r.final_reason" class="small">Reason: {{ r.final_reason }}</p>
          <ul v-if="r.votes.length" class="votes small">
            <li v-for="v in r.votes" :key="v.user_id">
              <strong>{{ v.user_name }}</strong>: {{ v.decision }}<template v-if="v.reason"> — {{ v.reason }}</template>
            </li>
          </ul>
          <p v-else-if="r.vote_count && screening.dual" class="muted small">
            {{ r.vote_count }} decision{{ r.vote_count === 1 ? '' : 's' }} recorded — hidden until you decide.
          </p>
          <div v-if="canScreen && askingReason?.paperId === r.paper_id" class="decide">
            <span class="small">Why exclude?</span>
            <button v-for="reason in reasons" :key="reason" class="btn reason-btn" @click="pickReason(r, reason)">{{ reason }}</button>
            <button class="btn btn-ghost" @click="askingReason = null">Cancel</button>
          </div>
          <div v-else-if="canScreen" class="decide">
            <template v-if="r.status === 'conflict' || (r.status === 'maybe' && !screening.dual) || r.resolved">
              <button class="btn" @click="resolve(r, 'include')">Resolve: include</button>
              <button class="btn" @click="exclude(r, 'resolve')">Resolve: exclude</button>
              <button v-if="r.resolved" class="btn btn-ghost" @click="resolve(r, null)">Reopen</button>
            </template>
            <template v-if="!r.resolved">
              <span class="muted small my-label">{{ r.mine ? `You: ${r.mine.decision}` : 'Your decision:' }}</span>
              <button class="btn decide-include" :class="{ active: r.mine?.decision === 'include' }" :disabled="busy.has(r.paper_id)" @click="vote(r, 'include')">Include</button>
              <button class="btn decide-exclude" :class="{ active: r.mine?.decision === 'exclude' }" :disabled="busy.has(r.paper_id)" @click="exclude(r, 'vote')">Exclude</button>
              <button class="btn" :class="{ active: r.mine?.decision === 'maybe' }" :disabled="busy.has(r.paper_id)" @click="vote(r, 'maybe')">Maybe</button>
              <button v-if="r.mine" class="btn btn-ghost" @click="vote(r, null)">Undo</button>
            </template>
          </div>
        </li>
      </ul>
    </template>

    <SearchLog v-else-if="view === 'searches'" :project-id="projectId" :can-edit="canScreen"
      @changed="loadPrisma().catch(() => {}); loadScreening().catch(() => {}); emit('changed')" />

    <!-- PRISMA -->
    <section v-else-if="view === 'prisma' && prisma" class="prisma card">
      <div class="prisma-flow">
        <div class="pbox">Records identified<b>{{ prisma.identified }}</b>
          <ul v-if="prisma.sources.length" class="small sources">
            <li v-for="s in prisma.sources" :key="s.source">{{ s.source }}: {{ s.records }}</li>
          </ul>
          <span v-if="prisma.from_other_sources" class="muted small">incl. {{ prisma.from_other_sources }} from other sources</span>
          <span v-if="loggedTotal > prisma.identified" class="small mismatch">
            The logged searches found {{ loggedTotal }} records but {{ prisma.identified }} are in the review.
            Import the remaining exports under Searches so the counts add up.
          </span>
        </div>
        <div class="pside">Duplicates removed<b>{{ prisma.duplicates_removed }}</b>
          <span v-if="prisma.pending_duplicates" class="small">{{ prisma.pending_duplicates }} probable {{ prisma.pending_duplicates === 1 ? 'duplicate' : 'duplicates' }} still to check (<a href="#" @click.prevent="view = 'searches'">Searches</a>)</span>
        </div>
        <div class="pbox">Records screened (title & abstract)<b>{{ prisma.screened }}</b><span v-if="prisma.screen_pending" class="muted small">{{ prisma.screen_pending }} still to settle</span></div>
        <div class="pside">Records excluded<b>{{ prisma.screen_excluded }}</b></div>
        <div class="pbox">Full texts assessed<b>{{ prisma.fulltext_assessed }}</b><span v-if="prisma.fulltext_pending" class="muted small">{{ prisma.fulltext_pending }} still to settle</span></div>
        <div class="pside">Full texts excluded<b>{{ prisma.fulltext_excluded }}</b>
          <ul v-if="prisma.fulltext_exclusion_reasons.length" class="small">
            <li v-for="r in prisma.fulltext_exclusion_reasons" :key="r.reason">{{ r.reason }}: {{ r.count }}</li>
          </ul>
        </div>
        <div class="pbox included">Studies included<b>{{ prisma.included }}</b></div>
      </div>
      <div class="actions">
        <button class="btn" @click="downloadPrisma">↓ PRISMA diagram (SVG)</button>
        <button class="btn btn-ghost" @click="downloadLog">↓ Screening log (CSV)</button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.review { display: flex; flex-direction: column; gap: 14px; }
.review-nav, .screen-bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; justify-content: space-between; }
.protocol { padding: 18px; display: flex; flex-direction: column; gap: 12px; }
.protocol textarea, .protocol input[type=number] { width: 100%; }
.more summary { cursor: pointer; color: var(--text-2); font-size: 13px; }
.more .pico { margin-top: 10px; }
.pico { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
.check { display: flex; gap: 8px; align-items: flex-start; font-weight: normal; }
.check input { width: auto; margin-top: 3px; }
.actions { display: flex; gap: 10px; justify-content: flex-end; align-items: center; flex-wrap: wrap; }
.filter-row { flex-wrap: wrap; }
.criteria { padding: 8px 12px; border: 1px solid var(--border); border-radius: 8px; }
.criteria summary { cursor: pointer; color: var(--text-2); }
.pre { white-space: pre-wrap; }
.records { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.record { padding: 14px 16px; display: flex; flex-direction: column; gap: 6px; }
.record.conflict { border-color: var(--danger); }
.record-head { display: flex; justify-content: space-between; gap: 10px; align-items: flex-start; }
.record-title { font-weight: 600; color: var(--text); }
.record p { margin: 0; }
.abstract { color: var(--text-2); cursor: pointer; line-height: 1.5; }
.abstract.clamp { display: -webkit-box; -webkit-line-clamp: 3; line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.votes { margin: 0; padding-left: 18px; }
.decide { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: 4px; }
.reason-btn { font-weight: normal; }
.my-label { margin-left: auto; }
.decide .btn.active { background: var(--accent-soft); border-color: var(--accent); color: var(--accent); }
.decide-include.active { background: var(--success-soft, var(--accent-soft)); }
.decide-exclude.active { background: var(--danger-soft); border-color: var(--danger); color: var(--danger); }
.status-badge { flex: none; }
.status-badge.include { color: var(--accent); background: var(--accent-soft); }
.status-badge.exclude { color: var(--text-2); }
.status-badge.conflict { color: var(--danger); background: var(--danger-soft); }
.prisma { padding: 18px; display: flex; flex-direction: column; gap: 14px; }
.prisma-flow { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px 24px; }
.pbox, .pside {
  border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px;
  display: flex; flex-direction: column; gap: 2px;
}
.pbox b, .pside b { font-size: 1.4rem; }
.pbox.included { border-color: var(--accent); background: var(--accent-soft); }
.pside { color: var(--text-2); }
.pside ul, .pbox ul { margin: 4px 0 0; padding-left: 18px; }
.sources { color: var(--text-2); }
.mismatch { color: var(--danger); margin-top: 4px; }
@media (max-width: 600px) {
  .prisma-flow { grid-template-columns: 1fr; }
  .my-label { margin-left: 0; width: 100%; }
}
</style>

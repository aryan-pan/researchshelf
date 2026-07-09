<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import * as pdfjs from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { api, authorizedUrl } from '../api.js'

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl

const props = defineProps({ id: String })

const paper = ref(null)
const pageCount = ref(0)
const currentPage = ref(1)
const zoom = ref(1)
const status = ref('')
const error = ref('')

const scroller = ref(null)

let pdf = null
let observer = null
let baseAspect = 1.4
const rendered = new Map()
let saveTimer = null
let lastSavedPage = 0
let readingStatus = 'reading'

onMounted(async () => {
  try {
    paper.value = await api(`/api/papers/${props.id}`)
    const state = await api(`/api/papers/${props.id}/reading-state`)
    const startPage = state?.page || 1
    readingStatus = state?.status === 'read' ? 'read' : 'reading'

    const { url, headers } = authorizedUrl(`/api/papers/${props.id}/file`)
    pdf = await pdfjs.getDocument({ url, httpHeaders: headers }).promise
    pageCount.value = pdf.numPages

    const first = await pdf.getPage(1)
    const viewport = first.getViewport({ scale: 1 })
    baseAspect = viewport.height / viewport.width

    await buildPlaceholders()
    if (startPage > 1 && startPage <= pdf.numPages) {
      document.getElementById(`page-${startPage}`)?.scrollIntoView()
      currentPage.value = startPage
      lastSavedPage = startPage
    }
  } catch (e) {
    error.value = e.message || 'Could not load PDF'
  }
})

onBeforeUnmount(() => {
  observer?.disconnect()
  clearTimeout(saveTimer)
  if (currentPage.value !== lastSavedPage) saveProgress()
  pdf?.destroy()
})

async function buildPlaceholders() {
  const container = scroller.value
  container.querySelectorAll('.page').forEach((el) => el.remove())
  rendered.clear()
  observer?.disconnect()
  observer = new IntersectionObserver(onIntersect, { root: container, rootMargin: '600px 0px' })

  const width = pageWidth()
  for (let i = 1; i <= pdf.numPages; i++) {
    const holder = document.createElement('div')
    holder.className = 'page'
    holder.id = `page-${i}`
    holder.dataset.page = i
    holder.style.width = `${width}px`
    holder.style.height = `${Math.round(width * baseAspect)}px`
    container.appendChild(holder)
    observer.observe(holder)
  }
}

function pageWidth() {
  const available = Math.min(scroller.value.clientWidth - 16, 860)
  return Math.round(available * zoom.value)
}

function onIntersect(entries) {
  for (const entry of entries) {
    const pageNum = Number(entry.target.dataset.page)
    if (entry.isIntersecting) {
      renderPage(pageNum, entry.target)
      if (entry.intersectionRatio > 0) trackPage()
    }
  }
}

async function renderPage(pageNum, holder) {
  if (rendered.has(pageNum)) return
  rendered.set(pageNum, true)
  try {
    const page = await pdf.getPage(pageNum)
    const width = pageWidth()
    const scale = width / page.getViewport({ scale: 1 }).width
    const viewport = page.getViewport({ scale })
    const ratio = window.devicePixelRatio || 1

    const canvas = document.createElement('canvas')
    canvas.width = Math.floor(viewport.width * ratio)
    canvas.height = Math.floor(viewport.height * ratio)
    canvas.style.width = `${Math.floor(viewport.width)}px`
    canvas.style.height = `${Math.floor(viewport.height)}px`
    holder.style.width = `${Math.floor(viewport.width)}px`
    holder.style.height = `${Math.floor(viewport.height)}px`

    await page.render({
      canvasContext: canvas.getContext('2d'),
      viewport,
      transform: ratio !== 1 ? [ratio, 0, 0, ratio, 0, 0] : undefined,
    }).promise
    holder.replaceChildren(canvas)
  } catch {
    rendered.delete(pageNum)
  }
}

function trackPage() {
  const container = scroller.value
  if (!container) return
  const middle = container.scrollTop + container.clientHeight / 2
  let best = 1
  container.querySelectorAll('.page').forEach((el) => {
    if (el.offsetTop <= middle) best = Number(el.dataset.page)
  })
  if (best !== currentPage.value) {
    currentPage.value = best
    scheduleSave()
  }
}

function scheduleSave() {
  clearTimeout(saveTimer)
  saveTimer = setTimeout(saveProgress, 1200)
}

async function saveProgress() {
  if (!paper.value) return
  lastSavedPage = currentPage.value
  try {
    await api(`/api/papers/${props.id}/reading-state`, {
      method: 'PUT',
      body: { status: readingStatus, page: currentPage.value },
    })
  } catch {}
}

async function markRead() {
  readingStatus = 'read'
  status.value = 'read'
  await saveProgress()
}

async function setZoom(delta) {
  zoom.value = Math.min(2.5, Math.max(0.5, Math.round((zoom.value + delta) * 10) / 10))
  const page = currentPage.value
  await buildPlaceholders()
  document.getElementById(`page-${page}`)?.scrollIntoView()
}
</script>

<template>
  <div class="reader">
    <header class="reader-bar">
      <button class="btn btn-ghost btn-icon" @click="$router.push(`/papers/${id}`)" aria-label="Back">←</button>
      <span class="reader-title display">{{ paper?.title || '…' }}</span>
      <div class="reader-controls">
        <span class="muted small pages" v-if="pageCount">{{ currentPage }} / {{ pageCount }}</span>
        <button class="btn btn-ghost btn-icon" @click="setZoom(-0.2)" aria-label="Zoom out">−</button>
        <button class="btn btn-ghost btn-icon" @click="setZoom(0.2)" aria-label="Zoom in">+</button>
        <button class="btn" :class="{ 'btn-primary': status !== 'read' }" :disabled="status === 'read'" @click="markRead">
          {{ status === 'read' ? 'Read ✓' : 'Mark read' }}
        </button>
      </div>
    </header>
    <div v-if="error" class="empty"><span class="glyph">⚠️</span>{{ error }}</div>
    <div ref="scroller" class="scroller" @scroll.passive="trackPage" />
  </div>
</template>

<style scoped>
.reader {
  height: 100dvh;
  display: flex;
  flex-direction: column;
  background: var(--surface-2);
}

.reader-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  padding-top: calc(8px + env(safe-area-inset-top));
  background: var(--bg);
  border-bottom: 1px solid var(--border);
  flex: none;
}
.reader-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 15px;
}
.reader-controls { display: flex; align-items: center; gap: 6px; flex: none; }
.pages { min-width: 52px; text-align: center; }
@media (max-width: 560px) {
  .reader-title { display: none; }
  .reader-bar { justify-content: space-between; }
}

.scroller {
  flex: 1;
  overflow: auto;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 14px;
  padding: 16px 8px calc(24px + env(safe-area-inset-bottom));
}
.scroller :deep(.page) {
  background: #fff;
  box-shadow: var(--shadow);
  border-radius: 3px;
  flex: none;
}
</style>

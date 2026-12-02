<script setup>
import { onUnmounted, ref } from 'vue'
import { apiForm } from '../api.js'
import { buildPdf, pageJpeg } from '../scanpdf.js'

const props = defineProps({ libraryId: { type: [Number, String], required: true } })
const emit = defineEmits(['added'])

const shots = ref([]) // {file, url, rotate}
const title = ref('')
const clean = ref(true)
const busy = ref(false)
const error = ref('')
const input = ref(null)

function add(files) {
  for (const file of files) {
    if (file.type.startsWith('image/')) shots.value.push({ file, url: URL.createObjectURL(file), rotate: 0 })
  }
  if (input.value) input.value.value = ''
}

function move(i, d) {
  const list = [...shots.value]
  const [item] = list.splice(i, 1)
  list.splice(i + d, 0, item)
  shots.value = list
}

function drop(i) {
  URL.revokeObjectURL(shots.value[i].url)
  shots.value = shots.value.filter((_, j) => j !== i)
}

async function save() {
  busy.value = true
  error.value = ''
  try {
    const pages = []
    for (const shot of shots.value) pages.push(await pageJpeg(shot.file, { clean: clean.value, rotate: shot.rotate }))
    const name = (title.value.trim() || `Scan ${new Date().toISOString().slice(0, 10)}`)
    const form = new FormData()
    form.append('files', buildPdf(pages, name), `${name.replace(/[^\w\- ]+/g, '').slice(0, 80) || 'scan'}.pdf`)
    const report = await apiForm(`/api/libraries/${props.libraryId}/upload`, form)
    if (!report.added.length) throw new Error(report.duplicates ? 'That scan is already in the library.' : "The scan couldn't be saved.")
    shots.value.forEach((s) => URL.revokeObjectURL(s.url))
    shots.value = []
    title.value = ''
    emit('added', report.added[0])
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

onUnmounted(() => shots.value.forEach((s) => URL.revokeObjectURL(s.url)))
</script>

<template>
  <div class="scan">
    <p class="muted small">
      Photograph pages of a book chapter, a printout or handwritten notes; they become one PDF in this
      library. Pages are straightened to black and white for reading, and the server makes the text
      searchable when it has OCR.
    </p>
    <div class="shots">
      <figure v-for="(s, i) in shots" :key="s.url" class="shot">
        <img :src="s.url" :alt="`Page ${i + 1}`" :style="{ transform: `rotate(${s.rotate}deg)` }" />
        <figcaption>
          <span class="small">{{ i + 1 }}</span>
          <button type="button" class="icon" :disabled="i === 0" aria-label="Move earlier" @click="move(i, -1)">‹</button>
          <button type="button" class="icon" aria-label="Rotate" @click="s.rotate = (s.rotate + 90) % 360">↻</button>
          <button type="button" class="icon" :disabled="i === shots.length - 1" aria-label="Move later" @click="move(i, 1)">›</button>
          <button type="button" class="icon" aria-label="Remove page" @click="drop(i)">✕</button>
        </figcaption>
      </figure>
      <label class="shot add-shot">
        <input ref="input" type="file" accept="image/*" capture="environment" multiple class="file-input"
          aria-label="Take or choose page photos" @change="add($event.target.files)" />
        <span aria-hidden="true">📷</span>
        <span class="small">{{ shots.length ? 'Add a page' : 'Take a photo' }}</span>
      </label>
    </div>
    <template v-if="shots.length">
      <input v-model="title" placeholder="Title, e.g. Smith (2019), chapter 3" maxlength="200" aria-label="Scan title" />
      <label class="small check"><input v-model="clean" type="checkbox" /> Clean up for reading (black and white)</label>
      <p v-if="error" class="error-text small">{{ error }}</p>
      <button type="button" class="btn btn-primary" :disabled="busy" @click="save">
        {{ busy ? 'Making the PDF…' : `Save ${shots.length} ${shots.length === 1 ? 'page' : 'pages'} as a PDF` }}
      </button>
    </template>
  </div>
</template>

<style scoped>
.scan { display: flex; flex-direction: column; gap: 10px; }
.shots { display: grid; grid-template-columns: repeat(auto-fill, minmax(96px, 1fr)); gap: 10px; }
.shot { margin: 0; border: 1px solid var(--border); border-radius: var(--radius-sm); overflow: hidden; background: var(--surface-2);
  display: flex; flex-direction: column; }
.shot img { width: 100%; aspect-ratio: 3 / 4; object-fit: contain; background: #fff; }
.shot figcaption { display: flex; align-items: center; justify-content: space-between; padding: 2px 4px; }
.icon { border: 0; background: transparent; cursor: pointer; color: var(--text-2); padding: 2px 4px; font-size: 14px; }
.icon:disabled { opacity: 0.3; cursor: default; }
.add-shot { align-items: center; justify-content: center; aspect-ratio: 3 / 4; cursor: pointer; gap: 4px; border-style: dashed; font-size: 26px; }
.add-shot:focus-within { outline: 2px solid var(--accent); }
.check { display: inline-flex; gap: 6px; align-items: center; }
.file-input { position: absolute; width: 1px; height: 1px; opacity: 0; overflow: hidden; clip: rect(0 0 0 0); }
.add-shot { position: relative; }
.check input { width: auto; min-height: 0; }
</style>

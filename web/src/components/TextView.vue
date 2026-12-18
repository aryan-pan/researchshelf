<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { api } from '../api.js'
import { prefs, savePrefs } from '../prefs.js'

const props = defineProps({
  paperId: { type: Number, required: true },
  page: { type: Number, default: 1 },
  // A passage to show (from a "show me where" link).
  passage: { type: String, default: '' },
})
const emit = defineEmits(['page'])

const pages = ref(null)
const error = ref('')
const root = ref(null)

const style = computed(() => ({
  '--tv-size': `${prefs.value.reader_text_size || 18}px`,
}))
const classes = computed(() => [
  `font-${prefs.value.reader_text_font || 'serif'}`,
  `tint-${prefs.value.reader_text_tint || 'none'}`,
  { wide: prefs.value.reader_text_spacing === 'wide' },
])

onMounted(async () => {
  try {
    pages.value = (await api(`/api/papers/${props.paperId}/text`)).pages
  } catch (e) {
    error.value = e.message || "Couldn't load the text."
    return
  }
  await nextTick()
  const hit = props.passage && passageParagraph()
  if (hit) hit.scrollIntoView({ block: 'center' })
  else root.value?.querySelector(`[data-tv-page="${props.page}"]`)?.scrollIntoView()
})

const squash = (text) => text.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '')

// The paragraph that holds the passage (or its opening words), marked.
function passageParagraph() {
  const needle = squash(props.passage)
  if (needle.length < 8) return null
  const probe = needle.slice(0, 40)
  for (const el of root.value?.querySelectorAll('.tv-body p[data-para]') || []) {
    const text = squash(el.textContent)
    if (text.includes(needle) || text.includes(probe)) {
      el.classList.add('tv-passage')
      return el
    }
  }
  return null
}

function size(delta) {
  const next = Math.min(32, Math.max(12, (prefs.value.reader_text_size || 18) + delta))
  savePrefs({ reader_text_size: next })
}
function set(key, value) {
  savePrefs({ [key]: value })
}

function onScroll() {
  const el = root.value
  if (!el) return
  const top = el.getBoundingClientRect().top + 80
  let seen = null
  for (const section of el.querySelectorAll('[data-tv-page]')) {
    if (section.getBoundingClientRect().top <= top) seen = Number(section.dataset.tvPage)
  }
  if (seen) emit('page', seen)
}
</script>

<template>
  <div ref="root" class="textview" :class="classes" :style="style" @scroll.passive="onScroll">
    <div class="tv-tools" role="toolbar" aria-label="Text view">
      <button type="button" class="btn btn-ghost btn-icon" aria-label="Smaller text" @click="size(-1)">A−</button>
      <button type="button" class="btn btn-ghost btn-icon" aria-label="Larger text" @click="size(1)">A+</button>
      <select :value="prefs.reader_text_font" aria-label="Typeface" @change="set('reader_text_font', $event.target.value)">
        <option value="serif">Serif</option>
        <option value="sans">Sans-serif</option>
        <option value="readable">Easier to read</option>
      </select>
      <select :value="prefs.reader_text_tint" aria-label="Background tint" @change="set('reader_text_tint', $event.target.value)">
        <option value="none">No tint</option>
        <option value="sepia">Sepia</option>
        <option value="blue">Blue</option>
        <option value="green">Green</option>
      </select>
      <label class="small tv-wide">
        <input type="checkbox" :checked="prefs.reader_text_spacing === 'wide'"
          @change="set('reader_text_spacing', $event.target.checked ? 'wide' : 'normal')" /> Wide spacing
      </label>
    </div>
    <article class="tv-body">
      <p v-if="error" class="muted">{{ error }}</p>
      <p v-else-if="pages && !pages.length" class="muted">
        This paper has no text to reflow — it may be a scan. The PDF view still works.
      </p>
      <section v-for="p in pages || []" :key="p.page ?? 0" :data-tv-page="p.page ?? 1">
        <div v-if="p.page" class="tv-page">Page {{ p.page }}</div>
        <p v-for="(para, i) in p.paragraphs" :key="i" data-para>{{ para }}</p>
      </section>
      <p class="small muted tv-note">
        Reflowed from the PDF's text: figures, tables and equations are only in the PDF view.
      </p>
    </article>
  </div>
</template>

<style scoped>
.tv-body .tv-passage {
  background: color-mix(in srgb, var(--accent) 16%, transparent);
  box-shadow: -10px 0 0 color-mix(in srgb, var(--accent) 16%, transparent),
    10px 0 0 color-mix(in srgb, var(--accent) 16%, transparent);
  border-radius: 4px;
}
.textview { flex: 1; overflow-y: auto; background: var(--bg); color: var(--text); }
.tint-sepia { background: #f4ecd8; color: #3b2f1e; }
.tint-blue { background: #e3edf7; color: #1d2a38; }
.tint-green { background: #e5f2e3; color: #1f2d1d; }
:global(html.dark) .tint-sepia { background: #2b261d; color: #eadfc8; }
:global(html.dark) .tint-blue { background: #1b232d; color: #dbe6f2; }
:global(html.dark) .tint-green { background: #1c261b; color: #dcebd8; }
.tv-tools {
  position: sticky; top: 0; z-index: 2; display: flex; gap: 6px; align-items: center; flex-wrap: wrap;
  justify-content: center; padding: 6px 10px; background: inherit; border-bottom: 1px solid var(--border);
}
.tv-tools select { width: auto; min-height: 0; padding: 4px 8px; font-size: 13px; }
.tv-wide { display: inline-flex; gap: 4px; align-items: center; }
.tv-wide input { width: auto; min-height: 0; }
.tv-body {
  max-width: 68ch; margin: 0 auto; padding: 24px 20px 80px;
  font-size: var(--tv-size); line-height: 1.65;
}
.tv-body p { margin: 0 0 0.9em; }
.font-serif .tv-body { font-family: Georgia, 'Iowan Old Style', 'Times New Roman', serif; }
.font-sans .tv-body { font-family: system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif; }
.font-readable .tv-body {
  font-family: Verdana, Tahoma, 'Atkinson Hyperlegible', sans-serif;
  letter-spacing: 0.03em; word-spacing: 0.12em; line-height: 1.85;
}
.wide .tv-body { letter-spacing: 0.06em; word-spacing: 0.2em; line-height: 2; }
.tv-page {
  font: 600 11px/1 system-ui, sans-serif; letter-spacing: 0.08em; text-transform: uppercase;
  opacity: 0.55; margin: 1.6em 0 0.8em;
}
.tv-note { margin-top: 2em; font-family: system-ui, sans-serif; }
</style>

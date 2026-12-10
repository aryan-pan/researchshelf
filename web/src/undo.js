// Undo and redo for library edits: a toast after each edit offers Undo;
// Ctrl+Z / Ctrl+Shift+Z in the library do the same. Views that show the
// edited records watch `journalTick` and reload when it moves.
import { ref } from 'vue'
import { api } from './api.js'

export const toast = ref(null) // {text, action: {label, run}} | null
export const journalTick = ref(0)
let timer = null

export function showToast(text, action = null, ms = 7000) {
  clearTimeout(timer)
  toast.value = { text, action }
  timer = setTimeout(() => (toast.value = null), ms)
}

export function hideToast() {
  clearTimeout(timer)
  toast.value = null
}

async function step(libraryId, which) {
  try {
    const op = await api(`/api/libraries/${libraryId}/${which}`, { method: 'POST' })
    journalTick.value += 1
    if (which === 'undo') {
      showToast(`Undone: ${op.summary}`, { label: 'Redo', run: () => step(libraryId, 'redo') })
    } else {
      showToast(`Redone: ${op.summary}`, { label: 'Undo', run: () => step(libraryId, 'undo') })
    }
    return op
  } catch (e) {
    showToast(e.status === 404 ? `Nothing to ${which}.` : e.message)
    return null
  }
}

export const undoLast = (libraryId) => step(libraryId, 'undo')
export const redoLast = (libraryId) => step(libraryId, 'redo')

export function offerUndo(libraryId, text) {
  showToast(text, { label: 'Undo', run: () => undoLast(libraryId) })
}

export async function undoOperation(id) {
  const op = await api(`/api/operations/${id}/undo`, { method: 'POST' })
  journalTick.value += 1
  return op
}

export async function redoOperation(id) {
  const op = await api(`/api/operations/${id}/redo`, { method: 'POST' })
  journalTick.value += 1
  return op
}

// Ctrl/Cmd+Z and Ctrl/Cmd+Shift+Z (or Ctrl+Y), ignored while typing.
export function undoKey(e) {
  const el = document.activeElement
  if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable)) return null
  if (!(e.metaKey || e.ctrlKey) || e.altKey) return null
  const key = e.key.toLowerCase()
  if (key === 'z') return e.shiftKey ? 'redo' : 'undo'
  if (key === 'y' && !e.shiftKey) return 'redo'
  return null
}

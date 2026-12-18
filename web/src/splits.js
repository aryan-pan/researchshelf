// A pane size the reader chose by dragging a divider, remembered in this
// browser under `key`.
import { ref, watch } from 'vue'

export function storedSplit(key, fallback, min, max) {
  let start = fallback
  try {
    const saved = Number(localStorage.getItem(key))
    if (saved >= min && saved <= max) start = saved
  } catch {
    // No storage: the default applies.
  }
  const size = ref(start)
  watch(size, (value) => {
    try {
      localStorage.setItem(key, String(value))
    } catch {
      // The size still applies for this visit.
    }
  })
  return size
}
